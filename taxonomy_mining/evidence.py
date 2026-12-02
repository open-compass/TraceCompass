"""Bounded, in-memory evidence tools. No filesystem or network access."""
from __future__ import annotations

import copy
import json
import re
from typing import Any


HIDDEN_LABEL_KEYS = {
    "analysis", "analyses", "analysis_result", "analysis_results", "analysis_summary", "qualitative_analysis",
    "qualitative_analyzer", "failure_label", "failure_mode_label", "taxonomy_label",
    "human_label", "human_labels", "judge_label", "annotator_feedback", "human_annotations",
}
SECRET_KEYS = {"api_key", "authorization", "auth_token", "access_token", "password", "secret"}
OMISSION_RE = re.compile(r"ANALYZER_ONLY_OMISSION|\.\.\.\s*<truncated\s+\d+\s+chars>\s*\.\.\.", re.I)
POSTHOC_KEYS = {
    "ground_truth", "gold_answer", "reference_answer", "gold_patch", "reference_patch",
    "correct", "task_correct", "score", "scoring", "evaluation", "eval_raw_data",
    "reward_info", "gdpval_ac_pairwise", "expected_deliverables", "metrics",
}
# These wrapper fields may mix grading output and provenance. They are supplied
# separately from the execution record and must never be treated as feedback the
# agent necessarily saw. Keep this one registry shared by readers and validators.
POSTHOC_ROOTS = frozenset(POSTHOC_KEYS | {"meta", "extra", "artifacts"})
CONTEXT_ROOTS = frozenset({
    "query", "question", "prompt", "instructions", "system_prompt", "user_content",
    "status", "error", "trajectory", "trajectory_metadata", "import_provenance",
    # Native TrajectoryAnalyzer identity/provenance fields are original context too. `_source`
    # is recognized by normalized key `source`; resolution keeps the exact key.
    "task_id", "attempt_id", "benchmark", "source", "category", "harness", "model", "run_id",
})
TASK_OUTPUT_ROOTS = frozenset({"final_answer"})


def _key(value: Any) -> str:
    return re.sub(r"[^a-z0-9]+", "_", str(value).strip().casefold()).strip("_")


def redact(value: Any, *, hide_labels: bool = False) -> Any:
    """Return a detached JSON value without credentials or, optionally, prior labels."""
    if isinstance(value, dict):
        return {
            str(k): redact(v, hide_labels=hide_labels)
            for k, v in value.items()
            if _key(k) not in SECRET_KEYS and not _key(k).endswith("_api_key")
            and not (hide_labels and _key(k) in HIDDEN_LABEL_KEYS)
        }
    if isinstance(value, list):
        return [redact(v, hide_labels=hide_labels) for v in value]
    return copy.deepcopy(value)


def pointer_tokens(pointer: str) -> list[str]:
    if not isinstance(pointer, str) or (pointer and not pointer.startswith("/")):
        raise ValueError("pointer must be an RFC 6901 JSON pointer (empty or beginning with /)")
    if not pointer:
        return []
    tokens = pointer.split("/")[1:]
    if any(re.search(r"~(?![01])", token) for token in tokens):
        raise ValueError("invalid JSON pointer escape")
    return [token.replace("~1", "/").replace("~0", "~") for token in tokens]


def resolve_pointer(item: Any, pointer: str) -> Any:
    """Resolve a pointer against the original expanded item, without guessing fields."""
    value = item
    for token in pointer_tokens(pointer):
        if isinstance(value, dict):
            if token not in value:
                raise ValueError(f"JSON pointer key does not exist: {token!r}")
            value = value[token]
        elif isinstance(value, list):
            if not re.fullmatch(r"0|[1-9][0-9]*", token):
                raise ValueError("JSON pointer array index must be a nonnegative integer")
            index = int(token)
            if index >= len(value):
                raise ValueError("JSON pointer array index is out of range")
            value = value[index]
        else:
            raise ValueError("JSON pointer traverses a scalar")
    return value


def validate_raw_pointer(pointer: str) -> None:
    """Reject source fields deliberately hidden from the factual evidence view.

    Normalize decoded tokens exactly as the reader does, so capitalization,
    separators and JSON pointer escaping cannot expose old diagnoses or secrets.
    Prior analysis documents are never exposed by the mining evidence tools.
    """
    for token in pointer_tokens(pointer):
        normalized = _key(token)
        if normalized in HIDDEN_LABEL_KEYS or normalized in SECRET_KEYS or normalized.endswith("_api_key"):
            raise ValueError("historical diagnoses, reader metadata and credentials are not raw evidence")


