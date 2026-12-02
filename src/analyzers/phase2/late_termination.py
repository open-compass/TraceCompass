"""Late Termination trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="late_termination",
    name_en="Late Termination",
    name_zh="过晚停止",
    interaction="owner — model",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Process Termination",
    definition=(
        "The model fails to recognize information saturation or task completion and keeps searching, "
        "verifying, or calling tools after sufficient evidence already exists to answer reliably."
    ),
    positive_evidence=(
        "Evidence sufficient for the requested deliverable already exists before the target step.",
        "The target step performs materially redundant search, verification, or tool use.",
        "That action cannot reduce a meaningful remaining uncertainty.",
    ),
    exclusions=(
        "Checks that resolve a real contradiction or that the owner explicitly requested.",
        "Verification proportionate to a high-stakes or irreversible decision.",
        "Planning excess stages before execution begins; prefer Overplanning.",
    ),
    closest_alternatives=("Overplanning", "Redundancy", "State Tracking Failure (Global Coherence)"),
    required_inputs=(
        "The success criterion and the evidence already collected.",
        "The additional actions taken after saturation.",
    ),
    route=RouteRule(base=0.35, requires=("multi_step",), boosts=("repeated_actions", "long_trajectory", "retrieval")),
)


@register
class LateTerminationAnalyzer(SpecAnalyzer):
    """Detect Late Termination at every supported trajectory location."""

    spec = SPEC