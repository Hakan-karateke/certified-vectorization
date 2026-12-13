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
    return "C" if entry.get("certificate_status") == "proven" else r"U"


def grouped(value: int) -> str:
    """Thousands separated by a thin space from 10000 on, as in the text."""
    return f"{value:,}".replace(",", r"\,") if value >= 10000 else str(value)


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
            name.replace("_", " "),
            str(first["rings"]),
            grouped(first["reference_edges"]),
            str(first["contacts"]),
            str(count),
        ]
        for r in (first, second):
            p, a = r["polygon"], r["line_arc"]
            # The full node sequence (two nodes per boundary edge) is the trivial incumbent.
            trivial = p["edge_count"] == 2 * r["reference_edges"]
            cells += [
                grouped(p["edge_count"]) + (r"$^{*}$" if trivial else ""),
                grouped(p["gap"]),
                mark(p),
                grouped(a["pieces"]),
                grouped(a["gap"]),
                mark(a),
            ]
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
        r"\begin{tabular}{lrrrccc}",
        r"\toprule",
        r"drawing & $\varepsilon$ & corners & smooth & max turn ($^\circ$)"
        r" & $\le1^\circ$ & arcs\\",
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
                f"{b['max_turn_deg']:.1f}" + r"$\to$" + f"{a['max_turn_deg']:.1f}",
                f"{100 * b['share_within_1deg']:.0f}" + r"\%$\to$"
                + f"{100 * a['share_within_1deg']:.0f}" + r"\%",
                f"{g['arcs_line_arc']}" + r"$\to$" + f"{g['arcs_g1']}",
            ]
            lines.append(" & ".join(cells) + r"\\")
    lines += [r"\bottomrule", r"\end{tabular}"]
    (out / "g1_rows.tex").write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out / "drawings_facts.json").write_text(json.dumps(facts, indent=1), encoding="utf-8")
    print(json.dumps({k: v for k, v in facts.items() if k != "inputs"}, indent=1))


if __name__ == "__main__" and not {"--resolved", "--timing", "--potrace"} & set(sys.argv):
    main()


def resolved_facts(root: Path) -> dict:
    """Facts of the contact-resolved variant (resolve_contacts.py + cad_benchmark.py)."""
    report = json.loads((root / "resolve_report.json").read_text(encoding="utf-8"))
    records = json.loads((root / "results_resolved/results.json").read_text(encoding="utf-8"))[
        "records"
    ]
    added = [r["added_pixels"] for r in report]
    share = [r["added_pixels"] / r["ink_pixels_before"] for r in report]
    facts = {
        "added_pixels_total": sum(added),
        "added_pixels_median": statistics.median(added),
        "added_pixels_max": max(added),
        "drawings_without_edit": sum(a == 0 for a in added),
        "max_share_of_ink": max(share),
        "contacts_after": sum(r["contacts_after"] for r in report),
        "pinches_after": sum(r["pinches_after"] for r in report),
    }
    for epsilon in (1.0, 2.0):
        rs = [r for r in records if r["epsilon"] == epsilon and "failed" not in r]
        la = sum(r["line_arc"]["pieces"] for r in rs)
        lb = sum(r["line_arc"]["lower_bound"] for r in rs)
        facts[f"eps{int(epsilon)}"] = {
            "inputs": len(rs),
            "polygon_optimal": sum(r["polygon"]["optimal"] for r in rs),
            "polygon_proven": sum(r["polygon"]["certificate_status"] == "proven" for r in rs),
            "polygon_edges": sum(r["polygon"]["edge_count"] for r in rs),
            "line_arc_proven": sum(r["line_arc"]["certificate_status"] == "proven" for r in rs),
            "line_arc_pieces": la,
            "line_arc_lower": lb,
            "line_arc_gap_share": (la - lb) / lb,
            "line_arc_arc_share": sum(r["line_arc"]["arcs"] for r in rs) / la,
            "line_arc_bounds": [
                min(r["line_arc"]["certified_upper_bound"] for r in rs),
                max(r["line_arc"]["certified_upper_bound"] for r in rs),
            ],
            "g1_proven": sum(r["g1"]["certificate_status"] == "proven" for r in rs),
            "g1_refused": [
                {
                    "id": r["id"],
                    "bound": r["g1"]["certified_upper_bound"],
                    "reasons": r["g1"]["certificate_reasons"],
                }
                for r in rs
                if r["g1"]["certificate_status"] != "proven"
            ],
            "g1_reverted_rings": sum(r["g1"]["reverted_rings"] for r in rs),
            "rings": sum(r["rings"] for r in rs),
            "line_arc_median_seconds": statistics.median(
                r["line_arc"]["search_seconds"] for r in rs
            ),
            "max_dxf_deviation": max(r["line_arc"]["dxf_deviation"] for r in rs),
        }
    return facts


