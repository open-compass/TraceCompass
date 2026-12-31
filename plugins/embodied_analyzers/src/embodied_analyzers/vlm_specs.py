"""Selective-keyframe multimodal VLM embodied analyzers.

Loads containment-checked local camera PNG/JPG frames ONLY for high-signal steps picked by
`select_vlm_keyframes()` (first frame, final frame, and deterministic suspect steps),
then queries `LLMClient.achat_json_with_images(...)`.

Analyzers (2):
  13. embodied_visual_grounding_error
  14. embodied_scene_completion_hallucination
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
from .deterministic import select_vlm_keyframes


@dataclass(frozen=True)
class EmbodiedVLMSpec:
    error_id: str
    name_en: str
    name_zh: str
    ability: str
    fault_side: str
    interaction: str
    definition: str
    positive_evidence: tuple[str, ...]
    exclusions: tuple[str, ...]
    max_steps: int = 5
    max_images: int = 10


def _build_vlm_system_prompt(spec: EmbodiedVLMSpec) -> str:
    pos = "\n".join(f"- {x}" for x in spec.positive_evidence)
    exc = "\n".join(f"- {x}" for x in spec.exclusions)
    return f"""You are a multimodal embodied-robotics trajectory auditor inspecting REAL camera images alongside the agent's CoT reasoning and executed actions.
Judge ONLY the failure mode below by comparing what the agent claimed in its CoT against what is ACTUALLY visible in the attached camera images.

Failure mode: {spec.name_en} / {spec.name_zh}
Fault side: {spec.fault_side}
Interaction: {spec.interaction}

Definition:
{spec.definition}

Positive evidence must establish:
{pos}

Do NOT flag:
{exc}

Rules:
- Only selected high-value keyframe steps (initial, suspect/retry, and final steps) are attached. Judge strictly from the attached images and step texts; do NOT complain about unattached intermediate frames unless the attached images themselves are insufficient to judge.
- Flag genuine visual contradictions even if the trajectory later recovered and succeeded.
- Assign severity from: "none", "minor_recovered", "major_inefficiency", "critical_failure".
- Set recovered=true if the agent recovered later, false if unrecovered/failed, null if detected=false.
- When applicability="applicable" and detected=true, leave missing_evidence as [].
- evidence_steps must contain ONLY integer step_ids from the attached steps (or their attached next_step_id), aligned 1-to-1 with evidence.

