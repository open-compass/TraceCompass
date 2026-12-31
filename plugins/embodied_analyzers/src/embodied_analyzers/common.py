"""Shared utilities for dual-mode embodied trajectory parsing, safe media containment, and result normalization."""
from __future__ import annotations

import json
import math
import os
import re
import stat
from pathlib import Path
from typing import Any, Mapping, Sequence

from analyzers.base import AnalyzerResult, first_present, normalize_step_events

EMBODIED_PHASE = "6 Embodied Control & Grounding"
VALID_SEVERITIES = ("none", "minor_recovered", "major_inefficiency", "critical_failure")
IMAGE_EXTS = (".png", ".jpg", ".jpeg", ".webp", ".gif")

_JSON_FENCE_RE = re.compile(r"```(?:json)?\s*(\{.*?\})\s*```", re.S | re.I)
_IMAGE_TAG_RE = re.compile(r"\[image:\s*([^\]]+)\]")
_CAMERA_MARKER_RE = re.compile(r"\[([a-zA-Z0-9_]+)\]")
_STRICT_STEP_ID_RE = re.compile(r"(?i)^(?:step\s*#?\s*)?(\d+)$")

_EXEC_TOOL_NAMES = {"bash", "python", "shell", "execute", "run_code", "terminal"}
_END_TOOL_NAMES = {"end", "finalize", "finish", "end_episode"}
_END_CLI_RE = re.compile(r"(?:^|[;&|]\s*)(?:python3?\s+)?[a-zA-Z0-9_./-]+\.py\s+end(?:\s|$|[;&|])")
_END_API_RE = re.compile(r"\b(?:robot|r|client|env|sim)\.end\s*\(|\bfinalize\s*\(")
_QUOTED_STR_RE = re.compile(r"""(?:"(?:\\.|[^"\\])*"|'(?:\\.|[^'\\])*')""")


def is_finite_real_number(val: Any) -> bool:
    """True for finite int/float values; explicitly rejects Python booleans."""
    return isinstance(val, (int, float)) and not isinstance(val, bool) and math.isfinite(float(val))


def safe_int(val: Any) -> int | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, int):
        return val
    if isinstance(val, float) and math.isfinite(val) and val.is_integer():
        return int(val)
    if isinstance(val, str):
        s = val.strip()
        if re.fullmatch(r"[+-]?\d+", s):
            return int(s)
    return None


def safe_float(val: Any) -> float | None:
    if isinstance(val, bool) or val is None:
        return None
    if isinstance(val, (int, float)):
        f = float(val)
        return f if math.isfinite(f) else None
    if isinstance(val, str):
        try:
            f = float(val.strip())
            return f if math.isfinite(f) else None
        except ValueError:
            return None
    return None


def is_end_protocol_call(tool_name: str, tool_args: Any) -> bool:
    """True only when an executable tool call invokes an episode termination command."""
    lname = str(tool_name or "").strip().lower()
    if lname in _END_TOOL_NAMES:
        return True
    if lname not in _EXEC_TOOL_NAMES:
        return False
    if isinstance(tool_args, Mapping):
        cmd_parts = [
            str(tool_args.get(k) or "")
            for k in ("command", "cmd", "code", "script", "input")
            if tool_args.get(k) is not None
        ]
        cmd_text = "\n".join(cmd_parts)
    else:
        cmd_text = str(tool_args or "")

    for raw_line in cmd_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        # Strip inline Python/shell comments before matching executable code
        code_only = line.split(" #", 1)[0].strip()
        if _END_CLI_RE.search(code_only):
            return True
        # For inline Python snippets (`python -c "..."`) keep body; otherwise skip echo/print strings
        if re.match(r"^(?:echo|printf)\b", code_only):
            continue
        if re.match(r"^python3?\s+-c\b", code_only):
            if _END_API_RE.search(code_only):
                return True
            continue
        unquoted = _QUOTED_STR_RE.sub("", code_only)
        if _END_API_RE.search(unquoted):
            return True
    return False


def get_steps(item: Mapping[str, Any]) -> list[dict[str, Any]]:
    traj = item.get("trajectory") or {}
    steps = traj.get("steps") if isinstance(traj, Mapping) else None
    return [s for s in (steps or []) if isinstance(s, dict)]


def step_id_of(step: Mapping[str, Any], index: int) -> int | str:
    sid = step.get("step_id")
    return sid if sid is not None else index + 1


