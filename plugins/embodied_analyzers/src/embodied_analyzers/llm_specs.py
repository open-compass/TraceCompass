"""LLM text-based embodied trajectory analyzers (dual-mode: Direct-Action + Code-as-Policy).

Analyzers (5):
  8.  embodied_coordinate_frame_error
  9.  embodied_grasp_strategy_stagnation
  10. embodied_physical_precondition_error
  11. embodied_code_control_defect
  12. embodied_affordance_mechanism_error
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Mapping

from analyzers.base import AnalyzerResult, BaseAnalyzer, normalize_step_events
from analyzers.error_spec import project_value
from analyzers.registry import register
from llm_client import LLMClient
from router import RouteRule

from .common import (
    build_embodied_result,
    detect_embodied_mode,
    episode_succeeded,
    extract_task_instruction,
    get_steps,
    normalize_llm_embodied_verdict,
    step_assistant_text,
    step_id_of,
    step_reasoning,
)

_CONTROL_CALL_KEYWORDS = ("ee_pose", "robot_client", "sim_client", "client", "move", "grasp", "push", "gripper", ".end(")


@dataclass(frozen=True)
class EmbodiedSpec:
    error_id: str
    name_en: str
    name_zh: str
    ability: str
    fault_side: str
    interaction: str
    definition: str
    positive_evidence: tuple[str, ...]
    exclusions: tuple[str, ...]
    supported_modes: tuple[str, ...] = ("direct_action", "code_as_policy")


def _is_high_signal_cap_step(
    step: Mapping[str, Any],
    calls: list[Any],
    obs: list[Any],
    compaction_sids: set[int | str],
) -> bool:
    if step.get("step_id") in compaction_sids:
        return True
    if any(isinstance(o, Mapping) and o.get("is_error") for o in obs):
        return True
    for c in calls:
        txt = str(c).lower()
        if any(k in txt for k in _CONTROL_CALL_KEYWORDS):
            return True
    return False


def _compact_embodied_view(item: Mapping[str, Any], *, max_step_chars: int = 2400) -> dict[str, Any]:
    """Build a focused, token-efficient trajectory view tailored to embodied RUA traces.

    For long Code-as-Policy trajectories (> 45 steps), keeps full detail on initial turns,
    final turns, and high-signal error/control/compaction turns while compacting middle steps.
    """
    mode = detect_embodied_mode(item)
    steps = get_steps(item)
    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    compaction_sids = {
        ce.get("step_id") for ce in (meta.get("compaction_events") or []) if isinstance(ce, Mapping)
    }
    out_steps: list[dict[str, Any]] = []
    long_mode = (mode == "code_as_policy") and (len(steps) > 45)

    for idx, s in enumerate(steps):
        sid = step_id_of(s, idx)
        ev = normalize_step_events(s, step_index=idx)
        obs = ev.get("observations") or []
        calls = ev.get("calls") or []
        is_edge = (idx < 4) or (idx >= len(steps) - 15)
        high_sig = is_edge or _is_high_signal_cap_step(s, calls, obs, compaction_sids)
        rc_lim = max_step_chars if (not long_mode or high_sig) else 450
        call_lim = 1200 if (not long_mode or high_sig) else 320
        obs_lim = 1200 if (not long_mode or high_sig) else 320

        if len(calls) > 6:
            def _call_prio(c: Any) -> int:
                t = str(c).lower()
                return 0 if any(k in t for k in _CONTROL_CALL_KEYWORDS) else 1
            calls_kept = sorted(calls, key=_call_prio)[:6]
        else:
            calls_kept = calls

        entry: dict[str, Any] = {
            "step_id": sid,
            "reasoning_content": project_value(step_reasoning(s), rc_lim),
            "assistant_content": project_value(step_assistant_text(s), 1200 if (not long_mode or high_sig) else 400),
        }
        if idx == 0 and s.get("user_content"):
            entry["user_content"] = project_value(s.get("user_content"), 2500)
        elif s.get("user_content") and mode == "direct_action":
            entry["user_content"] = project_value(s.get("user_content"), 600)

        if calls_kept:
            entry["tool_calls"] = [project_value(c, call_lim) for c in calls_kept]
        if obs:
            obs_kept = sorted(obs, key=lambda o: 0 if (isinstance(o, Mapping) and o.get("is_error")) else 1)[:6] if len(obs) > 6 else obs
            entry["observations"] = [project_value(o, obs_lim) for o in obs_kept]
        out_steps.append(entry)

    return {
        "task_id": item.get("task_id"),
        "embodied_mode": mode,
        "task_instruction": extract_task_instruction(item),
        "episode_success": episode_succeeded(item),
        "status": item.get("status"),
        "meta": {
            k: v
            for k, v in meta.items()
            if k in ("robot_type", "suite", "task", "reason", "end_reason", "parse_error", "control_steps", "executed_env_steps", "source")
        },
        "total_steps": len(steps),
        "steps": out_steps,
    }


def _build_embodied_llm_prompt(spec: EmbodiedSpec) -> str:
    pos = "\n".join(f"- {x}" for x in spec.positive_evidence)
    exc = "\n".join(f"- {x}" for x in spec.exclusions)
    return f"""You are an expert embodied-AI robotics trajectory evaluator diagnosing ONLY the failure mode below.
