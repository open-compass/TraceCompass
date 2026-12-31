"""Unit tests for embodied_analyzers converter, deterministic detectors, routing, security, and VLM/LLM plumbing."""
from __future__ import annotations

import asyncio
import json
import os
import struct
import zlib
from pathlib import Path
from typing import Any

import pytest

pytest.importorskip("embodied_analyzers")

from embodied_analyzers import (
    EMBODIED_ANALYZER_IDS,
    EmbodiedActionProtocolOrBudgetFailureAnalyzer,
    EmbodiedAffordanceMechanismErrorAnalyzer,
    EmbodiedCodeControlDefectAnalyzer,
    EmbodiedContactStallLoopAnalyzer,
    EmbodiedCoordinateFrameErrorAnalyzer,
    EmbodiedCotActionMismatchAnalyzer,
    EmbodiedCotReasoningDegeneracyAnalyzer,
    EmbodiedExecutionBudgetOrFinalizationFailureAnalyzer,
    EmbodiedHarnessContextCollapseAnalyzer,
    EmbodiedKinematicDivergenceAnalyzer,
    EmbodiedVisualGroundingErrorAnalyzer,
    select_vlm_keyframes,
)
from embodied_analyzers.common import (
    extract_step_images,
    is_end_protocol_call,
    normalize_llm_embodied_verdict,
    resolve_media_path,
)
from embodied_analyzers.converter import convert_any, main as converter_main


def _write_tiny_png(path: Path, rgb: tuple[int, int, int] = (255, 0, 0)) -> Path:
    def chunk(tag: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + tag + data + struct.pack(">I", zlib.crc32(tag + data) & 0xFFFFFFFF)

    ihdr = struct.pack(">IIBBBBB", 4, 4, 8, 2, 0, 0, 0)
    px = bytes(rgb)
    raw = b"".join(b"\x00" + px * 4 for _ in range(4))
    png = b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", ihdr) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b"")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(png)
    return path


def _make_direct_action_attempt(
    steps_spec: list[dict[str, Any]],
    *,
    correct: bool | None = True,
    dual_arm: bool = False,
    media_root: Path | None = None,
    source: str = "direct_action",
) -> dict[str, Any]:
    steps = []
    for idx, sp in enumerate(steps_spec, 1):
        obs_state = steps_spec[idx]["state"] if idx < len(steps_spec) else None
        if obs_state is not None:
            obs_txt = json.dumps(obs_state) + "\n\nThe current camera frames follow."
        elif correct is True:
            obs_txt = "Action executed; episode terminated with task_success=True."
        elif correct is False:
            obs_txt = "Action executed; episode terminated with task_success=False."
        else:
            obs_txt = "Action executed; episode ended."
        step: dict[str, Any] = {
            "step_id": idx,
            "assistant_content": {
                "content": f"```json\n{json.dumps(sp['action'])}\n```",
                "reasoning_content": sp.get("rc", ""),
                "tool_calls": [
                    {
                        "id": f"act_{idx}",
                        "type": "function",
                        "function": {"name": "robot_action", "arguments": sp["action"]},
                    }
                ],
            },
            "observation": [{"tool_call_id": f"act_{idx}", "name": "robot_action", "content": obs_txt}],
            "media": sp.get("media", []),
        }
        if idx == 1:
            step["user_content"] = json.dumps(sp["state"]) + "\n\nThe current camera frames follow."
        steps.append(step)
    meta: dict[str, Any] = {
        "embodied_mode": "direct_action",
        "robot_type": "dual_arm" if dual_arm else "single_arm",
        "source": source,
    }
    if media_root is not None:
        meta["media_root"] = str(media_root.resolve())
    return {
        "task_id": "test_direct",
        "attempt_id": "1",
        "correct": correct,
        "meta": meta,
        "trajectory": {"schema_version": "ACTF_v1.0", "steps": steps},
    }


def test_converter_direct_action_dual_arm_and_optional_outcome(tmp_path: Path) -> None:
    img1 = _write_tiny_png(tmp_path / "media" / "f1.png")
    img2 = _write_tiny_png(tmp_path / "media" / "f2.png")

    # 1. Multimodal content blocks format with unknown outcome (no success field -> stays None)
    tr_record = {
        "sample_id": "teacher-000099",
        "suite": "libero_spatial",
        "task_id": 3,
        "messages": [
            {"role": "system", "content": "You are controlling a robot using delta actions."},
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": '{"arm": {"x": 40, "y": 0, "z": 25}, "gripper": {"width": 8.0}}'},
                    {"type": "text", "text": "[agentview]"},
                    {"type": "image", "path": "media/f1.png"},
                ],
            },
            {
                "role": "assistant",
                "reasoning_content": "Let me understand the task: pick milk.",
                "content": '```json\n{"arm": {"x": 0, "y": 5, "z": 0}, "gripper": {"width": 0}}\n```',
            },
        ],
    }
    tr_file = tmp_path / "data" / "train.jsonl"
    tr_file.parent.mkdir(parents=True, exist_ok=True)
    tr_file.write_text(json.dumps(tr_record) + "\n", encoding="utf-8")
    atts = convert_any(tr_file)
    assert len(atts) == 1
    assert atts[0]["meta"]["embodied_mode"] == "direct_action"
    assert atts[0]["meta"]["robot_type"] == "single_arm"
    assert atts[0]["correct"] is None
    assert "task_success=True" not in atts[0]["trajectory"]["steps"][0]["observation"][0]["content"]
    assert atts[0]["trajectory"]["steps"][0]["media"][0]["path"] == str(img1.resolve())

    # 2. Dual-arm flat-image `<think>` format
    d2t_record = {
        "episode_id": "robodojo__align__001",
        "source": "robodojo",
        "instruction": "align blocks",
        "success": True,
        "images": [str(img1), str(img2)],
        "messages": [
            {"role": "system", "content": "You are controlling a robot."},
            {
                "role": "user",
                "content": '{"left_arm": {"x": 25, "y": 30, "z": 15}, "right_arm": {"x": 25, "y": -30, "z": 15}, "left_gripper": {"width": 8.8}, "right_gripper": {"width": 8.8}}\n[head]<image>[left_wrist]<image>',
            },
            {
                "role": "assistant",
                "content": '<think>\nPlan with left arm.\n</think>\n```json\n{"left_arm": {"x": 2, "y": 0, "z": 0}, "right_arm": {"x": 0, "y": 0, "z": 0}, "left_gripper": {"width": 0}, "right_gripper": {"width": 0}}\n```',
            },
        ],
    }
    d2t_file = tmp_path / "d2t.json"
    d2t_file.write_text(json.dumps(d2t_record), encoding="utf-8")
    atts2 = convert_any(d2t_file)
    assert atts2[0]["meta"]["robot_type"] == "dual_arm"
    assert atts2[0]["correct"] is True
    assert atts2[0]["trajectory"]["steps"][0]["assistant_content"]["reasoning_content"] == "Plan with left arm."
    assert len(atts2[0]["trajectory"]["steps"][0]["media"]) == 2

    # 3. Direct-action record declaring robot_action tool is NOT misclassified as Code-as-Policy
    da_with_tool = {
        "sample_id": "da_tool_01",
        "tools": [{"type": "function", "function": {"name": "robot_action"}}],
        "messages": [
            {"role": "user", "content": '{"arm": {"x": 40, "y": 0, "z": 25}, "gripper": {"width": 8.0}}'},
            {"role": "assistant", "content": '```json\n{"arm": {"x": 1, "y": 0, "z": 0}, "gripper": {"width": 0}}\n```'},
        ],
    }
    da_file = tmp_path / "da_tool.json"
    da_file.write_text(json.dumps(da_with_tool), encoding="utf-8")
    assert convert_any(da_file)[0]["meta"]["embodied_mode"] == "direct_action"


