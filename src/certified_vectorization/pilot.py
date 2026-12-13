"""Local CAD pilot records; separates human data, training trials and paired measurements.

Durations are in seconds. Quality boxes are operator declarations, not an
independent geometry certificate. A paired comparison is made only when, for the
same person/product/version/OS, shape, task and repeat code, both methods pass the quality checks.
"""

import csv
import hashlib
import html
import json
import math
import os
import statistics
import tempfile
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

TASKS = {"import": "Import", "profile": "Profile and 5 mm extrusion", "edit": "Curve edit"}
TASK_INSTRUCTIONS = {
    "import": "Start the timer before starting file selection; stop it when the geometry appears at the correct physical scale.",
    "profile": "Create a closed profile from the imported geometry and extrude it by 5 mm. Count join/repair operations.",
    "edit": "For the circle, increase the radius by 10%; for the spline, move the selected control point by 0.1 mm in +X. Use the same target in both methods; record sketch/constraint setup under repair types.",
}
METHODS = {"generated": "Generated CAD", "baseline": "Existing method"}
CHECKS = {
    "units": "Physical unit correct",
    "dimensions": "Dimensions match target",
    "components": "Component count correct",
    "holes": "Hole count correct",
    "closed_profile": "Closed profile usable",
    "extrusion": "5 mm extrusion succeeded",
    "edit": "Requested curve edit succeeded",
}
REQUIRED = {
    "import": ("units", "dimensions", "components", "holes"),
    "profile": ("units", "dimensions", "components", "holes", "closed_profile", "extrusion"),
    "edit": ("units", "dimensions", "components", "holes", "edit"),
}


def utc_now() -> str:
    """Returns a timezone-aware UTC timestamp."""
    return datetime.now(timezone.utc).isoformat()


@dataclass
class Stopwatch:
    """Measures active time with a monotonic clock; excludes waiting/paused time."""

    clock: Callable[[], float] = time.monotonic
    accumulated: float = 0.0
    started: float | None = None

    def start(self) -> None:
        """Resumes a stopped timer; does not restart a running one."""
        if self.started is None:
            self.started = self.clock()

    def elapsed(self) -> float:
        """Returns the active time so far in seconds."""
        return self.accumulated + (self.clock() - self.started if self.started is not None else 0)

    def pause(self) -> float:
        """Freezes the time; repeated pauses add no time."""
        self.accumulated = self.elapsed()
        self.started = None
        return self.accumulated


