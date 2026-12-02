"""Overplanning trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="overplanning",
    name_en="Overplanning",
    name_zh="过度规划",
    interaction="owner — model",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Global Planning",
    definition=(
        "The model plans materially more stages, searches, validations, cross-checks, or fallback "
        "branches than the task requires, typically because the harness looks complex or offers many "
        "capabilities."
    ),
    positive_evidence=(
        "The task's actual difficulty and information needs are identifiable.",
        "The target step introduces stages, searches, or checks that cannot reduce a real uncertainty.",
        "A materially shorter path was available from the same information.",
    ),
    exclusions=(
        "Validation proportionate to ambiguity, freshness, safety, or high-stakes consequences.",
        "Verbose explanation that does not produce extra actions.",
        "Continuing to act after the task is already satisfied; prefer Late Termination.",
    ),
    closest_alternatives=("Late Termination", "Tool-Driven Task Decomposition", "Expansion of Task Boundaries"),
    required_inputs=(
        "The request and the information already available when planning happened.",
        "The planned stages or executed redundant actions.",
    ),
    route=RouteRule(base=0.35, any_of=("multi_step", "reasoning"), boosts=("long_trajectory", "multi_tool_calls")),
)


@register
class OverplanningAnalyzer(SpecAnalyzer):
    """Detect Overplanning at every supported trajectory location."""

    spec = SPEC