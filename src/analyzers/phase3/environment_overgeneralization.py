"""Environment Overgeneralization trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="environment_overgeneralization",
    name_en="Overgeneralization (Environment Observation)",
    name_zh="环境观察过度泛化",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Environment Understanding",
    definition=(
        "The model treats an incidental or unrepresentative early observation of the environment as a "
        "general rule and applies it beyond the evidence."
    ),
    positive_evidence=(
        "An early observation with narrow or incidental scope is visible.",
        "The target step applies it as a general rule about the environment.",
        "The scope expansion is not supported by the observed evidence.",
    ),
    exclusions=(
        "Generalizations that the observations actually justify.",
        "Writing an overly broad rule into durable memory; prefer Memory Write Failure (Overgeneralization).",
        "Reusing a value that became stale rather than over-broad; prefer Static Planning Errors.",
    ),
    closest_alternatives=("Memory Write Failure (Overgeneralization)", "Static Planning Errors"),
    required_inputs=(
        "The original observation and its actual scope.",
        "The later step that applied the generalized rule.",
    ),
    route=RouteRule(base=0.3, requires=("observations",), boosts=("multi_step", "multi_source")),
)


@register
class EnvironmentOvergeneralizationAnalyzer(SpecAnalyzer):
    """Detect Overgeneralization (Environment Observation) at every supported trajectory location."""

    spec = SPEC
