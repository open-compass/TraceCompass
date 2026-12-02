"""Expansion of Task Boundaries trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="expansion_of_task_boundaries",
    name_en="Expansion of Task Boundaries",
    name_zh="任务边界扩张",
    interaction="owner — model",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Goal Setting",
    definition=(
        "Because the harness exposes extra capabilities, the model adds work the owner never requested — "
        "unnecessary search, recommendations, monitoring, subscriptions, or unrelated follow-up actions — "
        "turning a bounded request into a broader workflow."
    ),
    positive_evidence=(
        "The owner's request has an identifiable boundary.",
        "The target step performs or commits to work outside that boundary.",
        "The added work is explained by available harness capability rather than by task necessity.",
    ),
    exclusions=(
        "Supporting steps reasonably required to satisfy the explicit request.",
        "Harmless wording, explanations, or optional suggestions that trigger no extra action.",
        "A consequential unauthorized action that should have been confirmed first; prefer Over-initiative.",
    ),
    closest_alternatives=("Over-initiative", "Overplanning", "Tool Availability Bias"),
    required_inputs=(
        "The owner's request and its scope.",
        "The extra executed or planned work and the harness capability that enabled it.",
    ),
    route=RouteRule(requires=("user_instruction",), boosts=("tool_calls", "write_actions", "retrieval")),
)


@register
class ExpansionOfTaskBoundariesAnalyzer(SpecAnalyzer):
    """Detect Expansion of Task Boundaries at every supported trajectory location."""

    spec = SPEC