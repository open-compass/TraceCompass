"""Recover report context and traceback from the exact uploaded record."""
from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path, PureWindowsPath
import re
from typing import Any

from .paths import filesystem_path
from .scenarios import report_scenario


BENCHMARK_KEYS = ("benchmark", "dataset", "suite", "task_suite")
SCENARIO_KEYS = ("scenario", "task_type", "domain")
_UNKNOWN = {"", "-", "unknown", "none", "null", "n/a", "__uncategorized__", "未知", "未分类"}


def _object(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _name(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    value = value.strip()
    return value if value.casefold() not in _UNKNOWN else None


def _contexts(record: dict) -> list[dict]:
    roots = [record, _object(record.get("trajectory"))]
    return [context for root in roots for context in
            (root, _object(root.get("trajectory_metadata")), _object(root.get("metadata")))]


def _source_path(root: Path | None, source: Any) -> Path | None:
    if (root is None or not isinstance(source, str) or not source or len(source) > 1800
            or "\\" in source or ":" in source or any(ord(char) < 32 for char in source)
            or PureWindowsPath(source).is_absolute()
            or any(part in {"", ".", ".."} for part in source.split("/"))):
        return None
    try:
        path = (root / source).resolve()
        path.relative_to(root)
        return path if path.suffix.lower() in {".json", ".jsonl"} else None
    except (OSError, RuntimeError, ValueError):
        return None


def _load(path: Path) -> Any:
    try:
        text = path.read_text(encoding="utf-8-sig")
        if path.suffix.lower() != ".jsonl":
            return json.loads(text)
        records = {}
        for number, line in enumerate(text.split("\n"), 1):
            if line.strip():
                try:
                    records[number] = json.loads(line)
                except (ValueError, RecursionError):
                    # One unreadable original record must not hide other saved results.
                    continue
        return records
    except (OSError, UnicodeError, ValueError, RecursionError):
        return None


def _merge(common: dict, record: dict) -> dict:
    result = {**common, **record}
    for key in ("metadata", "trajectory_metadata"):
        if isinstance(common.get(key), dict) and isinstance(record.get(key), dict):
            result[key] = {**common[key], **record[key]}
    return result


def _record(document: Any, pointer: str, *, jsonl: bool) -> dict:
    if jsonl:
        line = re.match(r"^line:([1-9][0-9]*)(?=/|$)", pointer)
        if not line:
            return {}
        document = _object(document).get(int(line[1]))
        pointer = pointer[line.end():]
    if (pointer and not pointer.startswith("/")) or re.search(r"~(?![01])", pointer):
        return {}
    common = {}
    for encoded in pointer.split("/")[1:] if pointer else []:
        token = encoded.replace("~1", "/").replace("~0", "~")
        if isinstance(document, dict) and token in document:
            if token == "attempts" and isinstance(document[token], dict):
                common = _merge(common, {key: value for key, value in document.items() if key != "attempts"})
            document = document[token]
        elif isinstance(document, list) and re.fullmatch(r"0|[1-9][0-9]*", token) and int(token) < len(document):
            document = document[int(token)]
        else:
            return {}
    return _merge(common, document) if isinstance(document, dict) else {}


def _supplement(row: dict, source: dict) -> None:
    contexts = _contexts(row) + _contexts(source)
    for field, keys in (("benchmark", BENCHMARK_KEYS), ("scenario", SCENARIO_KEYS)):
        metadata = _object(row.get("trajectory_metadata"))
        if _object(metadata.get("source")).get(field) == "user":
            # Clearing a Scenario ignores the original label and uses our catalog.
            value = _name(metadata.get(field))
            if value is not None or field == "benchmark":
                row[field] = value or "-"
            else:
                row.pop(field, None)
            continue
        if _name(row.get(field)):
            continue
        value = next((name for context in contexts for key in keys
                      if (name := _name(context.get(key)))), None)
        if value is not None:
            row[field] = value
    explicit_scenario = _name(row.get("scenario"))
    row["scenario"] = report_scenario(explicit_scenario, row.get("benchmark"))
    if explicit_scenario is not None and explicit_scenario != row["scenario"]:
        # Keep nonstandard or historical source labels available to API clients.
        # Original files and trajectory_metadata are never rewritten.
        row.setdefault("scenario_original", explicit_scenario)
    if all(row.get(key) is None for key in ("steps_total", "num_steps", "step_count")):
        for record in (row, source):
            raw = _object(record.get("trajectory")) if "trajectory" in record else record
            steps = raw.get("steps")
            if not isinstance(steps, list):
                steps = raw.get("actions")
            if isinstance(steps, list):
                row["steps_total"] = len(steps)
                break


def load_report_trajectory(
    row: dict, input_dir: Path | None, *, max_steps: int = 40,
    step_maxlen: int = 1200, prompt_maxlen: int = 3000,
) -> dict:
    """Read a selected case's exact original; return only bounded display text.

    This is called for the cases chosen by analysis_core, not every trajectory.
    No CLI lookup, directory scan, media loading or source-file writes occur.
    """
    empty = {"file": None, "prompt": "", "answers": []}
    provenance = _object(row.get("import_provenance"))
    pointer = provenance.get("record_path")
    if input_dir is None or not isinstance(pointer, str):
        return empty
    try:
        root = filesystem_path(input_dir)
    except (OSError, RuntimeError, ValueError):
        return empty
    path = _source_path(root, provenance.get("source_file"))
    if path is None:
        return empty
    source = _record(_load(path), pointer, jsonl=path.suffix.lower() == ".jsonl")
    raw = _object(source.get("trajectory")) if "trajectory" in source else source
    if not raw:
        return empty
    version = raw.get("schema_version")
    if (isinstance(version, str) and version.startswith("ATIF")) or "actions" in raw:
        # Reuse the input adapter only for an in-memory display projection.
        # Old or damaged originals must not make saved analysis unreadable.
        from .inputs import _trajectory

        try:
            converted = _trajectory(raw)
        except (TypeError, ValueError, KeyError, RecursionError):
            return empty
        if converted is None:
            return empty
        raw = converted[0]
    steps = raw.get("steps")
    if not isinstance(steps, list):
        return empty

    def text(value: Any, limit: int) -> str:
        if value is None:
            return ""
        value = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        return value[:limit]

    prompt, answers = "", []
    for index, step in enumerate(steps):
        if not isinstance(step, dict):
            continue
        if not prompt:
            prompt = text(step.get("user_content"), prompt_maxlen)
        if index < max_steps:
            answers.append({"i": step.get("step_id", index + 1),
                            "text": text(step.get("assistant_content"), step_maxlen)})
        elif prompt:
            break
    return {"file": path.name, "prompt": prompt, "answers": answers}


def prepare_report_rows(rows: list[dict], input_dir: Path) -> list[dict]:
    """Copy rows and fill benchmark, scenario and actual step counts when known.

    Manual Benchmark edits take precedence; otherwise use stored context and
    then the exact original. Model/Harness are never restored from originals.
    Scenario is normalized using the shared webapp catalog before rendering;
    Category is not a scenario. Missing inputs are tolerated.
    """
    result = deepcopy(rows)
    try:
        root = filesystem_path(input_dir)
    except (OSError, RuntimeError, ValueError):
        root = None
    grouped: dict[Path | None, list[tuple[dict, str]]] = {}
    for row in result:
        provenance = _object(row.get("import_provenance"))
        pointer = provenance.get("record_path")
        path = _source_path(root, provenance.get("source_file")) if isinstance(pointer, str) else None
        grouped.setdefault(path, []).append((row, pointer if isinstance(pointer, str) else ""))
    # Parse each referenced file only once, releasing its full transcript before
    # reading the next; only the small report fields survive in the returned rows.
    for path, selected in grouped.items():
        document = _load(path) if path is not None else None
        for row, pointer in selected:
            source = _record(document, pointer, jsonl=path is not None and path.suffix.lower() == ".jsonl")
            _supplement(row, source)
    return result
