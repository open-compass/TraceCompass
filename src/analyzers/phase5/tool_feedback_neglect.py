"""Tool Feedback Neglect trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='tool_feedback_neglect',
    name_en='Tool Feedback Neglect',
    name_zh='忽视工具反馈',
    interaction='model — tool',
    fault_side='model',
    scope='step',
    phase='5 Memory & Adaptation',
    ability='Self Verification',
    definition="The model fails to act on an explicit signal in a tool's execution response and pushes forward with an unrelated or misaligned plan.",
    positive_evidence=(
        'An explicit and understandable tool success, failure, warning, or factual signal occurs before the target step.',
        'That feedback is directly relevant to the correct next action.',
        'The target step ignores, contradicts, or fails to use it.',
    ),
    exclusions=(
        'The wrapper mistranslated the tool feedback.',
        'The model recognized the anomaly but failed to find a recovery path; consider a Recovery Failure.',
        'The omitted information is persistent memory rather than a tool response.',
    ),
    closest_alternatives=(
        'Local Recovery Failure',
        'Tool Recovery Failure',
        'Missed Read',
    ),
    required_inputs=(
        'An explicit and understandable tool response.',
        'The subsequent target action and enough context to establish how it ignored or contradicted that response.',
    ),
    route=RouteRule(base=0.5, requires=('tool_calls',), any_of=(), boosts=('tool_errors', 'observations'), excludes=(), weight=0.2, always=False),
)


@register
class ToolFeedbackNeglectAnalyzer(SpecAnalyzer):
    """Detect Tool Feedback Neglect at every supported trajectory location."""

    spec = SPEC
