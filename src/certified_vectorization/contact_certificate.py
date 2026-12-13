"""Exact rational topology certificate for polygon models of point-contact references.

Reference rings may touch each other (or themselves) at pixel corners; in that
case the rings are not disjoint Jordan curves and the Bernstein/Jordan sufficient
conditions do not apply. Here the reference Γ and the polygon model M are treated
as plane graphs whose vertices are the contact points, and the following
conditions are tested with exact rational arithmetic only:

1. On every ring the cyclic sequence of contact points is the same in Γ and M.
2. At every contact point the labelled cyclic order of incoming/outgoing rays
   (the rotation system) is the same in Γ and M, and no two rays coincide.
3. Non-adjacent edges of M do not intersect except at a shared contact
   endpoint; adjacent edges do not fold back.
4. For every contact-connected ring component, the unbounded face and the face
   containing each of the other components are the same in Γ and M. Faces are
   named by the (arc, left/right) classes derived from the rotation system.

Condition 4 cannot be replaced by area sign and containing ring alone: for three
discs arranged in a ring by contacts, swapping the middle face with the outer
face keeps the rotation system, area signs and containment unchanged but changes
the plane embedding (counterexample in tests/test_constrained_polygon.py).

If the conditions hold, the two plane graphs have the same rotation system, the
same outer faces and the same face containment; hence there is an
orientation-preserving homeomorphism of the plane carrying Γ to M ring by ring. The
conditions are sufficient; their failure does not show that topology is broken.
"""

from fractions import Fraction as Q
from functools import cmp_to_key
from itertools import product

Point = tuple[Q, Q]


def _half(v: Point) -> int:
    return 0 if (v[1] > 0 or (v[1] == 0 and v[0] > 0)) else 1


def _compare(u: Point, v: Point) -> int:
    """Compares directions by angle in [0, 2π) with exact arithmetic."""
    if _half(u) != _half(v):
        return _half(u) - _half(v)
    cross = u[0] * v[1] - u[1] * v[0]
    return -1 if cross > 0 else (1 if cross < 0 else 0)


def _rotation(rings: dict[int, list[Point]], contacts: set[Point]) -> dict | None:
    """Derives the cyclic order of labelled rays at every contact point."""
    rays: dict[Point, list] = {}
    for ring, vertices in rings.items():
        count, occurrence = len(vertices), 0
        for k, vertex in enumerate(vertices):
            if vertex not in contacts:
                continue
            for label, other in (("in", vertices[k - 1]), ("out", vertices[(k + 1) % count])):
                direction = (other[0] - vertex[0], other[1] - vertex[1])
                if direction == (0, 0):
                    return None
                rays.setdefault(vertex, []).append((direction, (ring, occurrence, label)))
            occurrence += 1
    system = {}
    for vertex, items in rays.items():
        items.sort(key=cmp_to_key(lambda a, b: _compare(a[0], b[0])))
        if any(
            _compare(a[0], b[0]) == 0 for a, b in zip(items, items[1:] + items[:1], strict=True)
        ):
            return None
        labels = [label for _, label in items]
        start = labels.index(min(labels))
        system[vertex] = labels[start:] + labels[:start]
    return system


def _canonical(vertices: list[Point], contacts: set[Point]) -> list[list[Point]]:
    """All rotations of the vertex list that start with the smallest rotation of the contact sequence.

    A ring without contacts is left unchanged. If the contact sequence equals one
    of its own rotations (e.g. a ring passing twice through the same point) several
    candidates are returned; each is a valid relabelling mapping the ring to itself.
    """
    positions = [k for k, v in enumerate(vertices) if v in contacts]
    if not positions:
        return [vertices]
    sequence = [vertices[k] for k in positions]
    rotations = [sequence[i:] + sequence[:i] for i in range(len(sequence))]
    best = min(rotations)
    return [
        vertices[positions[i] :] + vertices[: positions[i]]
        for i, rotation in enumerate(rotations)
        if rotation == best
    ]


def _contact_sequence(vertices: list[Point], contacts: set[Point]) -> list[Point]:
    return [v for v in vertices if v in contacts]


def _side(p: Point, q: Point, r: Point) -> int:
    value = (q[0] - p[0]) * (r[1] - p[1]) - (q[1] - p[1]) * (r[0] - p[0])
    return (value > 0) - (value < 0)


