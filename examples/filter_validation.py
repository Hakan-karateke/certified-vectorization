"""Independent check of the floating-point candidate filters (superset property).

The lower bounds of the minimal polygon and line-arc searches are shortest
cycles in candidate graphs that are built in binary64 with safety margins.
They are valid lower bounds if every truly admissible pair is in the graph.
This script checks that property directly on sample rings:

* polygon: every pair (i, d) with d <= D is tested with the exact rational
  shortcut test; an exactly valid pair that the ray-wedge filter dropped is a
  violation;
* line-arc: for every pair (i, d) with 2 <= d <= D whose chord is not a valid
  line, the admissible bulge interval of every inner node is computed in
  50-digit decimal arithmetic without margins; a pair whose intervals
  intersect (within [-0.999, 0.999]) but which the float filter dropped is a
  violation.

Usage:
    python examples/filter_validation.py examples/icon_dataset/manifest.json \
        examples/cad_drawings/manifest.json examples/filter_validation.json
"""

import json
import random
import sys
import time
from decimal import Decimal, getcontext
from pathlib import Path

import numpy as np
from PIL import Image

getcontext().prec = 50
D = Decimal


def _distance(xi, eta, h, beta):
    """Distance of (xi, eta) to the arc of bulge beta over the chord [-h, h] (Decimal)."""
    ends = ((abs(xi) - h) ** 2 + eta**2).sqrt()
    if beta == 0:
        return abs(eta) if abs(xi) <= h else ends
    t = h * (beta * beta - 1) / (2 * beta)
    radius = h * (1 + beta * beta) / (2 * abs(beta))
    rho = (xi * xi + (eta - t) ** 2).sqrt()
    sign = 1 if beta > 0 else -1
    if sign * (eta - t) * radius >= rho * abs(t):
        return abs(xi * xi + eta * eta - h * h - 2 * eta * t) / (rho + radius)
    return ends


BMAX = D("0.999")


def node_interval(a, b, p, tol, bmax=BMAX):
    """Bulges beta in [-bmax, bmax] with dist(p, arc_beta(a, b)) <= tol, as (lo, hi)."""
    ux, uy = b[0] - a[0], b[1] - a[1]
    length = (ux * ux + uy * uy).sqrt()
    ax, ay = ux / length, uy / length
    rx, ry = ay, -ax
    mx, my = (a[0] + b[0]) / 2, (a[1] + b[1]) / 2
    px, py = p[0] - mx, p[1] - my
    xi, eta = px * ax + py * ay, px * rx + py * ry
    h = length / 2
    if ((abs(xi) - h) ** 2 + eta**2).sqrt() <= tol:
        return -bmax, bmax
    # Bulges of the circles through a, b tangent to the circle (p, tol): roots in k = x/h.
    big = xi * xi + eta * eta - h * h - tol * tol
    qa = big * big - 4 * tol * tol * h * h
    half = 2 * big * eta
    qc = 4 * (eta * eta - tol * tol)
    disc = half * half - qa * qc
    roots = []
    if disc >= 0 and qa != 0:
        r = disc.sqrt()
        for k in ((-half + r) / qa, (-half - r) / qa):  # qa k^2 + 2 half k + qc = 0
            x = k * h
            beta = x / (1 + (1 + x * x).sqrt())
            roots.append(max(-bmax, min(bmax, beta)))
    cuts = sorted({-bmax, bmax, *roots})
    inside = []
    for lo, hi in zip(cuts, cuts[1:], strict=False):
        mid = (lo + hi) / 2
        if _distance(xi, eta, h, mid) <= tol:
            inside.append((lo, hi))
    if not inside:
        return D(1), D(-1)
    return inside[0][0], inside[-1][1]


def polygon_check(points: np.ndarray, tolerance: float, span: int) -> dict:
    from certified_vectorization.optimal_polygon import _edge_exact, _shortcut_steps

    m = len(points)
    steps = _shortcut_steps(points, tolerance)
    graph = {(i, int(d)) for i in range(m) for d in steps[i]}
    checked = missing = 0
    for i in range(m):
        # A closed polygon has at least three edges, so no step exceeds m - 2.
        for d in range(1, min(span, m - 2) + 1):
            checked += 1
            if (i, d) not in graph and _edge_exact(points, i, d, tolerance):
                missing += 1
    return {"pairs": checked, "graph_pairs": len(graph), "missing": missing}


