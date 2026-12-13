"""Fits a non-zero implicit polynomial to boundary samples via SVD."""

import numpy as np
from numpy.typing import NDArray
from scipy.linalg import svd

from .models import PolynomialFit


def fit_polynomial(
    points: NDArray[np.float64], degree: int, plane: float = 1000.0
) -> PolynomialFit:
    """Computes the coefficients of the polynomial F(u,v)=sum(c_ij u^i v^j)=0.

    Args:
        points: (N, 2) coordinate array; x and y lie in the 0..plane plane.
        degree: Upper bound on total degree; 2..12.
        plane: Side of the working plane; normalization is relative to its half.

    Returns:
        Coefficients minimising ||A c||₂ subject to ||c||₂=1, and diagnostic measures.
        Uses u=(x-h)/h and v=(y-h)/h, h=plane/2. A small residual does not guarantee
        the correct zero set; extra branches and singularities may occur.

    Raises:
        ValueError: If the points are not finite, have the wrong shape or are too few.
    """
    points = np.asarray(points, dtype=float)
    if not isinstance(degree, int) or not 2 <= degree <= 12:
        raise ValueError("Polynomial degree must be in 2..12.")
    powers = [(i, total - i) for total in range(degree + 1) for i in range(total + 1)]
    if (
        points.ndim != 2
        or points.shape[1] != 2
        or len(points) < len(powers)
        or not np.isfinite(points).all()
    ):
        raise ValueError("Polynomial requires a sufficient number of finite (x,y) samples.")
    half = plane / 2
    u, v = ((points - half) / half).T
    matrix = np.column_stack([u**i * v**j for i, j in powers])
    _, singular_values, vh = svd(matrix, full_matrices=False, lapack_driver="gesvd")
    coefficients = vh[-1]
    # The sign ambiguity of the SVD is resolved by making the largest coefficient positive.
    coefficients *= 1 if coefficients[np.argmax(np.abs(coefficients))] >= 0 else -1
    residual = matrix @ coefficients
    du = np.zeros_like(u)
    dv = np.zeros_like(v)
    for coefficient, (i, j) in zip(coefficients, powers, strict=True):
        if i:
            du += coefficient * i * u ** (i - 1) * v**j
        if j:
            dv += coefficient * j * u**i * v ** (j - 1)
    gradient = np.hypot(du, dv) / half
    # The distance approximation is undefined at singular gradients; do not divide by a tiny number.
    valid = gradient > 1e-12
    distance = float(np.sqrt(np.mean((residual / gradient) ** 2))) if valid.all() else None
    smallest = singular_values[-1]
    condition = (
        float(singular_values[0] / smallest)
        if smallest > np.finfo(float).eps * singular_values[0]
        else None
    )
    return PolynomialFit(
        degree,
        [(i, j, float(c)) for (i, j), c in zip(powers, coefficients, strict=True)],
        float(np.sqrt(np.mean(residual**2))),
        distance,
        len(points),
        condition,
        {"plane": float(plane)},
    )


def evaluate_polynomial(
    fit: PolynomialFit, x: NDArray[np.float64], y: NDArray[np.float64]
) -> NDArray[np.float64]:
    """Returns F values on the given x/y arrays, with the same shape as broadcasting yields.

    Args:
        fit: Polynomial coefficients in normalized coordinates.
        x: Cartesian x coordinates; NumPy broadcasting is supported.
        y: Cartesian y coordinates.

    Returns:
        F(x,y) values in the common broadcast shape of x and y.
    """
    half = float(fit.diagnostics.get("plane", 1000.0)) / 2
    u, v = (np.asarray(x) - half) / half, (np.asarray(y) - half) / half
    result = np.zeros(np.broadcast_shapes(u.shape, v.shape))
    for i, j, coefficient in fit.terms:
        result += coefficient * u**i * v**j
    return result


def polynomial_diagnostics(fit: PolynomialFit, boundaries: list) -> dict:
    """Searches for zero branches on a 501x501 grid; gives no completeness guarantee.

    Marching squares can miss sub-pixel branches. Hence the polynomial is not an
    automatically accepted boundary model; displayed branches are stored in the project.
    """
    from matplotlib.figure import Figure
    from scipy.spatial import cKDTree

    from .geometry import sample_boundaries

    axis = np.linspace(0, float(fit.diagnostics.get("plane", 1000.0)), 501)
    x, y = np.meshgrid(axis, axis)
    values = evaluate_polynomial(fit, x, y)
    figure = Figure()
    axes = figure.add_subplot()
    contour = axes.contour(x, y, values, levels=[0])
    paths = [p for p in contour.allsegs[0] if len(p) > 1]
    points = np.vstack(paths) if paths else np.empty((0, 2))
    reference = sample_boundaries(boundaries, 8000)
    maximum = None
    rms = None
    if len(points):
        forward = cKDTree(points).query(reference)[0]
        backward = cKDTree(reference).query(points)[0]
        maximum = float(max(forward.max(), backward.max()))
        rms = float(np.sqrt(np.mean(np.r_[forward, backward] ** 2)))
    closed = sum(np.linalg.norm(p[0] - p[-1]) < 1e-6 for p in paths)
    figure.clear()
    return {
        "status": "exploratory_not_admissible",
        "grid_size": [501, 501],
        "grid_spacing": 2.0,
        "zero_paths": [p.tolist() for p in paths],
        "closed_paths_detected": int(closed),
        "open_paths_detected": len(paths) - int(closed),
        "reference_boundary_count": len(boundaries),
        "branch_count_matches_at_grid_resolution": len(paths) == len(boundaries),
        "sampled_point_cloud_distance": maximum,
        "sampled_point_cloud_rms": rms,
        "geometric_error_upper_bound": None,
        "warning": "Grid does not rigorously exclude extra branches/missing components. Algebraic residual is not geometric error.",
    }