This evaluator supports BOTH Direct-Action RUA trajectories (JSON delta arm/gripper actions) and Code-as-Policy trajectories (Python/Bash scripts controlling a robot service).

Failure mode: {spec.name_en} / {spec.name_zh}
Fault side: {spec.fault_side}
Interaction: {spec.interaction}

Definition:
{spec.definition}

Positive evidence must establish:
{pos}

Do NOT flag:
{exc}

Verdict and Severity Policy (IMPORTANT):
- Flag ANY evidence-backed occurrence of this error even if the trajectory ultimately succeeded and recovered later.
- Assign severity strictly from:
  - "none": when detected=false
  - "minor_recovered": isolated 1-step or low-cost slip that was quickly recovered without major thrashing
  - "major_inefficiency": repeated failed cycles, strategy stagnation, or costly wasted effort (>= 2-3 wasted steps) even if the task eventually succeeded
  - "critical_failure": directly caused task failure, timeout, failed check, or remained unrecovered at episode end
- Set recovered=true if the agent subsequently recovered from this error and completed the subtask/task, else false (null when detected=false).
- Only populate missing_evidence when applicability="insufficient_evidence". If applicability="applicable" and detected=true, leave missing_evidence as [].
- List exact integer step_ids in evidence_steps (1-to-1 aligned with evidence).

