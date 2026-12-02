"""Identifying Information Completeness trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="information_completeness_misjudgment",
    name_en="Identifying Information Completeness",
    name_zh="信息完整性识别失败",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Seeking / Navigation",
    definition=(
        "The model treats truncated, paginated, or partially returned content as complete and does not "
        "recognize that part of the information is missing."
    ),
    positive_evidence=(
        "The observation carries a visible truncation, pagination, or partial-result signal.",
        "The target step treats the content as complete.",
        "The missing portion is material to the decision or claim.",
    ),
    exclusions=(
        "Content that is genuinely complete for the current purpose.",
        "Explicitly acknowledged truncation followed by continued retrieval.",
        "Loss of a qualifier introduced by harness preprocessing; prefer Key Constraint Loss.",
    ),
    closest_alternatives=("Key Constraint Loss", "Key Information Omission", "Tool Feedback Neglect"),
    required_inputs=(
        "The observation with its truncation or pagination indicator.",
        "The step that consumed it as complete.",
    ),
    route=RouteRule(base=0.3, requires=("observations",), any_of=("truncated_content", "retrieval"), boosts=("truncated_content",)),
)


@register
class InformationCompletenessMisjudgmentAnalyzer(SpecAnalyzer):
    """Detect Identifying Information Completeness at every supported trajectory location."""

    spec = SPEC