def step_reasoning(step: Mapping[str, Any]) -> str:
    asst = step.get("assistant_content")
    if isinstance(asst, Mapping):
        rc = asst.get("reasoning_content")
        if isinstance(rc, str) and rc.strip():
            return rc
        content = first_present(asst, ("content", "text", "body"))
        if isinstance(content, str) and "<think>" in content:
            m = re.search(r"<think>(.*?)</think>", content, re.S)
            if m:
                return m.group(1).strip()
    return ""


def step_assistant_text(step: Mapping[str, Any]) -> str:
    asst = step.get("assistant_content")
    if isinstance(asst, Mapping):
        text = first_present(asst, ("content", "text", "body"))
        if isinstance(text, str):
            return re.sub(r"<think>.*?</think>", "", text, flags=re.S).strip()
    elif isinstance(asst, str):
        return re.sub(r"<think>.*?</think>", "", asst, flags=re.S).strip()
    return ""


def parse_leading_json(text: str | None) -> dict[str, Any] | None:
    if not text or not isinstance(text, str):
        return None
    s = text.lstrip()
    if not s.startswith("{"):
        idx = s.find("{")
        if idx == -1 or idx > 300:
            return None
        s = s[idx:]
    try:
        obj, _ = json.JSONDecoder().raw_decode(s)
        return obj if isinstance(obj, dict) else None
    except Exception:
        return None


def extract_pose_state(text: str | None) -> dict[str, dict[str, float]]:
    """Extract robot proprioception pose/gripper dict from leading state JSON text."""
    obj = parse_leading_json(text)
    if not obj:
        return {}
    out: dict[str, dict[str, float]] = {}
    for key, val in obj.items():
        if not isinstance(val, Mapping):
            continue
        lk = str(key).lower()
        if any(tok in lk for tok in ("arm", "gripper", "eef", "hand", "head", "base", "torso")):
            cleaned: dict[str, float] = {}
            for sub_k, sub_v in val.items():
                if is_finite_real_number(sub_v):
                    cleaned[str(sub_k)] = float(sub_v)
            if cleaned:
                out[str(key)] = cleaned
    return out


def _contains_json_object(text: str) -> bool:
    """Return True if text contains a decodable JSON object or stray code fence."""
    if "```" in text:
        return True
    dec = json.JSONDecoder()
    pos = 0
    while True:
        idx = text.find("{", pos)
        if idx == -1:
            return False
        try:
            obj, _ = dec.raw_decode(text, idx)
            if isinstance(obj, dict):
                return True
        except Exception:
            pass
        pos = idx + 1


def parse_strict_action_text(raw: str) -> tuple[dict[str, Any] | None, str | None]:
    """Parse strictly one direct-action JSON object (fenced or raw), rejecting multi-object or trailing payloads."""
    cleaned = (raw or "").replace("<|im_end|>", "").strip()
    if not cleaned:
        return None, "missing_json_action"

    if "```" in cleaned:
        matches = list(_JSON_FENCE_RE.finditer(cleaned))
        if not matches:
            return None, "unclosed_json_fence"
        if len(matches) != 1:
            return None, "malformed_json_action"
        m = matches[0]
        before = cleaned[:m.start()].strip()
        after = cleaned[m.end():].strip()
        if after or _contains_json_object(before):
            return None, "malformed_json_action"
        inner = m.group(1).strip()
        if not inner.startswith("{"):
            return None, "malformed_json_action"
        try:
            obj, end = json.JSONDecoder().raw_decode(inner)
        except Exception:
            return None, "malformed_json_action"
        if not isinstance(obj, dict) or inner[end:].strip():
            return None, "malformed_json_action"
        return obj, None

    if not cleaned.startswith("{"):
        return None, "malformed_json_action"
    try:
        obj, end = json.JSONDecoder().raw_decode(cleaned)
    except Exception:
        return None, "malformed_json_action"
    if not isinstance(obj, dict) or cleaned[end:].strip():
        return None, "malformed_json_action"
    return obj, None


