#!/usr/bin/env python3
from __future__ import annotations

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
from router import AnalyzerRouter


def percentile(values: list[float], q: float) -> float:
    xs = sorted(float(x) for x in values)
    if len(xs) == 1:
        return xs[0]
    pos = (len(xs) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    frac = pos - lo
    return xs[lo] * (1 - frac) + xs[hi] * frac


def read_json_records(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".jsonl":
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    data = json.loads(path.read_text())
    return data if isinstance(data, list) else [data]


def expand_attempts(record: Mapping[str, Any]) -> Iterable[dict[str, Any]]:
    """Normalize task-level input to one item per attempt."""
    attempts = record.get("attempts")
    if not isinstance(attempts, Mapping):
        yield dict(record)
        return
    task_meta = {k: v for k, v in record.items() if k != "attempts"}
    for attempt_id, attempt in attempts.items():
        item = dict(task_meta)
        if isinstance(attempt, Mapping):
            item.update(attempt)
        item["attempt_id"] = str(attempt_id)
        item["task_correct"] = record.get("correct")
        item["category"] = record.get("category", item.get("category", "__uncategorized__"))
        yield item


def _list_files(input_paths: Iterable[Path]) -> list[Path]:
    files: list[Path] = []
    for p in input_paths:
        files.extend(sorted(p.rglob("*.json*")) if p.is_dir() else [p])
    return [f for f in files
            if not f.name.startswith("_error_") and not f.name.endswith(".source.json")]


def _load_file(f: Path) -> list[dict[str, Any]]:
    run = _run_of(f)                          # deepsearchqa+naive_search_agent+gpt-4o
    out = []
    for record in read_json_records(f):
        for item in expand_attempts(record):
            item["source_file"] = str(f)
            item["run"] = run
            item["benchmark"] = run.split("+")[0]
            out.append(item)
    return out


def load_items(input_paths: Iterable[Path]) -> list[dict[str, Any]]:
    return [it for f in _list_files(input_paths) for it in _load_file(f)]

def _run_of(f: Path) -> str:
    """向上找第一个名字里带 '+' 的目录，作为 run 名。"""
    for p in f.parents:
        if "+" in p.name:
            return p.name
    return f.parent.name
def _cat_of(f: Path) -> str:
    """{task_id}_{category}[__hash].json -> category"""
    return f.stem.split("__")[0].rsplit("_", 1)[-1]

def load_sampled_items(input_paths: Iterable[Path], n: int | None,
                       seed: int = 42) -> list[dict[str, Any]]:
    """只按文件路径抽样，选中的文件才解析。
    第一层按 benchmark 轮转，第二层按 (run, category) 轮转。"""
    if not n:
        return load_items(input_paths)
    rng = random.Random(seed)
    tree: dict[str, dict[tuple, list[Path]]] = defaultdict(lambda: defaultdict(list))
    for f in _list_files(input_paths):
        run = _run_of(f)
        cat=_cat_of(f)
        tree[run.split("+")[0]][(run, cat)].append(f)

    def drain(buckets):
        keys = sorted(buckets)
        for k in keys:
            rng.shuffle(buckets[k])
        while any(buckets[k] for k in keys):
            for k in keys:
                if buckets[k]:
                    yield buckets[k].pop()

    gens = {b: drain(v) for b, v in sorted(tree.items())}
    items: list[dict[str, Any]] = []
    while gens and len(items) < n:
        for b in list(gens):
            if len(items) >= n:
                break
            f = next(gens[b], None)
            if f is None:
                del gens[b]
                continue
            try:
                got = _load_file(f); print(f.name, len(got)); items.extend(got)
                # items.extend(_load_file(f))
            except Exception as exc:             # noqa: BLE001
                print(f"[warn] skip {f}: {exc}")
    return items[:n]


def item_uid(item: Mapping[str, Any]) -> str:
    """不同 agent/model 配置下 task_id 会重复，用 run 区分。"""
    return f"{item.get('run')}/{item.get('task_id')}"


def result_dict(result: AnalyzerResult | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(result, AnalyzerResult):
        return result.to_dict()
    return dict(result)


# --------------------------------------------------------------------------- #
# resume / rerun-failed support
# --------------------------------------------------------------------------- #

def item_key(record: Mapping[str, Any]) -> tuple[str, str]:
    """Stable identity for an attempt, used to match previous results."""
    return (str(record.get("task_id")), str(record.get("attempt_id")))

ROUTER_SKIPPED = "router_skipped"
def make_skipped_result(reason: str | None = None) -> dict[str, Any]:
    """Placeholder: analyzer was never executed, so it has no verdict."""
    return {
        "is_badcase": None,
        "score": None,
        "details": {ROUTER_SKIPPED: reason or "not selected by router"},
    }
def is_skipped_result(result: Any) -> bool:
    if not isinstance(result, Mapping):
        return False
    details = result.get("details")
    return isinstance(details, Mapping) and ROUTER_SKIPPED in details
def needs_rerun(result: Any) -> bool:
    """Recompute if it errored out, or if it was only a routing placeholder."""
    return is_failed_result(result) or is_skipped_result(result)

def is_failed_result(result: Any) -> bool:
    """True when a previously stored analyzer result must be recomputed.

    Covers:
      - missing / non-dict payloads
      - results carrying details.analyzer_error (API timeout, connection error, ...)
    """
    if not isinstance(result, Mapping):
        return True
    details = result.get("details")
    if isinstance(details, Mapping) and details.get("analyzer_error"):
        return True
    return False


def load_previous_rows(path: Path | None) -> dict[tuple[str, str], dict[str, Any]]:
    """Index a previous analysis_results.json by (task_id, attempt_id)."""
    if path is None:
        return {}
    if not path.exists():
        print(f"[resume] {path} not found -> running all analyzers from scratch")
        return {}
    out: dict[tuple[str, str], dict[str, Any]] = {}
    for rec in read_json_records(path):
        if isinstance(rec, Mapping):
            out[item_key(rec)] = dict(rec)
    n_err = sum(
        1
        for r in out.values()
        for res in (r.get("analysis_result") or {}).values()
        if is_failed_result(res)
    )
    print(f"[resume] loaded {len(out)} previous rows ({n_err} failed analyzer results to redo)")
    return out


async def _call_analyzer(
    analyzer: BaseAnalyzer,
    item: dict[str, Any],
    *,
    retries: int = 0,
    retry_delay: float = 2.0,
) -> dict[str, Any]:
    """Run one analyzer on one item, retrying transient failures."""
    last_exc: Exception | None = None
    for attempt in range(retries + 1):
        try:
            result = await analyzer.analyze(item)
            return result_dict(result)
        except Exception as e:  # analyzer failures should not kill a whole batch
            last_exc = e
            if attempt < retries:
                await asyncio.sleep(retry_delay * (2 ** attempt))
    return {
        "is_badcase": True,
        "score": 0.0,
        "details": {"analyzer_error": f"{type(last_exc).__name__}: {last_exc}"},
    }


async def run(
    items: list[dict[str, Any]],
    analyzers: list[BaseAnalyzer],
    max_concurrent: int,
    router: AnalyzerRouter | None = None,
    previous: Mapping[tuple[str, str], Mapping[str, Any]] | None = None,
    retries: int = 0,
    retry_delay: float = 2.0,
) -> tuple[list[dict[str, Any]], dict[str, int]]:
    """Analyze all (item, analyzer) pairs with at most `max_concurrent` in flight.

    When `router` is given, each item only runs the analyzers the router selects.
    When `previous` is given, analyzer results that already succeeded are reused
    verbatim and only failed / missing ones are recomputed.
    """
    sem = asyncio.Semaphore(max_concurrent) if max_concurrent > 0 else None
    stats = Counter()

    async def guarded(analyzer: BaseAnalyzer, item: dict[str, Any]) -> dict[str, Any]:
        if sem is None:
            return await _call_analyzer(analyzer, item, retries=retries, retry_delay=retry_delay)
        async with sem:
            return await _call_analyzer(analyzer, item, retries=retries, retry_delay=retry_delay)

    plans = [None if router is None else router.plan(item, analyzers) for item in items]

    by_name = {a.analyzer_name: a for a in analyzers}
    with tqdm(total=len(items), desc="analyzing", unit="item") as pbar:
        async def run_item(item: dict[str, Any], plan) -> tuple[dict[str, Any], Any]:
            selected = analyzers if plan is None else plan.selected
            prev_row = (previous or {}).get(item_key(item)) or {}
            prev_results = prev_row.get("analysis_result") or {}

            # keep everything that succeeded last time
            kept = {
                n: r for n, r in prev_results.items()
                if not needs_rerun(r) and not (n in by_name and is_stale(r, by_name[n]))
            }
            stats["stale"] += sum(
                1 for n, r in prev_results.items() if n in by_name and is_stale(r, by_name[n])
            )
            pending = [a for a in selected if a.analyzer_name not in kept]

            stats["reused"] += len(kept)
            stats["recomputed"] += len(pending)
            if not pending:
                stats["items_skipped"] += 1

            try:
                results = await asyncio.gather(*(guarded(a, item) for a in pending))
                fresh = {a.analyzer_name: r for a, r in zip(pending, results)}
                stats["still_failed"] += sum(is_failed_result(r) for r in fresh.values())

                merged: dict[str, Any] = {}
                for a in selected:  # preserve analyzer order
                    name = a.analyzer_name
                    if name in fresh:
                        merged[name] = fresh[name]
                    elif name in kept:
                        merged[name] = kept[name]
                for name, r in kept.items():  # analyzers dropped by routing this run
                    merged.setdefault(name, r)
                # explicit placeholders so every row has the same key set
                reasons = {d["analyzer"]: d["reason"] for d in plan.decisions} if plan else {}
                for a in analyzers:
                    merged.setdefault(a.analyzer_name, make_skipped_result(reasons.get(a.analyzer_name)))
                return merged, prev_row.get("routing")
            finally:
                pbar.update(1)

        analyses = await asyncio.gather(*(run_item(i, p) for i, p in zip(items, plans)))

    rows: list[dict[str, Any]] = []
    for item, plan, (analysis, prev_routing) in zip(items, plans, analyses):
        row: dict[str, Any] = {"item": item, "analysis_result": analysis}
        routing = plan.to_dict() if plan is not None else prev_routing
        if routing is not None:
            row["routing"] = routing
        rows.append(row)
    return rows, dict(stats)


def roundv(v: Any, n: int = 4) -> Any:
    return round(v, n) if isinstance(v, float) else v


def summary_row(category: str, analyzer: str, results: list[dict[str, Any]], *, overall_score=None):
    skipped = sum(is_skipped_result(r) for r in results)
    ran = [r for r in results if not is_skipped_result(r)]
    bad = sum(r.get("is_badcase") is True for r in ran)
    scores = [float(r["score"]) for r in ran if isinstance(r.get("score"), (int, float))]
    avg_score = mean(scores) if scores else overall_score
    return {
        "category": category,
        "analyzer": analyzer,
        "total": len(ran),
        "skipped": skipped,
        "coverage": roundv(len(ran) / (len(ran) + skipped)) if (ran or skipped) else None,
        "badcase_count": bad,
        "badcase_ratio": roundv(bad / len(ran) if ran else 0.0),
        "avg_score": roundv(avg_score) if avg_score is not None else None,
    }


def item_quality_score(item: Mapping[str, Any]) -> float | None:
    v = item.get("task_correct", item.get("correct"))
    if isinstance(v, bool):
        return float(v)
    if isinstance(v, (int, float)):
        return float(v)
    return None


def numeric_stats(values: list[float]) -> dict[str, Any]:
    return {
        "count": len(values),
        "min": roundv(min(values), 2),
        "mean": roundv(mean(values), 2),
        "p50": roundv(percentile(values, .50), 2),
        "p90": roundv(percentile(values, .90), 2),
        "p95": roundv(percentile(values, .95), 2),
        "max": roundv(max(values), 2),
    }


def aggregate_details(results: list[dict[str, Any]]) -> dict[str, Any]:
    numeric: dict[str, list[float]] = defaultdict(list)
    categorical_lists: dict[str, Counter] = defaultdict(Counter)
    for r in results:
        if is_skipped_result(r):
            continue
        for k, v in (r.get("details") or {}).items():
            if isinstance(v, bool):
                continue
            if isinstance(v, (int, float)) and v is not None:
                numeric[k].append(float(v))
            elif isinstance(v, list):
                vals = [x for x in v if isinstance(x, (str, int, float, bool))]
                categorical_lists[k].update(map(str, vals))
    out: dict[str, Any] = {k: numeric_stats(v) for k, v in numeric.items() if v}
    for k, counts in categorical_lists.items():
        total = sum(counts.values())
        out[k] = {"total": total, "distribution": dict(counts.most_common())}
    return out


def build_summary(rows: list[dict[str, Any]], analyzers: list[BaseAnalyzer]) -> dict[str, Any]:
    categories = sorted({str(r["item"].get("category", "__uncategorized__")) for r in rows})
    analyzer_names = [a.analyzer_name for a in analyzers]

    by_cat_analyzer: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        cat = str(row["item"].get("category", "__uncategorized__"))
        for name, result in row["analysis_result"].items():
            by_cat_analyzer[(cat, name)].append(result)
            by_cat_analyzer[("__overall__", name)].append(result)

    per_category_per_analyzer = [
        summary_row(cat, name, by_cat_analyzer[(cat, name)])
        for cat in categories for name in analyzer_names
    ]
    overall_per_analyzer = [
        {**summary_row("__overall__", name, by_cat_analyzer[("__overall__", name)]), "items": []}
        for name in analyzer_names
    ]

    per_category_overall = []
    for cat in categories:
        cat_rows = [r for r in rows if str(r["item"].get("category", "__uncategorized__")) == cat]
        scores = [s for r in cat_rows if (s := item_quality_score(r["item"])) is not None]
        dummy = [{} for _ in cat_rows]
        per_category_overall.append(summary_row(cat, "__overall__", dummy, overall_score=mean(scores) if scores else None))

    scores = [s for r in rows if (s := item_quality_score(r["item"])) is not None]
    # overall = [summary_row("__overall__", "__overall__", [{} for _ in rows], overall_score=mean(scores) if scores else None)]
    overall = []

    distributions: dict[str, dict[str, Any]] = {}
    for name in analyzer_names:
        distributions[name] = {"__overall__": aggregate_details(by_cat_analyzer[("__overall__", name)])}
        for cat in categories:
            distributions[name][cat] = aggregate_details(by_cat_analyzer[(cat, name)])

    # how many results are still broken after this run
    errors = [
        {"task_id": r["item"].get("task_id"), "attempt_id": r["item"].get("attempt_id"),
         "analyzer": name, "error": (res.get("details") or {}).get("analyzer_error")}
        for r in rows for name, res in r["analysis_result"].items() if is_failed_result(res)
    ]

    return {
        "per_category_per_analyzer": per_category_per_analyzer,
        "per_category_overall": per_category_overall,
        "overall_per_analyzer": overall_per_analyzer,
        "overall": overall,
        "distributions": distributions,
        "errors": errors,
    }


def fmt(v: Any) -> str:
    if v is None:
        return "-"
    if isinstance(v, float):
        return f"{v:.4f}"
    return str(v)


def markdown(summary: dict[str, Any], model: str | None = None) -> str:
    lines = ["# Analysis Summary", ""]
    if model:
        lines += [f"**Model:** `{model}`", ""]
    lines += ["## Overall", "", "| Analyzer | Total | Skipped | Coverage | Badcase | Badcase Ratio | Avg Score |",
              "|---|---:|---:|---:|---:|---:|---:|"]
    for r in summary["overall_per_analyzer"] + summary["overall"]:
        name = r["analyzer"]
        if name == "__overall__": name = "**__overall__**"
        lines.append(
            f"| {name} | {r['total']} | {r.get('skipped', 0)} | {fmt(r.get('coverage'))} | "
            f"{r['badcase_count']} | {fmt(r['badcase_ratio'])} | {fmt(r['avg_score'])} |"
        )

    cats = [r["category"] for r in summary["per_category_overall"]]
    for cat in cats:
        lines += ["", f"## Category: {cat}", "", "| Analyzer | Total | Skipped | Coverage | Badcase | Badcase Ratio | Avg Score |", "|---|---:|---:|---:|---:|"]
        rows = [r for r in summary["per_category_per_analyzer"] if r["category"] == cat]
        rows += [r for r in summary["per_category_overall"] if r["category"] == cat]
        for r in rows:
            name = r["analyzer"] if r["analyzer"] != "__overall__" else "**__overall__**"
            lines.append(f"| {name} | {r['total']} | {r.get('skipped', 0)} | {fmt(r.get('coverage'))} | {r['badcase_count']} | {fmt(r['badcase_ratio'])} | {fmt(r['avg_score'])} |")

    if summary.get("errors"):
        lines += ["", "---", "", f"## Failed analyzer results ({len(summary['errors'])})", "",
                  "| Task | Attempt | Analyzer | Error |", "|---|---|---|---|"]
        for e in summary["errors"]:
            lines.append(f"| {e['task_id']} | {e['attempt_id']} | {e['analyzer']} | {e['error']} |")

    lines += ["", "---", "", "## Distributions"]
    for analyzer, groups in summary["distributions"].items():
        lines += ["", f"### {analyzer}"]
        for group, metrics in groups.items():
            lines += ["", f"**{group}**"]
            numeric = [(k, v) for k, v in metrics.items() if isinstance(v, dict) and "count" in v]
            if numeric:
                lines += ["", "| Metric | count | min | mean | p50 | p90 | p95 | max |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
                for k, v in numeric:
                    lines.append("| {} | {} | {} | {} | {} | {} | {} | {} |".format(k, *[fmt(v[x]) for x in ("count","min","mean","p50","p90","p95","max")]))
            for k, v in metrics.items():
                if not (isinstance(v, dict) and "distribution" in v):
                    continue
                lines += ["", f"**{k}** (total: {v['total']})", "", "| Value | Count | Ratio |", "|---|---:|---:|"]
                for value, count in v["distribution"].items():
                    ratio = count / v["total"] if v["total"] else 0
                    lines.append(f"| {value} | {count} | {ratio:.4f} |")
    return "\n".join(lines) + "\n"


def build_routing_summary(rows: list[dict[str, Any]], analyzers: list[BaseAnalyzer]) -> dict[str, Any] | None:
    routed = [row for row in rows if row.get("routing")]
    if not routed:
        return None
    selected = Counter()
    skipped = Counter()
    reasons: dict[str, Counter] = defaultdict(Counter)
    flags = Counter()
    for row in routed:
        plan = row["routing"]
        flags.update(plan["features"]["flags"])
        for decision in plan["decisions"]:
            name = decision["analyzer"]
            if decision["selected"]:
                selected[name] += 1
            else:
                skipped[name] += 1
                reasons[name][decision["reason"]] += 1
    possible = len(routed) * len(analyzers)
    executed = sum(selected.values())
    return {
        "items": len(routed),
        "analyzers": len(analyzers),
        "possible_calls": possible,
        "executed_calls": executed,
        "skipped_calls": possible - executed,
        "saved_ratio": roundv((possible - executed) / possible if possible else 0.0),
        "feature_flag_hits": dict(flags.most_common()),
        "per_analyzer": [
            {
                "analyzer": a.analyzer_name,
                "selected": selected.get(a.analyzer_name, 0),
                "skipped": skipped.get(a.analyzer_name, 0),
                "top_skip_reason": (reasons[a.analyzer_name].most_common(1) or [(None, 0)])[0][0],
            }
            for a in analyzers
        ],
    }


def routing_markdown(routing: dict[str, Any] | None) -> str:
    if not routing:
        return ""
    lines = [
        "", "---", "", "## Routing", "",
        f"- items: {routing['items']}",
        f"- analyzer calls: {routing['executed_calls']} / {routing['possible_calls']} "
        f"(saved {fmt(routing['saved_ratio'])})",
        "", "| Analyzer | Selected | Skipped | Top skip reason |", "|---|---:|---:|---|",
    ]
    for row in routing["per_analyzer"]:
        lines.append(f"| {row['analyzer']} | {row['selected']} | {row['skipped']} | {row['top_skip_reason'] or '-'} |")
    return "\n".join(lines)

def is_stale(result: Any, analyzer: BaseAnalyzer) -> bool:
    """Stored result was produced by a different prompt version."""
    want = getattr(analyzer, "prompt_version", "current")
    if want == "current":
        return False
    have = (((result or {}).get("details") or {}).get("spec_version")
            or getattr(analyzer, "module_prompt_version", None))   # 无标签 = 模块 SPEC
    return have != want

CFG_SEP = "::"      # task_id 变成 "<config>::<原 task_id>"


def _read_one(path: Path) -> list[dict[str, Any]]:
    if path.suffix.lower() == ".jsonl":
        return [json.loads(l) for l in path.read_text().splitlines() if l.strip()]
    data = json.loads(path.read_text())
    return data if isinstance(data, list) else [data]

def _split_cfg(task_id: str) -> tuple[str, str]:
    cfg, sep, bare = str(task_id).partition(CFG_SEP)
    return (cfg, bare) if sep else ("", cfg)

def load_raw(paths: list[Path], wanted: set[tuple[str, str]]) -> dict[tuple[str, str], dict]:
    """Keep the merged item AND the untouched file record for each wanted attempt."""
    # only touch the files we actually need: <root>/<cfg>/details/{task_id}_{category}.json
    by_cfg: dict[str, set[str]] = defaultdict(set)
    for tid, _ in wanted:
        cfg, bare = _split_cfg(tid)
        by_cfg[cfg].add(bare)
    # 每个目录只扫一次（原来是每个 task_id 一次 glob）
    files: list[tuple[Path, str]] = []
    for p in paths:
        if p.is_file():
            files.append((p, ""))
            continue
        for cfg, tids in by_cfg.items():
            for d in ([p / cfg / "details", p / cfg] if cfg else [p]):
                if not d.is_dir():
                    continue
                for f in d.iterdir():
                    # 文件名是 {task_id}_{category}，两边都可能含下划线
                    parts = f.stem.split("_")
                    if tids & {f.stem, *("_".join(parts[:i]) for i in range(1, len(parts)))}:
                        files.append((f, cfg))
                break
    out: dict[tuple[str, str], dict] = {}
    for f, cfg in tqdm(files, desc="parse traces", unit="file"):
        if f.name.startswith("_error_"):
            continue
        try:
            records = _read_one(f)
        except Exception as exc:                       # noqa: BLE001
            print(f"[warn] skip {f}: {exc}")
            continue
        rel = str(f)
        for rec in records:
            attempts = rec.get("attempts") if isinstance(rec, Mapping) else None
            for item in expand_attempts(rec):
                if cfg:                                # match the prefixed results key
                    item["task_id"] = f"{cfg}{CFG_SEP}{item.get('task_id')}"
                k = (str(item.get("task_id")), str(item.get("attempt_id")))
                if k not in wanted:
                    continue
                att = None
                if isinstance(attempts, Mapping):
                    att = attempts.get(item.get("attempt_id"))
                    if att is None:                    # keys may be ints in the file
                        for ak, av in attempts.items():
                            if str(ak) == str(item.get("attempt_id")):
                                att = av
                                break
                # `rec` is shared across attempts: stored by reference, not copied
                out[k] = {"item": item, "rec": rec, "att": att, "file": rel,
                          "n_attempts": len(attempts) if isinstance(attempts, Mapping) else 0}
    return out