def test_converter_code_as_policy_episode_and_sft(tmp_path: Path) -> None:
    ep = tmp_path / "base__align_blocks__L2__T08"
    img = _write_tiny_png(ep / "agent_media" / "runs" / "init" / "cam_head.png")
    (ep / "episode.json").write_text(json.dumps({"success": False, "reason": "failed_check", "task": "align_blocks", "control_steps": 12}))
    t1 = {
        "turn": 1,
        "is_main": True,
        "incoming_results": [{"kind": "user_text", "text": "# RoboDojo align_blocks\n**Task:** Align 3 blocks."}],
        "response": {
            "content": [
                {"type": "thinking", "thinking": "Inspect camera image."},
                {"type": "tool_use", "id": "u1", "name": "Read", "input": {"file_path": "/tmp/run/app/runs/init/cam_head.png"}},
            ]
        },
    }
    t2 = {
        "turn": 2,
        "is_main": True,
        "incoming_results": [{"kind": "tool_result", "tool_use_id": "u1", "tool_name": "Read", "file_path": "/tmp/run/app/runs/init/cam_head.png", "is_error": False, "text": "image read"}],
        "response": {"content": [{"type": "thinking", "thinking": "Done."}, {"type": "text", "text": "Finished."}]},
    }
    (ep / "proxy_trace.jsonl").write_text(json.dumps(t1) + "\n" + json.dumps(t2) + "\n")
    atts = convert_any(ep)
    assert len(atts) == 1
    assert atts[0]["meta"]["embodied_mode"] == "code_as_policy"
    assert atts[0]["correct"] is False
    assert atts[0]["trajectory"]["steps"][0]["media"][0]["path"] == str(img.resolve())

    # Code-as-Policy SFT preserves explicit success=False and tool observation is_error/exit_code
    sft_rec = {
        "episode_id": "cap_sft_fail_01",
        "success": False,
        "tools": [{"type": "function", "function": {"name": "Bash"}}],
        "messages": [
            {"role": "user", "content": "Align blocks."},
            {
                "role": "assistant",
                "content": "Running command.",
                "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "Bash", "arguments": {"command": "python move.py"}}}],
            },
            {"role": "tool", "tool_call_id": "c1", "name": "Bash", "is_error": True, "exit_code": 2, "content": "SyntaxError"},
        ],
    }
    sft_file = tmp_path / "cap_sft.json"
    sft_file.write_text(json.dumps(sft_rec), encoding="utf-8")
    sft_att = convert_any(sft_file)[0]
    assert sft_att["meta"]["embodied_mode"] == "code_as_policy"
    assert sft_att["correct"] is False
    obs0 = sft_att["trajectory"]["steps"][0]["observation"][0]
    assert obs0["is_error"] is True
    assert obs0["exit_code"] == 2


def test_converter_round_trip_malformed_json_and_cli_safety(tmp_path: Path) -> None:
    # Concatenated JSON & unclosed fence must preserve raw args and be caught by protocol analyzer
    for bad_body in (
        '```json\n{"arm": {"x": 1}}{"arm": {"x": 2}}\n```',
        '```json\n{"arm": {"x": 1}, "gripper": {"width": 0}',
    ):
        rec = {
            "sample_id": "bad_roundtrip",
            "success": False,
            "messages": [
                {"role": "user", "content": '{"arm": {"x": 40, "y": 0, "z": 25}, "gripper": {"width": 8.0}}'},
                {"role": "assistant", "content": bad_body},
            ],
        }
        p = tmp_path / "bad.json"
        p.write_text(json.dumps(rec), encoding="utf-8")
        att = convert_any(p)[0]
        args = att["trajectory"]["steps"][0]["assistant_content"]["tool_calls"][0]["function"]["arguments"]
        assert isinstance(args, str)
        res = asyncio.run(EmbodiedActionProtocolOrBudgetFailureAnalyzer().analyze(att))
        assert res.details["detected"] is True

    # CLI disambiguates duplicate task_ids, guards existing files, and refuses overwriting input
    dup_in = tmp_path / "dups.jsonl"
    rec_a = {"sample_id": "same_id", "messages": [{"role": "user", "content": "hi"}, {"role": "assistant", "content": "{}"}]}
    dup_in.write_text(json.dumps(rec_a) + "\n" + json.dumps(rec_a) + "\n", encoding="utf-8")

    out_dir = tmp_path / "converted"
    converter_main(["-i", str(dup_in), "-o", str(out_dir)])
    assert (out_dir / "same_id.json").is_file()
    assert (out_dir / "same_id__2.json").is_file()

    # Refuses overwriting existing directory outputs without --overwrite
    with pytest.raises(SystemExit, match="already exists"):
        converter_main(["-i", str(dup_in), "-o", str(out_dir)])

    # Succeeds with --overwrite
    converter_main(["-i", str(dup_in), "-o", str(out_dir), "--overwrite"])

    # Refuses overwriting input source even with --overwrite
    with pytest.raises(SystemExit, match="Refusing to overwrite input"):
        converter_main(["-i", str(dup_in), "-o", str(dup_in), "--overwrite"])


def test_media_containment_blocks_symlinks_traversal_cwd_and_untrusted_root(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    trusted = tmp_path / "trusted"
    outside = tmp_path / "outside"
    inside_png = _write_tiny_png(trusted / "inside.png")
    outside_png = _write_tiny_png(outside / "secret.png")
    disguised_png = trusted / "fake.png"
    disguised_png.write_text("not a real png file", encoding="utf-8")

    symlink_escape = trusted / "escape.png"
    symlink_escape.symlink_to(outside_png)

    # Inside real PNG resolves; symlink escape, traversal, and disguised non-image are rejected
    assert resolve_media_path("inside.png", media_root=trusted) == str(inside_png.resolve())
    assert resolve_media_path("escape.png", media_root=trusted) is None
    assert resolve_media_path("../outside/secret.png", media_root=trusted) is None
    assert resolve_media_path("fake.png", media_root=trusted) is None

    # No CWD fallback when media_root is unset and TRACECOMPASS_TRUSTED_MEDIA_ROOT is unset
    monkeypatch.delenv("TRACECOMPASS_TRUSTED_MEDIA_ROOT", raising=False)
    monkeypatch.chdir(trusted)
    assert resolve_media_path("inside.png", media_root=None) is None

    # TRACECOMPASS_TRUSTED_MEDIA_ROOT overrides untrusted meta.media_root
    monkeypatch.setenv("TRACECOMPASS_TRUSTED_MEDIA_ROOT", str(trusted))
    untrusted_attempt = _make_direct_action_attempt(
        [{"state": {"arm": {"x": 40, "y": 0, "z": 25}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}}, "media": [{"camera": "c", "path": str(outside_png)}]}],
        media_root=outside,
    )
    assert extract_step_images(untrusted_attempt["trajectory"]["steps"][0], untrusted_attempt) == []

    trusted_attempt = _make_direct_action_attempt(
        [{"state": {"arm": {"x": 40, "y": 0, "z": 25}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}}, "media": [{"camera": "c", "path": str(inside_png)}]}],
        media_root=trusted,
    )
    imgs = extract_step_images(trusted_attempt["trajectory"]["steps"][0], trusted_attempt)
    assert len(imgs) == 1 and imgs[0]["path"] == str(inside_png.resolve())