def _on_segment(p: Point, q: Point, r: Point) -> bool:
    return (
        _side(p, q, r) == 0
        and min(p[0], q[0]) <= r[0] <= max(p[0], q[0])
        and min(p[1], q[1]) <= r[1] <= max(p[1], q[1])
    )


def _intersect(a: Point, b: Point, c: Point, d: Point) -> bool:
    """Whether closed segments share a point (exact rational)."""
    if _side(a, b, c) * _side(a, b, d) < 0 and _side(c, d, a) * _side(c, d, b) < 0:
        return True
    return (
        _on_segment(a, b, c) or _on_segment(a, b, d) or _on_segment(c, d, a) or _on_segment(c, d, b)
    )


def _edges_embedded(rings: dict[int, list[Point]], contacts: set[Point]) -> bool:
    edges = []
    for ring, vertices in rings.items():
        count = len(vertices)
        if count < 3:
            return False
        for k in range(count):
            a, b, c = vertices[k - 1], vertices[k], vertices[(k + 1) % count]
            if a == b:
                return False
            # Consecutive edges must not fold back.
            ex, ey, fx, fy = b[0] - a[0], b[1] - a[1], c[0] - b[0], c[1] - b[1]
            if ex * fy - ey * fx == 0 and ex * fx + ey * fy <= 0:
                return False
            edges.append((ring, k, count, b, c))
    boxes = [
        (min(a[0], b[0]), min(a[1], b[1]), max(a[0], b[0]), max(a[1], b[1]))
        for _, _, _, a, b in edges
    ]
    order = sorted(range(len(edges)), key=lambda i: boxes[i][0])
    for position, i in enumerate(order):
        ring, k, count, a, b = edges[i]
        for j in order[position + 1 :]:
            if boxes[j][0] > boxes[i][2]:
                break
            if boxes[j][1] > boxes[i][3] or boxes[i][1] > boxes[j][3]:
                continue
            other, n, _, c, d = edges[j]
            if ring == other and ((n - k) % count == 1 or (k - n) % count == 1):
                continue
            shared = {a, b} & {c, d}
            if shared:
                # A shared endpoint can only be a contact point; directional separation is
                # proven by the rotation-system check, so no other common point remains.
                if len(shared) != 1 or not shared <= contacts:
                    return False
                continue
            if _intersect(a, b, c, d):
                return False
    return True


def _groups(rings: dict[int, list[Point]], contacts: set[Point]) -> list[list[int]]:
    """Ring components connected through shared contact points."""
    owner: dict[Point, int] = {}
    parent = {i: i for i in rings}

    def find(i: int) -> int:
        while parent[i] != i:
            parent[i] = parent[parent[i]]
            i = parent[i]
        return i

    for i, vertices in rings.items():
        for vertex in vertices:
            if vertex in contacts:
                parent[find(i)] = find(owner.setdefault(vertex, i))
    groups: dict[int, list[int]] = {}
    for i in sorted(rings):
        groups.setdefault(find(i), []).append(i)
    return list(groups.values())


def _faces(system: dict, passes: dict[int, int]):
    """Builds face classes from the rotation system; (ring, arc, side) → class representative.

    Arc k is the part of the ring from its k-th contact passage to the next; side
    0 is the left of the arc, 1 the right. The angle between two consecutive rays at
    a contact point is a corner of a single face: the counter-clockwise side of
    the first ray and the clockwise side of the second lie in the same face.
    """
    parent: dict[tuple, tuple] = {}

    def find(dart: tuple) -> tuple:
        parent.setdefault(dart, dart)
        while parent[dart] != dart:
            parent[dart] = parent[parent[dart]]
            dart = parent[dart]
        return dart

    def side(label: tuple, counterclockwise: bool) -> tuple:
        ring, occurrence, kind = label
        if kind == "out":
            return (ring, occurrence, 0 if counterclockwise else 1)
        return (ring, (occurrence - 1) % passes[ring], 1 if counterclockwise else 0)

    for labels in system.values():
        for a, b in zip(labels, labels[1:] + labels[:1], strict=True):
            parent[find(side(a, True))] = find(side(b, False))
    return find


