"""Synthetic CAD parts with known design geometry (ground truth for the line-arc profiles).

Four parts are defined in millimetres by lines and circular arcs (a flange with a
bolt circle, a plate with holes and a slot, an L-bracket with fillets and a
stadium-shaped link). Each is rasterized as a filled silhouette, so that its
outline is the profile a CAD user wants, at 2, 4 and 8 pixels per millimetre:
every pixel is set when more than half of it, measured by 8x8 supersampling,
lies inside the part. The pixel boundary of the bitmap is then vectorized by
the clearance-repaired line-arc rings, with and without two-piece rings, at
epsilon = 1 and 2 pixels, and certified against the pixel boundary.

Against the design geometry the script records
* the two-sided Hausdorff distance between the profile and the design outline
  (both sampled at 1/8 pixel), in pixels and in millimetres;
* for every design circle (holes, outer discs): the pieces and arcs of the
  profile that lie on it (both end points within 1.5 pixels of the circle),
  and the largest relative radius error and centre offset of those arcs;
* pieces of the profile against the number of design primitives.

Usage:
    python examples/synthetic_parts.py examples/synthetic_parts/results.json [workers]
"""

import json
import math
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

SCALES = (2.0, 4.0, 8.0)
EPSILONS = (1.0, 2.0)
SUPERSAMPLE = 8
MARGIN_MM = 4.0
# Design primitives per part, a full circle counted as two arcs (the fewest bulge
# segments that close it): flange 8 circles; plate 4 lines + 4 corner arcs, 2 holes,
# a slot of 2 lines + 2 arcs; bracket 6 lines + 1 fillet, 2 holes; link 2 lines +
# 2 arcs, 2 holes, a slot of 2 lines + 2 arcs.
PRIMITIVES = {"flange": 16, "plate": 16, "bracket": 11, "link": 12}


def parts() -> dict:
    """Design geometry: shapely shape (mm) and its full circles (centre, radius)."""
    import shapely
    from shapely.geometry import Point

    def disc(x, y, r):
        return Point(x, y).buffer(r, quad_segs=1024)

    def stadium(x0, y0, x1, y1, r):
        return shapely.LineString([(x0, y0), (x1, y1)]).buffer(r, quad_segs=1024)

    result = {}
    bolts = [(50 + 35 * math.cos(k * math.pi / 3), 50 + 35 * math.sin(k * math.pi / 3)) for k in range(6)]
    flange = disc(50, 50, 48).difference(disc(50, 50, 20))
    for x, y in bolts:
        flange = flange.difference(disc(x, y, 5))
    result["flange"] = (flange, [((50, 50), 48), ((50, 50), 20)] + [((x, y), 5) for x, y in bolts])

    plate = shapely.box(10, 10, 110, 70).buffer(8, quad_segs=1024).buffer(0)
    plate = plate.difference(disc(25, 40, 8)).difference(disc(95, 40, 8))
    plate = plate.difference(stadium(45, 40, 75, 40, 6))
    result["plate"] = (plate, [((25, 40), 8), ((95, 40), 8)])

    bracket = shapely.union_all([shapely.box(0, 0, 90, 20), shapely.box(0, 0, 20, 80)])
    fillet = shapely.box(20, 20, 30, 30).difference(disc(30, 30, 10))
    bracket = bracket.union(fillet)
    bracket = bracket.difference(disc(10, 65, 5)).difference(disc(75, 10, 5))
    result["bracket"] = (bracket, [((10, 65), 5), ((75, 10), 5)])

    link = stadium(20, 30, 100, 30, 18)
    link = link.difference(disc(20, 30, 9)).difference(disc(100, 30, 9))
    link = link.difference(stadium(45, 30, 75, 30, 5))
    result["link"] = (link, [((20, 30), 18), ((100, 30), 18), ((20, 30), 9), ((100, 30), 9)])
    return result


def rasterize(shape, scale: float):
    """Bitmap (ink = True) and the affine map mm -> pixel (y up)."""
    from matplotlib.path import Path as MplPath

    minx, miny, maxx, maxy = shape.bounds
    width = int(math.ceil((maxx - minx + 2 * MARGIN_MM) * scale))
    height = int(math.ceil((maxy - miny + 2 * MARGIN_MM) * scale))
    ox, oy = minx - MARGIN_MM, miny - MARGIN_MM
    n = SUPERSAMPLE
    offsets = (np.arange(n) + 0.5) / n
    xs = (np.arange(width)[:, None] + offsets[None, :]).ravel()
    ys = (np.arange(height)[:, None] + offsets[None, :]).ravel()
    gx, gy = np.meshgrid(xs, ys)
    points = np.column_stack([gx.ravel() / scale + ox, gy.ravel() / scale + oy])
    inside = np.zeros(len(points), dtype=bool)
    polygons = getattr(shape, "geoms", [shape])
    for polygon in polygons:
        hit = MplPath(np.asarray(polygon.exterior.coords)).contains_points(points)
        for interior in polygon.interiors:
            hit &= ~MplPath(np.asarray(interior.coords)).contains_points(points)
        inside |= hit
    coverage = inside.reshape(height * n, width * n).reshape(height, n, width, n).mean(axis=(1, 3))
    # Row 0 of the image is the top: y (up) = height - row.
    ink = coverage[::-1] > 0.5
    return ink, (ox, oy)


def arc_circle(a, b, beta):
    a, b = np.asarray(a, float), np.asarray(b, float)
    factor = (1 - beta * beta) / (4 * beta)
    centre = (a + b) / 2 + factor * np.array([a[1] - b[1], b[0] - a[0]])
    chord = float(np.hypot(*(b - a)))
    return centre, chord * (1 + beta * beta) / (4 * abs(beta))


