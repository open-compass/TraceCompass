"""Content-addressed ErrorSpec versions + an active-version overlay.

spec_versions/<error_id>/<version>.json   one immutable version
spec_versions/active.json                  {error_id: version}; absent -> module SPEC

Env:
  SPEC_VERSIONS_DIR  version store root (default: spec_versions)
  SPEC_ACTIVE        alternative active map, e.g. for A/B runs
"""
from __future__ import annotations

import dataclasses
import json
import os
import time
from pathlib import Path
from typing import Any

FIELDS = ("definition", "positive_evidence", "exclusions",
          "closest_alternatives", "required_inputs", "minimal_mode")


_BASE = Path(__file__).resolve().parents[2]
def root() -> Path:
    env = os.getenv("SPEC_VERSIONS_DIR")
    return Path(env) if env else _BASE / "spec_versions"


def active_path() -> Path:
    return Path(os.getenv("SPEC_ACTIVE") or root() / "active.json")


def fields_of(spec: Any) -> dict[str, Any]:
    out = {}
    for f in FIELDS:
        v = getattr(spec, f)
        out[f] = list(v) if isinstance(v, tuple) else v
    return out


def apply(spec: Any, fields: dict[str, Any]) -> Any:
    return dataclasses.replace(spec, **{
        k: tuple(v) if isinstance(v, list) else v
        for k, v in fields.items() if k in FIELDS
    })


def path(error_id: str, version: str) -> Path:
    return root() / error_id / f"{version}.json"


def save(spec: Any, version: str, *, parent: str | None = None, note: str = "") -> Path:
    p = path(spec.error_id, version)
    if p.exists():                                  # immutable: same hash, same content
        return p
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({
        "error_id": spec.error_id, "version": version, "parent": parent,
        "created": time.strftime("%Y-%m-%dT%H:%M:%S"), "note": note,
        "fields": fields_of(spec),
    }, ensure_ascii=False, indent=2))
    return p


def load(error_id: str, version: str) -> dict[str, Any]:
    return json.loads(path(error_id, version).read_text())


def active() -> dict[str, str]:
    p = active_path()
    return json.loads(p.read_text()) if p.exists() else {}


def set_active(error_id: str, version: str | None) -> None:
    m = active()
    if version is None:
        m.pop(error_id, None)
    else:
        if not path(error_id, version).exists():
            raise SystemExit(f"unknown version {error_id}@{version}")
        m[error_id] = version
    p = active_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(m, ensure_ascii=False, indent=2, sort_keys=True))


def resolve(spec: Any) -> Any:
    """Module SPEC with the active version overlaid (if any)."""
    version = active().get(spec.error_id)
    return apply(spec, load(spec.error_id, version)["fields"]) if version else spec


def versions(error_id: str) -> list[dict[str, Any]]:
    d = root() / error_id
    out = []
    for f in d.glob("*.json") if d.is_dir() else ():
        rec = json.loads(f.read_text())
        rec["_mtime"] = f.stat().st_mtime
        out.append(rec)
    return out


def latest(error_id: str) -> str | None:
    """Newest leaf of the parent chain (falls back to newest overall)."""
    recs = versions(error_id)
    if not recs:
        return None
    parents = {r.get("parent") for r in recs}
    leaves = [r for r in recs if r["version"] not in parents] or recs
    return max(leaves, key=lambda r: (r.get("created", ""), r["_mtime"]))["version"]


def set_many(updates: dict[str, str | None]) -> None:
    """Apply several activations with one write."""
    m = active()
    for error_id, version in updates.items():
        if version is None:
            m.pop(error_id, None)
        else:
            m[error_id] = version
    p = active_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(m, ensure_ascii=False, indent=2, sort_keys=True))