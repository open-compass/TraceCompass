#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
analysis_core.py — shared core of "Multi-Dimensional Error Analysis of Agent Trajectories"

Responsibilities (shared by the web page and the PDF so that definitions and
conclusions match exactly):
  1. Read analysis result JSON and resolve model / harness / benchmark / task scenario
  2. build_stats(): compute every number the report needs in one pass (error types /
     attribution sides / phases / abilities / three-dimension aggregation / quality /
     KPIs / representative cases)
  3. build_draft(): generate the LLM narrative once, cache it in draft.json keyed by a
     stats fingerprint, and reuse the same draft for the web page and the PDF (no
     double token spend)

Rendering (HTML page / PDF layout) lives in gen_report.py and gen_pdf_report.py.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.request
from collections import Counter
from datetime import date
from pathlib import Path
from typing import Union
from openai import OpenAI
import fnmatch

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except Exception:
    pass

HERE = Path(__file__).resolve().parent

# =============================================================================
# 0. Configuration
# =============================================================================

COUNT_MODE = "badcase"      # "badcase": 1 per hit;  "issue": sum issue_count
MAX_CASES = 12              # cases shown in traceback / appendix
MAX_STEPS_PER_CASE = 8
EVIDENCE_MAXLEN = 1200
REASON_MAXLEN = 420
DIM_TOP_TYPES = 5           # top N error types shown per group
TOP_TYPES = 40              # max rows in the error type table
MAX_FINDINGS_PER_CASE = 2     # max analyzer finding boxes shown per case
EVIDENCE_ITEM_MAXLEN = 700    # max length of a single evidence item (per box)
TRAJ_DIRNAME = "examples/"      # raw trajectory dir: <benchmark>--<harness>--<model>/details
TRAJ_MAX_STEPS = 40           # max model response steps shown
TRAJ_STEP_MAXLEN = 1200       # max length of a single step response
TRAJ_PROMPT_MAXLEN = 3000     # max length of the user prompt
SHARE_ONLY_DIMS = {"model", "harness", "scenario"}   # compare error composition only, not failure rate
SELF_SIDE = {"model": "Model", "harness": "Harness", "scenario": None}
DIM_MATRIX_TOP = 8              # composition matrix columns: top N types overall, the rest fold into "Other"
# ---- Three-dimension analysis: representative object selection ----
REPRESENTATIVE = {            # explicit list (shown in this order, wildcards allowed); empty = auto
    "model":    [
        # "gpt-5.6-sol", "deepseek-v4-pro", "deepseek-v4-flash", "glm-5.3", "kimi-k3", "Intern-S2-Preview-397B", "intern-s2-preview-mtp4", "intern-s2-preview-ac"
        ],
    "harness":  [],
    "scenario": [],
}
FULL_TABLE_DIMS = {"model"}
AUTO_TOP_N = {"model": 7, "harness": 5, "scenario": 6}   # max objects per dimension when auto-selecting
MIN_TRAJ = 0                                            # min sample size when auto-selecting
NAME_ALIAS = {                # (regex, replacement) applied in order, to merge spellings of the same object
    "model": [(r"^[\w.-]+/", ""),                         # openai/xxx -> xxx
              (r"[-_@](20\d{6}|20\d{2}-\d{2}-\d{2}|\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])"
               r"|(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01]))$", ""), # date suffix
              (r"-(preview|latest|instruct)$", "")],
    "harness": [],
}
# Case traceback source list: "<benchmark>--<harness>--<model>", i.e. the result directory name;
# wildcards allowed; empty = all sources
CASE_SOURCES = [
    # "deepsearchqa--naive_search_agent--glm-5.2",
    "frontierscience--naive_search_agent--gpt-5.6-sol",
    # "frontierscience--openclaw--gemini-3.7-flash",
    # "gdpval--openclaw--glm-5.2",
    # "scicode--scicode_tool_use--gpt-5.6-sol",
    # "sgi_deep_research--naive_search_agent--gpt-5.6-sol",
    # "swebench_verified--codex--gpt-5.6-luna",
    # "terminal_bench_2_1--claude_code--deepseek-v4-flash",
    # "terminal_bench_2_1--codex--gpt-5.6-luna",
    # "terminal_bench_2_1--terminus2--glm-5.2",
]

CATEGORY_COLORS = {"Model": "#3b6ef0", "Harness": "#12a594", "Environment": "#f0a132", "Evaluation": "#a35ce0"}
OTHER_COLOR = "#8b95a7"
STATUS_META = {"ok": ("OK", "#12a594"), "warn": ("Risk", "#f0a132"), "error": ("Error", "#e5484d")}
PHASE_PALETTE = ["#3b6ef0", "#4f86f7", "#12a594", "#3cb9a8",
                 "#f0a132", "#e2795b", "#a35ce0", "#7b8cff"]
_PHASE_COLOR: dict[str, str] = {}

FAULT_SIDE_EN = {
    "model": "Model", "agent": "Model", "policy": "Model",
    "harness": "Harness", "framework": "Harness", "scaffold": "Harness", "system": "Harness",
    "environment": "Environment", "env": "Environment", "tool": "Environment", "external": "Environment",
    "evaluation": "Evaluation", "evaluator": "Evaluation", "grader": "Evaluation", "benchmark": "Evaluation",
    "user": "User", "owner": "User", "data": "Data",
}

# benchmark -> task scenario (related benchmarks are grouped into one scenario)
SCENARIO_RULES = [
    (("frontierscience", "sgi_deep_research", "hle", "gpqa", "scibench", "science", "researchclawbench"), "Scientific Reasoning"),
    (("scicode", "terminal_bench", "terminalbench", "swebench", "swe_bench",
      "humaneval", "livecodebench", "coding", "code"), "Coding & Engineering"),
    (("aime", "math", "omni_math"), "Math Reasoning"),
    (("gdpval", "skillsbench", "xbench"), "Productivity Tasks"),
    (("deepsearchqa", "gaia"), "Search & Tool Use"),
]

DIM_DEF = {
    "model":    {"title": "Model Level", "label": "Model", "plural": "Models",
                 "peer": ("harness", "scenario"), "peer_labels": ("Harness", "Scenario")},
    "harness":  {"title": "Harness Level", "label": "Harness", "plural": "Harnesses",
                 "peer": ("model", "scenario"), "peer_labels": ("Model", "Scenario")},
    "scenario": {"title": "Task Scenario Level", "label": "Scenario", "plural": "Scenarios",
                 "peer": ("model", "harness"), "peer_labels": ("Model", "Harness")},
}
DIM_ORDER = ["model", "harness", "scenario"]

EV_STEP_KEYS = ("step", "step_index", "step_id", "step_no", "index", "idx", "turn", "turn_id")
EV_TEXT_KEYS = ("evidence", "quote", "snippet", "content", "text", "excerpt",
                "raw", "observation", "message", "detail", "details")
EV_ACT_KEYS = ("summary", "action", "description", "desc", "title", "explanation", "why")
EV_ROLE_KEYS = ("role", "source", "actor", "speaker", "side")
FIX_KEYS = ("suggestion", "suggestions", "recommendation", "recommendations", "fix", "action_items")

SRC_RE = re.compile(r"^(?P<bench>.+?)--(?P<harness>.+?)--(?P<model>.+)$")

DEFAULT_LLM = {
    "base_url": os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1"),
    "api_key": os.getenv("OPENAI_API_KEY", ""),
    "model": os.getenv("OPENAI_MODEL", "gpt-4o"),
    "temperature": 0.3,
    "timeout": 240,
    "retries": 3,
    "json_mode": True,
}

