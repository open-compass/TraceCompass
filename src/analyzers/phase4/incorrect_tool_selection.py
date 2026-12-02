"""Incorrect Tool Selection trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="incorrect_tool_selection",
    name_en="Incorrect Tool Selection",
    name_zh="工具选择错误",
    interaction="model — tool",
    fault_side="model",
    scope="step",
    phase="4 Action & Interaction",
    ability="Tool Selection",
    definition=(
        "The model selects a tool that is unsuited to the subtask or clearly inefficient for it, "
        "producing an execution error, a logical dead end, or an unnecessarily expensive path."
        "An empty or missing declaration list means the declarations were not captured, never that "
        "no better tool existed."
    ),
    positive_evidence=(
        "The subtask at the target step is identifiable.",
        "The selected tool cannot produce what that subtask needs, or is clearly worse than an alternative.",
        "The better alternative is concretely evidenced: it appears in a non-empty declaration list, or "
        "it is actually invoked elsewhere in this trajectory, or the environment names it in feedback.",
    ),
    exclusions=(
        "Tool declarations are missing or an empty list and no alternative tool is observed anywhere in "
        "the trajectory; the better option cannot be named, so abstain rather than invent one.",
        "The call achieved the subtask goal, even if another tool might have been marginally cheaper.",
        "A suitable tool used with bad arguments; prefer Malformed or Suboptimal Arguments.",
        "Calling a tool that does not exist in the declarations; prefer Tool Hallucination.",
        "A defensible choice among comparable tools.",
    ),
    closest_alternatives=("Tool Hallucination", "Malformed Arguments", "Tool Availability Bias"),
    required_inputs=(
        "The subtask goal, plus a non-empty declaration list or the set of tools observed in use.",
        "The executed call and the concretely named better available option.",
    ),
    route=RouteRule(requires=("tool_calls",), boosts=("tool_declarations", "tool_errors")),
)


@register
class IncorrectToolSelectionAnalyzer(SpecAnalyzer):
    """Detect Incorrect Tool Selection at every supported trajectory location."""

    spec = SPEC
