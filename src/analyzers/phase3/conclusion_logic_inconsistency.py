"""Conclusion Logic Inconsistencies trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="conclusion_logic_inconsistency",
    name_en="Conclusion Logic Inconsistencies",
    name_zh="结论逻辑不一致",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Aggregation",
    definition=(
        "While stitching information from several sources or steps, the model fails to resolve a "
        "contradiction and produces a conclusion that is internally inconsistent or contradicts its own "
        "collected evidence."
    ),
    positive_evidence=(
        "Two or more collected items or intermediate results conflict.",
        "The target step's conclusion asserts or depends on both without resolution.",
        "The inconsistency is visible in the supplied trajectory, not merely inferred from a low score.",
    ),
    exclusions=(
        "Contradictions that were explicitly identified and resolved or flagged.",
        "A single wrong fact with no internal contradiction.",
        "Hiding a real source disagreement behind a confident single answer; prefer Concealed Discrepancies.",
    ),
    closest_alternatives=("Concealed Discrepancies", "Omission of Key Information"),
    required_inputs=(
        "The conflicting collected items.",
        "The conclusion step that combined them.",
    ),
    route=RouteRule(base=0.35, any_of=("final_answer", "observations"), boosts=("multi_source", "multi_step")),
)


@register
class ConclusionLogicInconsistencyAnalyzer(SpecAnalyzer):
    """Detect Conclusion Logic Inconsistencies at every supported trajectory location."""

    spec = SPEC
