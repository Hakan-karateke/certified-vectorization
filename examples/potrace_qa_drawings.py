"""Certifying Potrace output on the drawing set: a CAD quality-assurance step.

Potrace 1.16 is run on every drawing with its default settings and with
"-t 0" (no speckle removal, so that every ring of the pixel boundary has a
counterpart); its rings are matched to the reference rings and the output is
certified as line and cubic Bezier pieces. For every certified output the
script also records the bound per tolerance and the certification time.

Usage:
    python examples/potrace_qa_drawings.py examples/cad_drawings/manifest.json \
        <potrace.exe> examples/cad_drawings/potrace_qa.json
"""

import json
import sys
import time
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))

SETTINGS = {"default": (), "t0": ("-t", "0")}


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
    records = []
    for asset in manifest["assets"]:
        mask = np.asarray(Image.open(manifest_path.parent / asset["png_path"]).convert("L")) < 128
        boundaries = trace_boundaries(mask)
        topology = reference_topology(boundaries)
        components = [r["component_id"] for r in topology["rings"]]
        for name, options in SETTINGS.items():
            started = time.perf_counter()
            record = potrace_record(
                mask, boundaries, components, topology["contacts"], str(executable), options
            )
            record.update(
                id=asset["id"],
                setting=name,
                reference_rings=len(boundaries),
                contacts=len(topology["contacts"]),
                total_seconds=time.perf_counter() - started,
            )
            records.append(record)
            print(
                json.dumps(
                    {
                        k: record.get(k)
                        for k in (
                            "id",
                            "setting",
                            "potrace_rings",
                            "reference_rings",
                            "status",
                            "certificate_status",
                            "certified_upper_bound",
                            "certify_seconds",
                        )
                    }
                ),
                flush=True,
            )
            output.write_text(json.dumps(records, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
