"""Job records and local worker workspaces behind replaceable storage interfaces.

The worker still requires a stable local directory. A future remote adapter is
responsible for materializing that directory and publishing its outputs; this
module implements SQLite and local filesystem storage only.
"""

from __future__ import annotations

from contextlib import closing
from copy import deepcopy
import json
from pathlib import Path
import re
import shutil
import sqlite3
from typing import Any, Protocol
import unicodedata


LOCAL_OWNER_ID = "local"
_IMMUTABLE_FIELDS = ("owner_id", "upload_id", "storage_key")


def _identifier(value: Any, field: str) -> str:
    if (not isinstance(value, str) or not value or value != value.strip() or len(value) > 256
            or any(unicodedata.category(char) in {"Cc", "Cs"} for char in value)):
        raise ValueError(f"{field} must be a nonempty identifier without whitespace padding or control characters")
    return value


def normalize_job(job: dict) -> dict:
    """Copy a job and fill identity fields omitted by older local records."""
    if not isinstance(job, dict):
        raise ValueError("job must be an object")
    result = deepcopy(job)
    job_id = _identifier(result.get("id"), "id")
    result.setdefault("owner_id", LOCAL_OWNER_ID)
    result.setdefault("upload_id", job_id)
    result.setdefault("storage_key", job_id)
    for field in _IMMUTABLE_FIELDS:
        _identifier(result[field], field)
    return result


class JobRepository(Protocol):
    """Persist job records; ownership filtering belongs in the repository."""

    def save(self, job: dict) -> None: ...

    def get(self, job_id: str, *, owner_id: str | None = None) -> dict | None:
        """Use owner_id=None only for trusted internal management."""
        ...

    def latest(self, *, owner_id: str) -> dict | None: ...

    def all(self) -> list[dict]:
        """Read all records for single-process startup recovery."""
        ...


class SQLiteJobRepository:
    def __init__(self, path: Path):
        self.path = Path(path).resolve()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            # Explicit BEGIN also makes schema changes transactional. Older
            # installations have only (id, data), with folders at root / id.
            db.execute("BEGIN IMMEDIATE")
            db.execute("CREATE TABLE IF NOT EXISTS jobs "
                       "(id TEXT PRIMARY KEY, data TEXT NOT NULL, owner_id TEXT NOT NULL DEFAULT 'local')")
            columns = {row[1] for row in db.execute("PRAGMA table_info(jobs)")}
            legacy = "owner_id" not in columns
            if legacy:
                db.execute("ALTER TABLE jobs ADD COLUMN owner_id TEXT NOT NULL DEFAULT 'local'")
            for job_id, raw, owner_id in db.execute("SELECT id, data, owner_id FROM jobs").fetchall():
                original = json.loads(raw)
                if not isinstance(original, dict):
                    raise ValueError("stored job must be an object")
                job = deepcopy(original)
                if legacy:
                    job["owner_id"] = LOCAL_OWNER_ID
                job = self._decode((job_id, json.dumps(job, ensure_ascii=False), owner_id))
                if job != original:
                    db.execute("UPDATE jobs SET data=?, owner_id=? WHERE id=?",
                               (self._encode(job), job["owner_id"], job_id))

    @staticmethod
    def _encode(job: dict) -> str:
        return json.dumps(job, ensure_ascii=False, allow_nan=False)

    @staticmethod
    def _decode(row: tuple) -> dict:
        job_id, raw, owner_id = row
        job = json.loads(raw)
        if not isinstance(job, dict):
            raise ValueError("stored job must be an object")
        if "id" in job and job["id"] != job_id:
            raise ValueError("stored job id does not match its repository key")
        if "owner_id" in job and job["owner_id"] != owner_id:
            raise ValueError("stored job owner_id does not match its repository owner")
        return normalize_job({**job, "id": job_id, "owner_id": owner_id})

    def save(self, job: dict) -> None:
        job = normalize_job(job)
        encoded = self._encode(job)
        with closing(sqlite3.connect(self.path)) as db, db:
            # Lock across the immutable-field check and write, including calls
            # from another repository instance in the same local application.
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT id, data, owner_id FROM jobs WHERE id=?", (job["id"],)).fetchone()
            if row is not None:
                original = self._decode(row)
                for field in _IMMUTABLE_FIELDS:
                    if job[field] != original[field]:
                        raise ValueError(f"cannot change an existing job's {field}")
            # UPDATE preserves rowid, so resuming an old job does not reorder
            # the latest-upload entry. Never use INSERT OR REPLACE here.
            db.execute("INSERT INTO jobs (id, data, owner_id) VALUES (?, ?, ?) "
                       "ON CONFLICT(id) DO UPDATE SET data=excluded.data",
                       (job["id"], encoded, job["owner_id"]))

    def get(self, job_id: str, *, owner_id: str | None = None) -> dict | None:
        _identifier(job_id, "id")
        with closing(sqlite3.connect(self.path)) as db:
            if owner_id is None:
                row = db.execute("SELECT id, data, owner_id FROM jobs WHERE id=?", (job_id,)).fetchone()
            else:
                _identifier(owner_id, "owner_id")
                row = db.execute("SELECT id, data, owner_id FROM jobs WHERE id=? AND owner_id=?",
                                 (job_id, owner_id)).fetchone()
        return self._decode(row) if row is not None else None

    def latest(self, *, owner_id: str) -> dict | None:
        _identifier(owner_id, "owner_id")
        with closing(sqlite3.connect(self.path)) as db:
            row = db.execute("SELECT id, data, owner_id FROM jobs WHERE owner_id=? ORDER BY rowid DESC LIMIT 1",
                             (owner_id,)).fetchone()
        return self._decode(row) if row is not None else None

    def all(self) -> list[dict]:
        with closing(sqlite3.connect(self.path)) as db:
            rows = db.execute("SELECT id, data, owner_id FROM jobs ORDER BY rowid").fetchall()
        return [self._decode(row) for row in rows]


