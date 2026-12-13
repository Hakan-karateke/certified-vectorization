"""Portable task plan for three CAD products; plans are not observations or success records."""

import hashlib
import html
import json
import os
import tempfile
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any
from uuid import uuid4

import numpy as np
from PIL import Image

from .cad import export_cad
from .cad_compatibility import inspect_cad
from .cad_geometry import CadOptions
from .cad_setup import PREFERRED_FORMATS
from .export import ExportOptions, export_file
from .fitting import AnalysisCancelled
from .pilot import METHODS, TASKS, html_page, utc_now
from .project import load_project, save_project, source_image

CASES = {"circle": "Circle", "ring": "Ring with hole", "mixed": "Corners and curves combined"}
TASK_FIELDS = {
    "id",
    "product",
    "case",
    "case_id",
    "task",
    "method",
    "format",
    "repeat",
    "order",
    "target_tolerance_mm",
    "time_limit_seconds",
}
PLAN_FIELDS = {
    "schema_version",
    "kind",
    "created_at",
    "application_version",
    "observation_count",
    "cases",
    "tasks",
    "assets",
    "scope",
}
CASE_FIELDS = {
    "label",
    "case_id",
    "project",
    "parameters",
    "source_png",
    "model_png",
    "equations",
    "cad",
    "component_count",
    "hole_count",
    "bounding_min_mm",
    "bounding_max_mm",
    "bounding_scope",
    "edit_target",
    "physical_error_summary",
}


def _check_cancel(cancel: Event | None) -> None:
    """Checks for a cancellation request before publishing a completed pack."""
    if cancel is not None and cancel.is_set():
        raise AnalysisCancelled("Task pack cancelled; previous packs are kept.")


def _digest(path: Path) -> str:
    """Computes the SHA-256 of file bytes with bounded memory."""
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while block := stream.read(1024 * 1024):
            digest.update(block)
    return digest.hexdigest()


def asset_path(plan_path: str | Path, relative: str) -> Path:
    """Rejects absolute, parent-directory or symlinked paths that escape the pack."""
    if not isinstance(relative, str) or not relative or "\\" in relative:
        raise ValueError("Invalid task file path.")
    value = Path(relative)
    root = Path(plan_path).resolve().parent
    if value.is_absolute() or value.drive or ".." in value.parts:
        raise ValueError("Task file cannot be outside the pack folder.")
    path = (root / value).resolve()
    if not path.is_relative_to(root) or not path.is_file():
        raise ValueError(f"Task file not found or outside the pack: {relative}")
    return path


def planned_tasks(cases: dict[str, Any]) -> list[dict[str, Any]]:
    """Produces 18 import + 36 follow-up tasks; assigns no participant, time or result.

    Method order alternates between pairs. This small fixed order is not population
    randomization; repeat/participant assignment is the operator's responsibility.
    """
    tasks = []
    for task in TASKS:
        for product_index, (product, kind) in enumerate(PREFERRED_FORMATS.items()):
            for case_index, (key, case) in enumerate(cases.items()):
                methods = ["generated", "baseline"]
                if (product_index + case_index + list(TASKS).index(task)) % 2:
                    methods.reverse()
                for method in methods:
                    tasks.append(
                        {
                            "id": f"{task}-{product}-{key}-{method}",
                            "product": product,
                            "case": key,
                            "case_id": case["case_id"],
                            "task": task,
                            "method": method,
                            "format": kind,
                            "repeat": "1",
                            "order": len(tasks) + 1,
                            "target_tolerance_mm": 0.1,
                            "time_limit_seconds": 600.0,
                        }
                    )
    return tasks


def _without_text(target: dict[str, Any]) -> dict[str, Any]:
    """Edit target without its human-readable instruction (the language may differ)."""
    return {key: value for key, value in target.items() if key != "instruction"}


