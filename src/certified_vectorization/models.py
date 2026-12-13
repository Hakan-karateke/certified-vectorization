"""Processing settings and JSON-portable result contracts."""

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class AnalysisConfig:
    """Validates analysis parameters.

    Attributes:
        threshold: Gray pixels equal to or darker than this value are black (0..254).
        padding: Minimum number of blank pixels on each side of the working plane.
        working_size: 0 (default) does not resample the image; one working unit is one
            source pixel. A positive value (e.g. 1000) is the legacy behaviour: the shape is
            scaled to a plane of that side and guarantees refer to the resampled image.
        tolerance: Boundary simplification tolerance in coordinate units; 0 is exact mode.
        degree: Total degree of the optional implicit polynomial (2..12).
        max_fit_points: Upper limit of points sampled at equal arc length for the polynomial.
    """

    threshold: int = 127
    padding: int = 20
    tolerance: float = 0.0
    degree: int | None = None
    max_fit_points: int = 8000
    family: str = "polygon"
    preference: str = "balanced"
    evaluation_spacing: float = 1.0
    flatten_tolerance: float = 0.05
    embed_input: bool = False
    search_strategy: str = "deterministic"
    search_budget: int = 20
    random_seed: int = 20261015
    evaluation_workers: int = 1
    certificate_mode: str = "selected"
    working_size: int = 0

    def __post_init__(self) -> None:
        """Raises ValueError on invalid settings; returns nothing."""
        import math

        if not isinstance(self.working_size, int) or not (
            self.working_size == 0 or 100 <= self.working_size <= 20000
        ):
            raise ValueError("Working plane must be 0 (native resolution) or 100..20000.")

        if not isinstance(self.threshold, int) or not 0 <= self.threshold <= 254:
            raise ValueError("Threshold must be an integer in 0..254.")
        if not isinstance(self.padding, int) or not 0 <= self.padding < 500:
            raise ValueError("Padding must be an integer in 0..499.")
        if self.working_size and 2 * self.padding >= self.working_size:
            raise ValueError("Padding does not fit in the working plane.")
        if not math.isfinite(self.tolerance) or not 0 <= self.tolerance <= 50:
            raise ValueError("Tolerance must be a finite number in 0..50.")
        if self.degree is not None and (
            not isinstance(self.degree, int) or not 2 <= self.degree <= 12
        ):
            raise ValueError("Polynomial degree must be an integer in 2..12.")
        if not isinstance(self.max_fit_points, int) or not 200 <= self.max_fit_points <= 20000:
            raise ValueError("Sample count must be an integer in 200..20000.")
        if self.family not in {
            "exact",
            "polygon",
            "auto",
            "mixed",
            "circle",
            "ellipse",
            "bezier",
            "bspline",
            "fourier",
            "adaptive",
            "topology",
            "minlink",
            "linearc",
        }:
            raise ValueError("Unknown model family.")
        if self.preference not in {"simple", "balanced", "accurate"}:
            raise ValueError("Preference must be simple, balanced or accurate.")
        if self.search_strategy not in {
            "deterministic",
            "annealing",
        } or self.certificate_mode not in {"off", "selected", "strict"}:
            raise ValueError("Invalid search or certificate mode.")
        if not isinstance(self.search_budget, int) or not 4 <= self.search_budget <= 100:
            raise ValueError("Annealing budget must be 4..100.")
        if not isinstance(self.random_seed, int) or not 0 <= self.random_seed < 2**32:
            raise ValueError("Random seed must be 0..2^32-1.")
        if not isinstance(self.evaluation_workers, int) or not 1 <= self.evaluation_workers <= 8:
            raise ValueError("CPU worker count must be 1..8.")
        if not math.isfinite(self.evaluation_spacing) or not 0.05 <= self.evaluation_spacing <= 10:
            raise ValueError("Measurement spacing must be 0.05..10 units.")
        if not math.isfinite(self.flatten_tolerance) or not 0.0001 <= self.flatten_tolerance <= 1:
            raise ValueError("Curve evaluation tolerance must be 0.0001..1 units.")


@dataclass(frozen=True)
class Boundary:
    """Holds a closed boundary and its orientation in integer pixel geometry.

    Attributes:
        vertices: Cartesian (x, y) vertices; the last vertex does not repeat the first.
        kind: 'outer' for a clockwise outer boundary, 'hole' for a counter-clockwise hole.
        original_vertex_count: Vertex count before simplification.
    """

    vertices: list[tuple[float, float]]
    kind: str
    original_vertex_count: int


@dataclass(frozen=True)
class PolynomialFit:
    """Holds the coefficients of an F(u,v)=0 approximation in normalized coordinates.

    Attributes:
        degree: Requested upper bound on total degree.
        terms: (u exponent, v exponent, coefficient) triples; the coefficient vector has norm 1.
        algebraic_rms: RMS of F over the samples; not a geometric distance.
        gradient_distance_rms: Approximate RMS of the |F|/||grad F|| distance, in pixels.
        sample_count: Number of points used in the fit.
        condition_number: Condition number of the design matrix; None indicates numerical singularity.
    """

    degree: int
    terms: list[tuple[int, int, float]]
    algebraic_rms: float
    gradient_distance_rms: float | None
    sample_count: int
    condition_number: float | None
    diagnostics: dict[str, Any] = field(default_factory=dict)


@dataclass
class CurvePiece:
    """Finite parametric curve; all lengths are in working-plane units.

    params holds the kind-specific coefficients, interval the valid parameter range.
    start/end are derived from the same coefficients. transform denotes the shared
    source transform; boundary_id and component_id refer to the topology record.
    """

    kind: str
    params: dict[str, Any]
    interval: list[float]
    start: list[float]
    end: list[float]
    boundary_id: int
    component_id: int
    transform: str = "normalization.source_to_working"
    errors: dict[str, Any] = field(default_factory=dict)
    tolerances: dict[str, float] = field(default_factory=dict)


@dataclass
class Candidate:
    """Holds the geometry, cost, acceptance and rejection evidence of an examined model."""

    id: str
    family: str
    pieces: list[CurvePiece]
    metrics: dict[str, Any] = field(default_factory=dict)
    complexity: dict[str, Any] = field(default_factory=dict)
    accepted: bool = False
    reasons: list[str] = field(default_factory=list)
    pareto: bool = False


@dataclass(frozen=True)
class AnalysisResult:
    """Holds the input transform, boundaries, approximation and measurements together.

    Attributes:
        config: Analysis settings used.
        normalization: Size, scale, offset and coordinate transform information.
        boundaries: Closed polygons of the outer boundaries and inner holes.
        polynomial: Approximate implicit polynomial if requested, otherwise None.
        metrics: Boundary counts and simplification verification.
    """

    config: AnalysisConfig
    normalization: dict[str, Any]
    boundaries: list[Boundary]
    polynomial: PolynomialFit | None
    metrics: dict[str, Any]
    reference_boundaries: list[Boundary] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    selected_id: str = ""
    topology: dict[str, Any] = field(default_factory=dict)
    provenance: dict[str, Any] = field(default_factory=dict)

    @property
    def selected(self) -> Candidate | None:
        """Returns the selected stored model; does not refit."""
        return next((c for c in self.candidates if c.id == self.selected_id), None)

    def to_dict(self) -> dict[str, Any]:
        """Converts the fields to a JSON-compatible dictionary; returns a new dict."""
        return {"schema_version": "2.4", "application_version": "3.0.0", **asdict(self)}