class JobStorage(Protocol):
    """Local worker workspace adapter, including any future remote staging.

    Implementations must return a stable, materialized local Path to the worker.
    Remote implementations would upload completed outputs in publish().
    """

    def create(self, storage_key: str) -> Path: ...

    def workspace(self, storage_key: str) -> Path: ...

    def publish(self, storage_key: str) -> None: ...

    def discard(self, storage_key: str) -> None: ...


class LocalJobStorage:
    def __init__(self, root: Path):
        self.root = Path(root).resolve()
        self.root.mkdir(parents=True, exist_ok=True)

    def workspace(self, storage_key: str) -> Path:
        if not isinstance(storage_key, str) or not re.fullmatch(r"[0-9a-f]{32}", storage_key):
            raise ValueError("storage_key must contain exactly 32 lowercase hexadecimal characters")
        expected = self.root / storage_key
        try:
            resolved = expected.resolve()
            stable_root = self.root.resolve() == self.root
        except (OSError, RuntimeError) as error:
            raise ValueError("job workspace cannot be resolved safely") from error
        # Equality rejects links to a different task inside root as well as
        # escapes outside root. Explicit symlink rejection includes broken links.
        if (not stable_root or expected.is_symlink() or resolved != expected
                or resolved.parent != self.root or resolved == self.root):
            raise ValueError("job workspace must remain at its own directory inside the storage root")
        return resolved

    def create(self, storage_key: str) -> Path:
        workspace = self.workspace(storage_key)
        workspace.mkdir(exist_ok=False)
        return workspace

    def publish(self, storage_key: str) -> None:
        # Local outputs already reside in their published location.
        self.workspace(storage_key)

    def discard(self, storage_key: str) -> None:
        workspace = self.workspace(storage_key)
        if not workspace.exists():
            return
        if not workspace.is_dir():
            raise ValueError("only a job workspace directory can be discarded")
        # Resolve and validate the exact absolute target immediately before the
        # recursive operation; never delete root or a link to another task.
        if self.workspace(storage_key) != workspace:
            raise ValueError("job workspace changed while preparing to discard it")
        from .paths import filesystem_path
        shutil.rmtree(filesystem_path(workspace))
