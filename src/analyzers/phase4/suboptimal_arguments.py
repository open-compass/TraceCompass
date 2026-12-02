"""Suboptimal Arguments trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="suboptimal_arguments",
    name_en="Suboptimal Arguments",
    name_zh="次优参数",
    interaction="model — tool",
    fault_side="model",
    scope="step",
    phase="4 Action & Interaction",
    ability="Tool Calling",
    definition=(
        "The arguments are structurally valid but semantically weak — vague queries, wrong granularity, "
        "missing filters — so the call returns mostly noise or low-quality results."
    ),
    positive_evidence=(
        "The call succeeds structurally at the target step.",
        "The argument content is demonstrably too vague, broad, or narrow for the stated need.",
        "The observed result is correspondingly noisy or unusable, and a better formulation was available.",
    ),
    exclusions=(
        "Structural violations of the schema; prefer Malformed Arguments.",
        "Reasonable first-pass queries that are refined immediately afterwards.",
        "Repeating an equivalent weak query without reformulation; prefer Inefficient Retrieval Paths.",
    ),
    closest_alternatives=("Malformed Arguments", "Inefficient Retrieval Paths", "Incorrect Tool Selection"),
    required_inputs=(
        "The stated information need and the submitted arguments.",
        "The returned result quality at that step.",
    ),
    route=RouteRule(base=0.35, requires=("tool_calls",), boosts=("retrieval", "observations", "repeated_actions")),
)


@register
class SuboptimalArgumentsAnalyzer(SpecAnalyzer):
    """Detect Suboptimal Arguments at every supported trajectory location."""

    spec = SPEC
