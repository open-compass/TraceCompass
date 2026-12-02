from __future__ import annotations

from abc import ABC, abstractmethod
from copy import deepcopy
from dataclasses import dataclass, field, asdict
from typing import Any, Mapping


@dataclass
class AnalyzerResult:
    is_badcase: bool | None = None
    details: dict[str, Any] = field(default_factory=dict)
    score: float | None = None

    def to_dict(self) -> dict[str, Any]:
        return {k: v for k, v in asdict(self).items() if v is not None or k != "score"}


class BaseAnalyzer(ABC):
    """One analyzer consumes one normalized attempt and returns one result."""

    name: str | None = None
    prompt_version: str = "current"

    @property
    def analyzer_name(self) -> str:
        return self.name or self.__class__.__name__

    def analyze_sync(self, item: Mapping[str, Any]) -> AnalyzerResult:
        import asyncio
        return asyncio.run(self.analyze(item))

    @abstractmethod
    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        raise NotImplementedError


BODY_FIELDS = ("content", "text", "aggregated_output", "output", "stdout", "stderr", "result", "body")


def as_list(value: Any) -> list:
    return [] if value is None else value if isinstance(value, list) else [value]


def first_present(mapping: Mapping, keys: tuple[str, ...]) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None and mapping[key] != "":
            return mapping[key]
    return None


def same_value(left: Any, right: Any) -> bool:
    """Compare JSON values without equating false/zero or int/float values."""
    if type(left) is not type(right):
        return False
    if isinstance(left, Mapping):
        return left.keys() == right.keys() and all(same_value(value, right[key]) for key, value in left.items())
    if isinstance(left, list):
        return len(left) == len(right) and all(same_value(a, b) for a, b in zip(left, right))
    return left == right


def is_tool_schema(entry: Any) -> bool:
    if not isinstance(entry, Mapping):
        return False
    function = entry.get("function")
    if isinstance(function, Mapping):
        if "arguments" in function:
            return False
        if "parameters" in function or "description" in function:
            return True
    if "parameters" in entry or "input_schema" in entry:
        return True
    return "description" in entry and not any(key in entry for key in ("arguments", "command", "input", "keystrokes", "changes"))


def call_name(call: Any) -> str:
    if not isinstance(call, Mapping):
        return ""
    function = call.get("function")
    function = function if isinstance(function, Mapping) else {}
    name = first_present(function, ("name",)) or first_present(call, ("name", "toolName"))
    if name is None and call.get("type") not in (None, "function", "tool_call"):
        name = call["type"]
    return str(name) if name is not None else ""


def call_id(call: Any) -> str | None:
    value = first_present(call, ("id", "tool_call_id", "call_id")) if isinstance(call, Mapping) else None
    return str(value) if value is not None else None


def is_tool_call(entry: Any) -> bool:
    if not isinstance(entry, Mapping) or is_tool_schema(entry):
        return False
    function = entry.get("function")
    return bool(
        isinstance(function, Mapping) and "arguments" in function
        or any(key in entry for key in ("arguments", "command", "input", "keystrokes", "changes"))
        or call_id(entry) is not None and call_name(entry)
    )


def normalize_observation(observation: Any) -> Any:
    """Add analysis-time aliases to a copy; retain all recorded field values.

    These aliases are a reader convenience, not an ACTF storage schema. Even
    empty/null source fields stay intact; all other body fields remain visible.
    """
    if not isinstance(observation, Mapping):
        return deepcopy(observation)
    result = deepcopy(dict(observation))
    if "content" not in result:
        value = first_present(observation, BODY_FIELDS)
        if value is not None:
            result["content"] = deepcopy(value)
    if "name" not in result:
        name = observation.get("toolName")
        names = observation.get("tool_names")
        if not name and isinstance(names, list) and len(names) == 1 and isinstance(names[0], str):
            name = names[0]
        if name:
            result["name"] = name
    if "exit_code" not in result and observation.get("returncode") is not None:
        result["exit_code"] = observation["returncode"]
    if "is_error" not in result and "isError" in observation:
        result["is_error"] = observation["isError"]
    if "tool_call_id" not in result:
        reference = first_present(observation, ("source_call_id", "toolCallId", "tool_use_id"))
        if reference is not None:
            result["tool_call_id"] = reference
    return result


