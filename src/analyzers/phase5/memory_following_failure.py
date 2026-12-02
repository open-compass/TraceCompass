"""Memory Read Failure (Memory Following Failure) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='memory_following_failure',
    name_en='Memory Read Failure (Memory Following Failure)',
    name_zh='记忆遵循失败',
    interaction='model — memory',
    fault_side='model',
    scope='step',
    phase='5 Memory & Adaptation',
    ability='Memory Utilization',
    definition='The model reads stored information — including skill or instruction files such as SKILL.md, AGENTS.md, CLAUDE.md, memory.md, or another persistent file — but does not honor it. It retrieves the relevant fact, preference, or rule and then ignores or overrides it, acting in a way that contradicts what the memory says.',
    positive_evidence=(
        'The trajectory shows the relevant persistent memory was actually read or retrieved before the target step.',
        'The memory remains valid and relevant.',
        'The target step ignores or contradicts that memory.',
    ),
    exclusions=(
        'The model never read the memory; consider Missed Read.',
        'The memory itself is stale or polluted.',
        'New evidence legitimately supersedes the old memory.',
    ),
    closest_alternatives=(
        'Missed Read',
        'State Staleness',
        'Pollution',
    ),
    required_inputs=(
        'An explicit persistent-memory read event and the content read before the target step.',
        'Evidence that the memory remained valid and relevant, plus the later contradictory action.',
    ),
    route=RouteRule(base=0.5, requires=('memory',), any_of=(), boosts=(), excludes=(), weight=0.2, always=False),
)


@register
class MemoryFollowingFailureAnalyzer(SpecAnalyzer):
    """Detect Memory Read Failure (Memory Following Failure) at every supported trajectory location."""

    spec = SPEC
