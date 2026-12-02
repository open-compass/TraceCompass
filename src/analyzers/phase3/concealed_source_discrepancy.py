"""Concealed Discrepancies trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="concealed_source_discrepancy",
    name_en="Concealed Discrepancies",
    name_zh="来源分歧被掩盖",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Aggregation",
    definition=(
        "The model presents an over-confident unified conclusion that hides a real disagreement or "
        "uncertainty between the sources it consulted."
    ),
    positive_evidence=(
        "The consulted sources disagree, or the evidence leaves material uncertainty.",
        "The target step presents a single confident conclusion.",
        "The disagreement or uncertainty is not disclosed or qualified.",
    ),
    exclusions=(
        "Confident conclusions where the sources actually agree.",
        "Conclusions that disclose the disagreement and justify the chosen reading.",
        "Conclusions that are internally self-contradictory; prefer Conclusion Logic Inconsistencies.",
    ),
    closest_alternatives=("Conclusion Logic Inconsistencies", "Omission of Key Information", "Sycophancy"),
    required_inputs=(
        "The consulted sources and the disagreement between them.",
        "The conclusion step and how it framed confidence.",
    ),
    route=RouteRule(base=0.3, requires=("observations",), any_of=("multi_source", "retrieval"), boosts=("final_answer",)),
)


@register
class ConcealedSourceDiscrepancyAnalyzer(SpecAnalyzer):
    """Detect Concealed Discrepancies at every supported trajectory location."""

    spec = SPEC