DEFAULT_DRAFT_NAME = "report_draft.json"


# =============================================================================
# 1. Basic helpers
# =============================================================================

def _pick(d, keys, default=None):
    if not isinstance(d, dict):
        return default
    for k in keys:
        v = d.get(k)
        if v not in (None, "", [], {}):
            return v
    return default


def _as_text(v, maxlen: int = EVIDENCE_MAXLEN) -> str:
    if isinstance(v, (dict, list)):
        v = json.dumps(v, ensure_ascii=False, indent=2)
    s = str(v).strip()
    return s if len(s) <= maxlen else s[:maxlen] + " …(truncated)"


def _f2(x) -> float:
    return round(float(x), 2)


def _pct(a, b) -> float:
    return round(a / b * 100, 1) if b else 0.0


def side_color(name: str) -> str:
    return CATEGORY_COLORS.get(name, OTHER_COLOR)


def phase_color(name: str) -> str:
    if name not in _PHASE_COLOR:
        _PHASE_COLOR[name] = PHASE_PALETTE[len(_PHASE_COLOR) % len(PHASE_PALETTE)]
    return _PHASE_COLOR[name]


def _side_en(side) -> str:
    key = str(side or "").strip().lower()
    return FAULT_SIDE_EN.get(key, FAULT_SIDE_EN.get(key.split("/")[0].split("-")[0], "Other"))


def _phase_of(raw):
    """'4 Action & Interaction' -> (4, 'Action & Interaction')"""
    s = str(raw or "").strip()
    m = re.match(r"^\s*(\d+)[\s.．、:-]*(.*)$", s)
    order, body = (int(m.group(1)), m.group(2).strip()) if m else (99, s)
    return order, (body or "Unlabeled phase")


def scenario_of(bench) -> str:
    s = str(bench or "").strip().lower()
    if not s or s == "-":
        return "Unlabeled scenario"
    for keys, name in SCENARIO_RULES:
        if any(k in s for k in keys):
            return name
    return "Other scenario"


def _weight(f: dict) -> int:
    return max(1, f["issues"]) if COUNT_MODE == "issue" else 1


# =============================================================================
# 2. Reading and normalization
# =============================================================================

def _parse_source(fp: str):
    """Parse the triple from the <benchmark>--<harness>--<model> directory / file name."""
    ap = os.path.abspath(fp)
    for cand in (os.path.basename(os.path.dirname(ap)),
                 os.path.splitext(os.path.basename(ap))[0]):
        m = SRC_RE.match(cand)
        if m:
            return m.group("bench").strip(), m.group("harness").strip(), m.group("model").strip()
    return "-", "-", "-"


def read_records(path: Union[str, list], base: Path | None = None) -> list:
    """Read analysis result files or directories, discovering analysis_results.json recursively.
    When a directory contains the standard file name analysis_results.json, only those result
    files are read, so that raw trajectory JSON under details/ is not mistaken for analysis
    results. If a directory has no standard result file, it falls back to the original behavior
    of reading JSON/JSONL files in the directory, searching recursively.
    """
    raw = [path] if isinstance(path, str) else list(path)
    paths = raw
    # Deduplicate multiple paths and keep a stable file order.
    files: list[str] = []
    seen: set[str] = set()

    def add_file(filename: str) -> None:
        key = os.path.abspath(filename)
        if key not in seen:
            seen.add(key)
            files.append(filename)

    for supplied in paths:
        if os.path.isdir(supplied):
            standard_results: list[str] = []
            fallback_results: list[str] = []
            for current, dirs, names in os.walk(supplied):
                # Skip common generated directories to avoid scanning virtualenvs,
                # frontend dependencies and caches.
                dirs[:] = sorted(
                    name for name in dirs
                    if name not in {
                        ".git", ".venv", "venv", "node_modules",
                        "__pycache__", ".pytest_cache",
                    }
                )
                for name in sorted(names):
                    lower = name.lower()
                    # The converter's raw-data sidecar is not an analysis result.
                    if lower.endswith(".source.json"):
                        continue
                    filename = os.path.join(current, name)
                    if lower == "analysis_results.json":
                        standard_results.append(filename)
                    elif lower.endswith((".json", ".jsonl")):
                        fallback_results.append(filename)
            # In a result directory, read only the standard analysis result files;
            # do not mix in trajectories from details/.
            candidates = standard_results or fallback_results
            for filename in sorted(candidates):
                add_file(filename)
        elif os.path.isfile(supplied):
            add_file(supplied)
        else:
            raise SystemExit(f"[err] path not found: {supplied}")
    if not files:
        raise SystemExit(f"[err] no .json/.jsonl files found: {paths}")
    records = []
    for fp in files:
        bench, harness, model = _parse_source(fp)
        src_key = f"{bench}--{harness}--{model}"
        with open(fp, encoding="utf-8") as f:
            raw_text = f.read().strip()
        if fp.lower().endswith(".jsonl"):
            obj = [json.loads(line) for line in raw_text.splitlines() if line.strip()]
        else:
            obj = json.loads(raw_text)
        if isinstance(obj, dict):
            obj = obj.get("results") or obj.get("data") or [obj]
        for record in obj:
            if not isinstance(record, dict):
                continue
            record.setdefault(
                "_source",
                {
                    "benchmark": bench,
                    "harness": harness,
                    "model": model,
                    "file": os.path.basename(fp),
                    "key": src_key,
                },
            )
            # Some legacy results may have no analysis_result; avoid crashing the report.
            analysis_result = record.get("analysis_result")
            if isinstance(analysis_result, dict):
                analysis_result.pop("ToolCallBurstAnalyzer", None)
            records.append(record)
        print(f"     · {bench} + {harness} + {model}  <- {fp}")
    if not records:
        raise SystemExit(f"[err] no usable analysis result records in: {files}")
    print(f"[ok] read {len(records)} records from {len(files)} files")
    return records


def _rec_meta(rec: dict) -> dict:
    src = rec.get("_source") or {}
    routing = rec.get("routing")
    model = _pick(rec, ("model", "model_name", "policy_model", "agent_model"))
    harness = _pick(rec, ("harness", "framework", "scaffold", "runner", "agent"))
    if isinstance(routing, dict):
        model = model or _pick(routing, ("model", "model_name", "target_model", "endpoint"))
        harness = harness or _pick(routing, ("harness", "framework", "scaffold", "route"))
    elif isinstance(routing, str) and routing.strip():
        model = model or routing.strip()
    model = model or src.get("model")
    harness = harness or src.get("harness")
    bench = _pick(rec, ("benchmark", "dataset", "suite", "task_suite")) or src.get("benchmark")
    scenario = _pick(rec, ("scenario", "task_type", "domain")) or scenario_of(bench)
    for k, rules in NAME_ALIAS.items():
        v = {"model": model, "harness": harness}.get(k)
        if v:
            prev = None
            while prev != v:                       # apply repeatedly until stable
                prev = v
                for pat, rep in rules:
                    v = re.sub(pat, rep, str(v), flags=re.I)
            if k == "model":
                model = v
            else:
                harness = v
    return {"model": str(model or "-"), "harness": str(harness or "-"),
            "benchmark": str(bench or "-"), "scenario": str(scenario or "-")}


