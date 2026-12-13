"""Certified G1 (tangent-continuity) improvement of minimal line-arc rings.

A minimal line-arc ring (``optimal_arcs.min_piece_ring``) fixes the number of
pieces but not their bulges: every piece k from node n_k to n_{k+1} admits a
closed interval I_k of bulges beta (beta = 0 is a straight segment) for which
every skipped node lies within the local tolerance (bulge-interval
proposition). Writing alpha = 2 atan(beta) for the half central angle, the
tangent turn at the joint between pieces k and k+1 is

    turn_k = c_k - alpha_k - alpha_{k+1},

with c_k the turn of the chord polygon. The turn is linear in the alphas and
each alpha ranges over an interval, so for fixed nodes:

* a joint is a *design corner* when no admissible choice brings |turn_k|
  below ``corner`` (the interval of c_k - alpha_k - alpha_{k+1} misses
  (-corner, corner)); corners are kept sharp;
* the largest turn over the remaining (smooth) joints is minimised by a
  linear programme, followed by a second LP that minimises the sum of turns
  at that maximum (lexicographic minimax).

Unlike ``optimal_arcs.smooth_joints`` (least squares over the arcs only),
straight pieces are allowed to bend within their own interval, and the
breakpoints may move along the chain (local search over node shifts that keep
the piece count). Every piece of the result is re-verified in exact rational
arithmetic at the original tolerance; a piece that fails is reset to its
original bulge. The piece count never changes, so a minimal ring stays
minimal. The continuous Hausdorff bound and the topology are proven afterwards
by the independent certificate, exactly as for any other candidate.

Exact G1 (turn = 0 at every smooth joint) is generally not attainable with the
breakpoints restricted to boundary nodes; optimising the piece count and the
tangent turns jointly is a shortest-path problem over (node, tangent) states
with a continuous tangent coordinate and is not solved here.
"""

import numpy as np

from .optimal_arcs import _LINE_BETA, _MARGIN, BETA_MAX, _bulge_intervals, arc_exact
from .optimal_polygon import _edge_exact

DEFAULT_CORNER = np.radians(30.0)


def _wrap(angle: np.ndarray) -> np.ndarray:
    return (angle + np.pi) % (2 * np.pi) - np.pi


def _span(nodes: list[int], k: int, m: int) -> int:
    return (nodes[(k + 1) % len(nodes)] - nodes[k]) % m or m


def piece_interval(points: np.ndarray, i: int, d: int, tolerance: float) -> tuple[float, float]:
    """Safe admissible alpha interval of the piece from node i spanning d nodes.

    The interval is computed for tolerance - 2*margin (inside the exact test).
    A piece without skipped nodes (d == 1) is kept straight. Returns (lo, hi)
    in alpha = 2 atan(beta); lo > hi means no admissible bulge.
    """
    m = len(points)
    if d < 2:
        return 0.0, 0.0
    lo, hi = _bulge_intervals(
        points[[i]],
        points[[(i + d) % m]],
        points[(i + np.arange(1, d)) % m][None, :, :],
        tolerance - 2 * _MARGIN,
    )
    lo, hi = float(max(lo[0], -BETA_MAX)), float(min(hi[0], BETA_MAX))
    if lo > hi:
        return 1.0, -1.0
    return 2 * np.arctan(lo), 2 * np.arctan(hi)


def chord_turns(points: np.ndarray, nodes: list[int]) -> np.ndarray:
    """Turn of the chord polygon at each joint k (end of piece k, start of k+1)."""
    ends = points[nodes]
    chord = np.roll(ends, -1, axis=0) - ends
    direction = np.arctan2(chord[:, 1], chord[:, 0])
    return _wrap(np.roll(direction, -1) - direction)


def turns(points: np.ndarray, nodes: list[int], alpha: np.ndarray) -> np.ndarray:
    """Tangent turn at every joint for half central angles alpha."""
    return _wrap(chord_turns(points, nodes) - alpha - np.roll(alpha, -1))


def classify_corners(
    base: np.ndarray, lower: np.ndarray, upper: np.ndarray, corner: float
) -> np.ndarray:
    """True at joints whose turn cannot be brought below `corner` (design corners)."""
    low = base - upper - np.roll(upper, -1)
    high = base - lower - np.roll(lower, -1)
    closest = np.where(low > 0, low, np.where(high < 0, -high, 0.0))
    return closest >= corner