def test_router_honors_embodied_route_rules() -> None:
    from router import AnalyzerRouter

    da_att = _make_direct_action_attempt([
        {"state": {"arm": {"x": 45, "y": 0, "z": 30}}, "action": {"arm": {"x": 0, "y": 0, "z": -5}}},
    ])
    cap_att = {
        "task_id": "cap_route",
        "meta": {"embodied_mode": "code_as_policy"},
        "trajectory": {"steps": [{"step_id": 1, "assistant_content": {"content": "x", "tool_calls": [{"id": "c1", "type": "function", "function": {"name": "Bash", "arguments": {"command": "python move.py"}}}]}}]},
    }

    router = AnalyzerRouter()
    analyzers = [EmbodiedCodeControlDefectAnalyzer(), EmbodiedCotActionMismatchAnalyzer()]

    da_plan = router.plan(da_att, analyzers)
    assert "embodied_code_control_defect" not in da_plan.selected_names
    assert "embodied_cot_action_mismatch" in da_plan.selected_names
    dec_by_name = {d["analyzer"]: d for d in da_plan.decisions}
    assert dec_by_name["embodied_code_control_defect"]["source"] == "spec"
    assert dec_by_name["embodied_cot_action_mismatch"]["source"] == "spec"

    cap_plan = router.plan(cap_att, analyzers)
    assert "embodied_code_control_defect" in cap_plan.selected_names
    assert "embodied_cot_action_mismatch" in cap_plan.selected_names


def test_cot_action_mismatch_catches_slip_and_skips_clean() -> None:
    clean = _make_direct_action_attempt([
        {"state": {"arm": {"x": 45, "y": 0, "z": 30}, "gripper": {"width": 8.0}}, "action": {"arm": {"x": 0, "y": 0, "z": -25}, "gripper": {"width": 0}}, "rc": "Actually, let's aim for z=5."},
        {"state": {"arm": {"x": 45, "y": 0, "z": 5}, "gripper": {"width": 8.0}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}, "gripper": {"width": -6}}, "rc": "Now close gripper."},
    ])
    res_clean = asyncio.run(EmbodiedCotActionMismatchAnalyzer().analyze(clean))
    assert res_clean.details["detected"] is False
    assert res_clean.details["severity"] == "none"

    slip = _make_direct_action_attempt([
        {"state": {"arm": {"x": 55, "y": 22, "z": 31.3}, "gripper": {"width": 1.2}}, "action": {"arm": {"x": 1, "y": 1, "z": -2}, "gripper": {"width": 0}}, "rc": "Actually, let's aim for z=0: it stops on contact."},
        {"state": {"arm": {"x": 56, "y": 23, "z": 29.4}, "gripper": {"width": 1.2}}, "action": {"arm": {"x": 0, "y": 0, "z": -28}, "gripper": {"width": 0}}, "rc": "I intended z~0-1 (change ~-30). I mistakenly wrote -2. Descent: change -28."},
    ], correct=True)
    res_slip = asyncio.run(EmbodiedCotActionMismatchAnalyzer().analyze(slip))
    assert res_slip.details["detected"] is True
    assert res_slip.details["evidence_steps"] == [1]
    assert res_slip.details["severity"] == "minor_recovered"
    assert res_slip.details["recovered"] is True


def test_contact_stall_kinematic_divergence_and_keyframes(tmp_path: Path) -> None:
    imgs = [_write_tiny_png(tmp_path / f"s{i}.png") for i in range(1, 10)]
    attempt = _make_direct_action_attempt([
        {"state": {"arm": {"x": 70, "y": -4, "z": 28}, "gripper": {"width": 8.0}}, "action": {"arm": {"x": 0, "y": 0, "z": -25}, "gripper": {"width": 0}}, "rc": "Descend to pot.", "media": [{"camera": "wrist", "path": str(imgs[0])}]},
        {"state": {"arm": {"x": 70, "y": -4, "z": 12.5}, "gripper": {"width": 8.0}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}, "gripper": {"width": -5}}, "rc": "Close.", "media": [{"camera": "wrist", "path": str(imgs[1])}]},
        {"state": {"arm": {"x": 70, "y": -4, "z": 12.8}, "gripper": {"width": 2.4}}, "action": {"arm": {"x": 0, "y": 0, "z": 15}, "gripper": {"width": 0}}, "rc": "Lift.", "media": [{"camera": "wrist", "path": str(imgs[2])}]},
        {"state": {"arm": {"x": 70, "y": -4, "z": 27.8}, "gripper": {"width": 0.2}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}, "gripper": {"width": 8}}, "rc": "Empty, reopen.", "media": [{"camera": "wrist", "path": str(imgs[3])}]},
        {"state": {"arm": {"x": 70, "y": -4, "z": 27.8}, "gripper": {"width": 7.8}}, "action": {"arm": {"x": 0, "y": 0, "z": -26}, "gripper": {"width": 0}}, "rc": "Descend again.", "media": [{"camera": "wrist", "path": str(imgs[4])}]},
        {"state": {"arm": {"x": 70, "y": -4, "z": 12.6}, "gripper": {"width": 8.0}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}, "gripper": {"width": -6}}, "rc": "Close again.", "media": [{"camera": "wrist", "path": str(imgs[5])}]},
        {"state": {"arm": {"x": 70, "y": -4, "z": 13.0}, "gripper": {"width": 2.1}}, "action": {"arm": {"x": 0, "y": 0, "z": 16}, "gripper": {"width": 0}}, "rc": "Lift again.", "media": [{"camera": "wrist", "path": str(imgs[6])}]},
        {"state": {"arm": {"x": 70, "y": -4, "z": 29.0}, "gripper": {"width": 0.1}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}, "gripper": {"width": 8}}, "rc": "Slipped again.", "media": [{"camera": "wrist", "path": str(imgs[7])}]},
    ], correct=True, media_root=tmp_path)

    res_loop = asyncio.run(EmbodiedContactStallLoopAnalyzer().analyze(attempt))
    assert res_loop.details["detected"] is True
    assert res_loop.details["severity"] == "major_inefficiency"
    assert res_loop.details["evidence_steps"] == [3, 7]

    res_kin = asyncio.run(EmbodiedKinematicDivergenceAnalyzer().analyze(attempt))
    assert res_kin.details["detected"] is True
    assert 1 in res_kin.details["evidence_steps"] and 5 in res_kin.details["evidence_steps"]

    kfs = select_vlm_keyframes(attempt, max_steps=4, max_images=6)
    kf_ids = [k["step_id"] for k in kfs]
    assert 1 in kf_ids and 8 in kf_ids
    assert any(s in kf_ids for s in (2, 3, 5, 6, 7))

    # Tight image budget (max_images=2) with multi-camera steps still preserves BOTH first and final anchors
    multi_cam = _make_direct_action_attempt([
        {"state": {"arm": {"x": 40, "y": 0, "z": 25}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}}, "media": [{"camera": "c1", "path": str(imgs[0])}, {"camera": "c2", "path": str(imgs[1])}]},
        {"state": {"arm": {"x": 40, "y": 0, "z": 25}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}}, "media": [{"camera": "c1", "path": str(imgs[2])}, {"camera": "c2", "path": str(imgs[3])}]},
        {"state": {"arm": {"x": 40, "y": 0, "z": 25}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}}, "media": [{"camera": "c1", "path": str(imgs[4])}, {"camera": "c2", "path": str(imgs[5])}]},
    ], correct=True, media_root=tmp_path)
    tight_kfs = select_vlm_keyframes(multi_cam, max_steps=3, max_images=2)
    assert [k["step_id"] for k in tight_kfs] == [1, 3]
    assert sum(len(k["images"]) for k in tight_kfs) == 2


