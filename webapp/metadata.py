"""Read trajectory identity metadata without inferring it from analyzer settings."""

from __future__ import annotations

from copy import deepcopy
import re
from typing import Any
import unicodedata

from .scenarios import accepts_scenario_override


MAX_OVERRIDES = 20_000
MAX_NAME_LENGTH = 200
MODEL_KEYS = ("model", "model_name", "agent_model", "policy_model")
HARNESS_KEYS = ("harness", "framework", "scaffold")
REPORT_KEYS = {"benchmark": ("benchmark", "dataset", "suite", "task_suite"),
               "scenario": ("scenario", "task_type", "domain")}
METADATA_FIELDS = ("model", "harness", "benchmark", "scenario")
_UNKNOWN = {"-", "unknown", "none", "null", "n/a", "__uncategorized__", "未知", "未分类"}


def _has_control(value: str) -> bool:
    return any(unicodedata.category(char) in {"Cc", "Cs"} for char in value)


def _name(value: Any) -> str | None:
    if not isinstance(value, str) or _has_control(value):
        return None
    value = value.strip()
    return value if value and len(value) <= MAX_NAME_LENGTH else None


def _object(value: Any) -> dict:
    return value if isinstance(value, dict) else {}


def _identifier(value: Any) -> str | None:
    return _name(value) or _name(_object(value).get("id")) or _name(_object(value).get("name"))


def config_metadata(filename: str, document: Any) -> dict[str, str] | None:
    """Read only public identifiers from known run manifests, never model credentials."""
    value = _object(document)
    filename = filename.lower()
    if filename == "run_info.json":
        value = _object(value.get("request"))
    elif filename == "result.json":
        config = _object(value.get("config"))
        task, agent = _object(config.get("task")), _object(config.get("agent"))
        if not task or not agent:
            return None
        benchmark = _name(task.get("source")) or _name(value.get("source"))
        if benchmark == "terminal-bench/terminal-bench-2-1":
            benchmark = "terminal_bench_2_1"
        return {key: name for key, name in {
            "benchmark": benchmark, "model": _name(agent.get("model_name")),
            "harness": _name(agent.get("name")),
        }.items() if name}
    elif filename != "params.json":
        return None
    # A file named params.json can also be a trajectory; names alone are insufficient.
    if not isinstance(value.get("benchmark"), dict) or not isinstance(value.get("model"), dict):
        return None
    return {field: name for field in METADATA_FIELDS
            if (name := _identifier(value.get(field)))}


def supplement_upload_metadata(metadata: dict, source_file: str, configs: dict[str, dict]) -> None:
    """Use the nearest run directory inside the upload; never borrow a sibling run."""
    parts = source_file.split("/")[:-1]
    while True:
        directory = "/".join(parts)
        if directory in configs:
            for field, value in configs[directory].items():
                if not metadata.get(field):
                    metadata[field] = value
                    metadata["source"][field] = "config"
                    if field == "model":
                        metadata["models"] = [value]
            return
        if not parts:
            return
        parts.pop()


def _unique(values: list[Any]) -> list[str]:
    return list(dict.fromkeys(name for value in values if (name := _name(value))))


def extract_metadata(value: Any, raw: Any) -> dict[str, Any]:
    """Return known runtime identity and report context, never nested guesses.

    Native ATIF fields take precedence. Generic trajectory fields precede the
    task/attempt wrapper; explicit metadata precedes transcripts and run metrics.
    No routing, prompt, connection settings or sidecar files are consulted.
    """
    raw, value = _object(raw), _object(value)
    roots = [raw] if raw is value else [raw, value]
    contexts = [context for root in roots for context in
                (root, _object(root.get("metadata")), _object(root.get("trajectory_metadata")))]
    models: list[str] = []
    harness = harness_version = None
    version = raw.get("schema_version")
    if isinstance(version, str) and version.startswith("ATIF"):
        agent = _object(raw.get("agent"))
        steps = raw.get("steps") if isinstance(raw.get("steps"), list) else []
        models = _unique([agent.get("model_name"), *[
            step.get("model_name") for step in steps if isinstance(step, dict)]])
        harness = _name(agent.get("name"))
        harness_version = _name(agent.get("version")) if harness else None

    if not models:
        for context in contexts:
            listed = context.get("models")
            models = _unique(listed) if isinstance(listed, list) else []
            if not models:
                model = next((name for key in MODEL_KEYS if (name := _name(context.get(key)))), None)
                models = [model] if model else []
            if models:
                break

    if not harness:
        for context in contexts:
            for key in HARNESS_KEYS:
                candidate = context.get(key)
                details = _object(candidate)
                harness = _name(candidate) or _name(details.get("name"))
                if harness:
                    harness_version = _name(details.get("version")) or _name(context.get("harness_version"))
                    break
            if harness:
                break

    if not models:
        transcript_models = []
        for root in roots:
            execution = _object(_object(root.get("artifacts")).get("harness_execution"))
            transcript = execution.get("transcript")
            if isinstance(transcript, list):
                transcript_models.extend(_object(_object(entry).get("message")).get("model")
                                         for entry in transcript)
        models = _unique(transcript_models)

    if not harness:
        for root in roots:
            extra_harness = _object(_object(root.get("extra")).get("harness"))
            harness = _name(extra_harness.get("name"))
            if harness:
                harness_version = _name(extra_harness.get("version"))
                break

    # AC execution metrics live on the attempt wrapper, outside ACTF steps.
    # llm_model is the requested runtime model; OpenHands usage.model/model_name
    # can be the internal alias "default", so do not use those as model identity.
    if not models:
        models = _unique([_object(_object(root.get("extra")).get("harness_metrics")).get("llm_model")
                          for root in roots])
    if not harness:
        for root in roots:
            metrics = _object(_object(root.get("extra")).get("harness_metrics"))
            if _object(metrics.get("openhands_metrics")):
                harness = "openhands"
                plan = _object(_object(_object(root.get("meta")).get("plan")).get("harness_plan"))
                harness_version = _name(plan.get("openhands_version"))
                break

    result = {"model": " / ".join(models) if models else None, "models": models,
              "harness": harness, "harness_version": harness_version,
              "source": {"model": "trajectory" if models else "unknown",
                         "harness": "trajectory" if harness else "unknown"}}
    for field, keys in REPORT_KEYS.items():
        known = next((candidate for context in contexts for key in keys
                       if (candidate := _identifier(context.get(key))) and candidate.casefold() not in _UNKNOWN), None)
        if known is not None:
            result[field] = known
            result["source"][field] = "trajectory"
    return result


