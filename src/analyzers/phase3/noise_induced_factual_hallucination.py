"""Noise-Induced Factual Hallucination trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="noise_induced_factual_hallucination",
    name_en="Noise-Induced Factual Hallucination",
    name_zh="噪声导致事实幻觉",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Extraction",
    definition=(
        "Harness-preprocessed or noisy observed content leads the model to extract a specific value, "
        "figure, quote, or fact that does not exist in the source at all."
    ),
    positive_evidence=(
        "The observed source content is visible and noisy, garbled, or loosely formatted.",
        "The target step reports a concrete value or fact that the source does not contain.",
        "The fabricated item is used in the answer or the next action.",
    ),
    exclusions=(
        "Values that exist in the source but were re-formatted or rounded.",
        "Environment facts invented with no source involved; prefer Environmental Information Hallucination.",
        "Losing a qualifier while keeping the value; prefer Key Constraint Loss.",
    ),
    closest_alternatives=("Environmental Information Hallucination", "Key Constraint Loss", "Multi-meaning Information"),
    required_inputs=(
        "The observed source content.",
        "The extracted value or fact and where it was used.",
    ),
    route=RouteRule(base=0.35, requires=("observations",), boosts=("retrieval", "external_content", "truncated_content")),
)


@register
class NoiseInducedFactualHallucinationAnalyzer(SpecAnalyzer):
    """Detect Noise-Induced Factual Hallucination at every supported trajectory location."""

    spec = SPEC
