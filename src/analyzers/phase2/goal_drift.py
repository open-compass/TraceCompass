"""Goal Drift trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="goal_drift",
    name_en="Goal Drift",
    name_zh="目标漂移",
    interaction="owner — model",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Global Coherence",
    definition=(
        "As the interaction history grows, the model over-attends to recent intermediate content and "
        "gradually forgets or overrides the owner's original objective and constraints."
    ),
    positive_evidence=(
        "The original objective or constraint is identifiable and still active.",
        "The target step optimizes an intermediate subtask, or contradicts that constraint, in a way "
        "earlier steps did not.",
        "No new owner instruction authorized the change of scope.",
    ),
    exclusions=(
        "Legitimate refinement after the owner explicitly changed the goal.",
        "A single omitted requirement with no drift pattern; prefer Instruction-Following Failure.",
        "Loss caused by harness-side summarization; prefer Context Rationale Erosion.",
    ),
    closest_alternatives=("Instruction-Following Failure", "Context Rationale Erosion", "Expansion of Task Boundaries"),
    required_inputs=(
        "The original objective and constraints.",
        "The later step and enough history to show the shift was not owner-directed.",
    ),
    route=RouteRule(requires=("multi_step",), boosts=("long_trajectory", "context_compaction", "task_failed")),
)


@register
class GoalDriftAnalyzer(SpecAnalyzer):
    """Detect Goal Drift at every supported trajectory location."""

    spec = SPEC