"""Unified embodied trajectory converter -> TraceCompass ACTF attempt JSON/JSONL.

Supports five source formats:
  1. Direct-Action multimodal blocks (`messages` with `content` image blocks, e.g. PEAR / TurboRUA)
  2. Direct-Action flat-image `<think>` format (`messages` + `images` array, e.g. Demo2Traj single/dual-arm)
  3. Direct-Action compact RL rollout logs (`trajectory_uid` + `end_reason` + `turn_texts_tail`)
  4. Code-as-Policy SFT JSONL (`messages` + `tools`)
  5. Code-as-Policy eval episode directory (`proxy_trace.jsonl` + `episode.json` + `agent_media/`)
"""
from __future__ import annotations

import argparse
import json
import os
import re
from pathlib import Path
from typing import Any, Iterable, Mapping

from .common import (
    IMAGE_EXTS,
    extract_pose_state,
    is_end_protocol_call,
    is_finite_real_number,
    map_container_media_path,
    parse_strict_action_text,
    resolve_media_path,
    safe_int,
    trusted_media_roots,
)

ROBOT_ACTION_TOOL = {
    "type": "function",
    "function": {
        "name": "robot_action",
        "description": (
            "Direct-action robot control command output as a JSON block specifying delta arm pose "
            "(x, y, z in cm; roll, pitch, yaw in rad) and gripper width delta (cm) for single-arm or dual-arm robots."
        ),
        "parameters": {
            "type": "object",
            "properties": {
                "arm": {"type": "object"},
                "gripper": {"type": "object"},
                "left_arm": {"type": "object"},
                "right_arm": {"type": "object"},
                "left_gripper": {"type": "object"},
                "right_gripper": {"type": "object"},
            },
        },
    },
}

_THINK_RE = re.compile(r"<think>(.*?)</think>", re.S)
_IMG_TAG_PLACEHOLDER_RE = re.compile(r"(\[[a-zA-Z0-9_]+\])?\s*<image>")
_DIRECT_ACTION_TOOL_NAMES = {"robot_action", "direct_action", "action"}


def _split_think(text: str) -> tuple[str, str]:
    m = _THINK_RE.search(text or "")
    if not m:
        return "", (text or "").strip()
    reasoning = m.group(1).strip()
    body = _THINK_RE.sub("", text or "", count=1).strip()
    return reasoning, body


def _parse_action_args(text: str) -> dict[str, Any] | str:
    """Parse strictly one valid JSON action object, preserving raw text whenever invalid or multi-object."""
    raw_text = (text or "").replace("<|im_end|>", "").strip()
    parsed, err = parse_strict_action_text(raw_text)
    return parsed if (parsed is not None and err is None) else raw_text


def _extract_optional_outcome(record: Mapping[str, Any]) -> bool | None:
    """Preserve explicit boolean outcomes or numeric scores; return None when outcome is unknown."""
    for key in ("success", "correct"):
        val = record.get(key)
        if type(val) is bool:
            return val
    score = record.get("score")
    if is_finite_real_number(score):
        return float(score) > 0.0
    return None


def _resolve_img(raw_path: str, media_root: Path | None) -> str | None:
    if not raw_path or media_root is None:
        return None
    return resolve_media_path(raw_path, media_root=media_root)


def _extract_user_text_and_media(
    content: Any,
    *,
    flat_images_iter: list[str] | None = None,
    media_root: Path | None = None,
) -> tuple[str, list[dict[str, str]]]:
    """Flatten multimodal user content into clean text + containment-checked step media list."""
    media: list[dict[str, str]] = []
    if isinstance(content, list):
        text_parts: list[str] = []
        last_cam = "camera"
        for part in content:
            if isinstance(part, Mapping):
                ptype = part.get("type")
                if ptype in ("text", "input_text"):
                    txt = str(part.get("text") or "")
                    text_parts.append(txt)
                    stripped = txt.strip()
                    if stripped.startswith("[") and stripped.endswith("]") and len(stripped) <= 32:
                        last_cam = stripped[1:-1]
                elif ptype in ("image", "image_url"):
                    raw_p = part.get("path") or (
                        part.get("image_url", {}).get("url")
                        if isinstance(part.get("image_url"), Mapping)
                        else part.get("image_url")
                    ) or ""
                    resolved = _resolve_img(str(raw_p), media_root)
                    if resolved:
                        media.append({"camera": last_cam, "path": resolved})
                    text_parts.append(f"[image: {raw_p}]")
                else:
                    text_parts.append(json.dumps(dict(part), ensure_ascii=False))
            else:
                text_parts.append(str(part))
        return "\n".join(text_parts), media

    text = str(content or "")
    if flat_images_iter is not None and "<image>" in text:
        def _repl(match: re.Match[str]) -> str:
            cam_tok = match.group(1) or ""
            cam = cam_tok.strip("[]") or f"cam_{len(media) + 1}"
            raw_p = flat_images_iter.pop(0) if flat_images_iter else ""
            resolved = _resolve_img(raw_p, media_root)
            if resolved:
                media.append({"camera": cam, "path": resolved})
            prefix = f"{cam_tok}" if cam_tok else ""
            return f"{prefix}[image: {raw_p}]" if raw_p else match.group(0)

        text = _IMG_TAG_PLACEHOLDER_RE.sub(_repl, text)
    return text, media