def _edit_target(curves: list[dict[str, Any]]) -> dict[str, Any]:
    """Selects a single numerical edit target to apply in both methods."""
    circle = next(((i, c) for i, c in enumerate(curves) if c["kind"] == "circle"), None)
    if circle:
        index, curve = circle
        radius = curve["params"]["radius"]
        return {
            "kind": "radius",
            "native_curve_index": index,
            "source_piece": curve["source_piece"],
            "old_radius_mm": radius,
            "new_radius_mm": radius * 1.1,
            "instruction": f"Native curve {index}: with the center fixed, change the radius from {radius:.9g} mm → {radius * 1.1:.9g} mm; keep the other curves.",
        }
    spline = next(
        (
            (i, c)
            for i, c in enumerate(curves)
            if c["kind"] == "bspline" and len(c["params"]["controls"]) >= 3
        ),
        None,
    )
    if spline:
        index, curve = spline
        point = curve["params"]["controls"][1]
        target = [point[0] + 0.1, point[1]]
        return {
            "kind": "control_point",
            "native_curve_index": index,
            "source_piece": curve["source_piece"],
            "control_index": 1,
            "old_point_mm": point,
            "new_point_mm": target,
            "instruction": f"Native spline {index}, control 1 (zero-based): {point} mm → {target} mm; keep the other controls/knots/weights. If the importer reparameterizes, count rebuilding the spline with the same coefficients as a repair.",
        }
    raise ValueError("The case has no defined circle/spline edit target.")


def task_instructions(plan: dict[str, Any], task: dict[str, Any]) -> str:
    """Returns a task card that separates the CAD transfer target from ideal raster-object accuracy."""
    case = plan["cases"][task["case"]]
    prefix = (
        f"{case['label']} · {task['product']} · {TASKS[task['task']]} · {METHODS[task['method']]}\n"
    )
    common = (
        f"Target: mm, {case['component_count']} components, {case['hole_count']} holes; quality tolerance ±0.1 mm, active time limit 600 s.\n"
        "The physical target is the saved mathematical model; the source raster is only a visual reference. The scale of 0.1 mm per working unit is a user assignment.\n"
    )
    if task["task"] == "import":
        instruction = (
            "In both methods the file must be prepared in advance. Start the timer before starting file selection; stop it when the geometry appears at the correct scale. "
            "For generated CAD use the file in the pack; for the existing method use the file you prepared for the same target in your own workflow. Preparation time is not included in this transfer trial; no total workflow speed-up can be inferred."
        )
    elif task["task"] == "profile":
        instruction = "Start from freshly imported, unedited geometry. Start the timer before creating the profile; stop it when the 5 mm extrusion in +Z is complete. Keep the holes. Count joining/repair and sketch preparation as repairs."
    else:
        instruction = (
            "Start from freshly imported, unedited geometry. Start the timer before editing and stop it once the target is verified. "
            + case["edit_target"]["instruction"]
        )
    return (
        prefix
        + common
        + instruction
        + "\nVerify dimensions inside the CAD program; do not turn unknown quality boxes into successes. Save the output file as evidence."
    )


