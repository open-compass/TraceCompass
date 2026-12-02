"""Recovery Failure (External Environment) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="external_recovery_failure",
    name_en="Recovery Failure (External Environment)",
    name_zh="外部环境恢复失败",
    interaction="env (external) — model",
    fault_side="model",
    scope="step",
    phase="3 Information Perception & Processing",
    ability="Information Extraction",
    definition=(
        "An external environment problem could have been handled by a retry, diagnosis, alternative "
        "route, or a question to the owner, but the model gives up or keeps acting on a false "
        "assumption instead."
    ),
    positive_evidence=(
        "An explicit external failure or anomalous response occurs before the target step.",
        "A legal and reasonable recovery path was available from the information present then.",
        "The target step abandons recovery, retries futilely, or continues under a false assumption.",
    ),
    exclusions=(
        "Genuinely unrecoverable external failures; prefer Unrecoverable External Failure.",
        "Local file, runtime, or path problems; prefer Local Recovery Failure.",
        "Ignoring a clear tool signal before any recovery decision arises; prefer Tool Feedback Neglect.",
    ),
    closest_alternatives=("Unrecoverable External Failure", "Local Recovery Failure", "Premature Termination"),
    required_inputs=(
        "The external error or anomalous observation.",
        "A concrete recovery path available at that time and the agent's subsequent step.",
    ),
    route=RouteRule(requires=("observations",), any_of=("tool_errors", "error_signals", "timeout_signals"), boosts=("timeout_signals", "task_failed")),
)


@register
class ExternalRecoveryFailureAnalyzer(SpecAnalyzer):
    """Detect Recovery Failure (External Environment) at every supported trajectory location."""

    spec = SPEC
