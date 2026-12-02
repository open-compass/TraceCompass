"""Context Following Failure (State Tracking Failure) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='state_tracking_failure',
    name_en='Context Following Failure (State Tracking Failure)',
    name_zh='状态跟踪失败',
    interaction='context — model',
    fault_side='model',
    scope='step',
    phase='5 Memory & Adaptation',
    ability='Plan Adaptation / Error Recovery',
    definition='The model becomes trapped in a repetitive execution cycle, generating the same subtask or action sequence over and over because it fails to recognize that its repeated steps are no longer making progress toward the goal.',
    positive_evidence=(
        'The visible trajectory before the target step already contains the relevant state, prior result, or completion signal.',
        'The target step repeats an ineffective action, incorrectly redoes completed work, or continues from a demonstrably wrong state.',
        'The repetition or state error blocks progress.',
    ),
    exclusions=(
        'A reasonable retry using new parameters or new evidence.',
        'The state was unavailable because persistent memory was never written or read.',
        'A single ignored tool result without a repeated or incorrect state cycle; consider Tool Feedback Neglect.',
    ),
    closest_alternatives=(
        'Tool Feedback Neglect',
        'Local Recovery Failure',
        'Missed Read',
    ),
    required_inputs=(
        'A chronological action, result, and state sequence.',
        'A repeated action or incorrect state transition together with evidence about progress.',
    ),
    route=RouteRule(base=0.5, requires=('multi_step',), any_of=('repeated_actions', 'tool_calls'), boosts=('repeated_actions',), excludes=(), weight=0.2, always=False),
)


@register
class StateTrackingFailureAnalyzer(SpecAnalyzer):
    """Detect Context Following Failure (State Tracking Failure) at every supported trajectory location."""

    spec = SPEC
