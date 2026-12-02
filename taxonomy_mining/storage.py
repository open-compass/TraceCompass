"""Versioned, atomic stage artifacts. No model or TrajectoryAnalyzer engine imports."""
from __future__ import annotations

import hashlib
import json
import os
import tempfile
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def digest(value: Any) -> str:
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False,
                                     separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    fd, temporary = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(content)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def implementation_hash() -> str:
    root = Path(__file__).parent
    files = list(root.glob("*.py")) + [root.parent / "src" / "analyzers" / "base.py"]
    # The shared TrajectoryAnalyzer reader affects the evidence shown to the model even when
    # taxonomy definitions and this package remain unchanged.
    return digest({p.relative_to(root.parent).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in sorted(files)})


@contextmanager
def run_lock(run_dir: Path):
    """One coordinator writes a run. A stale lock is deliberately never stolen."""
    run_dir.mkdir(parents=True, exist_ok=True)
    lock = run_dir / ".mining.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
    except FileExistsError as exc:
        raise RuntimeError(f"Run is locked: {lock}. If its process has exited, remove this lock before resuming.") from exc
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as out:
            out.write(json.dumps({"pid": os.getpid(), "created_at": utc_now()}))
        yield
    finally:
        lock.unlink(missing_ok=True)


def artifact_path(run_dir: Path, stage: str, key: str) -> Path:
    # Never interpret model or source IDs as paths.
    return run_dir / "stages" / stage / (digest(key)[:32] + ".json")


def cached(path: Path, fingerprint: str) -> dict | None:
    try:
        value = read_json(path)
        if (value.get("status") == "succeeded" and value.get("fingerprint") == fingerprint
                and value.get("value_hash") == digest(value["value"])):
            return value
    except (OSError, ValueError, TypeError, KeyError, AttributeError):
        pass
    return None


async def stage_call(run_dir: Path, stage: str, key: str, fingerprint: str,
                     callback, trace=lambda: [], force: bool = False) -> dict:
    path = artifact_path(run_dir, stage, key)
    previous = None if force else cached(path, fingerprint)
    if previous is not None:
        return previous
    record = {"schema_version": "ta-mining-stage-v1", "stage": stage, "key": key,
              "fingerprint": fingerprint, "status": "running", "started_at": utc_now()}
    atomic_json(path, record)
    try:
        result = await callback()
        record.update(status="succeeded", value=result, value_hash=digest(result))
    except Exception as exc:
        record.update(status="failed", error={"type": type(exc).__name__, "message": str(exc)})
        raise
    finally:
        record.update(finished_at=utc_now(), trace=trace())
        atomic_json(path, record)
    return record
