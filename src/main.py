#!/usr/bin/env python3
from __future__ import annotations

import os
import argparse
import asyncio
import json
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean
from typing import Any, Iterable, Mapping
import random
from tqdm.auto import tqdm
from tqdm.asyncio import tqdm_asyncio
from dotenv import load_dotenv

load_dotenv(Path(__file__).resolve().parent.parent / ".env")


from analyzers.base import AnalyzerResult, BaseAnalyzer
from analyzers.registry import discover, get_analyzers, import_plugins, registered_names
from router import AnalyzerRouter, SemanticRouter, RoutingPlan, TrajectoryFeatures

from pipeline import load_previous_rows, load_items, run, build_summary, build_routing_summary, markdown, routing_markdown, item_key, read_json_records, _call_analyzer


class GoldRouter:
    """Run exactly the analyzers that have a gold label for this attempt."""
    def __init__(self, cells: dict[tuple[str, str], set[str]]):
        self.cells = cells

    def plan(self, item, analyzers):
        want = self.cells.get(item_key(item), set())
        dec = [{"analyzer": a.analyzer_name, "selected": a.analyzer_name in want,
                "score": float(a.analyzer_name in want), "source": "gold", "matched": [],
                "reason": "in gold set" if a.analyzer_name in want else "not in gold set"}
               for a in analyzers]
        return RoutingPlan(features=TrajectoryFeatures(),
                           selected=[a for a in analyzers if a.analyzer_name in want],
                           decisions=dec)


def load_gold_items(inputs: list[Path], keys: set[tuple[str, str]]) -> list[dict[str, Any]]:
    """Load only the gold attempts. Handles cfg::task_id from multi-config gold."""
    want: dict[str, set[str]] = defaultdict(set)
    for tid, _ in keys:
        cfg, sep, bare = tid.partition("::")
        want[cfg if sep else ""].add(bare if sep else cfg)

    items: list[dict[str, Any]] = []
    for p in inputs:
        if "" in want:                                   # single-config gold: no prefix
            items += load_items([p])
            continue
        dirs = ([p] if p.name == "details" else [p / "details"] if (p / "details").is_dir()
                else sorted(p.glob("*/details")))
        for d in dirs:
            cfg = d.parent.name
            files = sorted({f for b in want.get(cfg, ())
                            for f in [*d.glob(f"{b}_*.json*"), *d.glob(f"{b}.json*")]})
            for it in load_items(files):
                it["task_id"] = f"{cfg}::{it.get('task_id')}"
                items.append(it)
    # out = [it for it in items if item_key(it) in keys]
    # print(f"[gold] matched {len({item_key(i) for i in out})}/{len(keys)} attempts")
    uniq: dict[tuple[str, str], dict[str, Any]] = {}
    for it in items:
        if item_key(it) in keys:
            uniq.setdefault(item_key(it), it)          # 保留第一次出现的（文件已排序，结果稳定）
    out = list(uniq.values())
    dup = sum(item_key(it) in keys for it in items) - len(out)
    print(f"[gold] matched {len(out)}/{len(keys)} attempts"
          + (f" (dropped {dup} duplicate items)" if dup else ""))
    return out