@dataclass
class PilotTrial:
    """A single person/task/method trial; keeps observation separate from software checks."""

    participant: str
    product: str
    product_version: str
    operating_system: str
    experience: str
    baseline_method: str
    case_id: str
    task: str
    method: str
    repeat: str = "1"
    order: int = 1
    kind: str = "training_demo"
    consent: bool = False
    status: str = "failed"
    seconds: float = 0.0
    timing: str = "manual"
    repairs: int = 0
    repair_types: str = ""
    checks: dict[str, bool | None] = field(default_factory=lambda: dict.fromkeys(CHECKS))
    notes: str = ""
    evidence: dict[str, str] = field(default_factory=dict)
    format: str = "step"
    target_tolerance_mm: float = 0.1
    time_limit_seconds: float = 600.0
    id: str = field(default_factory=lambda: str(uuid4()))
    recorded_at: str = field(default_factory=utc_now)

    def validate(self) -> None:
        """Validates finite duration, consent and task-specific success conditions."""
        for key in (
            "participant",
            "product",
            "product_version",
            "operating_system",
            "experience",
            "baseline_method",
            "case_id",
            "repeat",
            "id",
        ):
            value = getattr(self, key)
            if not isinstance(value, str) or not value.strip() or len(value) > 300:
                raise ValueError(f"Pilot field empty or too long: {key}.")
        for key, limit in [("notes", 5000), ("repair_types", 1000)]:
            if not isinstance(getattr(self, key), str) or len(getattr(self, key)) > limit:
                raise ValueError(f"Invalid pilot text: {key}.")
        if self.task not in TASKS or self.method not in METHODS:
            raise ValueError("Unknown pilot task/method value.")
        if self.kind not in {"human", "training_demo"} or type(self.consent) is not bool:
            raise ValueError("Invalid pilot data kind/consent value.")
        if self.kind == "human" and not self.consent:
            raise ValueError("Participant consent must be recorded for a human pilot record.")
        if self.status not in {"completed", "failed", "timeout"}:
            raise ValueError("Task status must be completed, failed or timeout.")
        if self.timing not in {"stopwatch", "manual"}:
            raise ValueError("Timing source must be stopwatch or manual.")
        for key in ("target_tolerance_mm", "time_limit_seconds"):
            value = getattr(self, key)
            if (
                type(value) not in {int, float}
                or not math.isfinite(value)
                or value <= 0
                or value > 86400
            ):
                raise ValueError("Quality tolerance and task time limit must be positive and finite.")
        if (
            type(self.seconds) not in {int, float}
            or not math.isfinite(self.seconds)
            or not 0 <= self.seconds <= 86400
        ):
            raise ValueError("Duration must be a finite number between 0 and 86400 seconds.")
        if (
            type(self.repairs) is not int
            or not 0 <= self.repairs <= 10000
            or type(self.order) is not int
            or not 1 <= self.order <= 10000
        ):
            raise ValueError("Invalid repair count or execution order.")
        if (
            not isinstance(self.checks, dict)
            or set(self.checks) != set(CHECKS)
            or any(v is not None and type(v) is not bool for v in self.checks.values())
        ):
            raise ValueError("Quality checks must contain yes/no/unknown values.")
        if self.status == "completed" and any(
            self.checks[k] is not True for k in REQUIRED[self.task]
        ):
            raise ValueError(
                "All required quality checks must be Yes for a completed task."
            )
        if self.status == "completed" and self.seconds > self.time_limit_seconds:
            raise ValueError("Task exceeded the time limit; it cannot be recorded as completed.")
        if self.status == "completed" and self.seconds <= 0:
            raise ValueError("A completed task requires a positive measured duration.")
        if self.format not in {"step", "iges", "dxf", "other"}:
            raise ValueError("Unknown pilot file format.")
        if (
            not isinstance(self.evidence, dict)
            or set(self.evidence) - {"path", "sha256", "cad_sha256"}
            or any(not isinstance(v, str) or len(v) > 2000 for v in self.evidence.values())
        ):
            raise ValueError("Invalid evidence file record.")
        for key in ("sha256", "cad_sha256"):
            if key in self.evidence and (
                len(self.evidence[key]) != 64
                or any(c not in "0123456789abcdef" for c in self.evidence[key])
            ):
                raise ValueError("Invalid evidence SHA-256 value.")
        try:
            if datetime.fromisoformat(self.recorded_at).tzinfo is None:
                raise ValueError("Missing timezone.")
        except (TypeError, ValueError) as error:
            raise ValueError("Invalid pilot timestamp.") from error


@dataclass
class PilotStudy:
    """Versioned local study; training trials are not counted as human data."""

    title: str = "First-use pilot in three CAD programs"
    trials: list[PilotTrial] = field(default_factory=list)
    created_at: str = field(default_factory=utc_now)

    def validate(self) -> None:
        """Checks the study and id/repeat collisions before writing a file."""
        if not isinstance(self.title, str) or not self.title.strip() or len(self.title) > 300:
            raise ValueError("Invalid study title.")
        if len(self.trials) > 10000:
            raise ValueError("Pilot study exceeds the 10,000-record limit.")
        try:
            if datetime.fromisoformat(self.created_at).tzinfo is None:
                raise ValueError("Missing timezone.")
        except (TypeError, ValueError) as error:
            raise ValueError("Invalid study timestamp.") from error
        ids, attempts = set(), set()
        for trial in self.trials:
            trial.validate()
            key = (*pair_key(trial), trial.method)
            if trial.id in ids or key in attempts:
                raise ValueError(
                    "Duplicate record for the same person/task/method/repeat; change the repeat code."
                )
            ids.add(trial.id)
            attempts.add(key)

    def to_dict(self) -> dict[str, Any]:
        """Produces the schema 1.0 contract; summary counts are derived from raw trials."""
        self.validate()
        return {"schema_version": "1.0", "protocol_version": "1.1", **asdict(self)}


def pair_key(trial: PilotTrial) -> tuple[str, ...]:
    """Prevents pooling into one pair when product/version/OS or repeat differ."""
    return (
        trial.kind,
        trial.participant,
        trial.product,
        trial.product_version,
        trial.operating_system,
        trial.case_id,
        trial.task,
        trial.repeat,
        trial.baseline_method,
        str(float(trial.target_tolerance_mm)),
        str(float(trial.time_limit_seconds)),
    )


