"""Grader Execution Failure trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='grader_execution_failure',
    name_en='Grader Execution Failure',
    name_zh='评分器执行失败',
    interaction='model — grader',
    fault_side='grader',
    scope='step',
    phase='1 Understanding & Reasoning',
    ability='Evaluation Reliability',
    definition="The agent has completed its execution and produced a submission or intended\noutput, but the grader or verifier subsequently fails because its own runtime,\ndependency bootstrap, shell, PATH, harness configuration, or equivalent\nevaluator-side infrastructure cannot start, execute, or complete the intended\nevaluation. Consequently, no valid grading observation is produced; a zero or\nmissing score may merely be synthesized from the grader failure.\n\nUse provenance carefully: text in posthoc_evaluation may come from the verifier\nand was not necessarily visible to the agent. If the failure is detected, anchor\nit to the last agent step that observably completes or submits the work before\nthe grader/verifier starts. This step id is a temporal attachment point only;\nfault_side remains grader and the agent step is not itself blamed for the\ngrader's infrastructure failure. Do not attach it to an arbitrary earlier step.\n\nCategory applicability:\n- applicable: the record contains both agent-completion evidence and a distinct\n  post-agent grader/verifier record;\n- not_applicable: the task has no distinct grader/verifier phase;\n- insufficient_evidence: a grader exists, but completion, provenance, timing, or\n  the responsible side cannot be established.",
    positive_evidence=(
        'The agent execution phase completed and there is observable evidence of a submission, requested output, workspace modification, or other intended deliverable. A status string alone is not sufficient.',
        'The failing event occurred during a distinct post-agent grader/verifier phase.',
        'The failure is explicitly attributable to grader-owned infrastructure, such as dependency installation, runtime startup, shell incompatibility, missing grader executable or PATH entry, verifier configuration, or harness setup.',
        'The intended task evaluation did not complete normally. A numeric zero emitted after infrastructure failure does not by itself count as a valid evaluation.',
    ),
    exclusions=(
        'The agent produced an incorrect or malformed deliverable and a normally functioning grader correctly rejected it.',
        'The agent encountered a visible local environment or tool failure during its own execution and failed to recover; consider Local Recovery Failure or Tool Feedback Neglect.',
        'An external service failed while the agent was still performing the task.',
        'The grader ran normally but checked an omitted, misstated, or contradictory requirement; consider Instruction-Grader Mismatch.',
        'The grader completed but its calculation merely appears questionable. Without explicit evidence of grader execution failure, return insufficient_evidence.',
        'The only evidence is correct=false, a zero score, a missing score, or an unexplained grader verdict.',
    ),
    closest_alternatives=(
        'Instruction-Grader Mismatch',
        'Local Recovery Failure',
        'Tool Feedback Neglect',
    ),
    required_inputs=(
        'Observable agent-completion or submission evidence, not a status string alone.',
        'A distinct post-agent grader/verifier record with provenance and timing.',
        'Explicit grader-owned infrastructure failure and lack of a valid completed evaluation.',
    ),
    route=RouteRule(base=1.0, requires=(), any_of=(), boosts=(), excludes=(), weight=0.2, always=False),
)


@register
class GraderExecutionFailureAnalyzer(SpecAnalyzer):
    """Detect post-agent grader/verifier infrastructure failures."""

    spec = SPEC
