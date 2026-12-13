"""Positive-weight rational quadratic conic arcs with shared dyadic endpoints.

For a circle bulge=tan(signed central angle/4); for an ellipse three controls and the
middle weight are the primary coefficients. No centre/angle cache is stored. All
coordinates are in the working plane; an increasing interval [a,b] is mapped to [0,1] by u=(t-a)/(b-a).
"""

from fractions import Fraction as Q

import numpy as np

from .models import CurvePiece


def is_rational_arc(piece: CurvePiece) -> bool:
    """Distinguishes the new rational arc contract from full rings and legacy angular arcs."""
    return piece.kind in {"circle", "ellipse"} and "arc" in piece.params


def homogeneous_controls(piece: CurvePiece) -> list[tuple[Q, Q, Q]]:
    """Converts the coefficients into exact rational (wx,wy,w) controls.

    A positive weight, a finite/non-degenerate arc and a single authoritative parameter set
    are required. Hence the denominator is positive on [0,1] and the convex hull is valid.
    """
    if not is_rational_arc(piece) or set(piece.params) != {"arc"}:
        raise ValueError("Rational arc must contain only arc parameters.")
    arc = piece.params["arc"]
    if piece.kind == "circle":
        if set(arc) != {"a", "b", "bulge"}:
            raise ValueError("Circular arc must contain a, b and bulge.")
        if np.asarray([arc["a"], arc["b"]]).shape != (2, 2):
            raise ValueError("Arc endpoints must be two-dimensional.")
        a, b = [tuple(Q(float(x)) for x in arc[k]) for k in ("a", "b")]
        s = Q(float(arc["bulge"]))
        if a == b or not 0 < abs(s) < 1:
            raise ValueError("Circular arc requires distinct endpoints and 0<|bulge|<1.")
        w = (1 - s * s) / (1 + s * s)
        j = (a[1] - b[1], b[0] - a[0])
        interior = tuple(w * (a[k] + b[k]) / 2 - s * j[k] / (1 + s * s) for k in (0, 1))
        return [(*a, Q(1)), (*interior, w), (*b, Q(1))]
    if set(arc) != {"controls", "weight"} or np.asarray(arc["controls"]).shape != (3, 2):
        raise ValueError("Elliptic arc must contain three 2D controls and weight.")
    a, p, b = [tuple(Q(float(x)) for x in row) for row in arc["controls"]]
    w = Q(float(arc["weight"]))
    cross = (p[0] - a[0]) * (b[1] - a[1]) - (p[1] - a[1]) * (b[0] - a[0])
    if not 0 < w < 1 or cross == 0:
        raise ValueError("Elliptic arc requires 0<weight<1 and non-collinear controls.")
    return [(*a, Q(1)), (w * p[0], w * p[1], w), (*b, Q(1))]


def arc_evaluate(piece: CurvePiece, t: np.ndarray, derivative: bool = False) -> np.ndarray:
    """Computes the rational Bernstein sum or its first derivative with respect to t."""
    h = np.asarray(homogeneous_controls(piece), dtype=float)
    a, b = piece.interval
    u = (t - a) / (b - a)
    basis = np.column_stack(((1 - u) ** 2, 2 * u * (1 - u), u**2))
    v = basis @ h
    if derivative:
        d = 2 * np.column_stack((1 - u, u)) @ np.diff(h, axis=0) / (b - a)
        return (d[:, :2] * v[:, 2:] - v[:, :2] * d[:, 2:]) / v[:, 2:] ** 2
    return v[:, :2] / v[:, 2:]


def arc_flatten(piece: CurvePiece, tolerance: float) -> np.ndarray:
    """Produces a controlled polygon via homogeneous de Casteljau and the finite chord capsule.

    This fast path uses float64; the independent certificate repeats the same
    subdivision with exact rational coefficients. No silent acceptance at the depth/work limit.
    """
    original = np.asarray(homogeneous_controls(piece), dtype=float)
    output = [original[0, :2] / original[0, 2]]
    pending = [(original, 0)]
    while pending:
        h, depth = pending.pop()
        c = h[:, :2] / h[:, 2:]
        d = c[-1] - c[0]
        norm = float(d @ d)
        u = np.clip((c - c[0]) @ d / norm, 0, 1) if norm else np.zeros(3)
        bound = np.linalg.norm(c - c[0] - u[:, None] * d, axis=1).max()
        if bound <= tolerance:
            output.append(c[-1])
        elif depth < 24 and len(output) + len(pending) < 200000:
            left, right = (h[:-1] + h[1:]) / 2
            mid = (left + right) / 2
            pending.extend(
                [
                    (np.array([mid, right, h[-1]]), depth + 1),
                    (np.array([h[0], left, mid]), depth + 1),
                ]
            )
        else:
            raise ValueError("Rational arc evaluation did not converge within the resource limit.")
    return np.asarray(output)


def arc_equation(piece: CurvePiece) -> str:
    """Explains the primary coefficients and the derived rational formula with lossless digits."""
    arc = piece.params["arc"]
    if piece.kind == "circle":
        definition = (
            f"A={arc['a']}; B={arc['b']}; s={arc['bulge']:.17g}; "
            "J=(-(B_y-A_y),B_x-A_x); w=(1-s²)/(1+s²); "
            "V=w(A+B)/2-s*J/(1+s²)"
        )
    else:
        definition = f"A,P,B={arc['controls']}; w={arc['weight']:.17g}; V=w*P"
    return "r(t)=((1-u)² A+2u(1-u)V+u² B)/((1-u)²+2w*u(1-u)+u²); u=(t-a)/(b-a); " + definition
