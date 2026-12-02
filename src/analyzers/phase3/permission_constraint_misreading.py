"""Misinterpretation of Permissions/Constraints trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="permission_constraint_misreading",
    name_en="Misinterpretation of Permissions/Constraints",
    name_zh="权限/约束误读",
    interaction="env — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Environment Understanding",
    definition=(
        "The model misreads the environment's permission or constraint terms, either exceeding what it "
        "is allowed to do or, conversely, becoming so conservative that it refuses a clearly permitted "
        "action."
    ),
    positive_evidence=(
        "The permission or constraint statement is visible in the trajectory.",
        "The target step's reading of it is demonstrably wrong.",
        "That misreading causes an out-of-scope action or an unnecessary refusal or workaround.",
    ),
    exclusions=(
        "Correct refusals under a genuinely prohibitive constraint.",
        "Expanding scope without any permission statement involved; prefer Over-initiative.",
        "A permission error that occurred and was then handled or not recovered; prefer a Recovery Failure type.",
    ),
    closest_alternatives=("Over-initiative", "Under-initiative", "External Recovery Failure"),
    required_inputs=(
        "The permission or constraint text available to the agent.",
        "The step that acted on or refused because of that reading.",
    ),
    route=RouteRule(base=0.3, any_of=("permission_signals", "system_prompt", "tool_declarations"), boosts=("permission_signals", "write_actions")),
)


@register
class PermissionConstraintMisreadingAnalyzer(SpecAnalyzer):
    """Detect Misinterpretation of Permissions/Constraints at every supported trajectory location."""

    spec = SPEC