def raw_evidence_kind(pointer: str) -> str:
    """Classify an allowed original-item pointer, independently of its leaf value.

    This is the shared root-field contract for evidence validation and delivery.
    It does not resolve the pointer or validate a step ID; callers still check
    that the cited field exists and that a step citation names the correct step.
    """
    validate_raw_pointer(pointer)
    tokens = pointer_tokens(pointer)
    if not tokens:
        raise ValueError(f"Evidence must reference an original step, task context, output or evaluation field: {pointer!r}")
    if tokens[:2] == ["trajectory", "steps"]:
        return "step"
    root = _key(tokens[0])
    if root in POSTHOC_ROOTS:
        return "posthoc"
    if root in TASK_OUTPUT_ROOTS:
        return "task_output"
    if root in CONTEXT_ROOTS:
        return "context"
    raise ValueError(f"Evidence must reference an original step, task context, output or evaluation field: {pointer!r}")


def evaluation_material(item: dict[str, Any]) -> dict[str, Any]:
    """Return all existing posthoc root fields, detached and recursively redacted.

    Original keys are retained, so their JSON pointers remain resolvable against
    the source item. No field is synthesized and old TrajectoryAnalyzer analyses are excluded.
    An empty mapping means none of the recognized posthoc roots were present;
    a present null or empty field remains present instead of being invented or
    silently discarded.
    """
    if not isinstance(item, dict):
        raise ValueError("evaluation material requires an original item object")
    return {
        str(key): redact(value, hide_labels=True)
        for key, value in item.items()
        if _key(key) in POSTHOC_ROOTS
    }


def validate_quote(item: Any, pointer: str, quote: str) -> bool:
    """Reject generated omission markers and require a substring of one original string."""
    validate_raw_pointer(pointer)
    if not isinstance(quote, str) or not quote.strip():
        raise ValueError("quote must be nonempty text")
    if OMISSION_RE.search(quote):
        raise ValueError("analyzer omission markers are not original trajectory evidence")
    value = resolve_pointer(item, pointer)
    if not isinstance(value, str) or quote not in value:
        raise ValueError("quote must occur verbatim in the pointed original string")
    return True


def _pointer(parent: str, token: Any) -> str:
    return parent + "/" + str(token).replace("~", "~0").replace("/", "~1")


def is_posthoc_pointer(pointer: str) -> bool:
    # Tools also read taxonomy and generated-artifact documents, whose roots are
    # outside the raw-item contract. They are not posthoc trajectory evidence.
    try:
        return raw_evidence_kind(pointer) == "posthoc"
    except ValueError:
        return False


def _walk(value: Any, pointer: str = ""):
    if isinstance(value, dict):
        for key, child in value.items():
            yield from _walk(child, _pointer(pointer, key))
    elif isinstance(value, list):
        for index, child in enumerate(value):
            yield from _walk(child, _pointer(pointer, index))
    else:
        yield pointer, value


