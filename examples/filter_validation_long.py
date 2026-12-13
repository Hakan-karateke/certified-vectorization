"""Long-span check of the floating-point line-arc filter (complements filter_validation.py).

filter_validation.py tests every pair of span at most 48. Minimal rings use arcs
of much longer span, so this script tests long pairs: on up to three rings of
every drawing (at least 100 dense nodes) and for epsilon = 1 and 2 it takes
* every arc of the ring-wise minimal ring with span above 48, and its neighbours
  in the pair grid (start and end shifted by one node), which lie at the border
  of admissibility, and
* 100 random pairs of span 49 to min(512, m - 2).
For each pair the admissible bulge interval of every inner node is computed in
50-digit decimal arithmetic without margins; a pair whose intervals intersect
but which the float filter rejects is a violation.

Usage:
    python examples/filter_validation_long.py examples/cad_drawings/manifest.json \
        examples/filter_validation_long.json
"""

import json
import random
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

SHORT = 48
RANDOM_PAIRS = 100


def check_pairs(points, tolerance, pairs):
    from filter_validation import D, node_interval

    from certified_vectorization.optimal_arcs import _bulge_intervals, arc_exact
    from certified_vectorization.optimal_polygon import _shortcut_steps

    m = len(points)
    lines = _shortcut_steps(points, tolerance)
    line_pairs = {(i, int(d)) for i in range(m) for d in lines[i]}
    exact = [(D(float(x)), D(float(y))) for x, y in points]
    tol = D(float(tolerance))
    checked = admissible = confirmed = missing = 0
    for i, d in sorted(pairs):
        if (i, d) in line_pairs:
            continue
        a, b = exact[i], exact[(i + d) % m]
        if a == b:
            continue
        checked += 1
        inner = points[(i + np.arange(1, d)) % m][None, :, :]
        lo, hi = _bulge_intervals(points[[i]], points[[(i + d) % m]], inner, tolerance)
        low, high = D(-1), D(1)
        for k in range(1, d):
            left, right = node_interval(a, b, exact[(i + k) % m], tol)
            low, high = max(low, left), min(high, right)
            if low > high:
                break
        if low <= high:
            admissible += 1
            beta = float((low + high) / 2)
            confirmed += beta != 0 and arc_exact(points, i, d, beta, tolerance)
            if lo[0] > hi[0]:
                missing += 1
    return {"pairs": checked, "admissible": admissible, "confirmed_exactly": int(confirmed),
            "missing": missing}


def main() -> None:
    from filter_validation import rings_of

    from certified_vectorization.optimal_arcs import dense_nodes, min_piece_ring

    manifest_path, output = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    generator = random.Random(20261213)
    report = {"rings": []}
    for asset in manifest["assets"]:
        boundaries = rings_of(manifest_path.parent / asset["png_path"])
        large = [b for b in boundaries if len(dense_nodes(b)) >= 100]
        chosen = generator.sample(large, min(3, len(large)))
        for epsilon in (1.0, 2.0):
            tolerance = epsilon - 0.5 / 2 - 2 * 0.05 - 1e-6
            for boundary in chosen:
                points = dense_nodes(boundary)
                m = len(points)
                if m - 2 <= SHORT:
                    continue
                started = time.perf_counter()
                ring = min_piece_ring(points, tolerance)
                pairs = set()
                nodes = ring["nodes"]
                for i, j, beta in zip(nodes, nodes[1:] + nodes[:1], ring["bulges"], strict=True):
                    d = (j - i) % m or m
                    if beta and d > SHORT:
                        for s in (-1, 0, 1):
                            for e in (-1, 0, 1):
                                span = d - s + e
                                if SHORT < span <= min(512, m - 2):
                                    pairs.add(((i + s) % m, span))
                top = min(512, m - 2)
                for _ in range(RANDOM_PAIRS):
                    pairs.add((generator.randrange(m), generator.randint(SHORT + 1, top)))
                entry = check_pairs(points, tolerance, pairs)
                entry.update(id=asset["id"], epsilon=epsilon, nodes=m,
                             seconds=time.perf_counter() - started)
                report["rings"].append(entry)
                print(json.dumps(entry), flush=True)
                output.write_text(json.dumps(report, indent=1), encoding="utf-8")
    keys = ("pairs", "admissible", "confirmed_exactly", "missing")
    report["totals"] = {k: sum(r[k] for r in report["rings"]) for k in keys}
    report["totals"]["rings"] = len(report["rings"])
    output.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print(json.dumps(report["totals"]))


if __name__ == "__main__":
    main()