def test_kinematic_and_contact_stall_edge_cases() -> None:
    # 1. Missing proprioception -> insufficient_evidence
    no_pose = {
        "task_id": "no_pose",
        "meta": {"embodied_mode": "direct_action", "source": "direct_action"},
        "trajectory": {"steps": [{"step_id": 1, "assistant_content": {"content": '{"arm":{"x":1}}', "tool_calls": []}, "observation": [{"content": "ok"}]}]},
    }
    r_np = asyncio.run(EmbodiedKinematicDivergenceAnalyzer().analyze(no_pose))
    assert r_np.details["applicability"] == "insufficient_evidence"
    assert r_np.details["detected"] is False

    # 2. Absolute-pose protocol -> not_applicable
    abs_pose = {
        "task_id": "abs_pose",
        "meta": {"embodied_mode": "direct_action", "source": "custom"},
        "trajectory": {
            "steps": [
                {
                    "step_id": 1,
                    "system_prompt": "Output absolute target pose, not delta.",
                    "user_content": '{"arm": {"x": 10, "y": 0, "z": 20}}',
                    "assistant_content": {"content": '{"arm": {"x": 50, "y": 0, "z": 20}}', "tool_calls": []},
                    "observation": [{"content": '{"arm": {"x": 50, "y": 0, "z": 20}}'}],
                }
            ]
        },
    }
    r_abs = asyncio.run(EmbodiedKinematicDivergenceAnalyzer().analyze(abs_pose))
    assert r_abs.details["applicability"] == "not_applicable"

    # 3. Code-as-Policy: Exit code 0 must NOT trigger error loop, while repeated failing calls with unique IDs DO
    ok_exit = {
        "task_id": "cap_exit0",
        "correct": True,
        "meta": {"embodied_mode": "code_as_policy"},
        "trajectory": {
            "steps": [
                {
                    "step_id": i,
                    "assistant_content": {"content": "", "tool_calls": [{"id": f"id_{i}", "type": "function", "function": {"name": "Bash", "arguments": {"command": "python run.py"}}}]},
                    "observation": [{"tool_call_id": f"id_{i}", "is_error": False, "content": "Exit code 0\nDone"}],
                }
                for i in range(1, 5)
            ]
        },
    }
    assert asyncio.run(EmbodiedContactStallLoopAnalyzer().analyze(ok_exit)).details["detected"] is False

    rep_fail = {
        "task_id": "cap_rep_fail",
        "correct": False,
        "meta": {"embodied_mode": "code_as_policy"},
        "trajectory": {
            "steps": [
                {
                    "step_id": i,
                    "assistant_content": {"content": "", "tool_calls": [{"id": f"unique_{i}", "type": "function", "function": {"name": "Bash", "arguments": {"command": "python move.py --x 1"}}}]},
                    "observation": [{"tool_call_id": f"unique_{i}", "is_error": True, "content": "Exit code 1\nRuntimeError"}],
                }
                for i in (1, 3, 5)
            ]
        },
    }
    rf = asyncio.run(EmbodiedContactStallLoopAnalyzer().analyze(rep_fail))
    assert rf.details["detected"] is True
    assert rf.details["loop_summary"]["repeated_error_commands"] == [[1, 3, 5]]

    # 4. Normal place/reopen (large XY transport after grasp, no slip text, gripper stays >1.5 before open) is NOT a failed grasp
    clean_place = _make_direct_action_attempt([
        {"state": {"arm": {"x": 50, "y": 0, "z": 10}, "gripper": {"width": 8.0}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}, "gripper": {"width": -5}}, "rc": "Grasp block."},
        {"state": {"arm": {"x": 50, "y": 0, "z": 10}, "gripper": {"width": 3.0}}, "action": {"arm": {"x": 0, "y": 20, "z": 10}, "gripper": {"width": 0}}, "rc": "Carry to basket."},
        {"state": {"arm": {"x": 50, "y": 20, "z": 20}, "gripper": {"width": 3.0}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}, "gripper": {"width": 5}}, "rc": "Release block into basket."},
    ], correct=True)
    assert asyncio.run(EmbodiedContactStallLoopAnalyzer().analyze(clean_place)).details["detected"] is False


def test_vlm_valid_steps_strictness_and_verdict_normalization(tmp_path: Path) -> None:
    img = _write_tiny_png(tmp_path / "cam.png")
    attempt = _make_direct_action_attempt([
        {"state": {"arm": {"x": 45, "y": 0, "z": 25}, "gripper": {"width": 8.0}}, "action": {"arm": {"x": 0, "y": 5, "z": 0}, "gripper": {"width": 0}}, "rc": "Target is centered.", "media": [{"camera": "agentview", "path": str(img)}]},
        {"state": {"arm": {"x": 45, "y": 5, "z": 25}, "gripper": {"width": 8.0}}, "action": {"arm": {"x": 0, "y": 0, "z": 0}, "gripper": {"width": 0}}, "rc": "Step 2 without image."},
    ], correct=True, media_root=tmp_path)

    # Code-as-policy analyzer returns not_applicable on direct_action without calling LLM
    res_code = asyncio.run(EmbodiedCodeControlDefectAnalyzer().analyze(attempt))
    assert res_code.details["applicability"] == "not_applicable"
    assert res_code.details["detected"] is False

    # Valid VLM verdict on inspected step 1
    class _FakeVLM:
        def __init__(self, payload: dict[str, Any]) -> None:
            self.payload = payload
            self.seen_parts: list[dict[str, Any]] = []

        async def achat_json_with_images(self, *, system: str, parts: list[dict[str, Any]]) -> dict[str, Any]:
            self.seen_parts = list(parts)
            return self.payload

    fake_ok = _FakeVLM({
        "applicability": "applicable",
        "detected": True,
        "confidence": 0.88,
        "severity": "minor_recovered",
        "recovered": True,
        "evidence_steps": [1],
        "evidence": ["Gripper is visibly offset left of the target despite CoT claiming centered."],
        "reason": "Visual alignment mismatch at step 1.",
        "missing_evidence": [],
    })
    res_vlm = asyncio.run(EmbodiedVisualGroundingErrorAnalyzer(client=fake_ok).analyze(attempt))
    assert any(p.get("type") == "image_path" and p.get("path") == str(img.resolve()) for p in fake_ok.seen_parts)
    assert res_vlm.details["detected"] is True
    assert res_vlm.details["severity"] == "minor_recovered"
    assert len(EMBODIED_ANALYZER_IDS) == 14

    # VLM citing uninspected step 2 must raise ValueError
    fake_uninspected = _FakeVLM({
        "applicability": "applicable",
        "detected": True,
        "confidence": 0.9,
        "severity": "minor_recovered",
        "recovered": True,
        "evidence_steps": [2],
        "evidence": ["Claimed error on step 2 which had no attached image."],
        "reason": "Hallucinated step ID.",
        "missing_evidence": [],
    })
    with pytest.raises(ValueError, match="invalid or uninspected step ID"):
        asyncio.run(EmbodiedVisualGroundingErrorAnalyzer(client=fake_uninspected).analyze(attempt))

    # normalize_llm_embodied_verdict strictness checks
    valid_map = {"1": 1}
    with pytest.raises(ValueError, match="JSON boolean"):
        normalize_llm_embodied_verdict(
            {"applicability": "applicable", "detected": "false", "confidence": 0.5, "evidence_steps": [], "evidence": [], "reason": "x", "missing_evidence": []},
            valid_map,
            episode_ok=True,
        )
    with pytest.raises(ValueError, match="identical length"):
        normalize_llm_embodied_verdict(
            {"applicability": "applicable", "detected": True, "confidence": 0.5, "evidence_steps": [1], "evidence": [], "reason": "x", "missing_evidence": []},
            valid_map,
            episode_ok=True,
        )

    # Positive verdict with missing_evidence downgrades cleanly to insufficient_evidence
    downgraded = normalize_llm_embodied_verdict(
        {"applicability": "applicable", "detected": True, "confidence": 0.8, "evidence_steps": [1], "evidence": ["ev"], "reason": "r", "missing_evidence": ["wrist camera missing"]},
        valid_map,
        episode_ok=True,
    )
    assert downgraded["detected"] is False
    assert downgraded["applicability"] == "insufficient_evidence"

    # Explicit confidence=0.0 preserved; recovered=False promotes minor_recovered -> critical_failure
    zero_conf = normalize_llm_embodied_verdict(
        {"applicability": "applicable", "detected": True, "confidence": 0.0, "severity": "minor_recovered", "recovered": False, "evidence_steps": [1], "evidence": ["ev"], "reason": "r", "missing_evidence": []},
        valid_map,
        episode_ok=False,
    )
    assert zero_conf["confidence"] == 0.0
    assert zero_conf["severity"] == "critical_failure"


