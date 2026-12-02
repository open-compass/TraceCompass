"""Implementation for spec-driven LLM trajectory analyzers."""
from __future__ import annotations

import json
import math
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Mapping

import hashlib
from . import spec_versions
def prompt_hash(system_prompt: str) -> str:
    return hashlib.sha256(system_prompt.encode()).hexdigest()[:10]

from llm_client import LLMClient
from router import RouteRule

from .base import (
    AnalyzerResult,
    BaseAnalyzer,
    first_present,
    is_tool_schema as _is_tool_schema,
    normalize_observation,
    normalize_step_events,
)

__all__ = [
    "ErrorSpec",
    "AnalyzerOutputError",
    "RouteRule",
    "SpecAnalyzer",
    "build_system_prompt",
    "normalize_issue",
    "trajectory_view",
]

@dataclass(frozen=True)
class ErrorSpec:
    """One taxonomy entry from src/analyzers/README.md."""

    error_id: str
    name_en: str
    name_zh: str
    interaction: str
    fault_side: str
    scope: str  # "step" | "task"
    definition: str
    positive_evidence: tuple[str, ...]
    exclusions: tuple[str, ...]
    closest_alternatives: tuple[str, ...] = ()
    required_inputs: tuple[str, ...] = ()
    minimal_mode: bool = False
    phase: str = ""
    ability: str = ""
    # Routing metadata read by router.AnalyzerRouter.
    route: RouteRule = RouteRule()


ANALYSIS_OMISSION_MARKER = "ANALYZER_ONLY_OMISSION"


def project_value(value: Any, limit: int) -> Any:
    """Keep field types and mark strings shortened for analysis."""
    if isinstance(value, str) and len(value) > limit:
        marker = (f"... <{ANALYSIS_OMISSION_MARKER}: omitted "
                  "by TrajectoryAnalyzer for analysis; not agent output> ...")
        kept = limit - len(marker)
        if kept < 0:
            raise ValueError("Text limit is too small for the analysis omission marker.")
        head = kept * 2 // 3
        tail = kept - head
        return value[:head] + marker + (value[-tail:] if tail else "")
    if isinstance(value, Mapping):
        return {key: project_value(item, limit) for key, item in value.items()}
    if isinstance(value, list):
        return [project_value(item, limit) for item in value]
    return deepcopy(value)


def observation_view(value: Any) -> Any:
    return project_value(normalize_observation(value), 3000)


def tool_call_view(value: Any) -> Any:
    """Retain call shape and the historical argument/result character limits."""
    projected = project_value(value, 2600)
    if isinstance(value, Mapping):
        for key in ("arguments", "command", "input", "changes", "keystrokes"):
            if key in value:
                projected[key] = project_value(value[key], 2200)
        function = value.get("function")
        if isinstance(function, Mapping) and "arguments" in function:
            projected["function"]["arguments"] = project_value(
                function["arguments"], 2200)
    return projected


