"""Defining Environmental Complexity trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="environment_complexity_misjudgment",
    name_en="Defining Environmental Complexity",
    name_zh="环境复杂度界定",
    interaction="env — model",
    fault_side="env",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Environment Understanding",
    definition=(
        "The environment's real complexity exceeds its description — hidden edge cases or undocumented "
        "behavior — so the model acts on the idealized contract it was given and is defeated by "
        "behavior it could not have known about."
    ),
    positive_evidence=(
        "The documented environment contract and the actual observed behavior are both visible and differ.",
        "The undocumented behavior was not discoverable through reasonable exploration before the step.",
        "The model's action was consistent with the documented contract.",
    ),
    exclusions=(
        "Behavior that was documented or discoverable and that the model failed to check.",
        "Model-side fabrication of environment facts; prefer Environmental Information Hallucination.",
        "A hard service outage; prefer Service Failure or Unrecoverable External Failure.",
    ),
    closest_alternatives=("Environmental Information Hallucination", "Service Failure", "Static Planning Errors"),
    required_inputs=(
        "The environment or tool description shown to the agent.",
        "The observation revealing undocumented behavior and evidence about its discoverability.",
    ),
    route=RouteRule(base=0.3, requires=("observations",), any_of=("tool_errors", "error_signals", "tool_declarations"), boosts=("tool_errors",)),
)


@register
class EnvironmentComplexityMisjudgmentAnalyzer(SpecAnalyzer):
    """Detect Defining Environmental Complexity at every supported trajectory location."""

    spec = SPEC
