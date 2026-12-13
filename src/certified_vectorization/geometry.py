"""Deterministically traces the boundaries of a binary pixel union."""

from collections import defaultdict

import numpy as np
from numpy.typing import NDArray

from .models import Boundary

Point = tuple[int, int]


def trace_boundaries(mask: NDArray[np.bool_], max_edges: int = 400_000) -> list[Boundary]:
    """Turns the outward-facing edges of black unit squares into closed rings.

    Args:
        mask: Two-dimensional boolean array; True is inside the shape.
        max_edges: Maximum allowed number of unit boundary edges; guards interactive
            use against noisy inputs and is raised for large-input experiments.

    Returns:
        Outer and inner boundaries in Cartesian coordinates. Pixels touching at a
        corner stay in separate rings under the 4-connectivity rule. An empty mask yields an empty list.

    Raises:
        ValueError: If the input is not a two-dimensional boolean array.
    """
    if mask.ndim != 2 or mask.dtype != np.bool_:
        raise ValueError("Mask must be a two-dimensional boolean array.")
    height, _ = mask.shape
    padded = np.pad(mask, 1)
    exposed = (
        mask & ~padded[:-2, 1:-1],
        mask & ~padded[1:-1, 2:],
        mask & ~padded[2:, 1:-1],
        mask & ~padded[1:-1, :-2],
    )
    if sum(int(side.sum()) for side in exposed) > max_edges:
        raise ValueError(
            f"Image contains more than {max_edges:,} unit boundary edges. "
            + "Remove noise or use a simpler image."
        )
    adjacency: dict[Point, set[Point]] = defaultdict(set)
    # Clockwise in image coordinates; the black interior stays on the right.
    offsets = ((0, 0, 1, 0), (1, 0, 1, 1), (1, 1, 0, 1), (0, 1, 0, 0))
    for exposed_side, (ax, ay, bx, by) in zip(exposed, offsets, strict=True):
        rows, cols = np.nonzero(exposed_side)
        for row, col in zip(rows.tolist(), cols.tolist(), strict=True):
            adjacency[(col + ax, row + ay)].add((col + bx, row + by))

    directions = {(1, 0): 0, (0, 1): 1, (-1, 0): 2, (0, -1): 3}
    turn_order = {1: 0, 0: 1, 3: 2, 2: 3}
    boundaries = []
    while adjacency:
        start = next(iter(adjacency))
        current = start
        previous_direction = None
        ring: list[Point] = []
        while True:
            ring.append(current)
            candidates = adjacency[current]
            if previous_direction is None:
                following = min(candidates)
            else:

                def priority(
                    point: Point, origin: Point = current, heading: int = previous_direction
                ) -> int:
                    """Returns the right-turn priority of a candidate edge as an integer."""
                    direction = directions[(point[0] - origin[0], point[1] - origin[1])]
                    return turn_order[(direction - heading) % 4]

                following = min(candidates, key=priority)
            candidates.remove(following)
            if not candidates:
                del adjacency[current]
            previous_direction = directions[(following[0] - current[0], following[1] - current[1])]
            current = following
            if current == start:
                break
        cartesian = np.array([(x, height - y) for x, y in ring], dtype=np.int64)
        incoming = cartesian - np.roll(cartesian, 1, axis=0)
        outgoing = np.roll(cartesian, -1, axis=0) - cartesian
        # Removing collinear neighbours does not change the curve.
        turns = incoming[:, 0] * outgoing[:, 1] - incoming[:, 1] * outgoing[:, 0]
        vertices = cartesian[turns != 0]
        area2 = np.sum(
            vertices[:, 0] * np.roll(vertices[:, 1], -1)
            - vertices[:, 1] * np.roll(vertices[:, 0], -1)
        )
        points = [tuple(map(int, point)) for point in vertices]
        boundaries.append(Boundary(points, "outer" if area2 < 0 else "hole", len(points)))
    return boundaries