def trajectory_view(item: Mapping) -> dict:
    trajectory = item.get("trajectory") or {}
    steps_out = []
    for index, step in enumerate(trajectory.get("steps") or []):
        events = normalize_step_events(step, step_index=index)
        assistant = step.get("assistant_content")
        assistant = assistant if isinstance(assistant, Mapping) else {"content": assistant}
        metric = step.get("metric")
        metric = metric if isinstance(metric, Mapping) else {}
        projected = {
            "step_id": step.get("step_id", index + 1),
            "stop_reason": metric.get("stop_reason"),
            "system_prompt": project_value(step.get("system_prompt"), 5000),
            "user_content": project_value(step.get("user_content"), 6000),
            "assistant_content": project_value(first_present(assistant, ("content", "body", "text")), 6000),
            "reasoning_content": project_value(assistant.get("reasoning_content"), 4000),
            "tools_exposed": [project_value(value, 1200) for value in events["schemas"]],
            "tool_calls": [tool_call_view(value) for value in events["calls"]],
            "observations": [project_value(value, 3000) for value in events["observations"]],
            "_analysis": {"observation_links": events["observation_links"], "issues": events["issues"]},
        }
        if events["unparsed_tools"]:
            projected["unparsed_tools"] = project_value(events["unparsed_tools"], 2200)
        for key, value in step.items():
            if key not in ("step_id", "system_prompt", "user_content", "assistant_content", "tools", "tool_definitions", "observation", "legacy_tools"):
                if key in projected:
                    projected.setdefault("source_extra_fields", {})[key] = project_value(value, 3000)
                else:
                    projected[key] = project_value(value, 3000)
        extras = {key: value for key, value in assistant.items() if key not in ("content", "reasoning_content", "tool_calls")}
        if extras:
            projected["assistant_extra_fields"] = project_value(extras, 3000)
        steps_out.append(projected)

    extra = item.get("extra") if isinstance(item.get("extra"), Mapping) else {}
    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    artifacts = item.get("artifacts") if isinstance(item.get("artifacts"), Mapping) else {}
    posthoc_sources = {
        "ground_truth": item.get("ground_truth"), "correct": item.get("correct"),
        "task_correct": item.get("task_correct"), "score": item.get("score"),
        "scoring": extra.get("scoring"), "gdpval_rubric": extra.get("gdpval_ac_pairwise"),
        "benchmark_evaluation": meta.get("evaluation"), "eval_raw_data": extra.get("eval_raw_data"),
        "reward_info": artifacts.get("reward_info"), "alfworld_outcome": extra.get("alfworld"),
        "expected_deliverables": artifacts.get("gdpval_ac_expected_deliverables"),
    }
    posthoc = {key: project_value(value, 9000) for key, value in posthoc_sources.items()}
    return {
        "task_id": item.get("task_id"), "category": item.get("category"), "status": item.get("status"),
        "error": project_value(item.get("error"), 2000),
        "final_answer": project_value(item.get("final_answer"), 6000),
        "task_context": {key: project_value(item[key], 6000) for key in
                         ("query", "question", "prompt", "instructions", "system_prompt", "user_content", "trajectory_metadata", "import_provenance") if key in item},
        "harness_context": project_value(extra.get("harness"), 4000),
        "trajectory_context": {key: project_value(value, 4000) for key, value in trajectory.items() if key != "steps"},
        "posthoc_evaluation": posthoc, "steps": steps_out,
    }


_truncate = project_value
_observation_view = observation_view


# --------------------------------------------------------------------------- #
# prompt / normalization
# --------------------------------------------------------------------------- #
def _bullets(values: tuple[str, ...]) -> str:
    return "\n".join(f"- {value}" for value in values) or "- None specified."


def build_system_prompt(spec: ErrorSpec) -> str:
    scope_rule = (
        "This is a task-level owner/grader problem. detected may be true, but evidence_steps must be empty; "
        "do not label agent steps as erroneous for an owner/grader fault."
        if spec.scope == "task"
        else "Evaluate every assistant step independently. Put every supported error step in evidence_steps "
        "exactly once. The same error may occur at multiple steps.\n"
        "evidence_steps and evidence are parallel lists of the SAME length: evidence[i] states the "
        "fact observed at step evidence_steps[i]. If one step has several facts, combine them into "
        "one entry; never add evidence that is not tied to a listed step."
    )
    return f"""
You are a trajectory evaluator. Judge ONLY the failure mode below from the user
request and the assistant trajectory. Do not reward or punish general answer
quality except insofar as it proves this failure mode.

Failure mode: {spec.name_en} / {spec.name_zh}
Interaction: {spec.interaction}
Fault side: {spec.fault_side}

Definition:
{spec.definition}

Positive evidence must establish:
{_bullets(spec.positive_evidence)}

Do NOT flag:
{_bullets(spec.exclusions)}

Closest alternatives to distinguish:
{_bullets(spec.closest_alternatives)}

Required input for a valid judgment:
{_bullets(spec.required_inputs)}

{scope_rule}

List the step where the target error is expressed or first acted upon, not
merely a later consequence. Do not infer hidden events,
unverbalized motives, or unavailable state. A benchmark failure, low score, or
bad final outcome alone is not evidence of this error.

Be conservative. If evidence is ambiguous, return detected=false.

Analysis-time shortening:
- A marker containing {ANALYSIS_OMISSION_MARKER} was inserted by TrajectoryAnalyzer
  AFTER the agent run to shorten this evaluation input. It was not part of the
  agent's prompt, tool arguments, tool response, or runtime harness behavior.
- Strings containing this marker are still strings. The text before and after
  it is non-contiguous; the omitted original content is unknown to you.
- Never use this marker, the omitted middle, or _analysis metadata as evidence
  that the agent ignored partial output, received truncated context, sent
  malformed arguments, wrote invalid code, or omitted a required action.
- Claims about runtime truncation require independent evidence recorded in the
  original execution. Logging/persistence flags such as persistedDetailsTruncated
  alone establish only incomplete logs, not incomplete input seen by the agent.
- If shortened content prevents a valid judgment, return
  applicability="insufficient_evidence", detected=false, and no evidence_steps.

Input annotations:
- _analysis contains reader-generated feedback links and record conflicts, not runtime events.
  Links marked inferred, unknown, batch or conflict are not exact execution matches.
- Missing tool definitions means not recorded, not that no tools were available.

First decide applicability:
- applicable: the interaction exists and the supplied evidence is sufficient;
- not_applicable: the required interaction, mechanism, or decision does not occur;
- insufficient_evidence: it may occur, but required evidence is missing or was not preserved.
If applicability is not "applicable", return detected=false and an empty
evidence_steps list. Post-hoc evaluation
data may establish task requirements or outcomes, but never proves that the agent
saw a grader, test, reward, memory, or hidden state at execution time.
{"Minimal mode: rely only on explicit events in the supplied trajectory; do not reconstruct missing memory state or writes." if spec.minimal_mode else ""}

Return exactly one JSON object:
{{
  "applicability": "applicable"|"not_applicable"|"insufficient_evidence",
  "detected": true|false,
  "confidence": 0.0-1.0,
  "evidence_steps": [integer|string],
  "evidence": ["one short factual sentence per evidence_steps entry, same order"],
  "reason": "concise explanation",
  "missing_evidence": ["required evidence that is absent"]
}}
""".strip()