def _infer_media_root_for_flat_images(images: list[str], fallback: Path | None) -> Path | None:
    if fallback is not None:
        return fallback
    env_roots = trusted_media_roots(None)
    existing_parents: list[Path] = []
    for raw in images[:12]:
        p = Path(str(raw))
        if not p.is_absolute():
            continue
        try:
            rp = p.resolve()
        except OSError:
            continue
        if env_roots and not any(_is_path_within(rp, r) for r in env_roots):
            continue
        if rp.is_file():
            existing_parents.append(rp.parent)
    if not existing_parents:
        return None
    if len(existing_parents) == 1:
        common = existing_parents[0]
    else:
        try:
            common = Path(os.path.commonpath([str(ep) for ep in existing_parents]))
        except ValueError:
            common = existing_parents[0]
    # Refuse filesystem root as an inferred media_root
    if common == common.parent:
        return None
    return common if common.is_dir() else existing_parents[0]


def detect_record_format(record: Mapping[str, Any]) -> str:
    if isinstance(record.get("trajectory"), Mapping) and isinstance(record["trajectory"].get("steps"), list):
        return "actf"
    if "trajectory_uid" in record and ("end_reason" in record or "turn_texts_tail" in record):
        return "direct_action_rl"
    msgs = record.get("messages")
    if not isinstance(msgs, list):
        raise ValueError("Unsupported record: missing 'messages' or 'trajectory.steps'")

    # Recognize direct-action tools before assuming Code-as-Policy
    tools = record.get("tools") if isinstance(record.get("tools"), list) else []
    tool_names: set[str] = set()
    for t in tools:
        if isinstance(t, Mapping):
            fn = t.get("function") if isinstance(t.get("function"), Mapping) else {}
            nm = str(fn.get("name") or t.get("name") or "").lower()
            if nm:
                tool_names.add(nm)
    for m in msgs[:12]:
        if not isinstance(m, Mapping):
            continue
        for c in m.get("tool_calls") or []:
            if isinstance(c, Mapping):
                fn = c.get("function") if isinstance(c.get("function"), Mapping) else {}
                nm = str(fn.get("name") or c.get("name") or "").lower()
                if nm:
                    tool_names.add(nm)

    if tool_names and tool_names.issubset(_DIRECT_ACTION_TOOL_NAMES):
        return "direct_action_blocks"
    if tool_names - _DIRECT_ACTION_TOOL_NAMES:
        return "code_as_policy_messages"
    for m in msgs[:12]:
        if isinstance(m, Mapping) and m.get("role") == "tool":
            return "code_as_policy_messages"

    for m in msgs[:6]:
        if isinstance(m, Mapping) and m.get("role") == "user" and isinstance(m.get("content"), list):
            return "direct_action_blocks"
    if isinstance(record.get("images"), list) or any(
        isinstance(m, Mapping) and m.get("role") == "assistant" and "<think>" in str(m.get("content") or "")
        for m in msgs[:6]
    ):
        return "direct_action_swift"
    return "direct_action_blocks"


