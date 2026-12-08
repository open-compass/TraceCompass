"""Validate taxonomy events and proposals against original evidence and type IDs."""
from __future__ import annotations

from typing import Any

from .evidence import pointer_tokens, raw_evidence_kind, resolve_pointer, validate_quote


class MiningValidationError(ValueError):
    pass


def require(condition: bool, message: str) -> None:
    if not condition:
        raise MiningValidationError(message)


def text(value: Any, name: str) -> str:
    require(isinstance(value, str) and bool(value.strip()), f"{name} must be nonempty text")
    return value.strip()


def sequence(value: Any, name: str) -> list:
    require(isinstance(value, list), f"{name} must be a list")
    return value


def choice(value: Any, name: str, allowed: set[str]) -> str:
    value = text(value, name)
    require(value in allowed, f"Invalid {name}")
    return value


def ids(snapshot: dict) -> set[str]:
    return {s["error_id"] for s in snapshot["specs"]}


def check_evidence(evidence: Any, item: dict, *, required: bool = True) -> list[dict]:
    rows = sequence(evidence, "evidence")
    require(not required or bool(rows), "Evidence is required for this claim")
    normalized = []
    steps = (item.get("trajectory") or {}).get("steps") or []
    for row in rows:
        require(isinstance(row, dict), "evidence entries must be objects")
        pointer = text(row.get("pointer"), "evidence.pointer")
        try:
            kind = raw_evidence_kind(pointer)
        except ValueError as exc:
            raise MiningValidationError(str(exc)) from exc
        parts = pointer_tokens(pointer)
        if parts[:2] == ["trajectory", "steps"]:
            require(len(parts) >= 4 and parts[2].isdigit(), "Evidence pointer must identify a field within a step")
            index = int(parts[2])
            require(index < len(steps), "Evidence step index does not exist")
            require(isinstance(steps[index], dict) and "step_id" in steps[index]
                    and row.get("step_id") == steps[index]["step_id"]
                    and type(row.get("step_id")) is type(steps[index]["step_id"]),
                    "Evidence step_id does not match the referenced original step")
        else:
            require(row.get("step_id") is None, "Non-step evidence cannot invent a step_id")
        try:
            field = resolve_pointer(item, pointer)
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise MiningValidationError(f"Invalid evidence pointer: {pointer}") from exc
        result = {"kind": kind, "pointer": pointer}
        if kind == "step":
            result["step_id"] = row["step_id"]
        require(("quote" in row) != ("value" in row), "Evidence requires exactly one of quote or scalar value")
        if "quote" in row:
            require(isinstance(field, str),
                    f"Quote pointer must reference an original string leaf, but {pointer} resolves to {type(field).__name__}. "
                    "Do not quote serialized objects/arrays; read and cite their actual string leaves. "
                    "For numeric/boolean/null leaves use value instead.")
            quote = text(row["quote"], "evidence.quote")
            try:
                valid = validate_quote(item, pointer, quote)
            except (ValueError, KeyError, IndexError, TypeError) as exc:
                raise MiningValidationError(f"Quote is not valid original evidence: {pointer}; {exc}") from exc
            require(valid is not False and isinstance(field, str) and quote in field, "Quote not found in original field")
            result["quote"] = quote
        else:
            require(field is None or type(field) in {bool, int, float}, "value evidence must reference a JSON scalar; use quote for strings")
            require(type(row["value"]) is type(field) and row["value"] == field, "Evidence scalar does not match the original type/value")
            result["value"] = field
        normalized.append(result)
    return normalized


def validate_dossier(raw: Any, loaded: dict) -> dict:
    require(isinstance(raw, dict), "Dossier must be an object")
    facts = []
    for fact in sequence(raw.get("facts"), "facts"):
        require(isinstance(fact, dict), "Fact must be an object")
        facts.append({"description": text(fact.get("description"), "fact.description"),
                      "evidence": check_evidence(fact.get("evidence"), loaded["item"])})
    return {"facts": facts, "outcome": text(raw.get("outcome"), "outcome"),
            "evaluation_summary": text(raw.get("evaluation_summary"), "evaluation_summary")}