def _embedding(
    rings: dict[int, list[Point]], contacts: set[Point], groups: list[list[int]], find
) -> dict | None:
    """Returns the unbounded face of each component and the face containing each other component.

    Ring lists (if any) must start at a contact vertex. The unbounded face lies
    beyond the leftmost (most counter-clockwise) ray at the lexicographically
    smallest vertex of the component. The face containing another component is the
    east side of the first edge hit by a horizontal ray cast westward from an edge
    point of that component; the ray height is chosen to avoid every vertex.
    """
    arcs = {}
    for i, vertices in rings.items():
        current, numbers = -1, []
        for vertex in vertices:
            current += vertex in contacts
            numbers.append(max(current, 0))
        arcs[i] = numbers
    group_of = {i: c for c, members in enumerate(groups) for i in members}
    result = {}
    for c, members in enumerate(groups):
        low = min(v for i in members for v in rings[i])
        best = None
        for i in members:
            vertices = rings[i]
            count = len(vertices)
            for k, vertex in enumerate(vertices):
                if vertex != low:
                    continue
                for other, edge, right in (
                    (vertices[k - 1], k - 1, 1),
                    (vertices[(k + 1) % count], k, 0),
                ):
                    d = (other[0] - low[0], other[1] - low[1])
                    if best is None or best[0][0] * d[1] - best[0][1] * d[0] > 0:
                        best = (d, (i, arcs[i][edge], right))
        result[c, None] = find(best[1])
    edges = [(i, k, v[k], v[(k + 1) % len(v)]) for i, v in rings.items() for k in range(len(v))]
    if len(groups) == 1:
        return result
    for d, members in enumerate(groups):
        vertices = rings[members[0]]
        steep = [
            (a, b)
            for a, b in zip(vertices, vertices[1:] + vertices[:1], strict=True)
            if a[1] != b[1]
        ]
        if not steep:
            return None
        a, b = steep[0]
        low, high = min(a[1], b[1]), max(a[1], b[1])
        between = [
            w[1] for j, ring in rings.items() if group_of[j] != d for w in ring if low < w[1] < high
        ]
        level = (low + min(between, default=high)) / 2
        x = a[0] + (level - a[1]) * (b[0] - a[0]) / (b[1] - a[1])
        nearest: dict[int, tuple] = {}
        for j, k, p, q in edges:
            c = group_of[j]
            if c == d or (p[1] > level) == (q[1] > level):
                continue
            hit = p[0] + (level - p[1]) * (q[0] - p[0]) / (q[1] - p[1])
            if hit == x or (c in nearest and nearest[c][0] == hit):
                return None
            if hit < x and (c not in nearest or hit > nearest[c][0]):
                nearest[c] = (hit, (j, arcs[j][k], 1 if q[1] > p[1] else 0))
        for c in range(len(groups)):
            if c != d:
                result[c, d] = find(nearest[c][1]) if c in nearest else result[c, None]
    return result


def contact_polygon_proof(model: dict[int, list[Point]], reference: dict[int, list[Point]]) -> bool:
    """Proves that a contact reference and a polygon model have the same plane embedding.

    Args:
        model, reference: ring ID → exact rational vertex list (no closing repeat).

    Returns:
        True if all four sufficient conditions hold in exact arithmetic.
    """
    if set(model) != set(reference):
        return False
    seen: set[Point] = set()
    contacts: set[Point] = set()
    for vertices in reference.values():
        for vertex in vertices:
            (contacts if vertex in seen else seen).add(vertex)
    if not contacts:
        return False
    reference = {i: _canonical(v, contacts)[0] for i, v in reference.items()}
    for i in reference:
        if _contact_sequence(_canonical(model[i], contacts)[0], contacts) != _contact_sequence(
            reference[i], contacts
        ):
            return False
        # Model vertices must not repeat except at contact points.
        plain = [v for v in model[i] if v not in contacts]
        if len(plain) != len(set(plain)):
            return False
    expected = _rotation(reference, contacts)
    if expected is None or not _edges_embedded(model, contacts):
        return False
    groups = _groups(reference, contacts)
    passes = {i: max(1, len(_contact_sequence(v, contacts))) for i, v in reference.items()}
    find = _faces(expected, passes)
    target = _embedding(reference, contacts, groups, find)
    if target is None:
        return False
    # For symmetric contact sequences every labelling mapping the ring to itself is tried.
    options = {i: _canonical(v, contacts) for i, v in model.items()}
    total = 1
    for candidates in options.values():
        total *= len(candidates)
    if total > 256:
        return False
    keys = sorted(options)
    for choice in product(*(range(len(options[i])) for i in keys)):
        relabelled = {i: options[i][c] for i, c in zip(keys, choice, strict=True)}
        if (
            _rotation(relabelled, contacts) == expected
            and _embedding(relabelled, contacts, groups, find) == target
        ):
            return True
    return False
