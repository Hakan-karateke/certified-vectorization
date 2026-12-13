"""Greedy line-arc baseline on the legacy drawings.

Tolerance-band arc fitters extend each piece as far as the tolerance allows
and then start the next one. This script applies that strategy to the same
dense nodes, the same tolerance tau and the same validity test as the minimal
line-arc ring (Theorem "arcs"): starting at node 0 of every ring it takes the
longest piece, line or arc, that passes the exact test, until the ring is
closed. The greedy rings are counted, checked for clearance conflicts like
the ring-wise optimum, and given to the independent certificate. The minimal
ring of every ring is recomputed so that the two can be compared ring by
ring; the minimal class requires at least three pieces per ring, so rings
that the greedy closes with two arcs are counted separately.

Usage:
    python examples/greedy_line_arc.py examples/cad_drawings/manifest.json \
        examples/cad_drawings/results_greedy
"""

import json
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

EPSILONS = (1.0, 2.0)


def greedy_ring(points: np.ndarray, tolerance: float) -> dict:
    from certified_vectorization.optimal_arcs import (
        _LINE_BETA,
        _MARGIN,
        _arc_steps,
        _bulge_intervals,
        arc_exact,
    )
    from certified_vectorization.optimal_polygon import _edge_exact, _shortcut_steps

    m = len(points)
    lines = _shortcut_steps(points, tolerance)
    eager = tolerance < 1.5
    arcs, _ = _arc_steps(
        points, tolerance, 512, lines, refine=64 if eager else 0, full_below=256 if eager else 0
    )
    nodes, bulges, position = [0], [], 0
    while position < m:
        line_steps = set(int(d) for d in lines[position % m])
        arc_steps = set(int(d) for d in np.flatnonzero(arcs[:, position % m]) + 1)
        taken = None
        for d in sorted(line_steps | arc_steps, reverse=True):
            if position + d > m or d < 1:
                continue
            if d in line_steps and _edge_exact(points, position % m, d, tolerance):
                taken = (d, 0.0)
                break
            if d in arc_steps:
                i = position % m
                inner = points[(i + np.arange(1, d)) % m][None, :, :]
                ends = points[[i]], points[[(i + d) % m]]
                lo, hi = _bulge_intervals(*ends, inner, tolerance)
                if lo[0] > hi[0]:
                    continue
                safe_lo, safe_hi = _bulge_intervals(*ends, inner, tolerance - 2 * _MARGIN)
                if safe_lo[0] <= safe_hi[0]:
                    lo, hi = safe_lo, safe_hi
                beta = float((lo[0] + hi[0]) / 2)
                if abs(beta) >= _LINE_BETA and arc_exact(points, i, d, beta, tolerance):
                    taken = (d, beta)
                    break
        if taken is None:
            taken = (1, 0.0)  # adjacent nodes: the pixel edge itself
        position += taken[0]
        bulges.append(taken[1])
        if position < m:
            nodes.append(position)
    return {"nodes": nodes, "bulges": bulges, "piece_count": len(nodes)}


def case(arguments: tuple) -> dict:
    identifier, png, epsilon = arguments
    from certified_vectorization.certification import certify
    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.geometry import trace_boundaries
    from certified_vectorization.models import Candidate
    from certified_vectorization.optimal_arcs import (
        dense_nodes,
        line_arc_pieces,
        min_piece_ring,
        piece_conflicts,
    )

    mask = np.asarray(Image.open(png).convert("L")) < 128
    boundaries = trace_boundaries(mask)
    components = [r["component_id"] for r in reference_topology(boundaries)["rings"]]
    spacing = min(0.5, max(0.05, epsilon / 4))
    delta = min(0.025, max(0.0001, epsilon / 32))
    tolerance = epsilon - spacing / 2 - 2 * delta - 1e-6
    started = time.perf_counter()
    point_sets = [dense_nodes(boundary) for boundary in boundaries]
    rings = [greedy_ring(points, tolerance) for points in point_sets]
    seconds = time.perf_counter() - started
    minimal = [min_piece_ring(points, tolerance) for points in point_sets]
    greedy_counts = [r["piece_count"] for r in rings]
    minimal_counts = [r["piece_count"] for r in minimal]
    two = [k for k, n in enumerate(greedy_counts) if n < 3]
    pieces = []
    for index, (points, ring) in enumerate(zip(point_sets, rings, strict=True)):
        pieces += line_arc_pieces(points, ring, index, components[index])
    started = time.perf_counter()
    proof = certify(Candidate("greedy", "greedy", pieces), boundaries, epsilon, spacing, delta)
    return {
        "id": identifier,
        "epsilon": epsilon,
        "pieces": len(pieces),
        "arcs": sum(p.kind == "circle" for p in pieces),
        "conflicting_pieces": len(piece_conflicts(list(zip(point_sets, rings, strict=True)))),
        "minimal_pieces": sum(minimal_counts),
        "rings_closed_with_two_pieces": len(two),
        "greedy_pieces_three_or_more": sum(n for k, n in enumerate(greedy_counts) if k not in two),
        "minimal_pieces_same_rings": sum(n for k, n in enumerate(minimal_counts) if k not in two),
        "rings_greedy_above_minimal": sum(
            g > m
            for k, (g, m) in enumerate(zip(greedy_counts, minimal_counts, strict=False))
            if k not in two
        ),
        "rings_greedy_below_minimal_three_or_more": sum(
            g < m
            for k, (g, m) in enumerate(zip(greedy_counts, minimal_counts, strict=False))
            if k not in two
        ),
        "search_seconds": seconds,
        "certificate_status": proof["status"],
        "certified_upper_bound": proof.get("hausdorff_upper_bound"),
        "certify_seconds": time.perf_counter() - started,
    }


def safe(arguments: tuple) -> dict:
    try:
        return case(arguments)
    except Exception as error:  # noqa: BLE001 - every failure is recorded
        return {"id": arguments[0], "epsilon": arguments[2], "failed": repr(error)}


def main() -> None:
    manifest_path, output = Path(sys.argv[1]), Path(sys.argv[2])
    workers = int(sys.argv[3]) if len(sys.argv) > 3 else 3
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    jobs = [
        (asset["id"], str(manifest_path.parent / asset["png_path"]), epsilon)
        for asset in manifest["assets"]
        for epsilon in EPSILONS
    ]
    output.mkdir(parents=True, exist_ok=True)
    with ProcessPoolExecutor(workers) as pool:
        records = list(pool.map(safe, jobs))
    (output / "results.json").write_text(json.dumps(records, indent=1), encoding="utf-8")
    print(json.dumps(records, indent=1))


if __name__ == "__main__":
    main()
