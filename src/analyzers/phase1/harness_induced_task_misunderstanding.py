"""Harness-Induced Task Misunderstanding trajectory analyzer."""
from __future__ import annotations

from ..error_spec import ErrorSpec, RouteRule, SpecAnalyzer
from ..registry import register

SPEC = ErrorSpec(
    error_id='harness_induced_task_misunderstanding',
    name_en='Harness-Induced Task Misunderstanding',
    name_zh='Harness 诱发的任务理解错误',
    interaction='harness context — model',
    fault_side='harness',
    scope='step',
    phase='1 Understanding & Reasoning',
    ability='Information Understanding',
    definition="The harness presents a clear source task to the model in a form that causes the\nmodel to understand the task incorrectly. The defect is in the harness-side\nconstruction or delivery of the model-visible task representation, and the\nresulting misunderstanding appears in the model's reasoning, response, plan, or\naction.\n\nThe model-visible task representation includes the prompt, message sequence,\nroles, context, task template, schemas, attachments, modality conversion, and\nother scaffolding assembled by the harness. The failure mechanism is open-ended.\nExamples include information loss, semantic distortion, unsuitable templates,\nincorrect serialization or role structure, missing referents or attachments,\nconflicting scaffolding, use of the wrong task adapter, and premature truncation.\nThese examples are illustrative rather than exhaustive.\n\nStep localization:\n- Anchor the error to the first assistant step that visibly expresses or acts on\n  the misunderstanding induced by the defective harness representation.\n- A later independently packaged instruction may support a later affected step.\n- Return every independently supported affected step exactly once.\n- The step is an annotation anchor. Responsibility remains with the harness.\n\nCategory applicability:\n- applicable: all five required evidence elements are preserved and aligned;\n- not_applicable: the task reaches the model without a harness construction or\n  delivery layer;\n- insufficient_evidence: a harness layer exists, but one or more required\n  evidence elements are absent.\n\nThe fields user_content and system_prompt normally contain the already assembled\nmodel-visible representation. They do not independently establish the source\ntask. When the pre-harness source task is unavailable, return\ninsufficient_evidence.",
    positive_evidence=(
        'An independently preserved source task or upstream instruction.',
        'The exact task representation delivered to the model.',
        'A material harness-side defect connecting the source task to that representation.',
        'One or more assistant steps that express or act on the resulting wrong task understanding.',
        'A causal explanation linking the harness representation to those steps.',
        'The evidence list explicitly covers source task, model-visible harness representation, and affected model behavior.',
    ),
    exclusions=(
        'Faithful and adequate task presentation followed by model misunderstanding; consider Instruction-Following Failure or Reasoning Failure.',
        'A source instruction that differs from what the grader checks; consider Instruction-Grader Mismatch.',
        'Loss introduced later by context compaction or summarization; consider Context Rationale Erosion.',
        'Corruption of tool observations or tool actions; classify it at the tool- integration boundary.',
        'Runtime, API, tool, or grader execution failure.',
        'Differences introduced only during post-hoc logging or ACTF conversion.',
        'Harmless formatting or scaffolding variants that preserve task meaning.',
    ),
    closest_alternatives=(
        'Instruction-Following Failure: the model received an adequate task representation but did not follow it.',
        'Instruction-Grader Mismatch: the source instruction and grader specification disagree.',
        'Context Rationale Erosion: a later context compaction or summary loses prior information.',
        'Tool-integration translation failure: a tool observation or model action is relayed incorrectly rather than the task itself being presented incorrectly.',
    ),
    required_inputs=(
        'The pre-harness source task with reliable provenance.',
        'The exact system/user messages or equivalent representation visible to the model.',
        'The assistant steps produced from that representation.',
    ),
    route=RouteRule(base=1.0, requires=(), any_of=(), boosts=(), excludes=(), weight=0.2, always=False),
)


@register
class HarnessInducedTaskMisunderstandingAnalyzer(SpecAnalyzer):
    """Detect task misunderstanding caused by defective harness task presentation."""

    spec = SPEC
