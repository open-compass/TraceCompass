"""Read completed trajectory results without loading or running the analyzer engine."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
from typing import Any


RESULT_ID = re.compile(r"[a-f0-9]{64}")


class ResultNotReady(ValueError):
    pass


def _read_json(path: Path) -> Any:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ResultNotReady("轨迹结果暂不可读取，请稍后重试") from exc


def _analyzers(folder: Path) -> list[str]:
    settings = _read_json(folder / "settings.json")
    names = settings.get("analyzers") if isinstance(settings, dict) else None
    if not isinstance(names, list) or not names or any(not isinstance(name, str) for name in names):
        raise ResultNotReady("任务的分析设置暂不可读取")
    return names


def _complete(row: Any, analyzers: list[str]) -> bool:
    if (not isinstance(row, dict) or not isinstance(row.get("task_id"), str)
            or not isinstance(row.get("attempt_id"), str)
            or not isinstance(row.get("analysis_result"), dict)):
        return False
    routing = row.get("routing")
    selected = analyzers if routing is None else routing.get("selected") if isinstance(routing, dict) else None
    # Errors remain the engine's original result objects. Complete means every
    # selected call ended, including calls with details.analyzer_error.
    return (isinstance(selected, list)
            and all(isinstance(name, str) and isinstance(row["analysis_result"].get(name), dict)
                    for name in selected))


def _identity(row: dict) -> str:
    return hashlib.sha256(json.dumps([row["task_id"], row["attempt_id"]],
                                     ensure_ascii=False).encode("utf-8")).hexdigest()


def _final_rows(folder: Path, terminal: bool) -> list:
    path = folder / "analysis_results.json"
    if not terminal or not path.is_file():
        return []
    rows = _read_json(path)
    if not isinstance(rows, list):
        raise ResultNotReady("轨迹结果暂不可读取，请稍后重试")
    return rows


def _completed_rows(folder: Path, *, terminal: bool):
    analyzers = _analyzers(folder)
    identities = set()
    for path in sorted((folder / "checkpoint").glob("*.json")):
        if not RESULT_ID.fullmatch(path.stem):
            continue
        row = _read_json(path)
        if (not isinstance(row, dict) or row.get("identity_hash") != path.stem
                or not _complete(row, analyzers)):
            continue
        identities.add((row["task_id"], row["attempt_id"]))
        yield path.stem, row
    # Zero-selected trajectories never create a checkpoint shard. Legacy jobs
    # may also only have the final artifact; use it only after execution ends.
    for row in _final_rows(folder, terminal):
        if not _complete(row, analyzers):
            continue
        identity = (row["task_id"], row["attempt_id"])
        if identity not in identities:
            identities.add(identity)
            yield _identity(row), row


def list_results(folder: Path, *, terminal: bool) -> dict:
    items = [{"id": result_id, "task_id": row["task_id"], "attempt_id": row["attempt_id"]}
             for result_id, row in _completed_rows(folder, terminal=terminal)]
    return {"items": items, "total": len(items)}


def read_completed_results(folder: Path, *, terminal: bool) -> list[dict]:
    """Read the report input as one array, preserving the analyzer result format."""
    return [{key: value for key, value in row.items() if key != "identity_hash"}
            for _, row in _completed_rows(folder, terminal=terminal)]


def read_result_snapshot(folder: Path) -> list[dict]:
    """Export the newest saved calls, including partially analyzed trajectories.

    The caller must hold execution_snapshot until its archive is built. Final
    rows fill trajectories without shards, never overwrite a newer shard.
    """
    rows = {}
    for row in _final_rows(folder, terminal=True):
        if (not isinstance(row, dict) or not isinstance(row.get("task_id"), str)
                or not isinstance(row.get("attempt_id"), str)
                or not isinstance(row.get("analysis_result"), dict)):
            raise ResultNotReady("轨迹结果暂不可读取，请稍后重试")
        rows[(row["task_id"], row["attempt_id"])] = row
    shards = []
    for path in sorted((folder / "checkpoint").glob("*.json")):
        if not RESULT_ID.fullmatch(path.stem):
            continue
        row = _read_json(path)
        if (not isinstance(row, dict) or row.get("identity_hash") != path.stem
                or not isinstance(row.get("task_id"), str)
                or not isinstance(row.get("attempt_id"), str)
                or not isinstance(row.get("analysis_result"), dict)
                or any(not isinstance(result, dict) for result in row["analysis_result"].values())):
            raise ResultNotReady("检查点暂不可读取，请稍后重试")
        rows.pop((row["task_id"], row["attempt_id"]), None)
        shards.append(row)
    if not rows and not shards and not (folder / "analysis_results.json").is_file():
        raise ResultNotReady("没有可下载的分析结果")
    return [{key: value for key, value in row.items() if key != "identity_hash"}
            for row in [*shards, *rows.values()]]


def get_result(folder: Path, result_id: str, *, terminal: bool) -> dict:
    if not RESULT_ID.fullmatch(result_id):
        raise FileNotFoundError("轨迹结果不存在")
    analyzers = _analyzers(folder)
    path = folder / "checkpoint" / f"{result_id}.json"
    if path.is_file():
        row = _read_json(path)
        if not isinstance(row, dict) or row.get("identity_hash") != result_id:
            raise ResultNotReady("轨迹结果暂不可读取，请稍后重试")
        if not _complete(row, analyzers):
            raise ResultNotReady("这条轨迹尚未分析完成")
        return {key: value for key, value in row.items() if key != "identity_hash"}
    for row in _final_rows(folder, terminal):
        if (isinstance(row, dict) and isinstance(row.get("task_id"), str)
                and isinstance(row.get("attempt_id"), str) and _identity(row) == result_id):
            if not _complete(row, analyzers):
                raise ResultNotReady("这条轨迹尚未分析完成")
            return {key: value for key, value in row.items() if key != "identity_hash"}
    raise FileNotFoundError("轨迹结果不存在")