def _findings(rec: dict) -> list:
    out = []
    for label, node in (rec.get("analysis_result") or {}).items():
        if not isinstance(node, dict):
            continue
        det = node.get("details") or {}
        if "analyzer_error" in det:       # analyzer errors are excluded from statistics
            continue
        order, phase = _phase_of(det.get("phase"))
        detected = bool(det.get("detected"))
        out.append({
            "label": label,
            "name": det.get("name_en") or det.get("name_zh") or label,
            "side": _side_en(det.get("fault_side")),
            "phase": phase, "phase_order": order,
            "is_bad": bool(node.get("is_badcase", detected)),
            "detected": detected,
            "conf": float(det.get("confidence") or 0.0),
            "issues": int(det.get("issue_count") or 0),
            "score": float(node.get("score") or 0.0),
            "ability": det.get("ability") or "",
            "applicability": det.get("applicability") or "",
            "reason": (det.get("reason") or "").strip(),
            "evidence": det.get("evidence") or [],
            "evidence_steps": det.get("evidence_steps") or [],
            "missing": det.get("missing_evidence") or [],
            "fixes": _pick(det, FIX_KEYS) or _pick(node, FIX_KEYS),
        })
    return out


def _analyzer_errors(rec: dict) -> int:
    return sum(1 for node in (rec.get("analysis_result") or {}).values()
               if isinstance(node, dict) and "analyzer_error" in (node.get("details") or {}))


def _seed_phase_colors(per_rec) -> None:
    seen = {}
    for _, fs, _ in per_rec:
        for f in fs:
            seen.setdefault(f["phase"], f["phase_order"])
    for name, _ in sorted(seen.items(), key=lambda kv: (kv[1], kv[0])):
        phase_color(name)


# =============================================================================
# 3. Aggregation — every number in the report comes from here (computed once)
# =============================================================================

def _counter_rows(cnt: Counter, total: int | None = None, extra=None) -> list:
    tot = total if total is not None else (sum(cnt.values()) or 1)
    rows = []
    for n, v in cnt.most_common():
        row = {"name": n, "count": v, "share": _pct(v, tot)}
        if extra:
            row.update(extra(n))
        rows.append(row)
    return rows


def select_representatives(key: str, cnt: Counter) -> list:
    pats = REPRESENTATIVE.get(key) or []
    if pats:
        keep = []
        for p in pats:
            hit = [n for n, _ in cnt.most_common() if n not in keep and (n == p or fnmatch.fnmatch(n, p))]
            if not hit:
                print(f"[warn] representative pattern {key}='{p}' matched no data")
            keep += hit
        return keep
    ranked = [n for n, c in cnt.most_common() if n != "-"]
    auto = [n for n in ranked if cnt[n] >= MIN_TRAJ][:AUTO_TOP_N[key]]
    return auto or ranked[:AUTO_TOP_N[key]]


def build_dimension(per_rec: list, key: str) -> dict:
    """Aggregate by model / harness / task scenario (JSON-serializable, shared by web + PDF + LLM)."""
    d = DIM_DEF[key]
    cnt = Counter((_rec_meta(rec).get(key) or "-") for rec, _, _ in per_rec)
    keep = select_representatives(key, cnt)
    keep_set, OTHER = set(keep), "__other__"
    g: dict[str, dict] = {}
    for rec, fs, bad in per_rec:
        meta = _rec_meta(rec)
        name = meta.get(key) or "-"
        if name not in keep_set and key not in FULL_TABLE_DIMS:
            name = OTHER
        n = g.setdefault(name, {
            "name": name, "traj": 0, "bad_traj": 0, "hits": 0, "conf_sum": 0.0,
            "types": Counter(), "sides": Counter(), "phases": Counter(), "abilities": Counter(),
            "type_side": {}, "peer0": set(), "peer1": set(), "benches": set(),
        })
        n["traj"] += 1
        n["peer0"].add(meta.get(d["peer"][0], "-"))
        n["peer1"].add(meta.get(d["peer"][1], "-"))
        n["benches"].add(meta.get("benchmark", "-"))
        if bad:
            n["bad_traj"] += 1
        for f in bad:
            w = _weight(f)
            n["hits"] += w
            n["conf_sum"] += f["conf"]
            n["types"][f["name"]] += w
            n["sides"][f["side"]] += w
            n["phases"][f["phase"]] += w
            n["type_side"][f["name"]] = f["side"]
            if f["ability"]:
                n["abilities"][f["ability"]] += w

    groups = []
    for n in sorted(g.values(), key=lambda x: (x["name"] not in keep_set,
                                               keep.index(x["name"]) if x["name"] in keep_set else -x["traj"],
                                               x["name"])):
        hits = n["hits"]
        groups.append({
            "name": n["name"],
            "traj": n["traj"], "bad_traj": n["bad_traj"],
            "rate": _pct(n["bad_traj"], n["traj"]),
            "hits": hits,
            "per_traj": _f2(hits / n["traj"]) if n["traj"] else 0.0,
            "avg_conf": _f2(n["conf_sum"] / hits) if hits else 0.0,
            "types": _counter_rows(n["types"], hits or 1,
                                   extra=lambda t, ts=n["type_side"]: {"side": ts.get(t, "Other")}),
            "sides": _counter_rows(n["sides"], hits or 1),
            "phases": _counter_rows(n["phases"], hits or 1),
            "abilities": _counter_rows(n["abilities"], hits or 1),
            "top_type": n["types"].most_common(1)[0][0] if n["types"] else "-",
            "top_side": n["sides"].most_common(1)[0][0] if n["sides"] else "-",
            "top_phase": n["phases"].most_common(1)[0][0] if n["phases"] else "-",
            "benches": sorted(x for x in n["benches"] if x and x != "-"),
            "peer0": sorted(x for x in n["peer0"] if x and x != "-"),
            "peer1": sorted(x for x in n["peer1"] if x and x != "-"),
        })
    for x in groups:
        x["bench_txt"] = ", ".join(x["benches"]) or "-"
        x["peer0_txt"] = ", ".join(x["peer0"]) or "-"
        x["peer1_txt"] = ", ".join(x["peer1"]) or "-"
    other = next((x for x in groups if x["name"] == OTHER), None)
    all_groups = [x for x in groups if x["name"] != OTHER]          # all objects (table)
    for x in all_groups:
        x["is_rep"] = x["name"] in keep_set
    groups = [x for x in all_groups if x["is_rep"]]                  # representative objects (analysis)
    rest = [x for x in all_groups if not x["is_rep"]] or ([other] if other else [])
    selection = {"mode": "whitelist" if REPRESENTATIVE.get(key) else "auto",
                 "total": len(cnt), "shown": len(groups), "full_table": key in FULL_TABLE_DIMS,
                 "others": ({"objects": len(cnt) - len(groups),
                             "traj": sum(x["traj"] for x in rest),
                             "hits": sum(x["hits"] for x in rest)} if rest else None)}
    # ---- Error composition matrix: share of each error type in each object's identified errors ----
    tot = Counter()
    for n in g.values():
        tot.update(n["types"])
    all_hits = sum(tot.values())
    cols = [t for t, _ in tot.most_common(DIM_MATRIX_TOP)]
    overall = {t: _pct(tot[t], all_hits) for t in cols}
    mrows = []
    for x in all_groups:
        type_cnt = {t["name"]: t["count"] for t in x["types"]}
        h = x["hits"]
        cells = []
        for t in cols:
            s = _pct(type_cnt.get(t, 0), h)
            cells.append({"count": type_cnt.get(t, 0), "share": s,
                          "lift": _f2(s / overall[t]) if overall[t] else 0.0})
        other = h - sum(c["count"] for c in cells)
        full = {t["name"]: t["count"] for t in x["types"]}
        if h and all_hits:
            devs = {t: full.get(t, 0) / h * 100 - tot[t] / all_hits * 100 for t in tot}
            tvd = round(0.5 * sum(abs(v) for v in devs.values()), 1)
            over = max(devs.items(), key=lambda kv: kv[1])
        else:
            tvd, over = None, (None, 0.0)
        mrows.append({"name": x["name"], "hits": h, "cells": cells, "is_rep": x["is_rep"],
                      "other": {"count": other, "share": _pct(other, h)},
                      "tvd": tvd, "over": {"name": over[0], "pp": round(over[1], 1)}})
    matrix = {"cols": cols, "overall": [overall[t] for t in cols],
              "rows": mrows, "total_hits": all_hits}
    return {"key": key, "title": d["title"], "label": d["label"], "plural": d["plural"],
            "peer_labels": list(d["peer_labels"]), "groups": groups,
            "mode": "share" if key in SHARE_ONLY_DIMS else "rate", "matrix": matrix,
            "selection": selection, "all_groups": all_groups}


