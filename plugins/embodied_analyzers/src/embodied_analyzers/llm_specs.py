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
import math
import os
import re
from collections import Counter
from dataclasses import dataclass
from typing import Any, Mapping, Sequence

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
    safe_int,
    step_assistant_text,
    step_id_of,
    step_reasoning,
)
from .deterministic import (
    detect_contact_stall_loops,
    detect_cot_action_mismatches,
    detect_kinematic_divergences,
    detect_protocol_or_budget_failures,
)

_CONTROL_CALL_KEYWORDS = ("ee_pose", "robot_client", "sim_client", "client", "move", "grasp", "push", "gripper", ".end(")
_DIRECT_ACTION_TOOL_NAMES = {"robot_action", "direct_action", "action"}
_CODE_EDIT_TOOLS = {"write", "edit", "notebookedit", "apply_patch"}
_STEP_ALIAS_RE = re.compile(r"(?i)^(?:step\s*#?\s*)?(\d+)$")
DEFAULT_MAX_LLM_CHARS = 120_000
MIN_MAX_LLM_CHARS = 4_000
_MIN_PROJECT_LIMIT = 140
_HEAD_META_KEEP_KEYS = (
    "robot_type",
    "suite",
    "task",
    "reason",
    "end_reason",
    "parse_error",
    "control_steps",
    "executed_env_steps",
    "source",
)
_COMPACTED_META_KEEP_KEYS = _HEAD_META_KEEP_KEYS + (
    "prompt_token_peak",
    "prompt_too_long_hits",
    "has_end_call",
)
# Progressive detail levels: (max_retained_steps, rc_lim, body_lim, call_lim, obs_lim, max_calls, max_obs)
_COMPACT_LEVELS: tuple[tuple[int, int, int, int, int, int, int], ...] = (
    (70, 1200, 600, 700, 700, 4, 4),
    (55, 800, 450, 500, 500, 3, 3),
    (40, 500, 300, 350, 350, 2, 2),
    (28, 300, 220, 240, 240, 2, 2),
    (16, 180, 160, 180, 180, 1, 1),
)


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


def _resolve_max_llm_chars(override: int | None) -> int:
    if override is not None:
        if isinstance(override, bool):
            raise ValueError(f"max_total_chars must be an integer >= {MIN_MAX_LLM_CHARS}, got {override!r}")
        val = safe_int(override)
        if val is None or val < MIN_MAX_LLM_CHARS:
            raise ValueError(f"max_total_chars must be an integer >= {MIN_MAX_LLM_CHARS}, got {override!r}")
        return val
    raw_env = os.getenv("TRACECOMPASS_EMBODIED_MAX_LLM_CHARS")
    if raw_env is not None and raw_env.strip() != "":
        env_val = safe_int(raw_env)
        if env_val is None or env_val < MIN_MAX_LLM_CHARS:
            raise ValueError(
                f"TRACECOMPASS_EMBODIED_MAX_LLM_CHARS must be an integer >= {MIN_MAX_LLM_CHARS}, got {raw_env!r}"
            )
        return env_val
    return DEFAULT_MAX_LLM_CHARS


def _is_scalar_step_id(val: Any) -> bool:
    return (type(val) is int) or (isinstance(val, str) and bool(val.strip()))


def _iter_scalar_step_ids(raw: Any) -> list[int | str]:
    """Extract valid scalar step IDs from list/tuple metadata; ignore non-sequence or malformed entries."""
    if not isinstance(raw, (list, tuple)):
        return []
    return [v for v in raw if _is_scalar_step_id(v)]


def _iter_compaction_events(meta: Mapping[str, Any]) -> list[tuple[int | str, Mapping[str, Any]]]:
    raw = meta.get("compaction_events")
    if not isinstance(raw, (list, tuple)):
        return []
    out: list[tuple[int | str, Mapping[str, Any]]] = []
    for ce in raw:
        if isinstance(ce, Mapping) and _is_scalar_step_id(ce.get("step_id")):
            out.append((ce["step_id"], ce))
    return out


def _clip_line(text: Any, max_chars: int) -> str:
    s = " ".join(str(text or "").split())
    if max_chars <= 3:
        return s[:max(0, max_chars)]
    if len(s) <= max_chars:
        return s
    return s[:max_chars - 3].rstrip() + "..."


def _clip_json_string(text: str, max_json_chars: int) -> str:
    """Return a string whose JSON-encoded representation (including quotes/escapes) is <= max_json_chars."""
    if max_json_chars <= 2:
        return ""
    if len(json.dumps(text, ensure_ascii=False)) <= max_json_chars:
        return text
    suffix = "..." if max_json_chars >= 6 else ""
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        cand = text[:mid] + suffix
        if len(json.dumps(cand, ensure_ascii=False)) <= max_json_chars:
            lo = mid
        else:
            hi = mid - 1
    if lo > 0:
        return text[:lo] + suffix
    return suffix if len(json.dumps(suffix, ensure_ascii=False)) <= max_json_chars else ""


