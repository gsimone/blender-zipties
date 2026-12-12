"""Blender adapter. One independent, reversible chain per original connection."""

from collections import defaultdict
from dataclasses import dataclass
from uuid import uuid4

from .grips import CLIP, add_grips
from .router import Box, Options, Wire, elbow_offsets, route

TAG = "_ordered_bundle_v1"


@dataclass
class Connection:
    src: object
    dst: object
    chain: list


def managed(node):
    return node.type == "REROUTE" and node.get(TAG)


def connections(tree, selected=False):
    """Follow only intact, unbranched chains. Never splice a user's reroutes."""
    outgoing = defaultdict(list)
    for link in tree.links:
        outgoing[link.from_node].append(link)
    result = []
    for first in tree.links:
        if managed(first.from_node):
            continue
        link = first
        chain = []
        while link.is_valid and not link.is_muted and not link.is_hidden:
            node = link.to_node
            if not managed(node):
                if (
                    (link.to_socket.is_multi_input or link.to_socket.link_limit == 1)
                    and (node.type != "REROUTE" or chain or outgoing[node])
                    and first.from_socket.type != "CUSTOM"
                    and link.to_socket.type != "CUSTOM"
                    and (not selected or (first.from_node.select and node.select))
                ):
                    result.append(Connection(first.from_socket, link.to_socket, chain))
                break
            if (
                len(outgoing[node]) != 1
                or node.mute
                or node in chain
                or (chain and managed(node) != managed(chain[0]))
            ):
                break
            chain.append(node)
            link = outgoing[node][0]
    return sorted(
        result, key=lambda c: (c.src.node.name, c.src.identifier, c.dst.node.name, c.dst.identifier)
    )


def visible(sockets):
    return [s for s in sockets if s.enabled and not s.hide and not s.is_unavailable]


def bounds(node):
    x, y = node.location_absolute
    if node.type == "REROUTE":
        return Box(x - 9, y - 9, x + 9, y + 9)
    ins, outs = visible(node.inputs), visible(node.outputs)
    if node.hide:
        height = 10 * max(2, len(ins), len(outs)) + 16
        y += height / 2 - 10
    elif node.dimensions.x > 0:
        height = node.dimensions.y * node.width / node.dimensions.x
    else:
        height = 45 + 23 * (len(ins) + len(outs)) + (40 if node.show_options else 0)
    return Box(x, y - height, x + node.width, y)


def anchor(socket, box):
    """RNA has no socket coordinates. Approximate rows; native links snap exactly."""
    n = socket.node
    if n.type == "REROUTE":
        return tuple(n.location_absolute)
    slots = visible(n.outputs if socket.is_output else n.inputs)
    index = slots.index(socket) if socket in slots else 0
    if n.hide:
        y = (box.top + box.bottom) / 2 + (len(slots) - 1) * 5 - 10 * index
    elif socket.is_output:
        y = box.top - 35 - 22 * index
    else:
        y = box.bottom + 16 + 22 * (len(slots) - 1 - index)
    return (box.right if socket.is_output else box.left, min(box.top, max(box.bottom, y)))


def layout(tree, links):
    replacing = {n for c in links for n in c.chain}
    boxes = {n.name: bounds(n) for n in tree.nodes if n.type != "FRAME" and n not in replacing}
    wires = []
    for c in links:
        a, b = c.src.node.name, c.dst.node.name
        wires.append(Wire(anchor(c.src, boxes[a]), anchor(c.dst, boxes[b]), a, b))
    return boxes, wires


def splice(tree, old_src, new_src, dst):
    """Replace one link while keeping its exact position in a multi-input."""
    if not dst.is_multi_input:
        new = tree.links.new(new_src, dst)
        if not new or not new.is_valid:
            tree.links.new(old_src, dst)
            raise RuntimeError(f"Invalid link into {dst.node.name}")
        return
    old = next(l for l in dst.links if l.from_socket == old_src)
    if any(l.from_socket == new_src for l in dst.links):
        raise RuntimeError(f"Duplicate feed into {dst.node.name}")
    new = tree.links.new(new_src, dst, verify_limits=False)
    try:
        if not new or not new.is_valid:
            raise RuntimeError(f"Invalid link into {dst.node.name}")
        new.swap_multi_input_sort_id(old)
    except Exception:
        if new:
            tree.links.remove(new)
        raise
    tree.links.remove(old)