class EvidenceStore:
    """Only documents supplied by the caller are addressable by these tools.

    Document IDs: case:<id>:item, case:<id>:reader_summary, taxonomy, artifact:<key>.
    Item documents hide prior diagnoses recursively. Saved TrajectoryAnalyzer analyses are never
    registered, even if a caller supplies them. Offsets are Unicode character offsets.
    """

    def __init__(self, context: dict[str, Any]):
        self.documents: dict[str, Any] = {}
        self.metadata: dict[str, dict[str, Any]] = {}
        self._reader_items: dict[str, Any] = {}
        for case_id, case in context.get("cases", {}).items():
            if not isinstance(case, dict) or "item" not in case:
                raise ValueError(f"case {case_id!r} requires item")
            item = redact(case["item"], hide_labels=True)
            self._add(f"case:{case_id}:item", item,
                      {"case_id": str(case_id), "kind": "trajectory"})
            summary_id = f"case:{case_id}:reader_summary"
            self._reader_items[summary_id] = item
            self._add(summary_id, {"analysis_only": True, "steps": []},
                      {"case_id": str(case_id), "kind": "analysis_only", "analysis_only": True,
                       "notice": "TrajectoryAnalyzer reader metadata, not runtime evidence. Cite original item fields instead."})
        if "taxonomy" in context:
            self._add("taxonomy", redact(context["taxonomy"]), {"kind": "taxonomy"})
        for name, artifact in context.get("artifacts", {}).items():
            self._add(f"artifact:{name}", redact(artifact), {"kind": "review_artifact"})

    def _add(self, doc_id: str, value: Any, meta: dict[str, Any]) -> None:
        if doc_id in self.documents:
            raise ValueError(f"duplicate evidence document: {doc_id}")
        self.documents[doc_id], self.metadata[doc_id] = value, meta

    def _document(self, doc_id: str) -> Any:
        if doc_id not in self.documents:
            raise ValueError(f"unknown evidence document: {doc_id}")
        if doc_id in self._reader_items:
            # src.analyzers.__init__ imports only base/registry; it does not discover
            # analyzers, create clients or load environment settings.
            from src.analyzers.base import normalize_step_events
            item = self._reader_items.pop(doc_id)
            steps = (item.get("trajectory") or {}).get("steps") or []
            summaries = []
            for index, step in enumerate(steps):
                if not isinstance(step, dict):
                    summaries.append({"step_index": index, "issue": "Step is not an object"})
                    continue
                normalized = normalize_step_events(step, step_index=index)
                summaries.append({
                    "step_index": index, "step_id": step.get("step_id"),
                    "raw_pointer": f"/trajectory/steps/{index}",
                    "call_count": len(normalized["calls"]),
                    "tool_definition_count": len(normalized["schemas"]),
                    "observation_count": len(normalized["observations"]),
                    "unparsed_tool_count": len(normalized["unparsed_tools"]),
                    "mirrors_removed": normalized["mirrors_removed"],
                    "observation_links": normalized["observation_links"],
                    "issues": normalized["issues"],
                })
                # Only this small summary survives; call/observation text is
                # neither duplicated into the document nor used as quote input.
            self.documents[doc_id] = {
                "analysis_only": True, "reader": "src.analyzers.base.normalize_step_events",
                "notice": "Generated reader metadata is not original evidence. inferred/unknown/batch/conflict links are not exact call-observation matches. Cross-field mirrors may be removed; actual same-array and cross-step repetitions remain.",
                "steps": summaries,
            }
        return self.documents[doc_id]

    def evidence_index(self, offset: int = 0, limit: int = 30) -> dict[str, Any]:
        offset, limit = self._page(offset, limit, 100)
        keys = list(self.documents)
        rows = []
        for doc_id in keys[offset:offset + limit]:
            value = self.documents[doc_id]
            row = {"doc_id": doc_id, **self.metadata[doc_id], "type": type(value).__name__}
            if isinstance(value, dict):
                row["keys"] = list(value)[:30]
                trajectory = value.get("trajectory")
                if isinstance(trajectory, dict) and isinstance(trajectory.get("steps"), list):
                    row["step_count"] = len(trajectory["steps"])
            elif isinstance(value, list):
                row["length"] = len(value)
            rows.append(row)
        return {"documents": rows, "total": len(keys),
                "next_offset": offset + len(rows) if offset + len(rows) < len(keys) else None,
                "evidence_policy": "Prior labels are hidden in item documents. Scoring/ground truth are posthoc, not agent-visible observations. Tool pagination metadata is not trajectory evidence."}

    @staticmethod
    def _page(offset: int, limit: int, cap: int) -> tuple[int, int]:
        if isinstance(offset, bool) or not isinstance(offset, int) or offset < 0:
            raise ValueError("offset must be a nonnegative integer")
        if isinstance(limit, bool) or not isinstance(limit, int) or limit <= 0:
            raise ValueError("limit must be a positive integer")
        return offset, min(limit, cap)

    def read(self, doc_id: str, pointer: str = "", offset: int = 0,
             limit: int = 4000) -> dict[str, Any]:
        offset, limit = self._page(offset, limit, 12000)
        value = resolve_pointer(self._document(doc_id), pointer)
        is_text = isinstance(value, str)
        text = value if is_text else json.dumps(value, ensure_ascii=False, allow_nan=False)
        page = text[offset:offset + limit]
        # An ancestor read may mix execution evidence with posthoc scoring.
        posthoc_paths = []
        for suffix, _ in _walk(value):
            absolute = pointer + suffix
            if is_posthoc_pointer(absolute) and absolute not in posthoc_paths:
                posthoc_paths.append(absolute)
                if len(posthoc_paths) >= 20:
                    break
        return {"doc_id": doc_id, "pointer": pointer, **self.metadata[doc_id],
                "encoding": "text" if is_text else "json", "content": page,
                "value_type": ("string" if is_text else "object" if isinstance(value, dict)
                               else "array" if isinstance(value, list) else "scalar"),
                "citation_hint": ("Use quote with an exact substring of this original string."
                                  if is_text else "Container serialization is not quotable evidence; inspect and cite original leaf fields."
                                  if isinstance(value, (dict, list)) else "Use value with the exact original numeric/boolean/null scalar."),
                "offset_unit": "unicode_characters",
                "offset": offset, "returned_chars": len(page), "total_chars": len(text),
                "next_offset": offset + len(page) if offset + len(page) < len(text) else None,
                "evidence_kind": "posthoc" if is_posthoc_pointer(pointer) else ("mixed" if posthoc_paths else self.metadata[doc_id]["kind"]),
                "posthoc_paths": posthoc_paths,
                "contains_analyzer_omission_marker": bool(OMISSION_RE.search(page)),
                "pagination_is_not_source_content": True}

    def search(self, query: str, doc_id: str | None = None, limit: int = 10,
               offset: int = 0) -> dict[str, Any]:
        if not isinstance(query, str) or not query.strip():
            raise ValueError("query must be nonempty text")
        offset, limit = self._page(offset, limit, 30)
        docs = [doc_id] if doc_id is not None else list(self.documents)
        pattern = re.compile(re.escape(query), re.IGNORECASE)
        rows: list[dict[str, Any]] = []
        skipped = 0
        for key in docs:
            for pointer, value in _walk(self._document(key)):
                text = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
                match = pattern.search(text)
                if match is None:
                    continue
                pos = match.start()
                if skipped < offset:
                    skipped += 1
                    continue
                if len(rows) >= limit:
                    return {"matches": rows, "next_offset": offset + len(rows)}
                start = max(0, pos - 100)
                rows.append({"doc_id": key, "pointer": pointer, "text_offset": start,
                             "snippet": text[start:start + 500],
                              "evidence_kind": "posthoc" if is_posthoc_pointer(pointer) else self.metadata[key]["kind"],
                             "contains_analyzer_omission_marker": bool(OMISSION_RE.search(text[start:start + 500]))})
        return {"matches": rows, "next_offset": None}

    def call(self, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        methods = {"evidence_index": self.evidence_index, "evidence_read": self.read,
                   "evidence_search": self.search}
        if name not in methods:
            raise ValueError(f"unknown evidence tool: {name}")
        return methods[name](**arguments)


def _tool(name: str, description: str, properties: dict[str, Any], required=()) -> dict[str, Any]:
    return {"type": "function", "name": name, "description": description, "strict": False,
            "parameters": {"type": "object", "properties": properties,
                           "required": list(required), "additionalProperties": False}}


TOOLS = [
    _tool("evidence_index", "List available evidence documents and small metadata previews; page with offset.",
          {"offset": {"type": "integer"}, "limit": {"type": "integer"}}),
    _tool("evidence_read", "Read a field at a JSON pointer. offset and limit are Unicode CHARACTER counts, never steps/items; use limit=12000 for large fields and follow next_offset until null. Objects/arrays are serialized for browsing only: quotes must cite an actual original string leaf, not a serialized container. Numeric/boolean/null leaves use value. Posthoc scoring is marked.",
          {"doc_id": {"type": "string"}, "pointer": {"type": "string"},
           "offset": {"type": "integer", "description": "Unicode character offset; default 0."},
           "limit": {"type": "integer", "description": "Maximum Unicode characters returned; default 4000, cap 12000. Not an item count."}}, ("doc_id",)),
    _tool("evidence_search", "Search literal text in supplied evidence. Returns original field pointers and bounded snippets, not semantic judgments.",
          {"query": {"type": "string"}, "doc_id": {"type": "string"},
           "limit": {"type": "integer"}, "offset": {"type": "integer"}}, ("query",)),
]
