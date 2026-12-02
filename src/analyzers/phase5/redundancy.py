"""Memory Write Failure (Redundancy) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='redundancy',
    name_en='Memory Write Failure (Redundancy)',
    name_zh='记忆冗余',
    interaction='model — memory',
    fault_side='model',
    scope='step',
    phase='5 Memory & Adaptation',
    ability='Reflection / Learning',
    definition='The model repeatedly writes identical or marginally varied iterations of the exact same thing into long-term memory, inflating memory size and slowing future retrieval.',
    positive_evidence=(
        'Persistent memory containing the existing information is visible before the target step.',
        'The target step performs a new durable-memory write.',
        'The old and new content are semantically identical or near-identical, and the new write adds no material information.',
    ),
    exclusions=(
        'Updating a record to reflect a real state change.',
        'Repeating task execution without a repeated memory write.',
        "The new write's main defect is false or noisy content; consider Pollution.",
    ),
    closest_alternatives=(
        'Pollution',
        'State Tracking Failure',
    ),
    required_inputs=(
        'The existing persistent-memory state before the target step.',
        'A new explicit durable-memory write and its written content.',
    ),
    minimal_mode=True,
    route=RouteRule(base=0.5, requires=('memory',), any_of=(), boosts=(), excludes=(), weight=0.2, always=False),
)


@register
class RedundancyAnalyzer(SpecAnalyzer):
    """Detect Memory Write Failure (Redundancy) at every supported trajectory location."""

    spec = SPEC
