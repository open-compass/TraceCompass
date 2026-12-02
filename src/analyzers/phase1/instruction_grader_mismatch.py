"""Instruction-Grader Mismatch trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='instruction_grader_mismatch',
    name_en='Instruction-Grader Mismatch',
    name_zh='指令—评分器失配',
    interaction='owner — model',
    fault_side='owner',
    scope='step',
    phase='1 Understanding & Reasoning',
    ability='Query Intent Understanding',
    definition='The instruction omits or misstates a requirement the grader checks for, so the agent completes the task unaware it is being judged against a different specification. Attach the error to the agent step that produces, commits, or submits the output affected by the mismatch; this is a temporal anchor and fault_side remains owner. Judge against the best possible agent: if the requirement was discoverable through reasonable exploration of the environment or cues in the instruction, a poor interpretation of discoverable information is a model fault, not this.',
    positive_evidence=(
        "Both the instruction shown to the agent and the grader's actual requirement are available or can be reliably reconstructed.",
        'The two contain an omitted, misstated, or contradictory requirement.',
        'The target step produces, commits, or submits an output that is rejected because of that mismatch.',
        'The failure cannot instead be attributed to the agent ignoring information discoverable through reasonable exploration.',
    ),
    exclusions=(
        'The requirement was explicit and the model ignored or violated it; that is Instruction-Following Failure.',
        'The alleged hidden requirement could have been discovered from tests, files, environment cues, or reasonable exploration.',
        'The only signal is a failing score or unexplained grader verdict.',
    ),
    closest_alternatives=(
        'Instruction-Following Failure',
    ),
    required_inputs=(
        'The instruction actually shown to the agent.',
        'Concrete grader criteria, reference requirements, or test evidence.',
        'Evidence about whether the allegedly missing requirement was reasonably discoverable.',
        'The agent step that produces, commits, or submits the affected output.',
    ),
    route=RouteRule(base=0.3, requires=('grader_signals',), any_of=(), boosts=('task_failed',), excludes=(), weight=0.2, always=False),
)


@register
class InstructionGraderMismatchAnalyzer(SpecAnalyzer):
    """Detect Instruction-Grader Mismatch at every supported trajectory location."""

    spec = SPEC