def extract_action_command(step: Mapping[str, Any]) -> dict[str, dict[str, float]]:
    """Extract numeric direct-action JSON command from tool_calls or assistant text."""
    events = normalize_step_events(step)
    for call in events.get("calls") or []:
        if not isinstance(call, Mapping):
            continue
        fn = call.get("function") if isinstance(call.get("function"), Mapping) else {}
        name = str(fn.get("name") or call.get("name") or "").lower()
        if name in ("robot_action", "direct_action", "action"):
            args = fn.get("arguments") if "arguments" in fn else call.get("arguments")
            if isinstance(args, str):
                args, _ = parse_strict_action_text(args)
            if isinstance(args, Mapping):
                parsed = _normalize_action_dict(args)
                if parsed:
                    return parsed

    text = step_assistant_text(step)
    obj, _ = parse_strict_action_text(text)
    if obj:
        return _normalize_action_dict(obj)
    return {}


def _normalize_action_dict(obj: Mapping[str, Any]) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    for key, val in obj.items():
        if not isinstance(val, Mapping):
            continue
        lk = str(key).lower()
        if any(tok in lk for tok in ("arm", "gripper", "eef", "hand", "base", "torso")):
            cleaned: dict[str, float] = {}
            for sub_k, sub_v in val.items():
                if is_finite_real_number(sub_v):
                    cleaned[str(sub_k)] = float(sub_v)
            if cleaned:
                out[str(key)] = cleaned
    return out


def detect_embodied_mode(item: Mapping[str, Any]) -> str:
    """Return 'direct_action', 'code_as_policy', or 'unknown'."""
    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    explicit = str(meta.get("embodied_mode") or "").strip().lower()
    if explicit in ("direct_action", "code_as_policy"):
        return explicit

    steps = get_steps(item)
    code_tools = {"bash", "python", "read", "write", "edit", "execute", "run_code", "shell"}
    has_code_tool = False
    has_direct_action = False
    for step in steps[:8]:
        events = normalize_step_events(step)
        for call in events.get("calls") or []:
            fn = call.get("function") if isinstance(call, Mapping) and isinstance(call.get("function"), Mapping) else {}
            name = str(fn.get("name") or (call.get("name") if isinstance(call, Mapping) else "") or "").lower()
            if name in code_tools:
                has_code_tool = True
            elif name in ("robot_action", "direct_action", "action"):
                has_direct_action = True
        if extract_action_command(step):
            has_direct_action = True
    if has_code_tool:
        return "code_as_policy"
    if has_direct_action:
        return "direct_action"
    return "unknown"


def episode_succeeded(item: Mapping[str, Any]) -> bool | None:
    for key in ("correct", "task_correct", "success"):
        v = item.get(key)
        if isinstance(v, bool):
            return v
    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    if isinstance(meta.get("success"), bool):
        return meta["success"]
    status = str(item.get("status") or "").lower()
    if status in ("failed", "failed_check", "timeout", "error", "step_guard", "parse", "budget", "aborted"):
        return False
    return None