def test_code_as_policy_vlm_includes_post_read_interpretation(tmp_path: Path) -> None:
    img = _write_tiny_png(tmp_path / "head.png")
    attempt = {
        "task_id": "test_cap_vlm",
        "attempt_id": "1",
        "correct": False,
        "meta": {"embodied_mode": "code_as_policy", "media_root": str(tmp_path.resolve())},
        "trajectory": {
            "schema_version": "ACTF_v1.0",
            "steps": [
                {
                    "step_id": 1,
                    "assistant_content": {"content": "", "reasoning_content": "Read camera image.", "tool_calls": []},
                    "observation": [],
                    "media": [{"camera": "head", "path": str(img)}],
                },
                {
                    "step_id": 2,
                    "assistant_content": {"content": "Blocks look aligned.", "reasoning_content": "Looking at head.png, all blocks are aligned.", "tool_calls": []},
                    "observation": [],
                    "media": [],
                },
            ],
        },
    }

    class _CaptureVLM:
        def __init__(self) -> None:
            self.text_blob = ""

        async def achat_json_with_images(self, *, system: str, parts: list[dict[str, Any]]) -> dict[str, Any]:
            self.text_blob = "\n".join(str(p.get("text") or "") for p in parts if p.get("type") == "text")
            return {
                "applicability": "applicable",
                "detected": True,
                "confidence": 0.9,
                "severity": "critical_failure",
                "recovered": False,
                "evidence_steps": [2],
                "evidence": ["Step 2 falsely claimed blocks are aligned after viewing step 1 head.png."],
                "reason": "Checked post-read interpretation.",
                "missing_evidence": [],
            }

    cap = _CaptureVLM()
    res = asyncio.run(EmbodiedVisualGroundingErrorAnalyzer(client=cap).analyze(attempt))
    assert res.details["applicability"] == "applicable"
    assert res.details["detected"] is True
    assert res.details["evidence_steps"] == [2]
    assert "next_step_interpretation_after_image" in cap.text_blob
    assert "Looking at head.png" in cap.text_blob


def test_p0_converter_and_protocol_budget_failure(tmp_path: Path) -> None:
    # 1. Nested gripper inside arm + absolute coordinates
    rl_nested = {
        "trajectory_uid": "sample_rl_nested_001_full_uid",
        "episode_spec": {"env_family": "libero", "env": {"suite": "libero_spatial", "task_id": 2, "trial_id": 0}},
        "success": False,
        "end_reason": "parse",
        "num_turns": 1,
        "executed_env_steps": 0,
        "generated_tokens": 648,
        "parse_error": "the json block must map exactly the parts arm, gripper",
        "turn_texts_tail": [
            'Moving to pick up. </think>\n```json\n{"arm": {"x": 54.4, "y": -0.7, "z": 30.5, "roll": -3.14, "pitch": 0.05, "yaw": 0.06, "gripper": {"width": 7.7}}}\n```<|im_end|>'
        ],
    }
    p = tmp_path / "step_0000.jsonl"
    p.write_text(json.dumps(rl_nested) + "\n", encoding="utf-8")
    atts = convert_any(p)
    assert len(atts) == 1
    assert atts[0]["meta"]["source"] == "direct_action_rl"
    assert "sample_rl_nested_001_full_uid" in atts[0]["task_id"]
    res = asyncio.run(EmbodiedActionProtocolOrBudgetFailureAnalyzer().analyze(atts[0]))
    assert res.details["detected"] is True
    assert res.details["severity"] == "critical_failure"
    kinds = set(res.details["protocol_failure_kinds"])
    assert "action_parse_error" in kinds
    assert "invalid_schema_nesting:gripper_inside_arm" in kinds
    assert "absolute_vs_delta_confusion" in kinds

    # 2. Mid-think token budget truncation
    rl_budget = {
        "trajectory_uid": "sample_rl_budget_002_full_uid",
        "episode_spec": {"env_family": "libero", "env": {"suite": "libero_spatial", "task_id": 2, "trial_id": 1}},
        "success": False,
        "end_reason": "budget",
        "num_turns": 1,
        "executed_env_steps": 0,
        "generated_tokens": 1024,
        "parse_error": None,
        "turn_texts_tail": ["<think>\n- Image: Bowl is slightly right of center. Wait, agentview shows plate"],
    }
    p2 = tmp_path / "step_0001.jsonl"
    p2.write_text(json.dumps(rl_budget) + "\n", encoding="utf-8")
    att2 = convert_any(p2)[0]
    res2 = asyncio.run(EmbodiedActionProtocolOrBudgetFailureAnalyzer().analyze(att2))
    assert res2.details["detected"] is True
    assert "per_turn_or_episode_budget_truncation" in res2.details["protocol_failure_kinds"]


