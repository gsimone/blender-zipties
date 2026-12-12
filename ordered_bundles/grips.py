"""Tie grips are real reroutes. Only the colored straps are an editor overlay."""

from collections import defaultdict
from math import hypot

CLIP = "_ob_grip"


def add_grips(routes, spacing):
    """Pick cross-sections shared by neighbouring straight runs, long ones first."""
    candidates = []
    for axis in (0, 1):
        spans = []
        for i, points in routes.items():
            for j, (a, b) in enumerate(zip(points, points[1:])):
                lo, hi = sorted((a[axis], b[axis]))
                if hi - lo < 130 or abs(b[1 - axis] - a[1 - axis]) > 0.25:
                    continue
                spans.append((lo, hi, a[1 - axis], i, j))
        for pos in sorted({(lo + hi) * 0.5 for lo, hi, *_ in spans}):
            crossing = sorted(
                (y, i, j, lo, hi) for lo, hi, y, i, j in spans if lo + 45 < pos < hi - 45
            )
            run = []
            for item in crossing + [None]:
                if run and (item is None or item[0] - run[-1][0] > spacing * 1.6):
                    if len(run) >= 2:
                        length = min(r[4] for r in run) - max(r[3] for r in run)
                        candidates.append((len(run), length, axis, pos, run))
                    run = []
                if item is not None:
                    run.append(item)
    used, inserts, centers = set(), defaultdict(list), []
    for _, _, axis, pos, run in sorted(candidates, reverse=True):
        if any((i, j) in used for y, i, j, lo, hi in run):
            continue

        def point(y):
            return (pos, y) if axis == 0 else (y, pos)

        x, y = point((run[0][0] + run[-1][0]) / 2)
        if any(hypot(x - a, y - b) < 360 for a, b in centers):
            continue
        centers.append((x, y))
        for offset, i, j, lo, hi in run:
            used.add((i, j))
            inserts[i].append((j + 1, point(offset), len(centers)))
    grips = {}
    for i, items in inserts.items():
        for k, (j, pt, clip) in enumerate(sorted(items)):
            routes[i].insert(j + k, pt)
            grips[i, j + k] = clip
    return grips, len(centers)


def draw_grips():
    import bpy
    import gpu
    from gpu_extras.batch import batch_for_shader

    ctx = bpy.context
    space = ctx.space_data
    tree = space.edit_tree
    if not tree or not space.overlay.show_overlays:
        return
    region = ctx.region
    scale = ctx.preferences.system.ui_scale or 1
    groups = defaultdict(list)
    for n in tree.nodes:
        if n.type != "REROUTE":
            continue
        grip = n.get(CLIP)
        if grip:
            x, y = n.location_absolute
            groups[grip].append(region.view2d.view_to_region(x * scale, y * scale, clip=False))
    if not groups:
        return
    verts, colors = [], []
    dark = (0.018, 0.063, 0.06, 1)
    mint = (0.32, 0.98, 0.76, 1)
    for points in groups.values():
        if len(points) < 2:
            continue
        left, bottom = map(min, zip(*points))
        right, top = map(max, zip(*points))
        if left > region.width or bottom > region.height or right < 0 or top < 0:
            continue
        vertical = top - bottom > right - left
        if min(top - bottom, right - left) > 3 * scale:
            continue
        x, y = (left + right) / 2, (bottom + top) / 2
        radius = max(top - bottom, right - left) / 2
        u = min(scale * 1.85, max(1.2, radius * 0.24))

        def rect(a, b, c, d, color):
            for f, g in ((a, b), (a, d), (c, d), (c, d), (c, b), (a, b)):
                verts.append((x + f, y + g) if vertical else (x + g, y + f))
                colors.append(color)

        r = radius + 1.6 * u
        rect(-1.65 * u, -r, 1.65 * u, r, dark)
        rect(-0.86 * u, -r, 0.86 * u, r, mint)
        rect(-2.7 * u, r - 2 * u, 2.7 * u, r + 2.3 * u, dark)
        rect(-2.1 * u, r - 1.4 * u, 2.1 * u, r + 1.7 * u, mint)
        rect(-1.05 * u, r - 0.6 * u, 1.05 * u, r + 0.7 * u, dark)
    if verts:
        shader = gpu.shader.from_builtin("FLAT_COLOR")
        batch_for_shader(shader, "TRIS", {"pos": [(*p, 0) for p in verts], "color": colors}).draw(
            shader
        )
