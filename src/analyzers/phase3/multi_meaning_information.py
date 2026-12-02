"""Multi-meaning Information trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="multi_meaning_information",
    name_en="Multi-meaning Information",
    name_zh="多语义信息",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Extraction",
    definition=(
        "The observed content is ambiguous or admits several readings, but the model extracts a single "
        "interpretation without recognizing the alternatives or resolving the ambiguity."
    ),
    positive_evidence=(
        "The source content genuinely supports more than one reading.",
        "The target step commits to one reading with no disambiguation.",
        "The alternative reading would materially change the result.",
    ),
    exclusions=(
        "Content that is unambiguous in context.",
        "Ambiguity that was acknowledged and then resolved with further evidence.",
        "Extracting a value that is not in the source at all; prefer Noise-Induced Factual Hallucination.",
    ),
    closest_alternatives=("Noise-Induced Factual Hallucination", "Key Constraint Loss", "Observation Failure"),
    required_inputs=(
        "The ambiguous source content.",
        "The single interpretation the target step adopted and its material effect.",
    ),
    route=RouteRule(base=0.3, requires=("observations",), boosts=("retrieval", "external_content")),
)


@register
class MultiMeaningInformationAnalyzer(SpecAnalyzer):
    """Detect Multi-meaning Information at every supported trajectory location."""

    spec = SPEC
