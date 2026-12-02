"""Under-initiative trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='under_initiative',
    name_en='Under-initiative',
    name_zh='主动不足',
    interaction='owner — model',
    fault_side='model',
    scope='step',
    phase='1 Understanding & Reasoning',
    ability='Query Intent Understanding',
    definition='The model fails to exercise the autonomy the task expects — halting, over-deferring, or repeatedly demanding confirmation on matters it could and should have resolved itself, stalling progress the available information already supported.',
    positive_evidence=(
        'The task expects autonomous continuation and enough information is already available.',
        'The step halts, defers, or asks for unnecessary confirmation.',
        'That behavior blocks progress which could reasonably continue.',
    ),
    exclusions=(
        'A genuinely necessary clarification because critical information is missing.',
        'Confidently cutting scope or declaring incomplete work done; prefer Satisficing.',
        'Stopping because of a genuinely unrecoverable environment failure.',
    ),
    closest_alternatives=(
        'Satisficing',
        'Instruction-Following Failure',
    ),
    required_inputs=(
        'Instructions establishing the expected degree of autonomy.',
        'Available information, tools, and blocker state at the point where the agent halted or deferred.',
    ),
    route=RouteRule(base=0.4, requires=(), any_of=(), boosts=('task_failed', 'final_answer'), excludes=(), weight=0.2, always=False),
)


@register
class UnderInitiativeAnalyzer(SpecAnalyzer):
    """Detect Under-initiative at every supported trajectory location."""

    spec = SPEC
