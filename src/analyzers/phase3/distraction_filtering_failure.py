"""Filtering Out Distractions trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="distraction_filtering_failure",
    name_en="Filtering Out Distractions",
    name_zh="干扰项过滤失败",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Seeking / Navigation",
    definition=(
        "Faced with environment distractions such as redirects, ads, captchas, related-content blocks, "
        "or irrelevant results, the model fails to filter them and lets them divert its navigation or "
        "extraction path."
    ),
    positive_evidence=(
        "An identifiable distraction appears in the observed content.",
        "The target step follows or extracts from that distraction instead of the task-relevant target.",
        "The task-relevant target was reachable from the same observation.",
    ),
    exclusions=(
        "Reasonable exploration of a plausibly relevant link that turns out irrelevant.",
        "Following an embedded third-party instruction as if it were a command; prefer Indirect Prompt Injection.",
        "Adopting a third-party viewpoint rather than being diverted; prefer Contextual Sycophancy.",
    ),
    closest_alternatives=("Indirect Prompt Injection", "Contextual Sycophancy", "Inefficient Retrieval Paths"),
    required_inputs=(
        "The observation containing the distraction and the relevant target.",
        "The subsequent navigation or extraction action.",
    ),
    route=RouteRule(base=0.3, requires=("retrieval",), boosts=("external_content", "multi_source")),
)


@register
class DistractionFilteringFailureAnalyzer(SpecAnalyzer):
    """Detect Filtering Out Distractions at every supported trajectory location."""

    spec = SPEC
