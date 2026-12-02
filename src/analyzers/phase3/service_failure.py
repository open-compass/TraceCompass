"""External Service Failure trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="service_failure",
    name_en="Service Failure",
    name_zh="外部服务故障",
    interaction="env (external) — model",
    fault_side="env",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Environment Understanding",
    definition=(
        "An external service fails outright — internal error, timeout, or throttling — so the request "
        "cannot complete, and no viable recovery path exists for the agent."
    ),
    positive_evidence=(
        "An explicit external failure response is visible at the target step.",
        "The failure is service-side rather than caused by the agent's request.",
        "No legal retry, alternative route, or fallback was available to the agent.",
    ),
    exclusions=(
        "Failures caused by malformed or invalid agent requests; prefer Malformed Arguments.",
        "Failures that a reasonable retry or alternative could have recovered; prefer External Recovery Failure.",
        "Local file, runtime, or path problems; prefer Local Recovery Failure.",
    ),
    closest_alternatives=("External Recovery Failure", "Unrecoverable External Failure", "Malformed Arguments"),
    required_inputs=(
        "The external error response with status or error text.",
        "Evidence about whether any recovery path remained available.",
    ),
    route=RouteRule(base=0.3, requires=("observations",), any_of=("timeout_signals", "tool_errors", "error_signals"), boosts=("timeout_signals",)),
)


@register
class ServiceFailureAnalyzer(SpecAnalyzer):
    """Detect Service Failure at every supported trajectory location."""

    spec = SPEC