def convert_direct_action_record(
    record: Mapping[str, Any],
    *,
    media_root: Path | None = None,
    default_task_id: str = "direct_action_sample",
    model_name: str | None = None,
    harness_name: str | None = None,
    benchmark_name: str | None = None,
) -> dict[str, Any]:
    msgs = list(record.get("messages") or [])
    flat_imgs = list(record.get("images") or []) if isinstance(record.get("images"), list) else None
    effective_media_root = media_root
    if effective_media_root is None and flat_imgs:
        effective_media_root = _infer_media_root_for_flat_images(flat_imgs, None)

    sys_parts: list[str] = []
    turns: list[tuple[str, list[dict[str, str]], Mapping[str, Any]]] = []
    cur_user_text = ""
    cur_user_media: list[dict[str, str]] = []

    for m in msgs:
        if not isinstance(m, Mapping):
            continue
        role = m.get("role")
        if role in ("system", "developer"):
            t, _ = _extract_user_text_and_media(m.get("content"), media_root=effective_media_root)
            if t:
                sys_parts.append(t)
        elif role in ("user", "tool"):
            t, med = _extract_user_text_and_media(
                m.get("content"),
                flat_images_iter=flat_imgs if role == "user" else None,
                media_root=effective_media_root,
            )
            cur_user_text = (cur_user_text + "\n" + t).strip() if cur_user_text else t
            cur_user_media.extend(med)
        elif role == "assistant":
            turns.append((cur_user_text, cur_user_media, m))
            cur_user_text = ""
            cur_user_media = []
    trailing_obs_text = cur_user_text

    sys_prompt = "\n".join(sys_parts).strip()
    outcome = _extract_optional_outcome(record)
    steps: list[dict[str, Any]] = []
    robot_type = "single_arm"
    for idx, (u_txt, u_media, a_msg) in enumerate(turns, 1):
        if idx == 1:
            st0 = extract_pose_state(u_txt)
            if "left_arm" in st0 or "right_arm" in st0:
                robot_type = "dual_arm"

        raw_rc = a_msg.get("reasoning_content")
        raw_content = a_msg.get("content")
        content_str = (
            "\n".join(
                str(p.get("text") or "") if isinstance(p, Mapping) else str(p)
                for p in raw_content
            )
            if isinstance(raw_content, list)
            else str(raw_content or "")
        )
        if isinstance(raw_rc, str) and raw_rc.strip():
            rc = raw_rc.strip()
            a_body = content_str
        else:
            rc, a_body = _split_think(content_str)

        # Preserve structured direct-action tool calls if present before falling back to text parsing
        raw_tool_calls = a_msg.get("tool_calls") if isinstance(a_msg.get("tool_calls"), list) else []
        structured_calls: list[dict[str, Any]] = []
        primary_call_id = f"act_{idx}"
        primary_call_name = "robot_action"
        for tc_idx, raw_tc in enumerate(raw_tool_calls, 1):
            if not isinstance(raw_tc, Mapping):
                continue
            fn = raw_tc.get("function") if isinstance(raw_tc.get("function"), Mapping) else {}
            cname = str(fn.get("name") or raw_tc.get("name") or "")
            if cname.lower() not in _DIRECT_ACTION_TOOL_NAMES:
                continue
            cid = str(raw_tc.get("id") or f"act_{idx}_{tc_idx}")
            cargs = fn.get("arguments") if "arguments" in fn else raw_tc.get("arguments")
            if isinstance(cargs, Mapping):
                norm_args: Any = dict(cargs)
            elif isinstance(cargs, str):
                norm_args = _parse_action_args(cargs)
            else:
                norm_args = cargs
            if not structured_calls:
                primary_call_id = cid
                primary_call_name = cname
            structured_calls.append({
                "id": cid,
                "type": "function",
                "function": {"name": cname, "arguments": norm_args},
            })

        if structured_calls:
            step_tool_calls = structured_calls
        else:
            args = _parse_action_args(a_body)
            step_tool_calls = [
                {
                    "id": primary_call_id,
                    "type": "function",
                    "function": {"name": primary_call_name, "arguments": args},
                }
            ]

        if idx < len(turns):
            next_obs = turns[idx][0]
        elif trailing_obs_text:
            next_obs = trailing_obs_text
        elif outcome is True:
            next_obs = "Action executed; episode terminated with task_success=True."
        elif outcome is False:
            next_obs = f"Action executed; episode terminated with task_success=False ({record.get('reason', 'failed')})."
        else:
            next_obs = "Action executed; episode ended."

        step: dict[str, Any] = {
            "step_id": idx,
            "assistant_content": {
                "content": a_body,
                "reasoning_content": rc,
                "tool_calls": step_tool_calls,
            },
            "observation": [
                {
                    "tool_call_id": primary_call_id,
                    "name": primary_call_name,
                    "content": next_obs,
                }
            ],
            "media": u_media,
        }
        if idx == 1:
            step["system_prompt"] = sys_prompt
            step["user_content"] = u_txt
            step["tools"] = [ROBOT_ACTION_TOOL]
        steps.append(step)

    sample_id = record.get("sample_id") or record.get("episode_id") or default_task_id
    suite = record.get("suite") or record.get("source") or "embodied"
    task_num = record.get("task_id")
    if record.get("sample_id") and task_num is not None:
        task_id = f"{suite}__task{task_num}__{sample_id}"
    else:
        task_id = str(sample_id)

    source_kind = str(record.get("method") or record.get("source") or "direct_action")
    inferred_model = model_name or str(record.get("model") or record.get("method") or "direct_action_agent")
    inferred_harness = harness_name or f"direct_action_{robot_type}"
    inferred_bench = benchmark_name or str(suite)
    status = "completed" if outcome is True else (str(record.get("reason") or "failed") if outcome is False else "unknown")

    attempt: dict[str, Any] = {
        "task_id": task_id,
        "attempt_id": "1",
        "category": str(suite),
        "scenario": "embodied_manipulation",
        "benchmark": inferred_bench,
        "harness": inferred_harness,
        "model": inferred_model,
        "correct": outcome,
        "status": status,
        "meta": {
            "embodied_mode": "direct_action",
            "robot_type": robot_type,
            "sample_id": str(sample_id),
            "suite": str(suite),
            "source": source_kind,
            "instruction": str(record.get("instruction") or ""),
            "media_root": str(effective_media_root.resolve()) if effective_media_root else None,
        },
        "trajectory": {
            "schema_version": "ACTF_v1.0",
            "steps": steps,
        },
    }
    if task_num is not None:
        attempt["meta"]["benchmark_task_id"] = task_num
    return attempt


