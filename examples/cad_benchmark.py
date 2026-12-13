"""CAD benchmark: legacy engineering drawings and the G1 icon subset.

For every input and tolerance the script runs, at the native pixel grid of the
input (no resampling):

* the contact-preserving joint minimal polygon (anytime branch and bound,
  default limit of 300 outer nodes; the optimality gap is reported);
* the minimal line-arc ring (ring-wise, node-restricted);
* the G1 candidate generator on the minimal line-arc rings
  (``tangent_continuity.g1_smooth``), same piece count;
* the independent certificate (Hausdorff bound and topology) for each model;
* lossless DXF export of the line-arc and G1 models with read-back deviation;
* Potrace 1.16 (default settings) and the certificate applied to its output
  (once per input).

Usage:
    python examples/cad_benchmark.py drawings examples/cad_drawings/manifest.json \
        .tmp/potrace/potrace-1.16.win64/potrace.exe examples/cad_drawings/results
    python examples/cad_benchmark.py icons examples/icon_dataset/manifest.json \
        - examples/icon_dataset/g1_subset --ids-file examples/icon_dataset/g1_ids.json
"""

import argparse
import io
import json
import os
import statistics
import subprocess
import sys
import tempfile
import time
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).parent))

EPSILONS = (1.0, 2.0)
# Sensitivity runs override these through the environment (inherited by the workers).
SEARCH_LIMIT = int(os.environ.get("CV_SEARCH_LIMIT", "300"))
CLEARANCE = float(os.environ.get("CV_CLEARANCE", "0.25"))
TWO_PIECES = os.environ.get("CV_TWO_PIECES", "0") == "1"


def _load(png: str, native: bool) -> np.ndarray:
    if native:
        return np.asarray(Image.open(png).convert("L")) < 128
    from certified_vectorization.imaging import normalize_image

    mask, _ = normalize_image(io.BytesIO(Path(png).read_bytes()), 127, 20)
    return mask


def _turn_stats(turns: np.ndarray, smooth: np.ndarray) -> dict:
    values = np.degrees(np.abs(turns[smooth]))
    if not len(values):
        return {"smooth_joints": 0}
    return {
        "smooth_joints": int(len(values)),
        "max_turn_deg": float(values.max()),
        "median_turn_deg": float(np.median(values)),
        "share_within_1deg": float(np.mean(values <= 1.0)),
        "share_within_3deg": float(np.mean(values <= 3.0)),
    }


def _proof(certify, candidate, boundaries, epsilon, spacing, delta) -> dict:
    started = time.perf_counter()
    proof = certify(candidate, boundaries, epsilon, spacing, delta)
    return {
        "certificate_status": proof["status"],
        "certified_upper_bound": proof.get("hausdorff_upper_bound"),
        "topology_method": proof.get("topology_method"),
        "certificate_reasons": proof["reasons"][:3],
        "certify_seconds": time.perf_counter() - started,
    }