def replace(tree, changes, select=False, grips=None, batch=None):
    """Stage chains, commit socket replacements, then retire old chains."""
    if not changes:
        return 0
    batch = batch or ("tie:" if select else "auto:") + uuid4().hex
    created, staged, restore = [], [], []
    active = tree.nodes.active
    try:
        for c, points in changes:
            src = c.src
            for j, p in enumerate(points):
                node = tree.nodes.new("NodeReroute")
                created.append(node)
                node[TAG] = batch
                if select:
                    node[CLIP] = f"{batch}:{j}"
                elif grips and (id(c), j) in grips:
                    node[CLIP] = f"{batch}:{grips[id(c), j]}"
                node.location = p
                node.select = False
                # Let Blender inherit the upstream type, including field sockets.
                tree.links.new(src, node.inputs[0], verify_limits=False)
                src = node.outputs[0]
            staged.append((c, src))
        for c, src in staged:
            old_src = c.chain[-1].outputs[0] if c.chain else c.src
            splice(tree, old_src, src, c.dst)
            restore.append((src, old_src, c.dst))
    except Exception:
        for args in reversed(restore):
            splice(tree, *args)
        for node in reversed(created):
            tree.nodes.remove(node)
        raise
    for c, _ in changes:
        for node in c.chain:
            if node == active:
                active = None
            tree.nodes.remove(node)
    if select and created:
        for n in tree.nodes:
            n.select = n.get(TAG) == batch
        active = created[0]
    tree.nodes.active = active
    tree.update_tag()
    return len(created)


ELBOW = "_ob_elbow_dx"


def adjust_elbows(tree, options, selected=False, batch=None):
    """Reshape existing automatic routes, including ones made before 1.3."""
    links = [
        c
        for c in connections(tree, selected)
        if c.chain
        and managed(c.chain[0]).startswith("auto:")
        and (batch is None or managed(c.chain[0]) == batch)
    ]
    if not links:
        return 0
    boxes, wires = layout(tree, links)
    paths = []
    fixed = set()
    for i, (c, w) in enumerate(zip(links, wires)):
        points = [w.start]
        for j, n in enumerate(c.chain, 1):
            x, y = n.location_absolute
            if n.get(CLIP):
                fixed.add((i, j))
            points.append((x - n.get(ELBOW, 0.0), y))
        paths.append([*points, w.end])
    shifts = elbow_offsets(paths, boxes, fixed, options.roundness, options.spacing)
    changed = 0
    for i, c in enumerate(links):
        for j, n in enumerate(c.chain, 1):
            dx = shifts.get((i, j), 0.0)
            old = n.get(ELBOW, 0.0)
            if dx == old:
                continue
            current = n.location.x
            x = current - old
            n.location.x = x + dx
            if n.location.x == current:
                continue
            if dx:
                # Store the actual float32 displacement, not an absolute
                # position: user edits remain relative to the original bend.
                n[ELBOW] = n.location.x - x
            else:
                del n[ELBOW]
            changed += 1
    return changed


def bundle(tree, options=Options(), selected=False, zip_ties=False):
    links = [
        c
        for c in connections(tree, selected)
        if not c.chain or not managed(c.chain[0]).startswith("tie:")
    ]
    boxes, wires = layout(tree, links)
    routes, stats = route(boxes, wires, options)
    changes = [(links[i], points) for i, points in routes.items()]
    grips = {}
    if zip_ties:
        indices, stats["ties"] = add_grips(routes, options.spacing)
        grips = {(id(links[i]), j): value for (i, j), value in indices.items()}
    batch = "auto:" + uuid4().hex
    stats.update(wires=len(changes), nodes=replace(tree, changes, grips=grips, batch=batch))
    if changes and options.roundness:
        adjust_elbows(tree, options, batch=batch)
    return stats


def clear(tree, selected=False):
    changes = [
        (c, [])
        for c in connections(tree)
        if c.chain and (not selected or any(n.select for n in c.chain))
    ]
    replace(tree, changes)
    return len(changes)
