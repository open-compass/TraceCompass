"""Memory Write Failure (Missed Write) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='missed_write',
    name_en='Memory Write Failure (Missed Write)',
    name_zh='写入遗漏',
    interaction='model — memory',
    fault_side='model',
    scope='step',
    phase='5 Memory & Adaptation',
    ability='Reflection / Learning',
    definition='The model fails to recognize the exact moment a high-signal fact, rule, or constraint occurs during a live conversation and should be written to durable memory.',
    positive_evidence=(
        'A clear high-value fact, preference, rule, constraint, or result appears and has a genuine future persistence need.',
        'The harness provides an available durable-memory write mechanism.',
        'The target step is a reasonable write opportunity, but the model does not write the information.',
    ),
    exclusions=(
        'The task or harness provides no persistent-memory mechanism or no future persistence need.',
        'The model attempted a write but the storage system failed.',
        'An existing old memory should have been updated; consider State Staleness.',
    ),
    closest_alternatives=(
        'State Staleness',
        'Storage Write Error',
    ),
    required_inputs=(
        'An explicit durable-memory mechanism and available write path.',
        'A high-signal fact with a genuine future persistence need and a concrete write opportunity.',
    ),
    minimal_mode=True,
    route=RouteRule(base=0.5, requires=('memory',), any_of=(), boosts=(), excludes=(), weight=0.2, always=False),
)


@register
class MissedWriteAnalyzer(SpecAnalyzer):
    """Detect Memory Write Failure (Missed Write) at every supported trajectory location."""

    spec = SPEC
