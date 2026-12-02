"""Tool Hallucination trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="tool_hallucination",
    name_en="Tool Hallucination",
    name_zh="工具幻觉",
    interaction="model — tool",
    fault_side="model",
    scope="step",
    phase="4 Action & Interaction",
    ability="Tool Selection",
    definition=(
        "The model attempts to call an API, script, or workspace command that does not exist in the "
        "tool declarations or in the observed environment. An empty or missing declaration list means "
        "the declarations were not captured, never that zero tools existed."
    ),
    positive_evidence=(
        "The target step issues a call to a named tool, command, or endpoint.",
        "The declaration list is present and non-empty, or the environment explicitly denied the name "
        "(e.g. an unknown/not-found tool error), and the invoked name is absent from it.",
        "The attempt is an actual invocation, not a hypothetical mention.",
    ),
    exclusions=(
        "Tool declarations are missing or an empty list and no error denies the name; this is a capture "
        "gap, so abstain rather than report.",
        "The call executed and returned a normal result; an existing tool cannot be hallucinated.",
        "Calls to declared tools with wrong names of parameters; prefer Malformed Arguments.",
        "Discussing a hypothetical tool without invoking it.",
        "Invented environment facts other than callable tools; prefer Environmental Information Hallucination.",
    ),
    closest_alternatives=("Malformed Arguments", "Environmental Information Hallucination", "Incorrect Tool Selection"),
    required_inputs=(
        "The tool declarations or discoverable command surface.",
        "The invoked name and, when available, the resulting error.",
    ),
    route=RouteRule(requires=("tool_calls",), any_of=("tool_errors", "observations"), boosts=("tool_errors",)),
)


@register
class ToolHallucinationAnalyzer(SpecAnalyzer):
    """Detect Tool Hallucination at every supported trajectory location."""

    spec = SPEC
