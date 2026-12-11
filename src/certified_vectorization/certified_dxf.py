"""Lossless DXF export of certified line-arc and Bezier models.

A certified line-arc piece is stored as its two dyadic end points and a bulge
s = tan(theta/4), theta the signed central angle, positive when the arc lies to
the right of the chord a -> b. This is exactly the vertex/bulge encoding of the
DXF LWPOLYLINE entity (bulge = tan of a quarter of the included angle,
positive for a counter-clockwise arc, which lies to the right of the chord).
Every ring made of lines and arcs is therefore written as one closed
LWPOLYLINE whose vertices and bulges are the stored binary64 values; DXF
stores reals as decimal strings of 17 significant digits, which read back to
the same binary64 numbers. The exported entity denotes the certified curve
itself, not an approximation of it. Bezier and B-spline pieces are written as
SPLINE entities with their control points (clamped knots), also without
approximation.

`roundtrip_deviation` reads a file back with ezdxf and measures the largest
distance between the curves it describes and the certified pieces.
"""

from pathlib import Path

import numpy as np

from .curves import evaluate
from .models import CurvePiece

_ARC = "circle"


def _is_line_arc(piece: CurvePiece) -> bool:
    return piece.kind == "line" or (piece.kind == _ARC and "arc" in piece.params)


def _rings(pieces: list[CurvePiece]) -> dict[int, list[CurvePiece]]:
    rings: dict[int, list[CurvePiece]] = {}
    for piece in pieces:
        rings.setdefault(piece.boundary_id, []).append(piece)
    return rings


def _ends(piece: CurvePiece) -> tuple[list[float], list[float]]:
    if piece.kind == "line":
        return piece.params["a"], piece.params["b"]
    if piece.kind == _ARC and "arc" in piece.params:
        return piece.params["arc"]["a"], piece.params["arc"]["b"]
    return piece.start, piece.end


def write_certified_dxf(pieces: list[CurvePiece], path: Path, unit: str = "mm") -> dict:
    """Write the model as DXF R2013; returns entity counts per type."""
    import ezdxf

    units = {"mm": 4, "cm": 5, "m": 6, "in": 1, "unitless": 0}
    doc = ezdxf.new("R2013")
    doc.units = units[unit]
    msp = doc.modelspace()
    counts = {"LWPOLYLINE": 0, "SPLINE": 0, "LINE": 0, "rings": 0}
    for boundary, ring in sorted(_rings(pieces).items()):
        layer = f"RING_{boundary:04d}"
        doc.layers.add(layer)
        counts["rings"] += 1
        closed = all(
            _ends(p)[1] == _ends(q)[0] for p, q in zip(ring, ring[1:] + ring[:1], strict=True)
        )
        if closed and all(_is_line_arc(p) for p in ring):
            vertices = []
            for p in ring:
                a, _ = _ends(p)
                bulge = p.params["arc"]["bulge"] if p.kind == _ARC else 0.0
                # DXF and the certified model share the bulge convention (see module doc).
                vertices.append((float(a[0]), float(a[1]), 0.0, 0.0, float(bulge)))
            msp.add_lwpolyline(vertices, format="xyseb", close=True, dxfattribs={"layer": layer})
            counts["LWPOLYLINE"] += 1
            continue
        for p in ring:
            if p.kind == "line":
                msp.add_line((*p.params["a"], 0), (*p.params["b"], 0), dxfattribs={"layer": layer})
                counts["LINE"] += 1
            elif p.kind == _ARC and "arc" in p.params:
                arc = p.params["arc"]
                msp.add_lwpolyline(
                    [(*arc["a"], 0.0, 0.0, arc["bulge"]), (*arc["b"], 0.0, 0.0, 0.0)],
                    format="xyseb",
                    dxfattribs={"layer": layer},
                )
                counts["LWPOLYLINE"] += 1
            elif p.kind == "bezier":
                controls = [tuple(map(float, c)) for c in p.params["controls"]]
                degree = len(controls) - 1
                spline = msp.add_spline(degree=degree, dxfattribs={"layer": layer})
                spline.control_points = [(*c, 0.0) for c in controls]
                spline.knots = [0.0] * (degree + 1) + [1.0] * (degree + 1)
                counts["SPLINE"] += 1
            else:
                raise ValueError(f"No lossless DXF encoding for piece kind {p.kind!r}.")
    doc.saveas(path)
    return counts


def _dxf_segments(path: Path) -> list[tuple]:
    """Segments of the file in order: ("line", a, b), ("arc", a, b, center, radius) or ("spline", curve)."""
    import ezdxf
    from ezdxf.math import bulge_to_arc

    segments = []
    for entity in ezdxf.readfile(path).modelspace():
        kind = entity.dxftype()
        if kind == "LWPOLYLINE":
            vertices = list(entity.get_points("xyb"))
            count = len(vertices) if entity.closed else len(vertices) - 1
            for k in range(count):
                x0, y0, bulge = vertices[k]
                x1, y1, _ = vertices[(k + 1) % len(vertices)]
                a, b = np.array([x0, y0]), np.array([x1, y1])
                if bulge == 0:
                    segments.append(("line", a, b))
                else:
                    center, _, _, radius = bulge_to_arc((x0, y0), (x1, y1), bulge)
                    segments.append(("arc", a, b, np.array([center.x, center.y]), radius))
        elif kind == "LINE":
            s, e = entity.dxf.start, entity.dxf.end
            segments.append(("line", np.array([s.x, s.y]), np.array([e.x, e.y])))
        elif kind == "SPLINE":
            segments.append(("spline", entity.construction_tool()))
    return segments


def roundtrip_deviation(pieces: list[CurvePiece], path: Path, samples: int = 256) -> dict:
    """Read the DXF back and compare it with the certified pieces, segment by segment.

    Pieces and DXF segments correspond one to one in ring order. For a line or
    an arc the deviation is the largest distance of densely sampled model
    points to the DXF line or circle (closed form), plus the end-point
    mismatch; for a spline the control points are compared directly.
    """
    segments = _dxf_segments(path)
    order = [p for _, ring in sorted(_rings(pieces).items()) for p in ring]
    if len(segments) != len(order):
        raise ValueError(f"{len(segments)} DXF segments for {len(order)} pieces")
    worst = {"line": 0.0, "arc": 0.0, "spline": 0.0, "endpoint": 0.0}
    for piece, segment in zip(order, segments, strict=True):
        if segment[0] == "spline":
            controls = np.asarray(piece.params["controls"], dtype=float)
            stored = np.array([(v.x, v.y) for v in segment[1].control_points])
            worst["spline"] = max(worst["spline"], float(np.abs(stored - controls).max()))
            continue
        a, b = (np.asarray(v, dtype=float) for v in _ends(piece))
        worst["endpoint"] = max(
            worst["endpoint"],
            float(np.abs(segment[1] - a).max()),
            float(np.abs(segment[2] - b).max()),
        )
        model = evaluate(piece, np.linspace(*piece.interval, samples))
        if segment[0] == "line":
            u = (segment[2] - segment[1]) / np.hypot(*(segment[2] - segment[1]))
            rel = model - segment[1]
            distance = np.abs(rel[:, 0] * u[1] - rel[:, 1] * u[0])
            worst["line"] = max(worst["line"], float(distance.max()))
        else:
            distance = np.abs(np.hypot(*(model - segment[3]).T) - segment[4])
            worst["arc"] = max(worst["arc"], float(distance.max()))
    return worst
