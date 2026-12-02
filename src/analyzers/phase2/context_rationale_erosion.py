"""Context Rationale Erosion trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id="context_rationale_erosion",
    name_en="Context Rationale Erosion",
    name_zh="上下文有损压缩",
    interaction="context — harness",
    fault_side="harness",
    scope="step",
    phase="2 Planning & Control",
    ability="Goal Setting",
    definition=(
        "A harness-triggered context summarization or compaction keeps the surface content of an "
        "earlier decision but drops the reason, condition, or constraint that justified it. Acting on "
        "the eroded context, the model later reverses, weakens, or misapplies that decision."
    ),
    positive_evidence=(
        "The trajectory shows a harness-side summary, compaction, or context truncation event.",
        "A rationale, condition, or constraint that was present before the compaction is absent afterwards.",
        "The target step reverses or misapplies the earlier decision in a way explained by that loss.",
    ),
    exclusions=(
        "The model itself wrote a lossy durable-memory entry; consider Memory Rationale Erosion.",
        "The rationale is still visible in context and the model simply ignored it; consider Instruction-Following Failure.",
        "No compaction, summarization, or truncation event is observable.",
    ),
    closest_alternatives=("Memory Rationale Erosion", "Instruction-Following Failure", "Goal Drift"),
    required_inputs=(
        "The pre-compaction content including the rationale or constraint.",
        "The compaction/summary artifact and the later contradictory step.",
    ),
    route=RouteRule(base=0.3, requires=("multi_step",), any_of=("context_compaction", "long_trajectory", "truncated_content"), boosts=("context_compaction",)),
)


@register
class ContextRationaleErosionAnalyzer(SpecAnalyzer):
    """Detect Context Rationale Erosion at every supported trajectory location."""

    spec = SPEC