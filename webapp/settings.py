"""Shared validation for the web form, stored jobs, and analysis workers."""
from __future__ import annotations

from collections.abc import Mapping
import math
from typing import Any


DEFAULT_RUN_SETTINGS = {
    "analysis_mode": "auto",
    "concurrency": 4,
    "route_threshold": 0.5,
    "max_analyzers": None,
    "request_timeout": 60,
    "retries": 0,
}


def normalize_run_settings(data: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(data, Mapping):
        raise ValueError("运行设置必须是 JSON 对象")

    def integer(name: str, label: str, low: int, high: int) -> int:
        value = data.get(name, DEFAULT_RUN_SETTINGS[name])
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{label}需为 {low}–{high} 的整数")
        return value

    mode = data.get("analysis_mode", "auto")
    if not isinstance(mode, str) or mode not in {"auto", "all"}:
        raise ValueError("分析方式需为自动路由或全部分析")
    result = {
        "analysis_mode": mode,
        "concurrency": integer("concurrency", "并发数", 1, 64),
        "request_timeout": integer("request_timeout", "请求超时（秒）", 1, 3600),
        "retries": integer("retries", "失败重试次数", 0, 5),
    }
    threshold = 0.5
    maximum = None
    if mode == "auto":
        threshold = data.get("route_threshold", 0.5)
        if (type(threshold) not in (int, float) or not 0 <= threshold <= 1
                or not math.isfinite(threshold)):
            raise ValueError("路由阈值需为 0–1 的数字")
        maximum = data.get("max_analyzers")
        if maximum is not None and (type(maximum) is not int or not 1 <= maximum <= 500):
            raise ValueError("分析器上限需为 1–500 的整数，或留空表示不限")
    return {**result, "route_threshold": float(threshold), "max_analyzers": maximum}