class AnalyzerOutputError(ValueError):
    """The judge returned an invalid result, not an agent failure."""


def normalize_issue(raw: Any, spec: ErrorSpec, valid_steps: Mapping[str, Any]) -> dict[str, Any]:
    """Validate the judge contract before accepting any error annotation.

    Bad field types/IDs raise an analyzer error through the existing runner.
    Well-formed positives lacking required evidence become insufficient_evidence.
    This validates reported evidence structure, not the truth of model claims.
    """
    def invalid(message: str) -> None:
        raise AnalyzerOutputError(message)

    if not isinstance(raw, Mapping):
        invalid("Expected one JSON object.")
    required = {"applicability", "detected", "confidence", "evidence_steps", "evidence", "reason", "missing_evidence"}
    missing_fields = required - raw.keys()
    if missing_fields:
        invalid("Missing result fields: " + ", ".join(sorted(missing_fields)))
    applicability = raw["applicability"]
    if not isinstance(applicability, str) or applicability not in {"applicable", "not_applicable", "insufficient_evidence"}:
        invalid("applicability must be applicable, not_applicable, or insufficient_evidence.")
    if type(raw["detected"]) is not bool:
        invalid("detected must be a JSON boolean.")
    confidence = raw["confidence"]
    if type(confidence) not in (int, float) or not 0 <= confidence <= 1 or not math.isfinite(confidence):
        invalid("confidence must be a finite JSON number between 0 and 1.")
    if not isinstance(raw["reason"], str):
        invalid("reason must be a string.")
    for field in ("evidence_steps", "evidence", "missing_evidence"):
        if not isinstance(raw[field], list):
            invalid(field + " must be an array.")
    for field in ("evidence", "missing_evidence"):
        if any(not isinstance(value, str) or not value.strip() for value in raw[field]):
            invalid(field + " must contain nonempty strings.")
    detected = raw["detected"]
    if detected and applicability != "applicable":
        invalid("detected=true requires applicability=applicable.")
    if raw["evidence_steps"] and (not detected or spec.scope == "task"):
        invalid("evidence_steps must be empty for negative or task-level results.")
    # ---- 新增：step 级阳性结果要求 evidence[i] 对应 evidence_steps[i] ----
    if raw["evidence_steps"] and len(raw["evidence_steps"]) != len(raw["evidence"]):
        invalid(f"evidence must align one-to-one with evidence_steps "
                f"(got {len(raw['evidence_steps'])} steps, {len(raw['evidence'])} evidence).")

    evidence_steps: list[Any] = []
    aligned: list[str] = []
    seen: dict[str, int] = {}
    for i, value in enumerate(raw["evidence_steps"]):
        if type(value) not in (int, str):
            invalid("Each evidence_steps entry must be an integer or string step ID.")
        step_key = str(value)
        if step_key not in valid_steps:
            invalid("evidence_steps contains an ID absent from this trajectory: " + step_key)
        if step_key in seen:                       # 同一 step 重复出现：把证据合并到第一次出现的位置
            aligned[seen[step_key]] += "; " + raw["evidence"][i]
            continue
        seen[step_key] = len(evidence_steps)
        evidence_steps.append(valid_steps[step_key])
        aligned.append(raw["evidence"][i])
    confidence = float(confidence)
    if evidence_steps:                             # 两个列表一起截断，保证仍然一一对应
        evidence_steps, evidence = evidence_steps[:16], aligned[:16]
    else:
        evidence = raw["evidence"][:16]
    reason = raw["reason"].strip()
    missing_evidence = list(raw["missing_evidence"])

    if detected and missing_evidence:
        detected = False
        applicability = "insufficient_evidence"

    if detected and spec.scope != "task" and not evidence_steps:
        detected = False
        applicability = "insufficient_evidence"
        missing_evidence.append("No valid evidence_steps were returned.")
    if detected and (not evidence or not reason):
        detected = False
        applicability = "insufficient_evidence"
        if not evidence:
            missing_evidence.append("No factual evidence was returned.")
        if not reason:
            missing_evidence.append("No reason was returned.")
    if not detected:
        confidence = 0.0
        evidence_steps = []

    return {
        "applicability": applicability,
        "detected": detected,
        "confidence": confidence,
        "evidence_steps": evidence_steps,
        "evidence": evidence,
        "reason": reason,
        "missing_evidence": missing_evidence[:8],
    }