def arc_check(points: np.ndarray, tolerance: float, span: int) -> dict:
    from certified_vectorization.optimal_arcs import _bulge_intervals, arc_exact
    from certified_vectorization.optimal_polygon import _shortcut_steps

    m = len(points)
    lines = _shortcut_steps(points, tolerance)
    line_pairs = {(i, int(d)) for i in range(m) for d in lines[i]}
    exact_points = [(D(float(x)), D(float(y))) for x, y in points]
    tol = D(float(tolerance))
    checked = missing = admissible = confirmed = 0
    for d in range(2, min(span, m - 2) + 1):
        index = np.arange(m)
        inner = points[(index[:, None] + np.arange(1, d)[None, :]) % m]
        lo, hi = _bulge_intervals(points, points[(index + d) % m], inner, tolerance)
        for i in range(m):
            if (i, d) in line_pairs:
                continue
            checked += 1
            a, b = exact_points[i], exact_points[(i + d) % m]
            if a == b:
                continue
            low, high = D(-1), D(1)
            for k in range(1, d):
                left, right = node_interval(a, b, exact_points[(i + k) % m], tol)
                low, high = max(low, left), min(high, right)
                if low > high:
                    break
            if low <= high:
                admissible += 1
                # Cross-check of this checker: the midpoint bulge must pass the exact test.
                beta = float((low + high) / 2)
                confirmed += beta != 0 and arc_exact(points, i, d, beta, tolerance)
                if lo[i] > hi[i]:
                    missing += 1
    return {
        "pairs": checked,
        "admissible": admissible,
        "confirmed_exactly": int(confirmed),
        "missing": missing,
    }


def rings_of(png: Path):
    from certified_vectorization.geometry import trace_boundaries

    mask = np.asarray(Image.open(png).convert("L")) < 128
    return trace_boundaries(mask)


def main() -> None:
    from certified_vectorization.optimal_arcs import dense_nodes
    from certified_vectorization.optimal_polygon import node_sequence

    icons, drawings, output = (Path(a) for a in sys.argv[1:4])
    rng = random.Random(20261212)
    icon_assets = json.loads(icons.read_text(encoding="utf-8"))["assets"]
    drawing_assets = json.loads(drawings.read_text(encoding="utf-8"))["assets"]
    sample = [(icons.parent / a["png_path"], a["id"]) for a in rng.sample(icon_assets, 20)]
    sample += [(drawings.parent / a["png_path"], a["id"]) for a in drawing_assets[:19:3]]
    report = {"polygon": [], "arcs": []}
    for png, name in sample:
        boundaries = rings_of(png)
        chosen = rng.sample(boundaries, min(3, len(boundaries)))
        for boundary in chosen:
            for epsilon in (1.0, 2.0):
                spacing = min(0.5, max(0.05, epsilon / 4))
                tau = epsilon - spacing / 2 - 1e-6
                nodes = node_sequence(boundary, 2)
                if len(nodes) <= 4000:
                    started = time.perf_counter()
                    entry = polygon_check(nodes, tau, 160)
                    entry.update(
                        id=name,
                        epsilon=epsilon,
                        nodes=len(nodes),
                        seconds=time.perf_counter() - started,
                    )
                    report["polygon"].append(entry)
                    print("polygon", entry, flush=True)
                delta = min(0.025, max(0.0001, epsilon / 32))
                tau = epsilon - spacing / 2 - 2 * delta - 1e-6
                dense = dense_nodes(boundary)
                if len(dense) <= 600:
                    started = time.perf_counter()
                    entry = arc_check(dense, tau, 48)
                    entry.update(
                        id=name,
                        epsilon=epsilon,
                        nodes=len(dense),
                        seconds=time.perf_counter() - started,
                    )
                    report["arcs"].append(entry)
                    print("arcs", entry, flush=True)
        output.write_text(json.dumps(report, indent=1), encoding="utf-8")
    totals = {
        kind: {
            "rings": len(rows),
            "pairs": sum(r["pairs"] for r in rows),
            "missing": sum(r["missing"] for r in rows),
        }
        for kind, rows in report.items()
    }
    report["totals"] = totals
    output.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(totals, indent=1))


if __name__ == "__main__":
    main()
