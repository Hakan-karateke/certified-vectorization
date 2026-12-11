"""Wall-clock speed-up of the ring-parallel line-arc search on the drawing set.

Rings are independent in min_piece_boundaries, so they can be solved in
separate processes. For each selected drawing and tolerance the script solves
all rings with 1, 4 and 8 worker processes, checks that the nodes and bulges
are identical, and records the wall-clock times. Run it on an otherwise idle
machine.

Usage:
    python examples/parallel_speedup.py examples/cad_drawings/manifest.json \
        examples/cad_drawings/speedup.json
"""

import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

INPUTS = ("piston_face", "plunger_section", "steam_cylinder_end", "cylinder_head")
EPSILONS = (1.0, 2.0)
WORKERS = (1, 4, 8)


def main() -> None:
    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.geometry import trace_boundaries
    from certified_vectorization.optimal_arcs import min_piece_boundaries

    manifest_path, output = Path(sys.argv[1]), Path(sys.argv[2])
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    paths = {a["id"]: manifest_path.parent / a["png_path"] for a in manifest["assets"]}
    records = []
    for name in INPUTS:
        mask = np.asarray(Image.open(paths[name]).convert("L")) < 128
        boundaries = trace_boundaries(mask)
        components = [r["component_id"] for r in reference_topology(boundaries)["rings"]]
        for epsilon in EPSILONS:
            spacing = min(0.5, max(0.05, epsilon / 4))
            delta = min(0.025, max(0.0001, epsilon / 32))
            tolerance = epsilon - spacing / 2 - 2 * delta - 1e-6
            record = {"id": name, "epsilon": epsilon, "rings": len(boundaries), "seconds": {}}
            reference = None
            for workers in WORKERS:
                started = time.perf_counter()
                _, info = min_piece_boundaries(boundaries, tolerance, components, workers=workers)
                record["seconds"][str(workers)] = time.perf_counter() - started
                result = [(r["nodes"], r["bulges"]) for r in info["rings"]]
                if reference is None:
                    reference = result
                    record["pieces"] = info["piece_count"]
                record[f"identical_{workers}"] = result == reference
            for workers in WORKERS[1:]:
                record[f"speedup_{workers}"] = record["seconds"]["1"] / record["seconds"][str(workers)]
            records.append(record)
            print(json.dumps(record), flush=True)
            output.write_text(json.dumps(records, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
