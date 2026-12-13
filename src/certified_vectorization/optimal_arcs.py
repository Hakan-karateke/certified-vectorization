"""Node-constrained minimum-piece line + circular-arc ring for a closed pixel boundary.

Class: the nodes of the ring are a subsequence of P; between two consecutive chosen
nodes a, b the piece is either the segment [a, b] or a small circular arc from a to b
with bulge β = tan(θ/4), 0 < |β| ≤ β_max < 1 (θ the signed central angle). A piece
is valid if **all nodes** of the sub-chain it skips are within τ of the piece.
β = 0 is the segment; in that case the criterion equals the chord-capsule criterion,
so the class contains the node-constrained polygons. Arcs skip at most max_span nodes.

Method: the small arcs through a and b foliate the disc with diameter [a, b]
monotonically in β. Hence for a node p the set of β satisfying dist(p, arc_β) ≤ τ
is an interval, and its finite endpoints are the bulge values of the two circles
through a and b tangent to the circle (p, τ) (a closed-form quadratic
equation). A pair (a, b) is valid if the intervals of all intermediate nodes
intersect. The intervals are found in float64 for a **superset** of τ; after the
shortest tour is chosen every piece is re-checked with exact rational
arithmetic. If a check fails the piece is removed from the graph and the tour is searched again.
The length of the first tour is a proven lower bound; if the verified tour has the same
length the result is optimal in this class.

Nodes must be at most `spacing` apart along the chain (dense_nodes):
the criterion checks only nodes, so an arc may drift freely away from a long
edge with sparse nodes. Continuous Hausdorff error and topology must be proven
separately by an independent certificate.
"""

from fractions import Fraction as Q

import numpy as np

from .curves import new_piece
from .models import Boundary, CurvePiece
from .optimal_polygon import _best_cycle, _edge_exact, _shortcut_steps

BETA_MAX = 0.999
_MARGIN = 1e-6
_BETA_MARGIN = 1e-9
_LINE_BETA = 1e-7


def dense_nodes(boundary: Boundary, spacing: float = 0.5) -> np.ndarray:
    """Returns the ring vertices and the interior points of each edge at most `spacing` apart."""
    if not np.isfinite(spacing) or spacing <= 0:
        raise ValueError("Node spacing must be positive and finite.")
    vertices = np.asarray(boundary.vertices, dtype=float)
    rows = []
    for a, b in zip(vertices, np.roll(vertices, -1, axis=0), strict=True):
        parts = max(1, int(np.ceil(np.hypot(*(b - a)) / spacing - 1e-9)))
        rows.append(a + (b - a) * (np.arange(parts) / parts)[:, None])
    return np.concatenate(rows)


def _arc_distance(xi: np.ndarray, eta: np.ndarray, h: np.ndarray, beta: np.ndarray) -> np.ndarray:
    """Distance from the local point (ξ, η) to the bulge-β arc; the direction of β is +η."""
    ends = np.hypot(np.abs(xi) - h, eta)
    straight = np.abs(beta) < _LINE_BETA
    safe = np.where(straight, 1.0, beta)
    t = h * (safe * safe - 1) / (2 * safe)
    radius = h * (1 + safe * safe) / (2 * np.abs(safe))
    rho = np.hypot(xi, eta - t)
    inside = np.sign(safe) * (eta - t) * radius >= rho * np.abs(t)
    with np.errstate(divide="ignore", invalid="ignore"):
        # If the point is at the circle centre and the radius is zero, 0/0 occurs; that branch is not selected.
        radial = np.abs(xi * xi + eta * eta - h * h - 2 * eta * t) / (rho + radius)
    curved = np.where(inside, radial, ends)
    flat = np.where(np.abs(xi) <= h, np.abs(eta), ends)
    return np.where(straight, flat, curved)