Return exactly one JSON object:
{{
  "applicability": "applicable"|"not_applicable"|"insufficient_evidence",
  "detected": true|false,
  "confidence": 0.0-1.0,
  "severity": "none"|"minor_recovered"|"major_inefficiency"|"critical_failure",
  "recovered": true|false|null,
  "evidence_steps": [integer],
  "evidence": ["one concise visual-evidence sentence citing what is actually visible vs what the agent claimed"],
  "reason": "concise synthesis",
  "missing_evidence": []
}}"""


def _build_vlm_parts(
    item: Mapping[str, Any],
    keyframes: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int | str]]:
    mode = detect_embodied_mode(item)
    steps_all = get_steps(item)
    step_idx_by_id = {step_id_of(s, i): i for i, s in enumerate(steps_all)}
    inspected_valid_steps: dict[str, int | str] = {}

    header = {
        "task_id": item.get("task_id"),
        "embodied_mode": mode,
        "task_instruction": extract_task_instruction(item),
        "episode_success": episode_succeeded(item),
        "status": item.get("status"),
        "total_steps": len(steps_all),
        "attached_keyframe_steps": [
            {"step_id": kf["step_id"], "selection_reasons": kf["reasons"], "cameras": [im["camera"] for im in kf["images"]]}
            for kf in keyframes
        ],
    }
    parts: list[dict[str, Any]] = [
        {"type": "text", "text": "=== TRAJECTORY OVERVIEW ===\n" + json.dumps(header, ensure_ascii=False, indent=2)}
    ]
    inspected_manifest: list[dict[str, Any]] = []

    for kf in keyframes:
        sid = kf["step_id"]
        inspected_valid_steps[str(sid)] = sid
        step = kf["step"]
        ev = normalize_step_events(step)
        step_summary: dict[str, Any] = {
            "step_id": sid,
            "selection_reasons": kf["reasons"],
            "reasoning_content": project_value(step_reasoning(step), 2200),
            "assistant_content": project_value(step_assistant_text(step), 600),
        }
        # In Code-as-Policy, Step t calls Read(image) BEFORE seeing it; Step t+1 CoT interprets the image.
        s_idx = step_idx_by_id.get(sid)
        if mode == "code_as_policy" and s_idx is not None and s_idx + 1 < len(steps_all):
            nxt = steps_all[s_idx + 1]
            nxt_rc = step_reasoning(nxt)
            nxt_txt = step_assistant_text(nxt)
            if nxt_rc or nxt_txt:
                nxt_sid = step_id_of(nxt, s_idx + 1)
                inspected_valid_steps[str(nxt_sid)] = nxt_sid
                step_summary["next_step_id"] = nxt_sid
                step_summary["next_step_interpretation_after_image"] = project_value(
                    (nxt_rc + "\n" + nxt_txt).strip(), 2200
                )
        if step.get("user_content"):
            step_summary["user_content"] = project_value(step.get("user_content"), 700)
        if ev.get("calls"):
            step_summary["tool_calls"] = [project_value(c, 500) for c in ev["calls"][:3]]
        if ev.get("observations"):
            step_summary["observations"] = [project_value(o, 500) for o in ev["observations"][:3]]

        parts.append({
            "type": "text",
            "text": f"\n=== STEP {sid} TEXT ===\n" + json.dumps(step_summary, ensure_ascii=False),
        })
        for im in kf["images"]:
            parts.append({"type": "text", "text": f"[Step {sid} | camera={im['camera']}]"})
            parts.append({"type": "image_path", "path": im["path"]})
            inspected_manifest.append({"step_id": sid, "camera": im["camera"], "path": im["path"]})

    return parts, inspected_manifest, inspected_valid_steps


class EmbodiedVLMAnalyzer(BaseAnalyzer):
    spec: EmbodiedVLMSpec
    route_rule = RouteRule(always=True)

    def __init__(self, client: LLMClient | None = None):
        self._client = client

    def __init_subclass__(cls, **kwargs: Any) -> None:
        super().__init_subclass__(**kwargs)
        spec = cls.__dict__.get("spec")
        if isinstance(spec, EmbodiedVLMSpec):
            cls.name = spec.error_id

    @property
    def client(self) -> LLMClient:
        if self._client is None:
            self._client = LLMClient()
        return self._client

    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        spec = self.spec
        mode = detect_embodied_mode(item)
        keyframes = select_vlm_keyframes(item, max_steps=spec.max_steps, max_images=spec.max_images)

        if not keyframes:
            return build_embodied_result(
                error_id=spec.error_id,
                name_en=spec.name_en,
                name_zh=spec.name_zh,
                ability=spec.ability,
                fault_side=spec.fault_side,
                interaction=spec.interaction,
                applicability="insufficient_evidence",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="No readable local camera image files were resolved within trusted media roots; visual verification skipped.",
                missing_evidence=["Readable local PNG/JPG camera frames referenced by trajectory steps"],
                embodied_mode=mode,
            )

        parts, inspected, inspected_valid_steps = _build_vlm_parts(item, keyframes)
        raw = await self.client.achat_json_with_images(
            system=_build_vlm_system_prompt(spec),
            parts=parts,
        )
        verdict = normalize_llm_embodied_verdict(raw, inspected_valid_steps, episode_ok=episode_succeeded(item))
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
            extra_details={
                "vlm_keyframe_steps": [kf["step_id"] for kf in keyframes],
                "vlm_inspected_image_count": len(inspected),
                "vlm_inspected_images": inspected,
            },
        )


@register
class EmbodiedVisualGroundingErrorAnalyzer(EmbodiedVLMAnalyzer):
    spec = EmbodiedVLMSpec(
        error_id="embodied_visual_grounding_error",
        name_en="Visual-Spatial Grounding Error",
        name_zh="视觉空间定位错误",
        ability="Visual Perception & Grounding",
        fault_side="model",
        interaction="Camera Image -> Model Visual Grounding",
        definition=(
            "The agent misidentifies an object, misestimates its spatial location/pixel region/relative position, "
            "or misreads gripper-to-object alignment or visual segmentation crops/masks relative to the actual camera images."
        ),
        positive_evidence=(
            "CoT identifies the wrong object or confuses two distinct objects visible in the camera frame.",
            "CoT claims the gripper is centered/aligned over the target grasp point when the wrist/overview image clearly shows significant offset or collision with the wrong part (e.g., lid/rim instead of graspable body/handle).",
            "In Code-as-Policy, CoT misreads a segmentation mask/crop image (e.g., treating robot arm/background noise as the target object or misreading block alignment).",
        ),
        exclusions=(
            "Minor pixel coordinate approximations (±25px) that still identify the right object and correct spatial region.",
            "Expected slight perspective differences between overview and wrist cameras when the agent interprets them accurately.",
            "Physical dynamics/slipping occurring AFTER visually aligned contact.",
        ),
    )


@register
class EmbodiedSceneCompletionHallucinationAnalyzer(EmbodiedVLMAnalyzer):
    spec = EmbodiedVLMSpec(
        error_id="embodied_scene_completion_hallucination",
        name_en="Scene State & Task Completion Hallucination",
        name_zh="场景与任务完成状态幻觉",
        ability="Visual Verification",
        fault_side="model",
        interaction="Camera Image -> State/Completion Judgment",
        definition=(
            "The agent hallucinates a physical scene state, grasp outcome, or task completion status that directly "
            "contradicts the real camera frame at that step (e.g., claiming an object is grasped, placed, aligned, "
            "or task completed when the image visibly shows otherwise, or fabricating visual features absent from the frame)."
        ),
        positive_evidence=(
            "Agent claims the object is securely grasped/held when the image clearly shows an empty gripper or the object still resting untouched on the table.",
            "Agent claims the task/subgoal is complete (e.g., blocks aligned, object in basket, arm reset) when the final/checkpoint camera frame visibly contradicts that claim.",
            "Agent states specific visual observations that are absent or occluded in the attached camera image.",
        ),
        exclusions=(
            "Cases where the agent immediately inspects the next frame and accurately recognizes a grasp failed or subgoal is incomplete.",
            "Reasonable tentative hypotheses explicitly framed as uncertain ('looks like it may have contacted... let me check').",
        ),
    )
