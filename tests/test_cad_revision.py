"""Tests for the G1 generator, the anytime joint search, parallel rings and DXF export."""

import numpy as np
from PIL import Image, ImageDraw

from certified_vectorization.certified_dxf import roundtrip_deviation, write_certified_dxf
from certified_vectorization.curves import new_piece
from certified_vectorization.geometry import trace_boundaries
from certified_vectorization.optimal_arcs import (
    _MARGIN,
    arc_exact,
    dense_nodes,
    joint_kinks,
    line_arc_pieces,
    min_piece_boundaries,
    min_piece_ring,
)
from certified_vectorization.optimal_polygon import (
    _edge_exact,
    _find_conflict,
    constrained_min_link,
    node_sequence,
)
from certified_vectorization.tangent_continuity import g1_smooth


def _stadium():
    top = [(x / 2, 20.0) for x in range(-60, 61)]
    right = [(30 + 20 * np.sin(a), 20 * np.cos(a)) for a in np.linspace(0, np.pi, 126)[1:-1]]
    bottom = [(x / 2, -20.0) for x in range(60, -61, -1)]
    left = [(-30 - 20 * np.sin(a), -20 * np.cos(a)) for a in np.linspace(0, np.pi, 126)[1:-1]]
    points = np.round(2 * np.asarray(top + right + bottom + left)) / 2
    keep = np.r_[True, np.any(np.diff(points, axis=0) != 0, axis=1)]
    return points[keep]


def _plate():
    """Rounded plate with a bolt hole and a slot: holes, arcs and straight edges."""
    image = Image.new("L", (160, 120), 0)
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((10, 10, 150, 110), radius=25, fill=255)
    draw.ellipse((35, 40, 75, 80), fill=0)
    draw.rounded_rectangle((95, 45, 135, 75), radius=15, fill=0)
    return trace_boundaries(np.asarray(image) > 127)


def test_g1_keeps_piece_count_validity_and_does_not_increase_max_turn():
    points, tolerance = _stadium(), 0.8
    result = min_piece_ring(points, tolerance)
    smooth = g1_smooth(points, result, tolerance)
    nodes, m = smooth["nodes"], len(points)
    assert len(nodes) == result["piece_count"] == len(smooth["bulges"])
    assert smooth["unverified_pieces"] == 0
    for i, j, beta in zip(nodes, nodes[1:] + nodes[:1], smooth["bulges"], strict=True):
        span = (j - i) % m or m
        assert (
            arc_exact(points, i, span, beta, tolerance)
            if beta
            else _edge_exact(points, i, span, tolerance)
        )
    after = np.abs(joint_kinks(points, nodes, smooth["bulges"]))
    assert np.allclose(after, np.abs(smooth["turns_after"]))
    smooth_joints = ~np.asarray(smooth["corners_after"])
    before = np.abs(np.asarray(smooth["turns_before"]))
    assert after[smooth_joints].max() <= before.max() + 1e-9
    # The stadium has no design corner: every joint can be made almost tangent.
    assert smooth_joints.all() and after.max() < np.radians(5)


def test_g1_keeps_design_corners_sharp():
    square = np.array(
        [(x, 0) for x in range(20)]
        + [(20, y) for y in range(20)]
        + [(x, 20) for x in range(20, 0, -1)]
        + [(0, y) for y in range(20, 0, -1)],
        dtype=float,
    )
    result = min_piece_ring(square, 0.4)
    smooth = g1_smooth(square, result, 0.4)
    corners = np.asarray(smooth["corners_after"])
    assert corners.sum() == 4
    assert np.allclose(np.abs(np.asarray(smooth["turns_after"]))[corners], np.pi / 2, atol=0.2)


def test_anytime_search_returns_valid_incumbent_and_gap_at_node_limit():
    boundaries = _plate()
    rings = [node_sequence(b, 2) for b in boundaries]
    full = constrained_min_link(rings, 1.4, max_search_nodes=5000)
    limited = constrained_min_link(rings, 1.4, max_search_nodes=1)
    assert full["optimal"]
    assert limited["feasible"] and limited["incumbent_source"] is not None
    assert limited["lower_bound"] <= full["edge_count"] <= limited["edge_count"]
    assert limited["gap"] == limited["edge_count"] - limited["lower_bound"] >= 0
    assert _find_conflict(rings, limited["cycles"], 0.25, limited["contact_points"]) is None


def test_parallel_rings_match_sequential():
    boundaries = _plate()
    components = list(range(len(boundaries)))
    one, info_one = min_piece_boundaries(boundaries, 1.0, components)
    many, info_many = min_piece_boundaries(boundaries, 1.0, components, workers=3)
    assert [r["nodes"] for r in info_one["rings"]] == [r["nodes"] for r in info_many["rings"]]
    assert [p.params for p in one] == [p.params for p in many]


