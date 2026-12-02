"""Adapt uploaded trajectory files to the existing analyzer's item contract."""

from __future__ import annotations

from copy import deepcopy
import hashlib
import json
from pathlib import Path
import sys
from typing import Any, Callable

from .metadata import extract_metadata, config_metadata, supplement_upload_metadata
from .paths import filesystem_path

SRC = Path(__file__).resolve().parents[1] / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from converter.agentdiagnose import convert_trajectory as convert_agentdiagnose
from converter.atif import convert_trajectory as convert_atif


def _trajectory(value: Any) -> tuple[dict[str, Any], list[str], str] | None:
    if not isinstance(value, dict):
        return None
    version = value.get("schema_version")
    if isinstance(version, str) and version.startswith("ATIF"):
        converted, warnings = convert_atif(value)
        return converted, warnings, version
    if isinstance(version, str) and version.startswith("ACTF"):
        if version != "ACTF_v1.0":
            raise ValueError(f"unsupported ACTF schema_version: {version!r}")
        if not isinstance(value.get("steps"), list):
            raise ValueError("ACTF trajectory requires a steps array")
        if any(not isinstance(step, dict) for step in value["steps"]):
            raise ValueError("every ACTF step must be an object")
        return deepcopy(value), [], version
    if "actions" in value and ("objective" in value or "task_website" in value):
        converted, warnings = convert_agentdiagnose(value)
        return converted, warnings, "AgentDiagnose"
    if "steps" in value and "agent" in value:
        # This is a recognizable ATIF shape: expose the converter's validation
        # error instead of silently discarding a malformed trajectory.
        converted, warnings = convert_atif(value)
        return converted, warnings, str(version)
    return None


def _item(
    value: dict[str, Any], relative: str, location: str,
    *, attempt_id: str | None = None, task_location: str | None = None, record_path: str = "",
) -> dict[str, Any] | None:
    wrapped = "trajectory" in value
    raw = value.get("trajectory") if wrapped else value
    converted = _trajectory(raw)
    if converted is None:
        if wrapped:
            raise ValueError("trajectory must contain a supported ACTF, ATIF or AgentDiagnose object")
        return None
    trajectory, warnings, source_format = converted
    item = deepcopy(value) if wrapped else {}
    original_task = value.get("task_id")
    original_attempt = attempt_id if attempt_id is not None else value.get("attempt_id")
    task_seed = json.dumps([relative, task_location or location, original_task], ensure_ascii=False, sort_keys=True)
    suffix = hashlib.sha256(task_seed.encode("utf-8")).hexdigest()[:16]
    label = str(original_task) if original_task is not None else Path(relative).stem
    item.update(
        task_id=f"{label}::{suffix}",
        attempt_id=str(original_attempt) if original_attempt is not None else "0",
        category=value.get("category") or "__uncategorized__",
        trajectory=trajectory,
        trajectory_metadata=extract_metadata(value, raw),
    )
    item["import_provenance"] = {
        "source_file": relative,
        "record_location": location,
        "record_path": record_path,
        "source_task_id": original_task,
        "source_attempt_id": original_attempt,
        "source_format": source_format,
        "conversion_warnings": warnings,
    }
    # Validate serialization before handing data to the engine/checkpoint writer.
    json.dumps(item, ensure_ascii=False, allow_nan=False)
    return item


def _records(value: Any, relative: str, location: str, record_path: str = "") -> list[dict[str, Any]]:
    if isinstance(value, list):
        return [item for index, record in enumerate(value)
                for item in _records(record, relative, f"{location}[{index}]", f"{record_path}/{index}")]
    if not isinstance(value, dict):
        return []
    if "attempts" in value and isinstance(value["attempts"], dict):
        items = []
        metadata = {key: data for key, data in value.items() if key != "attempts"}
        for attempt_id, attempt in value["attempts"].items():
            if not isinstance(attempt, dict):
                raise ValueError(f"attempt {attempt_id!r} must be an object")
            payload = {**metadata, **attempt, "task_correct": value.get("correct")}
            pointer_id = str(attempt_id).replace("~", "~0").replace("/", "~1")
            item = _item(payload, relative, f"{location}.attempts[{attempt_id!r}]",
                         attempt_id=str(attempt_id), task_location=location,
                         record_path=f"{record_path}/attempts/{pointer_id}")
            if item is not None:
                items.append(item)
        return items
    item = _item(value, relative, location, record_path=record_path)
    return [] if item is None else [item]


def load_inputs(input_dir: Path, log: Callable[[str], None] = print) -> list[dict[str, Any]]:
    """Read recursively, ignore unrelated JSON, and fail on malformed input.

    JSONL line numbers and JSON array/attempt locations form part of stable
    identities. Converter sidecars are never treated as additional trajectories.
    Existing converters remain responsible for their own format validation.
    """
    input_dir = filesystem_path(input_dir)
    if not input_dir.is_dir():
        raise FileNotFoundError(f"input directory does not exist: {input_dir}")
    items: list[dict[str, Any]] = []
    ignored = 0
    configs: dict[str, dict] = {}
    context_files: dict[str, dict[str, dict]] = {}
    files = sorted(path for path in input_dir.rglob("*")
                   if path.is_file() and path.suffix.lower() in {".json", ".jsonl"}
                   and not path.name.lower().endswith(".source.json"))
    for path in files:
        relative = path.relative_to(input_dir).as_posix()
        location = "$"
        before = len(items)
        try:
            text = path.read_text(encoding="utf-8-sig")
            if path.suffix.lower() == ".jsonl":
                # Split physical records only, not Unicode line separators inside
                # valid JSON strings.
                for line_number, line in enumerate(text.split("\n"), 1):
                    if line.strip():
                        location = f"line:{line_number}"
                        items.extend(_records(json.loads(line), relative, location, location))
            else:
                document = json.loads(text)
                context = config_metadata(path.name, document)
                if context is not None:
                    directory = path.parent.relative_to(input_dir).as_posix()
                    context_files.setdefault("" if directory == "." else directory, {})[path.name.lower()] = context
                items.extend(_records(document, relative, location))
        except Exception:
            print(f"Input: {relative} ({location})", file=sys.stderr, flush=True)
            raise
        new_items = items[before:]
        if not new_items:
            ignored += 1
        for item in new_items:
            for warning in item["import_provenance"]["conversion_warnings"]:
                log(f"{relative}: {warning}")
    identities = [(item["task_id"], item["attempt_id"]) for item in items]
    if len(identities) != len(set(identities)):
        raise ValueError("duplicate normalized task/attempt identities")
    log(f"Loaded {len(items)} trajectories; ignored {ignored} unrelated JSON files.")
    if not items:
        raise ValueError("no supported trajectories found in the input directory")
    for directory, sources in context_files.items():
        # Run request identifiers take precedence over legacy params in the same run.
        configs[directory] = {key: value for filename in ("result.json", "params.json", "run_info.json")
                              for key, value in sources.get(filename, {}).items()}
    for item in items:
        supplement_upload_metadata(item["trajectory_metadata"], item["import_provenance"]["source_file"], configs)
    return items
