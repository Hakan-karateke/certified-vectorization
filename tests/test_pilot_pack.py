"""Acceptance tests for nine real CAD files, portable tasks and failed publishing."""

import json
import shutil
from pathlib import Path
from threading import Event

import pytest

from certified_vectorization.cad import available_formats
from certified_vectorization.cad_compatibility import inspect_cad
from certified_vectorization.fitting import AnalysisCancelled
from certified_vectorization.pilot import PilotStudy, summarize
from certified_vectorization.pilot_pack import asset_path, build_pack, load_pack, task_instructions

ROOT = Path(__file__).parents[1]


@pytest.fixture(scope="module")
def pack(tmp_path_factory):
    """Explicitly skips the real export test when local CAD add-ons are missing."""
    if not all(available_formats().values()):
        pytest.skip("STEP/IGES/DXF CAD add-ons not installed.")
    directory = tmp_path_factory.mktemp("pilot-pack")
    return build_pack(ROOT / "examples/cad_product_validation", directory)


def test_pack_real_formats_shared_targets_and_plans_are_not_observations(pack):
    """Cases are reopened from file; each pair shares the same target/time/quality threshold."""
    plan = load_pack(pack)
    assert plan["observation_count"] == 0 and len(plan["tasks"]) == 54
    assert sum(t["task"] == "import" for t in plan["tasks"]) == 18
    assert len(plan["assets"]) == 34
    assert plan["cases"]["ring"]["hole_count"] == 1
    assert plan["cases"]["mixed"]["edit_target"]["kind"] == "control_point"
    assert summarize(PilotStudy())["human_participants"] == 0
    for case in plan["cases"].values():
        assert case["physical_error_summary"]["combined_verified_numerical_certificate"] is False
        for kind, relative in case["cad"].items():
            path = asset_path(pack, relative)
            data, _ = inspect_cad(path)
            assert data["format"] == kind
            assert path.stat().st_size > 100
            validation = data["transfer_validation"]
            assert validation["transfer_upper_estimate"] <= validation["tolerance"]
            assert validation["polygon_nesting_preserved"]
    for a, b in zip(plan["tasks"][::2], plan["tasks"][1::2], strict=True):
        assert a["case_id"] == b["case_id"] and a["product"] == b["product"]
        assert a["task"] == b["task"] and a["method"] != b["method"]
        assert a["target_tolerance_mm"] == b["target_tolerance_mm"]
        assert a["time_limit_seconds"] == b["time_limit_seconds"]
        assert "Preparation time" in task_instructions(plan, plan["tasks"][0])


def test_moved_pack_opens_and_changed_assets_or_tasks_rejected(pack, tmp_path):
    """The pack moves as one folder; changed targets and path escapes are never opened silently."""
    moved = tmp_path / "moved"
    shutil.copytree(pack.parent, moved)
    path = moved / "plan.json"
    assert load_pack(path)["cases"]["circle"]["component_count"] == 1
    raw = path.read_bytes()
    data = json.loads(raw)
    data["tasks"][0]["target_tolerance_mm"] = 99
    path.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError, match="Task order"):
        load_pack(path)
    path.write_bytes(raw)
    data = json.loads(raw)
    data["cases"]["ring"]["hole_count"] = 0
    path.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError, match="Task target"):
        load_pack(path)
    path.write_bytes(raw)
    (moved / "circle/reconstruction.dxf").write_bytes(b"changed")
    with pytest.raises(ValueError, match="changed or missing"):
        load_pack(path)
    for relative in ["../plan.json", str(pack.resolve()), "C:/outside.exe", "circle\\model.json"]:
        with pytest.raises(ValueError):
            asset_path(path, relative)


def test_cancelled_or_failed_pack_never_publishes_partial_or_overwrites_old(tmp_path, monkeypatch):
    """Cancellation and kernel-failure outputs stay only in the temporary folder."""
    source = ROOT / "examples/cad_product_validation"
    sentinel = tmp_path / "previous/keep.txt"
    sentinel.parent.mkdir()
    sentinel.write_text("keep", encoding="utf8")
    cancel = Event()
    cancel.set()
    with pytest.raises(AnalysisCancelled):
        build_pack(source, tmp_path, cancel=cancel)

    def failed_export(*a, **k):
        raise RuntimeError("injected CAD kernel failure")

    monkeypatch.setattr("certified_vectorization.pilot_pack.export_cad", failed_export)
    with pytest.raises(RuntimeError, match="kernel failure"):
        build_pack(source, tmp_path)
    assert list(tmp_path.iterdir()) == [sentinel.parent]
    assert sentinel.read_text(encoding="utf8") == "keep"
