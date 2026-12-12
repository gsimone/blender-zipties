"""Interactive sweep. Intersect the gesture with Blender-like cubic noodles."""


def sample(wire, curving=4, steps=40):
    (x, y), (u, v) = wire.start, wire.end
    reach = 0.1 * curving * min(abs(u - x), abs(v - y) * (4.5 - 0.25 * curving))
    for i in range(steps + 1):
        t = i / steps
        s = t * t * (3 - 2 * t)
        yield (x + (u - x) * s + 3 * reach * t * (1 - t) * (1 - 2 * t), y + (v - y) * s)


def intersection(a, b, p, q):
    dx, dy = b[0] - a[0], b[1] - a[1]
    ux, uy = q[0] - p[0], q[1] - p[1]
    det = dx * uy - dy * ux
    if not det:
        return None
    x, y = p[0] - a[0], p[1] - a[1]
    t, s = (x * uy - y * ux) / det, (x * dy - y * dx) / det
    if 0 <= t <= 1 and 0 <= s <= 1:
        return a[0] + t * dx, a[1] + t * dy


def sweep(wires, stroke, curving):
    hits = {}
    for i, wire in enumerate(wires):
        points = list(sample(wire, curving))
        for a, b in zip(points, points[1:]):
            hit = intersection(a, b, *stroke)
            if hit:
                hits[i] = hit
                break
    return hits


def tie(wires, hits, spacing, boxes):
    """Order lanes by start socket, breaking fan-out ties at the far end."""
    if len(hits) < 2:
        return {}
    cx, cy = (sum(axis) / len(hits) for axis in zip(*hits.values()))
    lo = max(wires[i].start[0] for i in hits) + 18
    hi = min(wires[i].end[0] for i in hits) - 18
    if hi - lo < 36:
        return {}
    half = min(110, (hi - lo) * 0.23)
    cx = max(lo + half, min(hi - half, cx))
    order = sorted(hits, key=lambda i: (wires[i].start[1], wires[i].end[1]))
    slope = sum(
        (wires[i].end[1] - wires[i].start[1]) / (wires[i].end[0] - wires[i].start[0]) for i in order
    ) / len(order)
    rise = max(-half, min(half, half * slope))
    routes = {}
    for j, i in enumerate(order):
        y = cy + (j - (len(hits) - 1) / 2) * spacing
        pair = [(cx - half, y - rise), (cx + half, y + rise)]
        if any(box.overlaps(*pair, 8) for box in boxes.values()):
            return {}
        routes[i] = pair
    return routes
