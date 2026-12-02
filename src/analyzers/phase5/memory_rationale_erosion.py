"""Memory Write Failure (Memory Rationale Erosion) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='memory_rationale_erosion',
    name_en='Memory Write Failure (Memory Rationale Erosion)',
    name_zh='记忆决策依据丢失',
    interaction='model — memory',
    fault_side='model',
    scope='step',
    phase='5 Memory & Adaptation',
    ability='Reflection / Learning',
    definition="When writing to its own durable memory, the model records an instruction's surface action but omits the reasoning or constraint that justified it, making a later reversal or misuse possible.",
    positive_evidence=(
        'Both the complete information before the write and the durable-memory content written at the target step are visible.',
        'The write preserves a surface decision or action but loses a reason, condition, exception, or boundary material to future correct use.',
    ),
    exclusions=(
        'The information was lost by harness context compaction rather than memory writing.',
        'The write broadens a specific rule into a universal rule; consider Overgeneralization.',
        'There is no evidence that the omitted rationale materially affects future use.',
    ),
    closest_alternatives=(
        'Context Rationale Erosion',
        'Memory Write Failure (Overgeneralization)',
    ),
    required_inputs=(
        'The complete pre-write fact, rationale, conditions, and exceptions.',
        'An explicit durable-memory write target and the content actually written.',
    ),
    minimal_mode=True,
    route=RouteRule(base=0.5, requires=('memory',), any_of=(), boosts=(), excludes=(), weight=0.2, always=False),
)


@register
class MemoryRationaleErosionAnalyzer(SpecAnalyzer):
    """Detect Memory Write Failure (Memory Rationale Erosion) at every supported trajectory location."""

    spec = SPEC
