"""Evaluates the explicit contact-resolving edits of the drawing set.

Two uniform edits of a diagonal (checkerboard) 2x2 block are compared:

* merge: fill one white pixel of the block (resolve_contacts.py, png_resolved/);
* split: delete one ink pixel of the block (the lower one), repeated until no
  checkerboard block is left; written here to png_split/ with manifest_split.json.

For each edit and drawing the script records the changed pixels, the rings and
4-connected ink components before and after, the remaining contacts and
pinches, and the two-sided Hausdorff distance between the original and the
edited pixel boundary, computed on samples of both boundaries at spacing
1/16 pixel with a k-d tree; the sampling error is at most 1/32 pixel.

Usage (from the project root):
    python examples/cad_drawings/edit_evaluation.py
"""

import json
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

ROOT = Path(__file__).resolve().parent


def split(ink: np.ndarray) -> tuple[np.ndarray, int]:
    ink = ink.copy()
    removed = 0
    while True:
        a, b = ink[:-1, :-1], ink[:-1, 1:]
        c, d = ink[1:, :-1], ink[1:, 1:]
        main = a & d & ~b & ~c  # ink on the main diagonal: delete the lower-right pixel
        anti = b & c & ~a & ~d  # ink on the anti-diagonal: delete the lower-left pixel
        if not (main.any() or anti.any()):
            return ink, removed
        ys, xs = np.nonzero(main)
        clear = set(zip((ys + 1).tolist(), (xs + 1).tolist(), strict=True))
        ys, xs = np.nonzero(anti)
        clear |= set(zip((ys + 1).tolist(), xs.tolist(), strict=True))
        for y, x in clear:
            if ink[y, x]:
                ink[y, x] = False
                removed += 1


def boundary_samples(boundaries, step: float = 1 / 16) -> np.ndarray:
    """Points on every boundary edge at spacing at most `step`, endpoints included."""
    chunks = []
    for b in boundaries:
        v = np.asarray(b.vertices, dtype=float)
        w = np.roll(v, -1, axis=0)
        for p, q in zip(v, w, strict=True):
            n = max(1, int(np.ceil(np.linalg.norm(q - p) / step)))
            t = np.linspace(0.0, 1.0, n + 1)[:, None]
            chunks.append(p + t * (q - p))
    return np.vstack(chunks)


def describe(ink: np.ndarray) -> dict:
    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.geometry import trace_boundaries

    boundaries = trace_boundaries(ink)
    topology = reference_topology(boundaries)
    pinches = sum(len(b.vertices) - len({tuple(v) for v in b.vertices}) for b in boundaries)
    components = int(ndimage.label(ink)[1])  # default structure: 4-connectivity
    return {
        "boundaries": boundaries,
        "rings": len(boundaries),
        "components": components,
        "contacts": len(topology["contacts"]),
        "pinches": pinches,
        "ink_pixels": int(ink.sum()),
    }


def compare(before: dict, after: dict) -> float:
    """Two-sided Hausdorff distance of the samples; within 1/32 pixel of the exact value."""
    from scipy.spatial import cKDTree

    a = boundary_samples(before["boundaries"])
    b = boundary_samples(after["boundaries"])
    return float(max(cKDTree(b).query(a)[0].max(), cKDTree(a).query(b)[0].max()))


def main() -> None:
    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    out = ROOT / "png_split"
    out.mkdir(exist_ok=True)
    assets, report = [], []
    for asset in manifest["assets"]:
        ink = np.asarray(Image.open(ROOT / asset["png_path"]).convert("L")) < 128
        merged = np.asarray(Image.open(ROOT / "png_resolved" / f"{asset['id']}.png").convert("L")) < 128
        cut, removed = split(ink)
        Image.fromarray(np.where(cut, 0, 255).astype(np.uint8)).save(out / f"{asset['id']}.png")
        assets.append(dict(asset, png_path=f"png_split/{asset['id']}.png", removed_pixels=removed))
        original = describe(ink)
        entry = {"id": asset["id"]}
        for name, edited, changed in (
            ("merge", merged, int((merged & ~ink).sum())),
            ("split", cut, removed),
        ):
            result = describe(edited)
            entry[name] = {
                "changed_pixels": changed,
                "changed_share_of_ink": changed / original["ink_pixels"],
                "rings": result["rings"],
                "components": result["components"],
                "contacts": result["contacts"],
                "pinches": result["pinches"],
                "hausdorff_to_original": compare(original, result),
            }
        entry["original"] = {k: original[k] for k in ("rings", "components", "contacts", "pinches", "ink_pixels")}
        report.append(entry)
        print(json.dumps(entry), flush=True)
    split_manifest = dict(manifest, name=manifest["name"] + ", contact-split", assets=assets)
    (ROOT / "manifest_split.json").write_text(json.dumps(split_manifest, indent=1), encoding="utf-8")
    (ROOT / "edit_evaluation.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
