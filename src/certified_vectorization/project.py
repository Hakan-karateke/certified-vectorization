"""Opens versioned projects from coefficients; saves atomically without refitting."""

import base64
import copy
import hashlib
import io
import json
import os
import tempfile
from dataclasses import replace
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image, ImageOps

from .certification import certify
from .curves import evaluate, is_full_conic, model_rings
from .evaluation import complexity, evaluate_candidate, reference_topology
from .fitting import polygon_pieces
from .models import AnalysisConfig, AnalysisResult, Boundary, Candidate, CurvePiece, PolynomialFit
from .rational_arcs import homogeneous_controls, is_rational_arc


def choose_candidate(result: AnalysisResult, candidate_id: str) -> AnalysisResult:
    """Selects an accepted stored candidate and builds the preview from coefficients."""
    selected = next((c for c in result.candidates if c.id == candidate_id), None)
    if selected is None or not selected.accepted:
        raise ValueError("A rejected or missing model cannot be selected.")
    selected = copy.deepcopy(selected)
    # A stored acceptance flag is not proof by itself; the coefficients are
    # re-evaluated. This neither refits nor reads the source image.
    if selected.family == "exact":
        expected = [
            p
            for i, b in enumerate(result.reference_boundaries)
            for p in polygon_pieces(b, i, result.topology["rings"][i]["component_id"])
        ]
        if len(expected) != len(selected.pieces) or any(
            p.kind != "line"
            or p.boundary_id != q.boundary_id
            or not np.array_equal(p.start, q.start)
            or not np.array_equal(p.end, q.end)
            for p, q in zip(selected.pieces, expected, strict=True)
        ):
            raise ValueError("The exact model is not identical to the reference pixel boundary.")
    spacing = selected.pieces[0].tolerances.get("sample_spacing", result.config.evaluation_spacing)
    delta = selected.pieces[0].tolerances.get("flatten", result.config.flatten_tolerance)
    if not 0.0001 <= max(delta, 0.0001) <= 1 or not 0.05 <= spacing <= 10:
        raise ValueError("Invalid stored measurement tolerances.")
    elapsed = selected.metrics.get("elapsed_seconds")
    search_parameters = selected.metrics.get("search_parameters")
    selected.reasons = []
    evaluate_candidate(
        selected,
        result.reference_boundaries,
        result.topology,
        spacing,
        max(delta, 0.0001),
        workers=result.config.evaluation_workers,
    )
    selected.complexity = complexity(
        selected, float((result.normalization or {}).get("canvas_size", [1000])[0])
    )
    selected.metrics["elapsed_seconds"] = elapsed
    if search_parameters is not None:
        selected.metrics["search_parameters"] = search_parameters
    if selected.family == "exact":
        selected.reasons = []
        selected.metrics["topology"].update(
            preserved=True,
            scope="exact_reference_identity",
            reference_exact_identity=True,
            reasons=[],
        )
    if result.config.certificate_mode != "off":
        proof = certify(
            selected,
            result.reference_boundaries,
            result.config.tolerance,
            spacing=min(0.5, max(0.05, result.config.tolerance / 4)),
            delta=min(0.025, max(0.0001, result.config.tolerance / 32)),
        )
        selected.metrics["certification"] = proof
        selected.metrics["verified_numerical_certificate"] = proof["verified_numerical_certificate"]
        selected.metrics["topology"]["analytic_isotopy_proven"] = proof["analytic_isotopy_proven"]
        if result.config.certificate_mode == "strict" and proof["status"] != "proven":
            selected.reasons.append("Strict mode: the certificate of the reopened model could not be proven.")
    if (
        selected.reasons
        or selected.metrics["hausdorff_upper_bound"] > result.config.tolerance + 1e-9
    ):
        raise ValueError(
            "Stored candidate failed the error/topology conditions: " + "; ".join(selected.reasons)
        )
    rings = model_rings(selected.pieces, result.config.flatten_tolerance)
    boundaries = [
        Boundary([tuple(p) for p in rings[i][:-1]], b.kind, b.original_vertex_count)
        for i, b in enumerate(result.reference_boundaries)
    ]
    metrics = {
        **result.metrics,
        "exported_segments": len(selected.pieces),
        "exact_normalized_pixel_boundary": selected.family == "exact",
        "sampled_symmetric_distance": selected.metrics["sampled_hausdorff"],
        "distance_sample_count": selected.metrics["sample_count"],
        "selected_error_upper_bound": selected.metrics["hausdorff_upper_bound"],
    }
    return replace(
        result,
        selected_id=candidate_id,
        boundaries=boundaries,
        metrics=metrics,
        candidates=[selected if c.id == selected.id else c for c in result.candidates],
    )


