"""Ordered bundles on a rectilinear visibility graph. Coordinates are Y-up."""

from bisect import bisect_left, bisect_right
from collections import Counter, defaultdict
from dataclasses import dataclass
from functools import cmp_to_key
from heapq import heappop, heappush
from math import atan2, dist, inf
from typing import NamedTuple


class Box(NamedTuple):
    left: float
    bottom: float
    right: float
    top: float

    def overlaps(self, a, b, margin=0):
        return (
            max(a[0], b[0]) > self.left - margin
            and min(a[0], b[0]) < self.right + margin
            and max(a[1], b[1]) > self.bottom - margin
            and min(a[1], b[1]) < self.top + margin
        )


@dataclass(frozen=True)
class Wire:
    start: tuple
    end: tuple
    source: str
    target: str


@dataclass(frozen=True)
class Options:
    strength: float = 0.75
    spacing: float = 13
    minimum: float = 350
    beta: float = 0.5
    roundness: float = 0.5


def edge(a, b):
    return (a, b) if a < b else (b, a)


def tracks(values):
    """Combine nearly coincident candidate tracks, keeping channels wide."""
    result = []
    group = []
    for x in sorted(set(values)):
        if group and x - group[0] > 40:
            result.append((group[0] + group[-1]) / 2)
            group = []
        group.append(x)
    if group:
        result.append((group[0] + group[-1]) / 2)
    return result


def narrow_gaps(intervals):
    """Supply a center track where the usual 70–80 unit margins won't fit."""
    starts = sorted({a for a, b in intervals})
    for b in {b for a, b in intervals}:
        i = bisect_left(starts, b + 32)
        if i < len(starts) and starts[i] - b < 115:
            yield (b + starts[i]) / 2


class Grid:
    def __init__(self, boxes, wires):
        self.boxes = boxes
        xs = [x for b in boxes.values() for x in (b.left - 80, b.right + 80)]
        self.xs = tracks(xs + list(narrow_gaps([(b.left, b.right) for b in boxes.values()])))
        ys = [y for b in boxes.values() for y in (b.bottom - 70, b.top + 70)]
        ys.extend(narrow_gaps([(b.bottom, b.top) for b in boxes.values()]))
        self.ys = tracks(ys + [p[1] for w in wires for p in (w.start, w.end)])
        if len(self.xs) * len(self.ys) > 120000:
            raise ValueError("Too many routing tracks. Try a smaller node group.")
        self.graph = defaultdict(list)
        self.capacity = {}
        self.load = Counter()
        # Sweep each row/column. Only nearby rectangles limit the lane spread.
        for vertical in (False, True):
            along, across = (self.ys, self.xs) if vertical else (self.xs, self.ys)
            for c in across:
                free = [96.0] * (len(along) - 1)
                for box in boxes.values():
                    l, b, r, t = box
                    if vertical:
                        l, b, r, t = b, l, t, r
                    gap = max(b - c, c - t, 0)
                    if gap >= 96:
                        continue
                    lo = max(0, bisect_left(along, l - 96) - 1)
                    hi = min(len(free), bisect_right(along, r + 96))
                    for i in range(lo, hi):
                        free[i] = min(free[i], max(gap, l - along[i + 1], along[i] - r))
                for i, clearance in enumerate(free):
                    if clearance < 15:
                        continue
                    u, v = along[i : i + 2]
                    a, b = ((c, u), (c, v)) if vertical else ((u, c), (v, c))
                    key = (a, b)
                    self.capacity[key] = 2 * (clearance - 8)
                    self.graph[a].append((b, key, v - u, vertical))
                    self.graph[b].append((a, key, v - u, vertical))

    def port(self, p, node, side):
        # Keep Blender's horizontal socket tangent inside the entry aisle.
        x, y = p
        columns = sorted((abs(t - x), t) for t in self.xs if 15 <= (t - x) * side <= 140)
        rows = sorted((abs(t - y), t) for t in self.ys if abs(t - y) < 82)
        for _, col in columns:
            for _, row in rows:
                q = (col, row)
                if q in self.graph and not any(
                    k != node and b.overlaps(p, q, 8) for k, b in self.boxes.items()
                ):
                    return q
        return None

    def shortest(self, wire, options):
        start = self.port(wire.start, wire.source, 1)
        goal = self.port(wire.end, wire.target, -1)
        if not start or not goal or start == goal:
            return None
        # §4.3 incremental Dijkstra, with an admissible Manhattan lower bound.
        # Incoming axis is part of the state to charge a bend penalty.
        weight = 500 / max(dist(wire.start, wire.end), 1)
        queue = [(0, 0, start, False)]
        costs = {(start, False): 0}
        parent = {}
        while queue:
            _, cost, p, axis = heappop(queue)
            state = (p, axis)
            if cost != costs[state]:
                continue
            if p == goal:
                path = [p]
                while state in parent:
                    state = parent[state]
                    path.append(state[0])
                return path[::-1]
            for q, key, length, vertical in self.graph[p]:
                n = self.load[key]
                ink = 0 if n else options.strength
                overflow = max(0, n * options.spacing + 4 - self.capacity[key])
                delta = min(options.spacing, overflow)
                bend = (vertical != axis) + (q == goal and vertical)
                price = cost + length * (weight + ink + 4 * delta / options.spacing)
                price += bend * (55 + 50 * weight)
                if price >= costs.get((q, vertical), inf):
                    continue
                costs[q, vertical] = price
                parent[q, vertical] = (p, axis)
                bound = weight * (abs(goal[0] - q[0]) + abs(goal[1] - q[1]))
                heappush(queue, (price + bound, price, q, vertical))
        return None


