"""Sweep process, data integrity, resume and cancellation contract."""

import hashlib
import json
from threading import Event

import pytest
from PIL import Image

from certified_vectorization.fitting import AnalysisCancelled
from certified_vectorization.stress import run_grid


def dataset(tmp_path):
    """Produces a small hash-verified manifest with a single analytic square raster."""
    path = tmp_path / "square.png"
    Image.new("L", (100, 100), 0).save(path)
    manifest = tmp_path / "manifest.json"
    manifest.write_text(
        json.dumps(
            {
                "assets": [
                    {
                        "id": "square",
                        "source": "test",
                        "png_path": "square.png",
                        "sha256_png": hashlib.sha256(path.read_bytes()).hexdigest(),
                    }
                ]
            }
        ),
        encoding="utf8",
    )
    return manifest


def test_real_isolated_worker_and_resume_without_refit(tmp_path, monkeypatch):
    """Measures a real analysis in a child Python; the same sweep does not start a process again."""
    manifest = dataset(tmp_path)
    output = tmp_path / "results"
    result = run_grid(manifest, output, tolerances=(2,), workers=1, timeout=60)
    data = json.loads(result.read_text(encoding="utf8"))
    assert data["completed_count"] == 1 and data["status_counts"] == {"ok": 1}
    row = data["records"][0]
    assert row["strict_selected"]["metrics"]["certification"]["status"] == "proven"
    assert row["selected"]["complexity"]["piece_count"] == 4
    monkeypatch.setattr(
        "certified_vectorization.stress.subprocess.Popen", lambda *a, **k: pytest.fail("Reanalysis")
    )
    run_grid(manifest, output, tolerances=(2,), workers=1, timeout=60)
    with pytest.raises(ValueError, match="fingerprint"):
        run_grid(manifest, output, tolerances=(3,), workers=1, timeout=60)


def test_input_tampering_and_cancellation(tmp_path):
    """A changed input is rejected; cancellation is not reported as completion."""
    manifest = dataset(tmp_path)
    cancel = Event()
    cancel.set()
    with pytest.raises(AnalysisCancelled):
        run_grid(manifest, tmp_path / "cancel", tolerances=(2,), workers=1, cancel=cancel)
    (tmp_path / "square.png").write_bytes(b"bad")
    with pytest.raises(ValueError, match="SHA-256"):
        run_grid(manifest, tmp_path / "bad", tolerances=(2,))
    data = json.loads(manifest.read_text(encoding="utf8"))
    data["assets"][0]["id"] = "../escape"
    manifest.write_text(json.dumps(data), encoding="utf8")
    with pytest.raises(ValueError, match="input ID"):
        run_grid(manifest, tmp_path / "escape", tolerances=(2,))


def test_timeout_is_recorded_without_fabricated_measurements(tmp_path):
    """If the time limit including startup is exceeded, measurement fields are not fabricated."""
    manifest = dataset(tmp_path)
    result = run_grid(manifest, tmp_path / "timeout", tolerances=(2,), workers=1, timeout=0.001)
    row = json.loads(result.read_text(encoding="utf8"))["records"][0]
    assert row["status"] == "timeout" and "selected" not in row
