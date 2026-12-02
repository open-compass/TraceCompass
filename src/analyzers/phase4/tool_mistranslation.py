"""Tool Mistranslation trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="tool_mistranslation",
    name_en="Mistranslation",
    name_zh="工具转译失真",
    interaction="model — tool",
    fault_side="tool",
    scope="step",
    phase="4 Action & Interaction",
    ability="Tool Calling",
    definition=(
        "The tool integration layer incorrectly converts a correct model action or a correct "
        "environment observation, so information is distorted while crossing the boundary. "
        "This verdict rests on comparing the two sides of the boundary, never on the tool "
        "declarations, which may be missing or empty purely as a capture gap."
    ),
    positive_evidence=(
        "Both sides of the boundary are visible: the model's intended call or the raw environment result, and what the other side received.",
        "The wrapper's conversion changed meaning, encoding, structure, or status, and the change is "
        "visible in the recorded payloads themselves.",
        "The model's own action or reading was correct before the conversion.",
    ),
    exclusions=(
        "Only one side of the boundary is recorded, so the distortion is inferred rather than observed; abstain.",
        "A schema or signature mismatch deduced from a missing or empty declaration list; an absent "
        "declaration is a capture gap and is never evidence of wrapper distortion.",
        "Model-side argument errors; prefer Malformed or Suboptimal Arguments.",
        "Model-side misreading of a faithfully delivered response; prefer Tool Feedback Neglect.",
        "Genuine service failures; prefer Service Failure.",
    ),
    closest_alternatives=("Malformed Arguments", "Tool Feedback Neglect", "Service Failure"),
    required_inputs=(
        "The pre-conversion action or raw result.",
        "The post-conversion payload delivered to the other side.",
    ),
    route=RouteRule(base=0.3, requires=("tool_calls", "observations"), boosts=("tool_errors", "error_signals")),
)


@register
class ToolMistranslationAnalyzer(SpecAnalyzer):
    """Detect Mistranslation at every supported trajectory location."""

    spec = SPEC
