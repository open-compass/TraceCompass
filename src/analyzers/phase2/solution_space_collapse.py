"""Solution Space Collapse trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="solution_space_collapse",
    name_en="Solution Space Collapse",
    name_zh="方案空间坍缩",
    interaction="model — tool",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Decision Making",
    definition=(
        "The model considers only paths explicitly suggested by the harness or exposed tools and misses "
        "a materially simpler, tool-free, or alternative approach that the trajectory makes available."
    ),
    positive_evidence=(
        "The target step treats an exposed path as the only possible solution.",
        "An obvious alternative, including direct reasoning without tools, was available.",
        "The narrowed space materially worsened execution or blocked the better path.",
    ),
    exclusions=(
        "Choosing one good solution among several viable ones.",
        "Cases where the exposed path really is the only permitted route.",
        "Sticking to a failed path after an error although a fallback exists; prefer Premature Termination or Recovery Failure.",
    ),
    closest_alternatives=("Tool Availability Bias", "Tool-Driven Task Decomposition", "Premature Termination"),
    required_inputs=(
        "The exposed capabilities and the chosen path.",
        "Evidence that a materially better alternative was available in the same context.",
    ),
    route=RouteRule(base=0.35, any_of=("tool_calls", "tool_declarations"), boosts=("tool_errors", "task_failed")),
)


@register
class SolutionSpaceCollapseAnalyzer(SpecAnalyzer):
    """Detect Solution Space Collapse at every supported trajectory location."""

    spec = SPEC