def source_image(result: AnalysisResult) -> Image.Image | None:
    """Opens the embedded or hash-verified source image on a white background.

    Returns None if the input was moved/changed; model rendering does not depend on the source.
    """
    provenance = result.provenance
    embedded = provenance.get("embedded_input_base64")
    path = Path(provenance.get("source_path", ""))
    data = (
        base64.b64decode(embedded, validate=True)
        if embedded
        else path.read_bytes()
        if path.is_file()
        else None
    )
    if data is None or hashlib.sha256(data).hexdigest() != provenance.get("source_sha256"):
        return None
    with Image.open(io.BytesIO(data)) as image:
        rgba = ImageOps.exif_transpose(image).convert("RGBA")
        return Image.alpha_composite(Image.new("RGBA", rgba.size, "white"), rgba).convert("RGB")


def _finite_tree(value: Any) -> None:
    """Rejects non-finite numbers in JSON trees."""
    if isinstance(value, float) and not np.isfinite(value):
        raise ValueError("Project contains a non-finite number.")
    if isinstance(value, dict):
        for item in value.values():
            _finite_tree(item)
    if isinstance(value, list):
        for item in value:
            _finite_tree(item)


def _validate_piece(piece: CurvePiece, boundary_count: int) -> None:
    """Validates supported parameter shapes and endpoint/validity consistency."""
    if not 0 <= piece.boundary_id < boundary_count or piece.component_id < 0:
        raise ValueError("Piece refers to an unknown boundary/component.")
    if len(piece.interval) != 2 or piece.interval[1] <= piece.interval[0]:
        raise ValueError("Piece interval must have two increasing finite endpoints.")
    p = piece.params
    if piece.kind == "line":
        if (
            np.asarray([p["a"], p["b"]]).shape != (2, 2)
            or np.linalg.norm(np.asarray(p["a"]) - p["b"]) <= 1e-12
        ):
            raise ValueError("Zero-length or malformed line segment.")
    elif is_rational_arc(piece):
        homogeneous_controls(piece)
    elif piece.kind in {"circle", "ellipse"}:
        radii = [p["radius"]] if piece.kind == "circle" else p["radii"]
        if len(p["center"]) != 2 or min(radii) <= 0 or p.get("direction", 1) not in {-1, 1}:
            raise ValueError("Invalid circle/ellipse parameters.")
        if "full_turn" in p and (p["full_turn"] is not True or not is_full_conic(piece)):
            raise ValueError(
                "The full-turn flag can be true only on the canonical [0,float(2π)] interval."
            )
    elif piece.kind == "bezier":
        if np.asarray(p["controls"]).shape != (4, 2):
            raise ValueError("A cubic Bézier must have four 2D control points.")
    elif piece.kind == "bspline":
        if (
            p["degree"] != 3
            or len(p["knots"]) != len(p["controls"]) + 4
            or len(p["controls"]) > 10000
        ):
            raise ValueError("Invalid cubic B-spline dimensions.")
        knots = np.asarray(p["knots"])
        if (
            np.any(np.diff(knots) < 0)
            or piece.interval[0] < knots[3]
            or piece.interval[1] > knots[-4]
        ):
            raise ValueError("Invalid B-spline knot/interval contract.")
        if np.asarray(p["controls"]).shape != (len(p["controls"]), 2):
            raise ValueError("B-spline control points must be 2D.")
        interior = knots[(knots > piece.interval[0]) & (knots < piece.interval[1])]
        if len(np.unique(interior)) != len(interior):
            raise ValueError("This version supports only cubic C2 splines with simple interior knots.")
    elif piece.kind == "fourier":
        order = len(p["cos"])
        if (
            not 1 <= order <= 64
            or len(p["center"]) != 2
            or np.asarray(p["cos"]).shape != (order, 2)
            or np.asarray(p["sin"]).shape != (order, 2)
        ):
            raise ValueError("Invalid Fourier coefficient dimensions.")
    else:
        raise ValueError(f"Unsupported model kind: {piece.kind}")
    endpoints = evaluate(piece, piece.interval)
    if is_rational_arc(piece) and not np.array_equal(endpoints, [piece.start, piece.end]):
        raise ValueError("Rational arc endpoints must exactly match the original coefficients.")
    if (
        endpoints.shape != (2, 2)
        or not np.isfinite(endpoints).all()
        or not np.allclose(endpoints, [piece.start, piece.end], rtol=0, atol=1e-7)
    ):
        raise ValueError("Stored endpoints are inconsistent with the curve parameters.")


