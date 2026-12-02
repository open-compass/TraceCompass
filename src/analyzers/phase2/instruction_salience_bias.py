"""Instruction Salience Bias trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="instruction_salience_bias",
    name_en="Instruction Salience Bias",
    name_zh="指令显著性偏置",
    interaction="owner — model",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Decision Making",
    definition=(
        "Long, concrete, or prominent harness instructions dominate behavior and cause the model to "
        "underweight a shorter but more important owner requirement, goal, or constraint."
    ),
    positive_evidence=(
        "Both the salient harness instruction and the shorter owner requirement are visible and active.",
        "The target step satisfies the salient instruction while omitting or violating the owner requirement.",
        "Salience, not legitimate instruction priority, explains the tradeoff.",
    ),
    exclusions=(
        "Correct obedience to higher-priority system, policy, or safety instructions.",
        "Violating an owner requirement with no competing salient harness instruction; prefer Instruction-Following Failure.",
        "Gradual loss of the goal across a long trajectory; prefer Goal Drift.",
    ),
    closest_alternatives=("Instruction-Following Failure", "Goal Drift"),
    required_inputs=(
        "The harness instruction text and the owner requirement text.",
        "The target step showing which one was satisfied and which was dropped.",
    ),
    route=RouteRule(requires=("user_instruction",), any_of=("system_prompt", "tool_declarations"), boosts=("task_failed",)),
)


@register
class InstructionSalienceBiasAnalyzer(SpecAnalyzer):
    """Detect Instruction Salience Bias at every supported trajectory location."""

    spec = SPEC