Return exactly one JSON object:
{{
  "applicability": "applicable"|"not_applicable"|"insufficient_evidence",
  "detected": true|false,
  "confidence": 0.0-1.0,
  "severity": "none"|"minor_recovered"|"major_inefficiency"|"critical_failure",
  "recovered": true|false|null,
  "evidence_steps": [integer],
  "evidence": ["one concise factual sentence tied to the corresponding step_id"],
  "reason": "concise synthesis explaining verdict and severity",
  "missing_evidence": []
}}"""


class EmbodiedLLMAnalyzer(BaseAnalyzer):
    spec: EmbodiedSpec

    def __init__(self, client: LLMClient | None = None):
        self._client = client

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        spec = cls.__dict__.get("spec")
        if isinstance(spec, EmbodiedSpec):
            cls.name = spec.error_id

    @property
    def client(self) -> LLMClient:
        if self._client is None:
            self._client = LLMClient()
        return self._client

    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        spec = self.spec
        mode = detect_embodied_mode(item)
        if mode not in spec.supported_modes:
            return build_embodied_result(
                error_id=spec.error_id,
                name_en=spec.name_en,
                name_zh=spec.name_zh,
                ability=spec.ability,
                fault_side=spec.fault_side,
                interaction=spec.interaction,
                applicability="not_applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason=f"Analyzer applies to {spec.supported_modes}, but trajectory mode is {mode!r}.",
                embodied_mode=mode,
            )

        steps = get_steps(item)
        valid_steps = {str(step_id_of(s, i)): step_id_of(s, i) for i, s in enumerate(steps)}
        view = _compact_embodied_view(item)
        raw = await self.client.achat_json(
            system=_build_embodied_llm_prompt(spec),
            user=json.dumps(view, ensure_ascii=False),
        )
        verdict = normalize_llm_embodied_verdict(raw, valid_steps, episode_ok=episode_succeeded(item))
        return build_embodied_result(
            error_id=spec.error_id,
            name_en=spec.name_en,
            name_zh=spec.name_zh,
            ability=spec.ability,
            fault_side=spec.fault_side,
            interaction=spec.interaction,
            applicability=verdict["applicability"],
            detected=verdict["detected"],
            confidence=verdict["confidence"],
            severity=verdict["severity"],
            recovered=verdict["recovered"],
            evidence_steps=verdict["evidence_steps"],
            evidence=verdict["evidence"],
            reason=verdict["reason"],
            missing_evidence=verdict["missing_evidence"],
            embodied_mode=mode,
        )


@register
class EmbodiedCoordinateFrameErrorAnalyzer(EmbodiedLLMAnalyzer):
    route_rule = RouteRule(always=True)
    spec = EmbodiedSpec(
        error_id="embodied_coordinate_frame_error",
        name_en="Coordinate Frame & Sign Mapping Error",
        name_zh="具身坐标系与符号映射错误",
        ability="Spatial & Kinematic Grounding",
        fault_side="model",
        interaction="Camera/Base Frame Reasoning -> Action",
        definition=(
            "The agent mis-maps between camera image coordinates (u, v / depth), rotated wrist-camera frames "
            "(e.g., after a yaw/roll rotation), and robot base/world coordinates (x, y, z, roll, pitch, yaw), "
            "or mixes physical units (cm vs m, deg vs rad), causing motion in the wrong direction or wrong axis."
        ),
        positive_evidence=(
            "The agent moves away from the stated target because of an inverted axis sign (+x/-x, +y/-y, +z/-z) or wrong axis swap.",
            "After a wrist yaw/orientation change, the agent applies the pre-rotation pixel-to-base mapping and moves the wrong way.",
            "In Code-as-Policy, a script applies an inverted camera-to-world transform, swapped XY axes, or wrong unit conversion (m vs cm, rad vs deg).",
        ),
        exclusions=(
            "Normal small visual-servoing overshoots of 1-3 cm in the correct general direction.",
            "A pure typing slip in magnitude (e.g., writing -2 instead of -28 with the right sign), which belongs to CoT-Action Parameter Mismatch.",
            "Cases where the agent explicitly updates its mapping for rotated yaw and moves in the right direction.",
        ),
    )


@register
class EmbodiedGraspStrategyStagnationAnalyzer(EmbodiedLLMAnalyzer):
    route_rule = RouteRule(always=True)
    spec = EmbodiedSpec(
        error_id="embodied_grasp_strategy_stagnation",
        name_en="Grasp / Manipulation Strategy Stagnation",
        name_zh="抓取与操作策略停滞",
        ability="Closed-Loop Strategy Adaptation",
        fault_side="model",
        interaction="Model Planning <-> Physical Feedback",
        definition=(
            "After repeated failed physical interactions (e.g., >= 3 failed grasps, repeated collision stops at the same "
            "obstacle height, or repeatedly pushing/sliding without achieving the geometric goal), the agent keeps "
            "re-running essentially the same failed manipulation strategy with minor parameter tweaks instead of "
            "switching strategy (changing grasp point/orientation/yaw, approaching from another side, clearing obstacles, or rethinking the control algorithm)."
        ),
        positive_evidence=(
            "At least 3 consecutive attempts repeat the same blocked or slipping manipulation approach (e.g., descending straight onto the top of an object at the same z collision height and lifting empty).",
            "In Code-as-Policy, repeatedly tweaking constants in a fundamentally broken grasp/push script >= 3 times without diagnosing the physical failure mode or changing strategy.",
        ),
        exclusions=(
            "A single retry after one unexpected slip that succeeds on the second attempt.",
            "Normal multi-step incremental approach toward a target when each step makes steady spatial progress without repeated failures.",
        ),
    )


@register
class EmbodiedPhysicalPreconditionErrorAnalyzer(EmbodiedLLMAnalyzer):
    route_rule = RouteRule(always=True)
    spec = EmbodiedSpec(
        error_id="embodied_physical_precondition_error",
        name_en="Physical Precondition & Subgoal Ordering Error",
        name_zh="物理前置条件与子目标顺序错误",
        ability="Physical Task Planning",
        fault_side="model",
        interaction="Task Subgoal Planning -> Physical Action",
        definition=(
            "The agent attempts a physical manipulation action before establishing a required physical precondition, "
            "or executes subgoals in a physically destructive/invalid order."
        ),
        positive_evidence=(
            "Translating horizontally across the table while holding/touching an object without lifting clear first, causing collision or knock-over.",
            "Attempting to place an object into a closed drawer/cabinet/box or onto an unready target before opening/preparing it.",
            "Attempting to lift/carry an object without closing the gripper, or attempting to grasp while gripper is closed, or commanding dual arms into mutual interference.",
            "Forgetting a mandatory final precondition stated in the instruction (e.g., failing to reset robot arm / release gripper / turn off/on switch when required).",
        ),
        exclusions=(
            "Valid exploratory probing or careful pre-grasp alignment at safe height.",
            "Benign ordering choices between two independent subgoals where either order is physically valid.",
        ),
    )


@register
class EmbodiedCodeControlDefectAnalyzer(EmbodiedLLMAnalyzer):
    route_rule = RouteRule(requires=("tool_calls", "code_execution"))
    spec = EmbodiedSpec(
        error_id="embodied_code_control_defect",
        name_en="Embodied Code-as-Policy Control Defect",
        name_zh="具身控制代码缺陷",
        ability="Code-as-Policy Engineering",
        fault_side="model",
        interaction="Agent Code -> Robot Control Service",
        supported_modes=("code_as_policy",),
        definition=(
            "In Code-as-Policy trajectories, the agent writes defective robotics perception or control code that degrades "
            "manipulation reliability or wastes substantial turn/token budget."
        ),
        positive_evidence=(
            "Executing long blind open-loop waypoint sequences without intermediate visual/proprioception verification or contact handling.",
            "Buggy perception/segmentation/mask/depth-projection scripts (e.g., wrong color threshold, selecting robot arm instead of target object, ignoring NaN/zero depth) used directly for control without fixing.",
            "Excessive redundant boilerplate or repeated environment-probing scripts burning many turns before executing meaningful robot control.",
            "Calling robot service APIs with invalid parameters, missing reset/finalize calls, or mishandling IK/collision failure returns.",
        ),
        exclusions=(
            "Normal initial one-time reading of robot client documentation and initial scene inspection.",
            "Minor shell typos immediately fixed in 1 step with negligible impact on task outcome.",
        ),
    )


@register
class EmbodiedAffordanceMechanismErrorAnalyzer(EmbodiedLLMAnalyzer):
    route_rule = RouteRule(always=True)
    spec = EmbodiedSpec(
        error_id="embodied_affordance_mechanism_error",
        name_en="Object Affordance & Interaction Mechanism Error",
        name_zh="物体可供性与交互机制误判",
        ability="Physical Affordance & Mechanism Reasoning",
        fault_side="model",
        interaction="Model Affordance Reasoning -> Physical Object Mechanism",
        definition=(
            "The agent misunderstands the physical affordance or mechanical operating principle of an object, fixture, "
            "or tool—attempting an interaction type incompatible with how the mechanism actually works "
            "(e.g., pressing down on a stove burner coil instead of turning the stove knob; pushing a drawer/door "
            "that must be pulled via its handle; attempting to pinch a solid flat face instead of a graspable handle/rim; "
            "or actuating an articulated joint along a locked degree of freedom)."
        ),
        positive_evidence=(
            "CoT and actions repeatedly apply the wrong physical mechanism (e.g., pressing down on the burner coil to turn on the stove instead of grasping/rotating the stove knob).",
            "Attempting to actuate an articulated fixture (knob, switch, drawer, door, faucet) along a locked/wrong DOF (pushing when rotation or pulling is required).",
            "Repeatedly targeting a non-graspable/wrong affordance part of an object or tool when a distinct operable affordance (knob, handle, edge) is required by the task.",
        ),
        exclusions=(
            "Correct physical mechanism/affordance paired with pure spatial alignment offset or gripper-width slip (belongs to Visual Grounding Error or Grasp Strategy Stagnation).",
            "Pure coordinate sign inversion or unit conversion bug (belongs to Coordinate Frame Error).",
            "A single brief exploratory touch followed immediately by switching to the correct mechanism.",
        ),
    )
