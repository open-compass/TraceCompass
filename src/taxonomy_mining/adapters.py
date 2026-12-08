"""Load TrajectoryAnalyzer trajectory files and build indexed mining cases."""
from __future__ import annotations

from collections import OrderedDict
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
from typing import Any, Mapping


def _digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                    separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def _absolute(path: Path | str) -> Path:
    text = str(Path(path).expanduser().absolute())
    if text.startswith("\\\\?\\UNC\\"):
        text = "\\\\" + text[8:]
    elif text.startswith("\\\\?\\"):
        text = text[4:]
    return Path(os.path.normpath(text))


def _key(path: Path | str) -> str:
    return os.path.normcase(str(_absolute(path)))


def _io(path: Path | str) -> Path:
    path = _absolute(path)
    if os.name != "nt":
        return path
    text = str(path)
    return Path("\\\\?\\UNC\\" + text[2:] if text.startswith("\\\\") else "\\\\?\\" + text)


# Cache parsed documents, not unchecked file identities. Every access reads and
# hashes current bytes, so same-size edits with restored mtimes are still caught.
_DOCUMENTS: OrderedDict[str, tuple[str, list[tuple[int, str, Any]]]] = OrderedDict()
_CACHE_LIMIT = 8
_MAX_CACHED_BYTES = 16 * 1024 * 1024


def _records(path: Path) -> tuple[str, list[tuple[int, str, Any]]]:
    payload = _io(path).read_bytes()
    sha = hashlib.sha256(payload).hexdigest()
    cached = _DOCUMENTS.get(_key(path))
    if cached is not None and cached[0] == sha:
        _DOCUMENTS.move_to_end(_key(path))
        return cached
    text = payload.decode("utf-8-sig")
    records: list[tuple[int, str, Any]] = []
    if path.suffix.lower() == ".jsonl":
        for line_number, line in enumerate(text.split("\n"), 1):
            if line.strip():
                records.append((len(records), f"line:{line_number}", json.loads(line)))
    else:
        data = json.loads(text)
        if isinstance(data, list):
            records = [(index, f"/{index}", row) for index, row in enumerate(data)]
        else:
            records = [(0, "", data)]
    result = sha, records
    if len(payload) <= _MAX_CACHED_BYTES:
        _DOCUMENTS[_key(path)] = result
        _DOCUMENTS.move_to_end(_key(path))
        while len(_DOCUMENTS) > _CACHE_LIMIT:
            _DOCUMENTS.popitem(last=False)
    else:
        _DOCUMENTS.pop(_key(path), None)
    return result


def _files(paths: list[Path], diagnostics: list[dict]) -> list[Path]:
    out: dict[str, Path] = {}
    for supplied in paths:
        path = _absolute(supplied)
        if not _io(path).exists():
            diagnostics.append({"code": "input_not_found", "kind": "trajectory", "path": str(path)})
            continue
        candidates = _io(path).rglob("*") if _io(path).is_dir() else [path]
        for candidate in candidates:
            candidate = _absolute(candidate)
            if not _io(candidate).is_file() or candidate.suffix.lower() not in {".json", ".jsonl"}:
                continue
            name = candidate.name.lower()
            if (name.endswith(".source.json") or name.startswith("_error_")
                    or name in {"manifest.json", "run_summary.json", "analysis_summary.json"}
                    or name in {"analysis_results.json", "analysis_results.jsonl"}):
                continue
            out[_key(candidate)] = candidate
    return sorted(out.values(), key=_key)


def _text(value: Any) -> str | None:
    return str(value) if isinstance(value, (str, int)) and not isinstance(value, bool) and str(value) else None


def _object(value: Any) -> Mapping:
    return value if isinstance(value, Mapping) else {}


def _identity(record: Mapping) -> tuple[str | None, str | None]:
    return _text(record.get("task_id")), _text(record.get("attempt_id"))


def _expanded(record: Any, pointer: str) -> list[tuple[dict, str]]:
    if not isinstance(record, dict):
        return []
    attempts = record.get("attempts")
    if not isinstance(attempts, Mapping):
        return [(dict(record), pointer)] if isinstance(record.get("trajectory"), Mapping) else []
    metadata = {key: value for key, value in record.items() if key != "attempts"}
    items = []
    for aid, attempt in attempts.items():
        if not isinstance(attempt, Mapping) or not isinstance(attempt.get("trajectory"), Mapping):
            continue
        item = {**metadata, **attempt, "attempt_id": str(aid), "task_correct": record.get("correct")}
        item["category"] = record.get("category", item.get("category", "__uncategorized__"))
        escaped = str(aid).replace("~", "~0").replace("/", "~1")
        items.append((item, f"{pointer}/attempts/{escaped}"))
    return items


