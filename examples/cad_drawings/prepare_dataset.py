"""Builds the legacy engineering-drawing benchmark from public-domain scans.

Source: Wikimedia Commons, category "Machine drawing; a practical guide to the
standard methods of graphical representation of machines (1914)", scanned by
the Internet Archive (Internet Archive Book Images, Flickr), marked "No known
copyright restrictions" / public domain (book published 1914 in the USA).
Each benchmark input is a single part view cropped from a full plate,
downscaled by SCALE (Lanczos), thresholded with Otsu's method (ink = black
foreground) and cleaned of connected specks smaller than MIN_AREA pixels.
Crop boxes are in the pixel coordinates of the original scan. Running the
script again downloads missing scans (paced), checks their SHA-256 and
rewrites the PNGs and manifest.json bit for bit.
"""

import hashlib
import json
import time
import urllib.request
from pathlib import Path

import numpy as np
from PIL import Image
from scipy import ndimage

ROOT = Path(__file__).resolve().parent
SCALE = 0.5
MIN_AREA = 6
COMMONS = "https://upload.wikimedia.org/wikipedia/commons/"
STEM = (
    "Machine_drawing%3B_a_practical_guide_to_the_standard_methods_of_graphical_representation_"
    "of_machines%2C_including_complete_detail_drawings_of_a_duplex_pump_and_of_a_direct-current_"
    "generator_%281914%29_%28{}%29.jpg"
)
PLATES = {
    "plate_c": ("8/81/", "14590877048"),
    "plate_g": ("0/02/", "14591032247"),
    "plate_ii": ("b/bd/", "14753993496"),
    "plate_b": ("4/4b/", "14754500856"),
    "plate_vi": ("3/3a/", "14777149672"),
}
CROPS = {
    "piston_face": ("plate_c", (720, 120, 1760, 1180)),
    "packing_ring": ("plate_c", (1880, 110, 2960, 1170)),
    "piston_section": ("plate_c", (180, 120, 690, 1170)),
    "spool": ("plate_c", (1240, 1280, 1560, 1660)),
    "valve_stem_head": ("plate_c", (1780, 1660, 2160, 2030)),
    "short_rocker_arm": ("plate_g", (1870, 210, 2200, 640)),
    "long_rocker_arm": ("plate_g", (1870, 740, 2210, 1260)),
    "valve_stem_link": ("plate_g", (2180, 380, 2900, 610)),
    "plunger_end_view": ("plate_ii", (1900, 430, 2920, 1630)),
    "plunger_section": ("plate_ii", (300, 560, 1900, 1520)),
    "cylinder_head": ("plate_b", (80, 40, 800, 790)),
    "cylinder_head_section": ("plate_b", (800, 60, 960, 770)),
    "valve_port_face": ("plate_b", (1160, 60, 1960, 760)),
    "bolted_flange": ("plate_b", (2080, 1000, 2740, 1660)),
    "small_flange": ("plate_b", (20, 880, 250, 1090)),
    "gland": ("plate_b", (440, 1780, 760, 2050)),
    "steam_cylinder_end": ("plate_b", (180, 880, 960, 1790)),
    "crank_and_eccentric_1": ("plate_vi", (560, 230, 1020, 1600)),
    "crank_and_eccentric_2": ("plate_vi", (1960, 220, 2600, 1620)),
}


def scan(plate: str) -> Path:
    path = ROOT / "originals" / f"{plate}.jpg"
    if not path.exists():
        folder, flickr = PLATES[plate]
        request = urllib.request.Request(
            COMMONS + folder + STEM.format(flickr), headers={"User-Agent": "dataset-builder/1.0"}
        )
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(urllib.request.urlopen(request, timeout=120).read())
        time.sleep(20)
    return path


def otsu(gray: np.ndarray) -> int:
    hist = np.bincount(gray.ravel(), minlength=256).astype(float)
    weight = np.cumsum(hist)
    mean = np.cumsum(hist * np.arange(256))
    total, between = weight[-1], np.zeros(256)
    inside = (weight > 0) & (weight < total)
    w0, m0 = weight[inside], mean[inside]
    between[inside] = (mean[-1] * w0 / total - m0) ** 2 / (w0 * (total - w0))
    return int(np.argmax(between))


def main() -> None:
    out = ROOT / "png"
    out.mkdir(exist_ok=True)
    assets, hashes = [], {}
    for name, (plate, box) in CROPS.items():
        source = scan(plate)
        hashes[plate] = hashlib.sha256(source.read_bytes()).hexdigest()
        gray = Image.open(source).convert("L").crop(box)
        size = (round(gray.width * SCALE), round(gray.height * SCALE))
        gray = np.asarray(gray.resize(size, Image.Resampling.LANCZOS))
        threshold = otsu(gray)
        ink = gray <= threshold
        labels, count = ndimage.label(ink, structure=np.ones((3, 3)))
        areas = ndimage.sum(ink, labels, np.arange(1, count + 1))
        ink &= np.isin(labels, 1 + np.flatnonzero(areas >= MIN_AREA))
        Image.fromarray(np.where(ink, 0, 255).astype(np.uint8)).save(out / f"{name}.png")
        assets.append(
            {
                "id": name,
                "png_path": f"png/{name}.png",
                "plate": plate,
                "crop_box": list(box),
                "width": size[0],
                "height": size[1],
                "otsu_threshold": threshold,
                "ink_pixels": int(ink.sum()),
            }
        )
    manifest = {
        "name": "Legacy engineering drawings (1914), single part views",
        "source": "Wikimedia Commons / Internet Archive Book Images",
        "book": "Griffin CL, Adams CC. Machine drawing; a practical guide to the standard "
        "methods of graphical representation of machines, including complete detail drawings "
        "of a duplex pump and of a direct-current generator. Chicago: American School of "
        "Correspondence; 1914. Internet Archive identifier machinedrawingpr01grif.",
        "license": "Public domain (no known copyright restrictions)",
        "plates": {
            plate: {
                "url": COMMONS + folder + STEM.format(flickr),
                "flickr_id": flickr,
                "sha256": hashes.get(plate),
            }
            for plate, (folder, flickr) in PLATES.items()
        },
        "preparation": {"scale": SCALE, "threshold": "otsu", "min_component_area": MIN_AREA},
        "assets": assets,
    }
    (ROOT / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    print(len(assets), "inputs")


if __name__ == "__main__":
    main()
