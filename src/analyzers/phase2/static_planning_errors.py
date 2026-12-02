"""Static Planning Errors trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="static_planning_errors",
    name_en="Static Planning Errors",
    name_zh="静态规划错误",
    interaction="owner — model",
    fault_side="model",
    scope="step",
    phase="2 Planning & Control",
    ability="Global Planning",
    definition=(
        "The model plans as if harness-exposed state, permissions, availability, identifiers, or earlier "
        "observations stay valid, although the trajectory shows that state is dynamic, changed, expired, "
        "or must be re-read."
    ),
    positive_evidence=(
        "A prior observation, identifier, permission, or availability value is reused at the target step.",
        "The trajectory shows an intervening event that invalidated or could have invalidated it.",
        "The step proceeds without revalidation.",
    ),
    exclusions=(
        "Purely hypothetical staleness with no trajectory evidence of change.",
        "State that the harness guarantees to be stable within the episode.",
        "Repeating an action because progress was not tracked; prefer State Tracking Failure (Global Coherence).",
    ),
    closest_alternatives=("State Staleness", "Stale State Delivery", "State Tracking Failure (Global Coherence)"),
    required_inputs=(
        "The reused state value and where it was first observed.",
        "The intervening event and the later step that relied on the stale value.",
    ),
    route=RouteRule(requires=("multi_step",), any_of=("tool_calls", "observations"), boosts=("tool_errors", "write_actions", "permission_signals")),
)


@register
class StaticPlanningErrorsAnalyzer(SpecAnalyzer):
    """Detect Static Planning Errors at every supported trajectory location."""

    spec = SPEC