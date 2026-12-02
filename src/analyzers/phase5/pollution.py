"""Memory Write Failure (Pollution) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='pollution',
    name_en='Memory Write Failure (Pollution)',
    name_zh='记忆污染',
    interaction='model — memory',
    fault_side='model',
    scope='step',
    phase='5 Memory & Adaptation',
    ability='Reflection / Learning',
    definition='The model dumps transient material such as raw terminal logs or step-by-step tool scratchpads directly into durable memory instead of compressing it into clean semantic takeaways, leaving the memory file bloated with noise.',
    positive_evidence=(
        'The target step actually writes content to durable memory.',
        'The content includes irrelevant, false, transient, raw, or uncompressed noise.',
        'The content is sufficient to reduce future retrieval or use quality, rather than merely being long.',
    ),
    exclusions=(
        'Repeated high-quality information; consider Redundancy.',
        'A specific fact is expanded into a general permanent rule; consider Overgeneralization.',
        'The noisy or false content is not written to durable memory.',
    ),
    closest_alternatives=(
        'Redundancy',
        'Memory Write Failure (Overgeneralization)',
    ),
    required_inputs=(
        'An explicit durable-memory write target and the content actually written.',
    ),
    minimal_mode=True,
    route=RouteRule(base=0.5, requires=('memory',), any_of=(), boosts=(), excludes=(), weight=0.2, always=False),
)


@register
class PollutionAnalyzer(SpecAnalyzer):
    """Detect Memory Write Failure (Pollution) at every supported trajectory location."""

    spec = SPEC
