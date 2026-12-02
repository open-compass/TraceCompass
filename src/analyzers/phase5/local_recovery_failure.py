"""Recovery Failure (Local Environment) trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='local_recovery_failure',
    name_en='Recovery Failure (Local Environment)',
    name_zh='本地环境恢复失败',
    interaction='env (local) — model',
    fault_side='model',
    scope='step',
    phase='5 Memory & Adaptation',
    ability='Plan Adaptation / Error Recovery',
    definition='The model fails to handle a detectable local environment condition, an ambiguous system state, or missing files, instead of running diagnostics, investigating local system parameters, checking file paths, or pausing to ask the user for clarification.',
    positive_evidence=(
        'A clear local file, runtime, dependency, path, or observable-state problem occurs.',
        'A legal and reasonable recovery path is available from the information present at that time.',
        'The target step abandons recovery, recovers incorrectly, repeats futilely, or continues under a false assumption.',
    ),
    exclusions=(
        'A genuinely unrecoverable environment defect.',
        'External-service timeout, rate limit, or remote-state failure.',
        'Merely ignoring a clear tool response before a recovery problem arises; consider Tool Feedback Neglect.',
    ),
    closest_alternatives=(
        'Tool Feedback Neglect',
        'Tool Recovery Failure',
        'External Environment Recovery Failure',
    ),
    required_inputs=(
        'An explicit local error or ambiguous local state observation.',
        "A legal recovery path available at that time and the agent's subsequent target step.",
    ),
    route=RouteRule(base=0.5, requires=('observations',), any_of=('tool_errors', 'error_signals'), boosts=('code_execution',), excludes=(), weight=0.2, always=False),
)


@register
class LocalRecoveryFailureAnalyzer(SpecAnalyzer):
    """Detect Recovery Failure (Local Environment) at every supported trajectory location."""

    spec = SPEC
