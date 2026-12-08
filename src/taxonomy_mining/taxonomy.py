"""Read taxonomy declarations with AST only; never import analyzer modules."""
from __future__ import annotations

import ast
from copy import deepcopy
import hashlib
import json
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "ta-taxonomy-v1"
_REQUIRED = {"error_id", "name_en", "name_zh", "interaction", "fault_side", "scope",
             "definition", "positive_evidence", "exclusions"}
_ROUTE_DEFAULTS = {"base": 0.5, "requires": [], "any_of": [], "boosts": [],
                   "excludes": [], "weight": 0.2, "always": False}
_DEFAULTS = {"closest_alternatives": [], "required_inputs": [], "minimal_mode": False,
             "phase": "", "ability": "", "route": _ROUTE_DEFAULTS}


def _json_value(value: Any) -> Any:
    if isinstance(value, tuple):
        return [_json_value(item) for item in value]
    if isinstance(value, list):
        return [_json_value(item) for item in value]
    if isinstance(value, dict):
        return {key: _json_value(item) for key, item in value.items()}
    return value


def _literal(node: ast.AST, constants: dict[str, Any]) -> Any:
    if isinstance(node, ast.Name) and node.id in constants:
        return deepcopy(constants[node.id])
    return _json_value(ast.literal_eval(node))


def _route(node: ast.AST, constants: dict[str, Any]) -> dict | None:
    if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Name) or node.func.id != "RouteRule" or node.args:
        return None
    result = deepcopy(_ROUTE_DEFAULTS)
    try:
        for keyword in node.keywords:
            if keyword.arg is None:
                return None
            result[keyword.arg] = _literal(keyword.value, constants)
    except (ValueError, TypeError):
        return None
    return result


def _hash(schema_version: str, specs: list[dict]) -> str:
    payload = {"schema_version": schema_version, "specs": specs}
    encoded = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def _validate_specs(specs: Any) -> None:
    if not isinstance(specs, list) or not specs:
        raise ValueError("Taxonomy specs must be a nonempty array")
    ids = set()
    for spec in specs:
        if not isinstance(spec, dict) or not _REQUIRED.issubset(spec):
            raise ValueError("Taxonomy entry is missing required ErrorSpec fields")
        error_id = spec["error_id"]
        if not isinstance(error_id, str) or not error_id or error_id in ids:
            raise ValueError(f"Invalid or duplicate taxonomy error_id: {error_id!r}")
        ids.add(error_id)
        for key in ("name_en", "name_zh", "interaction", "fault_side", "scope", "definition"):
            if not isinstance(spec[key], str) or not spec[key]:
                raise ValueError(f"{error_id}.{key} must be a nonempty string")
        if spec["scope"] not in {"step", "task"}:
            raise ValueError(f"{error_id}.scope must be step or task")
        for key in ("positive_evidence", "exclusions", "closest_alternatives", "required_inputs"):
            if not isinstance(spec.get(key), list) or any(not isinstance(value, str) for value in spec[key]):
                raise ValueError(f"{error_id}.{key} must be a string array")
        if type(spec.get("minimal_mode")) is not bool:
            raise ValueError(f"{error_id}.minimal_mode must be boolean")
        for key in ("phase", "ability"):
            if not isinstance(spec.get(key), str):
                raise ValueError(f"{error_id}.{key} must be a string")
        if spec.get("route") is not None and not isinstance(spec["route"], dict):
            raise ValueError(f"{error_id}.route must be an object or null")


def snapshot_taxonomy(source_root: Path) -> dict:
    root = Path(source_root)
    options = [root / "src" / "analyzers", root / "analyzers", root]
    directory = next((path for path in options if (path / "error_spec.py").is_file()), None)
    if directory is None:
        raise ValueError(f"Cannot locate src/analyzers/error_spec.py under {source_root}")
    specs = []
    for path in sorted(directory.rglob("*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"), filename=str(path))
        constants: dict[str, Any] = {}
        for statement in tree.body:
            if not isinstance(statement, (ast.Assign, ast.AnnAssign)):
                continue
            targets = statement.targets if isinstance(statement, ast.Assign) else [statement.target]
            names = [target.id for target in targets if isinstance(target, ast.Name)]
            value = statement.value
            if value is None:
                continue
            if "SPEC" in names:
                if (not isinstance(value, ast.Call) or not isinstance(value.func, ast.Name)
                        or value.func.id != "ErrorSpec"):
                    raise ValueError(f"Cannot statically read SPEC declaration: {path}")
                if value.args:
                    raise ValueError(f"Positional ErrorSpec arguments cannot be snapshotted: {path}")
                spec = deepcopy(_DEFAULTS)
                for keyword in value.keywords:
                    if keyword.arg is None:
                        raise ValueError(f"Dynamic ErrorSpec keywords cannot be snapshotted: {path}")
                    try:
                        spec[keyword.arg] = (_route(keyword.value, constants) if keyword.arg == "route"
                                             else _literal(keyword.value, constants))
                    except (ValueError, TypeError) as exc:
                        raise ValueError(f"Cannot statically read {path}:{keyword.value.lineno} field {keyword.arg}") from exc
                specs.append(spec)
            else:
                try:
                    constant = _literal(value, constants)
                except (ValueError, TypeError):
                    continue
                for name in names:
                    constants[name] = constant
    specs.sort(key=lambda spec: spec.get("error_id", ""))
    _validate_specs(specs)
    return {"schema_version": SCHEMA_VERSION, "hash": _hash(SCHEMA_VERSION, specs), "specs": specs}


def load_snapshot(path: Path) -> dict:
    snapshot = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    if not isinstance(snapshot, dict) or snapshot.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"Unsupported taxonomy snapshot schema: {path}")
    _validate_specs(snapshot.get("specs"))
    if snapshot.get("hash") != _hash(snapshot["schema_version"], snapshot["specs"]):
        raise ValueError(f"Taxonomy snapshot hash mismatch: {path}")
    return snapshot
