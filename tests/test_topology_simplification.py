"""Local isotopy witness and independent negative tests for contact-preserving simplification."""

import copy
from pathlib import Path
from threading import Event

import pytest

from certified_vectorization import AnalysisConfig, analyze
from certified_vectorization.certification import certify
from certified_vectorization.fitting import AnalysisCancelled, polygon_pieces
from certified_vectorization.models import Boundary, Candidate
from certified_vectorization.project import load_project, save_project
from certified_vectorization.topology_simplification import (
    _intersection_allowed,
    simplify_topology,
    verify_simplification,
)


def test_triangle_test_detects_contained_hole_and_allows_only_fixed_endpoints():
    """A small component inside the triangle and an overlap on the boundary are not missed."""
    a, b, c = (0, 0), (0, 10), (10, 0)
    assert not _intersection_allowed(a, b, c, (2, 2), (2, 3))
    assert not _intersection_allowed(a, b, c, (0, 2), (0, 8))
    assert not _intersection_allowed(a, b, c, (-2, 2), (2, 2))
    assert _intersection_allowed(a, b, c, (-2, 0), (0, 0))
    assert _intersection_allowed(a, b, c, (20, 20), (30, 30))


def test_replayed_witness_rejects_changed_coefficients_and_branch_deletion():
    """A stored success flag is not enough for modified geometry or contact deletion."""
    boundary = Boundary(
        [
            (100, 100),
            (100, 150),
            (100, 200),
            (150, 200),
            (200, 200),
            (200, 150),
            (200, 100),
            (150, 100),
        ],
        "outer",
        8,
    )
    output, witness = simplify_topology([boundary], 1)
    candidate = Candidate(
        "topology", "topology", polygon_pieces(output[0], 0, 0), {"topology_witness": witness}
    )
    assert verify_simplification(candidate, [boundary])["verified_removals"] == 4
    bad = copy.deepcopy(candidate)
    bad.pieces[0].params["a"][0] += 1
    with pytest.raises(ValueError, match="coefficients"):
        verify_simplification(bad, [boundary])
    contact = Boundary(
        [
            (100, 100),
            (100, 200),
            (200, 200),
            (200, 100),
            (300, 100),
            (300, 0),
            (200, 0),
            (200, 100),
        ],
        "outer",
        8,
    )
    bad = Candidate(
        "branch",
        "topology",
        [],
        {"topology_witness": {"version": "empty_triangles_v1", "removed_vertices": [3]}},
    )
    with pytest.raises(ValueError, match="triangle"):
        verify_simplification(bad, [contact])


def test_deer_contacts_simplify_with_verified_error_and_survive_reopen(tmp_path):
    """Tests a 90-ring real input that previously fell back to the exact model only."""
    source = Path(__file__).parents[1] / "examples/complex_inputs/png/mpeg7_deer.png"
    if not source.exists():
        pytest.skip("Downloaded external data not found.")
    result = analyze(
        source, AnalysisConfig(family="topology", tolerance=2, certificate_mode="strict")
    )
    assert len(result.reference_boundaries) == 90 and len(result.selected.pieces) < 2100
    assert len(result.topology["contacts"]) == 5
    proof = result.selected.metrics["certification"]
    assert proof["status"] == "proven" and proof["hausdorff_upper_bound"] <= 2
    assert proof["topology_method"] == "replayed_exact_empty_triangle_planar_graph_isotopy"
    assert proof["verified_removals"] > 2000
    loaded = load_project(save_project(result, tmp_path / "deer.json"))
    assert loaded.topology == result.topology
    assert loaded.selected.metrics["certification"]["status"] == "proven"
    tampered = copy.deepcopy(result.selected)
    tampered.metrics["topology_witness"]["removed_vertices"].append(0)
    assert certify(tampered, result.reference_boundaries, 2)["status"] == "undetermined"


def test_topology_search_honors_cancellation():
    """Cancellation does not return as a usable partial candidate."""
    event = Event()
    event.set()
    with pytest.raises(AnalysisCancelled):
        simplify_topology([Boundary([(0, 0), (0, 10), (10, 10), (10, 0)], "outer", 4)], 1, event)
