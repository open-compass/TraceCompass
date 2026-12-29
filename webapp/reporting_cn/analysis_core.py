#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
analysis_core.py —— 「Agent 轨迹多维错误分析」共享内核

职责(网页端与 PDF 端共用, 保证口径与结论完全一致):
  1. 读取分析结果 JSON, 解析 模型 / Harness / benchmark / 任务场景
  2. build_stats(): 一次性算出报告所需的全部数字(错误类型 / 归因域 / 环节 / 能力项 /
     三维度聚合 / 质量 / KPI / 典型案例)
  3. build_draft(): 一次性产出 LLM 叙述文字, 按 stats 指纹缓存到 draft.json,
     网页与 PDF 复用同一份文稿, 不重复花 token

渲染(HTML 网页 / PDF 排版)分别在 gen_report.py 与 gen_pdf_report.py。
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
import fnmatch   # ← import 区新增

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except Exception:
    pass

HERE = Path(__file__).resolve().parent

# =============================================================================
# 0. 配置
# =============================================================================

COUNT_MODE = "badcase"      # "badcase": 每条命中记 1;  "issue": 按 issue_count 累加
MAX_CASES = 12              # 案例回溯 / 附录案例条数
MAX_STEPS_PER_CASE = 8
EVIDENCE_MAXLEN = 1200
REASON_MAXLEN = 420
DIM_TOP_TYPES = 5           # 每个分组展示 TOP N 错误类型
TOP_TYPES = 40              # 错误类型表最多行数
MAX_FINDINGS_PER_CASE = 2     # 单条案例最多展示多少个 analyzer 结论框
EVIDENCE_ITEM_MAXLEN = 700    # 单条 evidence 文本截断(框内逐条)
TRAJ_DIRNAME = "examples/"      # 轨迹原文件目录: <benchmark>--<harness>--<model>/details
TRAJ_MAX_STEPS = 40           # 最多展示多少个模型回答步骤
TRAJ_STEP_MAXLEN = 1200       # 单个步骤回答截断
TRAJ_PROMPT_MAXLEN = 3000     # user prompt 截断
SHARE_ONLY_DIMS = {"model","harness","scenario"}   # 这些维度只比较错误构成, 不比较失败率
SELF_SIDE = {"model": "模型", "harness": "Harness", "scenario": None}
DIM_MATRIX_TOP = 8              # 构成矩阵列数: 全维度命中最多的 N 类, 其余并入"其他"
# ---- 三维分析: 代表对象筛选 ----
REPRESENTATIVE = {            # 指定名单(按此顺序展示, 支持通配); 空列表 = 自动选
    "model":    [
        # "gpt-5.6-sol", "deepseek-v4-pro", "deepseek-v4-flash", "glm-5.3", "kimi-k3", "Intern-S2-Preview-397B", "intern-s2-preview-mtp4", "intern-s2-preview-ac"
        ],
    "harness":  [],
    "scenario": [],
}
FULL_TABLE_DIMS = {"model"}
AUTO_TOP_N = {"model": 7, "harness": 5, "scenario": 6}   # 自动选时每维最多几个
MIN_TRAJ = 0                                            # 自动选的最小样本量
NAME_ALIAS = {                # (正则, 替换) 依次作用, 用于合并同一对象的不同写法
    "model": [(r"^[\w.-]+/", ""),                         # openai/xxx -> xxx
              (r"[-_@](20\d{6}|20\d{2}-\d{2}-\d{2}|\d{2}(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01])"
               r"|(0[1-9]|1[0-2])(0[1-9]|[12]\d|3[01]))$", ""), # 日期后缀
              (r"-(preview|latest|instruct)$", "")],
    "harness": [],
}
# 案例回溯的源名单: "<benchmark>--<harness>--<model>", 即结果目录名, 支持通配; 空 = 全部源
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

CATEGORY_COLORS = {"模型": "#3b6ef0", "Harness": "#12a594", "环境": "#f0a132", "评测": "#a35ce0"}
OTHER_COLOR = "#8b95a7"
STATUS_META = {"ok": ("正常", "#12a594"), "warn": ("风险", "#f0a132"), "error": ("失误", "#e5484d")}
PHASE_PALETTE = ["#3b6ef0", "#4f86f7", "#12a594", "#3cb9a8",
                 "#f0a132", "#e2795b", "#a35ce0", "#7b8cff"]
_PHASE_COLOR: dict[str, str] = {}

FAULT_SIDE_ZH = {
    "model": "模型", "agent": "模型", "policy": "模型",
    "harness": "Harness", "framework": "Harness", "scaffold": "Harness", "system": "Harness",
    "environment": "环境", "env": "环境", "tool": "环境", "external": "环境",
    "evaluation": "评测", "evaluator": "评测", "grader": "评测", "benchmark": "评测",
    "user": "用户", "owner": "用户", "data": "数据",
}