def samples(pieces, step):
    from certified_vectorization.curves import evaluate

    chunks = []
    for piece in pieces:
        if piece.kind == "line":
            a, b = (np.asarray(piece.params[k], float) for k in ("a", "b"))
            length = float(np.hypot(*(b - a)))
        else:
            arc = piece.params["arc"]
            a, b = np.asarray(arc["a"], float), np.asarray(arc["b"], float)
            _, radius = arc_circle(a, b, arc["bulge"])
            length = radius * 4 * math.atan(abs(arc["bulge"]))
        count = max(2, int(math.ceil(length / step)) + 1)
        chunks.append(evaluate(piece, np.linspace(0.0, 1.0, count)))
    return np.vstack(chunks)


def outline_samples(shape, step):
    chunks = []
    for polygon in getattr(shape, "geoms", [shape]):
        for ring in [polygon.exterior, *polygon.interiors]:
            coords = np.asarray(ring.coords)
            for p, q in zip(coords[:-1], coords[1:], strict=True):
                count = max(1, int(math.ceil(np.hypot(*(q - p)) / step)))
                t = np.linspace(0.0, 1.0, count, endpoint=False)[:, None]
                chunks.append(p + t * (q - p))
    return np.vstack(chunks)


def run(job):
    name, scale, epsilon, two = job
    from scipy.spatial import cKDTree
    from shapely import affinity

    from certified_vectorization.certification import certify
    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.geometry import trace_boundaries
    from certified_vectorization.models import Candidate
    from certified_vectorization.optimal_arcs import (
        clear_line_arc_rings,
        dense_nodes,
        line_arc_pieces,
    )

    shape, circles = parts()[name]
    ink, (ox, oy) = rasterize(shape, scale)
    boundaries = trace_boundaries(ink)
    components = [r["component_id"] for r in reference_topology(boundaries)["rings"]]
    spacing, delta = 0.5, 0.05
    tolerance = epsilon - spacing / 2 - 2 * delta - 1e-6
    started = time.perf_counter()
    points = [dense_nodes(b) for b in boundaries]
    rings, info = clear_line_arc_rings(points, tolerance, two_pieces=two)
    seconds = time.perf_counter() - started
    pieces = []
    for k, (p, r) in enumerate(zip(points, rings, strict=True)):
        pieces += line_arc_pieces(p, r, k, components[k])
    proof = certify(Candidate("line_arc", "line_arc", pieces), boundaries, epsilon, spacing, delta)
    # Design outline in pixel coordinates (y up).
    design = affinity.affine_transform(shape, [scale, 0, 0, scale, -ox * scale, -oy * scale])
    model_points = samples(pieces, 1 / 8)
    design_points = outline_samples(design, 1 / 8)
    to_design = cKDTree(design_points).query(model_points)[0].max()
    to_model = cKDTree(model_points).query(design_points)[0].max()
    deviation = float(max(to_design, to_model))
    recovered = []
    for (cx, cy), radius_mm in circles:
        centre = np.array([(cx - ox) * scale, (cy - oy) * scale])
        radius = radius_mm * scale
        on = []
        for piece in pieces:
            ends = (piece.params["arc"]["a"], piece.params["arc"]["b"]) if piece.kind == "circle" else (
                piece.params["a"], piece.params["b"])
            if all(abs(np.hypot(*(np.asarray(e) - centre)) - radius) <= 1.5 for e in ends):
                on.append(piece)
        arcs = [p for p in on if p.kind == "circle"]
        errors = [arc_circle(p.params["arc"]["a"], p.params["arc"]["b"], p.params["arc"]["bulge"]) for p in arcs]
        recovered.append(
            {
                "radius_px": radius,
                "pieces": len(on),
                "arcs": len(arcs),
                "max_radius_error": max((abs(r - radius) / radius for _, r in errors), default=None),
                "max_centre_offset_px": max(
                    (float(np.hypot(*(c - centre))) for c, _ in errors), default=None
                ),
            }
        )
    return {
        "part": name,
        "scale_px_per_mm": scale,
        "epsilon": epsilon,
        "two_pieces": two,
        "image": list(ink.shape),
        "rings": len(boundaries),
        "pixel_edges": sum(len(b.vertices) for b in boundaries),
        "design_primitives": PRIMITIVES[name],
        "pieces": len(pieces),
        "arcs": sum(p.kind == "circle" for p in pieces),
        "lower_bound": info["lower_bound"],
        "certificate_status": proof["status"],
        "certified_upper_bound": proof.get("hausdorff_upper_bound"),
        "design_deviation_px": deviation,
        "design_deviation_mm": deviation / scale,
        "circles": recovered,
        "search_seconds": seconds,
    }


def main() -> None:
    output = Path(sys.argv[1])
    workers = int(sys.argv[2]) if len(sys.argv) > 2 else 4
    jobs = [
        (name, scale, epsilon, two)
        for name in parts()
        for scale in SCALES
        for epsilon in EPSILONS
        for two in (False, True)
    ]
    with ProcessPoolExecutor(workers) as pool:
        records = list(pool.map(run, jobs))
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(json.dumps({"records": records}, indent=1), encoding="utf-8")
    for r in records:
        circles = r["circles"]
        print(
            r["part"], r["scale_px_per_mm"], r["epsilon"], r["two_pieces"], r["pieces"],
            r["certificate_status"], round(r["design_deviation_px"], 3),
            [(c["pieces"], c["arcs"]) for c in circles],
            flush=True,
        )


if __name__ == "__main__":
    main()
