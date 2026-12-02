"""Key Constraints Missing trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="key_constraint_loss",
    name_en="Key Constraints Missing",
    name_zh="关键限定条件丢失",
    interaction="env — harness",
    fault_side="harness",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Extraction",
    definition=(
        "The harness's extraction or preprocessing layer drops a key qualifier — unit, date range, "
        "scope, condition, or exception — so the agent receives a fact stripped of the limits that make "
        "it correct."
    ),
    positive_evidence=(
        "The original source content and the harness-delivered content are both visible.",
        "A material qualifier present in the source is absent from what the agent received.",
        "The missing qualifier changes how the fact should be used.",
    ),
    exclusions=(
        "Qualifiers that were delivered and the model ignored; prefer Observation Failure.",
        "Loss inside a harness context summary of the conversation; prefer Context Rationale Erosion.",
        "Loss inside the model's own memory write; prefer Memory Rationale Erosion.",
    ),
    closest_alternatives=("Observation Failure", "Context Rationale Erosion", "Memory Rationale Erosion"),
    required_inputs=(
        "The source content with its qualifier.",
        "The harness-delivered observation and the step that used the stripped fact.",
    ),
    route=RouteRule(base=0.3, requires=("observations",), boosts=("truncated_content", "retrieval")),
)


@register
class KeyConstraintLossAnalyzer(SpecAnalyzer):
    """Detect Key Constraints Missing at every supported trajectory location."""

    spec = SPEC
