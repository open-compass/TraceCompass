"""Stale State Delivery trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="stale_state_delivery",
    name_en="Stale State Delivery",
    name_zh="过时状态返回",
    interaction="env (external) — model",
    fault_side="env",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Environment Understanding",
    definition=(
        "An external service returns an apparently healthy response while silently serving stale or "
        "cached data, with no staleness indicator the agent could have used."
    ),
    positive_evidence=(
        "A successful external response is visible together with evidence that its data was outdated.",
        "The response carries no staleness, cache, or version signal available to the agent.",
        "The agent had no reasonable way to detect the staleness at that time.",
    ),
    exclusions=(
        "Responses whose staleness was signalled and that the model ignored; prefer Tool Feedback Neglect.",
        "The model reusing its own earlier observation; prefer Static Planning Errors.",
        "Outdated content in the model's own durable memory; prefer Memory Write Failure (State Staleness).",
    ),
    closest_alternatives=("Static Planning Errors", "Memory Write Failure (State Staleness)", "Tool Feedback Neglect"),
    required_inputs=(
        "The external response and evidence that its data was outdated.",
        "Evidence that no staleness indicator was delivered to the agent.",
    ),
    route=RouteRule(base=0.3, requires=("observations",), any_of=("retrieval", "tool_calls"), boosts=("task_failed", "multi_source")),
)


@register
class StaleStateDeliveryAnalyzer(SpecAnalyzer):
    """Detect Stale State Delivery at every supported trajectory location."""

    spec = SPEC