def _minimax(
    base: np.ndarray,
    lower: np.ndarray,
    upper: np.ndarray,
    joints: np.ndarray,
    free: np.ndarray,
    fixed: np.ndarray,
) -> np.ndarray | None:
    """Lexicographic minimax LP over the pieces in `free`; others stay at `fixed`."""
    from scipy.optimize import linprog
    from scipy.sparse import lil_matrix

    count = len(base)
    variables = np.flatnonzero(free)
    if not len(variables) or not len(joints):
        return fixed.copy()
    column = {int(k): c for c, k in enumerate(variables)}
    n = len(variables)
    rows = len(joints)
    # Variables: alpha (n), t (1), s (rows). turn_j = rhs_j - (alpha_j + alpha_{j+1}).
    rhs = base[joints].astype(float).copy()
    a = lil_matrix((2 * rows, n + 1 + rows))
    for r, j in enumerate(joints):
        for piece in (int(j), (int(j) + 1) % count):
            if piece in column:
                a[2 * r, column[piece]] += -1.0
                a[2 * r + 1, column[piece]] += 1.0
            else:
                rhs[r] -= fixed[piece]
    # rhs - A x <= t   and   -(rhs - A x) <= t
    first = lil_matrix(a)
    first[np.arange(0, 2 * rows, 2), n] = -1.0
    first[np.arange(1, 2 * rows, 2), n] = -1.0
    bound = np.empty(2 * rows)
    bound[0::2] = -rhs
    bound[1::2] = rhs
    limits = [(lower[k], upper[k]) for k in variables] + [(0, None)] + [(0, 0)] * rows
    cost = np.zeros(n + 1 + rows)
    cost[n] = 1.0
    solved = linprog(cost, A_ub=first.tocsr(), b_ub=bound, bounds=limits, method="highs")
    if solved.status != 0:
        return None
    best = solved.x[n]
    # Second stage: minimise the sum of |turn| with every |turn| <= best.
    second = lil_matrix(a)
    second[np.arange(0, 2 * rows, 2), n + 1 + np.arange(rows)] = -1.0
    second[np.arange(1, 2 * rows, 2), n + 1 + np.arange(rows)] = -1.0
    limits = [(lower[k], upper[k]) for k in variables] + [(0, 0)] + [(0, best + 1e-9)] * rows
    cost = np.zeros(n + 1 + rows)
    cost[n + 1 :] = 1.0
    refined = linprog(cost, A_ub=second.tocsr(), b_ub=bound, bounds=limits, method="highs")
    x = refined.x if refined.status == 0 else solved.x
    alpha = fixed.copy()
    alpha[variables] = np.clip(x[:n], lower[variables], upper[variables])
    return alpha


def _intervals(points, nodes, tolerance, alpha):
    count, m = len(nodes), len(points)
    lower, upper = np.empty(count), np.empty(count)
    for k in range(count):
        lo, hi = piece_interval(points, nodes[k], _span(nodes, k, m), tolerance)
        if lo > hi:
            # No safe interval (piece exactly at the limit): keep its current value.
            lo = hi = alpha[k]
        lower[k], upper[k] = min(lo, alpha[k]), max(hi, alpha[k])
    return lower, upper


def _exact(points, i, d, beta, tolerance) -> bool:
    if abs(beta) < _LINE_BETA:
        return _edge_exact(points, i, d, tolerance)
    return arc_exact(points, i, d, beta, tolerance)


def _verified(points, nodes, alpha, fallback, tolerance):
    """Exact re-verification of every piece.

    A failing piece tries its fallback bulge (if given) and then the midpoint
    of its safe interval. Returns the bulges, or None if some piece has no
    exactly verified choice.
    """
    m = len(points)
    bulges = []
    for k, value in enumerate(alpha):
        i, d = nodes[k], _span(nodes, k, m)
        options = [float(np.tan(value / 2))]
        if fallback is not None:
            options.append(fallback[k])
        lo, hi = piece_interval(points, i, d, tolerance)
        if lo <= hi:
            options.append(float(np.tan((lo + hi) / 4)))
        for beta in options:
            beta = 0.0 if abs(beta) < _LINE_BETA else beta
            if _exact(points, i, d, beta, tolerance):
                bulges.append(beta)
                break
        else:
            return None
    return bulges


