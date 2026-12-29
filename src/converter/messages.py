"""Convert OpenAI-style messages records to bare ACTF_v1.0 trajectories.

JSON accepts one record. JSONL accepts one record per nonblank line and emits
one bare ACTF object per line in the same order. The .source.json sidecar
retains the original record(s), warnings, and, for JSONL, source line numbers.
"""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys
import tempfile
from typing import Any


def _text(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, str):
        return value
    if isinstance(value, list):
        # Keep non-text parts as recorded data. Never follow embedded URLs.
        parts = []
        for part in value:
            if isinstance(part, dict):
                if isinstance(part.get("text"), str) and part.get("type") in ("text", "input_text", "output_text"):
                    part = part["text"]
                elif isinstance(part.get("thinking"), str) and part.get("type") == "thinking":
                    part = part["thinking"]
            parts.append(part if isinstance(part, str) else json.dumps(part, ensure_ascii=False))
        return "\n".join(parts)
    raise ValueError("messages: expected a string or content parts")


def _reasoning_text(message: dict) -> str:
    for key in ("reasoning_content", "reasoning", "reasoning_details"):
        raw = message.get(key)
        if not raw:
            continue
        if isinstance(raw, dict):
            for field in ("text", "thinking", "content"):
                if isinstance(raw.get(field), str) and raw[field].strip():
                    return raw[field]
            return json.dumps(raw, ensure_ascii=False)
        text = _text(raw)
        if text.strip():
            return text
    return ""


def _call(call: Any) -> dict:
    if not isinstance(call, dict) or not isinstance(call.get("function"), dict):
        raise ValueError("messages: invalid function call")
    function = call["function"]
    if not isinstance(function.get("name"), str) or not function["name"].strip():
        raise ValueError("messages: missing function name")
    arguments = function.get("arguments")
    if isinstance(arguments, str):
        # Malformed arguments can themselves be useful evidence for the analyzer.
        try:
            parsed = json.loads(arguments)
            if isinstance(parsed, dict):
                # Do not promote embedded NaN, infinity or broken Unicode into ACTF.
                json.dumps(parsed, ensure_ascii=False, allow_nan=False).encode("utf-8")
                function = {**function, "arguments": parsed}
        except (ValueError, RecursionError):
            pass
    return {**call, "type": "function", "function": function}


def convert_trajectory(record: dict) -> tuple[dict, list[str]]:
    """One step per assistant reply, with results bound by ID, never by position."""
    if not isinstance(record, dict) or not isinstance(record.get("messages"), list):
        raise ValueError("messages: expected an object with a 'messages' list")
    steps: list[dict] = []
    pending: dict[str, tuple[dict, str]] = {}
    context: dict[str, list[str]] = {"system_prompt": [], "user_content": []}
    if record.get("instructions"):
        context["system_prompt"].append(_text(record["instructions"]))
    for index, message in enumerate(record["messages"], 1):
        if not isinstance(message, dict):
            raise ValueError(f"messages: invalid message at {index}")
        role = message.get("role")
        text = _text(message.get("content"))
        if role in ("user", "system", "developer"):
            context["user_content" if role == "user" else "system_prompt"].append(text)
        elif role == "assistant":
            raw_calls = message.get("tool_calls")
            if raw_calls is not None and not isinstance(raw_calls, list):
                raise ValueError(f"messages: invalid tool_calls at {index}")
            calls = [_call(call) for call in raw_calls or []]
            assistant = {"content": text, "tool_calls": calls}
            reasoning = _reasoning_text(message)
            if reasoning.strip():
                assistant["reasoning_content"] = reasoning
            if not (text.strip() or calls or reasoning.strip()):
                raise ValueError(f"messages: empty assistant reply at {index}")
            step = {"step_id": len(steps) + 1, "assistant_content": assistant,
                    "observation": [], "source_event": {"event_index": index, "role": role}}
            for key, parts in context.items():
                if parts:
                    step[key] = "\n".join(parts)
                    parts.clear()
            if not steps and isinstance(record.get("tools"), list):
                step["tool_definitions"] = record["tools"]
            for call in calls:
                cid = call.get("id")
                if not isinstance(cid, str) or not cid or cid in pending:
                    raise ValueError(f"messages: missing or ambiguous tool call ID at {index}")
                pending[cid] = step, call["function"]["name"]
            steps.append(step)
        elif role == "tool":
            cid = message.get("tool_call_id")
            if not isinstance(cid, str) or cid not in pending:
                raise ValueError(f"messages: unmatched tool result at {index}")
            owner, name = pending.pop(cid)
            observation = {"role": role, "tool_call_id": cid, "name": message.get("name") or name,
                           "content": text, "event_index": index}
            for key in ("exit_code", "is_error", "error"):
                if key in message:
                    observation[key] = message[key]
            owner["observation"].append(observation)
        else:
            raise ValueError(f"messages: unsupported role at {index}")
    if not steps:
        raise ValueError("messages: no assistant replies")
    warnings = []
    if pending:
        for cid, (owner, _) in pending.items():
            owner.setdefault("calls_without_recorded_result", []).append(cid)
        warnings.append(f"messages: {len(pending)} tool calls have no recorded result")
    if any(context.values()):
        trailing = {
            "step_id": len(steps) + 1,
            "assistant_content": {"content": "", "tool_calls": []},
            "observation": [],
            "context_only": True,
        }
        for key, parts in context.items():
            if parts:
                trailing[key] = "\n".join(parts)
        steps.append(trailing)
        warnings.append("messages: trailing context without an assistant reply recorded as context_only step")
    termination = record.get("termination")
    if isinstance(termination, str) and termination.strip():
        steps[-1]["termination"] = termination.strip()
    return {"schema_version": "ACTF_v1.0", "steps": steps}, warnings