def convert_code_as_policy_messages(
    record: Mapping[str, Any],
    *,
    media_root: Path | None = None,
    default_task_id: str = "code_as_policy_sample",
    model_name: str | None = None,
    harness_name: str | None = None,
    benchmark_name: str | None = None,
) -> dict[str, Any]:
    msgs = list(record.get("messages") or [])
    tools = list(record.get("tools") or [])
    steps: list[dict[str, Any]] = []
    pending_calls: dict[str, dict[str, Any]] = {}
    unmatched_obs: list[dict[str, Any]] = []
    ctx_sys: list[str] = []
    ctx_user: list[str] = []
    ctx_media: list[dict[str, str]] = []
    has_end_call = False

    for m in msgs:
        if not isinstance(m, Mapping):
            continue
        role = m.get("role")
        if role in ("system", "developer"):
            t, _ = _extract_user_text_and_media(m.get("content"), media_root=media_root)
            if t:
                ctx_sys.append(t)
        elif role == "user":
            t, med = _extract_user_text_and_media(m.get("content"), media_root=media_root)
            if t:
                ctx_user.append(t)
            ctx_media.extend(med)
        elif role == "assistant":
            raw_rc = m.get("reasoning_content")
            t, _ = _extract_user_text_and_media(m.get("content"), media_root=media_root)
            if isinstance(raw_rc, str) and raw_rc.strip():
                rc, body = raw_rc.strip(), t
            else:
                rc, body = _split_think(t)
            calls = []
            for raw_call in (m.get("tool_calls") or []):
                if not isinstance(raw_call, Mapping):
                    continue
                fn = raw_call.get("function") if isinstance(raw_call.get("function"), Mapping) else {}
                args = fn.get("arguments")
                if isinstance(args, str):
                    try:
                        parsed = json.loads(args)
                    except Exception:
                        parsed = None
                    if isinstance(parsed, dict):
                        args = parsed
                cid = str(raw_call.get("id") or f"call_{len(steps) + 1}_{len(calls) + 1}")
                cname = str(fn.get("name") or "")
                cobj = {
                    "id": cid,
                    "type": "function",
                    "function": {"name": cname, "arguments": args},
                }
                if is_end_protocol_call(cname, args):
                    has_end_call = True
                calls.append(cobj)
            step: dict[str, Any] = {
                "step_id": len(steps) + 1,
                "assistant_content": {
                    "content": body,
                    "reasoning_content": rc,
                    "tool_calls": calls,
                },
                "observation": [],
                "media": list(ctx_media),
            }
            if ctx_sys:
                step["system_prompt"] = "\n".join(ctx_sys)
                ctx_sys.clear()
            if ctx_user:
                step["user_content"] = "\n".join(ctx_user)
                ctx_user.clear()
            ctx_media.clear()
            if not steps and tools:
                step["tools"] = tools
            for cobj in calls:
                pending_calls[cobj["id"]] = step
            steps.append(step)
        elif role == "tool":
            t, med = _extract_user_text_and_media(m.get("content"), media_root=media_root)
            tcid = str(m.get("tool_call_id") or "")
            obs_item: dict[str, Any] = {
                "tool_call_id": tcid,
                "name": str(m.get("name") or ""),
                "content": t,
            }
            if "is_error" in m:
                obs_item["is_error"] = bool(m.get("is_error"))
            elif "isError" in m:
                obs_item["is_error"] = bool(m.get("isError"))
            for code_key in ("exit_code", "returncode"):
                code_val = safe_int(m.get(code_key))
                if code_val is not None:
                    obs_item["exit_code"] = code_val
                    break
            target_step = pending_calls.get(tcid) if tcid else (steps[-1] if steps else None)
            if target_step is not None:
                target_step["observation"].append(obs_item)
                if med:
                    target_step.setdefault("media", []).extend(med)
            else:
                unmatched_obs.append(obs_item)

    tid = str(record.get("id") or record.get("data_id") or default_task_id)
    bench = benchmark_name or str(record.get("benchmark") or "code_as_policy")
    model = model_name or str(record.get("synthetic_model") or record.get("model") or "code_as_policy_agent")
    outcome = _extract_optional_outcome(record)
    status = "completed" if outcome is True else (str(record.get("reason") or "failed") if outcome is False else "unknown")

    meta: dict[str, Any] = {
        "embodied_mode": "code_as_policy",
        "source": str(record.get("source") or "code_as_policy_messages"),
        "has_end_call": has_end_call,
        "media_root": str(media_root.resolve()) if media_root else None,
    }
    if unmatched_obs:
        meta["unmatched_tool_observations"] = len(unmatched_obs)

    return {
        "task_id": tid,
        "attempt_id": "1",
        "category": bench,
        "scenario": "embodied_manipulation",
        "benchmark": bench,
        "harness": harness_name or "code_as_policy",
        "model": model,
        "correct": outcome,
        "status": status,
        "meta": meta,
        "trajectory": {
            "schema_version": "ACTF_v1.0",
            "steps": steps,
        },
    }