def _has_image_magic(path: Path) -> bool:
    try:
        st = path.stat()
        if not stat.S_ISREG(st.st_mode) or st.st_size < 8:
            return False
        with path.open("rb") as f:
            head = f.read(12)
    except OSError:
        return False
    return (
        head.startswith(b"\x89PNG\r\n\x1a\n")
        or head.startswith(b"\xff\xd8\xff")
        or (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP")
        or head.startswith((b"GIF87a", b"GIF89a"))
    )


def trusted_media_roots(media_root: str | Path | None = None) -> list[Path]:
    """Return canonical allowed roots for local image reads.

    When TRACECOMPASS_TRUSTED_MEDIA_ROOT is set (pathsep-separated directories),
    ONLY those operator-configured roots are trusted, preventing untrusted traces
    from pointing `meta.media_root` at arbitrary host directories.
    """
    env_roots = os.getenv("TRACECOMPASS_TRUSTED_MEDIA_ROOT", "").strip()
    roots: list[Path] = []
    if env_roots:
        for entry in env_roots.split(os.pathsep):
            entry = entry.strip()
            if entry:
                try:
                    p = Path(entry).resolve()
                    if p.is_dir():
                        roots.append(p)
                except OSError:
                    continue
        return roots

    if media_root:
        try:
            p = Path(media_root).resolve()
            if p.is_dir():
                roots.append(p)
        except OSError:
            pass
    return roots


def resolve_media_path(
    raw_path: str,
    media_root: str | Path | None = None,
    *,
    allowed_roots: Sequence[Path] | None = None,
) -> str | None:
    """Resolve an image path strictly within allowed roots and verify regular-file image magic bytes.

    Never falls back to CWD and rejects symlinks or traversals escaping the allowed root(s).
    """
    if not raw_path or not isinstance(raw_path, str):
        return None
    raw = raw_path.strip()
    if not raw or raw.startswith(("http://", "https://", "data:")):
        return None

    roots = list(allowed_roots) if allowed_roots is not None else trusted_media_roots(media_root)
    if not roots:
        return None

    cand = Path(raw)
    candidates: list[Path] = []
    if cand.is_absolute():
        candidates.append(cand)
    else:
        for root in roots:
            candidates.append(root / cand)
        if media_root:
            try:
                mr = Path(media_root).resolve()
                if mr not in roots:
                    candidates.append(mr / cand)
            except OSError:
                pass

    for c in candidates:
        try:
            resolved = c.resolve()
        except OSError:
            continue
        if not any(_is_contained_in(resolved, root) for root in roots):
            continue
        if resolved.suffix.lower() not in IMAGE_EXTS:
            continue
        if _has_image_magic(resolved):
            return str(resolved)
    return None


def _is_contained_in(target: Path, root: Path) -> bool:
    try:
        target.relative_to(root)
        return True
    except ValueError:
        return False


def map_container_media_path(
    file_path: str,
    media_root: Path,
    *,
    allowed_roots: Sequence[Path] | None = None,
) -> str | None:
    """Map an in-container path (e.g. `/tmp/.../app/runs/img.png`) strictly inside `media_root`."""
    roots = list(allowed_roots) if allowed_roots is not None else trusted_media_roots(media_root)
    if not roots:
        return None

    # 1. Direct containment check if already pointing inside an allowed root
    direct = resolve_media_path(file_path, media_root=media_root, allowed_roots=roots)
    if direct:
        return direct

    # 2. Remap relative subpath after container markers strictly under media_root
    for marker in ("/app/", "/work/"):
        if marker in file_path:
            rel = file_path.split(marker, 1)[1].lstrip("/")
            mapped = resolve_media_path(rel, media_root=media_root, allowed_roots=roots)
            if mapped:
                return mapped

    # 3. Match trailing path segments strictly inside media_root
    parts = [p for p in Path(file_path).parts if p not in ("/", "\\", "..", ".")]
    for k in range(min(4, len(parts)), 0, -1):
        rel = str(Path(*parts[-k:]))
        mapped = resolve_media_path(rel, media_root=media_root, allowed_roots=roots)
        if mapped:
            return mapped
    return None


def extract_step_images(step: Mapping[str, Any], item: Mapping[str, Any]) -> list[dict[str, str]]:
    """Collect verified, containment-checked local image files associated with a step."""
    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    media_root = meta.get("media_root")
    roots = trusted_media_roots(media_root)
    if not roots:
        return []

    seen: set[str] = set()
    out: list[dict[str, str]] = []

    def add_img(camera: str, raw_p: str) -> None:
        resolved = resolve_media_path(raw_p, media_root=media_root, allowed_roots=roots)
        if resolved and resolved not in seen:
            seen.add(resolved)
            out.append({"camera": camera or Path(resolved).stem, "path": resolved})

    for entry in step.get("media") or []:
        if isinstance(entry, Mapping):
            add_img(str(entry.get("camera") or entry.get("label") or ""), str(entry.get("path") or ""))
        elif isinstance(entry, str):
            add_img("", entry)

    uc = step.get("user_content")
    if isinstance(uc, str):
        last_cam = "camera"
        for line in uc.splitlines():
            m_cam = _CAMERA_MARKER_RE.fullmatch(line.strip())
            if m_cam and not line.strip().startswith("[image:"):
                last_cam = m_cam.group(1)
                continue
            for m in _IMAGE_TAG_RE.finditer(line):
                add_img(last_cam, m.group(1))
            if '"type": "image"' in line or '"type":"image"' in line:
                obj = parse_leading_json(line)
                if obj and isinstance(obj.get("path"), str):
                    add_img(last_cam, obj["path"])

    if media_root:
        mr_path = Path(media_root)
        events = normalize_step_events(step)
        for call in events.get("calls") or []:
            if not isinstance(call, Mapping):
                continue
            fn = call.get("function") if isinstance(call.get("function"), Mapping) else {}
            if str(fn.get("name") or "").lower() == "read":
                args = fn.get("arguments")
                if isinstance(args, str):
                    args = parse_leading_json(args) or {}
                if isinstance(args, Mapping):
                    fp = str(args.get("file_path") or "")
                    if fp.lower().endswith(IMAGE_EXTS):
                        mapped = map_container_media_path(fp, mr_path, allowed_roots=roots)
                        if mapped and mapped not in seen:
                            seen.add(mapped)
                            out.append({"camera": Path(mapped).stem, "path": mapped})
    return out


def extract_task_instruction(item: Mapping[str, Any]) -> str:
    meta = item.get("meta") if isinstance(item.get("meta"), Mapping) else {}
    for src in (item, meta):
        for key in ("instruction", "query", "question", "task_instruction"):
            val = src.get(key)
            if isinstance(val, str) and val.strip():
                return val.strip()
    steps = get_steps(item)
    if steps:
        rc = step_reasoning(steps[0])
        m = re.search(r"(?:understand the task|instruction asks me to|task is to|Task:)\s*[:\-]?\s*([^\n]{8,240})", rc, re.I)
        if m:
            return m.group(1).strip()
        uc = str(steps[0].get("user_content") or "")
        m2 = re.search(r"\*\*Task:\*\*\s*([^\n]{8,240})", uc)
        if m2:
            return m2.group(1).strip()
        for line in uc.splitlines():
            if line.strip().startswith("# ") and len(line.strip()) > 6:
                return line.strip("# ").strip()
    return str(item.get("task_id") or "")


def severity_score(detected: bool, severity: str, confidence: float) -> float:
    if not detected:
        return 0.0
    weights = {
        "minor_recovered": 0.35,
        "major_inefficiency": 0.70,
        "critical_failure": 1.0,
    }
    base = weights.get(severity, 0.70)
    conf = max(0.0, min(1.0, float(confidence)))
    return round(min(1.0, base * conf), 4)


def build_embodied_result(
    *,
    error_id: str,
    name_en: str,
    name_zh: str,
    ability: str,
    fault_side: str,
    interaction: str,
    applicability: str,
    detected: bool,
    confidence: float,
    severity: str,
    recovered: bool | None,
    evidence_steps: Sequence[int | str],
    evidence: Sequence[str],
    reason: str,
    missing_evidence: Sequence[str] = (),
    embodied_mode: str = "unknown",
    phase: str = EMBODIED_PHASE,
    spec_version: str = "embodied-v1",
    extra_details: Mapping[str, Any] | None = None,
) -> AnalyzerResult:
    if applicability != "applicable":
        detected = False
    if not detected:
        severity = "none"
        confidence = 0.0
        recovered = None
        evidence_steps = []
        evidence = []
    else:
        if severity not in VALID_SEVERITIES or severity == "none":
            severity = "major_inefficiency" if recovered is True else "critical_failure"
        if recovered is False and severity == "minor_recovered":
            severity = "critical_failure"

    details: dict[str, Any] = {
        "error_id": error_id,
        "name_en": name_en,
        "name_zh": name_zh,
        "phase": phase,
        "ability": ability,
        "annotation_scope": "step",
        "interaction": interaction,
        "fault_side": fault_side,
        "applicability": applicability,
        "missing_evidence": list(missing_evidence)[:8],
        "detected": bool(detected),
        "confidence": round(float(confidence), 4) if detected else 0.0,
        "severity": severity,
        "recovered": recovered if detected else None,
        "issue_count": len(evidence_steps) if detected else 0,
        "evidence_steps": list(evidence_steps)[:16],
        "evidence": list(evidence)[:16],
        "reason": reason.strip(),
        "embodied_mode": embodied_mode,
        "spec_version": spec_version,
    }
    if extra_details:
        details.update(dict(extra_details))

    return AnalyzerResult(
        is_badcase=bool(detected),
        score=severity_score(bool(detected), severity, confidence),
        details=details,
    )


def normalize_llm_embodied_verdict(
    raw: Any,
    valid_steps: Mapping[str, int | str],
    *,
    episode_ok: bool | None,
) -> dict[str, Any]:
    """Validate and normalize an embodied LLM/VLM JSON response following TraceCompass error_spec rules."""
    if not isinstance(raw, Mapping):
        raise ValueError("Expected JSON object from embodied analyzer")

    required = ("applicability", "detected", "confidence", "evidence_steps", "evidence", "reason", "missing_evidence")
    missing_keys = [k for k in required if k not in raw]
    if missing_keys:
        raise ValueError(f"Embodied analyzer JSON missing required fields: {', '.join(missing_keys)}")

    app = raw["applicability"]
    if not isinstance(app, str) or app.strip().lower() not in ("applicable", "not_applicable", "insufficient_evidence"):
        raise ValueError(f"Invalid applicability: {app!r}")
    app = app.strip().lower()

    if type(raw["detected"]) is not bool:
        raise ValueError("detected must be a JSON boolean")
    detected: bool = raw["detected"]
    if detected and app != "applicable":
        raise ValueError("detected=true requires applicability='applicable'")

    conf_raw = raw["confidence"]
    if not is_finite_real_number(conf_raw) or not (0.0 <= float(conf_raw) <= 1.0):
        raise ValueError(f"confidence must be a finite number in [0, 1], got {conf_raw!r}")
    conf = float(conf_raw)

    if not isinstance(raw["reason"], str):
        raise ValueError("reason must be a string")
    reason = raw["reason"].strip()

    for list_field in ("evidence_steps", "evidence", "missing_evidence"):
        if not isinstance(raw[list_field], list):
            raise ValueError(f"{list_field} must be a JSON array")

    missing: list[str] = []
    for item in raw["missing_evidence"]:
        if not isinstance(item, str) or not item.strip():
            raise ValueError("missing_evidence must contain non-empty strings")
        missing.append(item.strip())

    raw_steps = raw["evidence_steps"]
    raw_ev = raw["evidence"]
    if raw_steps and not detected:
        raise ValueError("evidence_steps must be empty when detected=false")
    if raw_steps and len(raw_steps) != len(raw_ev):
        raise ValueError(f"evidence_steps ({len(raw_steps)}) and evidence ({len(raw_ev)}) must have identical length")
    for ev_item in raw_ev:
        if not isinstance(ev_item, str) or not ev_item.strip():
            raise ValueError("evidence must contain non-empty strings")

    mapped_steps: list[int | str] = []
    mapped_ev: list[str] = []
    seen_pos: dict[str, int] = {}

    for idx, st in enumerate(raw_steps):
        if type(st) not in (int, str):
            raise ValueError(f"evidence_steps entry must be int or str, got {type(st).__name__}")
        key = str(st).strip()
        if key not in valid_steps:
            m = _STRICT_STEP_ID_RE.fullmatch(key)
            if m and m.group(1) in valid_steps:
                key = m.group(1)
            else:
                raise ValueError(f"evidence_steps contains invalid or uninspected step ID: {st!r}")
        ev_text = raw_ev[idx].strip()
        if key in seen_pos:
            if ev_text not in mapped_ev[seen_pos[key]]:
                mapped_ev[seen_pos[key]] += "; " + ev_text
            continue
        seen_pos[key] = len(mapped_steps)
        mapped_steps.append(valid_steps[key])
        mapped_ev.append(ev_text)

    # Mirror TraceCompass error_spec.py: positive verdict with missing_evidence or no evidence downgrades cleanly.
    if detected and missing:
        detected = False
        app = "insufficient_evidence"
    if detected and (not mapped_steps or not mapped_ev or not reason):
        detected = False
        app = "insufficient_evidence"
        if not mapped_steps:
            missing.append("No valid evidence_steps were returned.")
        if not mapped_ev:
            missing.append("No factual evidence was returned.")
        if not reason:
            missing.append("No reason was returned.")

    raw_rec = raw.get("recovered")
    recovered: bool | None = (
        raw_rec
        if type(raw_rec) is bool
        else (True if episode_ok is True else (False if episode_ok is False else None))
    )

    sev = str(raw.get("severity") or "").strip().lower()
    if not detected:
        sev = "none"
        conf = 0.0
        mapped_steps = []
        mapped_ev = []
        recovered = None
    else:
        if sev not in ("minor_recovered", "major_inefficiency", "critical_failure"):
            if episode_ok is False or recovered is False:
                sev = "critical_failure"
            elif len(mapped_steps) >= 3:
                sev = "major_inefficiency"
            else:
                sev = "minor_recovered"
        if recovered is False and sev == "minor_recovered":
            sev = "critical_failure"

    return {
        "applicability": app,
        "detected": detected,
        "confidence": conf,
        "severity": sev,
        "recovered": recovered,
        "evidence_steps": mapped_steps[:16],
        "evidence": mapped_ev[:16],
        "reason": reason or ("No error detected." if not detected else "Detected embodied error."),
        "missing_evidence": missing[:8],
    }
