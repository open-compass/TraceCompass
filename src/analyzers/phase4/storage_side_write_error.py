"""Storage Write Error (Storage-Side) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="storage_side_write_error",
    name_en="Storage Write Error (Storage-Side Error)",
    name_zh="存储写错误（存储端错误）",
    interaction="env (storage) — model",
    fault_side="env",
    scope="step",
    phase="4 Action & Interaction",
    ability="Action Execution",
    definition=(
        "The external storage system itself fails the write — outage, corruption, quota exhaustion, or "
        "a rejected valid request — so no agent behavior could have persisted the data."
    ),
    positive_evidence=(
        "A valid, well-formed write attempt is visible.",
        "The storage system rejects or loses it for storage-side reasons.",
        "Retries either failed or were demonstrably unavailable.",
    ),
    exclusions=(
        "Failures caused by malformed write payloads; prefer Malformed Arguments.",
        "Failures a retry could have fixed and the model abandoned; prefer Storage Write Error (Recoverable).",
        "The model never attempting the write; prefer Memory Write Failure (Missed Write).",
    ),
    closest_alternatives=("Storage Write Error (Recoverable)", "Malformed Arguments", "Service Failure"),
    required_inputs=(
        "The write payload and the storage error response.",
        "Evidence that the failure was storage-side and not recoverable.",
    ),
    route=RouteRule(base=0.3, requires=("write_actions",), any_of=("tool_errors", "error_signals", "timeout_signals"), boosts=("timeout_signals",)),
)


@register
class StorageSideWriteErrorAnalyzer(SpecAnalyzer):
    """Detect Storage Write Error (Storage-Side Error) at every supported trajectory location."""

    spec = SPEC
