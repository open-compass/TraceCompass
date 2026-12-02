from __future__ import annotations

from datetime import datetime
from statistics import mean
from typing import Any, Mapping

from .base import AnalyzerResult, BaseAnalyzer, call_name, normalize_step_events
from .registry import register


def _steps(item: Mapping[str, Any]) -> list[dict[str, Any]]:
    return list(item.get("trajectory", {}).get("steps", []) or [])


def _percentile(values: list[float], q: float) -> float | None:
    if not values:
        return None
    xs = sorted(float(x) for x in values)
    if len(xs) == 1:
        return xs[0]
    pos = (len(xs) - 1) * q
    lo = int(pos)
    hi = min(lo + 1, len(xs) - 1)
    frac = pos - lo
    return xs[lo] * (1 - frac) + xs[hi] * frac


@register
class BasicMetricAnalyzer(BaseAnalyzer):
    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        steps = _steps(item)
        tool_names: list[str] = []
        completion_tokens: list[float] = []
        total_tools = 0
        for step in steps:
            calls = normalize_step_events(step)["calls"]
            total_tools += len(calls)
            for call in calls:
                name = call_name(call)
                if name:
                    tool_names.append(str(name))
            v = step.get("metric", {}).get("completion_tokens_len")
            if isinstance(v, (int, float)):
                completion_tokens.append(float(v))

        total_steps = len(steps)
        details = {
            "total_steps": total_steps,
            "total_tool_calls": total_tools,
            "avg_tool_calls_per_step": total_tools / total_steps if total_steps else 0.0,
            "unique_tool_count": len(set(tool_names)),
            "tool_names": tool_names,
            "max_completion_token_len": max(completion_tokens) if completion_tokens else 0,
            "min_completion_token_len": min(completion_tokens) if completion_tokens else 0,
            "avg_completion_token_len": mean(completion_tokens) if completion_tokens else 0.0,
        }
        return AnalyzerResult(is_badcase=None, details=details)


class _LatencyAnalyzer(BaseAnalyzer):
    metric_key: str = ""

    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        vals = [
            float(v)
            for step in _steps(item)
            if isinstance((v := step.get("metric", {}).get(self.metric_key)), (int, float))
        ]
        details: dict[str, Any] = {"metric": self.metric_key, "total_steps": len(vals)}
        if vals:
            details.update({
                "mean_ms": mean(vals),
                "p50_ms": _percentile(vals, .50),
                "p90_ms": _percentile(vals, .90),
                "p95_ms": _percentile(vals, .95),
                "max_ms": max(vals),
            })
        return AnalyzerResult(is_badcase=None, details=details, score=0.0)


@register
class LLMInferLatencyAnalyzer(_LatencyAnalyzer):
    metric_key = "llm_infer_ms"


@register
class ToolExecutionLatencyAnalyzer(_LatencyAnalyzer):
    metric_key = "env_action_ms"


@register
class TrajectoryTimeCostAnalyzer(BaseAnalyzer):
    async def analyze(self, item: Mapping[str, Any]) -> AnalyzerResult:
        traj = item.get("trajectory", {}) or {}
        started, finished = traj.get("started_at"), traj.get("finished_at")
        duration = None
        if started and finished:
            try:
                duration = (datetime.fromisoformat(finished) - datetime.fromisoformat(started)).total_seconds()
            except ValueError:
                pass
        details = {
            "started_at": started,
            "finished_at": finished,
            "duration_seconds": duration,
            "total_steps": len(_steps(item)),
        }
        return AnalyzerResult(is_badcase=None, details=details)

