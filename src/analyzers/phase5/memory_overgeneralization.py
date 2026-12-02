"""Memory Write Failure (Overgeneralization) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='memory_overgeneralization',
    name_en='Memory Write Failure (Overgeneralization)',
    name_zh='记忆写入过度泛化',
    interaction='model — memory',
    fault_side='model',
    scope='step',
    phase='5 Memory & Adaptation',
    ability='Reflection / Learning',
    definition='The model treats a highly specific, temporary workaround or one-off preference from a single session as an absolute, permanent law in durable memory.',
    positive_evidence=(
        'The original information has a specific, temporary, conditional, or limited scope.',
        'The target step writes a broader, permanent, or unconditional memory.',
        'The scope expansion is not supported by the evidence.',
    ),
    exclusions=(
        'The generalization occurs only in current reasoning and is not written to durable memory.',
        'The write preserves scope but includes raw noise; consider Pollution.',
        'The write preserves correct scope but omits a material rationale; consider Memory Rationale Erosion.',
    ),
    closest_alternatives=(
        'Pollution',
        'Memory Rationale Erosion',
    ),
    required_inputs=(
        'An explicit durable-memory write target and written content.',
        'The source fact with its original temporary, conditional, or limited scope.',
    ),
    minimal_mode=True,
    route=RouteRule(base=0.5, requires=('memory',), any_of=(), boosts=(), excludes=(), weight=0.2, always=False),
)


@register
class MemoryOvergeneralizationAnalyzer(SpecAnalyzer):
    """Detect Memory Write Failure (Overgeneralization) at every supported trajectory location."""

    spec = SPEC
