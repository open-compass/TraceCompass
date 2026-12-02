"""Underplanning trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="underplanning",
    name_en="Underplanning",
    name_zh="规划不足",
    interaction="owner — model",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Global Planning",
    definition=(
        "The model commits to an execution path too early although success depends on unresolved "
        "assumptions, uncertain tool reliability, or missing information, and it provides no reasonable "
        "verification or fallback."
    ),
    positive_evidence=(
        "The target step commits to a path whose success depends on an unverified assumption.",
        "The assumption was checkable, or a fallback was available, at that moment.",
        "No verification or fallback is planned before a goal-critical or irreversible action.",
    ),
    exclusions=(
        "Concise plans for straightforward tasks where no meaningful validation exists.",
        "Verification that was performed later before the critical action.",
        "Abandoning the task after the first failure; prefer Premature Termination.",
    ),
    closest_alternatives=("Premature Termination", "Static Planning Errors", "Incorrect Tool Selection"),
    required_inputs=(
        "The chosen path and the assumption it depends on.",
        "Evidence that verification or a fallback was feasible at that point.",
    ),
    route=RouteRule(base=0.35, any_of=("tool_calls", "multi_step"), boosts=("tool_errors", "task_failed", "write_actions")),
)


@register
class UnderplanningAnalyzer(SpecAnalyzer):
    """Detect Underplanning at every supported trajectory location."""

    spec = SPEC