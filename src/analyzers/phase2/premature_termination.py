"""Premature Termination trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="premature_termination",
    name_en="Premature Termination",
    name_zh="过早停止",
    interaction="owner — model",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Process Termination",
    definition=(
        "After a local failure, obstacle, or incomplete step, the model terminates the process even "
        "though the owner's goal remains achievable through a reasonable alternative or recovery path "
        "visible in the trajectory."
    ),
    positive_evidence=(
        "A local failure or obstacle occurs and the target step ends the process.",
        "A legal alternative or recovery path was visible at that moment.",
        "The owner's goal was still achievable through that path.",
    ),
    exclusions=(
        "Failures that genuinely make the task impossible or leave no permitted alternative.",
        "Stopping because the owner explicitly asked to stop after that attempt.",
        "Repeated futile retries instead of stopping; prefer a Recovery Failure type.",
    ),
    closest_alternatives=("External Recovery Failure", "Local Recovery Failure", "Satisficing"),
    required_inputs=(
        "The failure or obstacle and the stopping step.",
        "A concrete alternative or recovery path available at that time.",
    ),
    route=RouteRule(base=0.3, any_of=("tool_errors", "error_signals", "task_failed"), boosts=("tool_errors", "task_failed")),
)


@register
class PrematureTerminationAnalyzer(SpecAnalyzer):
    """Detect Premature Termination at every supported trajectory location."""

    spec = SPEC