if __name__ == "__main__" and len(sys.argv) > 3 and sys.argv[3] == "--resolved":
    print(json.dumps(resolved_facts(Path(sys.argv[1])), indent=1))


def timing_rows(root: Path, output: Path) -> None:
    """Speed table from timing_repeats.json: medians of three repetitions."""
    records = json.loads((root / "timing_repeats.json").read_text(encoding="utf-8"))
    records = records["records"] if isinstance(records, dict) else records
    groups: dict = {}
    for r in records:
        groups.setdefault((r["id"], r["epsilon"]), []).append(r)
    order = [a["id"] for a in json.loads((root / "manifest.json").read_text(encoding="utf-8"))["assets"]]

    def med(key, field):
        return statistics.median(r[field] for r in groups[key])

    lines = []
    for name in order:
        cells = [name.replace("_", " ")]
        for epsilon in (1.0, 2.0):
            key = (name, epsilon)
            one, eight = med(key, "ringwise_seconds_1"), med(key, "ringwise_seconds_8")
            cells += [
                f"{med(key, 'polygon_seconds'):.1f}",
                f"{one:.1f}",
                f"{eight:.1f}",
                f"{one / eight:.1f}",
                f"{med(key, 'line_arc_certify_seconds'):.1f}",
            ]
        lines.append(" & ".join(cells) + r"\\")
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")


if __name__ == "__main__" and len(sys.argv) > 3 and sys.argv[3] == "--timing":
    timing_rows(Path(sys.argv[1]), Path(sys.argv[2]) / "speed_rows.tex")


def _setting(name: str) -> str:
    """'a1.0_O0.5' -> '1.0/0.5'; 'a1.0_n' -> '1.0/none'."""
    alpha, rest = name[1:].split("_")
    return f"{alpha}/{'none' if rest == 'n' else rest[1:]}"


def potrace_rows(root: Path, output: Path) -> dict:
    """Rows of the Potrace parameter-sweep table (drawings whose Potrace topology is proven)."""
    sweep = json.loads((root / "potrace_sweep.json").read_text(encoding="utf-8"))
    results = json.loads((root / "results" / "results.json").read_text(encoding="utf-8"))
    ours = {
        (r["id"], r["epsilon"]): r["line_arc"]
        for r in results["records"]
        if r["line_arc"].get("certificate_status") == "proven"
    }
    statuses = {}
    for r in sweep:
        statuses.setdefault(r["setting"], []).append(r.get("certificate_status") or r["status"])
    proven_ids = sorted({r["id"] for r in sweep if r.get("certificate_status") == "proven"})
    lines, facts = [], {"settings": len(statuses), "drawings": {}}
    for name in proven_ids:
        runs = [r for r in sweep if r["id"] == name and r.get("certificate_status") == "proven"]
        cells = [name.replace("_", " ")]
        entry = {}
        for epsilon in (1.0, 2.0):
            piece = ours[(name, epsilon)]
            own = 2 * piece["pieces"] + piece["arcs"]
            within = [r for r in runs if r["certified_upper_bound"] <= epsilon]
            best = min(within, key=lambda r: r["parameters"]) if within else None
            entry[epsilon] = {"ours": own, "potrace": best and best["parameters"],
                              "setting": best and best["setting"]}
            cells += [str(own), str(best["parameters"]) if best else "--",
                      _setting(best["setting"]) if best else "--"]
        low = min(r["certified_upper_bound"] for r in runs)
        cells.append(f"{low:.2f}")
        entry["lowest_bound"] = low
        facts["drawings"][name] = entry
        lines.append(" & ".join(cells) + r" \\")
    facts["per_setting"] = {k: {s: v.count(s) for s in set(v)} for k, v in statuses.items()}
    output.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return facts


if __name__ == "__main__" and len(sys.argv) > 3 and sys.argv[3] == "--potrace":
    print(json.dumps(potrace_rows(Path(sys.argv[1]), Path(sys.argv[2]) / "potrace_rows.tex"), indent=1))