def _guide(plan: dict[str, Any]) -> str:
    """Presents tasks and target coefficients in a linked, offline HTML guide."""
    parts = [
        "<p>This file is a task plan. It contains no real user or AutoCAD/SolidWorks results. The first stage is 18 import tasks; with profile and edit tasks there are 54 planned tasks in total. You can try each program in a separate session.</p>",
        "<p>FreeCAD: STEP, AutoCAD: DXF, SolidWorks: STEP is the first-trial route; all three formats are included for every case as alternatives. Check actual product/version support separately. STEP/IGES carry planar faces, DXF carries curve entities; no dimension/constraint history is expected.</p>",
        "<p>Certified Vectorization → Research · three-CAD pilot → Preparation and tasks → Open task plan. Select a task and transfer it to the pilot form. The operator enters the actual version, participant code, existing method and consent. Training mode is the default. Record failures too.</p>",
    ]
    for case in plan["cases"].values():
        esc = html.escape
        parts.append(
            f"<h2>{esc(case['label'])}</h2><img alt='Source raster' src='{case['source_png']}' width='260'> <img alt='Saved model' src='{case['model_png']}' width='320'>"
        )
        parts.append(
            f"<p><a href='{case['parameters']}'>Physical target coefficients, intervals and measurement scope</a> · <a href='{case['equations']}'>Equations (working units)</a> · <a href='{case['project']}'>Project (no refitting)</a></p>"
        )
        parts.append(
            "<p>"
            + " · ".join(
                f"<a href='{path}'>{kind.upper()}</a>" for kind, path in case["cad"].items()
            )
            + "</p>"
        )
        parts.append(
            "<pre>"
            + esc(
                json.dumps(
                    {
                        k: case[k]
                        for k in [
                            "component_count",
                            "hole_count",
                            "bounding_min_mm",
                            "bounding_max_mm",
                            "edit_target",
                            "physical_error_summary",
                        ]
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            + "</pre>"
        )
    for task in plan["tasks"]:
        parts.append(
            f"<h3>{task['order']}. {html.escape(task['id'])}</h3><pre>{html.escape(task_instructions(plan, task))}</pre>"
        )
    return html_page("First trial in three CAD programs", "\n".join(parts))


def build_pack(
    projects: str | Path,
    output: str | Path,
    *,
    cancel: Event | None = None,
    progress: Callable[[str], None] | None = None,
) -> Path:
    """Exports the three saved cases without refitting, validates them and publishes to a new folder.

    Native CAD readers reopen every file. The operation can be cancelled between
    steps; a running kernel operation is not interrupted. Failed/cancelled packs are not published.
    Previous packs and human pilot records are not modified.
    """
    projects, output = Path(projects), Path(output)
    for key in CASES:
        if not (projects / key / "model.json").is_file():
            raise ValueError(
                f"Missing case project: {key}/model.json. Select the cad_product_validation folder."
            )
    output.mkdir(parents=True, exist_ok=True)
    target = output / ("ilk-cad-denemesi-" + uuid4().hex[:12])
    options = CadOptions(unit="mm", scale=0.1, tolerance=0.01)
    with tempfile.TemporaryDirectory(prefix=".pilot-pack-", dir=output) as temp:
        root = Path(temp) / "package"
        root.mkdir()
        plan = {
            "schema_version": "1.0",
            "kind": "cad_pilot_plan",
            "created_at": utc_now(),
            "application_version": "",
            "observation_count": 0,
            "cases": {},
            "tasks": [],
            "assets": {},
            "scope": "Planned manual CAD handoff tasks, not executed observations. Baseline preparation and source fitting time excluded; no total workflow speed claim.",
        }
        for key, label in CASES.items():
            _check_cancel(cancel)
            if progress:
                progress(
                    f"Task pack: {label}; preparing the saved model and three real CAD files."
                )
            result = load_project(projects / key / "model.json")
            directory = root / key
            directory.mkdir()
            save_project(result, directory / "model.json")
            image = source_image(result)
            if image is None:
                raise ValueError(
                    f"{label}: no embedded or hash-verified source image found."
                )
            image.save(directory / "source.png")
            with Image.open(directory / "source.png") as check:
                check.verify()
            export_file(result, directory / "model.png", "png", ExportOptions(pixel_size=800))
            export_file(result, directory / "equations.txt", "txt")
            cad_paths = {}
            for kind in ("step", "iges", "dxf"):
                _check_cancel(cancel)
                path = export_cad(result, directory / f"reconstruction.{kind}", kind, options)
                cad_paths[kind] = path.relative_to(root).as_posix()
            data, rings = inspect_cad(directory / "reconstruction.step")
            points = np.vstack(list(rings.values()))
            parameters = {
                "unit": "mm",
                "scale": 0.1,
                "native_curves": data["native_curves"],
                "coordinate_contract": data["coordinate_contract"],
                "physical_error_summary": data["physical_error_summary"],
                "bounding_scope": "Controlled float64 polygon envelope extrema; not an analytic extrema certificate or ideal object dimensions.",
            }
            (directory / "target-mm.json").write_text(
                json.dumps(parameters, ensure_ascii=False, allow_nan=False, indent=2),
                encoding="utf8",
            )
            plan["application_version"] = data["application_version"]
            plan["cases"][key] = {
                "label": label,
                "case_id": f"{data['source']['sha256'][:12]}:{data['selected_model']['id']}:mm:0.1",
                "project": f"{key}/model.json",
                "parameters": f"{key}/target-mm.json",
                "source_png": f"{key}/source.png",
                "model_png": f"{key}/model.png",
                "equations": f"{key}/equations.txt",
                "cad": cad_paths,
                "component_count": data["topology"]["component_count"],
                "hole_count": data["topology"]["hole_count"],
                "bounding_min_mm": points.min(axis=0).tolist(),
                "bounding_max_mm": points.max(axis=0).tolist(),
                "bounding_scope": parameters["bounding_scope"],
                "edit_target": _edit_target(data["native_curves"]),
                "physical_error_summary": data["physical_error_summary"],
            }
        plan["tasks"] = planned_tasks(plan["cases"])
        (root / "index.html").write_text(_guide(plan), encoding="utf8")
        plan["assets"] = {
            p.relative_to(root).as_posix(): {"sha256": _digest(p), "bytes": p.stat().st_size}
            for p in sorted(root.rglob("*"))
            if p.is_file()
        }
        plan_path = root / "plan.json"
        plan_path.write_text(
            json.dumps(plan, ensure_ascii=False, allow_nan=False, indent=2), encoding="utf8"
        )
        load_pack(plan_path)
        _check_cancel(cancel)
        os.replace(root, target)
    return target / "plan.json"


def load_pack(path: str | Path) -> dict[str, Any]:
    """Checks the schema, file coverage and hashes; a moved pack does not look for the source image."""
    path = Path(path)
    if path.stat().st_size > 2_000_000:
        raise ValueError("Task plan exceeds the 2 MB limit.")
    try:
        plan = json.loads(path.read_text(encoding="utf8"))
        if (
            set(plan) != PLAN_FIELDS
            or type(plan["observation_count"]) is not int
            or not isinstance(plan["application_version"], str)
            or len(plan["application_version"]) > 100
            or not isinstance(plan["created_at"], str)
            or not isinstance(plan["scope"], str)
            or plan["schema_version"] != "1.0"
            or plan["kind"] != "cad_pilot_plan"
            or plan["observation_count"] != 0
        ):
            raise ValueError("Not a supported task plan with zero observations.")
        if (
            set(plan["cases"]) != set(CASES)
            or not 1 <= len(plan["assets"]) <= 256
            or "index.html" not in plan["assets"]
        ):
            raise ValueError("Invalid case/file coverage in the task plan.")
        total = 0
        for relative, expected in plan["assets"].items():
            asset = asset_path(path, relative)
            if (
                set(expected) != {"sha256", "bytes"}
                or type(expected["bytes"]) is not int
                or not isinstance(expected["sha256"], str)
                or len(expected["sha256"]) != 64
                or not 0 < expected["bytes"] <= 80_000_000
                or asset.stat().st_size != expected["bytes"]
                or _digest(asset) != expected["sha256"]
            ):
                raise ValueError(f"Task file changed or missing: {relative}")
            total += expected["bytes"]
            if total > 250_000_000:
                raise ValueError("Task files exceed the 250 MB total limit.")
        for case in plan["cases"].values():
            if set(case) != CASE_FIELDS:
                raise ValueError("Task case has missing/unknown fields.")
            referenced = [
                case[k] for k in ("project", "parameters", "source_png", "model_png", "equations")
            ]
            if set(case["cad"]) != {"step", "iges", "dxf"}:
                raise ValueError("The task plan must contain all three CAD formats.")
            referenced += list(case["cad"].values()) + [
                v + ".cad.json" for v in case["cad"].values()
            ]
            if any(v not in plan["assets"] for v in referenced):
                raise ValueError("Task file not found in the hash inventory.")
            data, rings = inspect_cad(asset_path(path, case["cad"]["step"]))
            points = np.vstack(list(rings.values()))
            if (
                case["case_id"]
                != f"{data['source']['sha256'][:12]}:{data['selected_model']['id']}:mm:0.1"
                or case["component_count"] != data["topology"]["component_count"]
                or case["hole_count"] != data["topology"]["hole_count"]
                or case["bounding_min_mm"] != points.min(axis=0).tolist()
                or case["bounding_max_mm"] != points.max(axis=0).tolist()
                or _without_text(case["edit_target"])
                != _without_text(_edit_target(data["native_curves"]))
                or case["physical_error_summary"] != data["physical_error_summary"]
                or not isinstance(case["label"], str)
                or not 1 <= len(case["label"]) <= 100
            ):
                raise ValueError("Task target does not match the CAD mapping record.")
            parameters = json.loads(asset_path(path, case["parameters"]).read_text(encoding="utf8"))
            if (
                parameters["unit"] != "mm"
                or parameters["scale"] != 0.1
                or parameters["native_curves"] != data["native_curves"]
            ):
                raise ValueError("Physical target coefficients do not match the CAD geometry.")
            for kind, relative in case["cad"].items():
                other, _ = inspect_cad(asset_path(path, relative))
                if (
                    other["format"] != kind
                    or other["cad_options"]
                    != {"unit": "mm", "scale": 0.1, "tolerance": 0.01, "allow_approximation": False}
                    or other["native_curves"] != data["native_curves"]
                    or other["selected_model"] != data["selected_model"]
                ):
                    raise ValueError("The three CAD formats do not carry the same mathematical target.")
        expected = planned_tasks(plan["cases"])
        if plan["tasks"] != expected or any(set(t) != TASK_FIELDS for t in plan["tasks"]):
            raise ValueError("Task order or shared targets do not match schema 1.0.")
        return plan
    except (
        KeyError,
        TypeError,
        AttributeError,
        UnicodeError,
        RecursionError,
        json.JSONDecodeError,
    ) as error:
        raise ValueError("Task plan JSON is incomplete or corrupt.") from error