def normalize_step_events(step: Mapping, *, step_index: int = 0) -> dict:
    """Separate definitions/calls; merge only equal cross-field calls with IDs.

    Complete equal cross-field arrays are the historical AC mirror layout.
    Same-array and cross-step repeats survive. Partial matches need equal IDs.
    Conflicts and unparsed legacy objects survive; no execution IDs are made up.
    """
    prefix = f"trajectory.steps[{step_index}]"
    assistant = step.get("assistant_content")
    assistant = assistant if isinstance(assistant, Mapping) else {}
    primary = as_list(assistant.get("tool_calls"))
    calls = deepcopy(primary)
    schemas, unparsed, issues = [], [], []
    paired: set[int] = set()
    mirrors = 0
    raw_tools = as_list(step.get("tools"))
    complete_mirror = bool(primary) and same_value(raw_tools, primary) and all(is_tool_call(entry) for entry in raw_tools)
    for index, entry in enumerate(raw_tools):
        location = f"{prefix}.tools[{index}]"
        if is_tool_schema(entry):
            schemas.append(deepcopy(entry))
        elif is_tool_call(entry):
            identity = call_id(entry)
            matched = index if complete_mirror else next((i for i, previous in enumerate(primary)
                            if i not in paired and identity is not None
                            and call_id(previous) == identity and same_value(previous, entry)), None)
            if matched is not None:
                paired.add(matched)
                mirrors += 1
            else:
                if identity is not None and any(call_id(previous) == identity for previous in primary):
                    issues.append({"source_field": location, "issue": "Conflicting or repeated call ID; both records retained."})
                calls.append(deepcopy(entry))
        else:
            unparsed.append({"source_field": location, "value": deepcopy(entry)})
    for entry in as_list(step.get("tool_definitions")):
        schemas.append(deepcopy(entry))
    for entry in as_list(step.get("legacy_tools")):
        unparsed.append(deepcopy(entry))

    observations = [normalize_observation(entry) for entry in as_list(step.get("observation"))]
    links = []
    for index, entry in enumerate(observations):
        references = {str(entry[key]) for key in ("tool_call_id", "source_call_id", "toolCallId", "tool_use_id")
                      if isinstance(entry, Mapping) and key in entry and entry[key] is not None and entry[key] != ""}
        # A feedback record's own `id` need not identify the tool execution.
        ref = first_present(entry, ("tool_call_id", "source_call_id", "toolCallId", "tool_use_id")) if isinstance(entry, Mapping) else None
        candidates = [i for i, call in enumerate(calls) if ref is not None and call_id(call) == str(ref)]
        if len(references) > 1:
            state = "conflict"
            candidates = [i for i, call in enumerate(calls) if call_id(call) in references]
        elif len(candidates) == 1:
            state = "exact"
            matched_name = call_name(calls[candidates[0]])
            if isinstance(entry, dict):
                recorded_name = entry.get("name")
                if recorded_name and matched_name and recorded_name != matched_name:
                    state = "conflict"
                elif "name" not in entry and matched_name:
                    entry["name"] = matched_name
        elif candidates:
            state = "conflict"
        elif ref is not None:
            state = "unknown"
        elif isinstance(entry, Mapping) and isinstance(entry.get("tool_names"), list) and len(entry["tool_names"]) > 1:
            state = "batch"
        elif len(calls) == 1 and len(observations) == 1:
            name = entry.get("name") if isinstance(entry, Mapping) else None
            if name and call_name(calls[0]) and name != call_name(calls[0]):
                state = "conflict"
            else:
                state, candidates = "inferred", [0]
        else:
            state = "unknown"
        links.append({"observation_index": index, "state": state, "call_indices": candidates})
    return {"calls": calls, "schemas": schemas, "observations": observations,
            "observation_links": links, "unparsed_tools": unparsed,
            "mirrors_removed": mirrors, "issues": issues}