def _bulge_intervals(
    a: np.ndarray, b: np.ndarray, points: np.ndarray, tolerance: float
) -> tuple[np.ndarray, np.ndarray]:
    """For each pair (a_n, b_n), the common valid β interval [lo, hi] of the intermediate nodes.

    a, b: (N, 2); points: (N, P, 2). lo > hi is an empty interval. Since the result is
    computed for τ + margin, it is a superset of the true valid set.
    """
    tol = tolerance + _MARGIN
    u = b - a
    length = np.hypot(u[:, 0], u[:, 1])
    safe = np.maximum(length, 1e-300)
    along = u / safe[:, None]
    right = np.stack([along[:, 1], -along[:, 0]], axis=1)
    rel = points - ((a + b) / 2)[:, None, :]
    xi = (rel * along[:, None, :]).sum(2)
    eta = (rel * right[:, None, :]).sum(2)
    h = (length / 2)[:, None] + np.zeros_like(xi)
    with np.errstate(divide="ignore", invalid="ignore", over="ignore"):
        big = xi * xi + eta * eta - h * h - tol * tol
        qa = big * big - 4 * tol * tol * h * h
        half = 2 * big * eta
        qc = 4 * (eta * eta - tol * tol)
        disc = half * half - qa * qc
        root = np.sqrt(np.maximum(disc, 0.0))
        q = -(half + np.where(half >= 0, root, -root))
        k1, k2 = q / qa, qc / q
        x1, x2 = k1 * h, k2 * h
        b1 = np.where(np.isinf(x1), np.sign(x1), x1 / (1 + np.sqrt(1 + x1 * x1)))
        b2 = np.where(np.isinf(x2), np.sign(x2), x2 / (1 + np.sqrt(1 + x2 * x2)))
    real = disc >= 0
    b1 = np.clip(np.where(real & np.isfinite(b1), b1, 0.0), -BETA_MAX, BETA_MAX)
    b2 = np.clip(np.where(real & np.isfinite(b2), b2, 0.0), -BETA_MAX, BETA_MAX)
    first, second = np.minimum(b1, b2), np.maximum(b1, b2)
    low = _arc_distance(xi, eta, h, (first - BETA_MAX) / 2) <= tol
    middle = _arc_distance(xi, eta, h, (first + second) / 2) <= tol
    high = _arc_distance(xi, eta, h, (second + BETA_MAX) / 2) <= tol
    lo = np.where(low, -BETA_MAX, np.where(middle, first, np.where(high, second, np.inf)))
    hi = np.where(high, BETA_MAX, np.where(middle, second, np.where(low, first, -np.inf)))
    near = np.hypot(np.abs(xi) - h, eta) <= tol
    lo = np.where(near, -BETA_MAX, lo) - _BETA_MARGIN
    hi = np.where(near, BETA_MAX, hi) + _BETA_MARGIN
    lo, hi = lo.max(1), hi.min(1)
    empty = length <= 0
    return np.where(empty, np.inf, lo), np.where(empty, -np.inf, hi)