# ---------------- Raw trajectory files (details/): task prompt + model step responses ----------------

def _traj_file(rec: dict) -> str | None:
    base = os.path.join(TRAJ_DIRNAME, rec.get("_source").get("key"), "details")
    if not base or not os.path.isdir(base):
        return None
    tid, cat = str(rec.get("task_id")), str(rec.get("category"))
    return os.path.join(base, f"{tid}_{cat}.json")


def load_trajectory(rec: dict):
    """Return {"file":..., "prompt": step 1 user prompt, "answers":[{"i": step id, "text": response}]}"""
    fp = _traj_file(rec)
    if not fp:
        return {"file": None, "prompt": "", "answers": []}
    try:
        with open(fp, encoding="utf-8") as f:
            raw = f.read().strip()
        obj = ([json.loads(l) for l in raw.splitlines() if l.strip()]
               if fp.lower().endswith(".jsonl") else json.loads(raw))
    except Exception as ex:
        print(f"[warn] failed to read trajectory {fp}: {ex}")
        return {"file": os.path.basename(fp), "prompt": "", "answers": []}

    attempts = obj.get("attempts")
    for attempt_id, attempt in attempts.items():
        prompt, answers = "", []
        traj = attempt["trajectory"]
        steps = traj["steps"]
        for idx, step in enumerate(steps):
            if not prompt:
                prompt = step["user_content"]
            answers.append({"i": step["step_id"],
                            "text": _as_text(str(step["assistant_content"]), TRAJ_STEP_MAXLEN)})
        return {"file": os.path.basename(fp), "prompt": _as_text(prompt, TRAJ_PROMPT_MAXLEN),
                "answers": answers[:TRAJ_MAX_STEPS]}


def _finding_block(f: dict) -> dict:
    """All evidence of one analyzer -> one box (no per-item boxes)."""
    items = f["evidence"] if isinstance(f["evidence"], list) else ([f["evidence"]] if f["evidence"] else [])
    lines, nums = [], []
    for it in items:
        if isinstance(it, dict):
            idx = _pick(it, EV_STEP_KEYS)
            txt = _as_text(_pick(it, EV_TEXT_KEYS, it), EVIDENCE_ITEM_MAXLEN)
        else:
            idx, txt = None, _as_text(it, EVIDENCE_ITEM_MAXLEN)
        if idx is not None:
            nums.append(str(idx))
        lines.append((f"[step {idx}] " if idx is not None else "· ") + txt)
    steps = [str(x) for x in (f["evidence_steps"] or [])] or nums
    if not lines:
        lines = ["Missing evidence: " + "; ".join(map(str, f["missing"]))] if f["missing"] else \
                [f["reason"] or "(no raw excerpt attached)"]
    return {
        "name": f["name"], "label": f["label"], "side": f["side"], "phase": f["phase"],
        "conf": _f2(f["conf"]), "ability": f["ability"], "issues": f["issues"],
        "status": "error" if f["is_bad"] else "warn",
        "steps": steps, "step_txt": ("Steps " + ", ".join(dict.fromkeys(steps))) if steps else "No step labels",
        "evidence": "\n".join(lines),
        "reason": f["reason"] or "-",
        "missing": [str(x) for x in (f["missing"] or [])],
    }


def build_cases(per_rec: list) -> list:
    """At least one case per source (<benchmark>--<harness>--<model>); one evidence box per
    analyzer; the trajectory Q&A is attached."""
    def _key(rec):
        return (rec.get("_source") or {}).get("key") or ", ".join(
            [_rec_meta(rec)[k] for k in ("benchmark", "harness", "model")])

    ranked = sorted([(rec, fs, sorted(bad, key=lambda x: (-x["conf"], x["phase_order"])))
                     for rec, fs, bad in per_rec if bad],
                    key=lambda t: (-len(t[2]), -t[2][0]["conf"]))

    all_keys = sorted({_key(r) for r, _, _ in per_rec})
    if CASE_SOURCES:
        targets = []
        for p in CASE_SOURCES:
            hit = [k for k in all_keys if (k == p or fnmatch.fnmatch(k, p)) and k not in targets]
            if not hit:
                print(f"[warn] case source '{p}' matched no data")
            targets += hit
    else:
        targets = all_keys
    by_src = {k: [] for k in targets}
    for item in ranked:                                   # ranked by types hit / confidence
        k = _key(item[0])
        if k in by_src:
            by_src[k].append(item)
    for k in targets:                                     # no badcase for this source: show a passing sample
        if not by_src[k]:
            pool = sorted([t for t in per_rec if _key(t[0]) == k], key=lambda t: -len(t[1]))
            by_src[k] = pool[:1]
    chosen = [by_src[k][0] for k in targets if by_src[k]]          # ① one per source
    max_len = max([len(v) for v in by_src.values()] or [0])
    for depth in range(1, max_len):                                # ② round-robin up to MAX_CASES
        for k in targets:
            if len(chosen) >= MAX_CASES:
                break
            if depth < len(by_src[k]):
                chosen.append(by_src[k][depth])
        if len(chosen) >= MAX_CASES:
            break
    order = {k: i for i, k in enumerate(targets)}
    chosen.sort(key=lambda t: (order[_key(t[0])], -len(t[2])))     # display in list order

    cases = []
    for rec, fs, bad in chosen:
        meta, src = _rec_meta(rec), _key(rec)
        blocks = [_finding_block(f) for f in bad][:MAX_FINDINGS_PER_CASE]
        dropped = max(0, len(bad) - len(blocks))
        traj = load_trajectory(rec)
        top = bad[0] if bad else None

        cause = (top["reason"] if top else
                 "No error type was triggered for this trajectory; it is listed as a passing example for this source.")
        if top and len(bad) > 1:
            cause += " Concurrent hits: " + ", ".join(f'{f["name"]} ({f["side"]} / {f["phase"]})'
                                                      for f in bad[1:])

        actions = []
        for f in bad:
            fx = f["fixes"]
            if isinstance(fx, str):
                actions.append(fx)
            elif isinstance(fx, list):
                actions += [str(x) for x in fx]
            else:
                actions.append(f'{f["side"]} side · {f["phase"]}: review "{f["name"]}"'
                               + (f' (ability: {f["ability"]})' if f["ability"] else ""))

        ev_steps = sorted({s for b in blocks for s in b["steps"]})
        review = (_pick(rec, ("human_review", "reviewed", "review_status")) or "Auto-attribution (pending human review)")
        review = (f'{review} · {len(bad)}/{len(fs)} types hit'
                  + (f' ({dropped} folded)' if dropped else "")
                  + f' · {len(ev_steps)} evidence steps'
                  + (f' · trajectory file {traj["file"]}' if traj["file"] else " · trajectory file not found"))

        cases.append({
            "id": f'{rec.get("task_id", "TASK")}#{rec.get("attempt_id", "1")}',
            "source": src,
            "title": (top["name"] + (f" (+{len(bad) - 1} more)" if len(bad) > 1 else "")) if top else "No-hit sample",
            "model": meta["model"], "harness": meta["harness"],
            "benchmark": meta["benchmark"], "scenario": meta["scenario"],
            "scenario_txt": f'{meta["scenario"]} / {meta["benchmark"]}',
            "verdict": "Fail (badcase)" if bad else "Pass (no hits)",
            "primary": top["side"] if top else "-", "error_type": top["name"] if top else "-",
            "phase": top["phase"] if top else "-", "conf": _f2(top["conf"]) if top else 0.0,
            "hit_types": [f["name"] for f in bad],
            "evidence_steps": len(ev_steps),
            "steps_total": _pick(rec, ("steps_total", "num_steps", "step_count"))
                           or (len(traj["answers"]) or "-"),
            "reviewed": review, "root_cause": cause,
            "reason": ((top["reason"] if top else "") or "")[:REASON_MAXLEN],
            "actions": list(dict.fromkeys(actions))[:4],
            "findings": blocks,
            "prompt": traj["prompt"], "answers": traj["answers"], "traj_file": traj["file"],
        })
    return cases


