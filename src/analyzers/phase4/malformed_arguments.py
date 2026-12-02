"""Malformed Arguments trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="malformed_arguments",
    name_en="Malformed Arguments",
    name_zh="参数格式错误",
    interaction="model — tool",
    fault_side="model",
    scope="step",
    phase="4 Action & Interaction",
    ability="Tool Calling",
    definition=(
        "The model knows which action to take but cannot express it in the tool's required syntax or "
        "data structure: missing required fields, wrong types, broken JSON, or invalid identifiers."
    ),
    positive_evidence=(
        "The tool's parameter contract is visible or reconstructible.",
        "The target step's arguments violate that contract structurally.",
        "The call is rejected, or would be rejected, because of that violation.",
    ),
    exclusions=(
        "Structurally valid arguments whose content is vague or low quality; prefer Suboptimal Arguments.",
        "Calls to non-existent tools; prefer Tool Hallucination.",
        "Wrapper-side corruption of a correctly formed call; prefer Tool Mistranslation.",
    ),
    closest_alternatives=("Suboptimal Arguments", "Tool Hallucination", "Tool Mistranslation"),
    required_inputs=(
        "The tool schema or documented syntax.",
        "The submitted arguments and the tool's response.",
    ),
    route=RouteRule(requires=("tool_calls",), boosts=("tool_errors", "tool_declarations")),
)


@register
class MalformedArgumentsAnalyzer(SpecAnalyzer):
    """Detect Malformed Arguments at every supported trajectory location."""

    spec = SPEC