def _arc_steps(
    points: np.ndarray,
    tolerance: float,
    max_span: int,
    lines: list[np.ndarray],
    probe: int = 12,
    refine: int = 64,
    full_below: int = 128,
) -> tuple[np.ndarray, np.ndarray]:
    """valid[d-1, i]: p_i → p_{i+d} may be a τ⁺-valid small arc (superset).

    An evenly spaced subset of the intermediate nodes is tested (first `probe`, then
    `refine` nodes for those that pass); fewer constraints give a larger set, so the result
    is a superset of the true valid set. Pairs skipping at most `full_below` nodes are
    tested here against all intermediate nodes and marked in the second returned
    matrix; the full check of longer pairs is done during the tour search, only
    where they are used. Pairs whose segment is already valid are skipped: β = 0
    lies in the same interval and does not change the tour length.
    """
    m = len(points)
    depth = max(0, min(max_span, m - 1))
    valid = np.zeros((depth, m), dtype=bool)
    complete = np.zeros((depth, m), dtype=bool)
    straight = np.zeros((depth + 1, m), dtype=bool)
    for i, steps in enumerate(lines):
        straight[steps[steps <= depth], i] = True
    for d in range(2, depth + 1):
        index = np.flatnonzero(~straight[d])
        if not len(index):
            continue
        target = points[(index + d) % m]
        count = min(d - 1, probe)
        offsets = np.unique(np.round(np.linspace(1, d - 1, count)).astype(int))
        lo, hi = _bulge_intervals(
            points[index], target, points[(index[:, None] + offsets[None, :]) % m], tolerance
        )
        row = np.zeros(m, dtype=bool)
        row[index] = lo <= hi
        target = points[(np.arange(m) + d) % m]
        stages = [d - 1] if d <= full_below else [refine] if refine > probe else []
        if d <= full_below and refine > probe and d - 1 > 2 * refine:
            stages = [refine, d - 1]
        for stage in stages:
            if stage <= len(offsets):
                continue
            # Pairs passing the sparse pre-filter are re-tested with a denser subset.
            passing = np.flatnonzero(row)
            every = np.unique(np.round(np.linspace(1, d - 1, min(d - 1, stage))).astype(int))
            offsets = every
            chunk = max(1, 40000 // len(every))
            for k in range(0, len(passing), chunk):
                part = passing[k : k + chunk]
                lo, hi = _bulge_intervals(
                    points[part],
                    target[part],
                    points[(part[:, None] + every[None, :]) % m],
                    tolerance,
                )
                row[part] = lo <= hi
        valid[d - 1] = row
        complete[d - 1] = len(offsets) == d - 1
    return valid, complete


def _layered_cycle(valid: np.ndarray, start: int, limit: int) -> list[int] | None:
    """Breadth-first search for the minimum-piece path making one full tour from start.

    valid[d-1, i] is the step matrix. Each position is expanded once; tours longer
    than `limit` pieces are not searched. Returns None if there is no tour, and an
    empty list if a tour with fewer than three pieces exists (the caller then falls back to the full layered path).
    """
    depth, m = valid.shape
    parent = np.full(m + 1, -1, dtype=np.int64)
    seen = np.zeros(m + 1, dtype=bool)
    seen[0] = True
    frontier = np.array([0], dtype=np.int64)
    for count in range(1, limit + 1):
        steps, source = np.nonzero(valid[:, (start + frontier) % m])
        target = frontier[source] + steps + 1
        keep = target <= m
        target, origin = target[keep], frontier[source[keep]]
        fresh = ~seen[target]
        target, origin = target[fresh], origin[fresh]
        if not len(target):
            return None
        parent[target] = origin
        fresh = np.zeros(m + 1, dtype=bool)
        fresh[target] = True
        frontier = np.flatnonzero(fresh)
        seen[frontier] = True
        if seen[m]:
            if count < 3:
                # Tour with fewer than three pieces: breadth-first search cannot see the three-piece one.
                return []
            path, position = [], m
            while position:
                position = int(parent[position])
                path.append(position)
            return [(start + q) % m for q in path[::-1]]
        frontier = frontier[frontier < m]
    return None


def _fast_cycle(valid: np.ndarray) -> list[int] | None:
    """Finds the minimum-piece closed tour (increasing node order) in the step matrix.

    Every tour visits a node of the window that no step can jump over.
    For each window node a cheap lower bound is computed: the number of steps
    needed to complete a tour by jumping with the prefix maximum of the farthest
    position reachable in one step from positions q ≤ p is no larger than any tour
    through that node. The layered search starts from the smallest lower bound and is
    skipped at nodes whose lower bound is not smaller than the best tour so far. For very
    small rings with tours of fewer than three pieces, the layered path in optimal_polygon is used.
    """
    depth, m = valid.shape
    reach = np.where(valid.any(0), depth - np.argmax(valid[::-1], axis=0), 0)
    if not reach.all():
        return None
    window = np.ones(m, dtype=np.int64)
    for k in range(1, int(reach.max()) + 1):
        window = np.maximum(window, 1 + np.roll(reach, k) - k)
    first = int(np.argmin(window))
    starts = (first + np.arange(int(window[first]))) % m
    unrolled = np.arange(2 * m)
    hull = np.maximum.accumulate(unrolled + reach[unrolled % m])
    position = starts.copy()
    bound = np.zeros(len(starts), dtype=np.int64)
    while True:
        active = position < starts + m
        if not active.any():
            break
        position[active] = hull[position[active]]
        bound[active] += 1
    bound = np.maximum(bound, 3)
    best = None
    short = False
    for k in np.argsort(bound, kind="stable"):
        if best is not None and bound[k] >= len(best):
            break
        limit = m if best is None else len(best) - 1
        cycle = _layered_cycle(valid, int(starts[k]) % m, limit)
        if cycle:
            best = cycle
        elif cycle is not None:
            short = True
    if best is None or short:
        exact = _best_cycle([np.flatnonzero(valid[:, i]) + 1 for i in range(m)], m)
        if best is None or (exact is not None and len(exact) < len(best)):
            return exact
    return sorted(best)


def arc_exact(points: np.ndarray, i: int, d: int, bulge: float, tolerance: float) -> bool:
    """Tests the distance of the arc p_i → p_{i+d} to all intermediate nodes with exact arithmetic."""
    m = len(points)
    beta = Q(float(bulge))
    a = tuple(Q(float(x)) for x in points[i])
    b = tuple(Q(float(x)) for x in points[(i + d) % m])
    if a == b or not 0 < abs(beta) < 1:
        return False
    limit = Q(float(tolerance)) ** 2
    # A positive bulge bulges to the right, the centre is on the left: midpoint + (1-β²)/(4β) · j,
    # j = (a_y-b_y, b_x-a_x) left normal (length |ab|).
    factor = (1 - beta * beta) / (4 * beta)
    c = (
        (a[0] + b[0]) / 2 + factor * (a[1] - b[1]),
        (a[1] + b[1]) / 2 + factor * (b[0] - a[0]),
    )
    ca = (a[0] - c[0], a[1] - c[1])
    cb = (b[0] - c[0], b[1] - c[1])
    radius = ca[0] * ca[0] + ca[1] * ca[1]
    turn = ca[0] * cb[1] - ca[1] * cb[0]
    sign = 1 if turn > 0 else -1
    for k in range(1, d):
        p = tuple(Q(float(x)) for x in points[(i + k) % m])
        cp = (p[0] - c[0], p[1] - c[1])
        first = (ca[0] * cp[1] - ca[1] * cp[0]) * sign
        second = (cp[0] * cb[1] - cp[1] * cb[0]) * sign
        if first >= 0 and second >= 0:
            rho = cp[0] * cp[0] + cp[1] * cp[1]
            gap = rho + radius - limit
            if gap > 0 and gap * gap > 4 * rho * radius:
                return False
        else:
            da = (p[0] - a[0]) ** 2 + (p[1] - a[1]) ** 2
            db = (p[0] - b[0]) ** 2 + (p[1] - b[1]) ** 2
            if min(da, db) > limit:
                return False
    return True


def _segment_area(a: np.ndarray, b: np.ndarray, beta: float) -> float:
    """Signed area between the chord a→b and the arc of bulge beta (positive bulges right)."""
    if not beta:
        return 0.0
    chord = float(np.hypot(*(b - a)))
    theta = 4.0 * np.arctan(abs(beta))
    radius = chord / (2.0 * np.sin(theta / 2.0))
    return float(np.sign(beta)) * radius * radius / 2.0 * (theta - np.sin(theta))


def _choose_bulge(points: np.ndarray, i: int, d: int, tolerance: float) -> float | None:
    """Midpoint of the admissible bulge interval if that arc passes the exact test, else None."""
    m = len(points)
    inner = points[(i + np.arange(1, d)) % m][None, :, :]
    ends = points[[i]], points[[(i + d) % m]]
    lo, hi = _bulge_intervals(*ends, inner, tolerance)
    if lo[0] > hi[0]:
        return None
    safe_lo, safe_hi = _bulge_intervals(*ends, inner, tolerance - 2 * _MARGIN)
    if safe_lo[0] <= safe_hi[0]:
        lo, hi = safe_lo, safe_hi
    beta = float((lo[0] + hi[0]) / 2)
    if abs(beta) >= _LINE_BETA and arc_exact(points, i, d, beta, tolerance):
        return beta
    return None


def _two_piece_ring(
    points: np.ndarray,
    tolerance: float,
    candidates: np.ndarray,
    lines: np.ndarray,
    attempts: int = 64,
) -> tuple[bool, dict | None]:
    """Searches a closed ring of two pieces p_i → p_j → p_i with at least one arc.

    candidates[d-1, i] marks pieces of the superset graph (allowed lines and arcs,
    including pieces rejected in exact arithmetic); lines marks the straight ones.
    Two pieces on the same chord meet only at its end points unless they coincide,
    so the ring is simple if its signed area is non-zero; it must also have the
    orientation of the node sequence. Returns (exists in the superset, verified ring).
    """
    m = len(points)
    depth = candidates.shape[0]
    orientation = np.sign(
        np.sum(points[:, 0] * np.roll(points[:, 1], -1) - np.roll(points[:, 0], -1) * points[:, 1])
    )
    exists = False
    tried = 0
    for d in range(1, depth + 1):
        e = m - d
        if e < d or e > depth:
            continue
        first = candidates[d - 1]
        second = np.roll(candidates[e - 1], -d)
        straight = lines[d - 1] & np.roll(lines[e - 1], -d)
        for i in np.flatnonzero(first & second & ~straight):
            exists = True
            if tried >= attempts:
                return exists, None
            tried += 1
            j = (i + d) % m
            bulges = []
            for start, span in ((int(i), d), (int(j), e)):
                beta = None
                if lines[span - 1, start] and _edge_exact(points, start, span, tolerance):
                    beta = 0.0
                if beta is None:
                    beta = _choose_bulge(points, start, span, tolerance)
                bulges.append(beta)
            if None in bulges or not any(bulges):
                continue
            area = _segment_area(points[i], points[j], bulges[0]) + _segment_area(
                points[j], points[i], bulges[1]
            )
            if abs(area) < 1e-9 or np.sign(area) != orientation:
                continue
            nodes, order = [int(i), int(j)], [bulges[0], bulges[1]]
            if j < i:
                nodes, order = [int(j), int(i)], [bulges[1], bulges[0]]
            return exists, {"nodes": nodes, "bulges": order}
    return exists, None


def min_piece_ring(
    points: np.ndarray,
    tolerance: float,
    max_span: int = 512,
    max_repairs: int = 200,
    radius: int = 24,
    forbidden: set[tuple[int, int]] | None = None,
    graph: dict | None = None,
    two_pieces: bool = False,
) -> dict:
    """Finds the minimum-piece line + arc ring on an ordered closed node sequence.

    two_pieces: also admit rings of two pieces (at least one of them an arc);
    otherwise every ring has at least three pieces, as in the polygon class.

    forbidden: (start node, step) pieces removed from the graph (clearance
    repair). If given, the lower bound is valid only for this restricted class.
    graph: candidate graph cache for repeated calls with the same nodes and tolerance.

    Returns:
        nodes: chosen node indices (increasing); bulges: bulge value of the piece
        nodes[k] → nodes[k+1] (0 for a segment); piece_count; arc_count;
        lower_bound: proven lower bound for τ; optimal: piece_count == lower_bound;
        pruned: number of pieces found invalid when checked against all intermediate nodes
        (not affecting the lower bound); repairs: number of pieces that looked valid in the
        superset but could not be verified in exact arithmetic; the lower bound is computed
        on the superset graph that also contains those pieces.
    """
    points = np.asarray(points, dtype=float)
    m = len(points)
    if m < 3 or points.shape != (m, 2) or not np.isfinite(points).all():
        raise ValueError("Min-# search requires at least three finite plane points.")
    if not np.isfinite(tolerance) or tolerance <= 0:
        raise ValueError("Min-# tolerance must be positive and finite.")
    if graph is not None and graph.get("key") == (m, float(tolerance), max_span):
        # Same nodes and tolerance: reuse the candidate graph and every exact
        # check made so far (removals are proofs of invalidity and stay valid).
        lines, arcs, verified, rejected = (
            graph[k] for k in ("lines", "arcs", "verified", "rejected")
        )
        line_ok, chosen, reach = graph["line_ok"], graph["chosen"], graph["reach"]
    else:
        line_steps = _shortcut_steps(points, tolerance)
        # At tight tolerance there are many spurious feasible pairs and pre-filtering is cheap; at loose
        # tolerance there are many long true arcs and testing only the used ones is cheap.
        # This choice only affects run time: both paths start from the same superset.
        eager = tolerance < 1.5
        arcs_valid, arcs_complete = _arc_steps(
            points,
            tolerance,
            max_span,
            line_steps,
            refine=64 if eager else 0,
            full_below=256 if eager else 0,
        )
        depth = max([len(arcs_valid), *(int(steps[-1]) for steps in line_steps if len(steps))])
        lines = np.zeros((depth, m), dtype=bool)
        for i, steps in enumerate(line_steps):
            lines[steps - 1, i] = True
        arcs = np.zeros((depth, m), dtype=bool)
        arcs[: len(arcs_valid)] = arcs_valid & ~lines[: len(arcs_valid)]
        verified = np.zeros_like(arcs)
        verified[: len(arcs_valid)] = arcs_complete
        rejected = np.zeros_like(arcs)
        line_ok: dict[tuple[int, int], bool] = {}
        chosen: dict[tuple[int, int], float | None] = {}
        reach = len(arcs_valid)
        if graph is not None:
            graph.clear()
            graph.update(
                key=(m, float(tolerance), max_span),
                lines=lines,
                arcs=arcs,
                verified=verified,
                rejected=rejected,
                line_ok=line_ok,
                chosen=chosen,
                reach=reach,
            )
    allowed = np.ones_like(arcs)
    for i, d in forbidden or ():
        if 2 <= d <= len(allowed):
            allowed[d - 1, i % m] = False

    def verify_block(i: int, d: int) -> int:
        """Tests candidate arcs around (i, d) against all intermediate nodes; returns the number dropped."""
        removed = 0
        offsets = np.arange(-radius, radius + 1)
        for step in range(max(2, d - 2 * radius), min(reach, d + 2 * radius) + 1):
            # Start i+s, end i+d+e: step = d + e - s, |s|, |e| ≤ radius.
            shift = offsets[np.abs(step - d + offsets) <= radius]
            index = (i + shift) % m
            index = index[arcs[step - 1, index] & ~verified[step - 1, index]]
            if not len(index):
                continue
            inner = points[(index[:, None] + np.arange(1, step)[None, :]) % m]
            lo, hi = _bulge_intervals(points[index], points[(index + step) % m], inner, tolerance)
            verified[step - 1, index] = True
            bad = index[lo > hi]
            arcs[step - 1, bad] = False
            removed += len(bad)
        return removed

    lower = None
    repairs = int(rejected.sum())
    pruned = 0
    while True:
        cycle = _fast_cycle((lines | arcs) & allowed)
        if cycle is None:
            raise ValueError("No closed tour found in the min-# graph.")
        if not repairs:
            # Only provably invalid pieces were removed: the graph is still a superset.
            lower = len(cycle)
        failed = False
        bulges = []
        for i, j in zip(cycle, cycle[1:] + cycle[:1], strict=True):
            d = (j - i) % m or m
            key = (i, d)
            if lines[d - 1, i]:
                if key not in line_ok:
                    line_ok[key] = _edge_exact(points, i, d, tolerance)
                if line_ok[key]:
                    bulges.append(0.0)
                    continue
                lines[d - 1, i] = False
                rejected[d - 1, i] = True
                repairs += 1
                failed = True
                continue
            if not verified[d - 1, i]:
                pruned += verify_block(i, d)
            if not arcs[d - 1, i]:
                failed = True
                continue
            if key not in chosen:
                inner = points[(i + np.arange(1, d)) % m][None, :, :]
                ends = points[[i]], points[[(i + d) % m]]
                lo, hi = _bulge_intervals(*ends, inner, tolerance)
                if lo[0] > hi[0]:
                    chosen[key] = None
                else:
                    safe_lo, safe_hi = _bulge_intervals(*ends, inner, tolerance - 2 * _MARGIN)
                    if safe_lo[0] <= safe_hi[0]:
                        lo, hi = safe_lo, safe_hi
                    beta = float((lo[0] + hi[0]) / 2)
                    good = abs(beta) >= _LINE_BETA and arc_exact(points, i, d, beta, tolerance)
                    chosen[key] = beta if good else 0.0
            if chosen[key]:
                bulges.append(chosen[key])
                continue
            arcs[d - 1, i] = False
            failed = True
            if chosen[key] is None:
                pruned += 1
            else:
                rejected[d - 1, i] = True
                repairs += 1
        if not failed:
            break
        if repairs > max_repairs:
            raise ValueError("Line + arc tour could not be verified in exact arithmetic.")
    while repairs:
        # The lower bound is searched on the superset graph that also contains pieces rejected in
        # exact arithmetic; only arcs shown invalid against all intermediate nodes are removed.
        bound = _fast_cycle((lines | arcs | rejected) & allowed)
        changed = False
        for i, j in zip(bound, bound[1:] + bound[:1], strict=True):
            d = (j - i) % m or m
            if lines[d - 1, i] or rejected[d - 1, i]:
                continue
            if not verified[d - 1, i]:
                pruned += verify_block(i, d)
            changed |= not arcs[d - 1, i]
        if not changed:
            lower = len(bound)
            break
    if two_pieces and len(cycle) > 2:
        # Rings of two pieces (at least one arc) are admitted as well; the search above
        # only sees tours of three or more pieces.
        exists, ring = _two_piece_ring(
            points, tolerance, (lines | arcs | rejected) & allowed, lines
        )
        if ring is not None:
            cycle, bulges, lower = ring["nodes"], ring["bulges"], 2
        elif exists:
            lower = 2
    return {
        "nodes": cycle,
        "bulges": bulges,
        "piece_count": len(cycle),
        "arc_count": sum(1 for beta in bulges if beta),
        "lower_bound": int(lower),
        "optimal": len(cycle) == lower,
        "repairs": repairs,
        "pruned": pruned,
        "node_count": m,
        "tolerance": float(tolerance),
        "max_span": int(max_span),
    }


def line_arc_pieces(
    points: np.ndarray, result: dict, boundary_id: int, component_id: int
) -> list[CurvePiece]:
    """Converts a min_piece_ring result into line and rational circular-arc pieces."""
    nodes = result["nodes"]
    pieces = []
    for i, j, beta in zip(nodes, nodes[1:] + nodes[:1], result["bulges"], strict=True):
        a, b = points[i].tolist(), points[j].tolist()
        if beta:
            # In the rational_arcs contract a positive bulge bulges to the right of a→b.
            params = {"arc": {"a": a, "b": b, "bulge": float(beta)}}
            pieces.append(new_piece("circle", params, [0.0, 1.0], boundary_id, component_id))
        else:
            pieces.append(
                new_piece("line", {"a": a, "b": b}, [0.0, 1.0], boundary_id, component_id)
            )
    return pieces


def _ring_job(job: tuple) -> dict:
    points, tolerance, max_span, *rest = job
    return min_piece_ring(points, tolerance, max_span, two_pieces=bool(rest and rest[0]))


def min_piece_boundaries(
    boundaries: list[Boundary],
    tolerance: float,
    components: list[int],
    spacing: float = 0.5,
    max_span: int = 512,
    workers: int = 1,
    two_pieces: bool = False,
) -> tuple[list[CurvePiece], dict]:
    """Solves all rings separately; no contact or clearance constraint is applied.

    Since the rings are independent of each other they are solved in separate processes
    when workers > 1; the result (nodes, bulges) is bit-identical to the sequential solution.
    """
    pieces: list[CurvePiece] = []
    point_sets = [dense_nodes(boundary, spacing) for boundary in boundaries]
    jobs = [(points, tolerance, max_span, two_pieces) for points in point_sets]
    if workers > 1 and len(jobs) > 1:
        from concurrent.futures import ProcessPoolExecutor

        # Longest rings are submitted first; results are collected in the original order.
        order = sorted(range(len(jobs)), key=lambda k: -len(point_sets[k]))
        with ProcessPoolExecutor(min(workers, len(jobs))) as pool:
            futures = {k: pool.submit(_ring_job, jobs[k]) for k in order}
            rings = [futures[k].result() for k in range(len(jobs))]
    else:
        rings = [_ring_job(job) for job in jobs]
    for index, (points, result) in enumerate(zip(point_sets, rings, strict=True)):
        pieces.extend(line_arc_pieces(points, result, index, components[index]))
    return pieces, {
        "piece_count": sum(r["piece_count"] for r in rings),
        "arc_count": sum(r["arc_count"] for r in rings),
        "lower_bound": sum(r["lower_bound"] for r in rings),
        "optimal": all(r["optimal"] for r in rings),
        "repairs": sum(r["repairs"] for r in rings),
        "pruned": sum(r["pruned"] for r in rings),
        "node_spacing": spacing,
        "max_span": max_span,
        "rings": rings,
    }


def joint_kinks(points: np.ndarray, nodes: list[int], bulges: list[float]) -> np.ndarray:
    """Returns the tangent turns (radians, (-π, π]) between consecutive pieces.

    An arc with bulge β turns by -α at its start and +α at its end relative to its chord;
    α = 2·atan β, and since positive β bulges to the right the angle is clockwise. The k-th
    value is the turn between the end of piece k and the start of piece k+1.
    """
    ends = points[nodes]
    chord = np.roll(ends, -1, axis=0) - ends
    direction = np.arctan2(chord[:, 1], chord[:, 0])
    alpha = 2 * np.arctan(np.asarray(bulges, dtype=float))
    turn = (np.roll(direction, -1) - np.roll(alpha, -1)) - (direction + alpha)
    return (turn + np.pi) % (2 * np.pi) - np.pi


def smooth_joints(
    points: np.ndarray, result: dict, tolerance: float, corner: float = np.radians(30)
) -> dict:
    """Reduces tangent breaks by changing arc bulges within their valid intervals.

    Nodes, piece count and segments are unchanged; only the β value of arcs is
    re-chosen within the interval [lo, hi] valid for all intermediate nodes. In terms of
    α = 2·atan β the turn at each join is linear, so this is a box-constrained least
    squares problem. Turns larger than `corner` count as true corners and are
    removed from the objective. Every new arc is re-checked with exact arithmetic; an
    arc failing the check reverts to its old value. The result is returned as a new record.
    """
    from scipy.optimize import lsq_linear

    points = np.asarray(points, dtype=float)
    m = len(points)
    nodes = list(result["nodes"])
    bulges = [float(b) for b in result["bulges"]]
    count = len(nodes)
    before = joint_kinks(points, nodes, bulges)
    arcs = [k for k, beta in enumerate(bulges) if beta]
    if not arcs:
        return {**result, "kinks_before": before.tolist(), "kinks_after": before.tolist()}
    lower, upper = np.zeros(count), np.zeros(count)
    for k in arcs:
        i = nodes[k]
        d = (nodes[(k + 1) % count] - i) % m or m
        lo, hi = _bulge_intervals(
            points[[i]],
            points[[(i + d) % m]],
            points[(i + np.arange(1, d)) % m][None, :, :],
            tolerance - 2 * _MARGIN,
        )
        # If the interval is empty (at the boundary) the arc is left as is.
        low = min(float(lo[0]), bulges[k]) if lo[0] <= hi[0] else bulges[k]
        high = max(float(hi[0]), bulges[k]) if lo[0] <= hi[0] else bulges[k]
        lower[k], upper[k] = 2 * np.arctan(low), 2 * np.arctan(high)
    ends = points[nodes]
    chord = np.roll(ends, -1, axis=0) - ends
    direction = np.arctan2(chord[:, 1], chord[:, 0])
    base = (np.roll(direction, -1) - direction + np.pi) % (2 * np.pi) - np.pi
    # turn_k = base_k - α_k - α_{k+1}; only non-corner joins are in the objective.
    rows = np.flatnonzero(np.abs(before) < corner)
    matrix = np.zeros((len(rows), len(arcs)))
    column = {k: c for c, k in enumerate(arcs)}
    for r, k in enumerate(rows):
        for piece in (k, (k + 1) % count):
            if piece in column:
                matrix[r, column[piece]] += 1.0
    alpha = 2 * np.arctan(np.asarray(bulges))
    if len(rows):
        span = np.maximum(upper[arcs] - lower[arcs], 1e-12)
        solved = lsq_linear(matrix, base[rows], bounds=(lower[arcs] - 1e-15, lower[arcs] + span))
        alpha[arcs] = np.clip(solved.x, lower[arcs], upper[arcs])
    smoothed = list(bulges)
    for k in arcs:
        beta = float(np.tan(alpha[k] / 2))
        i = nodes[k]
        d = (nodes[(k + 1) % count] - i) % m or m
        if abs(beta) >= _LINE_BETA and arc_exact(points, i, d, beta, tolerance):
            smoothed[k] = beta
    after = joint_kinks(points, nodes, smoothed)
    if np.abs(after[rows]).sum() > np.abs(before[rows]).sum():
        smoothed, after = bulges, before
    return {
        **result,
        "bulges": smoothed,
        "kinks_before": before.tolist(),
        "kinks_after": after.tolist(),
    }


def _leaves_together(
    first, second, node: tuple, cosine: float = float(np.cos(np.radians(3)))
) -> bool:
    """True when two sampled pieces leave their common node within 3 degrees."""
    directions = []
    for line in (first, second):
        coords = np.asarray(line.coords)
        ordered = coords if np.allclose(coords[0], node, atol=1e-9) else coords[::-1]
        step = ordered[1] - ordered[0]
        length = np.linalg.norm(step)
        if not length:
            return False
        directions.append(step / length)
    return float(directions[0] @ directions[1]) > cosine


def piece_conflicts(
    rings: list[tuple[np.ndarray, dict]], clearance: float = 0.25, samples: int = 24
) -> set[tuple[int, int, int]]:
    """Pieces that violate the clearance or cross another piece.

    rings: (points, min_piece_ring result) per boundary. Two non-adjacent
    pieces conflict when their sampled distance is below `clearance`; two
    adjacent pieces of a ring conflict when they meet anywhere other than their
    common node. Returns {(ring, start node, span)}. This is only a search
    heuristic: the independent certificate decides validity.
    """
    import shapely

    lines, keys, owners = [], [], []
    for r, (points, result) in enumerate(rings):
        nodes, m = result["nodes"], len(points)
        count = len(nodes)
        for k, (i, j, beta) in enumerate(
            zip(nodes, nodes[1:] + nodes[:1], result["bulges"], strict=True)
        ):
            d = (j - i) % m or m
            a, b = points[i], points[j]
            t = np.linspace(0, 1, samples if beta else 2)
            if beta:
                piece = new_piece(
                    "circle",
                    {"arc": {"a": a.tolist(), "b": b.tolist(), "bulge": float(beta)}},
                    [0.0, 1.0],
                    r,
                    r,
                )
                from .curves import evaluate

                xy = evaluate(piece, t)
            else:
                xy = np.outer(1 - t, a) + np.outer(t, b)
            lines.append(shapely.LineString(xy))
            keys.append((r, int(i), int(d)))
            owners.append((r, k, count))
    tree = shapely.STRtree(lines)
    left, right = tree.query(lines, predicate="dwithin", distance=clearance)
    bad: set[tuple[int, int, int]] = set()
    for x, y in zip(left.tolist(), right.tolist(), strict=True):
        if y <= x:
            continue
        (r1, k1, c1), (r2, k2, _) = owners[x], owners[y]
        if r1 == r2 and ((k1 - k2) % c1 in (1, c1 - 1)):
            # Adjacent pieces: away from a disc of radius 2*clearance around the
            # common node they must keep the clearance (rejects hairpin cusps).
            ends = {tuple(np.round(c, 12)) for c in lines[x].coords[:: len(lines[x].coords) - 1]}
            common = ends & {
                tuple(np.round(c, 12)) for c in lines[y].coords[:: len(lines[y].coords) - 1]
            }
            if common:
                # A ring of two pieces shares both end nodes; every common node is excluded.
                if any(_leaves_together(lines[x], lines[y], node) for node in common):
                    # Both pieces leave the node in nearly the same direction: a
                    # zero-width spike, which no disc test can see on short pieces.
                    bad.add(keys[x])
                    bad.add(keys[y])
                    continue
                discs = [shapely.Point(node).buffer(2 * clearance) for node in common]
                disc = discs[0] if len(discs) == 1 else shapely.union_all(discs)
                far_x, far_y = lines[x].difference(disc), lines[y].difference(disc)
                if far_x.is_empty or far_y.is_empty or far_x.distance(far_y) >= clearance:
                    continue
        bad.add(keys[x])
        bad.add(keys[y])
    return bad


def clear_line_arc_rings(
    point_sets: list[np.ndarray],
    tolerance: float,
    clearance: float = 0.25,
    max_rounds: int = 30,
    results: list[dict] | None = None,
    window: int = 2,
    max_span: int = 512,
    escalate: int = 1,
    two_pieces: bool = False,
) -> tuple[list[dict], dict]:
    """Ring-wise minimal line-arc rings with a greedy clearance repair.

    Rings are solved independently; pieces that come closer than `clearance`
    to a non-adjacent piece (of any ring) or cross an adjacent one are
    forbidden and their rings re-solved, until no conflict is detected or
    `max_rounds` is reached. The unrestricted ring-wise lower bound remains a
    valid lower bound, so the reported gap is a proven optimality gap.
    """
    graphs: list[dict] = [{} for _ in point_sets]
    rings = (
        list(results)
        if results
        else [
            min_piece_ring(p, tolerance, graph=g, two_pieces=two_pieces)
            for p, g in zip(point_sets, graphs, strict=True)
        ]
    )
    unrestricted = sum(r["lower_bound"] for r in rings)
    forbidden: list[set] = [set() for _ in point_sets]
    rounds = 0
    conflicts = piece_conflicts(list(zip(point_sets, rings, strict=True)), clearance)
    while conflicts and rounds < max_rounds:
        rounds += 1
        touched = set()
        for r, i, d in conflicts:
            if d < 2:
                continue
            touched.add(r)
            m = len(point_sets[r])
            forbidden[r].add((i, d))
            if rounds <= escalate:
                continue
            # Conflicts persist after `escalate` rounds: forbid every piece that starts
            # within `window` nodes of i and spans at least d - window.
            for s in range(-window, window + 1):
                for e in range(max(2, d - window), min(m, max_span) + 1):
                    forbidden[r].add(((i + s) % m, e))
        if not touched:
            break
        for r in touched:
            rings[r] = min_piece_ring(
                point_sets[r],
                tolerance,
                forbidden=forbidden[r],
                graph=graphs[r],
                two_pieces=two_pieces,
            )
        conflicts = piece_conflicts(list(zip(point_sets, rings, strict=True)), clearance)
    pieces = sum(r["piece_count"] for r in rings)
    return rings, {
        "piece_count": pieces,
        "lower_bound": unrestricted,
        "gap": pieces - unrestricted,
        "repair_rounds": rounds,
        "forbidden_pieces": sum(len(f) for f in forbidden),
        "conflicts_left": len(conflicts),
    }