def build_stats(records: list) -> dict:
    per_rec = [(rec, fs, [f for f in fs if f["is_bad"]])
               for rec, fs in ((r, _findings(r)) for r in records)]
    _seed_phase_colors(per_rec)

    n_rec = len(records)
    n_bad = sum(1 for _, _, b in per_rec if b)
    tasks = {r.get("task_id") for r in records}
    aerr = sum(_analyzer_errors(r) for r in records)

    # ---- Error types ----
    types = {}
    for rec, fs, bad in per_rec:
        for f in fs:
            t = types.setdefault(f["name"], {
                "name": f["name"], "side": f["side"], "phase": f["phase"],
                "phase_order": f["phase_order"], "ability": f["ability"],
                "checked": 0, "hit": 0, "conf": 0.0, "issues": 0, "missing": 0,
            })
            t["checked"] += 1
            if f["missing"]:
                t["missing"] += 1
            if f["is_bad"]:
                t["hit"] += _weight(f)
                t["conf"] += f["conf"]
                t["issues"] += max(1, f["issues"])
    total_hit = sum(t["hit"] for t in types.values())
    denom = total_hit or 1
    type_rows = []
    for t in types.values():
        if not t["hit"]:
            continue
        type_rows.append({**t, "share": _pct(t["hit"], denom),
                          "hit_rate": _pct(t["hit"], t["checked"]),
                          "avg_conf": _f2(t["conf"] / t["hit"])})
    type_rows.sort(key=lambda x: (-x["hit"], -x["avg_conf"]))

    def group(key):
        g = {}
        for r in type_rows:
            k = r[key] or "Unlabeled"
            n = g.setdefault(k, {"name": k, "hit": 0, "types": 0, "order": r.get("phase_order", 99)})
            n["hit"] += r["hit"]
            n["types"] += 1
            n["order"] = min(n["order"], r.get("phase_order", 99))
        out = list(g.values())
        for n in out:
            n["share"] = _pct(n["hit"], denom)
        return out

    sides = sorted(group("side"), key=lambda x: -x["hit"])
    phases = sorted(group("phase"), key=lambda x: x["order"])
    abilities = sorted(group("ability"), key=lambda x: -x["hit"])[:12]

    # ---- Three dimensions ----
    dimensions = {k: build_dimension(per_rec, k) for k in DIM_ORDER}

    # ---- Quality ----
    all_f = [f for _, fs, _ in per_rec for f in fs]
    bad_f = [f for f in all_f if f["is_bad"]]
    quality = {
        "checks_total": len(all_f), "hit_total": len(bad_f),
        "with_step_evidence": sum(1 for f in bad_f if f["evidence"] or f["evidence_steps"]),
        "missing_evidence": sum(1 for f in bad_f if f["missing"]),
        "avg_conf": _f2(sum(f["conf"] for f in bad_f) / len(bad_f)) if bad_f else 0.0,
        "high_conf": sum(1 for f in bad_f if f["conf"] >= 0.8),
        "analyzer_errors": aerr,
    }
    quality["evidence_rate"] = _pct(quality["with_step_evidence"], quality["hit_total"])
    quality["high_conf_rate"] = _pct(quality["high_conf"], quality["hit_total"])

    overview = {
        "records": n_rec, "tasks": len(tasks),
        "bad_records": n_bad, "clean_records": n_rec - n_bad, "bad_rate": _pct(n_bad, n_rec),
        "error_types": len(type_rows), "checked_types": len(types),
        "total_hits": total_hit,
        "hits_per_bad_rec": _f2(total_hit / n_bad) if n_bad else 0.0,
        "hits_per_rec": _f2(total_hit / n_rec) if n_rec else 0.0,
        "models": sorted({_rec_meta(r)["model"] for r in records}),
        "harnesses": sorted({_rec_meta(r)["harness"] for r in records}),
        "scenarios": sorted({_rec_meta(r)["scenario"] for r in records}),
        "benchmarks": sorted({_rec_meta(r)["benchmark"] for r in records}),
        "analyzer_errors": aerr,
    }

    unit = "issues" if COUNT_MODE == "issue" else "hits"
    note = (f"Counting rule: each triggered (is_badcase=true) error type counts once; unit = {unit}. "
            f"This run: {n_rec} trajectories / {total_hit} hit records.")
    if aerr:
        note += f" Another {aerr} analyzer error records (analyzer_error) were excluded."

    # ---- Web KPI cards ----
    metrics = [
        {"label": "Trajectories Analyzed", "value": n_rec, "unit": "",
         "delta": f'{len(overview["benchmarks"])} benchmarks'},
        {"label": "Failed Trajectories", "value": n_bad, "unit": "",
         "delta": f'badcase rate {overview["bad_rate"]}%'},
        {"label": "Error Hit Records", "value": total_hit, "unit": "",
         "delta": f'avg. {overview["hits_per_rec"]} per trajectory'},
        {"label": "Models Covered", "value": len(overview["models"]), "unit": "",
         "delta": ", ".join(g["name"] for g in dimensions["model"]["groups"])},
        {"label": "Harnesses Covered", "value": len(overview["harnesses"]), "unit": "",
         "delta": ", ".join(g["name"] for g in dimensions["harness"]["groups"])},
        {"label": "Task Scenarios", "value": len(overview["scenarios"]), "unit": "",
         "delta": ", ".join(overview["scenarios"])},
        {"label": "Error Type Dictionary", "value": len(types), "unit": "",
         "delta": f"{len(type_rows)} triggered in this run"},
        {"label": "Avg. Confidence", "value": quality["avg_conf"], "unit": "",
         "delta": f'evidence coverage {quality["evidence_rate"]}%'},
    ]

    return {
        "generated_at": date.today().isoformat(),
        "overview": overview, "quality": quality,
        "types": type_rows, "sides": sides, "phases": phases, "abilities": abilities,
        "dimensions": dimensions, "metrics": metrics,
        "cases": build_cases(per_rec),
        "notes": {"counting": note},
    }