def _rdp(points: NDArray[np.float64], tolerance: float) -> NDArray[np.float64]:
    """Simplifies an open point chain with iterative RDP and returns the remaining points."""
    keep = {0, len(points) - 1}
    pending = [(0, len(points) - 1)]
    while pending:
        first, last = pending.pop()
        if last <= first + 1:
            continue
        start, end = points[first], points[last]
        vector = end - start
        denominator = float(vector @ vector)
        middle = points[first + 1 : last]
        if denominator == 0:
            distances = np.linalg.norm(middle - start, axis=1)
        else:
            parameter = np.clip((middle - start) @ vector / denominator, 0, 1)
            distances = np.linalg.norm(middle - start - parameter[:, None] * vector, axis=1)
        index = int(np.argmax(distances))
        if distances[index] > tolerance:
            split = first + 1 + index
            keep.add(split)
            pending.extend(((first, split), (split, last)))
    return points[sorted(keep)]


def simplify_boundary(boundary: Boundary, tolerance: float) -> Boundary:
    """Simplifies a closed boundary with the given pixel tolerance and returns a new Boundary.

    Args:
        boundary: Exact pixel boundary.
        tolerance: If zero the same object is returned; if positive RDP is applied.

    Returns:
        A boundary with at least three vertices. No topology preservation guarantee at positive tolerance.
    """
    if tolerance == 0:
        return boundary
    points = np.asarray(boundary.vertices, dtype=float)
    split = int(np.argmax(np.linalg.norm(points - points[0], axis=1)))
    first = _rdp(points[: split + 1], tolerance)
    second = _rdp(np.vstack((points[split:], points[0])), tolerance)
    simplified = np.vstack((first[:-1], second[:-1]))
    if len(simplified) < 3:
        return boundary
    return Boundary(
        [tuple(map(int, point)) for point in simplified],
        boundary.kind,
        boundary.original_vertex_count,
    )


def sample_boundaries(boundaries: list[Boundary], count: int) -> NDArray[np.float64]:
    """Samples the boundary union at equal arc-length spacing.

    Args:
        boundaries: Closed polygons to sample.
        count: Total number of samples to return.

    Returns:
        (N, 2) coordinate array. Each ring gets at least 8 samples; if count is below
        this minimum, N=8*ring count. No component is skipped.

    Raises:
        ValueError: If the boundary list is empty or count is not positive.
    """
    if not boundaries or count <= 0:
        raise ValueError("Sampling requires boundaries and a positive sample count.")
    if len(boundaries) > 1:
        perimeters = np.array(
            [
                np.linalg.norm(
                    np.roll(b.vertices, -1, axis=0) - np.asarray(b.vertices), axis=1
                ).sum()
                for b in boundaries
            ]
        )
        remaining = max(0, count - 8 * len(boundaries))
        allocation = np.floor(remaining * perimeters / perimeters.sum()).astype(int) + 8
        allocation[np.argmax(perimeters)] += max(count, 8 * len(boundaries)) - int(allocation.sum())
        return np.vstack(
            [sample_boundaries([b], int(n)) for b, n in zip(boundaries, allocation, strict=True)]
        )
    starts, ends = [], []
    for boundary in boundaries:
        vertices = np.asarray(boundary.vertices, dtype=float)
        starts.append(vertices)
        ends.append(np.roll(vertices, -1, axis=0))
    begin, end = np.vstack(starts), np.vstack(ends)
    lengths = np.linalg.norm(end - begin, axis=1)
    cumulative = np.cumsum(lengths)
    distances = np.linspace(0, cumulative[-1], count, endpoint=False)
    indices = np.searchsorted(cumulative, distances, side="right")
    previous = np.r_[0, cumulative[:-1]]
    parameter = (distances - previous[indices]) / lengths[indices]
    return begin[indices] + parameter[:, None] * (end[indices] - begin[indices])
