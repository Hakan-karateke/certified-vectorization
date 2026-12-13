"""CAD program paths and preparation before the human pilot; not proof of installation/compatibility."""

import json
import os
import subprocess
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from pathlib import Path
from threading import Event
from typing import Any

from .fitting import AnalysisCancelled
from .pilot import atomic_text, utc_now

EXECUTABLES = {"FreeCAD": "freecad.exe", "AutoCAD": "acad.exe", "SolidWorks": "sldworks.exe"}
PREFERRED_FORMATS = {"FreeCAD": "step", "AutoCAD": "dxf", "SolidWorks": "step"}


@dataclass
class ProgramLocation:
    """Operator's program path/version/first-launch declaration; carries no import result."""

    path: str = ""
    version: str = ""
    first_launch_confirmed: bool = False


@dataclass
class ProgramSettings:
    """Settings of the three programs saved in the working folder; runs no code."""

    programs: dict[str, ProgramLocation] = field(
        default_factory=lambda: {p: ProgramLocation() for p in EXECUTABLES}
    )

    def validate(self) -> None:
        """Rejects unknown programs/fields and wrong executable names."""
        if set(self.programs) != set(EXECUTABLES):
            raise ValueError("Program settings must include FreeCAD, AutoCAD and SolidWorks.")
        for product, location in self.programs.items():
            if (
                not isinstance(location, ProgramLocation)
                or not isinstance(location.path, str)
                or len(location.path) > 2000
            ):
                raise ValueError("Invalid program location.")
            if (
                not isinstance(location.version, str)
                or len(location.version) > 200
                or type(location.first_launch_confirmed) is not bool
            ):
                raise ValueError("Invalid program version/first-launch declaration.")
            if location.path and Path(location.path).name.casefold() != EXECUTABLES[product]:
                raise ValueError(f"Select {EXECUTABLES[product]} for {product}.")
            if location.first_launch_confirmed and (
                not location.path or not location.version.strip()
            ):
                raise ValueError(
                    "First-launch confirmation requires the program path and the actual version."
                )


def load_programs(path: str | Path) -> ProgramSettings:
    """Keeps a moved program path; a missing file is not reported as ready."""
    path = Path(path)
    if not path.exists():
        return ProgramSettings()
    if path.stat().st_size > 50000:
        raise ValueError("Program settings exceed the 50 KB limit.")
    try:
        data = json.loads(path.read_text(encoding="utf8"))
        if set(data) != {"schema_version", "programs"} or data["schema_version"] != "1.0":
            raise ValueError("Unsupported program settings schema version.")
        if any(
            set(v) != {"path", "version", "first_launch_confirmed"}
            for v in data["programs"].values()
        ):
            raise ValueError("Program settings have missing/unknown fields.")
        settings = ProgramSettings({p: ProgramLocation(**v) for p, v in data["programs"].items()})
        settings.validate()
        return settings
    except (TypeError, KeyError, AttributeError, UnicodeError, json.JSONDecodeError) as error:
        raise ValueError("Could not read valid program settings JSON.") from error


def save_programs(settings: ProgramSettings, path: str | Path) -> Path:
    """Saves the settings atomically; never launches or installs any program."""
    settings.validate()
    return atomic_text(
        path,
        json.dumps({"schema_version": "1.0", **asdict(settings)}, ensure_ascii=False, indent=2),
        load_programs,
    )


def default_search_roots(workspace: Path) -> list[Path]:
    """Selects D: install folders, an existing portable FreeCAD and the standard C: roots."""
    roots = [
        workspace / ".tmp/freecad",
        Path("D:/CAD"),
        Path("D:/Program Files"),
        Path("D:/Programlar"),
        Path("D:/Apps"),
    ]
    for variable in ("ProgramFiles", "ProgramFiles(x86)"):
        if value := os.environ.get(variable):
            roots.extend(
                Path(value) / name
                for name in ("Autodesk", "SOLIDWORKS Corp", "FreeCAD 1.1", "FreeCAD 1.0")
            )
    if value := os.environ.get("LOCALAPPDATA"):
        roots.append(Path(value) / "Programs")
    return [p for p in roots if p.is_dir()]