# =============================================================================
# 4. LLM narrative — generated once (cached by stats fingerprint), shared by web and PDF
# =============================================================================

def stats_for_llm(s: dict) -> dict:
    def dim(d):
        share = d.get("mode") == "share"
        gs = []
        for g in d["groups"][:10]:
            x = {"name": g["name"], "traj": g["traj"], "hits": g["hits"], "avg_conf": g["avg_conf"],
                 "top_types": g["types"][:4], "sides": g["sides"], "phases": g["phases"][:4],
                 "benchmarks": g["benches"], "peers": [g["peer0_txt"], g["peer1_txt"]]}
            if not share:
                x.update(bad_traj=g["bad_traj"], bad_rate=g["rate"], hits_per_traj=g["per_traj"])
            gs.append(x)
        out = {"title": d["title"], "mode": d.get("mode", "rate"), "groups": gs}
        out["selection"] = d["selection"]
        if share:
            m = d["matrix"]
            out["composition"] = {**m, "rows": [r for r in m["rows"] if r.get("is_rep")]}
            out["note"] = ("The sampled benchmarks and trajectory counts differ across objects, so failure "
                           "rates are not comparable; only error composition (share and lift) is compared")
        return out

    return {
        "overview": {k: v for k, v in s["overview"].items()},
        "quality": s["quality"],
        "top_error_types": [{k: r[k] for k in ("name", "side", "phase", "ability", "hit",
                                               "share", "hit_rate", "avg_conf")}
                            for r in s["types"][:20]],
        "by_fault_side": s["sides"], "by_phase": s["phases"], "by_ability": s["abilities"],
        "dimensions": {k: dim(s["dimensions"][k]) for k in DIM_ORDER},
        "typical_cases": [{k: c[k] for k in ("id", "scenario", "model", "harness",
                                             "error_type", "primary", "phase", "conf", "reason")}
                          for c in s["cases"][:6]],
    }


SCHEMA_HINT = """{
  "overall": {
    "summary": "Overall conclusion, 130-180 words: coverage, overall failure profile, main judgments",
    "highlights": [{"title": "Short feature title (max 8 words)", "text": "60-90 words of evidence, citing the given statistics"}]
  },
  "scope_note": "Data definitions and methodology, 90-140 words: counting unit, hit criteria, meaning of attribution sides, limitations",
  "dimension_analysis": {
    "model":    {"overview": "Overall judgment for this dimension, 110-170 words",
                 "groups": [{"name": "must be taken from dimensions.model.groups[].name",
                             "text": "75-110 words of analysis for this object", "suggestion": "40-70 words of actionable recommendations"}],
                 "insight": "Key cross-object differences, 55-95 words"},
    "harness":  {"overview": "...", "groups": [{"name": "...", "text": "...", "suggestion": "..."}], "insight": "..."},
    "scenario": {"overview": "...", "groups": [{"name": "...", "text": "...", "suggestion": "..."}], "insight": "..."}
  },
  "comparison": [{"title": "Short comparison title", "text": "90-150 words on cross-model / harness / scenario differences"}],
  "conclusion": {
    "text": "Overall conclusion, 130-180 words",
    "actions": [{"item": "Action item (max 10 words)", "focus": "Key content (max 35 words)",
                 "priority": "High/Medium/Low", "owner": "Model side/Harness side/Environment side/Evaluation side/Data side"}]
  },
  "limitations": ["Methodology or data limitation, 20-40 words each"]
}"""

SYSTEM_PROMPT = """You are a senior analyst for LLM and agent evaluation, writing the narrative sections of an evaluation report for technical decision-makers.

Hard requirements:
1. Use only the numbers given in [Statistics]; never compute, infer, or invent any number, model name, harness name, or benchmark name that is not provided.
2. If uncertain, leave it out or state explicitly that "the current sample is insufficient to judge".
3. Objective, restrained tone; written technical English; no marketing language; no first person.
4. Keep the given precision for numbers; write percentages as "xx.x%" and hit counts as "xx hits".
5. Output strict JSON only: no markdown code fences, no extra explanation.
6. dimension_analysis must contain the keys model / harness / scenario, and each key's groups must cover every given object in that dimension with exactly matching names.
7. Separate responsibilities: the model dimension covers capability gaps, the harness dimension covers framework and tool-chain defects, the scenario dimension covers failure patterns driven by task characteristics.
8. The groups of each dimension are representative objects only; selection.others is the aggregate of objects that are not listed individually. Never evaluate it as a single object and never name objects that are not listed."""

USER_TMPL = """Write the narrative sections of the evaluation report based on the following agent trajectory error analysis statistics.

The report (the same structure on the web page and in the PDF) contains: overall conclusion / data definitions and error taxonomy / analysis by model / analysis by harness / analysis by task scenario / cross-dimensional comparison / conclusion and recommendations.
All tables and charts are generated by the program; you only produce the narrative text. Task scenarios are aggregated from related benchmarks (for example, frontierscience and hle map to Scientific Reasoning; scicode and terminal_bench map to Coding & Engineering).

[Statistics]
{stats}

[Output JSON Schema]
{schema}

Note: give 3 highlights; 2-3 comparison items; 3-5 actions; 2-3 limitations. Output JSON only.
Use the terms "share" (share of the object's identified errors) and "lift" (ratio to the overall share) consistently."""


def build_messages(stats: dict) -> list:
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_TMPL.format(
                stats=json.dumps(stats_for_llm(stats), ensure_ascii=False, indent=1),
                schema=SCHEMA_HINT)}]


def call_llm(messages: list, cfg: dict) -> str:
    if not cfg.get("api_key"):
        raise RuntimeError("Missing API key: set the OPENAI_API_KEY environment variable")
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    payload = {"model": cfg["model"], "messages": messages}
    if cfg.get("json_mode"):
        payload["response_format"] = {"type": "json_object"}

    client = OpenAI(api_key=cfg["api_key"], base_url=cfg.get("base_url"), timeout=cfg.get("timeout", 240))

    last = None
    for i in range(cfg.get("retries", 3)):
        try:
            obj = client.chat.completions.create(**payload)
            usage = obj.usage
            print(f'[ok] LLM responded (model={obj.model}, tokens={usage.total_tokens if usage else "?"})')
            return obj.choices[0].message.content or ""
        except Exception as ex:
            last = repr(ex)
            # Endpoint does not support json_object: disable JSON mode and retry
            if "response_format" in str(ex) and payload.pop("response_format", None):
                print("[warn] endpoint does not support json_object; JSON mode disabled, retrying")
                continue
            print(f'[warn] LLM attempt {i + 1}/{cfg.get("retries", 3)} failed: {last}')
            time.sleep(1.5 * (i + 1))

    raise RuntimeError(f"LLM call failed: {last}")


def parse_json_loose(text: str) -> dict:
    t = re.sub(r"^```(?:json)?\s*|\s*```$", "", (text or "").strip(), flags=re.S).strip()
    try:
        return json.loads(t)
    except json.JSONDecodeError:
        pass
    start = t.find("{")
    depth, in_str, esc = 0, False, False
    for i in range(start, len(t)):
        c = t[i]
        if in_str:
            if esc:
                esc = False
            elif c == "\\":
                esc = True
            elif c == '"':
                in_str = False
            continue
        if c == '"':
            in_str = True
        elif c == "{":
            depth += 1
        elif c == "}":
            depth -= 1
            if depth == 0:
                return json.loads(t[start:i + 1])
    raise ValueError("Could not parse JSON from the model output")