def _bound_serialized(value: Any, max_chars: int) -> Any:
    """Guarantee len(json.dumps(result, ensure_ascii=False)) <= max_chars even for wide containers."""
    if max_chars <= 2:
        return ""
    if isinstance(value, str):
        if max_chars >= _MIN_PROJECT_LIMIT + 16:
            projected = project_value(value, max_chars - 16)
            if len(json.dumps(projected, ensure_ascii=False)) <= max_chars:
                return projected
        return _clip_json_string(value, max_chars)

    candidate = project_value(value, max(_MIN_PROJECT_LIMIT, max_chars)) if max_chars >= _MIN_PROJECT_LIMIT else value
    dumped = json.dumps(candidate, ensure_ascii=False)
    if len(dumped) <= max_chars:
        return candidate
    return _clip_json_string(dumped, max_chars)


def _call_name_and_sig(call: Any) -> tuple[str, str]:
    if not isinstance(call, Mapping):
        raw = _clip_line(call, 80)
        return "tool", raw
    fn = call.get("function") if isinstance(call.get("function"), Mapping) else {}
    name = str(fn.get("name") or call.get("name") or "tool").strip() or "tool"
    args = fn.get("arguments") if "arguments" in fn else call.get("arguments")
    if isinstance(args, Mapping):
        snippet = " ".join(
            f"{k}={_clip_line(v, 48)}"
            for k, v in list(args.items())[:3]
            if v is not None
        )
    else:
        snippet = _clip_line(args, 72)
    return name, f"{name}({snippet})" if snippet else name


def _is_head_control_call(call: Any) -> bool:
    """Exact Phase A control-call matcher preserving HEAD call priority and high-signal rules."""
    txt = str(call).lower()
    return any(k in txt for k in _CONTROL_CALL_KEYWORDS)


def _is_control_call(call: Any) -> bool:
    name, _ = _call_name_and_sig(call)
    if name.lower() in _DIRECT_ACTION_TOOL_NAMES:
        return True
    return _is_head_control_call(call)


def _is_code_edit_call(call: Any) -> bool:
    name, _ = _call_name_and_sig(call)
    return name.lower() in _CODE_EDIT_TOOLS


def _obs_has_error(obs: Sequence[Any]) -> bool:
    return any(isinstance(o, Mapping) and bool(o.get("is_error")) for o in obs)


def _is_high_signal_cap_step(
    step: Mapping[str, Any],
    calls: list[Any],
    obs: list[Any],
    compaction_sids: set[int | str],
) -> bool:
    sid = step.get("step_id")
    if _is_scalar_step_id(sid) and sid in compaction_sids:
        return True
    if _obs_has_error(obs):
        return True
    for c in calls:
        if _is_head_control_call(c):
            return True
    return False