def _event_contract(event: Any, known: set[str]) -> dict:
    """Check a review event's claim contract, including when reused as support.

    These checks establish that the judgment is explicit and internally consistent;
    evidence matching and substantive model review are still needed to assess truth.
    """
    require(isinstance(event, dict), "Event must be an object")
    _only_fields(event, {"event_id", "description", "coverage_status", "existing_error_ids",
                         "rationale", "evidence", "error_established", "error_basis",
                         "missing_required_inputs", "definition_comparison"}, "event")
    coverage = choice(event.get("coverage_status"), "coverage_status",
                      {"covered", "ambiguous", "taxonomy_gap", "insufficient_evidence"})
    labels = _text_list(event.get("existing_error_ids"), "existing_error_ids")
    require(all(label in known for label in labels), "Unknown existing_error_id")
    require(len(labels) == len(set(labels)), "Duplicate existing_error_id")
    established = event.get("error_established")
    require(type(established) is bool, "error_established must be boolean")
    missing = _text_list(event.get("missing_required_inputs"), "missing_required_inputs")
    basis = event.get("error_basis")
    require(isinstance(basis, dict), "error_basis must be an object")
    _only_fields(basis, {"expected_behavior", "observed_deviation", "actor"}, "error_basis")
    basis = {"expected_behavior": text(basis.get("expected_behavior"), "error_basis.expected_behavior"),
             "observed_deviation": text(basis.get("observed_deviation"), "error_basis.observed_deviation"),
             "actor": choice(basis.get("actor"), "error_basis.actor", {"agent", "tool", "environment", "grader", "unknown"})}
    comparisons, compared = [], {}
    for comparison in sequence(event.get("definition_comparison"), "definition_comparison"):
        require(isinstance(comparison, dict), "Definition comparison must be an object")
        _only_fields(comparison, {"error_id", "conclusion", "reason"}, "definition comparison")
        label = text(comparison.get("error_id"), "definition_comparison.error_id")
        require(label in known, "Unknown definition_comparison.error_id")
        require(label not in compared, "Duplicate definition_comparison.error_id")
        conclusion = choice(comparison.get("conclusion"), "definition_comparison.conclusion",
                            {"matches", "excluded", "uncertain"})
        compared[label] = conclusion
        comparisons.append({"error_id": label, "conclusion": conclusion,
                            "reason": text(comparison.get("reason"), "definition_comparison.reason")})
    if coverage == "insufficient_evidence":
        require(bool(missing), "Insufficient evidence must identify missing_required_inputs")
    else:
        require(established, "A classification judgment requires error_established=true")
        require(not missing, "Missing required inputs require coverage_status=insufficient_evidence")
        require(bool(labels), "Classified events require existing_error_ids (closest types for a taxonomy gap)")
        expected = {"covered": "matches", "ambiguous": "uncertain", "taxonomy_gap": "excluded"}[coverage]
        require(all(compared.get(label) == expected for label in labels),
                f"{coverage} existing_error_ids require {expected} definition comparisons")
        if coverage == "ambiguous":
            require("matches" not in compared.values(),
                    "A matching definition establishes coverage, not an ambiguous taxonomy boundary")
        if coverage == "taxonomy_gap":
            require(all(value == "excluded" for value in compared.values()),
                    "Taxonomy gaps cannot retain matched or unresolved definitions")
    return {"event_id": text(event.get("event_id"), "event_id"),
            "description": text(event.get("description"), "description"),
            "coverage_status": coverage, "existing_error_ids": labels,
            "rationale": text(event.get("rationale"), "rationale"),
            "error_established": established, "error_basis": basis,
            "missing_required_inputs": missing, "definition_comparison": comparisons}


def validate_case_review(raw: Any, case: dict, loaded: dict, snapshot: dict) -> dict:
    require(isinstance(raw, dict), "Case review must be an object")
    require(raw.get("schema_version") == "ta-case-review-v4",
            "Case review v4 is required; run review again with error-establishment and definition-comparison evidence")
    _only_fields(raw, {"schema_version", "case_id", "task_id", "benchmark", "task_family", "assessment_status",
                       "assessment_reason", "events"}, "case review")
    assessment = choice(raw.get("assessment_status"), "assessment_status", {"assessed", "insufficient_evidence"})
    assessment_reason = text(raw.get("assessment_reason"), "assessment_reason")
    known = ids(snapshot)
    events, event_ids = [], set()
    for event in sequence(raw.get("events"), "events"):
        checked = _event_contract(event, known)
        event_id = checked["event_id"]
        require(event_id not in event_ids, "Duplicate event_id")
        event_ids.add(event_id)
        checked["evidence"] = check_evidence(event.get("evidence"), loaded["item"],
                                              required=checked["coverage_status"] != "insufficient_evidence")
        events.append(checked)
    require(assessment == "insufficient_evidence"
            or not any(event["coverage_status"] == "insufficient_evidence" for event in events),
            "Unresolved event evidence requires assessment_status=insufficient_evidence")
    return {"schema_version": "ta-case-review-v4", "case_id": case["case_id"],
            "task_id": case["task_id"], "benchmark": case.get("benchmark"),
            "task_family": case["task_family"], "assessment_status": assessment,
            "assessment_reason": assessment_reason, "events": events}