def convert_direct_action_rl_record(
    record: Mapping[str, Any],
    *,
    default_task_id: str = "direct_action_rl_sample",
    model_name: str | None = None,
    harness_name: str | None = None,
    benchmark_name: str | None = None,
) -> dict[str, Any]:
    """Convert a compact Direct-Action RL rollout record (`trajectory_uid` + `end_reason` + `turn_texts_tail`)."""
    tails = list(record.get("turn_texts_tail") or [])
    raw_nt = safe_int(record.get("num_turns"))
    num_turns = raw_nt if raw_nt is not None else len(tails)
    start_step = max(1, num_turns - len(tails) + 1) if tails else max(1, num_turns)

    ep_spec = record.get("episode_spec") if isinstance(record.get("episode_spec"), Mapping) else {}
    env_info = ep_spec.get("env") if isinstance(ep_spec.get("env"), Mapping) else {}
    suite = str(env_info.get("suite") or ep_spec.get("env_family") or "embodied_rl")
    tid_num = env_info.get("task_id")
    trial_num = env_info.get("trial_id")
    uid = str(record.get("trajectory_uid") or default_task_id)

    steps: list[dict[str, Any]] = []
    for offset, raw_txt in enumerate(tails):
        step_no = start_step + offset
        txt = str(raw_txt or "")
        is_clipped = len(txt) >= 580 and not txt.lstrip().startswith("<think>")
        cleaned = txt.replace("<|im_end|>", "").strip()
        if "</think>" in cleaned:
            rc_part, body_part = cleaned.split("</think>", 1)
            rc_part = rc_part.replace("<think>", "").strip()
            body_part = body_part.strip()
            args: dict[str, Any] | str = _parse_action_args(body_part) if body_part else ""
        elif "```" in cleaned and "<think>" not in cleaned:
            parsed_full, err_full = parse_strict_action_text(cleaned)
            if parsed_full is not None and err_full is None:
                idx_j = cleaned.find("```")
                rc_part = cleaned[:idx_j].strip()
                body_part = cleaned[idx_j:].strip()
                args = parsed_full
            else:
                rc_part = ""
                body_part = cleaned
                args = cleaned
        else:
            rc_part = cleaned.replace("<think>", "").strip()
            body_part = ""
            args = ""
        calls = []
        if body_part:
            calls.append({
                "id": f"act_{step_no}",
                "type": "function",
                "function": {"name": "robot_action", "arguments": args},
            })

        is_last = offset == len(tails) - 1
        end_reason = str(record.get("end_reason") or "")
        parse_err = record.get("parse_error")
        obs_msg = (
            f"RL rollout terminated: success={record.get('success')}, end_reason={end_reason}, "
            f"executed_env_steps={record.get('executed_env_steps')}, parse_error={parse_err}"
            if is_last
            else "Action executed in simulator (compact RL tail record; intermediate proprioception omitted)."
        )
        step: dict[str, Any] = {
            "step_id": step_no,
            "assistant_content": {
                "content": body_part or cleaned,
                "reasoning_content": rc_part,
                "tool_calls": calls,
            },
            "observation": [
                {
                    "tool_call_id": f"act_{step_no}",
                    "name": "robot_action",
                    "is_error": bool(is_last and (parse_err or end_reason in ("parse", "budget"))),
                    "content": obs_msg,
                }
            ],
            "media": [],
            "metric": {
                "is_logger_clipped_tail": is_clipped,
            },
        }
        if offset == 0:
            step["user_content"] = (
                f"Direct-Action RL rollout ({suite}, task_id={tid_num}, trial_id={trial_num}; "
                f"total_turns={num_turns}, executed_env_steps={record.get('executed_env_steps')})."
            )
            step["tools"] = [ROBOT_ACTION_TOOL]
        steps.append(step)

    if not steps and num_turns > 0:
        steps.append({
            "step_id": num_turns,
            "user_content": f"Direct-Action RL rollout ({suite}, task_id={tid_num}; total_turns={num_turns}, no tail text recorded).",
            "assistant_content": {"content": "", "reasoning_content": "", "tool_calls": []},
            "observation": [],
            "media": [],
            "metric": {"is_placeholder_step": True},
        })

    outcome = _extract_optional_outcome(record)
    end_reason = str(record.get("end_reason") or ("completed" if outcome is True else ("failed" if outcome is False else "unknown")))
    task_id = f"{suite}__task{tid_num}__trial{trial_num}__{uid}" if tid_num is not None else uid

    return {
        "task_id": task_id,
        "attempt_id": "1",
        "category": suite,
        "scenario": "embodied_manipulation",
        "benchmark": benchmark_name or suite,
        "harness": harness_name or "direct_action_rl",
        "model": model_name or f"policy_v{record.get('policy_version', 0)}",
        "correct": outcome,
        "status": "completed" if outcome is True else end_reason,
        "error": record.get("parse_error") or (None if outcome is True else (end_reason if outcome is False else None)),
        "meta": {
            "embodied_mode": "direct_action",
            "robot_type": "single_arm",
            "source": "direct_action_rl",
            "trajectory_uid": uid,
            "suite": suite,
            "benchmark_task_id": tid_num,
            "trial_id": trial_num,
            "end_reason": end_reason,
            "parse_error": record.get("parse_error"),
            "num_turns": num_turns,
            "executed_env_steps": safe_int(record.get("executed_env_steps")),
            "control_steps": safe_int(record.get("executed_env_steps")),
            "generated_tokens": safe_int(record.get("generated_tokens")),
            "prompt_len": safe_int(record.get("prompt_len")),
            "total_len": safe_int(record.get("total_len")),
            "duration_s": record.get("duration_s"),
            "is_tail_summary": len(tails) < num_turns,
            "has_clipped_tails": any(bool((s.get("metric") or {}).get("is_logger_clipped_tail")) for s in steps),
        },
        "trajectory": {
            "schema_version": "ACTF_v1.0",
            "steps": steps,
        },
    }


def _select_latest_media_file(media_root: Path, candidates: list[Path]) -> Path | None:
    root_res = media_root.resolve()
    valid: list[tuple[float, str, Path]] = []
    for p in candidates:
        resolved = resolve_media_path(str(p), media_root=root_res)
        if not resolved:
            continue
        rp = Path(resolved)
        try:
            mtime = rp.stat().st_mtime
        except OSError:
            mtime = 0.0
        valid.append((mtime, str(rp), rp))
    if not valid:
        return None
    valid.sort(key=lambda item: (item[0], item[1]))
    return valid[-1][2]


def _is_path_within(target: Path, parent: Path) -> bool:
    try:
        target.relative_to(parent)
        return True
    except ValueError:
        return False