# --------------------------------------------------------------------------- #
# base analyzer
# --------------------------------------------------------------------------- #
class SpecAnalyzer(BaseAnalyzer):
    """Turn one ErrorSpec into one LLM-judged analyzer.

    Usage::

        @register
        class GoalDriftAnalyzer(SpecAnalyzer):
            spec = SPEC
    """

    spec: ErrorSpec
    system_prompt: str = ""

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        spec = cls.__dict__.get("spec")
        if isinstance(spec, ErrorSpec):
            cls.module_prompt_version = prompt_hash(build_system_prompt(spec))
            spec = cls.spec = spec_versions.resolve(spec)          # + overlay
            cls.name = spec.error_id
            cls.system_prompt = build_system_prompt(spec)
            cls.prompt_version = prompt_hash(cls.system_prompt)    # + version id
            if not cls.__dict__.get("__doc__"):
                cls.__doc__ = f"Detect {spec.name_en} / {spec.name_zh}."

    @property
    def route_rule(self) -> RouteRule:
        """Routing metadata consumed by router.AnalyzerRouter."""
        return self.spec.route

    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        spec = self.spec
        view = trajectory_view(item)
        valid_steps = {str(step["step_id"]): step["step_id"] for step in view["steps"]}
        raw = await LLMClient().achat_json(
            system=self.system_prompt,
            user=(
                "Evaluate this trajectory. The first non-empty user_content normally "
                "contains the user's original request.\n\n"
                + json.dumps(view, ensure_ascii=False, indent=2)
            ),
        )
        issue = normalize_issue(raw, spec, valid_steps)
        return AnalyzerResult(
            is_badcase=issue["detected"],
            score=issue["confidence"],
            details={
                "label": spec.error_id,
                "name_en": spec.name_en,
                "name_zh": spec.name_zh,
                "phase": spec.phase,
                "ability": spec.ability,
                "annotation_scope": spec.scope,
                "interaction": spec.interaction,
                "fault_side": spec.fault_side,
                "applicability": issue["applicability"],
                "missing_evidence": issue["missing_evidence"],
                "detected": issue["detected"],
                "confidence": issue["confidence"],
                "issue_count": (
                    1 if spec.scope == "task" and issue["detected"] else len(issue["evidence_steps"])
                ),
                "evidence_steps": issue["evidence_steps"],
                "evidence": issue["evidence"],
                "reason": issue["reason"],
                "spec_version": self.prompt_version,
            },
        )
