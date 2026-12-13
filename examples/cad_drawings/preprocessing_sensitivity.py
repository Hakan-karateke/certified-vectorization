"""Sensitivity of rings, point contacts and pinches to the dataset preprocessing.

For every crop of prepare_dataset.py the plate is downscaled by each factor in
SCALES (Lanczos; 1.0 means no resampling) and thresholded at Otsu's level plus
each offset in OFFSETS, with the same speck removal. The pixel boundary is
traced and its rings, point contacts between rings and pinches (repeated
vertices of one ring) are counted. No vectorization is run.

Usage:
    python examples/cad_drawings/preprocessing_sensitivity.py
"""

import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT.parents[1] / "src"))

from prepare_dataset import CROPS, MIN_AREA, otsu  # noqa: E402

SCALES = (0.5, 0.75, 1.0)
OFFSETS = (-20, 0, 20)


def binarize(gray: Image.Image, scale: float, offset: int) -> tuple[np.ndarray, int]:
    if scale != 1.0:
        size = (round(gray.width * scale), round(gray.height * scale))
        gray = gray.resize(size, Image.Resampling.LANCZOS)
    values = np.asarray(gray)
    threshold = otsu(values) + offset
    ink = values <= threshold
    labels, count = ndimage.label(ink, structure=np.ones((3, 3)))
    areas = ndimage.sum(ink, labels, np.arange(1, count + 1))
    return ink & np.isin(labels, 1 + np.flatnonzero(areas >= MIN_AREA)), threshold


def main() -> None:
    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.geometry import trace_boundaries

    rows = []
    for name, (plate, box) in CROPS.items():
        gray = Image.open(ROOT / "originals" / f"{plate}.jpg").convert("L").crop(box)
        for scale in SCALES:
            for offset in OFFSETS:
                ink, threshold = binarize(gray, scale, offset)
                boundaries = trace_boundaries(ink)
                rows.append(
                    {
                        "id": name,
                        "scale": scale,
                        "offset": offset,
                        "threshold": threshold,
                        "rings": len(boundaries),
                        "contacts": len(reference_topology(boundaries)["contacts"]),
                        "pinches": sum(
                            len(b.vertices) - len({tuple(v) for v in b.vertices})
                            for b in boundaries
                        ),
                    }
                )
                print(rows[-1], flush=True)
    summary = []
    for scale in SCALES:
        for offset in OFFSETS:
            part = [r for r in rows if r["scale"] == scale and r["offset"] == offset]
            summary.append(
                {
                    "scale": scale,
                    "offset": offset,
                    "clean_inputs": sum(r["contacts"] == 0 and r["pinches"] == 0 for r in part),
                    "contacts": sum(r["contacts"] for r in part),
                    "pinches": sum(r["pinches"] for r in part),
                    "rings": sum(r["rings"] for r in part),
                }
            )
    (ROOT / "preprocessing_sensitivity.json").write_text(
        json.dumps({"rows": rows, "summary": summary}, indent=1), encoding="utf-8"
    )
    print(json.dumps(summary, indent=1))


if __name__ == "__main__":
    main()
