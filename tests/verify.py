"""Run with blender --factory-startup -b --python-exit-code 1 -P tests/verify.py."""

import sys
from pathlib import Path

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import ordered_bundles as ob
from ordered_bundles.bridge import connections, layout, managed, replace
from ordered_bundles.router import (
    Box,
    Options,
    Wire,
    elbow_offsets,
    lane_orders,
    lens_delta,
    route,
)
from ordered_bundles.tie import sweep, tie


def lanes():
    # Deliberately place the lower fork first; direction changes cannot swap lanes.
    paths = {
        0: [(-1, 0), (0, 0), (1, 0), (2, 0), (2, -1), (3, -1)],
        1: [(-1, 0), (0, 0), (1, 0), (2, 0), (2, 1), (3, 1)],
    }
    for a in (paths[0], paths[0][::-1]):
        for b in (paths[1], paths[1][::-1]):
            ranks = lane_orders({0: a, 1: b})
            assert ranks[((0, 0), (1, 0))] == ranks[((1, 0), (2, 0))] == {1: 0, 0: 1}
    # A common destination needs a reverse walk to the source-side fork.
    paths = {
        0: [(-2, -1), (-1, -1), (-1, 0), (0, 0), (1, 0)],
        1: [(-2, 1), (-1, 1), (-1, 0), (0, 0), (1, 0)],
    }
    assert lane_orders(paths)[((-1, 0), (0, 0))] == {1: 0, 0: 1}
    assert lens_delta((5, 0), (0, 0), (10, 0), 0.5) == (0, 0)
    assert lens_delta((5, 4), (0, 0), (10, 0), 0.5)[1] < 0
    assert lens_delta((5, 4), (0, 0), (10, 0), 1) == (0, 0)
    boxes = {
        "a": Box(0, -100, 140, 0),
        "b": Box(900, -100, 1040, 0),
        "wall": Box(370, -160, 640, 200),
    }
    wires = [Wire((140, -40), (900, -30 - i * 15), "a", "b") for i in range(3)]
    routes, stats = route(boxes, wires)
    assert stats["peak"] == 3 and len(routes) == 3
    assert stats["refined"] <= stats["raw"]
    assert len({tuple(p) for p in routes.values()}) == 3
    for pts in routes.values():
        assert not any(boxes["wall"].overlaps(a, b) for a, b in zip(pts, pts[1:]))


def elbows():
    # Identical setbacks around a bend; a narrow gap caps the entire bundle.
    lanes = [
        [(0, 0), (200, 0), (200, 240), (480, 240)],
        [(0, -16), (216, -16), (216, 224), (480, 224)],
    ]
    full = elbow_offsets(lanes, {}, set(), 1, 16)
    assert full[0, 1] == full[1, 1] < 0 and full[0, 2] == full[1, 2] > 0
    assert elbow_offsets(lanes, {}, set(), 0, 16) == {}
    assert elbow_offsets(lanes, {}, set(), 0.5, 16)[0, 1] == full[0, 1] * 0.5
    tight = elbow_offsets(lanes, {"block": Box(118, 35, 177, 145)}, set(), 1, 16)
    assert tight[0, 1] == tight[1, 1] and tight[0, 1] >= -17
    pinned = elbow_offsets(lanes, {}, {(0, 1)}, 1, 16)
    assert (0, 1) not in pinned and pinned[1, 1] > -16

    t = bpy.data.node_groups.new("Elbows", "ShaderNodeTree")
    a = t.nodes.new("ShaderNodeValue")
    b = t.nodes.new("ShaderNodeMath")
    b.location = (860, 340)
    t.links.new(a.outputs[0], b.inputs[0])
    replace(t, [(connections(t)[0], [(430, -35), (430, 275)])])

    def locations():
        return [tuple(n.location) for n in connections(t)[0].chain]

    square = locations()
    assert ob.adjust_elbows(t, Options(roundness=1)) == 2
    assert locations()[0][0] < 430 < locations()[1][0]
    assert ob.adjust_elbows(t, Options(roundness=1)) == 0
    assert ob.adjust_elbows(t, Options(roundness=0)) == 2 and locations() == square
    assert ob.clear(t) == 1 and len(t.links) == 1


