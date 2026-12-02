#!/usr/bin/env python3
"""Convert AgentDiagnose normalized JSON trajectories to AgentCompass ACTF_v1.0.

Python >= 3.10, standard library only. Examples:
  python agentdiagnose_to_agentcompass.py -i AgentDiagnose/examples/sample_trajectories -o actf
  python agentdiagnose_to_agentcompass.py -i trajectory_0000.json -o converted.json

Output is a bare trajectory, for an AgentCompass attempt's `trajectory` field,
NOT a full task result or run directory. Each output has a .source.json sidecar
containing the original input (including screenshots, reward, annotations).

AgentDiagnose observations precede actions. They become user_content; the next
consecutive action's observation becomes this step's post-action observation.
Missing final observations, timestamps, token counts, and status are not invented.
Python-style calls are parsed with ast, NEVER executed. Arguments are represented
as {args: [...], kwargs: {...}} because tool parameter schemas are unavailable.
These reconstructed calls are for analysis, not replay. Unparseable actions stay
in assistant content, with a warning in the sidecar and on stderr.

Verified against AgentCompass c30a5d9472c0ed9afefad7bdabbf096db4c0f92a
and AgentDiagnose 6ac7beddfb7a3b064d4ec537d6bd83fe928741e3.
"""

from __future__ import annotations

import argparse
import ast
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any


def text(value: Any) -> str:
    if value is None:
        return ""
    return value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)


def parse_calls(code: str, step_id: int) -> tuple[list[dict], str | None]:
    """All-or-nothing parsing: never silently discard part of an action."""
    if not code.strip():
        return [], None
    try:
        nodes = ast.parse(code, mode="exec").body
        if not nodes:
            raise ValueError("no function call")
        calls = []
        for n, node in enumerate(nodes, 1):
            if not isinstance(node, ast.Expr) or not isinstance(node.value, ast.Call):
                raise ValueError("expected a simple function call")
            call = node.value
            if not isinstance(call.func, ast.Name) or any(k.arg is None for k in call.keywords):
                raise ValueError("attribute calls and **kwargs are not supported")
            args = {
                "args": [ast.literal_eval(a) for a in call.args],
                "kwargs": {k.arg: ast.literal_eval(k.value) for k in call.keywords},
            }
            # Reject non-JSON Python values rather than silently changing them.
            encoded = json.dumps(args, ensure_ascii=False, allow_nan=False)
            if json.loads(encoded) != args:
                raise ValueError("arguments are not losslessly JSON serializable")
            calls.append({"id": f"ad_step_{step_id}_call_{n}", "type": "function",
                          "function": {"name": call.func.id, "arguments": args}})
        return calls, None
    except (SyntaxError, ValueError, TypeError, OverflowError, RecursionError) as exc:
        return [], f"step {step_id}: action kept as text; cannot parse calls ({exc})"


def consecutive(left: dict, right: dict) -> bool:
    a, b = left.get("nth_step"), right.get("nth_step")
    # Without source numbering, the input array defines the order.
    if a is None or b is None:
        return True
    return type(a) is int and type(b) is int and b == a + 1