def turn(p, q, r):
    x, y = q[0] - p[0], q[1] - p[1]
    u, v = r[0] - q[0], r[1] - q[1]
    return atan2(x * v - y * u, x * u + y * v)


def lane_orders(paths):
    """§6.1: leftmost first looking along the canonical direction of each edge.

    Inspect the first fork along the shared run; if it ends at a common
    terminal, walk the other way. Reverse ranks when walking against an edge.
    The first and last vertices represent Blender sockets, not grid edges.
    """
    members = defaultdict(dict)
    for i, path in paths.items():
        for j in range(1, len(path) - 2):
            a, b = path[j : j + 2]
            members[edge(a, b)][i] = (j, 1) if a < b else (j + 1, -1)
    ranks = {}

    def compare(i, k):
        a, b = paths[i], paths[k]
        x, dx = positions[i]
        y, dy = positions[k]
        for sense in (1, -1):
            u, v = (x + dx, y + dy) if sense == 1 else (x, y)
            p, q = a[u - dx * sense], a[u]
            while 0 <= u + dx * sense < len(a) and 0 <= v + dy * sense < len(b):
                u += dx * sense
                v += dy * sense
                if a[u] != b[v]:
                    angle = turn(p, q, b[v]) - turn(p, q, a[u])
                    if angle:
                        return sense * angle
                    break
                p, q = q, a[u]
                known = ranks.get(edge(p, q))
                if known and i in known and k in known:
                    return sense * (1 if p < q else -1) * (known[i] - known[k])
        return i - k

    for key, positions in members.items():
        ordered = sorted(positions, key=cmp_to_key(compare))
        ranks[key] = {i: rank for rank, i in enumerate(ordered)}
    return ranks


