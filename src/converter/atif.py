#!/usr/bin/env python3
"""Convert Harbor ATIF JSON trajectories to AgentCompass ACTF_v1.0.

Python >= 3.10, standard library only. Run from the project directory:
  python src/converter/atif.py -i trajectory.json -o converted.json
  python src/converter/atif.py -i trajectories -o actf --recursive

The CLI follows agentdiagnose.py: one JSON or a directory, optional recursive
scanning, preserved relative paths, --overwrite protection, and a .source.json
sidecar containing the complete original input and conversion warnings. Directory
mode attempts every *.json except *.source.json; unrelated result.json files are
reported as failures. Output is a BARE trajectory, not a task/attempt wrapper.

All supported versions live here: v1.0 (base), v1.1 (root extra), v1.2 (system
observations), v1.3 (completion token IDs), v1.4 (prompt token IDs), v1.5 (tool
definitions), v1.6 (images), v1.7 (embedded subagents and call metadata), and v1.8
(audio). Shared fields use the same mapping; content types are version-specific.
Specification: https://github.com/harbor-framework/harbor/blob/main/rfcs/0001-trajectory-format.md

Each source step stays in place with its original ID. Observations already follow
the action in ATIF and are NOT shifted to another step. System/user steps have
empty assistant fields. Tool arguments remain JSON objects, as in agentdiagnose.
Media becomes text references, relative to the ORIGINAL source file; media files
are not copied or read. Subagent and continuation links are retained, not followed
or flattened. This text projection is intended for analysis, not faithful replay.
Unmapped metadata (including token IDs, costs and timestamps) remains in source.
A step timestamp is not an execution interval: start/end times and durations stay
null, and aggregate metrics are never substituted for missing per-step values.
"""

from __future__ import annotations

import argparse
from copy import deepcopy
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any


# Explicit allowlist: a new version must be reviewed before it is accepted.
# Empty tuples mean string-only content; content-part arrays start at v1.6.
CONTENT_TYPES_BY_VERSION = {
    "ATIF-v1.0": (),
    "ATIF-v1.1": (),
    "ATIF-v1.2": (),
    "ATIF-v1.3": (),
    "ATIF-v1.4": (),
    "ATIF-v1.5": (),
    "ATIF-v1.6": ("text", "image"),
    "ATIF-v1.7": ("text", "image"),
    "ATIF-v1.8": ("text", "image", "audio"),
}


def content_text(value: Any, version: str, location: str, warnings: list[str]) -> str:
    """Project ATIF content into ACTF text without dropping media silently."""
    if isinstance(value, str):
        return value
    allowed = CONTENT_TYPES_BY_VERSION[version]
    if not isinstance(value, list) or not allowed:
        raise ValueError(f"{location}: expected {'text or content parts' if allowed else 'text'} for {version}")
    parts = []
    for index, part in enumerate(value):
        label = f"{location}[{index}]"
        if not isinstance(part, dict) or part.get("type") not in allowed:
            raise ValueError(f"{label}: unsupported content type for {version}")
        kind = part["type"]
        if kind == "text":
            if not isinstance(part.get("text"), str) or part.get("source") is not None:
                raise ValueError(f"{label}: expected text without a media source")
            parts.append(part["text"])
        else:
            source = part.get("source")
            if not isinstance(source, dict) or not isinstance(source.get("path"), str) or not source["path"]:
                raise ValueError(f"{label}: expected a media source with a nonempty path")
            media_type = source.get("media_type")
            if not isinstance(media_type, str) or not media_type.startswith(kind + "/"):
                raise ValueError(f"{label}: media_type must match content type {kind!r}")
            if part.get("text") is not None:
                raise ValueError(f"{label}: media content must not include text")
            # JSON also keeps media type, audio duration, and any source extensions.
            parts.append(f"[{kind}: {json.dumps(source, ensure_ascii=False)}]")
            warnings.append(f"{label}: {kind} represented as a text reference; media remains at the source location")
    return "\n".join(parts)


