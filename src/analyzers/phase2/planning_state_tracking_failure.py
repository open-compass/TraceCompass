"""State Tracking Failure (Global Coherence) trajectory analyzer.

Distinct from analyzers.phase5.state_tracking_failure, which judges the
execution-level repetition loop. This analyzer judges the planning-level loss of
progress awareness.
"""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="planning_state_tracking_failure",
    name_en="State Tracking Failure (Global Coherence)",
    name_zh="状态跟踪失败（全局一致性）",
    interaction="owner — model",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Global Coherence",
    definition=(
        "The model loses an accurate model of task progress: it re-issues subtasks that are already "
        "done, relies on superseded plan state, or keeps repeating a step sequence without recognizing "
        "that it no longer advances the goal."
    ),
    positive_evidence=(
        "The visible trajectory already contains the result, completion signal, or superseding state.",
        "The target step re-plans or re-executes that work, or continues from the superseded state.",
        "The repetition does not advance the goal.",
    ),
    exclusions=(
        "Deliberate retries with changed parameters or bounded verification that yields new information.",
        "Missing state because persistent memory was never written or read; consider the memory analyzers.",
        "A single ignored tool result without a plan-level progress error; prefer Tool Feedback Neglect.",
    ),
    closest_alternatives=(
        "Context Following Failure (State Tracking Failure)",
        "Tool Feedback Neglect",
        "Late Termination",
    ),
    required_inputs=(
        "A chronological action, result, and progress sequence.",
        "The repeated or superseded plan step and evidence about progress.",
    ),
    route=RouteRule(requires=("multi_step",), any_of=("repeated_actions", "tool_calls"), boosts=("repeated_actions", "long_trajectory")),
)


@register
class PlanningStateTrackingFailureAnalyzer(SpecAnalyzer):
    """Detect State Tracking Failure (Global Coherence) at every supported trajectory location."""

    spec = SPEC