def test_dxf_export_is_lossless_for_lines_arcs_and_bezier(tmp_path):
    boundaries = _plate()
    pieces = []
    for index, boundary in enumerate(boundaries):
        points = dense_nodes(boundary, 0.5)
        pieces += line_arc_pieces(points, min_piece_ring(points, 1.0 - 2 * _MARGIN), index, 0)
    assert any(p.kind == "circle" for p in pieces) and any(p.kind == "line" for p in pieces)
    path = tmp_path / "plate.dxf"
    counts = write_certified_dxf(pieces, path)
    assert counts["LWPOLYLINE"] == len(boundaries)
    deviation = roundtrip_deviation(pieces, path)
    assert max(deviation.values()) < 1e-9
    bezier = [
        new_piece("bezier", {"controls": [[0, 0], [10, 20], [30, -5], [40, 10]]}, [0.0, 1.0], 7, 7)
    ]
    write_certified_dxf(bezier, tmp_path / "b.dxf")
    assert max(roundtrip_deviation(bezier, tmp_path / "b.dxf").values()) == 0.0


def test_forbidden_pieces_are_not_used_and_bound_holds():
    points, tolerance = _stadium(), 0.8
    free = min_piece_ring(points, tolerance)
    m = len(points)
    used = {
        (i, (j - i) % m or m)
        for i, j in zip(free["nodes"], free["nodes"][1:] + free["nodes"][:1], strict=False)
    }
    graph: dict = {}
    min_piece_ring(points, tolerance, graph=graph)
    restricted = min_piece_ring(points, tolerance, forbidden=used, graph=graph)
    again = {
        (i, (j - i) % m or m)
        for i, j in zip(
            restricted["nodes"], restricted["nodes"][1:] + restricted["nodes"][:1], strict=False
        )
    }
    assert not again & used
    assert restricted["piece_count"] >= free["lower_bound"]
    # The cached graph gives the same unrestricted answer as a fresh search.
    assert min_piece_ring(points, tolerance, graph=graph)["nodes"] == free["nodes"]


def test_clearance_repair_removes_hairpins_and_certifies():
    from certified_vectorization.certification import certify
    from certified_vectorization.models import Candidate
    from certified_vectorization.optimal_arcs import clear_line_arc_rings, piece_conflicts

    # A plate with a one-pixel slit and a thin spike: ring-wise optima fold back.
    image = Image.new("L", (90, 60), 0)
    draw = ImageDraw.Draw(image)
    draw.rectangle((10, 10, 80, 50), fill=255)
    draw.rectangle((40, 10, 40, 38), fill=0)
    draw.rectangle((60, 4, 61, 10), fill=255)
    boundaries = trace_boundaries(np.asarray(image) > 127)
    epsilon, spacing, delta = 2.0, 0.5, 0.0625
    tolerance = epsilon - spacing / 2 - 2 * delta - 1e-6
    points = [dense_nodes(b) for b in boundaries]
    rings, info = clear_line_arc_rings(points, tolerance)
    assert info["conflicts_left"] == 0 and info["gap"] >= 0
    assert not piece_conflicts(list(zip(points, rings, strict=True)))
    pieces = [
        q
        for i, (p, r) in enumerate(zip(points, rings, strict=False))
        for q in line_arc_pieces(p, r, i, 0)
    ]
    proof = certify(Candidate("x", "x", pieces), boundaries, epsilon, spacing, delta / 2)
    assert proof["status"] == "proven"


def test_wrongly_oriented_ring_is_a_conflict_on_all_its_edges():
    # A two-node cycle has zero area and therefore cannot keep the ring's
    # orientation; the full node sequence can.
    ring = np.asarray([(0, 0), (4, 0), (4, 4), (0, 4)], dtype=float)
    assert _find_conflict([ring], [[0, 2]], 0.25) is not None  # zero area
    assert _find_conflict([ring], [[0, 1, 2, 3]], 0.25) is None  # the ring itself


def test_zero_width_spike_between_adjacent_pieces_is_a_conflict():
    from certified_vectorization.optimal_arcs import piece_conflicts

    points = np.asarray([(0, 0), (10, 0), (9, 0), (9, 5)], dtype=float)
    result = {"nodes": [0, 1, 2, 3], "bulges": [0.0, 0.0, 0.0, 0.0]}
    conflicts = piece_conflicts([(points, result)])
    assert (0, 0, 1) in conflicts and (0, 1, 1) in conflicts


def test_g1_rings_leave_no_new_conflicts_and_certify():
    from certified_vectorization.certification import certify
    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.models import Candidate
    from certified_vectorization.optimal_arcs import clear_line_arc_rings, piece_conflicts
    from certified_vectorization.tangent_continuity import g1_smooth_rings

    boundaries = _plate()
    components = [r["component_id"] for r in reference_topology(boundaries)["rings"]]
    points = [dense_nodes(b) for b in boundaries]
    tolerance = 2 - 0.25 - 2 * 0.0625 - 1e-6
    rings, _ = clear_line_arc_rings(points, tolerance)
    smooth, _ = g1_smooth_rings(points, rings, tolerance)
    assert [len(s["nodes"]) for s in smooth] == [len(r["nodes"]) for r in rings]
    assert not piece_conflicts(list(zip(points, smooth, strict=True)))
    pieces = [
        q
        for i, (p, r) in enumerate(zip(points, smooth, strict=True))
        for q in line_arc_pieces(p, r, i, components[i])
    ]
    proof = certify(Candidate("g1", "g1", pieces), boundaries, 2.0, 0.5, 0.0625)
    assert proof["status"] == "proven"