def potrace_record(mask, boundaries, components, contacts, executable, options=()) -> dict:
    """Potrace (default settings unless `options`) on the same bitmap, then the certificate."""
    from certify_potrace import DELTA, SPACING, _area, _dense
    from compare_potrace import UNIT, flatten, parse_paths
    from scipy.optimize import linear_sum_assignment
    from scipy.spatial import cKDTree

    from certified_vectorization.certification import certify
    from certified_vectorization.curves import new_piece
    from certified_vectorization.models import Candidate

    with tempfile.TemporaryDirectory() as temporary:
        bitmap, target = Path(temporary) / "input.pbm", Path(temporary) / "output.svg"
        Image.fromarray(np.where(mask, 0, 255).astype("uint8")).convert("1").save(bitmap)
        started = time.perf_counter()
        subprocess.run(
            [
                executable,
                *options,
                "-b",
                "svg",
                "-u",
                str(UNIT),
                "-r",
                "72",
                str(bitmap),
                "-o",
                str(target),
            ],
            check=True,
            capture_output=True,
        )
        seconds = time.perf_counter() - started
        paths = parse_paths(target.read_text(encoding="utf-8"))
    record = {
        "potrace_rings": len(paths),
        "pieces": sum(len(ring) for ring in paths),
        "cubics": sum(kind == "cubic" for ring in paths for kind, _ in ring),
        "potrace_seconds": seconds,
        "options": list(options),
    }
    if len(paths) != len(boundaries):
        return {**record, "status": "ring_count_mismatch"}
    flat = [_dense(flatten(ring)) for ring in paths]
    reference = [_dense(np.asarray(b.vertices, dtype=float)) for b in boundaries]
    trees = [cKDTree(points) for points in reference]
    cost = np.empty((len(flat), len(reference)))
    for i, points in enumerate(flat):
        own = cKDTree(points)
        for j, tree in enumerate(trees):
            cost[i, j] = max(tree.query(points)[0].max(), own.query(reference[j])[0].max())
    rows, columns = linear_sum_assignment(cost)
    pieces = []
    for i, j in zip(rows.tolist(), columns.tolist(), strict=True):
        ring = paths[i]
        if _area(flatten(ring)) * _area(np.asarray(boundaries[j].vertices, dtype=float)) < 0:
            ring = [(kind, points[::-1]) for kind, points in ring[::-1]]
        first = position = np.asarray(ring[0][1][0], dtype=float)
        for index, (kind, points) in enumerate(ring):
            points = [np.asarray(p, dtype=float) for p in points]
            points[0] = position
            if index == len(ring) - 1:
                if np.hypot(*(points[-1] - first)) > 1e-6:
                    raise ValueError("Potrace ring is not closed.")
                points[-1] = first
            position = points[-1]
            if kind == "line":
                if np.array_equal(points[0], points[1]):
                    continue
                params = {"a": points[0].tolist(), "b": points[1].tolist()}
                pieces.append(new_piece("line", params, [0.0, 1.0], j, components[j]))
            else:
                params = {"controls": [p.tolist() for p in points]}
                pieces.append(new_piece("bezier", params, [0.0, 1.0], j, components[j]))
    pieces.sort(key=lambda piece: piece.boundary_id)
    proof = _proof(
        certify, Candidate("potrace", "bezier", pieces), boundaries, 1000.0, SPACING, DELTA
    )
    return {
        **record,
        "status": "certified",
        "matching_cost": float(cost[rows, columns].max()),
        "topology_proven": proof["certificate_status"] == "proven"
        or proof["topology_method"] not in (None, "undetermined"),
        **proof,
    }