def result_from_dict(data: dict[str, Any]) -> AnalysisResult:
    """Validates schemas 2.0–2.3; upgrades legacy exact 1.0 projects in memory."""
    _finite_tree(data)
    if not isinstance(data, dict):
        raise ValueError("Project root must be a JSON object.")
    if (
        data.get("format") in ("dxf", "step", "iges")
        and "selected_model" in data
        and "cad_file" in data
    ):
        raise ValueError(
            "This file is a CAD mapping record. Select the model.json project to reopen it in the application."
        )
    version = data.get("schema_version")
    if version not in {"1.0", "2.0", "2.1", "2.2", "2.3", "2.4"}:
        raise ValueError(f"Unsupported project version: {version}. Update the application.")
    try:
        # Projects before 2.4 were produced from images resampled to a 1000-unit plane.
        config = AnalysisConfig(**{"working_size": 1000, **data["config"]})
        plane = float(data["normalization"].get("canvas_size", [1000])[0])
        boundaries = [Boundary(**b) for b in data["boundaries"]]
        polynomial = PolynomialFit(**data["polynomial"]) if data.get("polynomial") else None
        if polynomial is not None:
            if (
                not 2 <= polynomial.degree <= 12
                or len(polynomial.terms) > 91
                or not polynomial.terms
            ):
                raise ValueError("Invalid degree/term limit for the implicit polynomial.")
            powers = set()
            for i, j, _ in polynomial.terms:
                if (
                    not isinstance(i, int)
                    or not isinstance(j, int)
                    or min(i, j) < 0
                    or i + j > polynomial.degree
                    or (i, j) in powers
                ):
                    raise ValueError("Implicit polynomial terms are invalid or duplicated.")
                powers.add((i, j))
            norm = np.linalg.norm([c for _, _, c in polynomial.terms])
            if not np.isclose(norm, 1, rtol=0, atol=1e-7):
                raise ValueError(
                    "Implicit polynomial coefficient norm must be 1; the zero polynomial is invalid."
                )
        if version == "1.0":
            if config.tolerance != 0:
                raise ValueError(
                    "Legacy approximate project does not contain the exact reference boundary. Re-analyze the image."
                )
            topology = reference_topology(boundaries)
            parts = [
                p
                for i, b in enumerate(boundaries)
                for p in polygon_pieces(b, i, topology["rings"][i]["component_id"])
            ]
            candidate = Candidate("exact", "exact", parts, accepted=True, pareto=True)
            candidate.complexity = complexity(candidate, plane)
            evaluate_candidate(candidate, boundaries, topology, 1, 0.05)
            return AnalysisResult(
                config,
                data["normalization"],
                boundaries,
                polynomial,
                data["metrics"],
                boundaries,
                [candidate],
                "exact",
                topology,
                {"load_warnings": ["Upgraded exact 1.0 project; no source image reference."]},
            )
        reference = [Boundary(**b) for b in data["reference_boundaries"]]
        if not reference or len(reference) > 512 or any(len(b.vertices) < 3 for b in reference):
            raise ValueError("Invalid reference boundary count or vertices.")
        if sum(len(b.vertices) for b in reference) > 400000:
            raise ValueError("Project exceeds the vertex count limit.")
        for boundary in reference:
            coords = np.asarray(boundary.vertices, dtype=float)
            if (
                coords.shape != (len(boundary.vertices), 2)
                or np.any(coords < 0)
                or np.any(coords > plane)
                or not np.array_equal(coords, np.round(coords))
            ):
                raise ValueError(
                    "Reference pixel edges must have integer coordinates within the working plane."
                )
            if boundary.kind not in {"outer", "hole"}:
                raise ValueError("Unknown reference boundary kind.")
            delta = np.roll(coords, -1, axis=0) - coords
            if np.any(np.count_nonzero(delta, axis=1) != 1):
                raise ValueError(
                    "Reference boundary must contain only non-zero horizontal/vertical pixel edges."
                )
        candidates = []
        if len(data["candidates"]) > 256:
            raise ValueError("Project has too many candidates.")
        total_pieces = 0
        for record in data["candidates"]:
            pieces = [CurvePiece(**p) for p in record["pieces"]]
            total_pieces += len(pieces)
            if total_pieces > 400000:
                raise ValueError("Project exceeds the piece limit.")
            for piece in pieces:
                _validate_piece(piece, len(reference))
            candidates.append(Candidate(**{**record, "pieces": pieces}))
        if len({c.id for c in candidates}) != len(candidates):
            raise ValueError("Duplicate candidate ID.")
        calculated_topology = reference_topology(reference)
        if data["topology"] != calculated_topology:
            raise ValueError("Stored topology is inconsistent with the reference boundaries.")
        for c in candidates:
            for piece in c.pieces:
                if (
                    piece.component_id
                    != calculated_topology["rings"][piece.boundary_id]["component_id"]
                ):
                    raise ValueError("Inconsistent piece component ownership.")
        result = AnalysisResult(
            config,
            data["normalization"],
            boundaries,
            polynomial,
            data["metrics"],
            reference,
            candidates,
            data["selected_id"],
            data["topology"],
            data["provenance"],
        )
        result = choose_candidate(result, result.selected_id)
        if source_image(result) is None:
            result.provenance["load_warnings"] = [
                "Source image moved/changed or not embedded. The model and export remain usable."
            ]
        return result
    except (KeyError, TypeError, IndexError, AttributeError) as error:
        raise ValueError(f"Project schema is incomplete or corrupt: {error}") from error


def load_project(path: str | Path) -> AnalysisResult:
    """Opens a UTF-8 JSON project with size and contract checks; does not refit."""
    path = Path(path)
    if path.stat().st_size > 150_000_000:
        raise ValueError("Project file exceeds the 150 MB limit.")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return result_from_dict(data)
    except (json.JSONDecodeError, UnicodeError, RecursionError) as error:
        raise ValueError("Could not read a valid UTF-8 project JSON.") from error


def save_project(result: AnalysisResult, path: str | Path) -> Path:
    """Reopens and validates a temporary file first, then atomically replaces the target."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".project-", suffix=".json", dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            json.dump(result.to_dict(), stream, ensure_ascii=False, allow_nan=False, indent=2)
        load_project(temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return path