def scan_programs(
    roots: list[Path],
    *,
    cancel: Event | None = None,
    progress: Callable[[str], None] | None = None,
    max_directories: int = 1500,
) -> dict[str, list[str]]:
    """Scans read-only to a bounded depth; never walks all of D: or network paths on its own.

    At most 1500 directories and four levels below a root; symbolic links are not followed.
    A found file is not proof of a license, first launch or format compatibility.
    """
    if not 1 <= max_directories <= 10000:
        raise ValueError("Scan directory limit must be 1–10000.")
    found: dict[str, list[str]] = {p: [] for p in EXECUTABLES}
    visited = 0
    pending = [(p, 0) for p in roots if p.is_dir()]
    skipped = {
        ".git",
        "node_modules",
        "__pycache__",
        "lib",
        "libs",
        "dlls",
        "help",
        "data",
        "textures",
        "materials",
    }
    while pending and visited < max_directories:
        if cancel is not None and cancel.is_set():
            raise AnalysisCancelled("Program scan cancelled; saved paths are preserved.")
        directory, depth = pending.pop()
        visited += 1
        if progress and visited % 100 == 0:
            progress(f"Searching for program paths: {visited} directories examined.")
        try:
            entries = sorted(directory.iterdir(), key=lambda p: p.name.casefold())
            matches = False
            for entry in entries:
                for product, filename in EXECUTABLES.items():
                    if entry.name.casefold() == filename and entry.is_file():
                        absolute = str(entry.resolve())
                        if absolute not in found[product]:
                            found[product].append(absolute)
                        matches = True
            if depth < 4 and not matches:
                pending.extend(
                    (p, depth + 1)
                    for p in entries
                    if p.name.casefold() not in skipped and not p.is_symlink() and p.is_dir()
                )
        except OSError:
            continue
    return found


def readiness(settings: ProgramSettings) -> dict[str, Any]:
    """Produces a readiness report that separates actual file existence from operator confirmation."""
    settings.validate()
    products = {}
    for product, location in settings.programs.items():
        exists = bool(location.path and Path(location.path).is_file())
        products[product] = {
            **asdict(location),
            "file_found": exists,
            "ready_for_manual_trial": exists and location.first_launch_confirmed,
            "compatibility_tested": False,
            "next_action": "Select the installation path or install the program."
            if not exists
            else "Launch the program for the first time; record the actual version and the first-launch confirmation."
            if not location.first_launch_confirmed
            else "Select the task card and run the real trial.",
        }
    return {
        "schema_version": "1.0",
        "recorded_at": utc_now(),
        "programs": products,
        "scope": "Local file checks and operator declarations; not license validation, CAD compatibility or human pilot results.",
    }


def freecad_command(settings: ProgramSettings) -> str:
    """Finds FreeCADCmd next to the GUI or the portable root launcher."""
    value = settings.programs["FreeCAD"].path
    if value:
        directory = Path(value).parent
        for candidate in (directory / "freecadcmd.exe", directory / "bin/freecadcmd.exe"):
            if candidate.is_file():
                return str(candidate)
    return ""


def launch_program(product: str, path: str) -> subprocess.Popen:
    """Visibly launches the GUI chosen via the user's Open program button.

    A launch does not count as import or license success; no document/macro is loaded automatically.
    """
    if (
        product not in EXECUTABLES
        or Path(path).name.casefold() != EXECUTABLES[product]
        or not Path(path).is_file()
    ):
        raise ValueError("First select a valid file path for the corresponding CAD program.")
    return subprocess.Popen([str(Path(path).resolve())], cwd=Path(path).resolve().parent)
