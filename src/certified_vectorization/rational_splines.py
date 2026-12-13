"""Converts a stored cubic B-spline into exact rational Bernstein intervals."""

from fractions import Fraction as Q

from .models import CurvePiece

Point = tuple[Q, Q]


def _de_boor(knots: list[Q], controls: list[Point], degree: int, t: Q, span: int) -> Point:
    """Computes the exact de Boor value also at the closed ends of the selected knot interval."""
    values = list(controls[span - degree : span + 1])
    for level in range(1, degree + 1):
        for j in range(degree, level - 1, -1):
            i = span - degree + j
            denominator = knots[i + degree - level + 1] - knots[i]
            if denominator <= 0:
                raise ValueError("Zero knot interval in rational spline conversion.")
            u = (t - knots[i]) / denominator
            values[j] = tuple(
                (1 - u) * a + u * b for a, b in zip(values[j - 1], values[j], strict=True)
            )
    return values[degree]


def bezier_spans(piece: CurvePiece) -> list[list[Point]]:
    """Returns the exact Bernstein control sequences of the cubic spline on the valid interval.

    Coefficients and knots are the exact dyadic interpretation of the binary64 values. The
    result is the Hermite equivalent whose end values and derivatives are found by rational de Boor;
    SciPy's rounded derivative values are not used in the certificate. Units and
    coordinates are the working plane. Discontinuous/interior multiple knots are rejected.
    """
    p = piece.params
    if piece.kind != "bspline" or p["degree"] != 3:
        raise ValueError("Rational conversion supports only cubic B-splines.")
    knots = [Q(float(x)) for x in p["knots"]]
    controls = [tuple(Q(float(x)) for x in v) for v in p["controls"]]
    left, right = (Q(float(x)) for x in piece.interval)
    if len(knots) != len(controls) + 4 or not knots[3] <= left < right <= knots[-4]:
        raise ValueError("Rational spline has invalid dimension or validity interval.")
    if any(b < a for a, b in zip(knots[:-1], knots[1:], strict=True)):
        raise ValueError("Spline knots are not increasing.")
    inner = [t for t in knots if left < t < right]
    if len(inner) != len(set(inner)):
        raise ValueError("Interior spline knots must be simple for the certificate.")
    derivative = []
    for i, (a, b) in enumerate(zip(controls[:-1], controls[1:], strict=True)):
        width = knots[i + 4] - knots[i + 1]
        if width <= 0:
            raise ValueError("Zero knot interval in spline derivative.")
        derivative.append(tuple(3 * (y - x) / width for x, y in zip(a, b, strict=True)))
    spans = []
    for j in range(3, len(controls)):
        a, b = max(left, knots[j]), min(right, knots[j + 1])
        if a >= b:
            continue
        c0, c3 = (_de_boor(knots, controls, 3, t, j) for t in (a, b))
        d0, d3 = (_de_boor(knots[1:-1], derivative, 2, t, j - 1) for t in (a, b))
        spans.append(
            [
                c0,
                tuple(x + (b - a) * d / 3 for x, d in zip(c0, d0, strict=True)),
                tuple(x - (b - a) * d / 3 for x, d in zip(c3, d3, strict=True)),
                c3,
            ]
        )
        if len(spans) > 2048:
            raise ValueError("Rational spline conversion exceeded the 2048-interval limit.")
    if not spans:
        raise ValueError("No non-empty valid interval of the spline found.")
    return spans