_GENERIC_DIRS = {"results", "details", "trajectories", "trajectory", "raw", "input", "inputs",
                 "output", "outputs", "analysis_output", "analysis_output_jev", "data"}


def _source(record: Mapping, path: Path) -> str | None:
    source = _object(record.get("_source"))
    explicit = _text(source.get("key")) or _text(record.get("source"))
    if explicit:
        return explicit
    for context in (source, record, _object(record.get("trajectory_metadata"))):
        fields = [_text(context.get(key)) for key in ("benchmark", "harness", "model")]
        if all(fields):
            return "+".join(fields)
    parent = path.parent.parent if path.parent.name.lower() == "details" else path.parent
    # A random output/run directory is not a model/source identifier. Only
    # infer the established TrajectoryAnalyzer source layout, or its benchmark+harness+model
    # directory name; otherwise leave source unknown for uniqueness checks.
    known_layout = (path.parent.name.lower() == "details"
                    or parent.parent.name.lower() in {"results", "trajectories"}
                    or len(parent.name.split("+")) >= 3)
    return parent.name if known_layout and parent.name.lower() not in _GENERIC_DIRS else None


def _benchmark(item: Mapping, source: str | None) -> str | None:
    for context in (item, _object(item.get("_source")), _object(item.get("trajectory_metadata")),
                    _object(item.get("meta"))):
        benchmark = _text(context.get("benchmark"))
        if benchmark:
            return benchmark
    return source.split("+", 1)[0] if source and "+" in source else None


def build_cases(trajectory_paths: list[Path]) -> tuple[list[dict], list[dict]]:
    """Index complete native TrajectoryAnalyzer attempts without opening reports or mappings.

    Each source record/attempt has its own case, including attempts with no
    previous analysis. Repeated input paths are read once; distinct raw records
    remain distinct even when their task and attempt identifiers coincide.
    """
    diagnostics: list[dict] = []
    cases = []
    for path in _files(trajectory_paths, diagnostics):
        try:
            sha, records = _records(path)
        except (OSError, ValueError, UnicodeError) as exc:
            diagnostics.append({"code": "raw_read_error", "path": str(path), "message": str(exc)})
            continue
        for index, pointer, record in records:
            for item, _ in _expanded(record, pointer):
                task, attempt = _identity(item)
                if task is None or attempt is None:
                    diagnostics.append({"code": "raw_missing_identity", "path": str(path), "record_index": index})
                    continue
                if not isinstance(item["trajectory"].get("steps"), list):
                    diagnostics.append({"code": "raw_invalid_steps", "path": str(path), "record_index": index})
                    continue
                source = _source(item, path) or "__unknown__"
                benchmark = _benchmark(item, source)
                case = {
                    "case_id": "case-" + _digest([_key(path), index, task, attempt, source])[:24],
                    "task_id": task, "attempt_id": attempt, "source": source,
                    "benchmark": benchmark,
                    "task_family": f"{benchmark}:{task}" if benchmark else task,
                    "raw_ref": {"path": str(path), "record_index": index, "sha256": sha},
                }
                run_id = _text(item.get("run_id")) or _text(_object(item.get("_source")).get("run_id"))
                if run_id is not None:
                    case["run_id"] = run_id
                cases.append(case)
    return sorted(cases, key=lambda case: case["case_id"]), diagnostics


def _record_at(path: Path, index: Any) -> tuple[str, str, Any]:
    if type(index) is not int or index < 0:
        raise ValueError("record_index must be a nonnegative integer")
    sha, records = _records(path)
    if index >= len(records):
        raise ValueError(f"record_index {index} no longer exists in {path}")
    _, pointer, record = records[index]
    return sha, pointer, record


def load_case(case: Mapping) -> dict:
    """Load one complete attempt and reject stale raw bytes or changed identity."""
    ref = case["raw_ref"]
    path = _absolute(ref["path"])
    sha, pointer, record = _record_at(path, ref["record_index"])
    if sha != ref.get("sha256"):
        raise ValueError(f"Raw trajectory changed since prepare: {path}")
    matches = [item for item, _ in _expanded(record, pointer)
               if _identity(item) == (str(case["task_id"]), str(case["attempt_id"]))]
    if len(matches) != 1:
        raise ValueError(f"Raw attempt identity no longer resolves uniquely: {path}")
    return {"item": deepcopy(matches[0])}