def case(arguments: tuple) -> dict:
    identifier, png, epsilon, native, executable, dxf_dir = arguments
    from certified_vectorization.certification import certify
    from certified_vectorization.certified_dxf import roundtrip_deviation, write_certified_dxf
    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.fitting import polygon_pieces
    from certified_vectorization.geometry import trace_boundaries
    from certified_vectorization.models import Boundary, Candidate
    from certified_vectorization.optimal_arcs import (
        clear_line_arc_rings,
        dense_nodes,
        line_arc_pieces,
        min_piece_ring,
        piece_conflicts,
    )
    from certified_vectorization.optimal_polygon import constrained_min_link, node_sequence
    from certified_vectorization.tangent_continuity import g1_smooth_rings

    mask = _load(png, native)
    boundaries = trace_boundaries(mask)
    topology = reference_topology(boundaries)
    components = [r["component_id"] for r in topology["rings"]]
    spacing = min(0.5, max(0.05, epsilon / 4))
    delta = min(0.025, max(0.0001, epsilon / 32))
    record = {
        "id": identifier,
        "epsilon": epsilon,
        "width": int(mask.shape[1]),
        "height": int(mask.shape[0]),
        "rings": len(boundaries),
        "reference_edges": sum(len(b.vertices) for b in boundaries),
        "contacts": len(topology["contacts"]),
    }

    if native:
        started = time.perf_counter()
        nodes = [node_sequence(boundary, 2) for boundary in boundaries]
        info = constrained_min_link(nodes, epsilon - spacing / 2 - 1e-6, CLEARANCE, SEARCH_LIMIT)
        seconds = time.perf_counter() - started
        polygon = {
            key: info[key]
            for key in (
                "edge_count",
                "lower_bound",
                "optimal",
                "feasible",
                "gap",
                "incumbent_source",
                "dive_nodes",
                "search_nodes",
                "ringwise_edge_count",
            )
        }
        polygon["search_seconds"] = seconds
        if info["feasible"]:
            rings = [
                Boundary([tuple(map(float, n[i])) for i in cycle], b.kind, b.original_vertex_count)
                for b, n, cycle in zip(boundaries, nodes, info["cycles"], strict=True)
            ]
            pieces = [p for i, b in enumerate(rings) for p in polygon_pieces(b, i, components[i])]
            polygon.update(
                _proof(
                    certify,
                    Candidate("polygon", "polygon", pieces),
                    boundaries,
                    epsilon,
                    spacing,
                    delta,
                )
            )
        if not info["optimal"]:
            # Same limit without the dive: what the search alone would return.
            plain = constrained_min_link(
                nodes, epsilon - spacing / 2 - 1e-6, CLEARANCE, SEARCH_LIMIT, dive=False
            )
            polygon["without_dive"] = {
                "edge_count": plain["edge_count"] if plain["feasible"] else None,
                "gap": plain["gap"],
                "incumbent_source": plain["incumbent_source"],
            }
        record["polygon"] = polygon

    tolerance = epsilon - spacing / 2 - 2 * delta - 1e-6
    started = time.perf_counter()
    point_sets = [dense_nodes(boundary) for boundary in boundaries]
    if TWO_PIECES:
        ringwise = [min_piece_ring(points, tolerance, two_pieces=True) for points in point_sets]
    else:
        ringwise = [min_piece_ring(points, tolerance) for points in point_sets]
    ringwise_seconds = time.perf_counter() - started
    results, clearance = clear_line_arc_rings(
        point_sets, tolerance, clearance=CLEARANCE, results=ringwise, two_pieces=TWO_PIECES
    )
    line_arc_seconds = time.perf_counter() - started
    record["line_arc_ringwise"] = {
        "pieces": sum(r["piece_count"] for r in ringwise),
        "lower_bound": sum(r["lower_bound"] for r in ringwise),
        "conflicting_pieces": len(piece_conflicts(list(zip(point_sets, ringwise, strict=True)))),
        "search_seconds": ringwise_seconds,
    }
    started = time.perf_counter()
    smooth, reverted = g1_smooth_rings(point_sets, results, tolerance)
    g1_seconds = time.perf_counter() - started
    models = {}
    for name, rings in (("line_arc", results), ("g1", smooth)):
        pieces = []
        for index, (points, result) in enumerate(zip(point_sets, rings, strict=True)):
            pieces += line_arc_pieces(points, result, index, components[index])
        models[name] = pieces
        entry = {
            "pieces": len(pieces),
            "arcs": sum(p.kind == "circle" for p in pieces),
            "lower_bound": clearance["lower_bound"],
            "gap": len(pieces) - clearance["lower_bound"],
            "repair_rounds": clearance["repair_rounds"],
            "search_seconds": line_arc_seconds if name == "line_arc" else g1_seconds,
        }
        entry.update(
            _proof(certify, Candidate(name, name, pieces), boundaries, epsilon, spacing, delta)
        )
        with tempfile.TemporaryDirectory() as temporary:
            target = Path(dxf_dir or temporary) / f"{identifier}_eps{epsilon:g}_{name}.dxf"
            write_certified_dxf(pieces, target)
            entry["dxf_deviation"] = max(roundtrip_deviation(pieces, target).values())
            entry["dxf_bytes"] = target.stat().st_size
        record[name] = entry
    turns_before = np.concatenate([np.asarray(s["turns_before"]) for s in smooth])
    turns_after = np.concatenate([np.asarray(s["turns_after"]) for s in smooth])
    corners = np.concatenate([np.asarray(s["corners_after"], dtype=bool) for s in smooth])
    record["g1"].update(
        {
            "design_corners": int(corners.sum()),
            "before": _turn_stats(turns_before, ~corners),
            "after": _turn_stats(turns_after, ~corners),
            "node_shifts": sum(s.get("node_shifts", 0) for s in smooth),
            "reverted_rings": reverted,
            "unverified_pieces": sum(s.get("unverified_pieces", 0) for s in smooth),
        }
    )
    if executable and epsilon == EPSILONS[0]:
        record["potrace"] = potrace_record(
            mask, boundaries, components, topology["contacts"], executable
        )
    return record


