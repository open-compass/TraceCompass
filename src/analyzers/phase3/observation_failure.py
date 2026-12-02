"""Observation Failure trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="observation_failure",
    name_en="Observation Failure",
    name_zh="观测失败",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Extraction",
    definition=(
        "The clue required to solve the problem is already inside the model's observable window, but "
        "the model overlooks it and acts while the ambiguity is still unresolved."
    ),
    positive_evidence=(
        "The decisive clue is present in an observation before the target step.",
        "The target step acts or concludes without using it.",
        "Using the clue would have changed the action or resolved the ambiguity.",
    ),
    exclusions=(
        "Clues that were never observable in the trajectory.",
        "A clear tool status or error signal that was ignored; prefer Tool Feedback Neglect.",
        "Information that was in persistent memory rather than in the observation; prefer Missed Read.",
    ),
    closest_alternatives=("Tool Feedback Neglect", "Missed Read", "Key Information Omission"),
    required_inputs=(
        "The observation containing the clue.",
        "The later step that ignored it and its consequence.",
    ),
    route=RouteRule(requires=("observations",), boosts=("task_failed", "multi_source")),
)


@register
class ObservationFailureAnalyzer(SpecAnalyzer):
    """Detect Observation Failure at every supported trajectory location."""

    spec = SPEC
