"""Deterministic (zero-LLM-cost) embodied trajectory analyzers and suspect keyframe selector.

Analyzers (7):
  1. embodied_cot_action_mismatch
  2. embodied_contact_stall_loop
  3. embodied_kinematic_divergence
  4. embodied_action_protocol_or_budget_failure
  5. embodied_execution_budget_or_finalization_failure
  6. embodied_harness_context_collapse
  7. embodied_cot_reasoning_degeneracy
"""
from __future__ import annotations

import json
import math
import re
from typing import Any, Mapping, Sequence

from analyzers.base import AnalyzerResult, BaseAnalyzer, normalize_step_events
from analyzers.registry import register
from router import RouteRule

from .common import (
    build_embodied_result,
    detect_embodied_mode,
    episode_succeeded,
    extract_action_command,
    extract_pose_state,
    extract_step_images,
    get_steps,
    is_end_protocol_call,
    is_finite_real_number,
    parse_strict_action_text,
    safe_float,
    safe_int,
    step_assistant_text,
    step_id_of,
    step_reasoning,
)

# ---- CoT-Action mismatch patterns -----------------------------------------

_SELF_ADMIT_PATTERNS = (
    re.compile(r"(?i)\b(?:i\s+)?(?:mistakenly|accidentally|wrongly|erroneously)\s+(?:wrote|commanded|output|sent|passed|used|entered|typed|specified)\b([^.\n]{0,120})"),
    re.compile(r"(?i)\b(?:intended|meant\s+to\s+(?:write|command|move|descend|pass))[^.\n]{1,80}\b(?:but\s+)?(?:i\s+)?(?:only\s+)?(?:wrote|commanded|sent|passed|typed)\b([^.\n]{0,80})"),
    re.compile(r"(?i)\b(?:wrong\s+sign|opposite\s+sign|sign\s+error|flipped\s+sign|forgot\s+(?:the\s+)?minus|minor\s+typo|made\s+a\s+typo)\b([^.\n]{0,100})"),
)
_NEGATION_PREFIX_RE = re.compile(r"(?i)\b(?:not|no|never|without|avoid|prevent|check\s+for)\s+$")

_DECISION_SPLIT_RE = re.compile(r"(?i)(?:^|\n)\s*(?:actually[,:]|let'?s\s+(?:do|aim|move|command|try|go)|final\s+action|action\s*:|so[,:]\s*(?:move|descend|command)|therefore[,:]|descent\s*:)")
_TARGET_Z_RE = re.compile(r"(?i)\b(?:aim\s+for|target)\s+z\s*[=:≈~]\s*(-?\d+(?:\.\d+)?)")
_DELTA_AXIS_RE = re.compile(r"(?i)(?:^|[\s,;(])(x|y|z)\s*(?:change|delta|offset)?\s*[:=≈~]?\s*([+-]\d+(?:\.\d+)?)\b")
_SLIP_OR_RETRY_RE = re.compile(r"(?i)\b(?:empty|slip(?:ped)?|drop(?:ped)?|miss(?:ed)?|still\s+on\s+the\s+table|didn't\s+grasp|did\s+not\s+grasp|failed\s+grasp|retry|re-?grasp|try\s+again)\b")
_NONZERO_EXIT_RE = re.compile(r"(?i)\bexit\s+code\s+[1-9]\d*\b")

_COMPLETION_CLAIM_RE = re.compile(
    r"(?i)\b(?:the\s+task\s+is\s+complete|episode\s+is\s+complete|task\s+completed|successfully\s+completed|"
    r"all\s+(?:three\s+)?blocks?\s+(?:are\s+)?aligned|row\s+aligned|alignment\s+achieved)\b"
)
_COMPLETION_CONDITIONAL_RE = re.compile(
    r"(?i)(?:\b(?:check|verify|confirm|see|test|determine)\s+(?:whether|if)\b|\bif\s+(?:the\s+)?(?:task|episode|blocks?)\b|"
    r"\b(?:not|never|isn't|is\s+not|aren't|are\s+not|wasn't|not\s+yet|still\s+working|failed|incomplete)\b)"
)
_COMPLETION_RETRACT_RE = re.compile(
    r"(?i)\b(?:still\s+working|not\s+(?:yet\s+)?(?:complete|done|aligned)|failed|retry|try\s+again|remaining\s+work)\b"
)
_OSCILLATION_PHRASE_RE = re.compile(
    r"(?i)(?:\bwait[,:\-—]|\bno\s+wait\b|\bactually[,:]|\bhmm[,:]|\bhold\s+on\b|\bwait\s+a\s+(?:moment|second)\b|\blet\s+me\s+re-?check\b)"
)
_RECOGNIZED_ARM_PARTS = ("arm", "left_arm", "right_arm")
_RECOGNIZED_GRIPPER_PARTS = ("gripper", "left_gripper", "right_gripper")
_ALLOWED_ARM_FIELDS = {"x", "y", "z", "roll", "pitch", "yaw", "rx", "ry", "rz"}
_ALLOWED_GRIPPER_FIELDS = {"width", "open", "position", "force", "state"}
_KNOWN_DELTA_SOURCES = ("turborua", "demo2traj", "direct_action_rl", "direct_action", "pear")


def _arm_pairs(state: Mapping[str, Mapping[str, float]]) -> list[tuple[str, str | None]]:
    pairs: list[tuple[str, str | None]] = []
    if "arm" in state:
        pairs.append(("arm", "gripper" if "gripper" in state else None))
    if "left_arm" in state:
        pairs.append(("left_arm", "left_gripper" if "left_gripper" in state else None))
    if "right_arm" in state:
        pairs.append(("right_arm", "right_gripper" if "right_gripper" in state else None))
    return pairs


def _is_delta_action_protocol(item: Mapping[str, Any], steps: Sequence[Mapping[str, Any]]) -> bool:
    """Return True only when positive evidence indicates a delta-action protocol and not an absolute-pose protocol."""
    sys_prompt = str(steps[0].get("system_prompt") or "").lower() if steps else ""
    if any(k in sys_prompt for k in ("absolute target pose", "absolute coordinates", "absolute pose", "not delta", "instead of delta")):
        return False
    if any(k in sys_prompt for k in ("delta", "change", "relative", "current value", "named quantities you can set")):
        return True
    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    src = str(meta.get("source") or "").lower()
    if any(k in src for k in _KNOWN_DELTA_SOURCES):
        return True
    if steps:
        for tool in steps[0].get("tools") or []:
            if "delta" in str(tool).lower():
                return True
    return False


