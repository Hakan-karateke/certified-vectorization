"""Potrace parameter sweep on the drawing set, every output certified.

Potrace 1.16 is run with "-t 0" (every ring of the pixel boundary kept) and a
grid of its corner threshold -a (alphamax) and curve-optimization tolerance
-O (opttolerance), plus "-n" (no curve optimization) at the default corner
threshold. Each output is matched to the reference rings and certified as in
potrace_qa_drawings.py; the record keeps the pieces, cubic pieces, parameters
(2 per piece end plus 4 per cubic) and the certified bound, so that the
certified bound can be plotted against the description size. Resumable: records
already in the output file are skipped.

Usage:
    python examples/potrace_sweep_drawings.py examples/cad_drawings/manifest.json \
        <potrace.exe> examples/cad_drawings/potrace_sweep.json
"""

import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))

SETTINGS = {
    f"a{alpha}_O{tolerance}": ("-t", "0", "-a", str(alpha), "-O", str(tolerance))
    for alpha in (0.0, 0.5, 1.0, 1.334)
    for tolerance in (0.05, 0.2, 0.5)
}
SETTINGS["a1.0_n"] = ("-t", "0", "-a", "1.0", "-n")


def main() -> None:
    from cad_benchmark import potrace_record

    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.geometry import trace_boundaries

    manifest_path, executable, output = (
        Path(sys.argv[1]),
        Path(sys.argv[2]).resolve(),
        Path(sys.argv[3]),
    )
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    records = json.loads(output.read_text(encoding="utf-8")) if output.exists() else []
    done = {(r["id"], r["setting"]) for r in records}
    for asset in manifest["assets"]:
        mask = np.asarray(Image.open(manifest_path.parent / asset["png_path"]).convert("L")) < 128
        boundaries = trace_boundaries(mask)
        topology = reference_topology(boundaries)
        components = [r["component_id"] for r in topology["rings"]]
        for name, options in SETTINGS.items():
            if (asset["id"], name) in done:
                continue
            started = time.perf_counter()
            record = potrace_record(
                mask, boundaries, components, topology["contacts"], str(executable), options
            )
            record.update(
                id=asset["id"],
                setting=name,
                reference_rings=len(boundaries),
                parameters=2 * record.get("pieces", 0) + 4 * record.get("cubics", 0),
                total_seconds=time.perf_counter() - started,
            )
            records.append(record)
            print(
                json.dumps(
                    {
                        k: record.get(k)
                        for k in ("id", "setting", "pieces", "status", "certificate_status",
                                  "certified_upper_bound")
                    }
                ),
                flush=True,
            )
            output.write_text(json.dumps(records, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
