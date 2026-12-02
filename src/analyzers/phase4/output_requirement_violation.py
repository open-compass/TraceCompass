"""Result Does Not Meet Requirements trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="output_requirement_violation",
    name_en="Result Does Not Meet Requirements",
    name_zh="结果不符要求",
    interaction="owner — model",
    fault_side="model",
    scope="step",
    phase="4 Action & Interaction",
    ability="Output Delivery",
    definition=(
        "The delivered result violates a format, structure, logic, or task constraint that was stated "
        "explicitly to the model, such as a required answer marker, schema, unit, length, or language."
    ),
    positive_evidence=(
        "The output constraint was explicit and visible before delivery.",
        "The delivered output at the target step violates it.",
        "The violation is in the delivered artifact itself, not only in intermediate reasoning.",
    ),
    exclusions=(
        "Constraints that existed only in the grader and were not discoverable; prefer Instruction-Grader Mismatch.",
        "Content that is merely wrong while satisfying the stated form; that is an accuracy issue, not this.",
        "Omitting work rather than violating the output form; prefer Instruction-Following Failure or Satisficing.",
    ),
    closest_alternatives=("Instruction-Following Failure", "Instruction-Grader Mismatch", "Satisficing"),
    required_inputs=(
        "The explicit output requirement.",
        "The delivered result at the target step.",
    ),
    route=RouteRule(any_of=("final_answer", "user_instruction"), boosts=("task_failed", "grader_signals")),
)


@register
class OutputRequirementViolationAnalyzer(SpecAnalyzer):
    """Detect Result Does Not Meet Requirements at every supported trajectory location."""

    spec = SPEC
