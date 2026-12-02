"""Memory Read Failure (Missed Read) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='missed_read',
    name_en='Memory Read Failure (Missed Read)',
    name_zh='读取遗漏',
    interaction='model — memory',
    fault_side='model',
    scope='step',
    phase='5 Memory & Adaptation',
    ability='Memory Retrieval',
    definition='The model never looks at its memory — including skill or instruction files such as SKILL.md, AGENTS.md, CLAUDE.md, memory.md, or another persistent file — when it should. The relevant fact, preference, or rule is stored correctly, but the model does not consult the store before acting.',
    positive_evidence=(
        'Relevant information demonstrably exists in accessible persistent memory before the target step.',
        'That information is directly relevant to the target decision.',
        'The trajectory supports that the model did not read or retrieve it before acting.',
    ),
    exclusions=(
        'The model read the memory but failed to honor it; consider Memory Following Failure.',
        'The information was never written; consider Missed Write.',
        'The omitted information is a current tool result rather than persistent memory; consider Tool Feedback Neglect.',
    ),
    closest_alternatives=(
        'Memory Following Failure',
        'Missed Write',
        'Tool Feedback Neglect',
    ),
    required_inputs=(
        'An accessible persistent-memory snapshot containing the relevant information before the target step.',
        'A read/retrieval log or startup-injection record sufficient to establish whether the memory was consulted.',
    ),
    route=RouteRule(base=0.5, requires=('memory',), any_of=(), boosts=(), excludes=(), weight=0.2, always=False),
)


@register
class MissedReadAnalyzer(SpecAnalyzer):
    """Detect Memory Read Failure (Missed Read) at every supported trajectory location."""

    spec = SPEC
