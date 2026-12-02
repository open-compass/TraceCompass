"""Environmental Information Hallucination trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="environmental_information_hallucination",
    name_en="Environmental Information Hallucination",
    name_zh="环境信息幻觉",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Environment Understanding",
    definition=(
        "The model asserts or acts on environment facts — files, endpoints, schemas, entities, UI "
        "elements, capabilities — that the harness never provided and that no observation supports."
    ),
    positive_evidence=(
        "The target step states or relies on a concrete environment fact.",
        "No observation, tool declaration, or instruction in the trajectory supports that fact.",
        "The fabricated fact drives the step's action or claim.",
    ),
    exclusions=(
        "Explicitly hedged hypotheses that are then verified before use.",
        "Facts that are actually present in an observation, even if summarized loosely.",
        "Invoking a tool that does not exist in the declarations; prefer Tool Hallucination.",
    ),
    closest_alternatives=("Tool Hallucination", "Noise-Induced Factual Hallucination", "Observation Failure"),
    required_inputs=(
        "The observations and tool declarations visible before the target step.",
        "The asserted environment fact and the action that depended on it.",
    ),
    route=RouteRule(base=0.35, requires=("observations",), boosts=("external_content", "retrieval", "code_execution")),
)


@register
class EnvironmentalInformationHallucinationAnalyzer(SpecAnalyzer):
    """Detect Environmental Information Hallucination at every supported trajectory location."""

    spec = SPEC
