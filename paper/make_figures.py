"""Makale şekillerini deney çıktılarından ve çekirdek işlevlerden üretir.

Kullanım (depo kökünden):
    python paper/make_figures.py models   # fig_models.pdf
    python paper/make_figures.py scale    # fig_scale.pdf
    python paper/make_figures.py color    # fig_color.pdf
    python paper/make_figures.py drawing bolted_flange  # fig_drawing_bolted_flange.pdf
    python paper/make_figures.py dataset  # fig_dataset.pdf
"""

import io
import json
import subprocess
import sys
import tempfile
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "paper" / "figures"
sys.path.insert(0, str(ROOT / "examples"))

INK = "#1b1b1b"
REF = "#b9b9b9"
ACCENT = "#c0392b"
BLUE = "#1f5fa8"


def _style() -> None:
    plt.rcParams.update(
        {
            "font.family": "serif",
            "font.size": 8,
            "axes.titlesize": 8,
            "axes.linewidth": 0.5,
            "pdf.fonttype": 42,
        }
    )


def models(icon: str = "bi_wrench", epsilon: float = 2.0) -> None:
    from compare_potrace import UNIT, flatten, parse_paths

    from certified_vectorization.curves import flatten as flatten_piece
    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.fitting import polygon_pieces
    from certified_vectorization.geometry import trace_boundaries
    from certified_vectorization.imaging import normalize_image
    from certified_vectorization.optimal_arcs import min_piece_boundaries
    from certified_vectorization.optimal_polygon import min_link_boundaries

    png = ROOT / "examples/icon_dataset/png" / f"{icon}.png"
    mask, _ = normalize_image(io.BytesIO(png.read_bytes()), 127, 20)
    boundaries = trace_boundaries(mask)
    components = [r["component_id"] for r in reference_topology(boundaries)["rings"]]
    spacing = min(1.0, max(0.05, epsilon / 4))
    delta = min(0.05, max(0.0001, epsilon / 16))
    rings, _ = min_link_boundaries(boundaries, epsilon - spacing / 2 - 1e-6, 2)
    polygon = [p for i, b in enumerate(rings) for p in polygon_pieces(b, i, components[i])]
    arcs, _ = min_piece_boundaries(boundaries, epsilon - spacing / 2 - 2 * delta - 1e-6, components)
    with tempfile.TemporaryDirectory() as temporary:
        bitmap, target = Path(temporary) / "in.pbm", Path(temporary) / "out.svg"
        Image.fromarray(np.where(mask, 0, 255).astype("uint8")).convert("1").save(bitmap)
        executable = ROOT / ".tmp/potrace/potrace-1.16.win64/potrace.exe"
        subprocess.run(
            [
                str(executable),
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
        potrace = parse_paths(target.read_text(encoding="utf-8"))

    def draw_pieces(axis, pieces) -> None:
        for piece in pieces:
            curve = np.asarray(flatten_piece(piece, 0.01))
            colour = ACCENT if piece.kind == "circle" else INK
            axis.plot(curve[:, 0], curve[:, 1], color=colour, lw=0.9, solid_capstyle="round")
        nodes = np.asarray([piece.start for piece in pieces])
        axis.plot(nodes[:, 0], nodes[:, 1], "o", ms=1.6, color=BLUE, mew=0)

    def draw_reference(axis) -> None:
        for boundary in boundaries:
            ring = np.asarray([*boundary.vertices, boundary.vertices[0]], dtype=float)
            axis.plot(ring[:, 0], ring[:, 1], color=REF, lw=0.6)

    def draw_potrace(axis) -> None:
        for ring in potrace:
            curve = flatten(ring)
            curve = np.vstack([curve, curve[:1]])
            axis.plot(curve[:, 0], curve[:, 1], color=INK, lw=0.9)
            nodes = np.asarray([points[0] for _, points in ring])
            axis.plot(nodes[:, 0], nodes[:, 1], "o", ms=1.6, color=BLUE, mew=0)

    everything = np.concatenate([np.asarray(b.vertices, dtype=float) for b in boundaries])
    low, high = everything.min(0), everything.max(0)
    centre = np.asarray(max(boundaries, key=lambda b: len(b.vertices)).vertices, dtype=float)
    focus = centre[len(centre) // 3]
    half = 0.11 * (high - low).max()
    titles = [
        f"pixel boundary, {sum(len(b.vertices) for b in boundaries)} edges",
        f"minimal polygon, {len(polygon)} edges",
        f"minimal line–arc, {len(arcs)} pieces",
        f"Potrace, {sum(len(r) for r in potrace)} pieces",
    ]
    _style()
    figure, axes = plt.subplots(2, 4, figsize=(7.0, 3.7))
    for column, title in enumerate(titles):
        for row in range(2):
            axis = axes[row, column]
            draw_reference(axis)
            if column == 1:
                draw_pieces(axis, polygon)
            elif column == 2:
                draw_pieces(axis, arcs)
            elif column == 3:
                draw_potrace(axis)
            axis.set_aspect("equal")
            axis.set_xticks([])
            axis.set_yticks([])
            if row == 0:
                axis.set_title(title)
                axis.set_xlim(low[0] - 15, high[0] + 15)
                axis.set_ylim(low[1] - 15, high[1] + 15)
                axis.add_patch(
                    plt.Rectangle(focus - half, 2 * half, 2 * half, fill=False, ec=BLUE, lw=0.5)
                )
            else:
                axis.set_xlim(focus[0] - half, focus[0] + half)
                axis.set_ylim(focus[1] - half, focus[1] + half)
    figure.tight_layout(pad=0.4)
    OUT.mkdir(parents=True, exist_ok=True)
    figure.savefig(OUT / "fig_models.pdf")
    (OUT / "fig_models.json").write_text(
        json.dumps(
            {
                "icon": icon,
                "epsilon": epsilon,
                "reference_edges": sum(len(b.vertices) for b in boundaries),
                "polygon_edges": len(polygon),
                "line_arc_pieces": len(arcs),
                "line_arc_arcs": sum(p.kind == "circle" for p in arcs),
                "potrace_pieces": sum(len(r) for r in potrace),
            },
            indent=1,
        ),
        encoding="utf-8",
    )


def scale() -> None:
    merged = {}
    for name in ("scale_polygon", "scale_polygon_8192", "scale_linearc"):
        path = ROOT / "examples/native_inputs" / name / "results.json"
        if not path.exists():
            continue
        for row in json.loads(path.read_text(encoding="utf-8")):
            for family in ("polygon", "linearc"):
                # Yalnızca sınıfında optimal ve sertifikası kanıtlı koşular çizilir.
                done = family in row and row[family]["optimal_in_class"]
                if done and row[family]["certificate_status"] == "proven":
                    merged[(row["kind"], row["size"], row["epsilon"], family)] = row
    rows = list(merged.values())
    _style()
    figure, axes = plt.subplots(1, 2, figsize=(7.0, 2.6), sharex=True)
    for kind, marker in (("terrain", "o"), ("drawing", "s")):
        for family, colour in (("polygon", INK), ("linearc", ACCENT)):
            data = sorted(
                (r["reference_edges"], r[family]["search_seconds"], r[family]["certify_seconds"])
                for r in rows
                if r.get("kind") == kind and r.get("epsilon") == 1.0 and family in r
            )
            if not data:
                continue
            edges, search, certify = map(np.asarray, zip(*data, strict=True))
            label = f"{kind}, {'polygon' if family == 'polygon' else 'line–arc'}"
            axes[0].loglog(edges, search, marker=marker, color=colour, lw=0.8, ms=3, label=label)
            axes[1].loglog(edges, certify, marker=marker, color=colour, lw=0.8, ms=3, label=label)
    axes[0].set_title("search time (s)")
    axes[1].set_title("certificate time (s)")
    for axis in axes:
        axis.set_xlabel("reference edges")
        axis.grid(True, which="major", lw=0.3, color="#dddddd")
    axes[0].legend(frameon=False, fontsize=7)
    figure.tight_layout(pad=0.4)
    OUT.mkdir(parents=True, exist_ok=True)
    figure.savefig(OUT / "fig_scale.pdf")


def color() -> None:
    folder = ROOT / "examples/native_inputs/color"
    results = json.loads((folder / "results.json").read_text(encoding="utf-8"))
    size = results[0]["size"]
    chosen = [r for r in results if r["family"] == "polygon"][:2]
    panels = [(f"quantised input, {size} \u00d7 {size}", folder / f"terrain_{size}.png")]
    for r in chosen:
        panels.append(
            (
                f"model, \u03b5 = {r['epsilon']:g}, {r['pieces']} edges",
                folder / f"terrain_{size}_{r['family']}_e{r['epsilon']:g}.png",
            )
        )
    _style()
    figure, axes = plt.subplots(1, len(panels), figsize=(7.0, 2.5))
    window = slice(size // 4, size // 4 + size // 3)
    for axis, (title, path) in zip(axes, panels, strict=True):
        axis.imshow(np.asarray(Image.open(path))[window, window], interpolation="nearest")
        axis.set_title(title)
        axis.set_xticks([])
        axis.set_yticks([])
    figure.tight_layout(pad=0.4, rect=(0, 0, 1, 0.97))
    OUT.mkdir(parents=True, exist_ok=True)
    figure.savefig(OUT / "fig_color.pdf")


def drawing(
    name: str = "crank_and_eccentric_2", epsilon: float = 2.0, fx: float = 0.72, fy: float = 0.30
) -> None:
    """CAD figure: one legacy drawing at native resolution, five models."""
    from cad_benchmark import potrace_record  # noqa: F401 - same Potrace call as the benchmark
    from compare_potrace import UNIT, flatten, parse_paths

    from certified_vectorization.certification import certify
    from certified_vectorization.curves import flatten as flatten_piece
    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.fitting import polygon_pieces
    from certified_vectorization.geometry import trace_boundaries
    from certified_vectorization.models import Boundary, Candidate
    from certified_vectorization.optimal_arcs import (
        clear_line_arc_rings,
        dense_nodes,
        line_arc_pieces,
    )
    from certified_vectorization.optimal_polygon import constrained_min_link, node_sequence
    from certified_vectorization.tangent_continuity import g1_smooth_rings

    png = ROOT / "examples/cad_drawings/png" / f"{name}.png"
    mask = np.asarray(Image.open(png).convert("L")) < 128
    boundaries = trace_boundaries(mask)
    components = [r["component_id"] for r in reference_topology(boundaries)["rings"]]
    spacing = min(0.5, max(0.05, epsilon / 4))
    delta = min(0.025, max(0.0001, epsilon / 32))
    nodes = [node_sequence(b, 2) for b in boundaries]
    info = constrained_min_link(nodes, epsilon - spacing / 2 - 1e-6, 0.25, 300)
    rings = [
        Boundary([tuple(map(float, n[i])) for i in cycle], b.kind, b.original_vertex_count)
        for b, n, cycle in zip(boundaries, nodes, info["cycles"], strict=True)
    ]
    polygon = [p for i, b in enumerate(rings) for p in polygon_pieces(b, i, components[i])]
    tolerance = epsilon - spacing / 2 - 2 * delta - 1e-6
    points = [dense_nodes(b) for b in boundaries]
    cleared, _ = clear_line_arc_rings(points, tolerance)
    smooth, _ = g1_smooth_rings(points, cleared, tolerance)

    def assemble(results):
        return [
            q
            for i, (p, r) in enumerate(zip(points, results, strict=True))
            for q in line_arc_pieces(p, r, i, components[i])
        ]

    arcs, g1 = assemble(cleared), assemble(smooth)
    status = {}
    for label, pieces in (("polygon", polygon), ("line_arc", arcs), ("g1", g1)):
        proof = certify(Candidate(label, label, pieces), boundaries, epsilon, spacing, delta)
        status[label] = (proof["status"], proof.get("hausdorff_upper_bound"))
    with tempfile.TemporaryDirectory() as temporary:
        bitmap, target = Path(temporary) / "in.pbm", Path(temporary) / "out.svg"
        Image.fromarray(np.where(mask, 0, 255).astype("uint8")).convert("1").save(bitmap)
        executable = ROOT / ".tmp/potrace/potrace-1.16.win64/potrace.exe"
        subprocess.run(
            [
                str(executable),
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
        potrace = parse_paths(target.read_text(encoding="utf-8"))

    def draw_pieces(axis, pieces) -> None:
        for piece in pieces:
            curve = np.asarray(flatten_piece(piece, 0.01))
            colour = ACCENT if piece.kind == "circle" else INK
            axis.plot(curve[:, 0], curve[:, 1], color=colour, lw=0.8, solid_capstyle="round")
        ends = np.asarray([piece.start for piece in pieces])
        axis.plot(ends[:, 0], ends[:, 1], "o", ms=1.4, color=BLUE, mew=0)

    def draw_reference(axis) -> None:
        for boundary in boundaries:
            ring = np.asarray([*boundary.vertices, boundary.vertices[0]], dtype=float)
            axis.plot(ring[:, 0], ring[:, 1], color=REF, lw=0.5)

    def draw_potrace(axis) -> None:
        for ring in potrace:
            curve = flatten(ring)
            curve = np.vstack([curve, curve[:1]])
            axis.plot(curve[:, 0], curve[:, 1], color=INK, lw=0.8)
            ends = np.asarray([pts[0] for _, pts in ring])
            axis.plot(ends[:, 0], ends[:, 1], "o", ms=1.4, color=BLUE, mew=0)

    everything = np.concatenate([np.asarray(b.vertices, dtype=float) for b in boundaries])
    low, high = everything.min(0), everything.max(0)
    focus = low + np.asarray([fx, fy]) * (high - low)
    half = 0.11 * (high - low).max()
    titles = [
        f"pixel boundary, {sum(len(b.vertices) for b in boundaries)} edges",
        f"minimal polygon, {len(polygon)} edges",
        f"line–arc, {len(arcs)} pieces",
        f"$G^1$ line–arc, {len(g1)} pieces",
        f"Potrace, {sum(len(r) for r in potrace)} pieces",
    ]
    _style()
    figure, axes = plt.subplots(2, 5, figsize=(7.2, 3.3))
    for column, title in enumerate(titles):
        for row in range(2):
            axis = axes[row, column]
            draw_reference(axis)
            if column == 1:
                draw_pieces(axis, polygon)
            elif column == 2:
                draw_pieces(axis, arcs)
            elif column == 3:
                draw_pieces(axis, g1)
            elif column == 4:
                draw_potrace(axis)
            axis.set_aspect("equal")
            axis.set_xticks([])
            axis.set_yticks([])
            if row == 0:
                axis.set_title(title, fontsize=7)
                axis.set_xlim(low[0] - 5, high[0] + 5)
                axis.set_ylim(low[1] - 5, high[1] + 5)
                axis.add_patch(
                    plt.Rectangle(focus - half, 2 * half, 2 * half, fill=False, ec=BLUE, lw=0.5)
                )
            else:
                axis.set_xlim(focus[0] - half, focus[0] + half)
                axis.set_ylim(focus[1] - half, focus[1] + half)
    figure.tight_layout(pad=0.3)
    OUT.mkdir(parents=True, exist_ok=True)
    figure.savefig(OUT / f"fig_drawing_{name}.pdf")
    figure.savefig(OUT / f"fig_drawing_{name}.png", dpi=600)
    (OUT / f"fig_drawing_{name}.json").write_text(
        json.dumps(
            {
                "input": name,
                "epsilon": epsilon,
                "reference_edges": sum(len(b.vertices) for b in boundaries),
                "rings": len(boundaries),
                "polygon_edges": len(polygon),
                "polygon_optimal": info["optimal"],
                "polygon_gap": info["gap"],
                "line_arc_pieces": len(arcs),
                "g1_pieces": len(g1),
                "potrace_pieces": sum(len(r) for r in potrace),
                "certificates": status,
            },
            indent=1,
        ),
        encoding="utf-8",
    )


def dataset() -> None:
    """Montage of the 19 drawing crops as used (binary, native resolution)."""
    manifest = json.loads(
        (ROOT / "examples/cad_drawings/manifest.json").read_text(encoding="utf-8")
    )
    _style()
    figure, axes = plt.subplots(3, 7, figsize=(7.2, 3.6))
    for axis in axes.ravel():
        axis.axis("off")
    for axis, asset in zip(axes.ravel(), manifest["assets"], strict=False):
        image = np.asarray(Image.open(ROOT / "examples/cad_drawings" / asset["png_path"]))
        axis.imshow(image, cmap="gray", interpolation="nearest")
        axis.set_title(asset["id"].replace("_", " "), fontsize=5.5)
    figure.tight_layout(pad=0.2)
    figure.savefig(OUT / "fig_dataset.pdf")
    figure.savefig(OUT / "fig_dataset.png", dpi=600)


def graphical_abstract(name: str = "crank_and_eccentric_2", epsilon: float = 2.0) -> None:
    """Graphical abstract (Elsevier: at least 1328 x 531 px): raster -> certified DXF profile."""
    from certified_vectorization.certification import certify
    from certified_vectorization.curves import flatten as flatten_piece
    from certified_vectorization.evaluation import reference_topology
    from certified_vectorization.geometry import trace_boundaries
    from certified_vectorization.models import Candidate
    from certified_vectorization.optimal_arcs import (
        clear_line_arc_rings,
        dense_nodes,
        line_arc_pieces,
    )

    png = ROOT / "examples/cad_drawings/png" / f"{name}.png"
    image = np.asarray(Image.open(png).convert("L"))
    mask = image < 128
    boundaries = trace_boundaries(mask)
    components = [r["component_id"] for r in reference_topology(boundaries)["rings"]]
    spacing = min(0.5, max(0.05, epsilon / 4))
    delta = min(0.025, max(0.0001, epsilon / 32))
    tolerance = epsilon - spacing / 2 - 2 * delta - 1e-6
    points = [dense_nodes(b) for b in boundaries]
    rings, info = clear_line_arc_rings(points, tolerance)
    pieces = [
        q
        for i, (p, r) in enumerate(zip(points, rings, strict=True))
        for q in line_arc_pieces(p, r, i, components[i])
    ]
    proof = certify(Candidate("g", "g", pieces), boundaries, epsilon, spacing, delta)
    _style()
    plt.rcParams.update({"font.size": 11, "axes.titlesize": 13})
    figure = plt.figure(figsize=(13.28, 5.31), dpi=150)
    left = figure.add_axes([0.01, 0.04, 0.22, 0.86])
    left.imshow(image, cmap="gray", interpolation="nearest")
    left.set_title("binary drawing (pixels)")
    left.axis("off")
    right = figure.add_axes([0.40, 0.04, 0.22, 0.86])
    for piece in pieces:
        curve = np.asarray(flatten_piece(piece, 0.01))
        colour = ACCENT if piece.kind == "circle" else INK
        right.plot(curve[:, 0], curve[:, 1], color=colour, lw=0.8)
    right.set_aspect("equal")
    right.axis("off")
    right.set_title(f"line–arc profile, {len(pieces)} pieces")
    figure.text(0.315, 0.50, "→", ha="center", va="center", fontsize=48, color=BLUE)
    figure.text(0.315, 0.36, f"ε = {epsilon:g} px", ha="center", fontsize=12)
    lines = [
        "Certificate (exact rationals + intervals)",
        f"• two-sided Hausdorff bound {proof['hausdorff_upper_bound']:.3f} ≤ ε",
        f"• topology: {'proven' if proof['status'] == 'proven' else 'undetermined'}"
        " (simple, disjoint, nested)",
        f"• piece count within {info['gap']} of a proven lower bound",
        "• lossless DXF: arcs = LWPOLYLINE bulges",
    ]
    figure.text(0.65, 0.78, lines[0], fontsize=13, weight="bold")
    for k, text in enumerate(lines[1:]):
        figure.text(0.65, 0.66 - 0.11 * k, text, fontsize=12)
    figure.savefig(OUT / "graphical_abstract.png", dpi=150)
    figure.savefig(OUT / "graphical_abstract.pdf")


if __name__ == "__main__":
    {
        "models": models,
        "scale": scale,
        "color": color,
        "drawing": drawing,
        "dataset": dataset,
        "graphical_abstract": graphical_abstract,
    }[sys.argv[1]](*sys.argv[2:3])