def tool_calls(raw: Any, label: str, names: dict[str, str]) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, list):
        raise ValueError(f"{label}: tool_calls must be an array")
    converted = []
    seen = set()
    for call in raw:
        if not isinstance(call, dict):
            raise ValueError(f"{label}: every tool call must be an object")
        call_id, name, arguments = call.get("tool_call_id"), call.get("function_name"), call.get("arguments")
        if not isinstance(call_id, str) or not call_id or not isinstance(name, str) or not name:
            raise ValueError(f"{label}: tool calls require nonempty tool_call_id and function_name")
        if not isinstance(arguments, dict):
            raise ValueError(f"{label}: arguments for {call_id!r} must be an object")
        if call_id in seen:
            raise ValueError(f"{label}: duplicate tool_call_id {call_id!r} within a step")
        seen.add(call_id)
        names[call_id] = name
        converted.append({"id": call_id, "type": "function",
                          "function": {"name": name, "arguments": deepcopy(arguments)}})
    return converted


def observations(raw: Any, version: str, label: str, names: dict[str, str], warnings: list[str]) -> list[dict]:
    if raw is None:
        return []
    if not isinstance(raw, dict) or not isinstance(raw.get("results"), list):
        raise ValueError(f"{label}: observation must be an object with a results array")
    converted = []
    for index, result in enumerate(raw["results"]):
        location = f"{label}.observation.results[{index}]"
        if not isinstance(result, dict):
            raise ValueError(f"{location}: expected an object")
        # Current ACTF harnesses and analyzers accept observation dictionaries.
        # Retain call IDs, subagent refs and extensions alongside the text content.
        entry = deepcopy(result)
        content = result.get("content")
        entry["content"] = "" if content is None else content_text(content, version, location + ".content", warnings)
        call_id = result.get("source_call_id")
        if call_id is not None:
            if not isinstance(call_id, str):
                raise ValueError(f"{location}: source_call_id must be a string or null")
            if call_id in names:
                entry["name"] = names[call_id]
            else:
                warnings.append(f"{location}: source_call_id {call_id!r} has no matching tool call in this step")
        refs = result.get("subagent_trajectory_ref")
        if refs:
            if not isinstance(refs, list) or any(not isinstance(ref, dict) for ref in refs):
                raise ValueError(f"{location}: subagent_trajectory_ref must be an array of objects")
            reference_text = "[Subagent trajectory references: " + json.dumps(refs, ensure_ascii=False) + "]"
            entry["content"] = "\n".join(x for x in (entry["content"], reference_text) if x)
            warnings.append(f"{location}: subagent references retained; linked trajectories are not loaded or flattened")
        converted.append(entry)
    return converted


def token_count(metrics: dict, key: str, label: str) -> int | None:
    value = metrics.get(key)
    if value is not None and (type(value) is not int or value < 0):
        raise ValueError(f"{label}.metrics.{key}: expected a nonnegative integer or null")
    return value