# benchmark -> 任务场景(同类 benchmark 聚合成一个场景)
SCENARIO_RULES = [
    (("frontierscience", "sgi_deep_research", "hle", "gpqa", "scibench", "science", "researchclawbench"), "科学推理"),
    (("scicode", "terminal_bench", "terminalbench", "swebench", "swe_bench",
      "humaneval", "livecodebench", "coding", "code"), "编程工程"),
    # (("deep_research", "deepresearch", "browsecomp", "websearch", "search", "research"), "深度检索"),
    (("aime", "math", "omni_math"), "数学推理"),
    # (("gdpval", "deepsearchqa", "gaia", "osworld", "tau_bench", "taubench", "webarena", "agentbench", "skillsbench", "xbench"), "通用智能体"),
    (("gdpval", "skillsbench", "xbench"), "生产力场景"),
    (("deepsearchqa", "gaia"), "检索与工具使用"),
]

DIM_DEF = {
    "model":    {"title": "模型层面", "peer": ("harness", "scenario"), "peer_zh": ("Harness", "场景")},
    "harness":  {"title": "Harness 层面", "peer": ("model", "scenario"), "peer_zh": ("模型", "场景")},
    "scenario": {"title": "任务场景层面", "peer": ("model", "harness"), "peer_zh": ("模型", "Harness")},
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
# 1. 基础工具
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
    return s if len(s) <= maxlen else s[:maxlen] + " …(截断)"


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


def _side_zh(side) -> str:
    key = str(side or "").strip().lower()
    return FAULT_SIDE_ZH.get(key, FAULT_SIDE_ZH.get(key.split("/")[0].split("-")[0], "其他"))


def _phase_of(raw):
    """'4 Action & Interaction' -> (4, 'Action & Interaction')"""
    s = str(raw or "").strip()
    m = re.match(r"^\s*(\d+)[\s.．、:-]*(.*)$", s)
    order, body = (int(m.group(1)), m.group(2).strip()) if m else (99, s)
    return order, (body or "未标注环节")


def scenario_of(bench) -> str:
    s = str(bench or "").strip().lower()
    if not s or s == "-":
        return "未标注场景"
    for keys, zh in SCENARIO_RULES:
        if any(k in s for k in keys):
            return zh
    return "其他场景"


def _weight(f: dict) -> int:
    return max(1, f["issues"]) if COUNT_MODE == "issue" else 1


# =============================================================================
# 2. 读取与归一化
# =============================================================================

def _parse_source(fp: str):
    """从 <benchmark>--<harness>--<model> 目录名/文件名解析三元组。"""
    ap = os.path.abspath(fp)
    for cand in (os.path.basename(os.path.dirname(ap)),
                 os.path.splitext(os.path.basename(ap))[0]):
        m = SRC_RE.match(cand)
        if m:
            return m.group("bench").strip(), m.group("harness").strip(), m.group("model").strip()
    return "-", "-", "-"


def read_records(path: Union[str, list], base: Path | None = None) -> list:
    """读取分析结果文件或目录，递归发现 analysis_results.json。
    目录中存在标准文件名 analysis_results.json 时，只读取这些结果文件，
    避免把 details/ 下的原始轨迹 JSON 当作分析结果。若目录内没有标准
    结果文件，则回退到原有的“读取目录中的 JSON/JSONL 文件”行为，并递归搜索。
    """
    raw = [path] if isinstance(path, str) else list(path)
    # root = base or HERE
    # paths = [
    #     p if os.path.isabs(p) else str((root / p).resolve())
    #     for p in raw
    # ]
    paths = raw
    # 保持传入多个路径时去重，并稳定文件顺序。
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
                # 跳过常见生成目录，避免递归扫描虚拟环境、前端依赖和缓存。
                dirs[:] = sorted(
                    name for name in dirs
                    if name not in {
                        ".git", ".venv", "venv", "node_modules",
                        "__pycache__", ".pytest_cache",
                    }
                )
                for name in sorted(names):
                    lower = name.lower()
                    # 转换器的原始数据 sidecar 不是分析结果。
                    if lower.endswith(".source.json"):
                        continue
                    filename = os.path.join(current, name)
                    if lower == "analysis_results.json":
                        standard_results.append(filename)
                    elif lower.endswith((".json", ".jsonl")):
                        fallback_results.append(filename)
            # 结果目录中优先只读标准分析结果文件，不把 details/ 中的轨迹混入。
            candidates = standard_results or fallback_results
            for filename in sorted(candidates):
                add_file(filename)
        elif os.path.isfile(supplied):
            add_file(supplied)
        else:
            raise SystemExit(f"[err] 路径不存在: {supplied}")
    if not files:
        raise SystemExit(f"[err] 没有找到 .json/.jsonl 文件: {paths}")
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
            # 某些历史结果可能没有 analysis_result，避免报告加载时直接报错。
            analysis_result = record.get("analysis_result")
            if isinstance(analysis_result, dict):
                analysis_result.pop("ToolCallBurstAnalyzer", None)
            records.append(record)
        print(f"     · {bench} + {harness} + {model}  <- {fp}")
    if not records:
        raise SystemExit(f"[err] 文件中没有可用的分析结果记录: {files}")
    print(f"[ok] 读入 {len(records)} 条记录, 来自 {len(files)} 个文件")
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
            while prev != v:                       # 反复应用直到不再变化
                prev = v
                for pat, rep in rules:
                    v = re.sub(pat, rep, str(v), flags=re.I)
            # for pat, rep in rules:
            #     v = re.sub(pat, rep, str(v), flags=re.I)
            if k == "model": model = v
            else: harness = v
    return {"model": str(model or "-"), "harness": str(harness or "-"),
            "benchmark": str(bench or "-"), "scenario": str(scenario or "-")}


def _findings(rec: dict) -> list:
    out = []
    for label, node in (rec.get("analysis_result") or {}).items():
        if not isinstance(node, dict):
            continue
        det = node.get("details") or {}
        if "analyzer_error" in det:       # 分析器异常不计入统计
            continue
        order, phase = _phase_of(det.get("phase"))
        detected = bool(det.get("detected"))
        out.append({
            "label": label,
            "name": det.get("name_zh") or det.get("name_en") or label,
            "side": _side_zh(det.get("fault_side")),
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
# 3. 统计聚合 —— 报告里每一个数字都产自这里(只算一次)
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
                print(f"[warn] 代表名单 {key}='{p}' 未匹配到任何数据")
            keep += hit
        return keep
    ranked = [n for n, c in cnt.most_common() if n != "-"]
    auto = [n for n in ranked if cnt[n] >= MIN_TRAJ][:AUTO_TOP_N[key]]
    return auto or ranked[:AUTO_TOP_N[key]]
def build_dimension(per_rec: list, key: str) -> dict:
    """按 模型 / Harness / 任务场景 聚合(输出可 JSON 序列化, 供网页+PDF+LLM 共用)。"""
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
    # for n in sorted(g.values(), key=lambda x: (-x["traj"], x["name"])):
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
                                   extra=lambda t, ts=n["type_side"]: {"side": ts.get(t, "其他")}),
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
        x["bench_txt"] = "、".join(x["benches"]) or "-"
        x["peer0_txt"] = "、".join(x["peer0"]) or "-"
        x["peer1_txt"] = "、".join(x["peer1"]) or "-"
    other = next((x for x in groups if x["name"] == OTHER), None)
    all_groups = [x for x in groups if x["name"] != OTHER]          # 全部对象(表格)
    for x in all_groups:
        x["is_rep"] = x["name"] in keep_set
    groups = [x for x in all_groups if x["is_rep"]]                  # 代表对象(分析)
    rest = [x for x in all_groups if not x["is_rep"]] or ([other] if other else [])
    selection = {"mode": "whitelist" if REPRESENTATIVE.get(key) else "auto",
                 "total": len(cnt), "shown": len(groups), "full_table": key in FULL_TABLE_DIMS,
                 "others": ({"objects": len(cnt) - len(groups),
                             "traj": sum(x["traj"] for x in rest),
                             "hits": sum(x["hits"] for x in rest)} if rest else None)}
    # ---- 错误构成矩阵: 各对象内 错误类型 占本对象全部识别错误 的比例 ----
    tot = Counter()
    for n in g.values():
        tot.update(n["types"])
    all_hits = sum(tot.values())
    cols = [t for t, _ in tot.most_common(DIM_MATRIX_TOP)]
    overall = {t: _pct(tot[t], all_hits) for t in cols}
    mrows = []
    for x in all_groups:
        cnt = {t["name"]: t["count"] for t in x["types"]}
        h = x["hits"]
        cells = []
        for t in cols:
            s = _pct(cnt.get(t, 0), h)
            cells.append({"count": cnt.get(t, 0), "share": s,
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
    return {"key": key, "title": d["title"], "peer_zh": list(d["peer_zh"]), "groups": groups,
            "mode": "share" if key in SHARE_ONLY_DIMS else "rate", "matrix": matrix, "selection": selection, "all_groups": all_groups}


# ---------------- 轨迹原文件(details/) 读取: 问题 + 模型逐步作答 ----------------

def _traj_file(rec: dict) -> str | None:
    base = os.path.join(TRAJ_DIRNAME, rec.get("_source").get("key"), "details")
    if not base or not os.path.isdir(base):
        return None
    tid, cat = str(rec.get("task_id")), str(rec.get("category"))
    return os.path.join(base, f"{tid}_{cat}.json")


def load_trajectory(rec: dict):
    """返回 {"file":..., "prompt": step1 的 user 问题, "answers":[{"i":步号,"text":回答}]}"""
    fp = _traj_file(rec)
    if not fp:
        return {"file": None, "prompt": "", "answers": []}
    try:
        with open(fp, encoding="utf-8") as f:
            raw = f.read().strip()
        obj = ([json.loads(l) for l in raw.splitlines() if l.strip()]
               if fp.lower().endswith(".jsonl") else json.loads(raw))
    except Exception as ex:
        print(f"[warn] 轨迹读取失败 {fp}: {ex}")
        return {"file": os.path.basename(fp), "prompt": "", "answers": []}

    attempts = obj.get("attempts")
    for attempt_id, attempt in attempts.items():
        prompt, answers = "", []
        traj = attempt["trajectory"]
        steps = traj["steps"]
        for idx, step in enumerate(steps):
            if not prompt:
                prompt = step["user_content"]
            answers.append({"i":step["step_id"], "text":_as_text(str(step["assistant_content"]),TRAJ_STEP_MAXLEN)})
        return {"file": os.path.basename(fp), "prompt": _as_text(prompt, TRAJ_PROMPT_MAXLEN),
            "answers": answers[:TRAJ_MAX_STEPS]}


def _finding_block(f: dict) -> dict:
    """一个 analyzer 的全部证据 → 一个框(不再逐条分框)。"""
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
        lines = ["证据缺失: " + "; ".join(map(str, f["missing"]))] if f["missing"] else \
                [f["reason"] or "(未附原始片段)"]
    return {
        "name": f["name"], "label": f["label"], "side": f["side"], "phase": f["phase"],
        "conf": _f2(f["conf"]), "ability": f["ability"], "issues": f["issues"],
        "status": "error" if f["is_bad"] else "warn",
        "steps": steps, "step_txt": ("步骤 " + "、".join(dict.fromkeys(steps))) if steps else "无步骤标注",
        "evidence": "\n".join(lines),
        "reason": f["reason"] or "-",
        "missing": [str(x) for x in (f["missing"] or [])],
    }
def build_cases(per_rec: list) -> list:
    """每个源(<benchmark>--<harness>--<model>)至少一条; 每个 analyzer 一个证据框; 附轨迹问答。"""
    def _key(rec):
        return (rec.get("_source") or {}).get("key") or "、".join(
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
                print(f"[warn] 案例源 '{p}' 未匹配到任何数据")
            targets += hit
    else:
        targets = all_keys
    by_src = {k: [] for k in targets}
    for item in ranked:                                   # ranked 已按 命中类数/置信度 排好
        k = _key(item[0])
        if k in by_src:
            by_src[k].append(item)
    for k in targets:                                     # 该源无 badcase: 取一条通过样本示例
        if not by_src[k]:
            pool = sorted([t for t in per_rec if _key(t[0]) == k], key=lambda t: -len(t[1]))
            by_src[k] = pool[:1]
    chosen = [by_src[k][0] for k in targets if by_src[k]]          # ① 每源保底 1 条
    max_len = max([len(v) for v in by_src.values()] or [0])
    for depth in range(1, max_len):                                # ② 轮转补齐到 MAX_CASES
        for k in targets:
            if len(chosen) >= MAX_CASES:
                break
            if depth < len(by_src[k]):
                chosen.append(by_src[k][depth])
        if len(chosen) >= MAX_CASES:
            break
    order = {k: i for i, k in enumerate(targets)}
    chosen.sort(key=lambda t: (order[_key(t[0])], -len(t[2])))     # 按名单顺序展示

    cases = []
    for rec, fs, bad in chosen:
        meta, src = _rec_meta(rec), _key(rec)
        blocks = [_finding_block(f) for f in bad][:MAX_FINDINGS_PER_CASE]
        dropped = max(0, len(bad) - len(blocks))
        traj = load_trajectory(rec)
        top = bad[0] if bad else None

        cause = (top["reason"] if top else "本条轨迹未命中任何错误类型, 作为该源样本示例列出。")
        if top and len(bad) > 1:
            cause += "　并发命中: " + "、".join(f'{f["name"]}({f["side"]}/{f["phase"]})' for f in bad[1:])

        actions = []
        for f in bad:
            fx = f["fixes"]
            if isinstance(fx, str):
                actions.append(fx)
            elif isinstance(fx, list):
                actions += [str(x) for x in fx]
            else:
                actions.append(f'{f["side"]}侧 · {f["phase"]}: 复核「{f["name"]}」'
                               + (f'(能力项 {f["ability"]})' if f["ability"] else ""))

        ev_steps = sorted({s for b in blocks for s in b["steps"]})
        review = (_pick(rec, ("human_review", "reviewed", "review_status")) or "自动归因(待人工复核)")
        review = (f'{review} · 命中 {len(bad)}/{len(fs)} 类'
                  + (f'(已折叠 {dropped} 类)' if dropped else "")
                  + f' · 证据步骤 {len(ev_steps)} 个'
                  + (f' · 轨迹原文 {traj["file"]}' if traj["file"] else " · 未找到轨迹原文件"))

        cases.append({
            "id": f'{rec.get("task_id", "TASK")}#{rec.get("attempt_id", "1")}',
            "source": src,
            "title": (top["name"] + (f" 等 {len(bad)} 类失误" if len(bad) > 1 else "")) if top else "无命中样本",
            "model": meta["model"], "harness": meta["harness"],
            "benchmark": meta["benchmark"], "scenario": meta["scenario"],
            "scenario_txt": f'{meta["scenario"]} / {meta["benchmark"]}',
            "verdict": "失败(badcase)" if bad else "通过(无命中)",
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

    # ---- 错误类型 ----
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
            k = r[key] or "未标注"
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

    # ---- 三维度 ----
    dimensions = {k: build_dimension(per_rec, k) for k in DIM_ORDER}

    # ---- 质量 ----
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

    unit = "次问题" if COUNT_MODE == "issue" else "条命中"
    note = (f"统计口径: 命中(is_badcase=true)的错误类型逐条计数, 计数单位 = {unit}; "
            f"本次样本 {n_rec} 条轨迹 / {total_hit} 条命中记录。")
    if aerr:
        note += f" 另有 {aerr} 条分析器异常记录(analyzer_error)未纳入统计。"

    # ---- 网页 KPI 卡 ----
    metrics = [
        {"label": "已分析轨迹", "value": n_rec, "unit": "条",
         "delta": f'{len(overview["benchmarks"])} 个 benchmark'},
        {"label": "命中失误轨迹", "value": n_bad, "unit": "条", "delta": f'badcase 率 {overview["bad_rate"]}%'},
        {"label": "失误命中记录", "value": total_hit, "unit": "条",
         "delta": f'均值 {overview["hits_per_rec"]} 条/轨迹'},
        {"label": "覆盖模型", "value": len(overview["models"]), "unit": "个",
         "delta": "、".join(g["name"] for g in dimensions["model"]["groups"])},
        {"label": "覆盖 Harness", "value": len(overview["harnesses"]), "unit": "类",
         "delta": "、".join(g["name"] for g in dimensions["harness"]["groups"])},
        {"label": "任务场景", "value": len(overview["scenarios"]), "unit": "类",
         "delta": "、".join(overview["scenarios"])},
        {"label": "错误类型字典", "value": len(types), "unit": "类", "delta": f"本批命中 {len(type_rows)} 类"},
        {"label": "平均置信度", "value": quality["avg_conf"], "unit": "",
         "delta": f'证据完备率 {quality["evidence_rate"]}%'},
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
# 4. LLM 文稿 —— 只生成一次(按 stats 指纹缓存), 网页与 PDF 共用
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
            out["note"] = "各对象采样的 benchmark 与轨迹数不同, 失败率不可比; 仅比较错误构成 share 与 lift"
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
    "summary": "总体结论段落, 260-380字: 覆盖范围、整体失败画像、主要判断",
    "highlights": [{"title": "特征小标题(12字内)", "text": "80-160字论证, 引用给定统计数值"}]
  },
  "scope_note": "数据口径与方法说明 140-220字: 统计单位、命中判定、归因域含义、局限",
  "dimension_analysis": {
    "model":    {"overview": "该维度整体判断 160-260字",
                 "groups": [{"name": "必须取自 dimensions.model.groups[].name",
                             "text": "该对象 120-200字分析", "suggestion": "60-110字可执行建议"}],
                 "insight": "跨对象关键差异 80-150字"},
    "harness":  {"overview": "...", "groups": [{"name": "...", "text": "...", "suggestion": "..."}], "insight": "..."},
    "scenario": {"overview": "...", "groups": [{"name": "...", "text": "...", "suggestion": "..."}], "insight": "..."}
  },
  "comparison": [{"title": "对比小标题", "text": "120-220字, 跨模型/Harness/场景的横向差异"}],
  "conclusion": {
    "text": "综合结论 220-340字",
    "actions": [{"item": "建议事项(16字内)", "focus": "重点内容(50字内)",
                 "priority": "高/中/低", "owner": "模型侧/Harness侧/环境侧/评测侧/数据侧"}]
  },
  "limitations": ["方法或数据局限, 每条 30-60字"]
}"""

SYSTEM_PROMPT = """你是一名负责大模型与智能体评测的资深分析师, 正在撰写提交给技术决策层的中文评测报告文字部分。

硬性要求:
1. 只能使用【统计数据】中给出的数值; 严禁计算、推断或编造任何未给出的数字、模型名、Harness 名、benchmark 名。
2. 不确定的内容宁可不写, 或明确写成"当前样本不足以判断"。
3. 语气客观克制, 书面技术语言, 不使用营销词汇与第一人称。
4. 引用数值保留原精度, 百分比写作"xx.x%", 命中数写作"xx 条"。
5. 严格输出 JSON, 不要 markdown 代码块, 不要额外解释。
6. dimension_analysis 必须包含 model / harness / scenario 三个键, 且每个键的 groups 覆盖该维度全部给定对象, name 精确一致。
7. 区分责任方: 模型层面看能力短板, Harness 层面看框架与工具链缺陷, 任务场景层面看任务特性带来的共性失误。
8. 各维度 groups 仅为代表对象; selection.others 是未单列对象的合计, 不得当作单一对象评价, 也不得点名未列出的对象。"""

USER_TMPL = """请基于以下智能体轨迹错误分析统计结果, 撰写评测报告的文字部分。

该报告(网页与 PDF 同构)包含: 总体结论 / 数据口径与错误体系 / 模型层面分析 / Harness 层面分析 / 任务场景层面分析 / 横向对比 / 综合结论与建议。
所有表格与图表由程序生成, 你只需产出叙述文字。任务场景已按同类 benchmark 聚合(如 frontierscience 与 hle 归入科学推理, scicode 与 terminal_bench 归入编程工程)。

【统计数据】
{stats}

【输出 JSON Schema】
{schema}

注意: highlights 给 3 条; comparison 给 2-3 条; actions 给 3-5 条; limitations 给 2-3 条。直接输出 JSON。
行文中 share 写作"占比"，lift 写作"相对全体的倍数"，不要出现英文术语。"""


def build_messages(stats: dict) -> list:
    return [{"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": USER_TMPL.format(
                stats=json.dumps(stats_for_llm(stats), ensure_ascii=False, indent=1),
                schema=SCHEMA_HINT)}]


def call_llm(messages: list, cfg: dict) -> str:
    if not cfg.get("api_key"):
        raise RuntimeError("缺少 API Key: 设置环境变量 OPENAI_API_KEY")
    url = cfg["base_url"].rstrip("/") + "/chat/completions"
    payload = {"model": cfg["model"], "messages": messages}
    # if cfg.get("temperature") is not None:
    #     payload["temperature"] = cfg["temperature"]
    if cfg.get("json_mode"):
        payload["response_format"] = {"type": "json_object"}
        
    client = OpenAI(api_key=cfg["api_key"], base_url=cfg.get("base_url"), timeout=cfg.get("timeout", 240))

    last = None
    for i in range(cfg.get("retries", 3)):
        try:
            obj = client.chat.completions.create(**payload)
            usage = obj.usage
            print(f'[ok] LLM 返回 (model={obj.model}, tokens={usage.total_tokens if usage else "?"})')
            return obj.choices[0].message.content or ""
        except Exception as ex:
            last = repr(ex)
            # 端点不支持 json_object 时关闭 JSON 模式重试
            if "response_format" in str(ex) and payload.pop("response_format", None):
                print("[warn] 端点不支持 json_object, 已关闭 JSON 模式重试")
                continue
            print(f'[warn] LLM 第 {i + 1}/{cfg.get("retries", 3)} 次失败: {last}')
            time.sleep(1.5 * (i + 1))

    raise RuntimeError(f"LLM 调用失败: {last}")

    last = None
    for i in range(cfg.get("retries", 3)):
        try:
            req = urllib.request.Request(
                url, method="POST",
                data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
                headers={"Content-Type": "application/json",
                         "Authorization": f'Bearer {cfg["api_key"]}'})
            with urllib.request.urlopen(req, timeout=cfg.get("timeout", 240)) as r:
                obj = json.loads(r.read().decode("utf-8"))
            usage = obj.get("usage") or {}
            print(f'[ok] LLM 返回 (model={obj.get("model", cfg["model"])}, '
                  f'tokens={usage.get("total_tokens", "?")})')
            return obj["choices"][0]["message"].get("content") or ""
        except urllib.error.HTTPError as ex:
            body = ex.read().decode("utf-8", "ignore")[:400]
            last = f"HTTP {ex.code}: {body}"
            if ex.code == 400 and "response_format" in body and payload.pop("response_format", None):
                print("[warn] 端点不支持 json_object, 已关闭 JSON 模式重试")
                continue
        except Exception as ex:
            last = repr(ex)
        print(f'[warn] LLM 第 {i + 1}/{cfg.get("retries", 3)} 次失败: {last}')
        time.sleep(1.5 * (i + 1))
    raise RuntimeError(f"LLM 调用失败: {last}")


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
    raise ValueError("无法从模型输出中解析 JSON")


def _group_text(g: dict, key: str) -> str:
    if not g["hits"]:
        return (f'{g["name"]} 共 {g["traj"]} 条轨迹, 本批未命中任何错误类型, '
                f'当前样本不足以判断其薄弱环节。')
    tops = "；".join(f'{t["name"]}（{t["count"]} 条, 占本组 {t["share"]}%, 归因{t["side"]}）'
                    for t in g["types"][:3])
    return (f'{g["name"]} 共分析 {g["traj"]} 条轨迹, 其中 {g["bad_traj"]} 条命中失误, '
            f'badcase 率 {g["rate"]}%; 累计命中 {g["hits"]} 条记录, 平均每条轨迹 {g["per_traj"]} 条, '
            f'平均置信度 {g["avg_conf"]}。主要错误类型为 {tops}。'
            f'失误集中于 {g["top_phase"]} 环节, 主要责任方为{g["top_side"]}侧。')

def self_side_share(dim_key: str, g: dict):
    """返回 (责任方名称, 占本对象全部识别错误的百分比)。"""
    side = SELF_SIDE.get(dim_key)
    if side:
        return side, next((s["share"] for s in g["sides"] if s["name"] == side), 0.0)
    top = g["sides"][0] if g["sides"] else None           # sides 已按命中数降序排列
    return (top["name"], top["share"]) if top else ("-", 0.0)
def self_side_label(dim_key: str) -> str:
    side = SELF_SIDE.get(dim_key)
    return f"{side}侧归因" if side else "主因归属"
def _share_fallback(d: dict) -> dict:
    m, gs = d["matrix"], d["groups"]
    cells = [(r["name"], m["cols"][i], c) for r in m["rows"] if r.get("is_rep")
             for i, c in enumerate(r["cells"]) if c["count"]]
    hi = max(cells, key=lambda t: (t[2]["lift"], t[2]["share"])) if cells else None
    self_side = lambda g: next((s["share"] for s in g["sides"] if s["name"] == "Harness"), 0.0)

    def text(g):
        if not g["hits"]:
            return f'{g["name"]} 本批未识别到错误, 当前样本不足以判断其错误构成。'
        row = next(r for r in m["rows"] if r["name"] == g["name"])
        top = sorted([(m["cols"][i], m["overall"][i], c) for i, c in enumerate(row["cells"]) if c["count"]],
                     key=lambda t: -t[2]["share"])[:3]
        tops = "；".join(f'{n} 占 {c["share"]}%（全体 {o}%，lift {c["lift"]}）' for n, o, c in top)
        return (f'{g["name"]} 共识别 {g["hits"]} 条错误, 错误构成以 {tops} 为主; '
                f'Harness 侧归因占 {self_side(g)}%, 高发环节为 {g["top_phase"]}。')

    return {
        "overview": (f'{d["title"]}共覆盖 {len(gs)} 个对象。各对象采样的 benchmark 与轨迹数不同, 失败率不具可比性, '
                     f'本节仅比较各错误类型占该对象全部识别错误的比例及其相对全体构成的偏离(lift)。'),
        "groups": [{"name": g["name"], "text": text(g),
                    "suggestion": (f'优先排查 {g["name"]} 中占比最高的 {g["top_type"]}, '
                                   f'对 Harness 侧归因项逐条复现并评估修复影响面。'
                                   if g["hits"] else f'补充 {g["name"]} 的样本后再评估其错误构成。')}
                   for g in gs],
        "insight": (f'相对全体错误构成, {hi[0]} 的「{hi[1]}」偏高最明显(占 {hi[2]["share"]}%, lift {hi[2]["lift"]})。'
                    if hi else "当前样本不足以判断各对象错误构成差异。"),
    }
def fallback_draft(s: dict) -> dict:
    ov, q = s["overview"], s["quality"]
    top = s["types"][0] if s["types"] else {"name": "-", "hit": 0, "share": 0, "side": "-", "phase": "-"}
    side_txt = "、".join(f'{x["name"]} {x["share"]}%' for x in s["sides"][:4]) or "-"

    dim_analysis = {}
    for k in DIM_ORDER:
        d = s["dimensions"][k]
        if d.get("mode") == "share":
            dim_analysis[k] = _share_fallback(d)
            continue
        gs = d["groups"]
        worst = max(gs, key=lambda g: (g["rate"], g["hits"])) if gs else None
        dim_analysis[k] = {
            "overview": (f'{d["title"]}共覆盖 {len(gs)} 个对象, '
                         + "；".join(f'{g["name"]} badcase 率 {g["rate"]}%（{g["bad_traj"]}/{g["traj"]}）'
                                    for g in gs[:5])
                         + (f'。其中 {worst["name"]} 的失败率最高, 高频错误类型为 {worst["top_type"]}, '
                            f'主要发生在 {worst["top_phase"]} 环节。' if worst else "。")),
            "groups": [{"name": g["name"], "text": _group_text(g, k),
                        "suggestion": (f'针对 {g["name"]} 的 {g["top_type"]} 等高频类型补充定向样本与回归用例, '
                                       f'并对 {g["top_side"]}侧归因项安排人工复核后纳入优化依据。'
                                       if g["hits"] else f'扩大 {g["name"]} 的样本量后再评估其薄弱环节。')}
                       for g in gs],
            "insight": (f'各对象间的差异主要体现在 badcase 率与单条轨迹命中密度上, '
                        f'当前样本量为 {ov["records"]} 条, 横向结论仅反映本批相对差异。'),
        }

    return {
        "overall": {
            "summary": (f'本轮共分析 {ov["records"]} 条执行轨迹（覆盖 {ov["tasks"]} 个任务、'
                        f'{len(ov["benchmarks"])} 个 benchmark、{len(ov["scenarios"])} 类任务场景）, '
                        f'其中 {ov["bad_records"]} 条存在至少一类可归因失误, 失败轨迹占比 {ov["bad_rate"]}%; '
                        f'累计命中 {ov["total_hits"]} 条错误记录, 分布于 {ov["error_types"]} 类错误类型, '
                        f'平均每条失败轨迹命中 {ov["hits_per_bad_rec"]} 类。按归因域看占比依次为 {side_txt}。'
                        f'诊断结果平均置信度 {q["avg_conf"]}, {q["evidence_rate"]}% 的命中附带可回溯步骤级证据。'),
            "highlights": [
                {"title": f'{top["name"]} 为首要短板',
                 "text": f'该类错误命中 {top.get("hit", 0)} 条, 占全部命中的 {top.get("share", 0)}%, '
                         f'归因域为{top.get("side", "-")}, 主要发生在{top.get("phase", "-")}环节。'},
                {"title": "失误集中于少数环节",
                 "text": "、".join(f'{p["name"]} {p["share"]}%'
                                  for p in sorted(s["phases"], key=lambda x: -x["hit"])[:3])
                         + ", 其余环节分布相对分散。"},
                {"title": "证据完备性",
                 "text": f'命中记录中 {q["evidence_rate"]}% 具备步骤级证据, {q["missing_evidence"]} 条标注证据缺失, '
                         f'高置信（≥0.8）占比 {q["high_conf_rate"]}%; 另有 {q["analyzer_errors"]} 条分析器异常被排除。'},
            ],
        },
        "scope_note": ("统计以单条轨迹的单类错误判定为最小单位, 同一轨迹可命中多类错误; "
                       "命中率 = 命中数 / 该类错误的适用样本数; 归因域取自 fault_side, 区分模型、Harness、"
                       "环境与评测四类责任方; 任务场景由同类 benchmark 聚合而成; 置信度为自动归因的判定强度, "
                       "低置信与证据缺失项需人工复核后方可作为结论使用; 分析器异常记录不计入任何口径。"),
        "dimension_analysis": dim_analysis,
        "comparison": [
            {"title": "模型与 Harness 差异",
             "text": ("模型侧：" + "；".join(f'{g["name"]} 失败率 {g["rate"]}%'
                                          for g in s["dimensions"]["model"]["groups"][:4])
                      + "。Harness 侧(按错误构成)：" + "；".join(
                          f'{g["name"]} 以 {g["types"][0]["name"]} 为主({g["types"][0]["share"]}%)'
                          for g in s["dimensions"]["harness"]["groups"][:4] if g["types"]) + "。")},
            {"title": "任务场景差异",
             "text": "；".join(f'{g["name"]} 失败率 {g["rate"]}%（{g["bad_traj"]}/{g["traj"]}）, '
                             f'高频类型 {g["top_type"]}' for g in s["dimensions"]["scenario"]["groups"][:5]) + "。"},
        ],
        "conclusion": {
            "text": (f'本轮诊断覆盖 {ov["records"]} 条轨迹、{ov["error_types"]} 类已命中错误类型, '
                     f'整体失败率 {ov["bad_rate"]}%。失误主要集中于少数高频类型与关键环节, '
                     f'需按归因域分别推进模型能力补齐、执行框架修复与评测口径校准, '
                     f'并将高价值失败案例沉淀为回归集, 在下一轮迭代中验证收敛情况。'),
            "actions": [
                {"item": "补齐高频失误短板", "focus": f'围绕 {top["name"]} 等高频类型补充训练与回归样本',
                 "priority": "高", "owner": f'{top.get("side", "模型")}侧'},
                {"item": "修复框架侧缺陷", "focus": "对 Harness 归因项逐条复现并给出修复与影响面评估",
                 "priority": "高", "owner": "Harness侧"},
                {"item": "校准评测口径", "focus": "对评测归因项复核判分规则, 避免正确结果被误判",
                 "priority": "中", "owner": "评测侧"},
                {"item": "提升证据完备性", "focus": f'补齐 {q["missing_evidence"]} 条证据缺失记录的步骤级证据',
                 "priority": "中", "owner": "数据侧"},
            ],
        },
        "limitations": [
            "自动归因的置信度不等同于人工结论, 低置信判定需复核后使用。",
            "同一轨迹可命中多类错误, 占比为命中记录口径而非轨迹口径, 不可直接相加为失败率。",
            "样本在模型、Harness 与场景上的分布未必均衡, 横向对比仅反映当前样本的相对差异。",
        ],
    }


def normalize_draft(draft: dict, s: dict) -> dict:
    """补齐缺失字段, 保证两端渲染都不崩; 三维度的每个对象必须有文字。"""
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
    """产出叙述文字。优先级: --from-draft > 指纹命中的缓存 > LLM > 离线模板。
    缓存使得网页端与 PDF 端(或多次运行)只真正调用一次 LLM。"""
    fp = fingerprint(stats)
    draft, src = None, ""

    if from_draft:
        with open(from_draft, encoding="utf-8") as f:
            draft, src = json.load(f), f"文稿文件 {from_draft}"
    elif cache_path and os.path.isfile(cache_path) and not force:
        try:
            with open(cache_path, encoding="utf-8") as f:
                cached = json.load(f)
            if (cached.get("_meta") or {}).get("fingerprint") == fp:
                draft, src = cached, f"缓存文稿 {os.path.basename(cache_path)}(指纹一致)"
            else:
                print("[info] 缓存文稿指纹不一致(统计已变化), 将重新生成")
        except Exception as ex:
            print(f"[warn] 缓存文稿读取失败, 忽略: {ex}")

    if draft is None:
        if not use_llm:
            draft, src = fallback_draft(stats), "离线模板 (--no-llm)"
        else:
            cfg = {**DEFAULT_LLM, **(llm_cfg or {})}
            try:
                draft, src = parse_json_loose(call_llm(build_messages(stats), cfg)), f'LLM {cfg["model"]}'
            except Exception as ex:
                print(f"[warn] LLM 不可用, 回退模板文字: {ex}")
                draft, src = fallback_draft(stats), "离线模板(LLM 失败回退)"

    draft = normalize_draft(draft, stats)
    draft["_meta"] = {"fingerprint": fp, "source": src, "generated_at": stats["generated_at"]}
    print(f"[ok] 报告文字来源: {src}")

    if cache_path:
        os.makedirs(os.path.dirname(os.path.abspath(cache_path)) or ".", exist_ok=True)
        with open(cache_path, "w", encoding="utf-8") as f:
            json.dump(draft, f, ensure_ascii=False, indent=2)
        print(f"[ok] 文稿已落盘: {cache_path} (人工修改后用 --from-draft 重渲染, 不再花 token)")
    return draft


def load_all(data_paths, *, use_llm=True, from_draft=None, cache_path=None,
             llm_cfg=None, force_llm=False, base: Path | None = None):
    """一站式: records + stats + draft, 网页端与 PDF 端都走这个入口。"""
    records = read_records(data_paths, base=base)
    stats = build_stats(records)
    print(f'[ok] 统计完成: {stats["overview"]["records"]} 条轨迹 / '
          f'{stats["overview"]["total_hits"]} 条命中 / {stats["overview"]["error_types"]} 类错误 / '
          f'模型 {len(stats["dimensions"]["model"]["groups"])} · '
          f'Harness {len(stats["dimensions"]["harness"]["groups"])} · '
          f'场景 {len(stats["dimensions"]["scenario"]["groups"])}')
    draft = build_draft(stats, use_llm=use_llm, from_draft=from_draft,
                        cache_path=cache_path, llm_cfg=llm_cfg, force=force_llm)
    return records, stats, draft