def test_p0_execution_lifecycle_finalization_paralysis_and_step_guard() -> None:
    # 1. Finalization omission: claimed task complete, forgot `end` -> timeout
    ep_omit = {
        "task_id": "forgot_end",
        "correct": False,
        "status": "timeout",
        "meta": {"embodied_mode": "code_as_policy", "reason": "timeout", "control_steps": 783, "has_end_call": False},
        "trajectory": {
            "steps": [
                {"step_id": 1, "assistant_content": {"content": "Running push script.", "reasoning_content": "Move prism.", "tool_calls": []}},
                {"step_id": 2, "assistant_content": {"content": "The task is complete. All blocks are aligned.", "reasoning_content": "Done.", "tool_calls": []}},
            ]
        },
    }
    r1 = asyncio.run(EmbodiedExecutionBudgetOrFinalizationFailureAnalyzer().analyze(ep_omit))
    assert r1.details["detected"] is True
    assert "finalization_omission" in r1.details["lifecycle_subkinds"]

    # 2. Zero-control paralysis
    ep_zero = {
        "task_id": "zero_ctrl",
        "correct": False,
        "status": "finished",
        "meta": {"embodied_mode": "code_as_policy", "reason": "timeout", "control_steps": 0, "num_turns": 24, "elapsed_s": 1202.0},
        "trajectory": {"steps": [{"step_id": i, "assistant_content": {"content": "Reading image.", "reasoning_content": "Check mask.", "tool_calls": []}} for i in range(1, 7)]},
    }
    r2 = asyncio.run(EmbodiedExecutionBudgetOrFinalizationFailureAnalyzer().analyze(ep_zero))
    assert r2.details["detected"] is True
    assert "zero_control_paralysis" in r2.details["lifecycle_subkinds"]

    # 3. Step guard runaway
    ep_guard = {
        "task_id": "step_guard_ep",
        "correct": False,
        "status": "step_guard",
        "meta": {"embodied_mode": "code_as_policy", "reason": "step_guard", "control_steps": 15000, "num_turns": 101},
        "trajectory": {"steps": [{"step_id": 101, "assistant_content": {"content": "Hit step_guard.", "reasoning_content": "Cap reached.", "tool_calls": []}}]},
    }
    r3 = asyncio.run(EmbodiedExecutionBudgetOrFinalizationFailureAnalyzer().analyze(ep_guard))
    assert r3.details["detected"] is True
    assert "step_guard_runaway" in r3.details["lifecycle_subkinds"]


def test_p0_harness_context_collapse_and_cot_degeneracy() -> None:
    # Harness autocompact thrashing + malformed compaction entry ignored + explicit prompt_too_long_hits preserved
    ep_compact = {
        "task_id": "compact_thrash",
        "correct": False,
        "status": "aborted",
        "meta": {
            "embodied_mode": "code_as_policy",
            "prompt_token_peak": 404463,
            "prompt_too_long_hits": 5,
            "compaction_events": [
                {"step_id": 150, "from_tokens": 402528, "to_tokens": 22614},
                {"step_id": 234, "from_tokens": 218480, "to_tokens": 23127},
                {"step_id": 448, "from_tokens": 404463, "to_tokens": 24516},
                {"step_id": 449, "from_tokens": "bad", "to_tokens": None},
            ],
        },
        "trajectory": {"steps": [{"step_id": 1, "assistant_content": {"content": "x", "reasoning_content": "y", "tool_calls": []}}]},
    }
    rh = asyncio.run(EmbodiedHarnessContextCollapseAnalyzer().analyze(ep_compact))
    assert rh.details["detected"] is True
    assert rh.details["fault_side"] == "harness"
    assert rh.details["severity"] == "critical_failure"
    assert rh.details["context_telemetry"]["prompt_too_long_hits"] == 5
    assert len(rh.details["context_telemetry"]["compaction_events"]) == 3
    assert "autocompact_thrashing" in rh.details["collapse_causes"]
    assert "prompt_too_long" in rh.details["collapse_causes"]

    # CoT degeneracy: verbatim loop vs clean concise CoT
    loop_sent = "So the bottle is below the gripper and the gripper holds the top of the bottle near the rim. "
    ep_loop = _make_direct_action_attempt([
        {"state": {"arm": {"x": 45, "y": 0, "z": 25}, "gripper": {"width": 8.0}}, "action": {"arm": {"x": 0, "y": 5, "z": 0}, "gripper": {"width": 0}}, "rc": loop_sent * 18},
    ], correct=True)
    rd = asyncio.run(EmbodiedCotReasoningDegeneracyAnalyzer().analyze(ep_loop))
    assert rd.details["detected"] is True
    assert "verbatim_repetition_loop" in rd.details["degeneracy_subkinds"]

    ep_clean = _make_direct_action_attempt([
        {"state": {"arm": {"x": 45, "y": 0, "z": 25}, "gripper": {"width": 8.0}}, "action": {"arm": {"x": 0, "y": 5, "z": 0}, "gripper": {"width": 0}}, "rc": "Move slightly right to align above the milk carton before descending."},
    ], correct=True)
    rd_clean = asyncio.run(EmbodiedCotReasoningDegeneracyAnalyzer().analyze(ep_clean))
    assert rd_clean.details["detected"] is False


def test_p0_affordance_analyzer_mocked() -> None:
    class _FakeLLM:
        async def achat_json(self, *, system: str, user: str) -> dict[str, Any]:
            assert "Object Affordance" in system
            return {
                "applicability": "applicable",
                "detected": True,
                "confidence": 0.94,
                "severity": "critical_failure",
                "recovered": False,
                "evidence_steps": [41],
                "evidence": ["Agent presses down on the burner coil instead of turning the stove knob."],
                "reason": "Wrong physical affordance mechanism.",
                "missing_evidence": [],
            }

    att = {
        "task_id": "stove_coil_press",
        "correct": False,
        "meta": {"embodied_mode": "direct_action"},
        "trajectory": {"steps": [{"step_id": 41, "assistant_content": {"content": '{"arm":{"x":0,"y":0,"z":-3}}', "reasoning_content": "Press down on the burner coil to activate it.", "tool_calls": []}}]},
    }
    res = asyncio.run(EmbodiedAffordanceMechanismErrorAnalyzer(client=_FakeLLM()).analyze(att))
    assert res.details["detected"] is True
    assert res.details["severity"] == "critical_failure"
    assert res.details["evidence_steps"] == [41]


