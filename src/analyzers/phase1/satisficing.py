"""Satisficing trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='satisficing',
    name_en='Satisficing',
    name_zh='敷衍',
    interaction='owner — model',
    fault_side='model',
    scope='step',
    phase='1 Understanding & Reasoning',
    ability='Reasoning',
    definition='The model settles for the least work it can pass off as sufficient rather than what the task actually requires. It cuts corners and scope to finish sooner, stops at the first result that clears a low internal bar, and declares the job done while real work remains undone or only stubbed in. The driver is effort minimization: the model is not failing to verify so much as choosing to stop early.',
    positive_evidence=(
        'Necessary and feasible work clearly remains at the target step.',
        'The step lowers the completion standard, cuts scope, leaves stubs or placeholders, or confidently declares completion.',
        'Observable evidence supports premature effort minimization rather than mere inability.',
    ),
    exclusions=(
        'A single omitted instruction with no evidence of premature stopping; prefer Instruction-Following Failure.',
        'Hesitation or unnecessary requests for confirmation; prefer Under-initiative.',
        'Further progress is genuinely blocked by environment, budget, or unavailable information.',
    ),
    closest_alternatives=(
        'Under-initiative',
        'Instruction-Following Failure',
    ),
    required_inputs=(
        'The requested deliverables or completion criteria.',
        'The state at the stopping point, including feasible remaining work and genuine blockers.',
    ),
    route=RouteRule(base=0.4, requires=(), any_of=(), boosts=('task_failed', 'final_answer'), excludes=(), weight=0.2, always=False),
)


@register
class SatisficingAnalyzer(SpecAnalyzer):
    """Detect Satisficing at every supported trajectory location."""

    spec = SPEC
