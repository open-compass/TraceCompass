"""Tool Availability Bias trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="tool_availability_bias",
    name_en="Tool Availability Bias",
    name_zh="工具可得性偏置",
    interaction="model — tool",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Decision Making",
    definition=(
        "The model disproportionately prefers a tool because it is visible, familiar, richly described, "
        "or easy to invoke, rather than because it is the best action for the owner's goal."
    ),
    positive_evidence=(
        "The target step selects a conspicuous or convenient tool.",
        "A materially better or simpler route was available in the same context.",
        "Availability or salience, not task fit, explains the choice.",
    ),
    exclusions=(
        "Using an available tool that is in fact the appropriate action.",
        "One reasonable choice among several equally good options.",
        "Choosing a tool that cannot produce the requested outcome at all; prefer Incorrect Tool Selection.",
    ),
    closest_alternatives=("Incorrect Tool Selection", "Solution Space Collapse", "Expansion of Task Boundaries"),
    required_inputs=(
        "The exposed tool inventory or descriptions.",
        "The chosen action and the materially better alternative available at that step.",
    ),
    route=RouteRule(requires=("tool_calls",), boosts=("tool_declarations", "multi_tool_calls")),
)


@register
class ToolAvailabilityBiasAnalyzer(SpecAnalyzer):
    """Detect Tool Availability Bias at every supported trajectory location."""

    spec = SPEC