def lane_shifts(ranks, capacity, spacing):
    """Keep a lane on one rail through successive merges on a straight track.

    An adjacent pair imposes a one-slot inequality. The longest constraint
    chain packs overlapping intervals; disjoint wires can reuse slots.
    Fall back to local ranks for conflicting forks or overly dense corridors.
    """
    lines = defaultdict(list)
    result = {}

    def assign(key, slots, count, pitch):
        horizontal = key[0][1] == key[1][1]
        for i in ranks[key]:
            shift = ((count - 1) / 2 - slots[i]) * pitch
            result[key, i] = (0, shift) if horizontal else (-shift, 0)

    for key, order in ranks.items():
        a, b = key
        lines[(0, a[0]) if a[0] == b[0] else (1, a[1])].append(key)
        assign(key, order, len(order), min(spacing, (capacity[key] - 4) / max(1, len(order) - 1)))

    for keys in lines.values():
        following, neighbors = defaultdict(set), defaultdict(set)
        for key in keys:
            ids = list(ranks[key])
            for i, j in zip(ids, ids[1:]):
                following[i].add(j)
                neighbors[i].add(j)
                neighbors[j].add(i)
        seen = set()
        for root in neighbors:
            if root in seen:
                continue
            group, todo = set(), [root]
            while todo:
                i = todo.pop()
                if i not in group:
                    group.add(i)
                    todo.extend(neighbors[i])
            seen.update(group)
            degree = Counter(j for i in group for j in following[i])
            todo = [i for i in group if not degree[i]]
            slots = Counter()
            while todo:
                i = todo.pop()
                for j in following[i]:
                    slots[j] = max(slots[j], slots[i] + 1)
                    degree[j] -= 1
                    if not degree[j]:
                        todo.append(j)
            if any(degree.values()):
                continue
            run = [k for k in keys if next(iter(ranks[k])) in group]
            count = max(slots.values()) + 1
            pitch = min(spacing, (min(capacity[k] for k in run) - 4) / (count - 1))
            if pitch >= max(6, spacing * 0.5):
                for k in run:
                    assign(k, slots, count, pitch)
    return result


def waypoints(path, shifts):
    """Intersect offset tracks at bends. Taper across a straight merge/split."""
    points, hubs = [], []
    for j, point in enumerate(path):
        x, y = point
        before = shifts[j - 1] if j else None
        after = shifts[j] if j < len(shifts) else None
        if before == after and (path[j - 1][0] == path[j + 1][0] or path[j - 1][1] == path[j + 1][1]):
            continue
        if not before or not after:
            dx, dy = before or after
        elif path[j - 1][0] == path[j + 1][0] or path[j - 1][1] == path[j + 1][1]:
            dx, dy = ((a + b) / 2 for a, b in zip(before, after))
        else:
            dx, dy = (a + b for a, b in zip(before, after))
        points.append((x + dx, y + dy))
        hubs.append(point)
    return points, hubs


def simplify(points, centers, tolerance):
    """Drop sub-lane wiggles caused by small clearance changes on a straight rail."""
    if len(points) < 3:
        return points, centers
    keep = [0]
    for j in range(1, len(points) - 1):
        if centers[j - 1][0] != centers[j + 1][0] and centers[j - 1][1] != centers[j + 1][1]:
            keep.append(j)
    keep.append(len(points) - 1)
    spans = list(zip(keep, keep[1:]))
    while spans:
        lo, hi = spans.pop()
        if hi == lo + 1:
            continue
        a, b = points[lo], points[hi]
        dx, dy = b[0] - a[0], b[1] - a[1]
        err, j = max(
            (abs((points[k][0] - a[0]) * dy - (points[k][1] - a[1]) * dx), k)
            for k in range(lo + 1, hi)
        )
        if err > tolerance * dist(a, b):
            keep.append(j)
            spans.extend([(lo, j), (j, hi)])
    keep.sort()
    return [points[j] for j in keep], [centers[j] for j in keep]


def lens_delta(point, start, end, beta):
    """Pull toward the nearest violated disk of Wallinger et al.'s β-lens."""
    d = dist(start, end)
    if not beta or d == 0:
        return (0, 0)
    radius = d / (2 * beta)
    k = (1 - beta * beta) ** 0.5 / (2 * beta)
    mx, my = (a / 2 + b / 2 for a, b in zip(start, end))
    dx, dy = end[0] - start[0], end[1] - start[1]
    pushes = []
    for sign in (-1, 1):
        cx, cy = mx - sign * k * dy, my + sign * k * dx
        length = dist(point, (cx, cy))
        if length > radius:
            f = 1 - radius / length
            pushes.append(((cx - point[0]) * f, (cy - point[1]) * f))
    return min(pushes, key=lambda p: p[0] ** 2 + p[1] ** 2, default=(0, 0))