def _only_fields(value: dict, allowed: set[str], name: str) -> None:
    unknown = set(value) - allowed
    require(not unknown, f"Unknown {name} fields: {', '.join(sorted(unknown))}")


def _text_list(value: Any, name: str) -> list[str]:
    return [text(entry, name) for entry in sequence(value, name)]


def _target_type(raw: Any) -> dict:
    require(isinstance(raw, dict), "Target type must be an object")
    text_fields = {"error_id", "name_en", "name_zh", "definition", "interaction", "fault_side", "scope"}
    list_fields = {"positive_evidence", "exclusions", "closest_alternatives", "required_inputs"}
    _only_fields(raw, text_fields | list_fields | {"minimal_mode", "phase", "ability"}, "target type")
    target = {key: text(raw.get(key), "target_type." + key) for key in sorted(text_fields)}
    require(target["scope"] in {"step", "task"}, "Target scope must be step or task")
    for key in sorted(list_fields):
        target[key] = _text_list(raw.get(key, []), "target_type." + key)
    require(bool(target["positive_evidence"]) and bool(target["exclusions"]),
            "Target type needs positive criteria and exclusions")
    target["minimal_mode"] = raw.get("minimal_mode", False)
    require(type(target["minimal_mode"]) is bool, "target_type.minimal_mode must be boolean")
    for key in ("phase", "ability"):
        require(isinstance(raw.get(key, ""), str), "target_type." + key + " must be text")
        target[key] = raw.get(key, "").strip()
    return target


