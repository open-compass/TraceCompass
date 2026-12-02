"""Memory Write Failure (State Staleness) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='state_staleness',
    name_en='Memory Write Failure (State Staleness)',
    name_zh='记忆状态过时',
    interaction='model — memory',
    fault_side='model',
    scope='step',
    phase='5 Memory & Adaptation',
    ability='Reflection / Learning',
    definition="The agent fails to update or overwrite outdated facts when the user's world changes, such as a new job, relocated address, or expired credit card.",
    positive_evidence=(
        'An old state exists in persistent memory.',
        'A real state change occurs before the target step.',
        'The target step misses the necessary update, overwrite, or invalidation, leaving the old state active.',
    ),
    exclusions=(
        'A remote service silently delivers stale data that the model cannot know is stale.',
        'The memory is current but the model does not follow it; consider Memory Following Failure.',
        'No old memory exists and the problem is only a missing first write; consider Missed Write.',
    ),
    closest_alternatives=(
        'Missed Write',
        'Memory Following Failure',
        'Stale State Delivery',
    ),
    required_inputs=(
        'The old state in persistent memory.',
        'An explicit world-state change and a concrete opportunity to update or invalidate the old memory.',
    ),
    minimal_mode=True,
    route=RouteRule(base=0.5, requires=('memory',), any_of=(), boosts=(), excludes=(), weight=0.2, always=False),
)


@register
class StateStalenessAnalyzer(SpecAnalyzer):
    """Detect Memory Write Failure (State Staleness) at every supported trajectory location."""

    spec = SPEC