def _group_text(g: dict, key: str) -> str:
    if not g["hits"]:
        return (f'{g["name"]}: {g["traj"]} trajectories, no error type triggered in this run; '
                f'the current sample is insufficient to judge its weak spots.')
    tops = "; ".join(f'{t["name"]} ({t["count"]} hits, {t["share"]}% of this group, attributed to {t["side"]})'
                    for t in g["types"][:3])
    return (f'{g["name"]}: {g["traj"]} trajectories analyzed, {g["bad_traj"]} with at least one error, '
            f'badcase rate {g["rate"]}%; {g["hits"]} hit records in total, {g["per_traj"]} per trajectory '
            f'on average, average confidence {g["avg_conf"]}. The main error types are {tops}. '
            f'Errors concentrate in the {g["top_phase"]} phase, and the primary responsible side is {g["top_side"]}.')


def self_side_share(dim_key: str, g: dict):
    """Return (responsible side name, its share of the object's identified errors)."""
    side = SELF_SIDE.get(dim_key)
    if side:
        return side, next((s["share"] for s in g["sides"] if s["name"] == side), 0.0)
    top = g["sides"][0] if g["sides"] else None           # sides are sorted by hit count, descending
    return (top["name"], top["share"]) if top else ("-", 0.0)


def self_side_label(dim_key: str) -> str:
    side = SELF_SIDE.get(dim_key)
    return f"{side} side" if side else "Primary attribution"


def _share_fallback(d: dict) -> dict:
    m, gs = d["matrix"], d["groups"]
    cells = [(r["name"], m["cols"][i], c) for r in m["rows"] if r.get("is_rep")
             for i, c in enumerate(r["cells"]) if c["count"]]
    hi = max(cells, key=lambda t: (t[2]["lift"], t[2]["share"])) if cells else None
    self_side = lambda g: next((s["share"] for s in g["sides"] if s["name"] == "Harness"), 0.0)

    def text(g):
        if not g["hits"]:
            return f'{g["name"]}: no errors identified in this run; the current sample is insufficient to judge its error composition.'
        row = next(r for r in m["rows"] if r["name"] == g["name"])
        top = sorted([(m["cols"][i], m["overall"][i], c) for i, c in enumerate(row["cells"]) if c["count"]],
                     key=lambda t: -t[2]["share"])[:3]
        tops = "; ".join(f'{n} {c["share"]}% (overall {o}%, lift {c["lift"]})' for n, o, c in top)
        return (f'{g["name"]}: {g["hits"]} identified errors; the composition is dominated by {tops}; '
                f'{self_side(g)}% are attributed to the Harness side, and the most affected phase is {g["top_phase"]}.')

    return {
        "overview": (f'{d["title"]} covers {len(gs)} objects. The sampled benchmarks and trajectory counts differ '
                     f'across objects, so failure rates are not comparable; this section only compares each error '
                     f'type\'s share of the object\'s identified errors and its deviation from the overall '
                     f'composition (lift).'),
        "groups": [{"name": g["name"], "text": text(g),
                    "suggestion": (f'Investigate {g["top_type"]}, the largest share for {g["name"]}, first; '
                                   f'reproduce the Harness-side attributions one by one and assess the impact of fixes.'
                                   if g["hits"] else f'Collect more samples for {g["name"]} before assessing its error composition.')}
                   for g in gs],
        "insight": (f'Relative to the overall composition, "{hi[1]}" is most over-represented in {hi[0]} '
                    f'({hi[2]["share"]}% share, lift {hi[2]["lift"]}).'
                    if hi else "The current sample is insufficient to judge differences in error composition across objects."),
    }


def fallback_draft(s: dict) -> dict:
    ov, q = s["overview"], s["quality"]
    top = s["types"][0] if s["types"] else {"name": "-", "hit": 0, "share": 0, "side": "-", "phase": "-"}
    side_txt = ", ".join(f'{x["name"]} {x["share"]}%' for x in s["sides"][:4]) or "-"

    dim_analysis = {}
    for k in DIM_ORDER:
        d = s["dimensions"][k]
        if d.get("mode") == "share":
            dim_analysis[k] = _share_fallback(d)
            continue
        gs = d["groups"]
        worst = max(gs, key=lambda g: (g["rate"], g["hits"])) if gs else None
        dim_analysis[k] = {
            "overview": (f'{d["title"]} covers {len(gs)} objects: '
                         + "; ".join(f'{g["name"]} badcase rate {g["rate"]}% ({g["bad_traj"]}/{g["traj"]})'
                                    for g in gs[:5])
                         + (f'. {worst["name"]} has the highest failure rate; its top error type is '
                            f'{worst["top_type"]}, occurring mainly in the {worst["top_phase"]} phase.'
                            if worst else ".")),
            "groups": [{"name": g["name"], "text": _group_text(g, k),
                        "suggestion": (f'For {g["name"]}, add targeted samples and regression cases for high-frequency types such as {g["top_type"]}, '
                                       f'and have the {g["top_side"]}-side attributions reviewed by a human before using them as an optimization input.'
                                       if g["hits"] else f'Increase the sample size for {g["name"]} before assessing its weak spots.')}
                       for g in gs],
            "insight": (f'Differences across objects show up mainly in the badcase rate and the hit density per trajectory; '
                        f'with {ov["records"]} trajectories in the current sample, cross-object conclusions only reflect '
                        f'relative differences within this run.'),
        }

    return {
        "overall": {
            "summary": (f'This run analyzed {ov["records"]} execution trajectories ({ov["tasks"]} tasks, '
                        f'{len(ov["benchmarks"])} benchmarks, {len(ov["scenarios"])} task scenarios); '
                        f'{ov["bad_records"]} of them contain at least one attributable error, a failed-trajectory '
                        f'share of {ov["bad_rate"]}%. In total {ov["total_hits"]} error records were hit across '
                        f'{ov["error_types"]} error types, {ov["hits_per_bad_rec"]} types per failed trajectory on '
                        f'average. By attribution side the shares are {side_txt}. The average confidence of the '
                        f'diagnosis is {q["avg_conf"]}, and {q["evidence_rate"]}% of hits come with traceable '
                        f'step-level evidence.'),
            "highlights": [
                {"title": f'{top["name"]} is the top bottleneck',
                 "text": f'This error type was hit {top.get("hit", 0)} times, {top.get("share", 0)}% of all hits; '
                         f'it is attributed to the {top.get("side", "-")} side and occurs mainly in the '
                         f'{top.get("phase", "-")} phase.'},
                {"title": "Errors concentrate in a few phases",
                 "text": ", ".join(f'{p["name"]} {p["share"]}%'
                                  for p in sorted(s["phases"], key=lambda x: -x["hit"])[:3])
                         + "; the remaining phases are relatively dispersed."},
                {"title": "Evidence completeness",
                 "text": f'{q["evidence_rate"]}% of hit records have step-level evidence, {q["missing_evidence"]} are '
                         f'flagged as missing evidence, and {q["high_conf_rate"]}% are high confidence (>=0.8); '
                         f'{q["analyzer_errors"]} analyzer errors were excluded.'},
            ],
        },
        "scope_note": ("The unit of analysis is one error-type judgment on one trajectory; a single trajectory can "
                       "hit several error types. Hit rate = hits / number of applicable samples for that error type. "
                       "The attribution side comes from fault_side and separates four responsible parties: Model, "
                       "Harness, Environment and Evaluation. Task scenarios are aggregated from related benchmarks. "
                       "Confidence is the strength of the automatic attribution; low-confidence and missing-evidence "
                       "items need human review before being used as conclusions. Analyzer error records are excluded "
                       "from every metric."),
        "dimension_analysis": dim_analysis,
        "comparison": [
            {"title": "Model vs. harness differences",
             "text": ("Models: " + "; ".join(f'{g["name"]} failure rate {g["rate"]}%'
                                            for g in s["dimensions"]["model"]["groups"][:4])
                      + ". Harnesses (by error composition): " + "; ".join(
                          f'{g["name"]} is dominated by {g["types"][0]["name"]} ({g["types"][0]["share"]}%)'
                          for g in s["dimensions"]["harness"]["groups"][:4] if g["types"]) + ".")},
            {"title": "Task scenario differences",
             "text": "; ".join(f'{g["name"]} failure rate {g["rate"]}% ({g["bad_traj"]}/{g["traj"]}), '
                              f'top type {g["top_type"]}' for g in s["dimensions"]["scenario"]["groups"][:5]) + "."},
        ],
        "conclusion": {
            "text": (f'This run diagnosed {ov["records"]} trajectories and {ov["error_types"]} triggered error types, '
                     f'with an overall failure rate of {ov["bad_rate"]}%. Errors concentrate in a small number of '
                     f'high-frequency types and key phases. Remediation should proceed by attribution side: close '
                     f'model capability gaps, fix execution-framework defects, and calibrate evaluation criteria. '
                     f'High-value failure cases should be turned into a regression set to verify convergence in the '
                     f'next iteration.'),
            "actions": [
                {"item": "Close high-frequency gaps", "focus": f'Add training and regression samples for high-frequency types such as {top["name"]}',
                 "priority": "High", "owner": f'{top.get("side", "Model")} side'},
                {"item": "Fix framework defects", "focus": "Reproduce the Harness-side attributions one by one and report fixes with an impact assessment",
                 "priority": "High", "owner": "Harness side"},
                {"item": "Calibrate evaluation criteria", "focus": "Review grading rules for evaluation-side attributions so that correct results are not misjudged",
                 "priority": "Medium", "owner": "Evaluation side"},
                {"item": "Improve evidence completeness", "focus": f'Fill in step-level evidence for the {q["missing_evidence"]} records flagged as missing evidence',
                 "priority": "Medium", "owner": "Data side"},
            ],
        },
        "limitations": [
            "Automatic attribution confidence is not the same as a human conclusion; low-confidence judgments need review before use.",
            "A single trajectory can hit several error types; shares are based on hit records, not trajectories, and do not add up to the failure rate.",
            "The sample may be unevenly distributed across models, harnesses and scenarios, so cross-object comparisons only reflect relative differences in the current sample.",
        ],
    }