def safe(arguments: tuple) -> dict:
    try:
        return case(arguments)
    except Exception as error:  # noqa: BLE001 - every failure is recorded
        return {"id": arguments[0], "epsilon": arguments[2], "failed": repr(error)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("mode", choices=("drawings", "icons"))
    parser.add_argument("manifest", type=Path)
    parser.add_argument("potrace", help="potrace executable, or - to skip")
    parser.add_argument("output", type=Path)
    parser.add_argument("--ids-file", type=Path)
    parser.add_argument("--workers", type=int, default=6)
    options = parser.parse_args()
    manifest = json.loads(options.manifest.read_text(encoding="utf-8"))
    wanted = None
    if options.ids_file:
        wanted = set(json.loads(options.ids_file.read_text(encoding="utf-8"))["ids"])
    native = options.mode == "drawings"
    executable = None if options.potrace == "-" else str(Path(options.potrace).resolve())
    options.output.mkdir(parents=True, exist_ok=True)
    dxf_dir = None
    if native:
        dxf_dir = options.output / "dxf"
        dxf_dir.mkdir(exist_ok=True)
    jobs = [
        (
            asset["id"],
            str(options.manifest.parent / asset["png_path"]),
            epsilon,
            native,
            executable,
            str(dxf_dir) if dxf_dir else None,
        )
        for asset in manifest["assets"]
        if wanted is None or asset["id"] in wanted
        for epsilon in EPSILONS
    ]
    started = time.perf_counter()
    with ProcessPoolExecutor(options.workers) as pool:
        records = list(pool.map(safe, jobs))
    wall = time.perf_counter() - started
    (options.output / "results.json").write_text(
        json.dumps({"wall_seconds": wall, "records": records}, indent=1), encoding="utf-8"
    )
    failed = [r for r in records if "failed" in r]
    done = [r for r in records if "failed" not in r]
    summary = []
    for epsilon in EPSILONS:
        rows = [r for r in done if r["epsilon"] == epsilon]
        if not rows:
            continue
        entry = {
            "epsilon": epsilon,
            "inputs": len(rows),
            "failed": sum(r["epsilon"] == epsilon for r in failed),
        }
        for name in ("line_arc", "g1"):
            entry[name] = {
                "pieces": sum(r[name]["pieces"] for r in rows),
                "arcs": sum(r[name]["arcs"] for r in rows),
                "proven": sum(r[name]["certificate_status"] == "proven" for r in rows),
                "max_bound": max(r[name]["certified_upper_bound"] or np.inf for r in rows),
                "max_dxf_deviation": max(r[name]["dxf_deviation"] for r in rows),
                "median_seconds": statistics.median(r[name]["search_seconds"] for r in rows),
            }
        before = [r["g1"]["before"] for r in rows if r["g1"]["before"]["smooth_joints"]]
        after = [r["g1"]["after"] for r in rows if r["g1"]["after"]["smooth_joints"]]
        entry["g1"]["median_of_max_turn_before"] = statistics.median(
            b["max_turn_deg"] for b in before
        )
        entry["g1"]["median_of_max_turn_after"] = statistics.median(
            a["max_turn_deg"] for a in after
        )
        joints = sum(a["smooth_joints"] for a in after)
        entry["g1"]["smooth_joints"] = joints
        entry["g1"]["share_within_1deg_before"] = (
            sum(b["share_within_1deg"] * b["smooth_joints"] for b in before) / joints
        )
        entry["g1"]["share_within_1deg_after"] = (
            sum(a["share_within_1deg"] * a["smooth_joints"] for a in after) / joints
        )
        entry["g1"]["share_within_3deg_after"] = (
            sum(a["share_within_3deg"] * a["smooth_joints"] for a in after) / joints
        )
        if native:
            polygons = [r["polygon"] for r in rows]
            entry["polygon"] = {
                "edges": sum(p["edge_count"] for p in polygons),
                "lower_bound": sum(p["lower_bound"] for p in polygons),
                "optimal": sum(p["optimal"] for p in polygons),
                "feasible": sum(p["feasible"] for p in polygons),
                "max_gap": max((p["gap"] for p in polygons if p["gap"] is not None), default=None),
                "proven": sum(p.get("certificate_status") == "proven" for p in polygons),
                "median_seconds": statistics.median(p["search_seconds"] for p in polygons),
            }
        summary.append(entry)
    (options.output / "summary.json").write_text(json.dumps(summary, indent=1), encoding="utf-8")
    print(json.dumps({"wall_seconds": wall, "failed": failed, "summary": summary}, indent=1))


if __name__ == "__main__":
    main()
