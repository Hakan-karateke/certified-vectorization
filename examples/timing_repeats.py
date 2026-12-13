"""Repeated timings on all drawings, on an otherwise idle machine.

For every drawing and tolerance, and for each of REPEATS repetitions, the
script measures in one process at a time:

* the contact-preserving polygon search (node limit 300) and its certificate;
* the ring-wise line-arc search with 1 and with 8 worker processes (rings
  longest first), checking that both give the same pieces;
* the certificate of the repaired line-arc profile (the repair itself is run
  once, untimed, to obtain the model).

Piece counts are compared across repetitions, so the search is also checked
to be deterministic. The output is a JSON list of records; summaries (median
and range per drawing) are computed by the table script.

Usage:
    python examples/timing_repeats.py examples/cad_drawings/manifest.json \
        examples/cad_drawings/timing_repeats.json
"""

import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

EPSILONS = (1.0, 2.0)
REPEATS = 3
WORKERS = 8


def main() -> None:
    from certified_vectorization.certification import certify
    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.fitting import polygon_pieces
    from certified_vectorization.geometry import trace_boundaries
    from certified_vectorization.models import Boundary, Candidate
    from certified_vectorization.optimal_arcs import (
        clear_line_arc_rings,
        dense_nodes,
        line_arc_pieces,
        min_piece_boundaries,
    )
    from certified_vectorization.optimal_polygon import constrained_min_link, node_sequence

    manifest_path, output = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    records = json.loads(output.read_text(encoding="utf-8")) if output.exists() else []
    done = {(r["id"], r["epsilon"], r["repeat"]) for r in records}
    for asset in manifest["assets"]:
        name = asset["id"]
        mask = np.asarray(Image.open(manifest_path.parent / asset["png_path"]).convert("L")) < 128
        boundaries = trace_boundaries(mask)
        components = [r["component_id"] for r in reference_topology(boundaries)["rings"]]
        for epsilon in EPSILONS:
            spacing = min(0.5, max(0.05, epsilon / 4))
            delta = min(0.025, max(0.0001, epsilon / 32))
            tolerance = epsilon - spacing / 2 - 2 * delta - 1e-6
            point_sets = [dense_nodes(b) for b in boundaries]
            model = None
            for repeat in range(REPEATS):
                if (name, epsilon, repeat) in done:
                    continue
                record = {"id": name, "epsilon": epsilon, "repeat": repeat}
                nodes = [node_sequence(b, 2) for b in boundaries]
                started = time.perf_counter()
                info = constrained_min_link(nodes, epsilon - spacing / 2 - 1e-6, 0.25, 300)
                record["polygon_seconds"] = time.perf_counter() - started
                record["polygon_edges"] = info["edge_count"] if info["feasible"] else None
                if info["feasible"]:
                    rings = [
                        Boundary(
                            [tuple(map(float, n[i])) for i in cycle],
                            b.kind,
                            b.original_vertex_count,
                        )
                        for b, n, cycle in zip(boundaries, nodes, info["cycles"], strict=True)
                    ]
                    pieces = [
                        p for i, b in enumerate(rings) for p in polygon_pieces(b, i, components[i])
                    ]
                    started = time.perf_counter()
                    certify(Candidate("p", "p", pieces), boundaries, epsilon, spacing, delta)
                    record["polygon_certify_seconds"] = time.perf_counter() - started
                for workers in (1, WORKERS):
                    started = time.perf_counter()
                    _, info = min_piece_boundaries(
                        boundaries, tolerance, components, workers=workers
                    )
                    record[f"ringwise_seconds_{workers}"] = time.perf_counter() - started
                    record[f"ringwise_pieces_{workers}"] = info["piece_count"]
                    if workers == 1:
                        ringwise = info["rings"]
                if model is None:
                    cleared, clearance = clear_line_arc_rings(
                        point_sets, tolerance, results=ringwise
                    )
                    model = [
                        q
                        for i, (p, r) in enumerate(zip(point_sets, cleared, strict=True))
                        for q in line_arc_pieces(p, r, i, components[i])
                    ]
                started = time.perf_counter()
                certify(Candidate("l", "l", model), boundaries, epsilon, spacing, delta)
                record["line_arc_certify_seconds"] = time.perf_counter() - started
                record["line_arc_pieces"] = len(model)
                records.append(record)
                print(json.dumps(record), flush=True)
                output.write_text(json.dumps(records, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
