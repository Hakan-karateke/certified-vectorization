"""LaTeX tables of the drawing experiments from the recorded JSON results.

Usage:
    python examples/cad_tables.py examples/cad_drawings submission_cad/manuscript/tables
"""

import json
import statistics
import sys
from pathlib import Path

import numpy as np
from PIL import Image


def pinches(png: Path) -> int:
    from certified_vectorization.geometry import trace_boundaries

    mask = np.asarray(Image.open(png).convert("L")) < 128
    return sum(
        len(b.vertices) - len({tuple(v) for v in b.vertices}) for b in trace_boundaries(mask)
    )


def mark(entry: dict) -> str:
    return r"\checkmark" if entry.get("certificate_status") == "proven" else "?"


def main() -> None:
    root, out = Path(sys.argv[1]), Path(sys.argv[2])
    out.mkdir(parents=True, exist_ok=True)
    manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
    records = json.loads((root / "results/results.json").read_text(encoding="utf-8"))["records"]
    by = {(r["id"], r["epsilon"]): r for r in records}
    rows, facts = [], {"inputs": []}
    for asset in manifest["assets"]:
        name = asset["id"]
        first, second = by[(name, 1.0)], by[(name, 2.0)]
        count = pinches(root / asset["png_path"])
        cells = [
            name.replace("_", r"\_"),
            str(first["rings"]),
            f"{first['reference_edges']:,}".replace(",", "{,}"),
            str(first["contacts"]),
            str(count),
        ]
        for r in (first, second):
            p, a = r["polygon"], r["line_arc"]
            polygon = f"{p['edge_count']}" + ("" if p["optimal"] else f" (+{p['gap']})")
            cells += [polygon + " " + mark(p), f"{a['pieces']} (+{a['gap']}) " + mark(a)]
        cells.append(str(first["potrace"]["pieces"]))
        rows.append(" & ".join(cells) + r"\\")
        facts["inputs"].append({"id": name, "pinches": count, "contacts": first["contacts"]})
    (out / "drawings_rows.tex").write_text("\n".join(rows) + "\n", encoding="utf-8")
    clean = [f for f in facts["inputs"] if f["pinches"] == 0 and f["contacts"] == 0]
    facts["clean_inputs"] = [f["id"] for f in clean]
    for epsilon in (1.0, 2.0):
        rs = [by[(f["id"], epsilon)] for f in facts["inputs"]]
        cl = [by[(f["id"], epsilon)] for f in clean]
        key = f"eps{int(epsilon)}"
        facts[key] = {
            "polygon_proven": sum(r["polygon"]["certificate_status"] == "proven" for r in rs),
            "polygon_optimal": sum(r["polygon"]["optimal"] for r in rs),
            "polygon_incumbent_sources": {
                s: sum(r["polygon"]["incumbent_source"] == s for r in rs)
                for s in ("all_nodes", "dive", "search")
            },
            "polygon_median_seconds": statistics.median(r["polygon"]["search_seconds"] for r in rs),
            "line_arc_proven": sum(r["line_arc"]["certificate_status"] == "proven" for r in rs),
            "line_arc_proven_clean": sum(
                r["line_arc"]["certificate_status"] == "proven" for r in cl
            ),
            "g1_proven_clean": sum(r["g1"]["certificate_status"] == "proven" for r in cl),
            "ringwise_inputs_with_conflicts": sum(
                r["line_arc_ringwise"]["conflicting_pieces"] > 0 for r in rs
            ),
            "ringwise_conflicting_pieces": sum(
                r["line_arc_ringwise"]["conflicting_pieces"] for r in rs
            ),
            "ringwise_pieces": sum(r["line_arc_ringwise"]["pieces"] for r in rs),
            "line_arc_pieces": sum(r["line_arc"]["pieces"] for r in rs),
            "line_arc_lower": sum(r["line_arc"]["lower_bound"] for r in rs),
            "line_arc_arcs": sum(r["line_arc"]["arcs"] for r in rs),
            "line_arc_median_seconds": statistics.median(
                r["line_arc"]["search_seconds"] for r in rs
            ),
            "polygon_edges_where_optimal": sum(
                r["polygon"]["edge_count"] for r in rs if r["polygon"]["optimal"]
            ),
            "line_arc_pieces_where_polygon_optimal": sum(
                r["line_arc"]["pieces"] for r in rs if r["polygon"]["optimal"]
            ),
            "max_dxf_deviation": max(
                max(r["line_arc"]["dxf_deviation"], r["g1"]["dxf_deviation"]) for r in rs
            ),
            "certify_median_seconds_line_arc": statistics.median(
                r["line_arc"]["certify_seconds"] for r in rs
            ),
        }
        facts[key]["g1_clean"] = [
            {
                "id": f["id"],
                "status": r["g1"]["certificate_status"],
                "before": r["g1"]["before"],
                "after": r["g1"]["after"],
                "design_corners": r["g1"]["design_corners"],
                "pieces": r["g1"]["pieces"],
                "arcs_line_arc": r["line_arc"]["arcs"],
                "arcs_g1": r["g1"]["arcs"],
                "bound": r["g1"]["certified_upper_bound"],
            }
            for f, r in zip(clean, cl, strict=True)
        ]
    lines = [
        r"\begin{tabular}{lrrrrrrrr}",
        r"\toprule",
        r"drawing & $\varepsilon$ & corners & smooth & max before & max after"
        r" & $\le1^\circ$ before & $\le1^\circ$ after & arcs\\",
        r"\midrule",
    ]
    for epsilon in (1, 2):
        for g in facts[f"eps{epsilon}"]["g1_clean"]:
            b, a = g["before"], g["after"]
            cells = [
                g["id"].replace("_", " "),
                str(epsilon),
                str(g["design_corners"]),
                str(a["smooth_joints"]),
                f"{b['max_turn_deg']:.1f}",
                f"{a['max_turn_deg']:.1f}",
                f"{100 * b['share_within_1deg']:.0f}" + r"\%",
                f"{100 * a['share_within_1deg']:.0f}" + r"\%",
                f"{g['arcs_line_arc']}" + r"$\to$" + f"{g['arcs_g1']}",
            ]
            lines.append(" & ".join(cells) + r"\\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    (out / "g1_rows.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "drawings_facts.json").write_text(json.dumps(facts, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in facts.items() if k != "inputs"}, indent=1))


if __name__ == "__main__":
    main()