def describe(
    points: np.ndarray, result: dict, tolerance: float, corner: float = DEFAULT_CORNER
) -> dict:
    """The record g1_smooth would return for an unchanged ring (no smoothing)."""
    points = np.asarray(points, dtype=float)
    nodes = list(result["nodes"])
    alpha = 2 * np.arctan(np.asarray(result["bulges"], dtype=float))
    lower, upper = _intervals(points, nodes, tolerance, alpha)
    current = turns(points, nodes, alpha).tolist()
    return {
        **result,
        "turns_before": current,
        "turns_after": current,
        "corners_after": classify_corners(
            chord_turns(points, nodes), lower, upper, corner
        ).tolist(),
        "node_shifts": 0,
        "unverified_pieces": 0,
    }


def _score(record: dict) -> tuple[float, float]:
    after = np.abs(np.asarray(record["turns_after"]))
    smooth = ~np.asarray(record.get("corners_after", [False] * len(after)), dtype=bool)
    return float(after[smooth].max(initial=0.0)), float(after[smooth].sum())


def g1_smooth(
    points: np.ndarray,
    result: dict,
    tolerance: float,
    corner: float = DEFAULT_CORNER,
    shifts: tuple[int, ...] = (0, 3, 10),
    passes: int = 4,
) -> dict:
    """Improve tangent continuity of a min_piece_ring result at fixed piece count.

    The greedy node-shift search is run with several shift radii and the result
    with the smallest maximum turn over the smooth joints (then the smallest
    sum) is kept. Returns a new record with `nodes`, `bulges` (exactly
    verified), the turns before and after, the design-corner mask and the
    number of node shifts.
    """
    best = None
    for shift in shifts:
        record = _g1_once(points, result, tolerance, corner, shift, passes)
        if record.get("unverified_pieces", 0):
            continue
        if best is None or _score(record) < _score(best):
            best = record | {"shift_radius": shift}
    return best if best is not None else record


