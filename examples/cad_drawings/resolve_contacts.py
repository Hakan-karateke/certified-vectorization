"""Contact-resolved variant of the legacy-drawing benchmark (explicit reference edit).

On a 4-connected pixel boundary, point contacts between rings and pinches of a
ring occur exactly at 2x2 blocks whose ink pixels touch only diagonally (a
checkerboard block). This script fills one white pixel of every such block,
repeating until none is left (filling can create a new block next to it), and
writes the edited bitmaps to png_resolved/ together with manifest_resolved.json.
Ink is only added, so every stroke that touched diagonally becomes 4-connected.
The number of added pixels and the remaining contacts and pinches are recorded,
so that the edit is explicit and reproducible.

Usage:
    python examples/cad_drawings/resolve_contacts.py
"""

import json
import sys
from pathlib import Path

import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT.parents[1] / "src"))


def resolve(ink: np.ndarray) -> tuple[np.ndarray, int]:
    ink = ink.copy()
    added = 0
    while True:
        a, b = ink[:-1, :-1], ink[:-1, 1:]
        c, d = ink[1:, :-1], ink[1:, 1:]
        main = a & d & ~b & ~c  # ink on the main diagonal: fill the upper-right pixel
        anti = b & c & ~a & ~d  # ink on the anti-diagonal: fill the upper-left pixel
        if not (main.any() or anti.any()):
            return ink, added
        ys, xs = np.nonzero(main)
        fill = set(zip(ys.tolist(), (xs + 1).tolist(), strict=True))
        ys, xs = np.nonzero(anti)
        fill |= set(zip(ys.tolist(), xs.tolist(), strict=True))
        for y, x in fill:
            if not ink[y, x]:
                ink[y, x] = True
                added += 1


def main() -> None:
    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.geometry import trace_boundaries

    manifest = json.loads((ROOT / "manifest.json").read_text(encoding="utf-8"))
    out = ROOT / "png_resolved"
    out.mkdir(exist_ok=True)
    assets, report = [], []
    for asset in manifest["assets"]:
        ink = np.asarray(Image.open(ROOT / asset["png_path"]).convert("L")) < 128
        fixed, added = resolve(ink)
        Image.fromarray(np.where(fixed, 0, 255).astype(np.uint8)).save(out / f"{asset['id']}.png")
        boundaries = trace_boundaries(fixed)
        contacts = len(reference_topology(boundaries)["contacts"])
        pinches = sum(len(b.vertices) - len({tuple(v) for v in b.vertices}) for b in boundaries)
        entry = dict(asset, png_path=f"png_resolved/{asset['id']}.png", added_pixels=added)
        entry["ink_pixels"] = int(fixed.sum())
        assets.append(entry)
        report.append(
            {
                "id": asset["id"],
                "added_pixels": added,
                "ink_pixels_before": int(ink.sum()),
                "rings_after": len(boundaries),
                "contacts_after": contacts,
                "pinches_after": pinches,
            }
        )
        print(report[-1], flush=True)
    resolved = dict(manifest, name=manifest["name"] + ", contact-resolved", assets=assets)
    (ROOT / "manifest_resolved.json").write_text(json.dumps(resolved, indent=1), encoding="utf-8")
    (ROOT / "resolve_report.json").write_text(json.dumps(report, indent=1), encoding="utf-8")


if __name__ == "__main__":
    main()