def convert_trajectory(data: dict) -> tuple[dict, list[str]]:
    """Return (bare ACTF dictionary, warnings), without mutating the input."""
    if not isinstance(data, dict):
        raise ValueError("expected an ATIF trajectory object")
    version = data.get("schema_version")
    if not isinstance(version, str) or version not in CONTENT_TYPES_BY_VERSION:
        raise ValueError(f"unsupported schema_version {version!r}; expected ATIF-v1.0 through ATIF-v1.8")
    if not isinstance(data.get("steps"), list) or not isinstance(data.get("agent"), dict):
        raise ValueError("expected an ATIF object with an 'agent' object and a 'steps' array")
    # Reject non-JSON numeric values before creating either output file.
    json.dumps(data, allow_nan=False)
    definitions = data["agent"].get("tool_definitions")
    if definitions is None:
        definitions = []
    if not isinstance(definitions, list) or any(not isinstance(t, dict) for t in definitions):
        raise ValueError("agent.tool_definitions must be an array of objects")
    steps, warnings = [], []
    seen_ids = set()
    for index, step in enumerate(data["steps"], 1):
        if not isinstance(step, dict):
            raise ValueError(f"steps[{index - 1}]: expected an object")
        step_id, source = step.get("step_id"), step.get("source")
        label = f"step {step_id}"
        if type(step_id) is not int or step_id < 1 or step_id in seen_ids:
            raise ValueError(f"{label}: step_id must be a unique positive integer")
        seen_ids.add(step_id)
        if step_id != index:
            warnings.append(f"{label}: non-sequential source step_id preserved at position {index}")
        if source not in ("system", "user", "agent"):
            raise ValueError(f"{label}: unsupported source {source!r}")
        message = content_text(step.get("message"), version, label + ".message", warnings)
        extra = step.get("extra")
        context_management = extra.get("context_management") if isinstance(extra, dict) else None
        if source == "system" and context_management:
            # ACTF has no context-boundary field. Make the source semantics visible
            # to text analyzers without deleting earlier audit steps or replaying it.
            marker = "[ATIF context management: " + json.dumps(context_management, ensure_ascii=False) + "]"
            message = "\n".join(x for x in (message, marker) if x)
            warnings.append(f"{label}: context-management boundary represented as text; effective context is not reconstructed")
        reasoning = step.get("reasoning_content")
        reasoning = "" if reasoning is None else reasoning
        if not isinstance(reasoning, str):
            raise ValueError(f"{label}: reasoning_content must be a string or null")
        if source != "agent" and (reasoning or step.get("tool_calls") or step.get("metrics")):
            raise ValueError(f"{label}: reasoning, tool calls and metrics require source 'agent'")
        names: dict[str, str] = {}
        calls = tool_calls(step.get("tool_calls"), label, names)
        observation = observations(step.get("observation"), version, label, names, warnings)
        metrics = step.get("metrics")
        if metrics is None:
            metrics = {}
        if not isinstance(metrics, dict):
            raise ValueError(f"{label}: metrics must be an object or null")
        if step.get("is_copied_context"):
            warnings.append(f"{label}: copied context kept in place; is_copied_context remains in source")
        if step.get("llm_call_count") is not None and step["llm_call_count"] != 1:
            warnings.append(f"{label}: llm_call_count={step['llm_call_count']} has no ACTF equivalent; step and metrics kept intact")
        steps.append({
            "step_id": step_id,
            "system_prompt": message if source == "system" else "",
            "user_content": message if source == "user" else "",
            "tools": deepcopy(definitions) if source == "agent" else [],
            "assistant_content": {"content": message if source == "agent" else "",
                                  "reasoning_content": reasoning, "tool_calls": calls},
            "observation": observation,
            "metric": {"prompt_tokens_len": token_count(metrics, "prompt_tokens", label),
                       "completion_tokens_len": token_count(metrics, "completion_tokens", label),
                       "llm_infer_ms": None, "env_action_ms": None, "stop_reason": None},
            "started_at": None, "finished_at": None,
        })
    if data.get("subagent_trajectories"):
        warnings.append("embedded subagent trajectories retained in source only; not flattened into main steps")
    if data.get("continued_trajectory_ref"):
        warnings.append("continued_trajectory_ref retained in source only; continuation is not loaded")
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
    # Match agentdiagnose.py: preflight every output, including source sidecars.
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
                       "notes": ["Original ATIF schema_version and all unmapped metadata are retained in source.",
                                 "Step order and IDs are preserved; observations remain on the same step.",
                                 "Start/end times and durations are unknown (null); timestamps are not intervals.",
                                 "Media references are relative to the source file; media is not copied or read.",
                                 "Subagent and continuation trajectories are not loaded or flattened."],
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
