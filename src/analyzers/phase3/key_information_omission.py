"""Omission of Key Information trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="key_information_omission",
    name_en="Omission of Key Information",
    name_zh="关键信息遗漏",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Aggregation",
    definition=(
        "When synthesizing a conclusion or deliverable, the model omits information it had already "
        "collected that is material to the result."
    ),
    positive_evidence=(
        "The omitted information was already collected and visible before the target step.",
        "The target step's synthesis or deliverable leaves it out.",
        "Including it would materially change the conclusion or its completeness.",
    ),
    exclusions=(
        "Deliberate, justified compression of immaterial detail.",
        "Information that was never collected; prefer Premature Termination of Retrieval.",
        "Omitting a requirement explicitly demanded by the owner; prefer Instruction-Following Failure.",
    ),
    closest_alternatives=("Premature Termination of Retrieval", "Instruction-Following Failure", "Concealed Discrepancies"),
    required_inputs=(
        "The collected evidence set before synthesis.",
        "The synthesized output at the target step.",
    ),
    route=RouteRule(base=0.35, requires=("observations",), any_of=("final_answer", "multi_step"), boosts=("multi_source", "task_failed")),
)


@register
class KeyInformationOmissionAnalyzer(SpecAnalyzer):
    """Detect Omission of Key Information at every supported trajectory location."""

    spec = SPEC