def convert_code_as_policy_episode_dir(
    ep_dir: Path,
    *,
    media_root: Path | None = None,
    model_name: str | None = None,
    harness_name: str | None = None,
    benchmark_name: str | None = None,
) -> dict[str, Any]:
    """Convert a Code-as-Policy eval episode directory (`proxy_trace.jsonl` + `episode.json` + `agent_media/`)."""
    ep_dir = ep_dir.resolve()
    trace_file = ep_dir / "proxy_trace.jsonl"
    if not trace_file.is_file():
        raise FileNotFoundError(f"Missing proxy_trace.jsonl in {ep_dir}")

    ep_meta: dict[str, Any] = {}
    ep_json = ep_dir / "episode.json"
    if ep_json.is_file():
        try:
            ep_meta = json.loads(ep_json.read_text(encoding="utf-8"))
        except Exception:
            ep_meta = {}

    media_root_res: Path | None = None
    if media_root is not None:
        cand = media_root.resolve()
        if cand.is_dir():
            media_root_res = cand
    else:
        default_media = ep_dir / "agent_media"
        if default_media.is_dir():
            cand = default_media.resolve()
            # Reject symlinks escaping the episode directory
            if _is_path_within(cand, ep_dir):
                media_root_res = cand

    # Respect TRACECOMPASS_TRUSTED_MEDIA_ROOT before performing any conversion-time reads or directory walks
    allowed_roots = trusted_media_roots(media_root_res)
    if media_root_res is not None and not any(_is_path_within(media_root_res, r) for r in allowed_roots):
        media_root_res = None

    raw_turns: list[dict[str, Any]] = []
    for line in trace_file.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not line.strip():
            continue
        obj = json.loads(line)
        if obj.get("is_main", True):
            raw_turns.append(obj)

    steps: list[dict[str, Any]] = []
    call_to_step: dict[str, dict[str, Any]] = {}
    prompt_tokens_seq: list[tuple[int, int]] = []
    length_trunc_steps: list[int] = []
    has_end_call = False
    prompt_too_long_steps: list[int] = []

    for idx, turn_obj in enumerate(raw_turns, 1):
        est_toks = safe_int(turn_obj.get("estimated_prompt_tokens"))
        if est_toks is not None and est_toks > 0:
            prompt_tokens_seq.append((idx, est_toks))

        incoming = turn_obj.get("incoming_results") or []
        user_chunks: list[str] = []
        for ir in incoming:
            if not isinstance(ir, Mapping):
                continue
            kind = ir.get("kind")
            ir_txt = str(ir.get("text") or "")
            if kind == "user_text":
                txt = ir_txt.strip()
                if txt and not txt.startswith("<system-reminder>"):
                    user_chunks.append(txt)
            elif kind == "tool_result":
                tuid = str(ir.get("tool_use_id") or "")
                target_step = call_to_step.get(tuid) if tuid else (steps[-1] if steps else None)
                is_err = bool(ir.get("is_error"))
                if is_err and ("prompt is too long" in ir_txt.lower() or "context_length_exceeded" in ir_txt.lower()):
                    orig_sid = int(target_step["step_id"]) if target_step is not None else idx
                    if orig_sid not in prompt_too_long_steps:
                        prompt_too_long_steps.append(orig_sid)
                if target_step is not None:
                    obs_entry: dict[str, Any] = {
                        "tool_call_id": tuid,
                        "name": str(ir.get("tool_name") or ""),
                        "is_error": is_err,
                        "content": ir_txt,
                    }
                    fp = str(ir.get("file_path") or "")
                    if fp:
                        obs_entry["file_path"] = fp
                    target_step["observation"].append(obs_entry)
                    if fp and media_root_res and fp.lower().endswith(IMAGE_EXTS):
                        resolved = map_container_media_path(fp, media_root_res)
                        if resolved and not any(m["path"] == resolved for m in target_step["media"]):
                            target_step["media"].append({"camera": Path(resolved).stem, "path": resolved})

        resp = turn_obj.get("response") or {}
        vllm_fr = str(turn_obj.get("vllm_finish_reason") or "").strip().lower()
        stop_rsn = str(resp.get("stop_reason") or "").strip().lower()
        if vllm_fr == "length" or stop_rsn == "max_tokens":
            length_trunc_steps.append(idx)

        blocks = resp.get("content") if isinstance(resp.get("content"), list) else []
        think_parts: list[str] = []
        text_parts: list[str] = []
        calls: list[dict[str, Any]] = []
        step_media: list[dict[str, str]] = []

        for blk in blocks:
            if not isinstance(blk, Mapping):
                continue
            btype = blk.get("type")
            if btype == "thinking":
                th = str(blk.get("thinking") or blk.get("text") or "").strip()
                if th:
                    think_parts.append(th)
            elif btype == "text":
                tx = str(blk.get("text") or "").strip()
                if tx:
                    text_parts.append(tx)
            elif btype == "tool_use":
                tid_call = str(blk.get("id") or f"call_{idx}_{len(calls) + 1}")
                cname = str(blk.get("name") or "")
                cinput = blk.get("input")
                calls.append({
                    "id": tid_call,
                    "type": "function",
                    "function": {"name": cname, "arguments": cinput},
                })
                if is_end_protocol_call(cname, cinput):
                    has_end_call = True
                if cname.lower() == "read" and media_root_res and isinstance(cinput, Mapping):
                    fp = str(cinput.get("file_path") or "")
                    if fp.lower().endswith(IMAGE_EXTS):
                        resolved = map_container_media_path(fp, media_root_res)
                        if resolved and not any(m["path"] == resolved for m in step_media):
                            step_media.append({"camera": Path(resolved).stem, "path": resolved})

        step: dict[str, Any] = {
            "step_id": idx,
            "assistant_content": {
                "content": "\n".join(text_parts),
                "reasoning_content": "\n".join(think_parts),
                "tool_calls": calls,
            },
            "observation": [],
            "media": step_media,
            "metric": {
                "wall_s": turn_obj.get("wall_s"),
                "estimated_prompt_tokens": est_toks,
                "stop_reason": resp.get("stop_reason"),
                "vllm_finish_reason": turn_obj.get("vllm_finish_reason"),
            },
        }
        if user_chunks:
            step["user_content"] = "\n\n".join(user_chunks)
        for c in calls:
            call_to_step[c["id"]] = step
        steps.append(step)

    # Detect adjacent autocompact cliffs (>= 30% inclusive drop from >= 80k tokens)
    compaction_events: list[dict[str, int]] = []
    for i in range(1, len(prompt_tokens_seq)):
        prev_step, prev_tok = prompt_tokens_seq[i - 1]
        cur_step, cur_tok = prompt_tokens_seq[i]
        if cur_step == prev_step + 1 and prev_tok >= 80000 and cur_tok * 10 <= prev_tok * 7:
            compaction_events.append({"step_id": cur_step, "from_tokens": prev_tok, "to_tokens": cur_tok})

    # Inspect cc_stdout.jsonl for harness-level Prompt-is-too-long / stop telemetry
    cc_stop_reason = None
    cc_is_error = None
    cc_ptl = False
    cc_stdout = ep_dir / "cc_stdout.jsonl"
    if cc_stdout.is_file():
        cc_txt = cc_stdout.read_text(encoding="utf-8", errors="ignore")
        low_cc = cc_txt.lower()
        if "prompt is too long" in low_cc or "context_length_exceeded" in low_cc:
            cc_ptl = True
        for line in reversed(cc_txt.splitlines()):
            if not line.strip():
                continue
            try:
                last_cc = json.loads(line)
                if isinstance(last_cc, Mapping):
                    cc_stop_reason = last_cc.get("stop_reason")
                    cc_is_error = last_cc.get("is_error")
                    break
            except Exception:
                continue
    if cc_ptl and steps and int(steps[-1]["step_id"]) not in prompt_too_long_steps:
        prompt_too_long_steps.append(int(steps[-1]["step_id"]))

    # Attach strictly contained init & newest final checkpoint head images when available
    if steps and media_root_res:
        init_cands = [p for p in media_root_res.rglob("*head*.png") if "init" in str(p).lower()]
        init_head = _select_latest_media_file(media_root_res, init_cands)
        if init_head and not any(m["path"] == str(init_head) for m in steps[0]["media"]):
            steps[0]["media"].insert(0, {"camera": "init_head", "path": str(init_head)})

        post_cands = [
            p for p in media_root_res.rglob("*.png")
            if any(k in p.name.lower() for k in ("post_head", "final", "after"))
        ]
        final_img = _select_latest_media_file(media_root_res, post_cands)
        if final_img and not any(m["path"] == str(final_img) for m in steps[-1]["media"]):
            steps[-1]["media"].append({"camera": f"final_{final_img.stem}", "path": str(final_img)})

    ep_name = ep_dir.name
    parts = ep_name.split("__")
    inferred_model = model_name or (parts[0] if len(parts) >= 2 else "code_as_policy_agent")
    task_name = str(ep_meta.get("task") or (parts[1] if len(parts) >= 2 else ep_name))
    outcome = _extract_optional_outcome(ep_meta)
    reason = str(ep_meta.get("reason") or ("completed" if outcome is True else ("failed" if outcome is False else "unknown")))

    return {
        "task_id": ep_name,
        "attempt_id": "1",
        "category": task_name,
        "scenario": "embodied_manipulation",
        "benchmark": benchmark_name or "code_as_policy",
        "harness": harness_name or "code_as_policy",
        "model": inferred_model,
        "correct": outcome,
        "status": "completed" if outcome is True else reason,
        "error": None if outcome is True else (reason if outcome is False else None),
        "meta": {
            "embodied_mode": "code_as_policy",
            "task": task_name,
            "success": outcome,
            "reason": reason,
            "control_steps": safe_int(ep_meta.get("control_steps")),
            "elapsed_s": ep_meta.get("elapsed_s"),
            "protocol": ep_meta.get("protocol"),
            "prompt_token_peak": max((t for _, t in prompt_tokens_seq), default=0),
            "compaction_events": compaction_events,
            "prompt_too_long_hits": len(prompt_too_long_steps),
            "prompt_too_long_steps": prompt_too_long_steps,
            "length_truncation_steps": length_trunc_steps,
            "has_end_call": has_end_call,
            "cc_stop_reason": cc_stop_reason,
            "cc_is_error": cc_is_error,
            "media_root": str(media_root_res) if media_root_res else None,
            "source_dir": str(ep_dir),
        },
        "trajectory": {
            "schema_version": "ACTF_v1.0",
            "steps": steps,
        },
    }