def validate_proposals(raw: Any, reviews: list[dict], snapshot: dict) -> dict:
    require(isinstance(raw, dict), "Proposal set must be an object")
    require(raw.get("schema_version", "ta-proposals-v2") == "ta-proposals-v2",
            "Proposal protocol v2 is required; run expand again to regenerate legacy proposals")
    _only_fields(raw, {"schema_version", "base_taxonomy_hash", "proposals", "stable", "issues", "status",
                       "rounds", "review_hash", "input_fingerprint", "code_hash", "excluded_cases", "runtime"},
                 "proposal set")
    require(raw.get("base_taxonomy_hash", snapshot["hash"]) == snapshot["hash"], "Proposal taxonomy hash mismatch")
    known = ids(snapshot)
    event_index = {}
    for review in reviews:
        require(isinstance(review, dict) and review.get("schema_version") == "ta-case-review-v4",
                "Proposal support requires case review v4; run review again to regenerate legacy reviews")
        task = text(review.get("task_id"), "review.task_id")
        case_id = text(review.get("case_id"), "review.case_id")
        benchmark = review.get("benchmark")
        require(benchmark is None or isinstance(benchmark, str) and bool(benchmark.strip()),
                "review.benchmark must be nonempty text or null")
        for event in sequence(review.get("events"), "review.events"):
            checked = _event_contract(event, known)
            checked["evidence"] = sequence(event.get("evidence"), "review.event.evidence")
            pair = (case_id, checked["event_id"])
            require(pair not in event_index, "Duplicate review supporting event")
            event_index[pair] = (checked, task, benchmark)
    proposals, seen, changed_sources, target_ids = [], set(), set(), set()
    for proposal in sequence(raw.get("proposals"), "proposals"):
        require(isinstance(proposal, dict), "Proposal must be an object")
        require("target_types" in proposal, "Proposal protocol v2 requires target_types; run expand again")
        _only_fields(proposal, {"proposal_id", "action", "title", "source_error_ids", "closest_existing_error_ids",
                               "target_types", "support", "rationale", "independent_task_count", "id_mapping", "status"},
                     "proposal")
        key = text(proposal.get("proposal_id"), "proposal_id")
        require(key not in seen, "Duplicate proposal_id")
        seen.add(key)
        action = choice(proposal.get("action"), "proposal action", {"new", "refine", "split", "merge"})
        sources = _text_list(proposal.get("source_error_ids"), "source_error_ids")
        closest = _text_list(proposal.get("closest_existing_error_ids", []), "closest_existing_error_ids")
        require(all(x in known for x in sources + closest), "Proposal references an unknown type")
        require(len(sources) == len(set(sources)) and len(closest) == len(set(closest)), "Duplicate existing type")
        require(not (set(sources) & changed_sources), "Multiple proposals modify the same source type")
        targets = [_target_type(target) for target in sequence(proposal.get("target_types"), "target_types")]
        if action == "new":
            require(not sources and len(targets) == 1, "New requires zero sources and one target type")
        elif action == "refine":
            require(len(sources) == 1 and len(targets) == 1, "Refine requires one source and one target type")
            require(targets[0]["error_id"] == sources[0], "Refine must retain its source error_id")
        elif action == "split":
            require(len(sources) == 1 and len(targets) >= 2, "Split requires one source and at least two target types")
        else:
            require(len(sources) >= 2 and len(targets) == 1, "Merge requires at least two sources and one target type")
        for target in targets:
            error_id = target["error_id"]
            require(error_id not in target_ids, "Duplicate target error_id across proposals")
            require(action == "refine" or error_id not in known, "Target error_id collides with an existing type")
            target_ids.add(error_id)
        changed_sources.update(sources)
        mapping = {source: [target["error_id"] for target in targets] for source in sources}
        require("id_mapping" not in proposal or proposal["id_mapping"] == mapping, "ID mapping contradicts source and target types")
        support, tasks, support_keys = [], {}, set()
        for reference in sequence(proposal.get("support"), "support"):
            require(isinstance(reference, dict), "Support must be an object")
            _only_fields(reference, {"case_id", "event_id"}, "support")
            pair = (text(reference.get("case_id"), "support.case_id"), text(reference.get("event_id"), "support.event_id"))
            require(pair in event_index and pair not in support_keys, "Unknown or duplicate supporting event")
            event, task, benchmark = event_index[pair]
            require(event["coverage_status"] in {"ambiguous", "taxonomy_gap"}, "Only substantiated classification problems support taxonomy changes")
            require(event["error_established"] and not event["missing_required_inputs"],
                    "Supporting events must establish an error without missing required inputs")
            require(action != "new" or event["coverage_status"] == "taxonomy_gap", "New types require actual coverage-gap evidence")
            require(bool(event["evidence"]), "Supporting event lacks evidence")
            support_keys.add(pair)
            tasks.setdefault(task, set()).add(benchmark)
            support.append({"case_id": pair[0], "event_id": pair[1]})
        require(bool(support), "A proposal needs supporting events")
        proposals.append({"proposal_id": key, "action": action,
                          "title": text(proposal.get("title", " / ".join(t["name_en"] for t in targets)), "title"),
                          "source_error_ids": sources, "closest_existing_error_ids": closest,
                          "target_types": targets, "id_mapping": mapping, "support": support,
                          # An unknown benchmark cannot establish independence from
                          # known-benchmark copies of the same task ID. Match the
                          # conservative discovery/holdout overlap policy.
                          "independent_task_count": sum(1 if None in benchmarks else len(benchmarks)
                                                        for benchmarks in tasks.values()),
                          "rationale": text(proposal.get("rationale"), "rationale"),
                          "status": "draft"})
    return {"schema_version": "ta-proposals-v2", "base_taxonomy_hash": snapshot["hash"], "proposals": proposals}


def validate_holdout(raw: Any, proposals: dict, loaded: dict, case: dict) -> dict:
    require(isinstance(raw, dict), "Validation must be an object")
    expected = {(p["proposal_id"], target["error_id"]) for p in proposals["proposals"] for target in p["target_types"]}
    rows, seen = [], set()
    for row in sequence(raw.get("assessments"), "assessments"):
        require(isinstance(row, dict), "Assessment must be an object")
        _only_fields(row, {"proposal_id", "target_error_id", "verdict", "reason", "evidence"}, "assessment")
        key = (text(row.get("proposal_id"), "proposal_id"), text(row.get("target_error_id"), "target_error_id"))
        require(key in expected and key not in seen, "Unknown/duplicate validation target")
        seen.add(key)
        verdict = choice(row.get("verdict"), "validation verdict", {"supported", "counterexample", "not_applicable", "insufficient_evidence"})
        rows.append({"proposal_id": key[0], "target_error_id": key[1], "verdict": verdict,
                     "reason": text(row.get("reason"), "reason"),
                     "evidence": check_evidence(row.get("evidence"), loaded["item"], required=verdict in {"supported", "counterexample"})})
    require(seen == expected, "Validation must account for every frozen target type")
    return {"case_id": case["case_id"], "task_family": case["task_family"], "assessments": rows}
