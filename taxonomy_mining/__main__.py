"""TrajectoryAnalyzer-compatible batch CLI. prepare/report are always offline."""
from __future__ import annotations

import argparse
import asyncio
import json
from pathlib import Path
import sys

from .pipeline import expand_run, prepare_run, render_report, review_run, validate_run
from .runtime import LiveRuntime, RuntimeConfig
from .storage import run_lock


def add_model_args(parser):
    parser.add_argument("--model", default="", help="Overrides LLM_MODEL")
    parser.add_argument("--base-url", help="Overrides LLM_API_BASE (Responses endpoint base)")
    parser.add_argument("--max-calls", type=int, default=100, help="Hard request budget for this invocation, including tool rounds")
    parser.add_argument("--max-tool-rounds", type=int, default=8)
    parser.add_argument("--max-output-tokens", type=int, default=8000)
    parser.add_argument("--max-input-chars", type=int, default=400000,
                        help="Hard character limit on each complete serialized request; oversized input fails without truncation")
    parser.add_argument("--timeout", type=float, default=60)
    parser.add_argument("--reasoning-effort")
    parser.add_argument("--force", action="store_true", help="Ignore valid cached stages (may repeat paid work)")


def parser():
    root = argparse.ArgumentParser(description="Mine error types from original trajectories and taxonomy definitions")
    sub = root.add_subparsers(dest="command", required=True)
    prepare = sub.add_parser("prepare", help="Offline: index original trajectories and freeze taxonomy",
        description="Supply original ACTF trajectories as JSON/JSONL files or recursive directories. "
                    "Every complete attempt becomes a mining case; existing TrajectoryAnalyzer analysis is not required.",
        epilog="Example: python -m taxonomy_mining prepare --trajectories data/trajectories "
               "--output-dir mining_run.")
    inputs = prepare.add_mutually_exclusive_group(required=True)
    inputs.add_argument("--data-root", type=Path, help="Read only <root>/trajectories; results and manifests are not inputs")
    inputs.add_argument("--trajectories", type=Path, nargs="+", metavar="PATH",
                        help="Original ACTF JSON/JSONL files or directories (recursive); task/attempt wrappers are supported")
    prepare.add_argument("--taxonomy", type=Path, help="An existing taxonomy snapshot")
    prepare.add_argument("--taxonomy-root", type=Path, help="ErrorSpec source directory (default: this checkout)")
    prepare.add_argument("--output-dir", type=Path, required=True, help="Mining output directory, separate from trajectory inputs")
    prepare.add_argument("--limit", type=int, help="Deterministic attempt limit, for an initial trial")
    review = sub.add_parser("review", help="Model calls: facts, taxonomy coverage, evidence reflection; resumable")
    review.add_argument("--run-dir", type=Path, required=True)
    review.add_argument("--concurrency", type=int, default=1)
    add_model_args(review)
    expand = sub.add_parser("expand", help="Model calls: synthesis and adversarial candidate review")
    expand.add_argument("--run-dir", type=Path, required=True)
    expand.add_argument("--max-rounds", type=int, default=2)
    expand.add_argument("--allow-partial", action="store_true", help="Explicitly synthesize successful cases despite failed reviews")
    add_model_args(expand)
    validate = sub.add_parser("validate", help="Model calls: evaluate frozen candidates on a separate prepared batch")
    validate.add_argument("--run-dir", type=Path, required=True)
    validate.add_argument("--validation-dir", type=Path, required=True)
    add_model_args(validate)
    report = sub.add_parser("report", help="Offline: export current reviews, proposed patch and Markdown")
    report.add_argument("--run-dir", type=Path, required=True)
    return root


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        run_dir = (args.output_dir if args.command == "prepare" else args.run_dir).resolve()
        with run_lock(run_dir):
            if args.command == "prepare":
                trajectories = [args.data_root / "trajectories"] if args.data_root else args.trajectories
                result = prepare_run(run_dir, trajectories,
                                     taxonomy_path=args.taxonomy, taxonomy_root=args.taxonomy_root, limit=args.limit)
                print(json.dumps(result, ensure_ascii=False, indent=2))
                return 0 if result["prepared_cases"] else 2
            if args.command == "report":
                print(render_report(run_dir))
                return 0
            runtime = LiveRuntime(RuntimeConfig(model=args.model, base_url=args.base_url,
                timeout=args.timeout, max_calls=args.max_calls, max_tool_rounds=args.max_tool_rounds,
                max_output_tokens=args.max_output_tokens, max_input_chars=args.max_input_chars,
                reasoning_effort=args.reasoning_effort))
            if args.command == "review":
                result = asyncio.run(review_run(run_dir, runtime, concurrency=args.concurrency, force=args.force))
                code = 2 if result["counts"].get("failed") else 0
                brief = {k: v for k, v in result.items() if k != "cases"}
                failures = [row for row in result["cases"] if row["status"] == "failed"]
                if failures:
                    brief["failures"] = failures[:5]
                    if len(failures) > 5:
                        brief["additional_failures"] = len(failures) - 5
            elif args.command == "expand":
                result = asyncio.run(expand_run(run_dir, runtime, max_rounds=args.max_rounds,
                                               allow_partial=args.allow_partial, force=args.force))
                code = 0 if result["stable"] else 2
                brief = {"status": result["status"], "proposals": len(result["proposals"]), "rounds": result["rounds"]}
            else:
                result = asyncio.run(validate_run(run_dir, args.validation_dir.resolve(), runtime, force=args.force))
                code = 2 if result["errors"] else 0
                brief = {"status": result["status"], "counts": result["counts"], "failed": len(result["errors"])}
            print(json.dumps({**brief, "requests_this_invocation": runtime.calls}, ensure_ascii=False, indent=2))
            return code
    except (OSError, ValueError, RuntimeError, KeyError) as exc:
        print(f"{type(exc).__name__}: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
