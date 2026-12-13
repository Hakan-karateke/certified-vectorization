"""Reports error/complexity results of the same or different projects with their sources."""

import hashlib
import html
import json
from dataclasses import asdict
from pathlib import Path

from .models import AnalysisResult
from .pilot import _table, atomic_text, html_page, utc_now
from .project import load_project


def comparison_data(results: list[AnalysisResult]) -> dict:
    """Carries the candidates' stored metrics; never ranks across different references."""
    if not results or len(results) > 32:
        raise ValueError("Select 1–32 projects to compare.")
    projects = []
    for result in results:
        reference = json.dumps(
            [asdict(b) for b in result.reference_boundaries], sort_keys=True, separators=(",", ":")
        )
        projects.append(
            {
                "reference_sha256": hashlib.sha256(reference.encode()).hexdigest(),
                "source_sha256": result.provenance.get("source_sha256"),
                "source_path": result.provenance.get("source_path"),
                "selected_id": result.selected_id,
                "config": asdict(result.config),
                "normalization": result.normalization,
                "topology": result.topology,
                "candidates": [
                    {
                        "id": c.id,
                        "family": c.family,
                        "selected": c.id == result.selected_id,
                        "accepted": c.accepted,
                        "pareto": c.pareto,
                        "complexity": c.complexity,
                        "metrics": c.metrics,
                        "reasons": c.reasons,
                    }
                    for c in result.candidates
                ],
            }
        )
    return {
        "schema_version": "1.0",
        "recorded_at": utc_now(),
        "projects": projects,
        "same_reference": len({p["reference_sha256"] for p in projects}) == 1,
        "scope": "Recorded candidate metrics in normalized working units; no ideal-object accuracy or global optimum claim. CAD costs are separate.",
    }


def export_comparison(results: list[AnalysisResult], directory: str | Path) -> list[Path]:
    """Produces JSON and HTML candidate tables; does not hide rejected candidates."""
    directory = Path(directory)
    data = comparison_data(results)
    paths = [
        atomic_text(
            directory / "model-comparison.json",
            json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2),
        )
    ]
    body = "<p>Metrics are in working coordinates (source pixels by default). Sampled H, the float64 upper estimate and the verified certificate U are separate columns. None of them is the error with respect to the ideal object. The bit cost is the fixed64 model encoding; CAD file/edge cost differs. Results apply only to the examined candidates.</p>"
    if not data["same_reference"]:
        body += "<p><strong>Reference boundaries differ: no best-model ranking is made across projects.</strong></p>"
    for index, project in enumerate(data["projects"], 1):
        body += f"<h2>Project {index} · ε={project['config']['tolerance']}</h2><p>Reference SHA-256: {project['reference_sha256']}</p>"
        rows = []
        for c in project["candidates"]:
            metrics, cost = c["metrics"], c["complexity"]
            proof = metrics.get("certification", {})
            rows.append(
                [
                    c["id"],
                    "Selected" if c["selected"] else "",
                    "Accepted" if c["accepted"] else "Rejected",
                    cost.get("piece_count"),
                    cost.get("free_parameters_upper"),
                    cost.get("control_points"),
                    cost.get("knots"),
                    cost.get("max_degree"),
                    cost.get("score_bits"),
                    metrics.get("sampled_hausdorff"),
                    metrics.get("rms"),
                    metrics.get("hausdorff_upper_bound"),
                    proof.get("hausdorff_upper_bound") if proof.get("status") == "proven" else None,
                    proof.get("status", "off"),
                    c["pareto"],
                    "; ".join(c["reasons"]),
                ]
            )
        body += _table(
            [
                "Candidate",
                "Selection",
                "Status",
                "Pieces",
                "Parameter upper count",
                "Controls",
                "Knots",
                "Degree",
                "Bits",
                "Sampled H",
                "RMS",
                "Numerical U",
                "Certificate U",
                "Proof",
                "Pareto",
                "Rejection reasons",
            ],
            rows,
        )
    body += (
        "<h2>Settings and reproduction information</h2><pre>"
        + html.escape(json.dumps(data, ensure_ascii=False, indent=2))
        + "</pre>"
    )
    paths.append(
        atomic_text(
            directory / "model-comparison.html",
            html_page("Research and education: model comparison", body),
        )
    )
    return paths


def compare_saved_projects(paths: list[str], directory: str | Path) -> list[Path]:
    """Opens saved projects from their coefficients; never refits from images."""
    if not 1 <= len(paths) <= 32:
        raise ValueError("Select at most 32 projects.")
    return export_comparison([load_project(p) for p in paths], directory)