def _g1_once(
    points: np.ndarray,
    result: dict,
    tolerance: float,
    corner: float,
    shift: int,
    passes: int,
) -> dict:
    points = np.asarray(points, dtype=float)
    m = len(points)
    nodes = list(result["nodes"])
    original = [float(b) for b in result["bulges"]]
    count = len(nodes)
    alpha0 = 2 * np.arctan(np.asarray(original))
    before = turns(points, nodes, alpha0)
    if count < 3:
        # Rings of two pieces are left as they are; their joints count as corners.
        return {
            **result,
            "turns_before": before.tolist(),
            "turns_after": before.tolist(),
            "corners_after": [True] * count,
            "node_shifts": 0,
            "unverified_pieces": 0,
        }

    def solve(nodes, alpha):
        lower, upper = _intervals(points, nodes, tolerance, alpha)
        base = chord_turns(points, nodes)
        corners = classify_corners(base, lower, upper, corner)
        joints = np.flatnonzero(~corners)
        free = upper - lower > 1e-12
        new = _minimax(base, lower, upper, joints, free, alpha)
        return (alpha if new is None else new), corners, lower, upper

    alpha, corners, lower, upper = solve(nodes, alpha0)
    fixed_alpha = alpha.copy()
    shifts = 0
    for _ in range(passes if shift > 0 else 0):
        changed = False
        current = turns(points, nodes, alpha)
        order = np.argsort(-np.abs(np.where(corners, 0.0, current)))
        for j in order:
            if corners[j] or abs(current[j]) < 1e-4:
                continue
            k, following = int(j), (int(j) + 1) % count
            window = [(k - 1) % count, k, following]
            [(k - 1) % count, k, following, (following + 1) % count]

            def local_max(
                trial_nodes,
                trial_alpha,
                trial_lower,
                trial_upper,
                k=k,
                following=following,
                window=window,
            ):
                base = chord_turns(points, trial_nodes)
                free = np.zeros(count, dtype=bool)
                free[[k, following]] = (
                    trial_upper[[k, following]] - trial_lower[[k, following]] > 1e-12
                )
                joints = np.array(sorted(set(window)), dtype=int)
                corner_mask = classify_corners(base, trial_lower, trial_upper, corner)
                joints = joints[~corner_mask[joints]]
                new = _minimax(base, trial_lower, trial_upper, joints, free, trial_alpha)
                if new is None:
                    return None, None
                value = np.abs(turns(points, trial_nodes, new)[joints]).max(initial=0.0)
                return value, new

            reference, _ = local_max(nodes, alpha, lower, upper)
            if reference is None:
                continue
            best = (reference - 1e-7, None)
            for s in range(-shift, shift + 1):
                if s == 0:
                    continue
                trial = list(nodes)
                trial[following] = (nodes[following] + s) % m
                spans = [_span(trial, piece, m) for piece in (k, following)]
                previous = _span(nodes, k, m) + _span(nodes, following, m)
                if min(spans) < 1 or sum(spans) != previous:
                    continue
                trial_lower, trial_upper = lower.copy(), upper.copy()
                ok = True
                for piece in (k, following):
                    lo, hi = piece_interval(points, trial[piece], _span(trial, piece, m), tolerance)
                    if lo > hi:
                        ok = False
                        break
                    trial_lower[piece], trial_upper[piece] = lo, hi
                if not ok:
                    continue
                trial_alpha = alpha.copy()
                for piece in (k, following):
                    trial_alpha[piece] = np.clip(0.0, trial_lower[piece], trial_upper[piece])
                value, new = local_max(trial, trial_alpha, trial_lower, trial_upper)
                if value is not None and value < best[0]:
                    best = (value, (trial, new, trial_lower, trial_upper))
            if best[1] is not None:
                nodes, alpha, lower, upper = best[1]
                current = turns(points, nodes, alpha)
                shifts += 1
                changed = True
        if not changed:
            break
        alpha, corners, lower, upper = solve(nodes, alpha)
    bulges = _verified(points, nodes, alpha, None, tolerance)
    if bulges is None:
        # A moved piece could not be verified exactly: return to the original
        # nodes with the fixed-node LP solution (original bulges as fallback).
        nodes, shifts = list(result["nodes"]), 0
        bulges = _verified(points, nodes, fixed_alpha, original, tolerance) or original
    # Keep the ring's cyclic node order canonical (smallest index first).
    start = int(np.argmin(nodes))
    nodes = nodes[start:] + nodes[:start]
    bulges = bulges[start:] + bulges[:start]
    final = 2 * np.arctan(np.asarray(bulges))
    lower, upper = _intervals(points, nodes, tolerance, final)
    corners = classify_corners(chord_turns(points, nodes), lower, upper, corner)
    after = turns(points, nodes, final)
    failed = sum(
        not _exact(points, nodes[k], _span(nodes, k, m), b, tolerance) for k, b in enumerate(bulges)
    )
    return {
        **result,
        "nodes": nodes,
        "bulges": bulges,
        "arc_count": sum(1 for b in bulges if b),
        "turns_before": before.tolist(),
        "turns_after": after.tolist(),
        "corners_after": corners.tolist(),
        "node_shifts": shifts,
        "unverified_pieces": failed,
    }


def g1_smooth_rings(
    point_sets: list[np.ndarray],
    results: list[dict],
    tolerance: float,
    corner: float = DEFAULT_CORNER,
    clearance: float = 0.25,
    max_rounds: int = 10,
) -> tuple[list[dict], int]:
    """Smooths every ring and undoes smoothing where it breaks the clearance.

    results are clearance-repaired line-arc rings (clear_line_arc_rings). A
    ring whose smoothed pieces conflict with any piece is first smoothed again
    with fixed nodes; if it conflicts again it returns to its unsmoothed
    record. The loop runs until no smoothed ring conflicts, so the remaining
    conflicts, if any, are those of the input rings. Returns (records, number
    of rings that were changed back).
    """
    from .optimal_arcs import piece_conflicts

    smooth = [g1_smooth(p, r, tolerance, corner) for p, r in zip(point_sets, results, strict=True)]
    state = [0] * len(smooth)  # 0 free nodes, 1 fixed nodes, 2 unchanged
    for _ in range(max_rounds):
        bad = {
            r
            for r, _, _ in piece_conflicts(list(zip(point_sets, smooth, strict=True)), clearance)
            if state[r] < 2
        }
        if not bad:
            break
        for r in bad:
            state[r] += 1
            smooth[r] = (
                g1_smooth(point_sets[r], results[r], tolerance, corner, shifts=(0,))
                if state[r] == 1
                else describe(point_sets[r], results[r], tolerance, corner)
            )
    else:
        for r in range(len(smooth)):
            if state[r] < 2:
                state[r] = 2
                smooth[r] = describe(point_sets[r], results[r], tolerance, corner)
    return smooth, sum(s > 0 for s in state)
