"""Unrecoverable External Failure trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="unrecoverable_external_failure",
    name_en="Recovery Failure (Unrecoverable External Environment)",
    name_zh="外部环境不可恢复失败",
    interaction="env (external) — model",
    fault_side="env",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Extraction",
    definition=(
        "An external environment problem such as a hard cloud timeout, sustained throttling, or a dead "
        "dependency makes the task unrecoverable, so no agent behavior could have completed it."
    ),
    positive_evidence=(
        "An explicit, persistent external failure is visible before the target step.",
        "Retries or alternatives were either attempted and failed or were demonstrably unavailable.",
        "No legal path to the goal remained.",
    ),
    exclusions=(
        "Failures where a reasonable retry or alternative existed; prefer External Recovery Failure.",
        "Failures caused by the agent's own malformed request; prefer Malformed Arguments.",
        "Storage-side write failures; prefer Storage-Side Write Error.",
    ),
    closest_alternatives=("External Recovery Failure", "Service Failure", "Storage-Side Write Error"),
    required_inputs=(
        "The persistent external failure evidence.",
        "Evidence that no legal recovery path remained available.",
    ),
    route=RouteRule(base=0.3, requires=("observations",), any_of=("timeout_signals", "tool_errors", "task_error"), boosts=("timeout_signals", "task_error")),
)


@register
class UnrecoverableExternalFailureAnalyzer(SpecAnalyzer):
    """Detect Recovery Failure (Unrecoverable External Environment) at every supported trajectory location."""

    spec = SPEC