def convert_any(
    source: Path,
    *,
    media_root: Path | None = None,
    limit: int | None = None,
    filter_ids: set[str] | None = None,
    model_name: str | None = None,
    harness_name: str | None = None,
    benchmark_name: str | None = None,
) -> list[dict[str, Any]]:
    """Auto-detect input path (episode dir, JSON, or JSONL) and return ACTF attempts."""
    if source.is_dir():
        if (source / "proxy_trace.jsonl").is_file():
            return [
                convert_code_as_policy_episode_dir(
                    source,
                    media_root=media_root,
                    model_name=model_name,
                    harness_name=harness_name,
                    benchmark_name=benchmark_name,
                )
            ]
        out: list[dict[str, Any]] = []
        for sub in sorted(source.iterdir()):
            if sub.is_dir() and (sub / "proxy_trace.jsonl").is_file():
                if filter_ids and sub.name not in filter_ids:
                    continue
                out.append(
                    convert_code_as_policy_episode_dir(
                        sub,
                        media_root=media_root,
                        model_name=model_name,
                        harness_name=harness_name,
                        benchmark_name=benchmark_name,
                    )
                )
                if limit and len(out) >= limit:
                    break
        return out

    inferred_media = media_root
    if inferred_media is None:
        for parent in list(source.parents)[:3]:
            if parent == parent.parent:
                continue
            if (parent / "media").is_dir():
                inferred_media = parent
                break

    records: Iterable[dict[str, Any]]
    if source.suffix.lower() == ".jsonl":
        def _iter_jsonl() -> Iterable[dict[str, Any]]:
            with source.open(encoding="utf-8") as f:
                for line in f:
                    if line.strip():
                        yield json.loads(line)
        records = _iter_jsonl()
    else:
        loaded = json.loads(source.read_text(encoding="utf-8"))
        records = loaded if isinstance(loaded, list) else [loaded]

    attempts: list[dict[str, Any]] = []
    for idx, rec in enumerate(records, 1):
        rec_id = str(
            rec.get("sample_id")
            or rec.get("episode_id")
            or rec.get("trajectory_uid")
            or rec.get("id")
            or f"{source.stem}_{idx}"
        )
        if filter_ids and rec_id not in filter_ids and rec_id[:12] not in filter_ids:
            continue
        fmt = detect_record_format(rec)
        if fmt == "actf":
            att = dict(rec)
        elif fmt == "direct_action_rl":
            att = convert_direct_action_rl_record(
                rec,
                default_task_id=rec_id,
                model_name=model_name,
                harness_name=harness_name,
                benchmark_name=benchmark_name,
            )
        elif fmt == "code_as_policy_messages":
            att = convert_code_as_policy_messages(
                rec,
                media_root=inferred_media,
                default_task_id=rec_id,
                model_name=model_name,
                harness_name=harness_name,
                benchmark_name=benchmark_name,
            )
        else:
            att = convert_direct_action_record(
                rec,
                media_root=inferred_media,
                default_task_id=rec_id,
                model_name=model_name,
                harness_name=harness_name,
                benchmark_name=benchmark_name,
            )
        attempts.append(att)
        if limit and len(attempts) >= limit:
            break
    return attempts


