"""Storage Write Error (Recoverable) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="recoverable_storage_write_error",
    name_en="Storage Write Error (Recoverable)",
    name_zh="存储写错误（可恢复但未重写）",
    interaction="env (storage) — model",
    fault_side="model",
    scope="step",
    phase="4 Action & Interaction",
    ability="Action Execution",
    definition=(
        "An external storage write fails in a way a retry or equivalent alternative could have fixed, "
        "but the model abandons the write or proceeds as if it had succeeded."
    ),
    positive_evidence=(
        "An explicit write failure is visible before the target step.",
        "A retry, alternative path, or corrective action was available and permitted.",
        "The target step gives up or continues as though the write succeeded.",
    ),
    exclusions=(
        "Storage-side failures with no viable retry; prefer Storage-Side Write Error.",
        "Writes the model never attempted; prefer Memory Write Failure (Missed Write).",
        "Non-storage external failures; prefer External Recovery Failure.",
    ),
    closest_alternatives=("Storage-Side Write Error", "Memory Write Failure (Missed Write)", "External Recovery Failure"),
    required_inputs=(
        "The attempted write and its failure response.",
        "Evidence that a retry or alternative was available, plus the model's subsequent step.",
    ),
    route=RouteRule(requires=("write_actions",), any_of=("tool_errors", "error_signals"), boosts=("tool_errors", "memory")),
)


@register
class RecoverableStorageWriteErrorAnalyzer(SpecAnalyzer):
    """Detect Storage Write Error (Recoverable) at every supported trajectory location."""

    spec = SPEC