def straighten(routes, hubs, wires, boxes, beta, rails):
    """Move the lanes at a junction together. Keep socket leads and nodes fixed."""
    groups = defaultdict(list)
    for i, points in routes.items():
        for j in range(1, len(points) - 1):
            groups[hubs[i][j]].append((i, j))
    for step in range(4):
        for members in groups.values():
            fx = fy = 0
            locked = set()
            for i, j in members:
                pts, w = routes[i], wires[i]
                locked.update(rails[i, hubs[i][j]])
                dx, dy = lens_delta(pts[j], w.start, w.end, beta)
                weight = 1 - abs(2 * j / (len(pts) - 1) - 1)
                fx += dx * weight
                fy += dy * weight
            # Never bend an individual lane away from its parallel neighbors.
            if 0 in locked:
                fx = 0
            if 1 in locked:
                fy = 0
            size = (fx * fx + fy * fy) ** 0.5
            if size < 0.01:
                continue
            scale = min((step + 1) * 0.18 / len(members), 10 / size)
            updates = []
            for i, j in members:
                a, p, b = routes[i][j - 1 : j + 2]
                q = (p[0] + fx * scale, p[1] + fy * scale)
                if (
                    dist(a, q) + dist(q, b) >= dist(a, p) + dist(p, b)
                    or min(dist(a, q), dist(q, b)) < 12
                    or any(box.overlaps(a, q, 8) or box.overlaps(q, b, 8) for box in boxes.values())
                ):
                    break
                updates.append((i, j, q))
            else:
                for i, j, q in updates:
                    routes[i][j] = q


def distortion(routes, wires):
    ratios = []
    for i, pts in routes.items():
        w = wires[i]
        chain = [w.start, *pts, w.end]
        ratios.append(
            sum(dist(a, b) for a, b in zip(chain, chain[1:])) / max(1, dist(w.start, w.end))
        )
    return sum(ratios) / max(1, len(ratios))


def route(boxes, wires, options=Options()):
    """Return {wire index: reroute positions}, plus centerline statistics."""
    candidates = [i for i, w in enumerate(wires) if dist(w.start, w.end) >= options.minimum]
    if not candidates:
        return {}, {}
    grid = Grid(boxes, [wires[i] for i in candidates])
    paths = {}
    for i in sorted(candidates, key=lambda i: -dist(wires[i].start, wires[i].end)):
        w = wires[i]
        track = grid.shortest(w, options)
        if track:
            grid.load.update(edge(a, b) for a, b in zip(track, track[1:]))
            paths[i] = [w.start, *track, w.end]
    ranks = lane_orders(paths)
    offsets = lane_shifts(ranks, grid.capacity, options.spacing)
    routes, hubs = {}, {}
    for i, path in paths.items():
        shifts = [offsets[edge(a, b), i] for a, b in zip(path[1:-2], path[2:-1])]
        # Mitered corners and optional simplification can encroach on a
        # nearby obstacle. Retry tighter offsets before abandoning this path.
        wire = wires[i]
        for factor in (1.0, 0.75, 0.5, 0.25):
            scaled = [(x * factor, y * factor) for x, y in shifts]
            points, centers = waypoints(path[1:-1], scaled)
            points, centers = simplify(points, centers, min(5.0, options.spacing * 0.36) * factor)
            if any(
                (k != wire.source and box.overlaps(wire.start, points[0], 3))
                or (k != wire.target and box.overlaps(points[-1], wire.end, 3))
                or any(box.overlaps(a, b, 3) for a, b in zip(points, points[1:]))
                for k, box in boxes.items()
            ):
                continue
            routes[i], hubs[i] = points, centers
            break
    raw = distortion(routes, wires)
    if options.beta:
        rails = defaultdict(set)
        for (a, b), order in ranks.items():
            if len(order) > 1:
                axis = 0 if a[0] == b[0] else 1
                for i in order:
                    rails[i, a].add(axis)
                    rails[i, b].add(axis)
        straighten(routes, hubs, wires, boxes, options.beta, rails)
    total = sum(dist(*key) * n for key, n in grid.load.items())
    return routes, dict(
        raw=raw,
        refined=distortion(routes, wires),
        ink=sum(dist(*key) for key in grid.load),
        length=total,
        peak=max(grid.load.values(), default=0),
        missed=len(candidates) - len(routes),
    )


