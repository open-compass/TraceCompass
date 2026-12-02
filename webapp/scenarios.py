"""Shared scenario choices and report classification at the webapp boundary."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


CATALOG = json.loads(Path(__file__).with_name("scenario_catalog.json").read_text(encoding="utf-8"))
SCENARIO_CHOICES = tuple(CATALOG["choices"])
_ALIASES = CATALOG["aliases"]
_BENCHMARK_ALIASES = frozenset(CATALOG["benchmark_aliases"])
_UNKNOWN = {"", "-", "unknown", "none", "null", "n/a", "__uncategorized__", "未知", "未分类"}


def accepts_scenario_override(value: str | None) -> bool:
    """Accept current choices and controlled names saved by earlier webapp versions.

    Validation does not rewrite old stored values; report projection normalizes
    aliases independently of analysis inputs and checkpoint signatures.
    """
    return value is None or value in SCENARIO_CHOICES or value in _ALIASES or value in _BENCHMARK_ALIASES


def report_scenario(value: Any, benchmark: Any) -> str:
    """Return a report group without changing source or saved trajectory metadata."""
    explicit = value.strip() if isinstance(value, str) else ""
    if explicit in SCENARIO_CHOICES or explicit == CATALOG["missing_label"]:
        return explicit
    if explicit in _ALIASES:
        return _ALIASES[explicit]
    if explicit.casefold() not in _UNKNOWN and explicit not in _BENCHMARK_ALIASES:
        return CATALOG["fallback"]
    bench = benchmark.strip().casefold() if isinstance(benchmark, str) else ""
    if bench not in _UNKNOWN:
        for rule in CATALOG["rules"]:
            if any(keyword in bench for keyword in rule["keywords"]):
                return rule["scenario"]
        return CATALOG["fallback"]
    # An old generic label has context, but not enough to split reliably.
    return CATALOG["fallback"] if explicit in _BENCHMARK_ALIASES else CATALOG["missing_label"]