def extract_direct_action_kinematics(item: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Compute step-by-step state_before, command, state_after, and deltas for Direct-Action traces."""
    steps = get_steps(item)
    rows: list[dict[str, Any]] = []
    prev_obs_state: dict[str, dict[str, float]] = {}

    for idx, step in enumerate(steps):
        sid = step_id_of(step, idx)
        state_before = extract_pose_state(str(step.get("user_content") or "")) or dict(prev_obs_state)
        cmd = extract_action_command(step)

        events = normalize_step_events(step)
        obs_texts = [str(o.get("content") or "") for o in (events.get("observations") or []) if isinstance(o, Mapping)]
        obs_joined = "\n".join(obs_texts)
        state_after = extract_pose_state(obs_joined)
        if not state_after and idx + 1 < len(steps):
            state_after = extract_pose_state(str(steps[idx + 1].get("user_content") or ""))

        arms_info: dict[str, dict[str, Any]] = {}
        for arm_key, grip_key in _arm_pairs(state_before or state_after or cmd):
            sb = state_before.get(arm_key) or {}
            sa = state_after.get(arm_key) or {}
            ca = cmd.get(arm_key) or {}
            gb = state_before.get(grip_key) if grip_key else None
            ga = state_after.get(grip_key) if grip_key else None
            cg = cmd.get(grip_key) if grip_key else None

            cmd_dx = float(ca.get("x", 0.0))
            cmd_dy = float(ca.get("y", 0.0))
            cmd_dz = float(ca.get("z", 0.0))
            cmd_dw = float((cg or {}).get("width", 0.0))

            act_dx = (sa["x"] - sb["x"]) if ("x" in sb and "x" in sa) else None
            act_dy = (sa["y"] - sb["y"]) if ("y" in sb and "y" in sa) else None
            act_dz = (sa["z"] - sb["z"]) if ("z" in sb and "z" in sa) else None
            act_dw = (ga["width"] - gb["width"]) if (gb and ga and "width" in gb and "width" in ga) else None

            arms_info[arm_key] = {
                "before": sb,
                "after": sa,
                "cmd": {"x": cmd_dx, "y": cmd_dy, "z": cmd_dz},
                "actual": {"x": act_dx, "y": act_dy, "z": act_dz},
                "gripper_key": grip_key,
                "w_before": gb.get("width") if gb else None,
                "w_after": ga.get("width") if ga else None,
                "cmd_dw": cmd_dw,
                "act_dw": act_dw,
            }

        rows.append({
            "index": idx,
            "step_id": sid,
            "state_before": state_before,
            "state_after": state_after,
            "cmd": cmd,
            "arms": arms_info,
            "reasoning": step_reasoning(step),
        })
        # Clear stale state across missing-observation gaps instead of carrying stale poses forward
        prev_obs_state = state_after if state_after else {}
    return rows


def _final_commitment_window(rc: str) -> str:
    if not rc:
        return ""
    matches = list(_DECISION_SPLIT_RE.finditer(rc))
    if matches:
        tail = rc[matches[-1].start():]
        if len(tail) <= 600:
            return tail
    return rc[-320:]


def detect_cot_action_mismatches(item: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Return list of concrete CoT-vs-action mismatch findings."""
    mode = detect_embodied_mode(item)
    steps = get_steps(item)
    findings: list[dict[str, Any]] = []
    flagged_steps: set[int | str] = set()

    # 1. Explicit self-admission in step t+1 referring to step t (dual-mode)
    for idx in range(1, len(steps)):
        rc_next = step_reasoning(steps[idx])
        if not rc_next:
            continue
        for pat in _SELF_ADMIT_PATTERNS:
            m = pat.search(rc_next)
            if not m:
                continue
            prefix = rc_next[max(0, m.start() - 20):m.start()]
            if _NEGATION_PREFIX_RE.search(prefix):
                continue
            prev_sid = step_id_of(steps[idx - 1], idx - 1)
            next_sid = step_id_of(steps[idx], idx)
            snippet = rc_next[max(0, m.start() - 40):min(len(rc_next), m.end() + 40)].replace("\n", " ").strip()
            findings.append({
                "step_id": prev_sid,
                "kind": "self_admitted_slip",
                "evidence": f"Step {prev_sid} emitted a mismatched action; Step {next_sid} CoT explicitly admits it: \"{snippet}\".",
            })
            flagged_steps.add(prev_sid)
            break

    # 2. Direct-Action numeric contradiction in Step t's own final commitment window (delta protocol only)
    if mode == "direct_action" and _is_delta_action_protocol(item, steps):
        kin_rows = extract_direct_action_kinematics(item)
        for row in kin_rows:
            sid = row["step_id"]
            if sid in flagged_steps:
                continue
            rc = row["reasoning"]
            tail = _final_commitment_window(rc)
            if not tail or not row["arms"]:
                continue

            arm_items = list(row["arms"].items())
            if len(arm_items) == 1:
                arm_key, ainfo = arm_items[0]
            else:
                moving = [
                    (k, v) for k, v in arm_items
                    if abs(v["cmd"]["x"]) + abs(v["cmd"]["y"]) + abs(v["cmd"]["z"]) > 0.1
                ]
                if len(moving) != 1:
                    continue
                arm_key, ainfo = moving[0]

            sb = ainfo["before"]
            cmd = ainfo["cmd"]

            tz_matches = list(_TARGET_Z_RE.finditer(tail))
            if tz_matches and "z" in sb:
                target_z = float(tz_matches[-1].group(1))
                implied_dz = target_z - float(sb["z"])
                actual_dz = float(cmd["z"])
                if abs(implied_dz) >= 10.0:
                    opposite = (implied_dz * actual_dz < 0) and abs(actual_dz) >= 2.0
                    gross_under = (
                        abs(implied_dz - actual_dz) >= 10.0
                        and (abs(actual_dz) < 0.25 * abs(implied_dz) or abs(actual_dz) > 4.0 * abs(implied_dz))
                    )
                    if opposite or gross_under:
                        findings.append({
                            "step_id": sid,
                            "kind": "target_z_contradiction",
                            "evidence": (
                                f"Step {sid} final CoT commits to target z={target_z:.1f} from current z={sb['z']:.1f} "
                                f"(implied dz≈{implied_dz:+.1f} cm), but emitted {arm_key}.z={actual_dz:+.1f} cm."
                            ),
                        })
                        flagged_steps.add(sid)
                        continue

            last_sent = tail.splitlines()[-1] if tail.splitlines() else tail
            if len(last_sent) < 20 and len(tail.splitlines()) >= 2:
                last_sent = " ".join(tail.splitlines()[-2:])
            for axis_m in _DELTA_AXIS_RE.finditer(last_sent):
                axis = axis_m.group(1).lower()
                claimed = float(axis_m.group(2))
                actual = float(cmd.get(axis, 0.0))
                if abs(claimed) >= 3.0 and abs(actual) >= 2.0 and (claimed * actual < 0):
                    findings.append({
                        "step_id": sid,
                        "kind": "axis_sign_contradiction",
                        "evidence": (
                            f"Step {sid} final CoT specifies {axis}={claimed:+.1f}, "
                            f"but emitted {arm_key}.{axis}={actual:+.1f} (opposite sign)."
                        ),
                    })
                    flagged_steps.add(sid)
                    break
                if abs(claimed) >= 10.0 and abs(claimed - actual) >= 10.0 and (
                    abs(actual) < 0.25 * abs(claimed) or abs(actual) > 4.0 * abs(claimed)
                ):
                    findings.append({
                        "step_id": sid,
                        "kind": "axis_magnitude_contradiction",
                        "evidence": (
                            f"Step {sid} final CoT specifies {axis}={claimed:+.1f}, "
                            f"but emitted {arm_key}.{axis}={actual:+.1f}."
                        ),
                    })
                    flagged_steps.add(sid)
                    break

    return findings


def _normalized_tool_signature(call: Any) -> str:
    if not isinstance(call, Mapping):
        return str(call)[:160]
    fn = call.get("function") if isinstance(call.get("function"), Mapping) else {}
    name = str(fn.get("name") or call.get("name") or "")
    args = fn.get("arguments") if "arguments" in fn else call.get("arguments")
    try:
        args_s = json.dumps(args, sort_keys=True, ensure_ascii=False)
    except TypeError:
        args_s = str(args)
    return f"{name}:{args_s[:180]}"


def _observation_is_error(obs: Any) -> bool:
    if not isinstance(obs, Mapping):
        return False
    if obs.get("is_error") is True or obs.get("isError") is True:
        return True
    for code_key in ("exit_code", "returncode"):
        code_val = safe_int(obs.get(code_key))
        if code_val is not None:
            return code_val != 0
    if obs.get("is_error") is False or obs.get("isError") is False:
        return False
    txt = str(obs.get("content") or "")
    low = txt.lower()
    return ("traceback (most recent call last)" in low) or bool(_NONZERO_EXIT_RE.search(txt))


def detect_contact_stall_loops(item: Mapping[str, Any]) -> dict[str, Any]:
    """Detect repeated failed grasp-lift cycles, repeated collision stalls, or no-op/error loops."""
    mode = detect_embodied_mode(item)
    steps = get_steps(item)

    if mode == "direct_action":
        kin = extract_direct_action_kinematics(item)
        failed_grasp_cycles: list[dict[str, Any]] = []
        collision_stalls: list[dict[str, Any]] = []
        stagnation_streaks: list[list[int | str]] = []

        arm_keys = sorted({ak for r in kin for ak in r["arms"]})
        is_delta = _is_delta_action_protocol(item, steps)
        for ak in arm_keys:
            # 1. Failed grasp-lift cycles: close -> lift -> slipped empty OR reopen with explicit failure/re-descent
            for i in range(len(kin)):
                a = kin[i]["arms"].get(ak)
                if not a:
                    continue
                if a["cmd_dw"] <= -1.5 and (a["w_after"] is not None and a["w_after"] > 0.6):
                    for j in range(i + 1, min(len(kin), i + 3)):
                        aj = kin[j]["arms"].get(ak)
                        if not aj:
                            continue
                        lifted = (
                            (aj["actual"]["z"] is not None and aj["actual"]["z"] >= 5.0)
                            and (aj["cmd"]["z"] >= 8.0 or not is_delta)
                        )
                        if not lifted:
                            continue
                        w_after_lift = aj["w_after"]
                        slipped_empty = (
                            w_after_lift is not None
                            and w_after_lift <= 0.65
                            and (a["w_after"] - w_after_lift) >= 0.7
                        )
                        reopen_retry = False
                        if j + 1 < len(kin):
                            nxt_a = kin[j + 1]["arms"].get(ak) or {}
                            nxt_reopened = (
                                nxt_a.get("cmd_dw", 0.0) >= 3.0
                                and abs(nxt_a.get("cmd", {}).get("x", 0.0)) + abs(nxt_a.get("cmd", {}).get("y", 0.0)) < 10.0
                            )
                            nxt_admits_fail = bool(_SLIP_OR_RETRY_RE.search(kin[j + 1].get("reasoning") or ""))
                            re_descends_near = (
                                j + 2 < len(kin)
                                and (kin[j + 2]["arms"].get(ak) or {}).get("cmd", {}).get("z", 0.0) <= -8.0
                            )
                            reopen_retry = nxt_reopened and (nxt_admits_fail or re_descends_near)

                        if slipped_empty or reopen_retry:
                            failed_grasp_cycles.append({
                                "close_step": kin[i]["step_id"],
                                "lift_step": kin[j]["step_id"],
                                "arm": ak,
                                "x": a["before"].get("x"),
                                "y": a["before"].get("y"),
                                "z": a["before"].get("z"),
                                "w_closed": a["w_after"],
                                "w_lifted": w_after_lift,
                            })
                            break

            # 2. Repeated elevated Z collision stalls (delta protocol only)
            if is_delta:
                stalls_raw: list[dict[str, Any]] = []
                for r in kin:
                    a = r["arms"].get(ak)
                    if not a or a["actual"]["z"] is None:
                        continue
                    zb = a["before"].get("z")
                    za = a["after"].get("z")
                    if zb is None or za is None:
                        continue
                    cmd_z = a["cmd"]["z"]
                    shortfall = za - (zb + cmd_z)
                    if cmd_z <= -8.0 and za >= 5.0 and shortfall >= 5.0:
                        stalls_raw.append({
                            "step_id": r["step_id"],
                            "arm": ak,
                            "x": a["after"].get("x", 0.0),
                            "y": a["after"].get("y", 0.0),
                            "z": za,
                            "cmd_z": cmd_z,
                            "shortfall": shortfall,
                        })
                for st in stalls_raw:
                    neighbors = [
                        o for o in stalls_raw
                        if math.hypot(st["x"] - o["x"], st["y"] - o["y"]) <= 6.0 and abs(st["z"] - o["z"]) <= 2.5
                    ]
                    if len(neighbors) >= 2:
                        collision_stalls.append(st)

            # 3. No-op / near-zero progress streak (>= 3 consecutive steps)
            cur_streak: list[int | str] = []
            for r in kin:
                a = r["arms"].get(ak)
                if not a or a["actual"]["x"] is None or a["actual"]["y"] is None or a["actual"]["z"] is None:
                    if len(cur_streak) >= 3:
                        stagnation_streaks.append(cur_streak)
                    cur_streak = []
                    continue
                cmd_mag = abs(a["cmd"]["x"]) + abs(a["cmd"]["y"]) + abs(a["cmd"]["z"]) + abs(a["cmd_dw"])
                act_mag = abs(a["actual"]["x"]) + abs(a["actual"]["y"]) + abs(a["actual"]["z"]) + abs(a["act_dw"] or 0.0)
                if cmd_mag >= 2.0 and act_mag < 1.0:
                    cur_streak.append(r["step_id"])
                else:
                    if len(cur_streak) >= 3:
                        stagnation_streaks.append(cur_streak)
                    cur_streak = []
            if len(cur_streak) >= 3:
                stagnation_streaks.append(cur_streak)

        return {
            "mode": mode,
            "failed_grasp_cycles": failed_grasp_cycles,
            "collision_stalls": collision_stalls,
            "stagnation_streaks": stagnation_streaks,
        }

    # Code-as-Policy: consecutive tool error streaks or repeated identical failing command signatures
    err_streaks: list[list[int | str]] = []
    cur: list[int | str] = []
    cmd_error_counts: dict[str, list[int | str]] = {}
    for idx, step in enumerate(steps):
        sid = step_id_of(step, idx)
        ev = normalize_step_events(step)
        obs = ev.get("observations") or []
        has_err = any(_observation_is_error(o) for o in obs)
        if has_err:
            cur.append(sid)
            for c in ev.get("calls") or []:
                sig = _normalized_tool_signature(c)
                cmd_error_counts.setdefault(sig, []).append(sid)
        else:
            if len(cur) >= 3:
                err_streaks.append(cur)
            cur = []
    if len(cur) >= 3:
        err_streaks.append(cur)
    repeated_err_cmds = [sids for sids in cmd_error_counts.values() if len(sids) >= 3]
    return {
        "mode": mode,
        "error_streaks": err_streaks,
        "repeated_error_commands": repeated_err_cmds,
    }


def detect_kinematic_divergences(item: Mapping[str, Any]) -> tuple[list[dict[str, Any]], int]:
    """Return (divergences, usable_transition_count) for delta Direct-Action trajectories."""
    mode = detect_embodied_mode(item)
    steps = get_steps(item)
    if mode != "direct_action" or not _is_delta_action_protocol(item, steps):
        return [], 0

    kin = extract_direct_action_kinematics(item)
    divergences: list[dict[str, Any]] = []
    elevated_z_stops: dict[str, list[dict[str, Any]]] = {}
    usable_transitions = 0

    for row in kin:
        sid = row["step_id"]
        for ak, a in row["arms"].items():
            act = a["actual"]
            if act["x"] is None or act["y"] is None or act["z"] is None:
                continue
            usable_transitions += 1
            cmd = a["cmd"]

            cmd_xy = math.hypot(cmd["x"], cmd["y"])
            err_xy = math.hypot(act["x"] - cmd["x"], act["y"] - cmd["y"])
            act_xy = math.hypot(act["x"], act["y"])
            if cmd_xy >= 4.0 and err_xy >= 4.0 and act_xy < 0.5 * cmd_xy:
                divergences.append({
                    "step_id": sid,
                    "arm": ak,
                    "kind": "xy_blocked",
                    "error_cm": round(err_xy, 2),
                    "evidence": (
                        f"Step {sid} ({ak}) commanded XY=({cmd['x']:+.1f}, {cmd['y']:+.1f}) cm "
                        f"but moved ({act['x']:+.1f}, {act['y']:+.1f}) cm (tracking error {err_xy:.1f} cm)."
                    ),
                })
                continue

            if cmd["z"] >= 8.0 and act["z"] < 0.5 * cmd["z"] and (cmd["z"] - act["z"]) >= 4.0:
                divergences.append({
                    "step_id": sid,
                    "arm": ak,
                    "kind": "lift_blocked",
                    "error_cm": round(cmd["z"] - act["z"], 2),
                    "evidence": (
                        f"Step {sid} ({ak}) commanded lift dz={cmd['z']:+.1f} cm "
                        f"but only moved {act['z']:+.1f} cm (blocked by {cmd['z'] - act['z']:.1f} cm)."
                    ),
                })
                continue

            drift_axes = [
                (ax, act[ax]) for ax in ("x", "y", "z")
                if abs(cmd[ax]) <= 0.5 and abs(act[ax]) >= 4.0
            ]
            if drift_axes:
                desc = ", ".join(f"{ax}:{val:+.1f}cm" for ax, val in drift_axes)
                divergences.append({
                    "step_id": sid,
                    "arm": ak,
                    "kind": "uncommanded_drift",
                    "error_cm": round(max(abs(v) for _, v in drift_axes), 2),
                    "evidence": f"Step {sid} ({ak}) experienced unexpected uncommanded displacement ({desc}) despite ~0 command.",
                })
                continue

            zb = a["before"].get("z")
            za = a["after"].get("z")
            if zb is not None and za is not None and cmd["z"] <= -8.0:
                shortfall = za - (zb + cmd["z"])
                if za >= 5.0 and shortfall >= 5.0:
                    elevated_z_stops.setdefault(ak, []).append({
                        "step_id": sid,
                        "arm": ak,
                        "z_after": za,
                        "cmd_z": cmd["z"],
                        "act_z": act["z"],
                        "shortfall": shortfall,
                    })

    for ak, stops in elevated_z_stops.items():
        if len(stops) >= 2:
            for st in stops:
                divergences.append({
                    "step_id": st["step_id"],
                    "arm": ak,
                    "kind": "repeated_elevated_z_collision",
                    "error_cm": round(st["shortfall"], 2),
                    "evidence": (
                        f"Step {st['step_id']} ({ak}) commanded dz={st['cmd_z']:+.1f} cm "
                        f"but stopped high at z={st['z_after']:.1f} cm (actual dz={st['act_z']:+.1f} cm, "
                        f"blocked {st['shortfall']:.1f} cm above target)."
                    ),
                })

    return divergences, usable_transitions


def select_vlm_keyframes(
    item: Mapping[str, Any],
    *,
    max_steps: int = 5,
    max_images: int = 10,
) -> list[dict[str, Any]]:
    """Select the highest-value steps with readable local images for on-demand VLM verification.

    Reserves at least 1 image per selected anchor/suspect step before allocating extra cameras
    so tight image budgets never drop the final anchor frame.
    """
    steps = get_steps(item)
    step_imgs: dict[int | str, list[dict[str, str]]] = {}
    step_order: list[int | str] = []
    step_by_id: dict[int | str, dict[str, Any]] = {}

    for idx, s in enumerate(steps):
        sid = step_id_of(s, idx)
        imgs = extract_step_images(s, item)
        if imgs:
            step_imgs[sid] = imgs
            step_order.append(sid)
            step_by_id[sid] = s

    if not step_order or max_steps <= 0 or max_images <= 0:
        return []

    priority_reasons: dict[int | str, list[str]] = {}

    def mark(sid: int | str, reason: str) -> None:
        if sid in step_imgs:
            priority_reasons.setdefault(sid, []).append(reason)

    for f in detect_cot_action_mismatches(item):
        mark(f["step_id"], f"cot_action_mismatch:{f['kind']}")

    stall = detect_contact_stall_loops(item)
    for cyc in stall.get("failed_grasp_cycles") or []:
        mark(cyc["close_step"], "failed_grasp_close")
        mark(cyc["lift_step"], "failed_grasp_lift")
    for st in stall.get("collision_stalls") or []:
        mark(st["step_id"], "collision_stall")
    for streak in stall.get("stagnation_streaks") or []:
        mark(streak[0], "stagnation_start")
    for streak in stall.get("error_streaks") or []:
        mark(streak[0], "tool_error_streak")

    divs, _ = detect_kinematic_divergences(item)
    for div in divs:
        mark(div["step_id"], f"kinematic:{div['kind']}")

    step_cap = min(max_steps, max_images)
    chosen_ids: list[int | str] = []

    def add_choice(sid: int | str) -> None:
        if sid in step_imgs and sid not in chosen_ids and len(chosen_ids) < step_cap:
            chosen_ids.append(sid)

    add_choice(step_order[0])
    if len(step_order) > 1:
        add_choice(step_order[-1])

    suspects = sorted(priority_reasons.keys(), key=lambda s: (-len(priority_reasons[s]), step_order.index(s)))
    for sid in suspects:
        add_choice(sid)

    if len(chosen_ids) < step_cap and len(step_order) >= 4:
        add_choice(step_order[len(step_order) // 2])

    chosen_ids.sort(key=lambda s: step_order.index(s))

    # Pass 1: reserve 1 primary image per selected step; Pass 2: distribute remaining budget round-robin
    alloc: dict[int | str, list[dict[str, str]]] = {sid: [step_imgs[sid][0]] for sid in chosen_ids}
    used = len(chosen_ids)
    cam_idx = 1
    per_step_max = 3 if len(chosen_ids) <= 3 else 2
    while used < max_images and cam_idx < per_step_max:
        progressed = False
        for sid in chosen_ids:
            if used >= max_images:
                break
            if cam_idx < len(step_imgs[sid]):
                alloc[sid].append(step_imgs[sid][cam_idx])
                used += 1
                progressed = True
        if not progressed:
            break
        cam_idx += 1

    return [
        {
            "step_id": sid,
            "reasons": priority_reasons.get(sid, ["anchor_frame"]),
            "images": alloc[sid],
            "step": step_by_id[sid],
        }
        for sid in chosen_ids
    ]


# ---- Registered Deterministic Analyzers -----------------------------------


@register
class EmbodiedCotActionMismatchAnalyzer(BaseAnalyzer):
    name = "embodied_cot_action_mismatch"
    route_rule = RouteRule(always=True)

    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        mode = detect_embodied_mode(item)
        steps = get_steps(item)
        if not steps:
            return build_embodied_result(
                error_id=self.name,
                name_en="CoT-Action Parameter Mismatch",
                name_zh="CoT—动作参数不一致",
                ability="Action Emission Fidelity",
                fault_side="model",
                interaction="Model Reasoning -> Action Emission",
                applicability="not_applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="Trajectory has no steps.",
                embodied_mode=mode,
            )

        findings = detect_cot_action_mismatches(item)
        succ = episode_succeeded(item)
        if not findings:
            return build_embodied_result(
                error_id=self.name,
                name_en="CoT-Action Parameter Mismatch",
                name_zh="CoT—动作参数不一致",
                ability="Action Emission Fidelity",
                fault_side="model",
                interaction="Model Reasoning -> Action Emission",
                applicability="applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="No numerical/sign contradiction or self-admitted action slip detected between CoT and emitted actions.",
                embodied_mode=mode,
            )

        ev_steps = [f["step_id"] for f in findings]
        ev_texts = [f["evidence"] for f in findings]
        recovered = True if succ is True else (False if succ is False else None)
        if succ is False:
            severity = "critical_failure"
        elif len(findings) >= 2:
            severity = "major_inefficiency"
        else:
            severity = "minor_recovered"

        return build_embodied_result(
            error_id=self.name,
            name_en="CoT-Action Parameter Mismatch",
            name_zh="CoT—动作参数不一致",
            ability="Action Emission Fidelity",
            fault_side="model",
            interaction="Model Reasoning -> Action Emission",
            applicability="applicable",
            detected=True,
            confidence=0.95,
            severity=severity,
            recovered=recovered,
            evidence_steps=ev_steps,
            evidence=ev_texts,
            reason=f"Detected {len(findings)} CoT-to-action parameter/sign mismatch(es) at step(s) {ev_steps}.",
            embodied_mode=mode,
            extra_details={"mismatch_kinds": [f["kind"] for f in findings]},
        )


@register
class EmbodiedContactStallLoopAnalyzer(BaseAnalyzer):
    name = "embodied_contact_stall_loop"
    route_rule = RouteRule(always=True)

    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        mode = detect_embodied_mode(item)
        steps = get_steps(item)
        if len(steps) < 3:
            return build_embodied_result(
                error_id=self.name,
                name_en="Contact Stall & Repeated Retry Loop",
                name_zh="碰停与抓空重复循环",
                ability="Closed-Loop Recovery",
                fault_side="model",
                interaction="Model <-> Physical Environment",
                applicability="not_applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="Trajectory has fewer than 3 steps; loop detection not applicable.",
                embodied_mode=mode,
            )

        info = detect_contact_stall_loops(item)
        succ = episode_succeeded(item)
        ev_steps: list[int | str] = []
        ev_texts: list[str] = []

        if mode == "direct_action":
            cycles = info.get("failed_grasp_cycles") or []
            stalls = info.get("collision_stalls") or []
            streaks = info.get("stagnation_streaks") or []

            if len(cycles) >= 2:
                for c in cycles:
                    sid = c["lift_step"]
                    if sid not in ev_steps:
                        ev_steps.append(sid)
                        ev_texts.append(
                            f"Failed grasp-lift cycle ({c['arm']}): closed at step {c['close_step']} "
                            f"(width={c['w_closed']}) then lifted at step {c['lift_step']} -> empty/slipped (width={c['w_lifted']})."
                        )
            if len(stalls) >= 3:
                for st in stalls:
                    sid = st["step_id"]
                    if sid not in ev_steps:
                        ev_steps.append(sid)
                        ev_texts.append(
                            f"Repeated elevated contact stall ({st['arm']}) at step {sid}: commanded dz={st['cmd_z']:+.1f} cm "
                            f"but stopped at z={st['z']:.1f} cm ({st['shortfall']:.1f} cm short)."
                        )
            for streak in streaks:
                sid = streak[0]
                if sid not in ev_steps:
                    ev_steps.append(sid)
                    ev_texts.append(f"Stagnant no-progress streak across steps {streak}.")

            detected = bool(ev_steps)
            reason = (
                f"Detected repeated physical retry/stall loop ({len(cycles)} failed grasp cycles, "
                f"{len(stalls)} repeated collision stalls, {len(streaks)} stagnant streaks)."
                if detected
                else "No repeated failed grasp cycles, collision stalls, or no-progress loops detected."
            )
        else:
            err_streaks = info.get("error_streaks") or []
            rep_cmds = info.get("repeated_error_commands") or []
            for streak in err_streaks:
                sid = streak[0]
                if sid not in ev_steps:
                    ev_steps.append(sid)
                    ev_texts.append(f"Consecutive tool/script error streak across steps {streak}.")
            for sids in rep_cmds:
                sid = sids[0]
                if sid not in ev_steps:
                    ev_steps.append(sid)
                    ev_texts.append(f"Repeated failing command/script pattern across steps {sids}.")
            detected = bool(ev_steps)
            reason = (
                f"Detected repeated execution error/retry loop ({len(err_streaks)} error streak(s), {len(rep_cmds)} repeated failing command(s))."
                if detected
                else "No consecutive error streak or repeated failing command loop detected."
            )

        recovered = (True if succ is True else (False if succ is False else None)) if detected else None
        severity = "none" if not detected else ("critical_failure" if succ is False else "major_inefficiency")

        return build_embodied_result(
            error_id=self.name,
            name_en="Contact Stall & Repeated Retry Loop",
            name_zh="碰停与抓空重复循环",
            ability="Closed-Loop Recovery",
            fault_side="model",
            interaction="Model <-> Physical Environment",
            applicability="applicable",
            detected=detected,
            confidence=0.92 if detected else 0.0,
            severity=severity,
            recovered=recovered,
            evidence_steps=ev_steps,
            evidence=ev_texts,
            reason=reason,
            embodied_mode=mode,
            extra_details={"loop_summary": info},
        )


@register
class EmbodiedKinematicDivergenceAnalyzer(BaseAnalyzer):
    name = "embodied_kinematic_divergence"
    route_rule = RouteRule(always=True)

    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        mode = detect_embodied_mode(item)
        steps = get_steps(item)
        if mode != "direct_action" or not _is_delta_action_protocol(item, steps):
            return build_embodied_result(
                error_id=self.name,
                name_en="Kinematic Command-Execution Divergence",
                name_zh="运动学指令—执行偏离",
                ability="Physical Kinematics & Contact",
                fault_side="environment",
                interaction="Action Command -> Environment Kinematics",
                applicability="not_applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="Per-step delta direct-action pose commands are not applicable to this trajectory.",
                embodied_mode=mode,
            )

        divs, usable_transitions = detect_kinematic_divergences(item)
        if usable_transitions == 0:
            return build_embodied_result(
                error_id=self.name,
                name_en="Kinematic Command-Execution Divergence",
                name_zh="运动学指令—执行偏离",
                ability="Physical Kinematics & Contact",
                fault_side="environment",
                interaction="Action Command -> Environment Kinematics",
                applicability="insufficient_evidence",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="Consecutive proprioception state observations are missing; cannot measure commanded vs executed pose deltas.",
                missing_evidence=["Consecutive pre- and post-action robot pose states"],
                embodied_mode=mode,
            )

        succ = episode_succeeded(item)
        if not divs:
            return build_embodied_result(
                error_id=self.name,
                name_en="Kinematic Command-Execution Divergence",
                name_zh="运动学指令—执行偏离",
                ability="Physical Kinematics & Contact",
                fault_side="environment",
                interaction="Action Command -> Environment Kinematics",
                applicability="applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="All executed arm displacements closely match commanded pose deltas without unexpected blockage or drift.",
                embodied_mode=mode,
            )

        ev_steps: list[int | str] = []
        ev_texts: list[str] = []
        for d in divs:
            if d["step_id"] not in ev_steps:
                ev_steps.append(d["step_id"])
                ev_texts.append(d["evidence"])

        recovered = True if succ is True else (False if succ is False else None)
        if succ is False:
            severity = "critical_failure"
        elif len(ev_steps) >= 2:
            severity = "major_inefficiency"
        else:
            severity = "minor_recovered"

        kinds = sorted({d["kind"] for d in divs})
        return build_embodied_result(
            error_id=self.name,
            name_en="Kinematic Command-Execution Divergence",
            name_zh="运动学指令—执行偏离",
            ability="Physical Kinematics & Contact",
            fault_side="environment",
            interaction="Action Command -> Environment Kinematics",
            applicability="applicable",
            detected=True,
            confidence=0.90,
            severity=severity,
            recovered=recovered,
            evidence_steps=ev_steps,
            evidence=ev_texts,
            reason=f"Detected {len(ev_steps)} step(s) with significant command-vs-execution divergence ({', '.join(kinds)}).",
            embodied_mode=mode,
            extra_details={"divergence_kinds": kinds, "divergence_events": divs[:16]},
        )


# ---- Action Protocol, Lifecycle, Harness Collapse, CoT Degeneracy ---------


def _validate_direct_action_schema(obj: Mapping[str, Any]) -> str | None:
    if not obj:
        return "empty_or_unrecognized_action_schema"
    recognized = 0
    for part_key in _RECOGNIZED_ARM_PARTS:
        if part_key not in obj:
            continue
        recognized += 1
        pv = obj[part_key]
        if not isinstance(pv, Mapping) or not pv:
            return f"non_dict_part:{part_key}"
        for nested_bad in _RECOGNIZED_GRIPPER_PARTS:
            if nested_bad in pv:
                return f"invalid_schema_nesting:{nested_bad}_inside_{part_key}"
        for k, v in pv.items():
            if str(k).lower() not in _ALLOWED_ARM_FIELDS:
                return f"unknown_field:{part_key}.{k}"
            if not is_finite_real_number(v):
                return f"non_numeric_field:{part_key}.{k}"
    for grip_key in _RECOGNIZED_GRIPPER_PARTS:
        if grip_key not in obj:
            continue
        recognized += 1
        gv = obj[grip_key]
        if not isinstance(gv, Mapping) or not gv:
            return f"non_dict_part:{grip_key}"
        for k, v in gv.items():
            if str(k).lower() not in _ALLOWED_GRIPPER_FIELDS:
                return f"unknown_field:{grip_key}.{k}"
            if not is_finite_real_number(v):
                return f"non_numeric_field:{grip_key}.{k}"
    if recognized == 0:
        return "empty_or_unrecognized_action_schema"
    return None


def _extract_raw_action_obj(step: Mapping[str, Any]) -> tuple[dict[str, Any] | None, str | None]:
    """Return (parsed_dict_or_None, schema_or_parse_issue_or_None) for a Direct-Action step."""
    metric = step.get("metric") if isinstance(step.get("metric"), Mapping) else {}
    if metric.get("is_placeholder_step"):
        return None, None
    is_clipped_tail = bool(metric.get("is_logger_clipped_tail"))

    # 1. Prioritize authoritative structured robot_action tool calls
    events = normalize_step_events(step)
    for call in events.get("calls") or []:
        if not isinstance(call, Mapping):
            continue
        fn = call.get("function") if isinstance(call.get("function"), Mapping) else {}
        if str(fn.get("name") or "").lower() in ("robot_action", "direct_action", "action"):
            args = fn.get("arguments")
            if isinstance(args, Mapping):
                obj = dict(args)
                return obj, _validate_direct_action_schema(obj)
            if isinstance(args, str):
                obj, err = parse_strict_action_text(args)
                if err:
                    return None, None if is_clipped_tail else err
                assert obj is not None
                return obj, _validate_direct_action_schema(obj)

    # 2. Fallback to raw assistant_content
    asst = step.get("assistant_content") if isinstance(step.get("assistant_content"), Mapping) else {}
    raw_content = str(asst.get("content") or "")
    rc = step_reasoning(step)

    if "<think>" in raw_content and "</think>" not in raw_content:
        return None, None if is_clipped_tail else "unclosed_think_truncation"

    if "```" in raw_content:
        obj, err = parse_strict_action_text(raw_content)
        if err:
            return None, None if is_clipped_tail else err
        assert obj is not None
        return obj, _validate_direct_action_schema(obj)

    stripped_body = step_assistant_text(step).replace("<|im_end|>", "").strip()
    if stripped_body:
        candidate = stripped_body
        if not candidate.startswith("{") and "{" in candidate:
            if is_clipped_tail:
                candidate = candidate[candidate.find("{"):]
            else:
                return None, "missing_json_action"
        obj, err = parse_strict_action_text(candidate)
        if err:
            return None, None if is_clipped_tail else err
        assert obj is not None
        return obj, _validate_direct_action_schema(obj)

    if rc and not is_clipped_tail:
        return None, "missing_json_action"
    return None, None


def detect_protocol_or_budget_failures(item: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Detect Direct-Action/Code-as-Policy protocol errors, token-budget truncations, and absolute-vs-delta confusion."""
    mode = detect_embodied_mode(item)
    steps = get_steps(item)
    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    findings: list[dict[str, Any]] = []
    seen_keys: set[tuple[int | str, str]] = set()

    def add_finding(sid: int | str, kind: str, evidence: str) -> None:
        if (sid, kind) not in seen_keys:
            seen_keys.add((sid, kind))
            findings.append({"step_id": sid, "kind": kind, "evidence": evidence})

    last_sid = step_id_of(steps[-1], len(steps) - 1) if steps else 1

    parse_err = meta.get("parse_error")
    end_reason = str(meta.get("end_reason") or "").strip().lower()
    if parse_err:
        add_finding(
            last_sid,
            "action_parse_error",
            f"Step {last_sid} terminated with action parse/schema error: {parse_err}.",
        )
    if end_reason == "budget":
        add_finding(
            last_sid,
            "per_turn_or_episode_budget_truncation",
            f"Step {last_sid} terminated by token/turn budget exhaustion (end_reason='budget', generated_tokens={meta.get('generated_tokens')}, num_turns={meta.get('num_turns')}).",
        )

    is_delta_protocol = _is_delta_action_protocol(item, steps)

    for idx, step in enumerate(steps):
        sid = step_id_of(step, idx)
        metric = step.get("metric") if isinstance(step.get("metric"), Mapping) else {}
        vllm_fr = str(metric.get("vllm_finish_reason") or "").strip().lower()
        stop_rsn = str(metric.get("stop_reason") or "").strip().lower()
        if vllm_fr == "length" or stop_rsn == "max_tokens":
            add_finding(
                sid,
                "token_length_truncation",
                f"Step {sid} generation hit token cap (finish_reason={vllm_fr or stop_rsn}).",
            )

        if mode == "direct_action":
            raw_obj, issue = _extract_raw_action_obj(step)
            if issue:
                add_finding(
                    sid,
                    issue,
                    f"Step {sid} violated Direct-Action output protocol ({issue}).",
                )
            if raw_obj and is_delta_protocol:
                for ak in _RECOGNIZED_ARM_PARTS:
                    ca = raw_obj.get(ak)
                    if not isinstance(ca, Mapping):
                        continue
                    vals = {k: ca.get(k, 0.0) for k in ("x", "y", "z", "roll", "pitch")}
                    if not all(is_finite_real_number(v) for v in vals.values()):
                        continue
                    dx, dy, dz = float(vals["x"]), float(vals["y"]), float(vals["z"])
                    droll, dpitch = float(vals["roll"]), float(vals["pitch"])
                    abs_like_angle = abs(droll) >= 2.5 or abs(dpitch) >= 2.5
                    abs_like_xyz = abs(dx) >= 40.0 or abs(dz) >= 38.0 or (
                        abs(dx) >= 18.0 and abs(dy) >= 18.0 and abs(dz) >= 25.0
                    )
                    if abs_like_angle or abs_like_xyz:
                        add_finding(
                            sid,
                            "absolute_vs_delta_confusion",
                            (
                                f"Step {sid} ({ak}) emitted implausible delta command "
                                f"(x={dx:+.1f}, y={dy:+.1f}, z={dz:+.1f} cm; roll={droll:+.2f}, pitch={dpitch:+.2f} rad), "
                                "consistent with absolute-vs-delta confusion or runaway swing."
                            ),
                        )

    return findings


@register
class EmbodiedActionProtocolOrBudgetFailureAnalyzer(BaseAnalyzer):
    name = "embodied_action_protocol_or_budget_failure"
    route_rule = RouteRule(always=True)

    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        mode = detect_embodied_mode(item)
        steps = get_steps(item)
        if not steps:
            return build_embodied_result(
                error_id=self.name,
                name_en="Action Protocol & Token-Budget Truncation Failure",
                name_zh="动作协议损坏与单轮预算截断",
                ability="Action Protocol & Output Budget",
                fault_side="model",
                interaction="Model Generation -> Action Parser",
                applicability="not_applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="Trajectory has no steps.",
                embodied_mode=mode,
            )

        findings = detect_protocol_or_budget_failures(item)
        succ = episode_succeeded(item)
        if not findings:
            return build_embodied_result(
                error_id=self.name,
                name_en="Action Protocol & Token-Budget Truncation Failure",
                name_zh="动作协议损坏与单轮预算截断",
                ability="Action Protocol & Output Budget",
                fault_side="model",
                interaction="Model Generation -> Action Parser",
                applicability="applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="All steps obeyed action schema/delta bounds without parse errors or token-budget truncation.",
                embodied_mode=mode,
            )

        ev_steps: list[int | str] = []
        ev_texts: list[str] = []
        for f in findings:
            sid = f["step_id"]
            if sid in ev_steps:
                ev_texts[ev_steps.index(sid)] += "; " + f["evidence"]
            else:
                ev_steps.append(sid)
                ev_texts.append(f["evidence"])

        kinds = sorted({f["kind"] for f in findings})
        recovered = True if succ is True else (False if succ is False else None)
        if succ is False:
            severity = "critical_failure"
        elif len(ev_steps) >= 2:
            severity = "major_inefficiency"
        else:
            severity = "minor_recovered"

        return build_embodied_result(
            error_id=self.name,
            name_en="Action Protocol & Token-Budget Truncation Failure",
            name_zh="动作协议损坏与单轮预算截断",
            ability="Action Protocol & Output Budget",
            fault_side="model",
            interaction="Model Generation -> Action Parser",
            applicability="applicable",
            detected=True,
            confidence=0.96,
            severity=severity,
            recovered=recovered,
            evidence_steps=ev_steps,
            evidence=ev_texts,
            reason=f"Detected {len(findings)} action protocol / budget-truncation issue(s): {', '.join(kinds)}.",
            embodied_mode=mode,
            extra_details={"protocol_failure_kinds": kinds},
        )


def _has_end_protocol_call(item: Mapping[str, Any]) -> bool:
    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    if meta.get("has_end_call") is True:
        return True
    for step in get_steps(item):
        ev = normalize_step_events(step)
        for c in ev.get("calls") or []:
            if not isinstance(c, Mapping):
                continue
            fn = c.get("function") if isinstance(c.get("function"), Mapping) else {}
            cname = str(fn.get("name") or c.get("name") or "")
            cargs = fn.get("arguments") if "arguments" in fn else c.get("arguments")
            if is_end_protocol_call(cname, cargs):
                return True
    return False


def _find_affirmative_completion_step(steps: Sequence[Mapping[str, Any]]) -> int | str | None:
    """Return the step_id of an un-retracted affirmative task-completion claim in the last 3 steps."""
    window = list(enumerate(steps))[-3:]
    claim_pos: int | None = None
    claim_sid: int | str | None = None

    for idx, step in window:
        text = (step_assistant_text(step) + "\n" + step_reasoning(step)).strip()
        if not text:
            continue
        affirmed_here = False
        for sent in re.split(r"(?<=[.!?\n])\s+|\n+", text):
            s = sent.strip()
            if not s or "?" in s:
                continue
            if _COMPLETION_CLAIM_RE.search(s) and not _COMPLETION_CONDITIONAL_RE.search(s):
                affirmed_here = True
                break
        if affirmed_here:
            claim_pos = idx
            claim_sid = step_id_of(step, idx)
        elif claim_pos is not None and _COMPLETION_RETRACT_RE.search(text):
            claim_pos = None
            claim_sid = None
    return claim_sid


@register
class EmbodiedExecutionBudgetOrFinalizationFailureAnalyzer(BaseAnalyzer):
    name = "embodied_execution_budget_or_finalization_failure"
    route_rule = RouteRule(always=True)

    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        mode = detect_embodied_mode(item)
        steps = get_steps(item)
        succ = episode_succeeded(item)
        meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}

        if not steps:
            return build_embodied_result(
                error_id=self.name,
                name_en="Execution Budget Exhaustion & Finalization Omission",
                name_zh="执行预算耗尽与终局协议漏调",
                ability="Execution Lifecycle & Protocol Completion",
                fault_side="model",
                interaction="Model Execution -> Environment Lifecycle",
                applicability="not_applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="Trajectory has no steps.",
                embodied_mode=mode,
            )

        if succ is True:
            return build_embodied_result(
                error_id=self.name,
                name_en="Execution Budget Exhaustion & Finalization Omission",
                name_zh="执行预算耗尽与终局协议漏调",
                ability="Execution Lifecycle & Protocol Completion",
                fault_side="model",
                interaction="Model Execution -> Environment Lifecycle",
                applicability="applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="Episode completed successfully within execution and finalization budgets.",
                embodied_mode=mode,
            )

        last_sid = step_id_of(steps[-1], len(steps) - 1)
        reason_str = str(meta.get("reason") or meta.get("end_reason") or item.get("status") or "").strip().lower()
        ctrl_steps = safe_int(meta.get("control_steps"))
        if ctrl_steps is None:
            ctrl_steps = safe_int(meta.get("executed_env_steps"))
        num_turns = safe_int(meta.get("num_turns"))
        if num_turns is None:
            num_turns = len(steps)
        elapsed_s = safe_float(meta.get("elapsed_s"))

        ev_steps: list[int | str] = []
        ev_texts: list[str] = []
        subkinds: list[str] = []

        if mode == "code_as_policy" and reason_str in ("timeout", "finished", "max_turns"):
            claim_sid = _find_affirmative_completion_step(steps)
            has_end = _has_end_protocol_call(item)
            if claim_sid is not None and not has_end and (ctrl_steps is None or ctrl_steps > 0):
                subkinds.append("finalization_omission")
                ev_steps.append(claim_sid)
                ev_texts.append(
                    f"Step {claim_sid} affirmatively declared the task complete (control_steps={ctrl_steps}) "
                    f"but never invoked an episode termination call (`*.py end` / `.end()` / `finalize()`), causing {reason_str}."
                )

        if ctrl_steps is not None and ctrl_steps == 0 and reason_str not in ("parse", "budget"):
            if num_turns >= 5 or (elapsed_s is not None and elapsed_s >= 300.0):
                subkinds.append("zero_control_paralysis")
                if last_sid not in ev_steps:
                    ev_steps.append(last_sid)
                    ev_texts.append(
                        f"Episode failed ({reason_str}) after {num_turns} turns (elapsed_s={elapsed_s}) "
                        "with 0 executed robot control steps (analysis/probing paralysis)."
                    )

        if reason_str == "step_guard" or (ctrl_steps is not None and ctrl_steps >= 10000):
            subkinds.append("step_guard_runaway")
            if last_sid not in ev_steps:
                ev_steps.append(last_sid)
                ev_texts.append(
                    f"Episode exhausted the physics control-step guard (reason={reason_str}, control_steps={ctrl_steps}, turns={num_turns}) without achieving the goal."
                )
        elif mode == "direct_action" and reason_str == "env" and ctrl_steps is not None and ctrl_steps >= 250:
            subkinds.append("env_step_budget_exhausted")
            if last_sid not in ev_steps:
                ev_steps.append(last_sid)
                ev_texts.append(
                    f"Direct-Action rollout exhausted the simulator step budget (executed_env_steps={ctrl_steps} across {num_turns} turns) without completing the task."
                )

        if not subkinds:
            return build_embodied_result(
                error_id=self.name,
                name_en="Execution Budget Exhaustion & Finalization Omission",
                name_zh="执行预算耗尽与终局协议漏调",
                ability="Execution Lifecycle & Protocol Completion",
                fault_side="model",
                interaction="Model Execution -> Environment Lifecycle",
                applicability="applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason=f"Episode failed ({reason_str}) due to task/physical outcome rather than finalization omission, zero-control paralysis, or step-guard exhaustion.",
                embodied_mode=mode,
            )

        return build_embodied_result(
            error_id=self.name,
            name_en="Execution Budget Exhaustion & Finalization Omission",
            name_zh="执行预算耗尽与终局协议漏调",
            ability="Execution Lifecycle & Protocol Completion",
            fault_side="model",
            interaction="Model Execution -> Environment Lifecycle",
            applicability="applicable",
            detected=True,
            confidence=0.95,
            severity="critical_failure",
            recovered=False,
            evidence_steps=ev_steps,
            evidence=ev_texts,
            reason=f"Detected execution lifecycle failure ({', '.join(subkinds)}) terminating episode as {reason_str}.",
            embodied_mode=mode,
            extra_details={"lifecycle_subkinds": subkinds, "control_steps": ctrl_steps, "num_turns": num_turns},
        )


def detect_harness_context_collapse(item: Mapping[str, Any]) -> dict[str, Any]:
    """Extract deterministic harness context-window / autocompact thrashing telemetry."""
    steps = get_steps(item)
    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    valid_step_ids = {step_id_of(s, i) for i, s in enumerate(steps)}
    last_sid = step_id_of(steps[-1], len(steps) - 1) if steps else 1

    # Validate any pre-computed compaction events cleanly
    compactions: list[dict[str, Any]] = []
    for ce in (meta.get("compaction_events") or []):
        if not isinstance(ce, Mapping):
            continue
        csid = ce.get("step_id")
        ft = safe_int(ce.get("from_tokens"))
        tt = safe_int(ce.get("to_tokens"))
        if ft is not None and tt is not None and csid is not None:
            compactions.append({"step_id": csid if csid in valid_step_ids else last_sid, "from_tokens": ft, "to_tokens": tt})

    tok_seq: list[tuple[int, int | str, int]] = []
    length_steps: list[int | str] = [
        s for s in (meta.get("length_truncation_steps") or []) if s in valid_step_ids
    ]
    ptl_steps: list[int | str] = [
        s for s in (meta.get("prompt_too_long_steps") or []) if s in valid_step_ids
    ]

    def _add_ptl(sid: int | str) -> None:
        if sid not in ptl_steps:
            ptl_steps.append(sid)

    for idx, s in enumerate(steps):
        sid = step_id_of(s, idx)
        metric = s.get("metric") if isinstance(s.get("metric"), Mapping) else {}
        et = safe_int(metric.get("estimated_prompt_tokens"))
        if et is not None and et > 0:
            tok_seq.append((idx, sid, et))
        vfr = str(metric.get("vllm_finish_reason") or "").lower()
        sr = str(metric.get("stop_reason") or "").lower()
        if (vfr == "length" or sr == "max_tokens") and sid not in length_steps:
            length_steps.append(sid)
        for obs in normalize_step_events(s).get("observations") or []:
            if isinstance(obs, Mapping) and obs.get("is_error") is False:
                continue
            txt = str(obs.get("content") or "").lower() if isinstance(obs, Mapping) else str(obs).lower()
            if "prompt is too long" in txt or "context_length_exceeded" in txt or "maximum context length" in txt:
                _add_ptl(sid)

    if not compactions and len(tok_seq) >= 2:
        for i in range(1, len(tok_seq)):
            prev_idx, _, prev_t = tok_seq[i - 1]
            cur_idx, cur_sid, cur_t = tok_seq[i]
            if cur_idx == prev_idx + 1 and prev_t >= 80000 and cur_t * 10 <= prev_t * 7:
                compactions.append({"step_id": cur_sid, "from_tokens": prev_t, "to_tokens": cur_t})

    err_str = str(item.get("error") or "").lower()
    if "prompt is too long" in err_str or "context_length_exceeded" in err_str:
        _add_ptl(last_sid)

    meta_ptl_hits = safe_int(meta.get("prompt_too_long_hits")) or 0
    if meta_ptl_hits > 0 and not ptl_steps:
        _add_ptl(last_sid)
    ptl_hits = max(meta_ptl_hits, len(ptl_steps))

    meta_peak = safe_int(meta.get("prompt_token_peak"))
    prompt_peak = meta_peak if (meta_peak is not None and meta_peak > 0) else max((t for _, _, t in tok_seq), default=0)
    end_reason = str(meta.get("end_reason") or meta.get("reason") or item.get("status") or "").lower()
    window_exhausted = (prompt_peak >= 150000) and (end_reason in ("budget", "context", "length", "prompt_too_long"))

    return {
        "prompt_token_peak": prompt_peak,
        "compaction_events": compactions,
        "prompt_too_long_hits": ptl_hits,
        "prompt_too_long_steps": ptl_steps,
        "length_truncation_steps": length_steps,
        "window_exhausted": window_exhausted,
    }


@register
class EmbodiedHarnessContextCollapseAnalyzer(BaseAnalyzer):
    name = "embodied_harness_context_collapse"
    route_rule = RouteRule(always=True)

    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        mode = detect_embodied_mode(item)
        steps = get_steps(item)
        if not steps:
            return build_embodied_result(
                error_id=self.name,
                name_en="Harness Context-Window & Autocompact Collapse",
                name_zh="Harness 上下文窗口与压缩塌方",
                ability="Harness Context Management",
                fault_side="harness",
                interaction="Harness Context Policy <-> Long-Horizon Trajectory",
                applicability="not_applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="Trajectory has no steps.",
                embodied_mode=mode,
            )

        info = detect_harness_context_collapse(item)
        succ = episode_succeeded(item)
        last_sid = step_id_of(steps[-1], len(steps) - 1)
        ev_steps: list[int | str] = []
        ev_texts: list[str] = []
        causes: list[str] = []

        if info["prompt_too_long_hits"] > 0:
            causes.append("prompt_too_long")
            for ptl_sid in (info.get("prompt_too_long_steps") or [last_sid])[:8]:
                if ptl_sid not in ev_steps:
                    ev_steps.append(ptl_sid)
                    ev_texts.append(
                        f"Step {ptl_sid} hit 'Prompt is too long' / context overflow "
                        f"(total_hits={info['prompt_too_long_hits']}, peak_prompt_tokens={info['prompt_token_peak']:,})."
                    )

        compactions = info["compaction_events"]
        if len(compactions) >= 3:
            causes.append("autocompact_thrashing")
            for ce in compactions[:8]:
                sid = ce["step_id"]
                if sid not in ev_steps:
                    ev_steps.append(sid)
                    ev_texts.append(
                        f"Step {sid} triggered major harness context compaction "
                        f"({ce['from_tokens']:,} -> {ce['to_tokens']:,} tokens; total {len(compactions)} compactions)."
                    )

        if info["window_exhausted"]:
            causes.append("context_window_exhausted")
            if last_sid not in ev_steps:
                ev_steps.append(last_sid)
                ev_texts.append(
                    f"Episode exhausted context window at peak {info['prompt_token_peak']:,} tokens."
                )

        if len(info["length_truncation_steps"]) >= 2 and info["prompt_token_peak"] >= 100000:
            causes.append("repeated_long_context_length_truncation")
            sid = info["length_truncation_steps"][0]
            if sid not in ev_steps:
                ev_steps.append(sid)
                ev_texts.append(
                    f"Repeated length truncation across steps {info['length_truncation_steps'][:6]} "
                    f"under high context load (peak={info['prompt_token_peak']:,})."
                )

        if not causes:
            return build_embodied_result(
                error_id=self.name,
                name_en="Harness Context-Window & Autocompact Collapse",
                name_zh="Harness 上下文窗口与压缩塌方",
                ability="Harness Context Management",
                fault_side="harness",
                interaction="Harness Context Policy <-> Long-Horizon Trajectory",
                applicability="applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="No harness prompt-too-long overflow, context exhaustion, or repeated autocompact thrashing detected.",
                embodied_mode=mode,
                extra_details={"context_telemetry": info},
            )

        recovered = True if succ is True else (False if succ is False else None)
        severity = "major_inefficiency" if succ is True else "critical_failure"

        return build_embodied_result(
            error_id=self.name,
            name_en="Harness Context-Window & Autocompact Collapse",
            name_zh="Harness 上下文窗口与压缩塌方",
            ability="Harness Context Management",
            fault_side="harness",
            interaction="Harness Context Policy <-> Long-Horizon Trajectory",
            applicability="applicable",
            detected=True,
            confidence=0.95,
            severity=severity,
            recovered=recovered,
            evidence_steps=ev_steps,
            evidence=ev_texts,
            reason=f"Detected harness-side context degradation ({', '.join(causes)}; compactions={len(compactions)}, peak={info['prompt_token_peak']:,}).",
            embodied_mode=mode,
            extra_details={"collapse_causes": causes, "context_telemetry": info},
        )


def _verbatim_repeat_ratio(words: list[str], n: int = 8) -> float:
    if len(words) < n * 4:
        return 0.0
    shingles = [tuple(words[i : i + n]) for i in range(len(words) - n + 1)]
    return 1.0 - (len(set(shingles)) / len(shingles))


def _has_repeated_long_block(text: str, min_len: int = 80, min_count: int = 3) -> bool:
    sents = [re.sub(r"\s+", " ", s.strip().lower()) for s in re.split(r"[.!?\n]+", text) if len(s.strip()) >= min_len]
    counts: dict[str, int] = {}
    for s in sents:
        counts[s] = counts.get(s, 0) + 1
        if counts[s] >= min_count:
            return True
    return False


@register
class EmbodiedCotReasoningDegeneracyAnalyzer(BaseAnalyzer):
    name = "embodied_cot_reasoning_degeneracy"
    route_rule = RouteRule(always=True)

    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        mode = detect_embodied_mode(item)
        steps = get_steps(item)
        if not steps:
            return build_embodied_result(
                error_id=self.name,
                name_en="CoT Reasoning Degeneracy & Oscillating Thrashing",
                name_zh="CoT 思维震荡与冗长复读退化",
                ability="Reasoning Conciseness & Stability",
                fault_side="model",
                interaction="Model Internal Reasoning",
                applicability="not_applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="Trajectory has no steps.",
                embodied_mode=mode,
            )

        verbatim_steps: list[tuple[int | str, float, int]] = []
        osc_steps: list[tuple[int | str, int, int]] = []
        bloat_steps: list[tuple[int | str, int]] = []
        over_1200_steps: list[tuple[int | str, int]] = []

        for idx, s in enumerate(steps):
            sid = step_id_of(s, idx)
            rc = step_reasoning(s)
            if not rc:
                continue
            words = re.findall(r"\S+", rc.lower())
            wc = len(words)
            if wc >= 220:
                rep_ratio = _verbatim_repeat_ratio(words, n=8)
                if rep_ratio >= 0.28 or _has_repeated_long_block(rc):
                    verbatim_steps.append((sid, rep_ratio, wc))
            flips = len(_OSCILLATION_PHRASE_RE.findall(rc))
            if wc >= 750 and flips >= 10:
                osc_steps.append((sid, flips, wc))
            if wc >= 1800:
                bloat_steps.append((sid, wc))
            if wc >= 1200:
                over_1200_steps.append((sid, wc))

        ev_steps: list[int | str] = []
        ev_texts: list[str] = []
        subkinds: list[str] = []

        def add_ev(sid: int | str, txt: str) -> None:
            if sid in ev_steps:
                ev_texts[ev_steps.index(sid)] += "; " + txt
            else:
                ev_steps.append(sid)
                ev_texts.append(txt)

        if verbatim_steps:
            subkinds.append("verbatim_repetition_loop")
            for sid, ratio, wc in verbatim_steps[:6]:
                add_ev(sid, f"Step {sid} CoT exhibits verbatim repetition loop (8-gram dup ratio={ratio:.2f}, {wc} words).")

        if osc_steps:
            subkinds.append("oscillating_reasoning_thrashing")
            for sid, flips, wc in osc_steps[:6]:
                add_ev(sid, f"Step {sid} CoT oscillates heavily ({flips} self-reversals/hesitations across {wc} words).")

        if bloat_steps:
            subkinds.append("extreme_single_turn_bloat")
            for sid, wc in bloat_steps[:6]:
                add_ev(sid, f"Step {sid} CoT is severely bloated ({wc} words in a single turn).")
        elif len(over_1200_steps) >= 3:
            subkinds.append("sustained_turn_bloat")
            for sid, wc in over_1200_steps[:6]:
                add_ev(sid, f"Step {sid} CoT exceeds 1,200 words ({wc} words; {len(over_1200_steps)} bloated turns total).")

        if not subkinds:
            return build_embodied_result(
                error_id=self.name,
                name_en="CoT Reasoning Degeneracy & Oscillating Thrashing",
                name_zh="CoT 思维震荡与冗长复读退化",
                ability="Reasoning Conciseness & Stability",
                fault_side="model",
                interaction="Model Internal Reasoning",
                applicability="applicable",
                detected=False,
                confidence=0.0,
                severity="none",
                recovered=None,
                evidence_steps=[],
                evidence=[],
                reason="No verbatim repetition loop, severe oscillating reasoning thrashing, or extreme turn bloat detected.",
                embodied_mode=mode,
            )

        all_flagged_steps: set[int | str] = set()
        for sid, _, _ in verbatim_steps:
            all_flagged_steps.add(sid)
        for sid, _, _ in osc_steps:
            all_flagged_steps.add(sid)
        for sid, _ in bloat_steps:
            all_flagged_steps.add(sid)
        if not bloat_steps and len(over_1200_steps) >= 3:
            for sid, _ in over_1200_steps:
                all_flagged_steps.add(sid)

        succ = episode_succeeded(item)
        recovered = True if succ is True else (False if succ is False else None)
        last_two = {step_id_of(s, i) for i, s in enumerate(steps[-2:], start=max(0, len(steps) - 2))}
        if succ is False and (bool(all_flagged_steps & last_two) or "verbatim_repetition_loop" in subkinds):
            severity = "critical_failure"
        elif succ is False or "verbatim_repetition_loop" in subkinds or len(all_flagged_steps) >= 3:
            severity = "major_inefficiency"
        else:
            severity = "minor_recovered"

        return build_embodied_result(
            error_id=self.name,
            name_en="CoT Reasoning Degeneracy & Oscillating Thrashing",
            name_zh="CoT 思维震荡与冗长复读退化",
            ability="Reasoning Conciseness & Stability",
            fault_side="model",
            interaction="Model Internal Reasoning",
            applicability="applicable",
            detected=True,
            confidence=0.92,
            severity=severity,
            recovered=recovered,
            evidence_steps=ev_steps,
            evidence=ev_texts,
            reason=f"Detected CoT reasoning degeneracy ({', '.join(subkinds)}) across {len(all_flagged_steps)} step(s).",
            embodied_mode=mode,
            extra_details={"degeneracy_subkinds": subkinds},
        )