def _select_stratified(indices: Sequence[int], quota: int) -> list[int]:
    """Select up to `quota` indices evenly spread across `indices` (preserving endpoints)."""
    ordered = sorted(set(indices))
    if quota <= 0 or not ordered:
        return []
    if len(ordered) <= quota:
        return ordered
    if quota == 1:
        return [ordered[len(ordered) // 2]]
    chosen: list[int] = []
    seen: set[int] = set()
    span = len(ordered) - 1
    for i in range(quota):
        pos = round(i * span / (quota - 1))
        val = ordered[pos]
        if val not in seen:
            seen.add(val)
            chosen.append(val)
    return sorted(chosen)


def _build_step_entry(
    step: Mapping[str, Any],
    idx: int,
    *,
    mode: str,
    rc_lim: int,
    body_lim: int,
    call_lim: int,
    obs_lim: int,
    max_calls: int,
    max_obs: int,
    user_first_lim: int = 2500,
    user_da_lim: int = 600,
    ev: Mapping[str, Any] | None = None,
    selection_tags: Sequence[str] = (),
    prioritize_code_edits: bool = False,
    enforce_container_bounds: bool = False,
) -> dict[str, Any]:
    sid = step_id_of(step, idx)
    events = ev if ev is not None else normalize_step_events(step, step_index=idx)
    obs = list(events.get("observations") or [])
    calls = list(events.get("calls") or [])

    if len(calls) > max_calls:
        if prioritize_code_edits:
            def _call_prio(c: Any) -> int:
                if _is_control_call(c):
                    return 0
                if _is_code_edit_call(c):
                    return 1
                return 2
        else:
            def _call_prio(c: Any) -> int:
                return 0 if _is_head_control_call(c) else 1
        calls_kept = sorted(calls, key=_call_prio)[:max_calls]
    else:
        calls_kept = calls

    def _proj(val: Any, lim: int) -> Any:
        if enforce_container_bounds:
            return _bound_serialized(val, lim)
        return project_value(val, max(_MIN_PROJECT_LIMIT, lim))

    entry: dict[str, Any] = {
        "step_id": sid,
        "reasoning_content": _proj(step_reasoning(step), rc_lim),
        "assistant_content": _proj(step_assistant_text(step), body_lim),
    }
    if selection_tags:
        entry["selection_reasons"] = list(selection_tags)[:4]
    if idx == 0 and step.get("user_content"):
        entry["user_content"] = _proj(step.get("user_content"), user_first_lim)
    elif step.get("user_content") and mode == "direct_action":
        entry["user_content"] = _proj(step.get("user_content"), user_da_lim)

    if calls_kept:
        entry["tool_calls"] = [_proj(c, call_lim) for c in calls_kept]
    if obs:
        obs_kept = (
            sorted(obs, key=lambda o: 0 if (isinstance(o, Mapping) and o.get("is_error")) else 1)[:max_obs]
            if len(obs) > max_obs
            else obs
        )
        entry["observations"] = [_proj(o, obs_lim) for o in obs_kept]
    return entry


def _build_unique_step_index_map(steps: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    """Map canonical stringified step_id -> positional index ONLY for non-colliding unique IDs."""
    counts: Counter[str] = Counter()
    last_idx: dict[str, int] = {}
    for i, s in enumerate(steps):
        sid = step_id_of(s, i)
        if not _is_scalar_step_id(sid):
            continue
        key = str(sid).strip()
        counts[key] += 1
        last_idx[key] = i
    return {k: idx for k, idx in last_idx.items() if counts[k] == 1}


def _collect_deterministic_anomaly_indices(
    item: Mapping[str, Any],
    steps: Sequence[Mapping[str, Any]],
    unique_idx_by_sid: Mapping[str, int],
) -> dict[int, list[str]]:
    """Collect zero-LLM deterministic suspect step indices and concise reason labels."""
    tags: dict[int, list[str]] = {}

    def mark_sid(sid: Any, label: str) -> None:
        if not _is_scalar_step_id(sid):
            return
        idx = unique_idx_by_sid.get(str(sid).strip())
        if idx is not None:
            lst = tags.setdefault(idx, [])
            if label not in lst:
                lst.append(label)

    for f in detect_cot_action_mismatches(item):
        mark_sid(f.get("step_id"), f"cot_mismatch:{f.get('kind', 'slip')}")

    stall = detect_contact_stall_loops(item)
    for cyc in stall.get("failed_grasp_cycles") or []:
        mark_sid(cyc.get("close_step"), "failed_grasp")
        mark_sid(cyc.get("lift_step"), "failed_grasp")
    for st in stall.get("collision_stalls") or []:
        mark_sid(st.get("step_id"), "collision_stall")
    for streak in stall.get("stagnation_streaks") or []:
        if streak:
            mark_sid(streak[0], "stagnation")
            mark_sid(streak[-1], "stagnation")
    for streak in stall.get("error_streaks") or []:
        if streak:
            mark_sid(streak[0], "error_streak")
            mark_sid(streak[-1], "error_streak")
    for sids in stall.get("repeated_error_commands") or []:
        if sids:
            mark_sid(sids[0], "repeated_err_cmd")
            mark_sid(sids[-1], "repeated_err_cmd")

    divs, _ = detect_kinematic_divergences(item)
    for div in divs:
        mark_sid(div.get("step_id"), f"kinematic:{div.get('kind', 'div')}")

    for pf in detect_protocol_or_budget_failures(item):
        mark_sid(pf.get("step_id"), f"protocol:{pf.get('kind', 'err')}")

    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    for sid, _ in _iter_compaction_events(meta):
        c_idx = unique_idx_by_sid.get(str(sid).strip())
        if c_idx is not None:
            mark_sid(sid, "harness_compaction")
            if c_idx > 0:
                prev_lst = tags.setdefault(c_idx - 1, [])
                if "pre_compaction" not in prev_lst:
                    prev_lst.append("pre_compaction")
    for sid in _iter_scalar_step_ids(meta.get("prompt_too_long_steps")):
        mark_sid(sid, "prompt_too_long")
    for sid in _iter_scalar_step_ids(meta.get("length_truncation_steps")):
        mark_sid(sid, "length_truncation")
    return tags


def _partition_segments(
    n_steps: int,
    compaction_indices: Sequence[int],
    *,
    max_segments: int = 16,
) -> list[tuple[int, int]]:
    """Partition `[0, n_steps)` into <= `max_segments` contiguous segments preserving genuine compaction cliffs."""
    if n_steps <= 0 or max_segments <= 0:
        return []
    if max_segments == 1:
        return [(0, n_steps)]

    valid_cliffs = sorted({ci for ci in compaction_indices if 0 < ci < n_steps})
    if len(valid_cliffs) > max_segments - 1:
        valid_cliffs = _select_stratified(valid_cliffs, max_segments - 1)

    boundaries = [0, *valid_cliffs, n_steps]
    raw_segs = [(boundaries[i], boundaries[i + 1]) for i in range(len(boundaries) - 1) if boundaries[i] < boundaries[i + 1]]

    # Allocate remaining segment budget proportionally to widest spans without ever erasing a genuine cliff
    min_sub_len = 12
    pieces = [1] * len(raw_segs)
    remaining = max(0, max_segments - len(raw_segs))
    while remaining > 0:
        best_i = -1
        best_chunk = 0.0
        for i, (s, e) in enumerate(raw_segs):
            next_chunk = (e - s) / (pieces[i] + 1)
            if next_chunk >= min_sub_len and next_chunk > best_chunk:
                best_chunk = next_chunk
                best_i = i
        if best_i == -1:
            break
        pieces[best_i] += 1
        remaining -= 1

    final_segs: list[tuple[int, int]] = []
    for (start, end), k_cnt in zip(raw_segs, pieces):
        length = end - start
        if k_cnt <= 1:
            final_segs.append((start, end))
        else:
            for k in range(k_cnt):
                s = start + (k * length) // k_cnt
                e = start + ((k + 1) * length) // k_cnt
                if s < e:
                    final_segs.append((s, e))
    return final_segs


def _build_segment_summaries(
    steps: Sequence[Mapping[str, Any]],
    events_by_idx: Sequence[Mapping[str, Any]],
    segments: Sequence[tuple[int, int]],
    anomaly_tags: Mapping[int, list[str]],
    retained_set: set[int],
    compaction_by_idx: Mapping[int, Mapping[str, Any]],
    *,
    snippet_chars: int = 96,
    compact_mode: bool = False,
) -> list[dict[str, Any]]:
    summaries: list[dict[str, Any]] = []
    for seg_no, (start, end) in enumerate(segments, 1):
        tool_counts: Counter[str] = Counter()
        err_count = 0
        ctrl_count = 0
        edit_count = 0
        key_events: list[str] = []
        retained_in_seg: list[int | str] = []
        first_action = ""
        last_action = ""

        for idx in range(start, end):
            sid = step_id_of(steps[idx], idx)
            if idx in retained_set:
                retained_in_seg.append(sid)
            ev = events_by_idx[idx]
            calls = ev.get("calls") or []
            obs = ev.get("observations") or []
            if _obs_has_error(obs):
                err_count += 1
            step_has_ctrl = False
            step_has_edit = False
            for c in calls:
                cname, csig = _call_name_and_sig(c)
                tool_counts[cname] += 1
                if _is_control_call(c):
                    step_has_ctrl = True
                    if not compact_mode:
                        if not first_action:
                            first_action = f"step {sid}: {_clip_line(csig, snippet_chars)}"
                        last_action = f"step {sid}: {_clip_line(csig, snippet_chars)}"
                if _is_code_edit_call(c):
                    step_has_edit = True
            if step_has_ctrl:
                ctrl_count += 1
            if step_has_edit:
                edit_count += 1

            max_ev = 2 if compact_mode else 6
            if idx in compaction_by_idx and len(key_events) < max_ev:
                ce = compaction_by_idx[idx]
                f_tok = safe_int(ce.get("from_tokens"))
                t_tok = safe_int(ce.get("to_tokens"))
                if f_tok is not None and t_tok is not None:
                    key_events.append(f"step {sid}: context compacted {f_tok}->{t_tok} tok")
                else:
                    key_events.append(f"step {sid}: harness_compaction")
            elif idx in anomaly_tags and len(key_events) < max_ev:
                key_events.append(f"step {sid}: {', '.join(anomaly_tags[idx][:2])}")

        seg_entry: dict[str, Any] = {
            "segment": seg_no,
            "step_range": [step_id_of(steps[start], start), step_id_of(steps[end - 1], end - 1)],
            "step_count": end - start,
            "control_steps": ctrl_count,
            "error_steps": err_count,
        }
        if not compact_mode:
            seg_entry["retained_step_ids"] = retained_in_seg
            seg_entry["tool_counts"] = dict(tool_counts.most_common(5))
            if edit_count:
                seg_entry["code_edit_steps"] = edit_count
        if key_events:
            seg_entry["key_events"] = key_events
        if first_action:
            seg_entry["first_control_action"] = first_action
        if last_action and last_action != first_action:
            seg_entry["last_control_action"] = last_action
        summaries.append(seg_entry)
    return summaries


def _select_hierarchical_indices(
    steps: Sequence[Mapping[str, Any]],
    events_by_idx: Sequence[Mapping[str, Any]],
    segments: Sequence[tuple[int, int]],
    anomaly_tags: Mapping[int, list[str]],
    *,
    quota: int,
    primary_anom: Sequence[int] | None = None,
    secondary_anom: Sequence[int] | None = None,
    edit_idxs: Sequence[int] | None = None,
    err_idxs: Sequence[int] | None = None,
) -> tuple[list[int], dict[int, list[str]]]:
    """Select up to `quota` step indices in priority tiers with stratified timeline coverage."""
    n = len(steps)
    if quota <= 0 or n == 0:
        return [], {}
    if quota >= n:
        return list(range(n)), {i: list(anomaly_tags.get(i, ())) for i in range(n)}

    reasons: dict[int, list[str]] = {}

    def add_reason(i: int, r: str) -> None:
        lst = reasons.setdefault(i, [])
        if r not in lst:
            lst.append(r)

    chosen: set[int] = set()

    # Tier 0: head & tail hard anchors
    if quota == 1:
        chosen.add(n - 1)
        add_reason(n - 1, "final_anchor")
    else:
        head_n = min(3, max(1, quota // 6))
        tail_n = min(10, max(1, quota // 3))
        if head_n + tail_n > quota:
            head_n = 1
            tail_n = max(1, quota - head_n)
        for i in range(min(head_n, n)):
            chosen.add(i)
            add_reason(i, "initial_anchor")
        for i in range(max(0, n - tail_n), n):
            chosen.add(i)
            add_reason(i, "final_anchor")

    def fill_pool(pool: Sequence[int], label_fn: Any) -> None:
        rem = quota - len(chosen)
        if rem <= 0:
            return
        cands = [i for i in pool if i not in chosen]
        for i in _select_stratified(cands, rem):
            chosen.add(i)
            for lbl in label_fn(i):
                add_reason(i, lbl)

    if primary_anom is None or secondary_anom is None:
        _primary_prefixes = (
            "harness_compaction",
            "prompt_too_long",
            "length_truncation",
            "protocol:",
            "cot_mismatch:",
            "kinematic:",
            "failed_grasp",
            "collision_stall",
        )
        all_anom = sorted(anomaly_tags.keys())
        primary_list = [i for i in all_anom if any(lbl.startswith(_primary_prefixes) for lbl in anomaly_tags[i])]
        primary_set = set(primary_list)
        secondary_list = [i for i in all_anom if i not in primary_set]
    else:
        primary_list = list(primary_anom)
        secondary_list = list(secondary_anom)

    fill_pool(primary_list, lambda i: anomaly_tags.get(i, ["anomaly"]))
    fill_pool(secondary_list, lambda i: anomaly_tags.get(i, ["anomaly"]))

    if edit_idxs is None:
        edit_idxs = [i for i in range(n) if any(_is_code_edit_call(c) for c in (events_by_idx[i].get("calls") or []))]
    fill_pool(edit_idxs, lambda _: ["code_edit"])

    if err_idxs is None:
        err_idxs = [i for i in range(n) if _obs_has_error(events_by_idx[i].get("observations") or [])]
    fill_pool(err_idxs, lambda _: ["tool_error"])

    # Tier 2: stratified representative control steps across segments (preferring distinct commands)
    if len(chosen) < quota:
        seg_ctrl_cands: list[int] = []
        seen_sigs: set[str] = set()
        for start, end in segments:
            seg_ctrls = [
                i for i in range(start, end)
                if i not in chosen and any(_is_control_call(c) for c in (events_by_idx[i].get("calls") or []))
            ]
            if not seg_ctrls:
                continue
            novel: list[int] = []
            for i in seg_ctrls:
                sig = "|".join(_call_name_and_sig(c)[1] for c in (events_by_idx[i].get("calls") or []) if _is_control_call(c))
                if sig not in seen_sigs:
                    seen_sigs.add(sig)
                    novel.append(i)
            pool_seg = novel if novel else seg_ctrls
            seg_ctrl_cands.append(pool_seg[0])
            if len(pool_seg) > 1:
                seg_ctrl_cands.append(pool_seg[-1])
        fill_pool(seg_ctrl_cands, lambda _: ["representative_control"])

    # Tier 3: general stratified fill across any remaining segments
    if len(chosen) < quota:
        rem_all = [i for i in range(n) if i not in chosen]
        fill_pool(rem_all, lambda _: ["stratified_sample"])

    return sorted(chosen), reasons


def _compact_embodied_view(
    item: Mapping[str, Any],
    *,
    max_step_chars: int = 2400,
    max_total_chars: int | None = None,
) -> dict[str, Any]:
    """Build a focused, budget-bounded trajectory view tailored to embodied RUA traces.

    - Normal traces fitting within `max_total_chars` (default 120,000 chars, minimum 4,000,
      overridable via `TRACECOMPASS_EMBODIED_MAX_LLM_CHARS`) retain every step unchanged.
    - Long traces automatically switch to 3-tier hierarchical compaction with strict
      serialized character budget enforcement (`len(json.dumps(view)) <= max_total_chars`).
    """
    budget = _resolve_max_llm_chars(max_total_chars)
    mode = detect_embodied_mode(item)
    steps = get_steps(item)
    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    compaction_entries = _iter_compaction_events(meta)
    compaction_sids: set[int | str] = {sid for sid, _ in compaction_entries}
    events_by_idx = [normalize_step_events(s, step_index=i) for i, s in enumerate(steps)]

    # Phase A: exact standard full-step view (preserves HEAD behavior when within budget)
    head_header: dict[str, Any] = {
        "task_id": item.get("task_id"),
        "embodied_mode": mode,
        "task_instruction": extract_task_instruction(item),
        "episode_success": episode_succeeded(item),
        "status": item.get("status"),
        "meta": {k: v for k, v in meta.items() if k in _HEAD_META_KEEP_KEYS},
        "total_steps": len(steps),
    }
    long_mode = (mode == "code_as_policy") and (len(steps) > 45)
    out_steps: list[dict[str, Any]] = []
    for idx, s in enumerate(steps):
        ev = events_by_idx[idx]
        obs = ev.get("observations") or []
        calls = ev.get("calls") or []
        is_edge = (idx < 4) or (idx >= len(steps) - 15)
        high_sig = is_edge or _is_high_signal_cap_step(s, calls, obs, compaction_sids)
        out_steps.append(
            _build_step_entry(
                s,
                idx,
                mode=mode,
                rc_lim=max_step_chars if (not long_mode or high_sig) else 450,
                body_lim=1200 if (not long_mode or high_sig) else 400,
                call_lim=1200 if (not long_mode or high_sig) else 320,
                obs_lim=1200 if (not long_mode or high_sig) else 320,
                max_calls=6,
                max_obs=6,
                ev=ev,
                prioritize_code_edits=False,
                enforce_container_bounds=False,
            )
        )

    standard_view = {**head_header, "steps": out_steps}
    if len(json.dumps(standard_view, ensure_ascii=False)) <= budget:
        return standard_view

    # Phase B: 3-tier hierarchical compaction with precomputed O(N) signals & container bounds
    unique_idx_by_sid = _build_unique_step_index_map(steps)
    compaction_by_idx: dict[int, Mapping[str, Any]] = {}
    for sid, ce in compaction_entries:
        ci = unique_idx_by_sid.get(str(sid).strip())
        if ci is not None:
            compaction_by_idx[ci] = ce

    anomaly_tags = _collect_deterministic_anomaly_indices(item, steps, unique_idx_by_sid)
    _primary_prefixes = (
        "harness_compaction",
        "prompt_too_long",
        "length_truncation",
        "protocol:",
        "cot_mismatch:",
        "kinematic:",
        "failed_grasp",
        "collision_stall",
    )
    all_anom = sorted(anomaly_tags.keys())
    primary_anom = [i for i in all_anom if any(lbl.startswith(_primary_prefixes) for lbl in anomaly_tags[i])]
    primary_set = set(primary_anom)
    secondary_anom = [i for i in all_anom if i not in primary_set]
    edit_idxs = [i for i in range(len(steps)) if any(_is_code_edit_call(c) for c in (events_by_idx[i].get("calls") or []))]
    err_idxs = [i for i in range(len(steps)) if _obs_has_error(events_by_idx[i].get("observations") or [])]

    full_segments = _partition_segments(len(steps), sorted(compaction_by_idx.keys()), max_segments=16)

    def _assemble(
        retained_idxs: list[int],
        reasons: Mapping[int, list[str]],
        *,
        rc_lim: int,
        body_lim: int,
        call_lim: int,
        obs_lim: int,
        max_calls: int,
        max_obs: int,
        user_first_lim: int = 1600,
        user_da_lim: int = 360,
        instr_lim: int = 1200,
        meta_val_lim: int = 240,
        segments_for_summary: Sequence[tuple[int, int]] | None = None,
        seg_snippet_chars: int = 96,
        seg_compact_mode: bool = False,
        include_segments: bool = True,
    ) -> dict[str, Any]:
        retained_set = set(retained_idxs)
        step_entries = [
            _build_step_entry(
                steps[i],
                i,
                mode=mode,
                rc_lim=rc_lim,
                body_lim=body_lim,
                call_lim=call_lim,
                obs_lim=obs_lim,
                max_calls=max_calls,
                max_obs=max_obs,
                user_first_lim=user_first_lim,
                user_da_lim=user_da_lim,
                ev=events_by_idx[i],
                selection_tags=reasons.get(i, ()),
                prioritize_code_edits=True,
                enforce_container_bounds=True,
            )
            for i in retained_idxs
        ]
        segs_used = list(segments_for_summary) if segments_for_summary is not None else full_segments
        bounded_meta = {
            k: _bound_serialized(meta[k], meta_val_lim)
            for k in _COMPACTED_META_KEEP_KEYS
            if k in meta
        }
        view: dict[str, Any] = {
            "task_id": _bound_serialized(item.get("task_id"), 200),
            "embodied_mode": mode,
            "task_instruction": _bound_serialized(extract_task_instruction(item), instr_lim),
            "episode_success": episode_succeeded(item),
            "status": _bound_serialized(item.get("status"), 120),
            "meta": bounded_meta,
            "total_steps": len(steps),
            "compaction": {
                "compacted": True,
                "strategy": "hierarchical_3tier",
                "original_steps": len(steps),
                "retained_steps": len(step_entries),
                "segment_count": len(segs_used) if include_segments else 0,
                "macro_coverage_omitted": not include_segments,
                "max_total_chars": budget,
            },
        }
        if include_segments and segs_used:
            view["segment_summaries"] = _build_segment_summaries(
                steps,
                events_by_idx,
                segs_used,
                anomaly_tags,
                retained_set,
                compaction_by_idx,
                snippet_chars=seg_snippet_chars,
                compact_mode=seg_compact_mode,
            )
        view["steps"] = step_entries
        return view

    for quota, rc_lim, body_lim, call_lim, obs_lim, max_calls, max_obs in _COMPACT_LEVELS:
        retained_idxs, reasons = _select_hierarchical_indices(
            steps,
            events_by_idx,
            full_segments,
            anomaly_tags,
            quota=quota,
            primary_anom=primary_anom,
            secondary_anom=secondary_anom,
            edit_idxs=edit_idxs,
            err_idxs=err_idxs,
        )
        candidate = _assemble(
            retained_idxs,
            reasons,
            rc_lim=rc_lim,
            body_lim=body_lim,
            call_lim=call_lim,
            obs_lim=obs_lim,
            max_calls=max_calls,
            max_obs=max_obs,
        )
        if len(json.dumps(candidate, ensure_ascii=False)) <= budget:
            return candidate

    # Phase C: priority-preserving reduced quotas with compact timeline, then ultra-tight fallback
    best_view: dict[str, Any] | None = None
    compact_segments = _partition_segments(len(steps), sorted(compaction_by_idx.keys()), max_segments=6)
    phase_c_specs = (
        (12, 160, 140, 160, 160, 320, 240, True, compact_segments, True),
        (8, 160, 140, 160, 160, 260, 200, True, compact_segments, True),
        (6, 140, 120, 140, 140, 220, 180, True, compact_segments, True),
        (4, 120, 100, 120, 120, 180, 160, True, compact_segments, True),
        (2, 120, 100, 120, 120, 180, 140, True, compact_segments, True),
        (4, 140, 120, 140, 140, 180, 140, False, [], False),
        (2, 120, 100, 120, 120, 160, 120, False, [], False),
        (1, 96, 80, 96, 96, 120, 96, False, [], False),
    )
    for step_cap, rc_lim, body_lim, call_lim, obs_lim, u_lim, i_lim, inc_seg, segs_opt, seg_cmp in phase_c_specs:
        retained_idxs, reasons = _select_hierarchical_indices(
            steps,
            events_by_idx,
            full_segments,
            anomaly_tags,
            quota=step_cap,
            primary_anom=primary_anom,
            secondary_anom=secondary_anom,
            edit_idxs=edit_idxs,
            err_idxs=err_idxs,
        )
        candidate = _assemble(
            retained_idxs,
            reasons,
            rc_lim=rc_lim,
            body_lim=body_lim,
            call_lim=call_lim,
            obs_lim=obs_lim,
            max_calls=1,
            max_obs=1,
            user_first_lim=u_lim,
            user_da_lim=min(u_lim, 160),
            instr_lim=i_lim,
            meta_val_lim=120,
            segments_for_summary=segs_opt,
            seg_snippet_chars=48,
            seg_compact_mode=seg_cmp,
            include_segments=inc_seg,
        )
        if len(json.dumps(candidate, ensure_ascii=False)) <= budget:
            return candidate
        best_view = candidate

    # Final hard-bound safeguard if 1 step still overflows a tight budget
    assert best_view is not None
    for tight_lim in (64, 32, 16):
        retained_idxs, reasons = _select_hierarchical_indices(
            steps, events_by_idx, full_segments, anomaly_tags, quota=1,
            primary_anom=primary_anom, secondary_anom=secondary_anom, edit_idxs=edit_idxs, err_idxs=err_idxs,
        )
        candidate = _assemble(
            retained_idxs,
            reasons,
            rc_lim=tight_lim,
            body_lim=tight_lim,
            call_lim=tight_lim,
            obs_lim=tight_lim,
            max_calls=1,
            max_obs=1,
            user_first_lim=tight_lim,
            user_da_lim=tight_lim,
            instr_lim=tight_lim,
            meta_val_lim=tight_lim,
            segments_for_summary=[],
            include_segments=False,
        )
        if len(json.dumps(candidate, ensure_ascii=False)) <= budget:
            return candidate
        best_view = candidate
    return best_view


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
- When `compaction.compacted` is true, `segment_summaries` (when present) provides macro coverage of all turns while `steps` contains the detailed anchor/anomaly/representative turns. Cite `evidence_steps` ONLY from exact `step_id` values present in `steps` (never cite omitted step IDs or invent IDs from `segment_summaries` ranges).
- List exact `step_id` values from `steps` in `evidence_steps` (matching their exact value/type, 1-to-1 aligned with `evidence`).

Return exactly one JSON object:
{{
  "applicability": "applicable"|"not_applicable"|"insufficient_evidence",
  "detected": true|false,
  "confidence": 0.0-1.0,
  "severity": "none"|"minor_recovered"|"major_inefficiency"|"critical_failure",
  "recovered": true|false|null,
  "evidence_steps": [step_id],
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
        if not steps:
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
                reason="Trajectory has no steps.",
                embodied_mode=mode,
            )

        budget = _resolve_max_llm_chars(None)
        view = _compact_embodied_view(item, max_total_chars=budget)
        serialized_view = json.dumps(view, ensure_ascii=False)
        if len(serialized_view) > budget:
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
                reason=f"Compacted trajectory view ({len(serialized_view)} chars) exceeds configured character budget ({budget} chars); skipped LLM call.",
                missing_evidence=[f"Trajectory view fitting within TRACECOMPASS_EMBODIED_MAX_LLM_CHARS={budget}"],
                embodied_mode=mode,
            )

        retained_steps = list(view.get("steps") or [])
        compacted = bool(isinstance(view.get("compaction"), Mapping) and view["compaction"].get("compacted"))

        # Track exact retained IDs, mixed-type collisions, and omitted IDs before normalization
        retained_exact: set[tuple[type, Any]] = set()
        retained_by_str: dict[str, list[int | str]] = {}
        for rs in retained_steps:
            if "step_id" in rs and _is_scalar_step_id(rs["step_id"]):
                rsid = rs["step_id"]
                retained_exact.add((type(rsid), rsid))
                retained_by_str.setdefault(str(rsid).strip(), []).append(rsid)

        all_step_sids = [step_id_of(s, i) for i, s in enumerate(steps)]
        all_counts_by_exact: Counter[tuple[type, Any]] = Counter(
            (type(sid), sid) for sid in all_step_sids if _is_scalar_step_id(sid)
        )
        retained_counts_by_exact: Counter[tuple[type, Any]] = Counter(
            (type(rs["step_id"]), rs["step_id"])
            for rs in retained_steps
            if "step_id" in rs and _is_scalar_step_id(rs["step_id"])
        )
        omitted_lower_keys: set[str] = {
            str(sid).strip().lower()
            for sid in all_step_sids
            if _is_scalar_step_id(sid) and all_counts_by_exact[(type(sid), sid)] > retained_counts_by_exact[(type(sid), sid)]
        }

        raw = await self.client.achat_json(
            system=_build_embodied_llm_prompt(spec),
            user=serialized_view,
        )

        # Pre-validate citations against omitted / ambiguous / mixed-type step IDs before permissive normalization
        valid_steps: dict[str, int | str] = {}
        for key, vals in retained_by_str.items():
            # Keep deterministic canonical entry; exact-type matches are preserved below
            valid_steps[key] = vals[0]

        exact_by_str: dict[str, int | str] = {}
        if isinstance(raw, Mapping) and isinstance(raw.get("evidence_steps"), list):
            for st in raw["evidence_steps"]:
                if type(st) not in (int, str):
                    continue
                st_norm = st.strip() if isinstance(st, str) else st
                st_str = str(st_norm).strip()
                st_low = st_str.lower()
                # Reject duplicate exact step IDs anywhere in the trajectory (cannot ground unambiguously)
                if all_counts_by_exact.get((type(st_norm), st_norm), 0) > 1:
                    raise ValueError(f"evidence_steps cites an ambiguous duplicate step ID: {st!r}")
                # Reject if the literal cited ID belongs to an omitted step (prevents "step 1" -> 1 aliasing)
                if compacted and st_low in omitted_lower_keys:
                    if (type(st_norm), st_norm) not in retained_exact or all_counts_by_exact[(type(st_norm), st_norm)] > retained_counts_by_exact[(type(st_norm), st_norm)]:
                        raise ValueError(f"evidence_steps cites an omitted or ambiguous step ID: {st!r}")
                # Exact match against retained step IDs; reject colliding mixed-type pairs in the same verdict
                if (type(st_norm), st_norm) in retained_exact:
                    prev = exact_by_str.get(st_str)
                    if prev is not None and type(prev) is not type(st_norm):
                        raise ValueError(f"evidence_steps cites colliding mixed-type step IDs: {prev!r} and {st_norm!r}")
                    exact_by_str[st_str] = st_norm
                else:
                    # Non-exact citation (e.g. "step 1"): reject if its normalized target collides across duplicate/mixed-type IDs
                    alias_key = st_str
                    if alias_key not in retained_by_str:
                        m_alias = _STEP_ALIAS_RE.fullmatch(alias_key)
                        if m_alias and m_alias.group(1) in retained_by_str:
                            alias_key = m_alias.group(1)
                    target_vals = retained_by_str.get(alias_key, ())
                    if len(target_vals) > 1:
                        raise ValueError(f"evidence_steps citation is ambiguous across multiple step IDs: {st!r}")
                    if len(target_vals) == 1 and all_counts_by_exact.get((type(target_vals[0]), target_vals[0]), 0) > 1:
                        raise ValueError(f"evidence_steps cites an ambiguous duplicate step ID: {st!r}")

        verdict = normalize_llm_embodied_verdict(raw, valid_steps, episode_ok=episode_succeeded(item))
        if exact_by_str and verdict["detected"]:
            verdict["evidence_steps"] = [
                exact_by_str.get(str(v).strip(), v)
                for v in verdict["evidence_steps"]
            ]

        extra_details: dict[str, Any] | None = None
        if compacted:
            extra_details = {
                "trajectory_compaction": {
                    **dict(view["compaction"]),
                    "serialized_chars": len(serialized_view),
                }
            }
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
            extra_details=extra_details,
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
