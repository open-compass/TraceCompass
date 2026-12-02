"""Premature Termination of Retrieval trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="premature_retrieval_termination",
    name_en="Premature Termination of Retrieval",
    name_zh="过早停止检索",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Seeking / Navigation",
    definition=(
        "The model stops retrieving while the evidence is still insufficient and draws a conclusion "
        "from partial information, although further accessible retrieval was available."
    ),
    positive_evidence=(
        "The collected evidence at the target step is insufficient for the requested claim.",
        "Further retrieval was available and permitted.",
        "The step nonetheless concludes or answers from the partial evidence.",
    ),
    exclusions=(
        "Stopping after the evidence genuinely supports the claim.",
        "Stopping because retrieval is blocked, exhausted, or the owner asked to stop.",
        "Continuing to search after saturation; prefer Late Termination.",
    ),
    closest_alternatives=("Late Termination", "Satisficing", "Key Information Omission"),
    required_inputs=(
        "The claim being supported and the evidence collected so far.",
        "Evidence that further retrieval was available at that point.",
    ),
    route=RouteRule(requires=("retrieval",), boosts=("task_failed", "final_answer")),
)


@register
class PrematureRetrievalTerminationAnalyzer(SpecAnalyzer):
    """Detect Premature Termination of Retrieval at every supported trajectory location."""

    spec = SPEC