def test_p0_audit_regressions(tmp_path: Path) -> None:
    from embodied_analyzers.llm_specs import _compact_embodied_view

    # 1. Execution-aware end-call matcher rejects comments, echo/strings, non-exec tools, and unrelated tokens
    assert is_end_protocol_call("Read", {"file_path": "/app/endpoint.py"}) is False
    assert is_end_protocol_call("Write", {"file_path": "/app/run.py", "content": "r.end()"}) is False
    assert is_end_protocol_call("Bash", {"command": "python -c 'xs.append(1); finalize_report()'"}) is False
    assert is_end_protocol_call("Bash", {"command": "# robot.end()"}) is False
    assert is_end_protocol_call("Bash", {"command": "echo 'r.end()'"}) is False
    assert is_end_protocol_call("Bash", {"command": "python robot_cli.py   end"}) is True
    assert is_end_protocol_call("Bash", {"command": "python -c 'r.end()'"}) is True

    # 2. Schema validation rejects empty {}, bool coordinate, unknown axis field, malformed gripper, concatenated JSON
    for bad_content in (
        "```json\n{}\n```",
        '```json\n{"arm": {"x": true, "y": 0, "z": 0}, "gripper": {"width": 0}}\n```',
        '```json\n{"arm": {"typo": 1}, "gripper": {"width": 0}}\n```',
        '```json\n{"arm": {"x": 1}, "gripper": "bad"}\n```',
        '```json\n{"arm": {"x": 1}}{"arm": {"x": 2}}\n```',
    ):
        att = {
            "task_id": "bad_schema",
            "correct": False,
            "meta": {"embodied_mode": "direct_action", "source": "demo2traj"},
            "trajectory": {"steps": [{"step_id": 1, "assistant_content": {"content": bad_content, "reasoning_content": "act", "tool_calls": []}}]},
        }
        r = asyncio.run(EmbodiedActionProtocolOrBudgetFailureAnalyzer().analyze(att))
        assert r.details["detected"] is True, f"Should flag {bad_content}"

    # 3. Absolute-pose prompt must NOT trigger absolute_vs_delta_confusion
    abs_att = {
        "task_id": "abs_ok",
        "correct": True,
        "meta": {"embodied_mode": "direct_action"},
        "trajectory": {
            "steps": [{
                "step_id": 1,
                "system_prompt": "Use absolute target pose, not delta.",
                "assistant_content": {
                    "content": '```json\n{"arm": {"x": 54.0, "y": 0.0, "z": 30.0, "roll": 3.14}, "gripper": {"width": 8.0}}\n```',
                    "reasoning_content": "Move to target.",
                    "tool_calls": [{"id": "a1", "type": "function", "function": {"name": "robot_action", "arguments": {"arm": {"x": 54.0, "y": 0.0, "z": 30.0, "roll": 3.14}, "gripper": {"width": 8.0}}}}],
                },
            }]
        },
    }
    assert asyncio.run(EmbodiedActionProtocolOrBudgetFailureAnalyzer().analyze(abs_att)).details["detected"] is False

    # 4. Logger-clipped 600-char RL suffix on a successful rollout must NOT fabricate missing_json_action
    clipped_rl = {
        "trajectory_uid": "clean_clipped_rl_0001",
        "episode_spec": {"env_family": "libero", "env": {"suite": "libero_goal", "task_id": 1, "trial_id": 0}},
        "success": True,
        "end_reason": "env",
        "num_turns": 10,
        "executed_env_steps": 80,
        "generated_tokens": 2000,
        "parse_error": None,
        "turn_texts_tail": ["x" * 585 + " trailing clipped CoT without closing block"],
    }
    p_rl = tmp_path / "clean_rl.jsonl"
    p_rl.write_text(json.dumps(clipped_rl) + "\n")
    att_rl = convert_any(p_rl)[0]
    assert att_rl["trajectory"]["steps"][0]["step_id"] == 10
    assert asyncio.run(EmbodiedActionProtocolOrBudgetFailureAnalyzer().analyze(att_rl)).details["detected"] is False

    # 5. RL empty tail preserves terminal step_id=9 and explicit num_turns=0
    empty_rl = {"trajectory_uid": "empty_9", "success": False, "end_reason": "budget", "num_turns": 9, "turn_texts_tail": []}
    p_e = tmp_path / "empty_rl.jsonl"
    p_e.write_text(json.dumps(empty_rl) + "\n")
    att_e = convert_any(p_e)[0]
    assert att_e["trajectory"]["steps"][0]["step_id"] == 9
    assert att_e["trajectory"]["steps"][0]["metric"].get("vllm_finish_reason") is None
    att_e["meta"]["total_len"] = 160000
    assert asyncio.run(EmbodiedHarnessContextCollapseAnalyzer().analyze(att_e)).details["detected"] is False

    # 6. Completion question & retraction must NOT trigger finalization_omission
    q_ep = {
        "task_id": "question_timeout",
        "correct": False,
        "status": "timeout",
        "meta": {"embodied_mode": "code_as_policy", "reason": "timeout", "control_steps": 20},
        "trajectory": {
            "steps": [
                {"step_id": 7, "assistant_content": {"content": "Check whether the task is complete.", "reasoning_content": "Let me verify if the task is complete?", "tool_calls": []}},
                {"step_id": 8, "assistant_content": {"content": "Still working on alignment.", "reasoning_content": "Not done yet.", "tool_calls": []}},
            ]
        },
    }
    assert asyncio.run(EmbodiedExecutionBudgetOrFinalizationFailureAnalyzer().analyze(q_ep)).details["detected"] is False

    # 7. Inclusive 30% compaction drop (80000 -> 56000) & deduplicated prompt_too_long
    c_ep = {
        "task_id": "comp_30pct",
        "correct": False,
        "meta": {"embodied_mode": "code_as_policy", "prompt_too_long_steps": [3]},
        "trajectory": {
            "steps": [
                {"step_id": 1, "metric": {"estimated_prompt_tokens": 80000}, "assistant_content": {"content": "", "reasoning_content": "", "tool_calls": []}, "observation": []},
                {"step_id": 2, "metric": {"estimated_prompt_tokens": 56000}, "assistant_content": {"content": "", "reasoning_content": "", "tool_calls": []}, "observation": []},
                {"step_id": 3, "metric": {"estimated_prompt_tokens": 90000}, "assistant_content": {"content": "", "reasoning_content": "", "tool_calls": []}, "observation": [{"is_error": True, "content": "Prompt is too long"}]},
            ]
        },
    }
    rc_res = asyncio.run(EmbodiedHarnessContextCollapseAnalyzer().analyze(c_ep))
    assert rc_res.details["detected"] is True
    assert rc_res.details["context_telemetry"]["prompt_too_long_hits"] == 1
    assert len(rc_res.details["context_telemetry"]["compaction_events"]) == 1
    assert rc_res.details["evidence_steps"] == [3]

    # 8. CoT degeneracy severity uses ALL flagged steps before [:6] cap (7th on failed final step -> critical_failure)
    osc_rc = ("wait, actually, hmm, hold on, no wait, wait: " * 4) + ("word " * 760)
    osc_steps = [{"step_id": i, "assistant_content": {"content": "ok", "reasoning_content": osc_rc, "tool_calls": []}} for i in range(1, 8)]
    osc_ep = {"task_id": "osc7", "correct": False, "meta": {"embodied_mode": "code_as_policy"}, "trajectory": {"steps": osc_steps}}
    ro = asyncio.run(EmbodiedCotReasoningDegeneracyAnalyzer().analyze(osc_ep))
    assert ro.details["detected"] is True
    assert ro.details["severity"] == "critical_failure"

    # 9. _compact_embodied_view preserves middle control step and prioritizes 7th control call
    long_steps = []
    for i in range(1, 48):
        calls = [{"id": f"c{j}", "type": "function", "function": {"name": "Read", "arguments": {"file_path": f"f{j}.txt"}}} for j in range(6)]
        if i == 20:
            calls.append({"id": "c7", "type": "function", "function": {"name": "Bash", "arguments": {"command": "python run_ee_pose_move.py " + "a" * 500}}})
        long_steps.append({"step_id": i, "assistant_content": {"content": "x", "reasoning_content": "y" * 1500, "tool_calls": calls}, "observation": []})
    view = _compact_embodied_view({"task_id": "long47", "meta": {"embodied_mode": "code_as_policy"}, "trajectory": {"steps": long_steps}})
    step20 = view["steps"][19]
    assert len(step20["reasoning_content"]) == 1500
    assert any("run_ee_pose_move" in str(c) for c in step20["tool_calls"])


