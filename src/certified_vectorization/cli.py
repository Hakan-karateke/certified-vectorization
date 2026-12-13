"""Command-line image analysis and output generation."""

import argparse
import sys
from pathlib import Path

from .cad_geometry import CadOptions
from .export import ExportOptions, export_result
from .models import AnalysisConfig
from .pipeline import analyze


def main(argv: list[str] | None = None) -> int:
    """Parses arguments and runs the analysis; returns 0 on success, 2 on error.

    Args:
        argv: Arguments without the program name; sys.argv is used if None.

    Returns:
        Operating system exit code. --help is handled by argparse.
    """
    parser = argparse.ArgumentParser(description="Produces boundary equations from a black-and-white shape.")
    parser.add_argument("image", type=Path, help="Input image (PNG, JPEG, BMP, TIFF, etc.)")
    parser.add_argument("--output", type=Path, default=Path("output"), help="Output folder")
    parser.add_argument("--threshold", type=int, default=127, help="Black threshold: 0..254")
    parser.add_argument("--padding", type=int, default=20, help="Canvas padding: 0..499")
    parser.add_argument(
        "--working-size",
        type=int,
        default=0,
        help="0: native resolution (1 unit = 1 source pixel); N: scale the image to an N-unit plane",
    )
    parser.add_argument(
        "--tolerance", type=float, default=0, help="Simplification: 0 is exact; at most 50"
    )
    parser.add_argument("--degree", type=int, help="Optional approximate polynomial degree: 2..12")
    parser.add_argument(
        "--family",
        choices=[
            "exact",
            "polygon",
            "auto",
            "mixed",
            "circle",
            "ellipse",
            "bezier",
            "bspline",
            "adaptive",
            "fourier",
            "topology",
            "minlink",
            "linearc",
        ],
        default="polygon",
    )
    parser.add_argument(
        "--preference", choices=["simple", "balanced", "accurate"], default="balanced"
    )
    parser.add_argument("--embed-input", action="store_true")
    parser.add_argument("--search", choices=["deterministic", "annealing"], default="deterministic")
    parser.add_argument("--search-budget", type=int, default=20)
    parser.add_argument("--seed", type=int, default=20261015)
    parser.add_argument("--workers", type=int, default=1)
    parser.add_argument("--certificate", choices=["off", "selected", "strict"], default="selected")
    parser.add_argument(
        "--formats",
        nargs="+",
        choices=["json", "txt", "png", "jpeg", "svg", "pdf", "dxf", "step", "iges"],
    )
    parser.add_argument("--cad-unit", choices=["mm", "cm", "m", "in"], default="mm")
    parser.add_argument(
        "--cad-scale",
        type=float,
        default=1.0,
        help="Length of one working coordinate in CAD units",
    )
    parser.add_argument(
        "--cad-tolerance",
        type=float,
        default=0.01,
        help="CAD export tolerance, in the selected CAD unit",
    )
    parser.add_argument(
        "--cad-approximate",
        action="store_true",
        help="Accept controlled approximation for curves such as Fourier",
    )
    args = parser.parse_args(argv)
    try:
        config = AnalysisConfig(
            args.threshold,
            args.padding,
            args.tolerance,
            args.degree,
            family=args.family,
            preference=args.preference,
            embed_input=args.embed_input,
            search_strategy=args.search,
            search_budget=args.search_budget,
            random_seed=args.seed,
            evaluation_workers=args.workers,
            certificate_mode=args.certificate,
            working_size=args.working_size,
        )
        result = analyze(args.image, config)
        options = ExportOptions(
            cad=CadOptions(
                unit=args.cad_unit,
                scale=args.cad_scale,
                tolerance=args.cad_tolerance,
                allow_approximation=args.cad_approximate,
            )
        )
        paths = export_result(result, args.output, formats=args.formats, options=options)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 2
    print(f"{result.metrics['boundary_count']} boundaries, {result.metrics['exported_segments']} pieces.")
    for path in paths:
        print(path.resolve())
    return 0
