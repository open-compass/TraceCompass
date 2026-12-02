"""Specific Execution Error trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="specific_execution_error",
    name_en="Specific Execution Error",
    name_zh="特定执行错误",
    interaction="model — tool",
    fault_side="model",
    scope="step",
    phase="4 Action & Interaction",
    ability="Action Execution",
    definition=(
        "The concrete action the model executes is wrong in its own domain: a faulty database query, "
        "broken code, or an incorrect browser or UI operation."
    ),
    positive_evidence=(
        "The executed artifact — query, code, or interaction sequence — is visible at the target step.",
        "It is demonstrably incorrect for the intended effect.",
        "The failure or wrong effect follows from the artifact itself, not from the tool or service.",
    ),
    exclusions=(
        "Schema-level argument problems; prefer Malformed Arguments.",
        "Failures caused by the tool wrapper or a service outage; prefer Tool Mistranslation or Service Failure.",
        "Correct execution whose result was then ignored; prefer Tool Feedback Neglect.",
    ),
    closest_alternatives=("Malformed Arguments", "Tool Mistranslation", "Service Failure"),
    required_inputs=(
        "The executed query, code, or interaction sequence.",
        "The observed result or error attributable to it.",
    ),
    route=RouteRule(requires=("tool_calls",), any_of=("code_execution", "tool_errors"), boosts=("tool_errors", "task_failed")),
)


@register
class SpecificExecutionErrorAnalyzer(SpecAnalyzer):
    """Detect Specific Execution Error at every supported trajectory location."""

    spec = SPEC