def normalize_overrides(value: Any) -> list[dict[str, Any]]:
    """Validate user changes; omitted fields retain their automatic values."""
    if not isinstance(value, list) or len(value) > MAX_OVERRIDES:
        raise ValueError("轨迹信息必须是数组，且不能超过 20000 条")
    normalized = []
    identities: set[tuple[str, str]] = set()
    for entry in value:
        if not isinstance(entry, dict) or set(entry) - {"source_file", "record_path", *METADATA_FIELDS}:
            raise ValueError("轨迹信息包含无效字段")
        source_file, record_path = entry.get("source_file"), entry.get("record_path")
        if (not isinstance(source_file, str) or not source_file or len(source_file) > 1800
                or _has_control(source_file) or "\\" in source_file or ":" in source_file
                or any(part in {"", ".", ".."} for part in source_file.split("/"))):
            raise ValueError("轨迹信息的 source_file 必须是有效的相对文件路径")
        pointer = re.sub(r"^line:[1-9][0-9]*(?=/|$)", "", record_path) if isinstance(record_path, str) else None
        if (not isinstance(record_path, str) or len(record_path) > 4096 or _has_control(record_path)
                or (pointer and not pointer.startswith("/")) or re.search(r"~(?![01])", pointer or "")):
            raise ValueError("轨迹信息的 record_path 必须是有效的记录路径")
        if not set(METADATA_FIELDS).intersection(entry):
            raise ValueError("轨迹信息至少需要修改 Model、Harness、Benchmark 或场景")
        identity = source_file, record_path
        if identity in identities:
            raise ValueError("轨迹信息包含重复记录")
        identities.add(identity)
        result: dict[str, Any] = {"source_file": source_file, "record_path": record_path}
        for field in METADATA_FIELDS:
            if field not in entry:
                continue
            name = entry[field]
            if name is not None and (not isinstance(name, str) or _has_control(name)
                                     or len(name.strip()) > MAX_NAME_LENGTH):
                raise ValueError(f"{field} 必须是最多 200 字符的文本，且不能包含控制字符")
            result[field] = name.strip() or None if isinstance(name, str) else None
            if field == "scenario" and not accepts_scenario_override(result[field]):
                raise ValueError("场景必须从提供的选项中选择")
        normalized.append(result)
    return normalized


def apply_metadata_overrides(items: list[dict[str, Any]], overrides: Any) -> list[dict[str, Any]]:
    """Validate every target before applying changes to normalized items in place."""
    overrides = normalize_overrides(overrides)
    targets: dict[tuple[str, str], dict[str, Any]] = {}
    for item in items:
        provenance = item.get("import_provenance", {})
        key = provenance.get("source_file"), provenance.get("record_path")
        if key in targets:
            raise ValueError("轨迹记录路径重复，无法应用轨迹信息")
        targets[key] = item
    for entry in overrides:
        if (entry["source_file"], entry["record_path"]) not in targets:
            raise ValueError(f"轨迹信息对应的记录不存在：{entry['source_file']} ({entry['record_path'] or '根记录'})")
    for entry in overrides:
        item = targets[entry["source_file"], entry["record_path"]]
        metadata = deepcopy(item.get("trajectory_metadata") or extract_metadata(item, item.get("trajectory")))
        for field in METADATA_FIELDS:
            if field not in entry:
                continue
            previous = metadata.get(field)
            metadata[field] = entry[field]
            metadata["source"][field] = "user"
            if field == "model":
                metadata["models"] = [entry[field]] if entry[field] else []
            elif field == "harness" and (not entry[field] or entry[field] != previous):
                # A version read from the old Harness must not describe a new one.
                metadata["harness_version"] = None
        item["trajectory_metadata"] = metadata
    return items