async def main() -> None:
    p = argparse.ArgumentParser(description="Plugin-based trajectory analyzer")
    p.add_argument("input", nargs="*", type=Path, help="JSON/JSONL file or directory")
    p.add_argument("--analyzer", nargs="+", default=None,
                   help="registered Analyzer name to run; repeatable. Default: all registered Analyzers")
    p.add_argument("--plugin", action="append", default=[],
                   help="extra Python module to import before reading the registry; repeatable")
    p.add_argument("--output-dir", type=Path, default=Path("analysis_output"))
    p.add_argument("--model", default=None)
    p.add_argument(
        "--sample",
        type=int,
        default=50,
        help="sample at most N attempts per category; default: 50; 0 means all",
    )
    p.add_argument("--seed", type=int, default=42, help="抽样随机种子")

    p.add_argument("--max-concurrent", type=int, default=16,
                   help="max concurrent analyzer calls in flight (<=0 for unlimited)")
    p.add_argument("--list-analyzers", action="store_true", help="print registered Analyzer names and exit")
    p.add_argument("--no-route", action="store_true", help="run every registered Analyzer (disable routing)")
    p.add_argument("--route-threshold", type=float, default=0.5, help="minimum relevance score to run an Analyzer")
    p.add_argument("--max-analyzers", type=int, default=None, help="keep only the top-N routed Analyzers per item")
    # --- resume / rerun ---
    p.add_argument("--resume-from", type=Path, default=None,
                   help="previous analysis_results.json; reuse successful results and only rerun failed ones "
                        "(results with details.analyzer_error) or missing ones")
    p.add_argument("--resume", action="store_true",
                   help="shortcut for --resume-from <output-dir>/analysis_results.json")
    p.add_argument("--retries", type=int, default=0,
                   help="retry an analyzer this many times on exception (API timeout etc.)")
    p.add_argument("--retry-delay", type=float, default=2.0,
                   help="base seconds for exponential backoff between retries")
    p.add_argument("--gold", type=Path, default=None,
                   help="gold.jsonl：只重跑其中 (attempt, analyzer) 格子，忽略 --sample 与路由")
    p.add_argument(
        "-y", "--yes",
        action="store_true",
        help="skip confirmation; suitable for skills and automation",
    )
    args = p.parse_args()

    discover("analyzers")
    import_plugins(args.plugin)

    if args.list_analyzers:
        for name in registered_names():
            print(name)
        return
    if not args.input:
        p.error("input is required unless --list-analyzers is set")
    if args.sample < 0:
        p.error("--sample must be >= 0")
    if args.retries < 0:
        p.error("--retries must be >= 0")

    # 原实现只把 --model 写入报告，没有切换实际调用模型。
    if args.model:
        os.environ["LLM_MODEL"] = args.model

    analyzers = get_analyzers(args.analyzer)
    overlay = {a.analyzer_name: a.prompt_version for a in analyzers
               if getattr(a, "module_prompt_version", a.prompt_version) != a.prompt_version}
    if overlay:
        print(f"[versions] overlay active: {overlay}")
    router = None if args.no_route else AnalyzerRouter(
        threshold=args.route_threshold, max_analyzers=args.max_analyzers
    )
    gold_cells: dict[tuple[str, str], set[str]] = defaultdict(set)
    if args.gold:
        only = set(args.analyzer) if args.analyzer else None
        for g in read_json_records(args.gold):
            if g.get("gold") is None or (only and g["error_id"] not in only):
                continue
            gold_cells[(str(g["task_id"]), str(g["attempt_id"]))].add(g["error_id"])
        if not gold_cells:
            raise SystemExit(f"gold 中没有 {sorted(only) if only else ''} 的已定标格子")
        names = set().union(*gold_cells.values())
        if only and only - names:
            print(f"[gold] 以下 analyzer 在 gold 中无标注，已忽略: {sorted(only - names)}")
        analyzers = [a for a in analyzers if a.analyzer_name in names]
        router = GoldRouter(gold_cells)
        print(f"[gold] {sum(map(len, gold_cells.values()))} cells, "
              f"{len(gold_cells)} attempts, {len(analyzers)} analyzers")

    resume_path = args.resume_from
    if resume_path is None and args.resume:
        resume_path = args.output_dir / "analysis_results.json"
    previous = load_previous_rows(resume_path)

    if args.gold:
        items = load_gold_items(args.input, set(gold_cells))
    else:
        items = load_items(args.input)
        if args.sample:
            random.seed(args.seed)
            buckets: dict[str, list[dict[str, Any]]] = defaultdict(list)
            for it in items:
                buckets[str(it.get("category", "__uncategorized__"))].append(it)
            items = [x for b in buckets.values() for x in random.sample(b, min(args.sample, len(b)))]
    print(f"Total number of samples: {len(items)}")
    if not items:
        p.error("no trajectories loaded")
    if not args.yes:
        while True:
            try:
                answer = input("Do you want to proceed? (y/n): ").strip().lower()
            except EOFError:
                p.error("non-interactive execution requires --yes")
            if answer in ("y", "n"):
                break
        if answer == "n":
            return

    rows, stats = await run(
        items,
        analyzers,
        max_concurrent=args.max_concurrent,
        router=router,
        previous=previous,
        retries=args.retries,
        retry_delay=args.retry_delay,
    )
    summary = build_summary(rows, analyzers)
    summary["routing"] = build_routing_summary(rows, analyzers)
    summary["rerun"] = stats
    summary["spec_versions"] = {a.analyzer_name: a.prompt_version
                                for a in analyzers if a.prompt_version != "current"}

    args.output_dir.mkdir(parents=True, exist_ok=True)
    (args.output_dir / "analysis_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2))
    (args.output_dir / "analysis_summary.md").write_text(
        markdown(summary, args.model) + routing_markdown(summary["routing"])
    )
    compact_rows = [
        {
            "task_id": r["item"].get("task_id"),
            "attempt_id": r["item"].get("attempt_id"),
            "category": r["item"].get("category"),
            "routing": r.get("routing"),
            "analysis_result": r["analysis_result"],
        }
        for r in rows
    ]
    (args.output_dir / "analysis_results.json").write_text(json.dumps(compact_rows, ensure_ascii=False, indent=2))
    if args.gold:
        res = {item_key(r["item"]): r["analysis_result"] for r in rows}
        out = []
        for g in read_json_records(args.gold):
            if g.get("gold") is None:
                continue
            r = (res.get((str(g["task_id"]), str(g["attempt_id"]))) or {}).get(g["error_id"]) or {}
            d = r.get("details") or {}
            steps = d.get("evidence_steps") or []
            cand = g.get("cand_step_id")
            out.append({
                **g,
                "pred_detected": d.get("detected"),
                "pred_applicability": d.get("applicability"),
                "pred_confidence": d.get("confidence"),
                "pred_evidence_steps": steps,
                "pred_reason": d.get("reason"),
                "pred_error": d.get("analyzer_error"),
                "cand_hit": None if cand is None else str(cand) in {str(s) for s in steps},
            })
        (args.output_dir / "gold_rerun.jsonl").write_text(
            "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in out))
        print(f"[gold] {len(out)} rows -> {args.output_dir}/gold_rerun.jsonl")
    print(
        f"items={len(items)}, analyzers={len(analyzers)} -> {args.output_dir} | "
        f"reused={stats.get('reused', 0)}, recomputed={stats.get('recomputed', 0)}, "
        f"still_failed={stats.get('still_failed', 0)}"
    )


def cli() -> None:
    """Synchronous entry point for console scripts."""
    asyncio.run(main())


if __name__ == "__main__":
    cli()