def geometry():
    t = bpy.data.node_groups.new("Evaluation", "GeometryNodeTree")
    t.interface.new_socket(name="Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")

    def add(kind, x, y):
        n = t.nodes.new(kind)
        n.location = (x, y)
        n.hide = True
        n.select = False
        return n

    out = add("NodeGroupOutput", 3550, 0)
    join = add("GeometryNodeJoinGeometry", 3300, 0)
    t.links.new(join.outputs[0], out.inputs[0])
    for i in range(3):
        cube = add("GeometryNodeMeshCube", 0, i * 260)
        tr = add("GeometryNodeTransform", 1700, i * 260)
        tr.inputs["Translation"].default_value = (i * 3, 0, 0)
        t.links.new(cube.outputs[0], tr.inputs[0])
        t.links.new(tr.outputs[0], join.inputs[0])
        if i == 1:
            cube.select = tr.select = True
    mod = bpy.context.object.modifiers.new("Subject", "NODES")
    mod.node_group = t

    def vertices():
        obj = bpy.context.object.evaluated_get(bpy.context.evaluated_depsgraph_get())
        return [tuple(v.co) for v in obj.data.vertices]

    def order():
        pairs = []
        for l in join.inputs[0].links:
            n = l.from_node
            while managed(n):
                n = n.inputs[0].links[0].from_node
            pairs.append((n.name, l.multi_input_sort_id))
        return sorted(pairs)

    original, original_order = vertices(), order()
    assert len(original) == 24
    assert ob.bundle(t, selected=True)["wires"] == 1
    assert ob.bundle(t)["wires"] == 6
    assert all(n.outputs[0].type == "GEOMETRY" for n in t.nodes if managed(n))
    assert vertices() == original and order() == original_order
    count = len(t.nodes)
    assert ob.bundle(t)["wires"] == 6 and len(t.nodes) == count
    assert ob.clear(t) == 6 and vertices() == original and order() == original_order


def manual():
    t = bpy.data.node_groups.new("Protection", "ShaderNodeTree")
    source = t.nodes.new("ShaderNodeValue")
    source.hide = True
    for i in range(5):
        n = t.nodes.new("ShaderNodeMath")
        n.hide = True
        n.location = (700, i * 110 - 220)
        l = t.links.new(source.outputs[0], n.inputs[0])
        if i == 0:
            l.is_muted = True
    user = t.nodes.new("NodeReroute")
    user.location = (400, 500)
    t.links.new(source.outputs[0], user.inputs[0])
    links = connections(t)
    assert len(links) == 4
    boxes, wires = layout(t, links)
    hits = sweep(wires, ((400, -500), (400, 500)), 4)
    routes = tie(wires, hits, 14, boxes)
    assert len(routes) == 4
    assert replace(t, [(links[i], p) for i, p in routes.items()], True) == 8
    assert ob.bundle(t)["wires"] == 0
    assert ob.adjust_elbows(t, Options(roundness=1)) == 0
    # A user took an extra feed off a tie. Clear must preserve that entire chain.
    fork = connections(t)[0].chain[0]
    other = t.nodes.new("ShaderNodeMath")
    t.links.new(fork.outputs[0], other.inputs[0])
    assert ob.clear(t) == 3
    assert len(fork.outputs[0].links) == 2
    assert user.inputs[0].is_linked and any(l.is_muted for l in t.links)
    assert len([n for n in t.nodes if managed(n)]) == 2


ob.register()
lanes()
elbows()
geometry()
manual()
ob.unregister()
print(
    "PASS: ordering, lens, obstacles, geometry evaluation, multi-input order, reapply, sweep, edited chains"
)