def convert_trajectory(data: dict) -> tuple[dict, list[str]]:
    """Return (ACTF dictionary, conversion warnings), without mutating input."""
    if not isinstance(data, dict) or not isinstance(data.get("actions"), list):
        raise ValueError("expected an AgentDiagnose object with an 'actions' array")
    if not isinstance(data.get("objective"), str):
        raise ValueError("expected a string 'objective'")
    actions = data["actions"]
    if any(not isinstance(a, dict) for a in actions):
        raise ValueError("every item in 'actions' must be an object")
    steps, warnings = [], []
    for i, action in enumerate(actions):
        step_id = i + 1
        raw_action = text(action.get("action"))
        reasoning = text(action.get("reasoning"))
        calls, warning = parse_calls(raw_action, step_id)
        if warning:
            warnings.append(warning)
        context = []
        if i == 0:
            context.append("Objective:\n" + data["objective"])
            if data.get("task_website"):
                context.append("Task website: " + text(data["task_website"]))
        if action.get("url"):
            context.append("Current URL: " + text(action["url"]))
        before = text(action.get("observation"))
        if before:
            context.append("Observation before action:\n" + before)
        observation = []
        if i + 1 < len(actions):
            if consecutive(action, actions[i + 1]):
                after = text(actions[i + 1].get("observation"))
                if after:
                    observation = [after]
            else:
                warnings.append(f"step {step_id}: non-consecutive nth_step; post-action observation left empty")
        # Keep source output verbatim when supplied; otherwise retain raw action.
        content = text(action.get("output")) or raw_action
        steps.append({
            "step_id": step_id, "system_prompt": "", "user_content": "\n\n".join(context),
            "tools": [],
            "assistant_content": {"content": content, "reasoning_content": reasoning,
                                  "tool_calls": calls},
            "observation": observation,
            "metric": {"prompt_tokens_len": None, "completion_tokens_len": None,
                       "llm_infer_ms": None, "env_action_ms": None, "stop_reason": None},
            "started_at": None, "finished_at": None,
        })
    return {"schema_version": "ACTF_v1.0", "steps": steps,
            "started_at": None, "finished_at": None}, warnings


def atomic_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         suffix=".tmp", delete=False) as f:
            temporary = Path(f.name)
            json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)
            f.write("\n")
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("-i", "--input", required=True, type=Path, help="one JSON file or a directory")
    parser.add_argument("-o", "--output", required=True, type=Path, help="JSON file or output directory")
    parser.add_argument("--recursive", action="store_true", help="recursively scan an input directory")
    parser.add_argument("--overwrite", action="store_true", help="replace existing output files")
    args = parser.parse_args(argv)
    source, target = args.input.resolve(), args.output.resolve()
    if not source.exists():
        parser.error(f"input does not exist: {source}")
    if source.is_dir():
        if target == source or source in target.parents:
            parser.error("output directory must be outside input directory")
        files = sorted(source.rglob("*.json") if args.recursive else source.glob("*.json"))
        files = [p for p in files if not p.name.endswith(".source.json")]
        jobs = [(p, target / p.relative_to(source)) for p in files]
    else:
        jobs = [(source, target / source.name if target.is_dir() or target.suffix.lower() != ".json" else target)]
    if not jobs:
        parser.error("no JSON files found")
    # Preflight all output collisions before writing anything.
    protected = {p.resolve() for p, _ in jobs}
    destinations: set[Path] = set()
    for _, dst in jobs:
        for p in (dst, dst.with_suffix(".source.json")):
            resolved = p.resolve()
            if resolved in protected or resolved in destinations:
                parser.error(f"input/output path collision: {p}")
            destinations.add(resolved)
            if p.exists() and (not args.overwrite or not p.is_file()):
                parser.error(f"output already exists: {p}; use --overwrite to replace files")
    succeeded = failed = total_steps = 0
    for src, dst in jobs:
        try:
            data = json.loads(src.read_text(encoding="utf-8-sig"))
            result, warnings = convert_trajectory(data)
            sidecar = {"source_file": str(src), "target_schema": "ACTF_v1.0",
                       "notes": ["Timestamps and metrics are unknown (null).",
                                 "Tool calls are reconstructed, not replay-ready.",
                                 "Screenshots and unmapped metadata are retained in source.",
                                 "Post-action observations are inferred from the next consecutive record."],
                       "warnings": warnings, "source": data}
            atomic_json(dst.with_suffix(".source.json"), sidecar)
            atomic_json(dst, result)
            for warning in warnings:
                print(f"WARNING {src.name}: {warning}", file=sys.stderr)
            succeeded += 1
            total_steps += len(result["steps"])
            print(f"OK {src.name} -> {dst} ({len(result['steps'])} steps)")
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            failed += 1
            print(f"ERROR {src}: {exc}", file=sys.stderr)
    print(f"Converted {succeeded} trajectories / {total_steps} steps; failed {failed}.")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())