def study_from_dict(data: dict[str, Any]) -> PilotStudy:
    """Rejects unknown versions or corrupt fields with an explanatory error."""
    try:
        if data["schema_version"] != "1.0" or data["protocol_version"] != "1.1":
            raise ValueError("Unsupported pilot schema/protocol version.")
        if set(data) != {"schema_version", "protocol_version", "title", "trials", "created_at"}:
            raise ValueError("Pilot file has missing or unknown fields.")
        if not isinstance(data["trials"], list) or any(
            not isinstance(t, dict) or set(t) != set(PilotTrial.__dataclass_fields__)
            for t in data["trials"]
        ):
            raise ValueError("Pilot trial has missing or unknown fields.")
        study = PilotStudy(
            data["title"], [PilotTrial(**t) for t in data["trials"]], data["created_at"]
        )
        study.validate()
        return study
    except (KeyError, TypeError, AttributeError) as error:
        raise ValueError("Could not read a valid pilot study file.") from error


def load_study(path: str | Path) -> PilotStudy:
    """Reads at most 20 MB of UTF-8 JSON; never executes CAD files or programs."""
    path = Path(path)
    if path.stat().st_size > 20_000_000:
        raise ValueError("Pilot study exceeds the 20 MB limit.")
    try:
        return study_from_dict(json.loads(path.read_text(encoding="utf8")))
    except (UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("Pilot file is not valid UTF-8 JSON.") from error


def atomic_text(
    path: str | Path, content: str, validator: Callable[[Path], Any] | None = None
) -> Path:
    """Creates a temporary file in the same directory; replaces atomically after validation."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    descriptor, name = tempfile.mkstemp(prefix=".pilot-", suffix=path.suffix, dir=path.parent)
    temp = Path(name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf8", newline="") as stream:
            stream.write(content)
        if validator:
            validator(temp)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
    return path


def save_study(study: PilotStudy, path: str | Path) -> Path:
    """Re-reads and validates the saved trials; on error the old target is kept."""
    return atomic_text(
        path, json.dumps(study.to_dict(), ensure_ascii=False, allow_nan=False, indent=2), load_study
    )


def evidence_file(path: str | Path) -> dict[str, str]:
    """Hashes the bytes of the user-selected evidence; never executes the file."""
    path = Path(path)
    if path.stat().st_size > 150_000_000:
        raise ValueError("Evidence file exceeds the 150 MB limit.")
    return {"path": str(path.resolve()), "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}


def summarize(study: PilotStudy) -> dict[str, Any]:
    """Compares only successful human pairs; counts censored/incomplete pairs.

    The difference is generated CAD minus existing method; a negative time is faster.
    Training records, failures and timeouts are never fed into the median as successes.
    """
    study.validate()
    humans = [t for t in study.trials if t.kind == "human"]
    groups: dict[tuple[str, ...], dict[str, PilotTrial]] = {}
    for trial in humans:
        groups.setdefault(pair_key(trial), {})[trial.method] = trial
    pairs, excluded = [], []
    for key, methods in groups.items():
        if len(methods) != 2 or any(t.status != "completed" for t in methods.values()):
            excluded.append(
                {
                    "key": list(key),
                    "reason": "missing_pair" if len(methods) != 2 else "failed_or_timeout",
                }
            )
            continue
        generated, baseline = methods["generated"], methods["baseline"]
        if generated.order == baseline.order:
            excluded.append({"key": list(key), "reason": "ambiguous_order"})
            continue
        pairs.append(
            {
                "participant": generated.participant,
                "product": generated.product,
                "version": generated.product_version,
                "os": generated.operating_system,
                "case": generated.case_id,
                "task": generated.task,
                "repeat": generated.repeat,
                "target_tolerance_mm": generated.target_tolerance_mm,
                "time_limit_seconds": generated.time_limit_seconds,
                "generated_id": generated.id,
                "baseline_id": baseline.id,
                "seconds_delta": generated.seconds - baseline.seconds,
                "repairs_delta": generated.repairs - baseline.repairs,
            }
        )
    by_product = []
    grouping = (
        "product",
        "version",
        "os",
        "case",
        "task",
        "target_tolerance_mm",
        "time_limit_seconds",
    )
    for key in sorted({tuple(p[k] for k in grouping) for p in pairs}):
        rows = [p for p in pairs if tuple(p[k] for k in grouping) == key]
        by_product.append(
            {
                **dict(zip(grouping, key, strict=True)),
                "pairs": len(rows),
                "participants": len({p["participant"] for p in rows}),
                "median_seconds_delta": statistics.median(p["seconds_delta"] for p in rows),
                "median_repairs_delta": statistics.median(p["repairs_delta"] for p in rows),
            }
        )
    return {
        "human_participants": len({t.participant for t in humans}),
        "human_trials": len(humans),
        "training_trials": len(study.trials) - len(humans),
        "statuses": dict(Counter(t.status for t in humans)),
        "paired_results": pairs,
        "excluded_pairs": excluded,
        "by_product": by_product,
        "scope": "Operator-reported tasks; no causal/general usability or geometric certificate claim.",
    }


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    """Builds a local HTML table with every cell escaped."""
    return (
        '<div class="table-wrap"><table><thead><tr>'
        + "".join(f"<th>{html.escape(h)}</th>" for h in headers)
        + "</tr></thead><tbody>"
        + "".join(
            "<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in row) + "</tr>"
            for row in rows
        )
        + "</tbody></table></div>"
    )


def html_page(title: str, body: str) -> str:
    """Builds a report page with no external network resources or scripts."""
    return (
        '<!doctype html><html lang="en"><meta charset="utf-8"><title>'
        + html.escape(title)
        + "</title><style>body{font:16px system-ui;max-width:1200px;margin:32px auto;padding:20px;color:#173142}table{border-collapse:collapse;width:100%;margin:20px 0}td,th{border:1px solid #ccd6dd;padding:8px;text-align:left}th{background:#eef3f6}pre{white-space:pre-wrap;overflow-wrap:anywhere}img{max-width:100%}</style><h1>"
        + html.escape(title)
        + "</h1>"
        + body
        + "</html>"
    )


def export_study(study: PilotStudy, directory: str | Path) -> list[Path]:
    """Writes raw JSON, safe CSV and an HTML report with paired comparisons."""
    import io

    directory = Path(directory)
    summary = summarize(study)
    paths = [save_study(study, directory / "pilot.json")]
    stream = io.StringIO(newline="")
    writer = csv.writer(stream)
    fields = list(PilotTrial.__dataclass_fields__)
    writer.writerow(fields)
    for trial in study.trials:
        row = asdict(trial)
        cells = [
            json.dumps(row[k], ensure_ascii=False) if isinstance(row[k], dict) else row[k]
            for k in fields
        ]
        writer.writerow(
            [
                "'" + c if isinstance(c, str) and c.lstrip().startswith(("=", "+", "-", "@")) else c
                for c in cells
            ]
        )
    paths.append(atomic_text(directory / "pilot.csv", "\ufeff" + stream.getvalue()))
    body = f"<p>Human participants: {summary['human_participants']}; human trials: {summary['human_trials']}; training/demo: {summary['training_trials']}.</p><p>Difference = generated CAD − existing method. A negative value means less time/fewer repairs. Only human pairs in which both methods pass the quality checks are compared. Training records and failed/timed-out tasks are excluded from the median. Product/version/OS are kept separate; these results are not evidence of general efficiency or causality.</p>"
    body += _table(
        [
            "Product",
            "Version",
            "OS",
            "Shape",
            "Task",
            "Tolerance mm",
            "Limit s",
            "Pairs",
            "People",
            "Median Δ seconds",
            "Median Δ repairs",
        ],
        [
            [
                r[k]
                for k in [
                    "product",
                    "version",
                    "os",
                    "case",
                    "task",
                    "target_tolerance_mm",
                    "time_limit_seconds",
                    "pairs",
                    "participants",
                    "median_seconds_delta",
                    "median_repairs_delta",
                ]
            ]
            for r in summary["by_product"]
        ],
    )
    body += "<h2>All raw trials</h2>" + _table(
        [
            "Code",
            "Kind",
            "Program",
            "Shape",
            "Task",
            "Method",
            "Status",
            "Seconds",
            "Repairs",
            "Observation",
        ],
        [
            [
                t.participant,
                t.kind,
                t.product + " " + t.product_version,
                t.case_id,
                TASKS[t.task],
                METHODS[t.method],
                t.status,
                t.seconds,
                t.repairs,
                t.notes,
            ]
            for t in study.trials
        ],
    )
    body += (
        "<h2>Pairs and excluded records</h2><pre>"
        + html.escape(json.dumps(summary, ensure_ascii=False, indent=2))
        + "</pre>"
    )
    paths.append(atomic_text(directory / "pilot.html", html_page(study.title, body)))
    return paths
