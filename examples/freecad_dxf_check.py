"""Imports the certified DXF files into FreeCAD (headless) and measures fidelity.

The driver (run with the project interpreter) reads each DXF with ezdxf,
samples its exact lines and arcs densely and writes the samples to JSON; then
FreeCADCmd runs this same file as a worker: it imports the DXF with FreeCAD's
own importer (Import.readDXF), counts edges by curve type, builds one wire per
layer (one layer per ring) and reports whether each wire is closed, whether a
planar face can be made from it, and the largest distance from the exact
samples to the imported shape.

Usage:
    python examples/freecad_dxf_check.py examples/cad_drawings/results/dxf \
        .tmp/freecad/FreeCAD_1.1.4-Windows-x86_64-py311/bin/freecadcmd.exe \
        examples/cad_drawings/results/freecad.json --pattern "*_eps2_g1.dxf"
"""

import json
import os
import subprocess
import tempfile
from pathlib import Path


def worker(request_path: str) -> None:
    import FreeCAD as App
    import Import
    import Part

    request = json.loads(Path(request_path).read_text(encoding="utf-8"))
    records = []
    for job in request["jobs"]:
        doc = App.newDocument("check")
        try:
            Import.readDXF(job["dxf"], doc.Name, False)
            doc.recompute()
            edges = [e for o in doc.Objects if hasattr(o, "Shape") for e in o.Shape.Edges]
            kinds = {}
            for edge in edges:
                name = type(edge.Curve).__name__
                kinds[name] = kinds.get(name, 0) + 1
            # Distance from each exact sample to the nearest imported edge; only
            # edges whose bounding box (grown by `reach`) contains the sample
            # are measured, others are farther than `reach` anyway.
            reach, cell = 0.05, 4.0
            grid: dict[tuple[int, int], list[int]] = {}
            boxes = []
            for index, edge in enumerate(edges):
                box = edge.BoundBox
                boxes.append(
                    (box.XMin - reach, box.YMin - reach, box.XMax + reach, box.YMax + reach)
                )
                for gx in range(int(boxes[-1][0] // cell), int(boxes[-1][2] // cell) + 1):
                    for gy in range(int(boxes[-1][1] // cell), int(boxes[-1][3] // cell) + 1):
                        grid.setdefault((gx, gy), []).append(index)
            worst = 0.0
            for x, y in job["samples"]:
                vertex = Part.Vertex(App.Vector(x, y, 0))
                near = [
                    i
                    for i in grid.get((int(x // cell), int(y // cell)), [])
                    if boxes[i][0] <= x <= boxes[i][2] and boxes[i][1] <= y <= boxes[i][3]
                ]
                distance = min((edges[i].distToShape(vertex)[0] for i in near), default=reach)
                worst = max(worst, distance)
            wires = Part.sortEdges(edges)
            closed = faces = 0
            for group in wires:
                wire = Part.Wire(group)
                if wire.isClosed():
                    closed += 1
                    try:
                        face = Part.Face(wire)
                        faces += int(face.isValid() and face.Area > 0)
                    except Exception:  # noqa: BLE001 - recorded as a failed face
                        pass
            records.append(
                {
                    "dxf": Path(job["dxf"]).name,
                    "edges": len(edges),
                    "edge_types": kinds,
                    "wires": len(wires),
                    "closed_wires": closed,
                    "valid_faces": faces,
                    "rings_in_dxf": job["rings"],
                    "max_sample_distance": worst,
                }
            )
        except Exception as error:  # noqa: BLE001 - every failure is recorded
            records.append({"dxf": Path(job["dxf"]).name, "failed": repr(error)})
        finally:
            App.closeDocument(doc.Name)
    Path(request["output"]).write_text(json.dumps(records, indent=1), encoding="utf-8")


def driver() -> None:
    import argparse

    import ezdxf
    import numpy as np

    from certified_vectorization.certified_dxf import _dxf_segments

    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("freecad", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--pattern", default="*.dxf")
    parser.add_argument("--per-segment", type=int, default=8)
    options = parser.parse_args()
    jobs = []
    for path in sorted(options.folder.glob(options.pattern)):
        samples = []
        for segment in _dxf_segments(path):
            t = np.linspace(0, 1, options.per_segment)
            if segment[0] == "line":
                points = np.outer(1 - t, segment[1]) + np.outer(t, segment[2])
            else:
                a, b, c, r = segment[1:]
                start = np.arctan2(*(a - c)[::-1])
                end = np.arctan2(*(b - c)[::-1])
                # The minor arc between the end points (|bulge| < 1).
                sweep = (end - start + np.pi) % (2 * np.pi) - np.pi
                angle = start + sweep * t
                points = np.column_stack([c[0] + r * np.cos(angle), c[1] + r * np.sin(angle)])
            samples += points.tolist()
        rings = len({e.dxf.layer for e in ezdxf.readfile(path).modelspace()})
        jobs.append({"dxf": str(path.resolve()), "samples": samples, "rings": rings})
    with tempfile.TemporaryDirectory() as temporary:
        request = Path(temporary) / "request.json"
        result = Path(temporary) / "result.json"
        request.write_text(json.dumps({"jobs": jobs, "output": str(result)}), encoding="utf-8")
        environment = dict(os.environ, SD_FREECAD_REQUEST=str(request))
        subprocess.run(
            [str(options.freecad.resolve()), str(Path(__file__).resolve())],
            env=environment,
            check=True,
            capture_output=True,
            timeout=3600,
        )
        records = json.loads(result.read_text(encoding="utf-8"))
    options.output.write_text(json.dumps(records, indent=1), encoding="utf-8")
    done = [r for r in records if "failed" not in r]
    print(
        json.dumps(
            {
                "files": len(records),
                "failed": len(records) - len(done),
                "rings": sum(r["rings_in_dxf"] for r in done),
                "closed_wires": sum(r["closed_wires"] for r in done),
                "valid_faces": sum(r["valid_faces"] for r in done),
                "max_sample_distance": max((r["max_sample_distance"] for r in done), default=None),
            },
            indent=1,
        )
    )


if os.environ.get("SD_FREECAD_REQUEST"):
    worker(os.environ["SD_FREECAD_REQUEST"])
elif __name__ == "__main__":
    driver()