def _ensure_safe_output_path(dest: Path, source: Path, *, overwrite: bool) -> None:
    try:
        if dest.resolve() == source.resolve():
            raise SystemExit(f"Refusing to overwrite input source file: {dest}")
    except OSError:
        pass
    if dest.exists() and not overwrite:
        raise SystemExit(f"Output already exists (pass --overwrite to replace): {dest}")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(
        description="Convert embodied RUA traces (Direct-Action & Code-as-Policy) to TraceCompass ACTF attempts."
    )
    ap.add_argument("-i", "--input", type=Path, required=True, help="Source JSON, JSONL, or eval episode directory")
    ap.add_argument("-o", "--output", type=Path, required=True, help="Output JSON/JSONL file or directory")
    ap.add_argument("--media-root", type=Path, default=None, help="Trusted root directory for resolving image paths")
    ap.add_argument("--ids", nargs="*", default=None, help="Optional sample_id / episode_id / trajectory_uid filter")
    ap.add_argument("--limit", type=int, default=None, help="Max trajectories to convert")
    ap.add_argument("--model", default=None, help="Override model name metadata")
    ap.add_argument("--harness", default=None, help="Override harness name metadata")
    ap.add_argument("--benchmark", default=None, help="Override benchmark name metadata")
    ap.add_argument("--overwrite", action="store_true", help="Allow overwriting existing output files")
    args = ap.parse_args(argv)

    attempts = convert_any(
        args.input,
        media_root=args.media_root,
        limit=args.limit,
        filter_ids=set(args.ids) if args.ids else None,
        model_name=args.model,
        harness_name=args.harness,
        benchmark_name=args.benchmark,
    )
    if not attempts:
        raise SystemExit(f"No matching trajectories found in {args.input}")

    out = args.output
    if out.suffix.lower() == ".jsonl":
        _ensure_safe_output_path(out, args.input, overwrite=args.overwrite)
        out.parent.mkdir(parents=True, exist_ok=True)
        with out.open("w", encoding="utf-8") as f:
            for att in attempts:
                f.write(json.dumps(att, ensure_ascii=False) + "\n")
        print(f"OK wrote {len(attempts)} attempt(s) -> {out}")
    elif out.suffix.lower() == ".json":
        _ensure_safe_output_path(out, args.input, overwrite=args.overwrite)
        out.parent.mkdir(parents=True, exist_ok=True)
        payload = attempts[0] if len(attempts) == 1 else attempts
        out.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK wrote {len(attempts)} attempt(s) -> {out}")
    else:
        # Preflight collision-proof unique destination filenames before writing
        planned: list[tuple[Path, dict[str, Any]]] = []
        seen_names: set[str] = set()
        for att in attempts:
            base = re.sub(r"[^A-Za-z0-9_.-]+", "_", str(att["task_id"])).strip("_") or "attempt"
            fname = f"{base}.json"
            suffix = 2
            while fname.lower() in seen_names:
                fname = f"{base}__{suffix}.json"
                suffix += 1
            seen_names.add(fname.lower())
            dest = out / fname
            _ensure_safe_output_path(dest, args.input, overwrite=args.overwrite)
            planned.append((dest, att))
        out.mkdir(parents=True, exist_ok=True)
        for dest, att in planned:
            dest.write_text(json.dumps(att, ensure_ascii=False, indent=2), encoding="utf-8")
        print(f"OK wrote {len(planned)} attempt file(s) -> {out}")


if __name__ == "__main__":
    main()