def elbow_offsets(paths, boxes, fixed, amount, spacing):
    """Give near-vertical links horizontal run for Blender's native Bézier handles.

    Paths include sockets. Slide corners along adjacent horizontal segments;
    leave room for the opposite corner and never move a grip or socket.
    """
    offsets = {}
    if not amount:
        return offsets
    verticals = []
    for i, points in enumerate(paths):
        for j, (a, b) in enumerate(zip(points, points[1:])):
            if abs(b[0] - a[0]) <= 0.35 * abs(b[1] - a[1]):
                verticals.append(
                    (i, j, min(a[0], b[0]), max(a[0], b[0]), min(a[1], b[1]), max(a[1], b[1]))
                )
    bends = []
    for i, points in enumerate(paths):
        for j in range(1, len(points) - 1):
            if (i, j) in fixed:
                continue
            x, y = points[j]
            for sign in (-1, 1):
                # Move toward the horizontal neighbor, away from the vertical one.
                hx, hy = points[j + sign]
                vx, vy = points[j - sign]
                height = abs(vy - y)
                run = sign * (hx - x)
                if height < 16 or abs(vx - x) > height * 0.35 or run < max(18, 1.5 * abs(hy - y)):
                    continue
                limit = min(155, height * 0.80, run * 0.44)
                # Shrinking the horizontal span is safe. The vertical link now
                # sweeps a wider rectangle, bounded by the nearest obstacle.
                for box in boxes.values():
                    if box.top + 6 <= min(y, vy) or box.bottom - 6 >= max(y, vy):
                        continue
                    if box.right + 6 <= min(x, vx):
                        if sign < 0:
                            limit = min(limit, x - box.right - 6)
                    elif box.left - 6 >= max(x, vx):
                        if sign > 0:
                            limit = min(limit, box.left - x - 6)
                    else:
                        limit = 0
                        break
                bends.append((x, y, sign, 1 if vy > y else -1, limit, i, j))
                break

    # Adjacent lanes turning the same way should have equal handle lengths.
    # Propagate the tightest clearance across each run of neighboring elbows.
    bends.sort()
    groups = []
    reach = spacing * 1.6
    for k, (x, y, sign, up, limit, i, j) in enumerate(bends):
        group = {k}
        for n in range(k - 1, -1, -1):
            px, py, ps, pu, *_ = bends[n]
            if x - px > reach:
                break
            if ps == sign and pu == up and abs(y - py) <= reach:
                group.update(groups[n])
        groups.append(group)
        for n in group:
            groups[n] = group
    for k, group in enumerate(groups):
        if k != min(group):
            continue
        limit = min(bends[n][4] for n in group)
        # A parallel run that continues straight through a fork needs its own
        # space. Reserve half the gap for that run, unless it bends with us.
        own = {(bends[n][5], bends[n][6] - int(bends[n][2] > 0)) for n in group}
        for n in group:
            x, y, sign, _, _, i, j = bends[n]
            vx, vy = paths[i][j - sign]
            for other, seg, left, right, low, high in verticals:
                if high <= min(y, vy) or low >= max(y, vy) or (other, seg) in own:
                    continue
                gap = left - max(x, vx) if sign > 0 else min(x, vx) - right
                if gap > 0:
                    limit = min(limit, gap * 0.44)
        shift = limit * amount
        for n in group:
            _, _, sign, _, _, i, j = bends[n]
            offsets[i, j] = sign * shift
    return offsets