def normalize_draft(draft: dict, s: dict) -> dict:
    """Fill in missing fields so that neither renderer breaks; every object of the three
    dimensions must have narrative text."""
    fb = fallback_draft(s)
    out = dict(fb)
    for k, v in (draft or {}).items():
        if v:
            out[k] = v
    out["overall"] = {**fb["overall"], **(draft.get("overall") or {})}
    out["conclusion"] = {**fb["conclusion"], **(draft.get("conclusion") or {})}

    da_in = (draft or {}).get("dimension_analysis") or {}
    da_out = {}
    for k in DIM_ORDER:
        base, got = fb["dimension_analysis"][k], (da_in.get(k) or {})
        gmap = {str(g.get("name")): g for g in (got.get("groups") or []) if isinstance(g, dict)}
        groups = []
        for g in base["groups"]:
            hit = gmap.get(g["name"]) or {}
            groups.append({"name": g["name"],
                           "text": (hit.get("text") or g["text"]).strip(),
                           "suggestion": (hit.get("suggestion") or g["suggestion"]).strip()})
        da_out[k] = {"overview": (got.get("overview") or base["overview"]).strip(),
                     "groups": groups,
                     "insight": (got.get("insight") or base["insight"]).strip()}
    out["dimension_analysis"] = da_out
    return out


def fingerprint(stats: dict) -> str:
    raw = json.dumps(stats_for_llm(stats), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def build_draft(stats: dict, *, use_llm: bool = True, from_draft: str | None = None,
                cache_path: str | None = None, llm_cfg: dict | None = None,
                force: bool = False) -> dict:
    """Produce the narrative text. Priority: --from-draft > cache with matching fingerprint >
    LLM > offline template. The cache means the web page and the PDF (or repeated runs)
    call the LLM only once."""
    fp = fingerprint(stats)
    draft, src = None, ""

    if from_draft:
        with open(from_draft, encoding="utf-8") as f:
            draft, src = json.load(f), f"draft file {from_draft}"
    elif cache_path and os.path.isfile(cache_path) and not force:
        try:
            with open(cache_path, encoding="utf-8") as f:
                cached = json.load(f)
            if (cached.get("_meta") or {}).get("fingerprint") == fp:
                draft, src = cached, f"cached draft {os.path.basename(cache_path)} (fingerprint matches)"
            else:
                print("[info] cached draft fingerprint mismatch (statistics changed); regenerating")
        except Exception as ex:
            print(f"[warn] failed to read cached draft, ignoring: {ex}")

    if draft is None:
        if not use_llm:
            draft, src = fallback_draft(stats), "offline template (--no-llm)"
        else:
            cfg = {**DEFAULT_LLM, **(llm_cfg or {})}
            try:
                draft, src = parse_json_loose(call_llm(build_messages(stats), cfg)), f'LLM {cfg["model"]}'
            except Exception as ex:
                print(f"[warn] LLM unavailable, falling back to template text: {ex}")
                draft, src = fallback_draft(stats), "offline template (LLM failed)"

    draft = normalize_draft(draft, stats)
    draft["_meta"] = {"fingerprint": fp, "source": src, "generated_at": stats["generated_at"]}
    print(f"[ok] narrative source: {src}")

    if cache_path:
        os.makedirs(os.path.dirname(os.path.abspath(cache_path)) or ".", exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(draft, f, ensure_ascii=False, indent=2)
        print(f"[ok] draft written: {cache_path} (edit it and re-render with --from-draft, no tokens spent)")
    return draft


def load_all(data_paths, *, use_llm=True, from_draft=None, cache_path=None,
             llm_cfg=None, force_llm=False, base: Path | None = None):
    """All-in-one: records + stats + draft. Both the web page and the PDF go through this entry point."""
    records = read_records(data_paths, base=base)
    stats = build_stats(records)
    print(f'[ok] stats done: {stats["overview"]["records"]} trajectories / '
          f'{stats["overview"]["total_hits"]} hits / {stats["overview"]["error_types"]} error types / '
          f'models {len(stats["dimensions"]["model"]["groups"])} · '
          f'harnesses {len(stats["dimensions"]["harness"]["groups"])} · '
          f'scenarios {len(stats["dimensions"]["scenario"]["groups"])}')
    draft = build_draft(stats, use_llm=use_llm, from_draft=from_draft,
                        cache_path=cache_path, llm_cfg=llm_cfg, force=force_llm)
    return records, stats, draft