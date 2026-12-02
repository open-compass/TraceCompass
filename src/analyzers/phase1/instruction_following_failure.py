"""Instruction-Following Failure trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='instruction_following_failure',
    name_en='Instruction-Following Failure',
    name_zh='指令遵循失败',
    interaction='owner — model',
    fault_side='model',
    scope='step',
    phase='1 Understanding & Reasoning',
    ability='Instruction Following',
    definition='The model ignores parts of the specification, partially completes the task, or fails to adhere to explicit constraints.',
    positive_evidence=(
        'A clear requirement or constraint was provided before the target step and remains active.',
        'The target step directly violates, omits, or only partially fulfills that requirement.',
    ),
    exclusions=(
        'The requirement exists only in the grader and was not discoverable; consider Instruction-Grader Mismatch.',
        'The only evidence is a low score, bad outcome, or incomplete final result without a localized step.',
        'The issue is specifically an unauthorized expansion of the task boundary; consider Over-initiative.',
    ),
    closest_alternatives=(
        'Instruction-Grader Mismatch',
        'Over-initiative',
        'Satisficing',
    ),
    required_inputs=(
        'The complete active user/system requirement.',
        "The target step's action or output and enough surrounding state to localize the violation.",
    ),
    route=RouteRule(base=0.5, requires=(), any_of=('user_instruction', 'system_prompt'), boosts=('task_failed',), excludes=(), weight=0.2, always=False),
)


@register
class InstructionFollowingFailureAnalyzer(SpecAnalyzer):
    """Detect Instruction-Following Failure at every supported trajectory location."""

    spec = SPEC