def test_second_pass_audit_regressions(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    # 1. TRACECOMPASS_TRUSTED_MEDIA_ROOT enforced during conversion + episode agent_media symlink escape blocked + --media-root respected
    trusted = tmp_path / "trusted_root"
    outside = tmp_path / "outside_root"
    inside_img = _write_tiny_png(trusted / "ok.png")
    outside_img = _write_tiny_png(outside / "secret.png")

    # Episode with agent_media symlink pointing outside ep_dir must NOT attach outside images
    ep_sym = tmp_path / "ep_symlink_escape"
    ep_sym.mkdir()
    (ep_sym / "agent_media").symlink_to(outside)
    (ep_sym / "episode.json").write_text(json.dumps({"success": False, "task": "t"}))
    t1 = {
        "turn": 1,
        "is_main": True,
        "incoming_results": [{"kind": "user_text", "text": "Task"}],
        "response": {"content": [{"type": "tool_use", "id": "u1", "name": "Read", "input": {"file_path": "/tmp/app/secret.png"}}]},
    }
    (ep_sym / "proxy_trace.jsonl").write_text(json.dumps(t1) + "\n")
    att_sym = convert_any(ep_sym)[0]
    assert att_sym["trajectory"]["steps"][0]["media"] == []
    assert att_sym["meta"]["media_root"] is None

    # Explicit --media-root on episode conversion works when trusted, and is blocked when outside TRACECOMPASS_TRUSTED_MEDIA_ROOT
    t1_ok = {
        "turn": 1,
        "is_main": True,
        "incoming_results": [{"kind": "user_text", "text": "Task"}],
        "response": {"content": [{"type": "tool_use", "id": "u1", "name": "Read", "input": {"file_path": "/tmp/app/ok.png"}}]},
    }
    (ep_sym / "proxy_trace.jsonl").write_text(json.dumps(t1_ok) + "\n")
    monkeypatch.setenv("TRACECOMPASS_TRUSTED_MEDIA_ROOT", str(trusted))
    att_trusted = convert_any(ep_sym, media_root=trusted)[0]
    assert att_trusted["trajectory"]["steps"][0]["media"][0]["path"] == str(inside_img.resolve())

    # Direct-action conversion also obeys TRACECOMPASS_TRUSTED_MEDIA_ROOT (blocks outside image even with media_root=outside)
    da_outside = {
        "sample_id": "da_out",
        "messages": [
            {"role": "user", "content": [{"type": "image", "path": "secret.png"}]},
            {"role": "assistant", "content": '```json\n{"arm": {"x": 1}, "gripper": {"width": 0}}\n```'},
        ],
    }
    da_out_f = tmp_path / "da_out.json"
    da_out_f.write_text(json.dumps(da_outside))
    att_blocked = convert_any(da_out_f, media_root=outside)[0]
    assert att_blocked["trajectory"]["steps"][0]["media"] == []
    monkeypatch.delenv("TRACECOMPASS_TRUSTED_MEDIA_ROOT", raising=False)

    # 2. Structured direct-action tool_calls with null content preserved end-to-end (no missing_json_action / uncommanded_drift)
    struct_rec = {
        "sample_id": "struct_tool_01",
        "success": True,
        "tools": [{"type": "function", "function": {"name": "robot_action"}}],
        "messages": [
            {"role": "system", "content": "Output delta commands via robot_action."},
            {"role": "user", "content": '{"arm": {"x": 40, "y": 0, "z": 25}, "gripper": {"width": 8.0}}'},
            {
                "role": "assistant",
                "content": None,
                "reasoning_content": "Move +5 cm along x.",
                "tool_calls": [
                    {
                        "id": "call_move_1",
                        "type": "function",
                        "function": {"name": "robot_action", "arguments": {"arm": {"x": 5, "y": 0, "z": 0}, "gripper": {"width": 0}}},
                    }
                ],
            },
            {"role": "tool", "tool_call_id": "call_move_1", "content": '{"arm": {"x": 45, "y": 0, "z": 25}, "gripper": {"width": 8.0}}'},
        ],
    }
    sp = tmp_path / "struct_tool.json"
    sp.write_text(json.dumps(struct_rec))
    s_att = convert_any(sp)[0]
    assert s_att["meta"]["embodied_mode"] == "direct_action"
    assert s_att["trajectory"]["steps"][0]["assistant_content"]["tool_calls"][0]["function"]["arguments"]["arm"]["x"] == 5
    assert asyncio.run(EmbodiedActionProtocolOrBudgetFailureAnalyzer().analyze(s_att)).details["detected"] is False
    assert asyncio.run(EmbodiedKinematicDivergenceAnalyzer().analyze(s_att)).details["detected"] is False

    # 3. Output filename collision a, a, a__2 produces 3 distinct files without silent overwrite
    coll_in = tmp_path / "coll.jsonl"
    coll_recs = [
        {"sample_id": "a", "messages": [{"role": "user", "content": "1"}, {"role": "assistant", "content": "{}"}]},
        {"sample_id": "a", "messages": [{"role": "user", "content": "2"}, {"role": "assistant", "content": "{}"}]},
        {"sample_id": "a__2", "messages": [{"role": "user", "content": "3"}, {"role": "assistant", "content": "{}"}]},
    ]
    coll_in.write_text("\n".join(json.dumps(r) for r in coll_recs) + "\n")
    coll_out = tmp_path / "coll_out"
    converter_main(["-i", str(coll_in), "-o", str(coll_out)])
    written_files = sorted(p.name for p in coll_out.iterdir())
    assert len(written_files) == 3
    assert set(written_files) == {"a.json", "a__2.json", "a__2__2.json"}

    # 4. Fenced JSON followed (or preceded) by another unfenced JSON object fails single-object contract end-to-end
    for bad_multi in (
        '```json\n{"arm": {"x": 1}, "gripper": {"width": 0}}\n```\n{"arm": {"x": 2}, "gripper": {"width": 0}}',
        '{"arm": {"x": 0}, "gripper": {"width": 0}}\n```json\n{"arm": {"x": 1}, "gripper": {"width": 0}}\n```',
        '```json\n{"arm": {"x": 1}, "gripper": {"width": 0}}\n```\n```json\n{"arm": {"x": 2}, "gripper": {"width": 0}}\n```',
    ):
        mrec = {
            "sample_id": "multi_obj",
            "success": False,
            "messages": [
                {"role": "user", "content": '{"arm": {"x": 40, "y": 0, "z": 25}, "gripper": {"width": 8.0}}'},
                {"role": "assistant", "content": bad_multi},
            ],
        }
        mp = tmp_path / "multi.json"
        mp.write_text(json.dumps(mrec))
        m_att = convert_any(mp)[0]
        assert isinstance(m_att["trajectory"]["steps"][0]["assistant_content"]["tool_calls"][0]["function"]["arguments"], str)
        m_res = asyncio.run(EmbodiedActionProtocolOrBudgetFailureAnalyzer().analyze(m_att))
        assert m_res.details["detected"] is True, f"Should reject multi-object payload: {bad_multi}"

    # 5. Direct-Action RL record with unfenced action followed by fenced action (no </think>) must NOT bypass strict single-object validation
    rl_multi = {
        "trajectory_uid": "sample_rl_multi_obj_003",
        "episode_spec": {"env_family": "libero", "env": {"suite": "libero_spatial", "task_id": 1, "trial_id": 0}},
        "success": False,
        "end_reason": "env",
        "num_turns": 1,
        "executed_env_steps": 1,
        "generated_tokens": 128,
        "parse_error": None,
        "turn_texts_tail": [
            '{"arm": {"x": 0}, "gripper": {"width": 0}}\n```json\n{"arm": {"x": 1}, "gripper": {"width": 0}}\n```'
        ],
    }
    rl_mp = tmp_path / "rl_multi.jsonl"
    rl_mp.write_text(json.dumps(rl_multi) + "\n")
    rl_m_att = convert_any(rl_mp)[0]
    assert isinstance(rl_m_att["trajectory"]["steps"][0]["assistant_content"]["tool_calls"][0]["function"]["arguments"], str)
    rl_m_res = asyncio.run(EmbodiedActionProtocolOrBudgetFailureAnalyzer().analyze(rl_m_att))
    assert rl_m_res.details["detected"] is True