def _sidecar(destination: Path) -> Path:
    if destination.suffix.lower() == ".jsonl":
        return destination.with_name(destination.name + ".source.json")
    return destination.with_suffix(".source.json")


def _convert_file(source: Path, destination: Path, source_label: str, overwrite: bool) -> int:
    """Stage both files before publishing, including when a late JSONL record fails."""
    sidecar = _sidecar(destination)
    destination.parent.mkdir(parents=True, exist_ok=True)
    options = {"ensure_ascii": False, "allow_nan": False}
    metadata = {"source_file": source_label, "target_schema": "ACTF_v1.0"}
    warning_count = 0
    with tempfile.TemporaryDirectory(dir=destination.parent) as work:
        with (source.open(encoding="utf-8-sig") as stream,
              tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=work, delete=False) as output,
              tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=work, delete=False) as archive):
            if source.suffix.lower() == ".jsonl":
                archive.write('{"source_file": ' + json.dumps(source_label, **options)
                              + ', "target_schema": "ACTF_v1.0", "records": [\n')
                count = 0
                for number, line in enumerate(stream, 1):
                    if not line.strip():
                        continue
                    try:
                        record = json.loads(line)
                        trajectory, warnings = convert_trajectory(record)
                        json.dump(trajectory, output, **options)
                        output.write("\n")
                        if count:
                            archive.write(",\n")
                        json.dump({"line": number, "warnings": warnings, "source": record}, archive, **options)
                        warning_count += len(warnings)
                    except (ValueError, RecursionError) as exc:
                        raise ValueError(f"line {number}: {exc}") from exc
                    count += 1
                if not count:
                    raise ValueError("no records in JSONL input")
                archive.write("\n]}\n")
            else:
                record = json.load(stream)
                trajectory, warnings = convert_trajectory(record)
                warning_count = len(warnings)
                json.dump(trajectory, output, indent=2, **options)
                output.write("\n")
                json.dump({**metadata, "warnings": warnings, "source": record}, archive, indent=2, **options)
                archive.write("\n")

        # Reserve new paths exclusively so simultaneous invocations cannot clobber them.
        reserved = []
        previous = Path(work) / "previous-sidecar"
        published_sidecar = False
        try:
            if not overwrite:
                for path in (sidecar, destination):
                    with path.open("xb"):
                        reserved.append(path)
            elif sidecar.exists():
                os.replace(sidecar, previous)
            os.replace(archive.name, sidecar)
            published_sidecar = True
            os.replace(output.name, destination)
        except OSError:
            for path in reserved:
                path.unlink(missing_ok=True)
            if previous.exists():
                os.replace(previous, sidecar)
            elif overwrite and published_sidecar:
                sidecar.unlink(missing_ok=True)
            raise
    return warning_count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-i", "--input", required=True, type=Path, help="JSON, JSONL, or directory")
    parser.add_argument("-o", "--output", required=True, type=Path, help="matching output file or directory")
    parser.add_argument("--recursive", action="store_true", help="include nested input directories")
    parser.add_argument("--overwrite", action="store_true", help="replace existing outputs")
    args = parser.parse_args(argv)
    source, target = args.input.resolve(), args.output.resolve()
    extensions = {".json", ".jsonl"}
    if source.is_dir():
        if target == source or source in target.parents or (target.exists() and not target.is_dir()):
            parser.error("directory input requires an output directory outside the input tree")
        entries = source.rglob("*") if args.recursive else source.iterdir()
        records = sorted(path for path in entries if path.suffix.lower() in extensions
                         and not path.name.lower().endswith(".source.json") and path.is_file())
        jobs = [(path, target / path.relative_to(source)) for path in records]
    elif source.is_file() and source.suffix.lower() in extensions and not source.name.lower().endswith(".source.json"):
        if not target.is_dir() and target.suffix.lower() in extensions and target.suffix.lower() != source.suffix.lower():
            parser.error("input and output file extensions must match")
        dest = target / source.name if target.is_dir() or target.suffix.lower() not in extensions else target
        jobs = [(source, dest)]
    else:
        parser.error("expected a .json or .jsonl input file or a directory")
    if not jobs:
        parser.error("no input files found")
    occupied = {path.resolve() for path, _ in jobs}
    for _, dest in jobs:
        for path in (dest, _sidecar(dest)):
            resolved = path.resolve()
            if resolved in occupied:
                parser.error(f"input/output path collision: {path}")
            if path.is_symlink() or (path.exists() and (not args.overwrite or not path.is_file())):
                parser.error(f"output already exists: {path}; --overwrite replaces regular files")
            occupied.add(resolved)
    failed = False
    for path, dest in jobs:
        try:
            label = path.relative_to(source).as_posix() if source.is_dir() else path.name
            warnings = _convert_file(path, dest, label, args.overwrite)
            if warnings:
                print(f"WARNING {label}: {warnings} conversion warning(s); see {_sidecar(dest).name}", file=sys.stderr)
            print(f"OK {label} -> {dest}")
        except (OSError, ValueError, TypeError, RecursionError) as exc:
            print(f"ERROR {path}: {exc}", file=sys.stderr)
            failed = True
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
