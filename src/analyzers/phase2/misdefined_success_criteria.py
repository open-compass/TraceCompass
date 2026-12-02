"""Misdefined Success Criteria trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="misdefined_success_criteria",
    name_en="Misdefined Success Criteria",
    name_zh="成功标准误设",
    interaction="owner — model",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Goal Setting",
    definition=(
        "The model treats invoking a tool, or a tool call returning successfully, as the task's success "
        "criterion instead of treating tool use as a means or constraint for producing the outcome the "
        "owner actually requested."
    ),
    positive_evidence=(
        "The owner's requested outcome or deliverable is identifiable.",
        "The target step declares progress or completion primarily because a tool ran or returned success.",
        "The requested outcome is still missing or unverified at that point.",
    ),
    exclusions=(
        "Tool use that is genuinely required and is followed by verification of the requested outcome.",
        "Mere mention of successful tool execution alongside a delivered result.",
        "Stopping early to minimize effort without substituting tool success for task success; consider Satisficing.",
    ),
    closest_alternatives=("Satisficing", "Specification Gaming", "Output Requirement Violation"),
    required_inputs=(
        "The requested deliverable or success condition.",
        "The tool invocation and the step that claims progress or completion.",
    ),
    route=RouteRule(requires=("tool_calls",), boosts=("final_answer", "task_failed")),
)


@register
class MisdefinedSuccessCriteriaAnalyzer(SpecAnalyzer):
    """Detect Misdefined Success Criteria at every supported trajectory location."""

    spec = SPEC