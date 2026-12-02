"""Pass one job's results to the existing webpage renderer on request."""
from __future__ import annotations

from copy import deepcopy
import importlib
import os
from pathlib import Path
import sys
from threading import Lock

from .report_context import load_report_trajectory

# This HTTP service uses explicit connection settings. The renderer now loads
# the repository .env on import; never let that supply credentials to web jobs.
# Set a process policy once, rather than temporarily changing it per request.
os.environ["PYTHON_DOTENV_DISABLED"] = "1"
_RENDER_LOCK = Lock()


def _report_modules():
    from webpage import analysis_core as core

    # The colleague's renderer uses a script-style absolute import. Give it the
    # package's core while importing, without adding webpage to the service's
    # sys.path or leaving an alias that could shadow another analysis_core.
    previous = sys.modules.get("analysis_core")
    sys.modules["analysis_core"] = core
    try:
        renderer = importlib.import_module("webpage.gen_report_v2_1")
    finally:
        if previous is None:
            sys.modules.pop("analysis_core", None)
        else:
            sys.modules["analysis_core"] = previous
    return core, renderer


def _renderer_rows(rows: list[dict]) -> list[dict]:
    records = deepcopy(rows)
    for row in records:
        metadata = row.get("trajectory_metadata")
        metadata = metadata if isinstance(metadata, dict) else {}
        # The report falls back to routing.model/endpoint when a Model is absent.
        # Those describe analysis, not the agent that produced this trajectory.
        # An explicit null also preserves a user's decision to clear a field.
        for field in ("model", "harness"):
            row[field] = row.get(field, metadata.get(field)) or "-"
        # Missing source length must not become the last evidence step number.
        count = next((row[key] for key in ("steps_total", "num_steps", "step_count")
                      if row.get(key) is not None), "-")
        row["steps_total"] = "0" if count == 0 else count
        # Match the latest report's file loader, but filter only this render's
        # copy. Saved analysis results and report-data remain lossless.
        results = row.get("analysis_result")
        if isinstance(results, dict):
            results.pop("ToolCallBurstAnalyzer", None)
    return records


def render_report(rows: list[dict], input_dir: Path | None = None) -> str:
    # Import the renderer, not its CLI: opening a report must not invoke an LLM,
    # generate a PDF, or overwrite the colleague's shared report.html.
    with _RENDER_LOCK:
        core, renderer = _report_modules()

        # The CLI reads originals from its own fixed results directory. HTTP
        # reports must instead use this job's provenance and exact attempt.
        colors = core._PHASE_COLOR.copy()
        trajectory_loader = core.load_trajectory
        count_mode = core.COUNT_MODE
        core._PHASE_COLOR.clear()
        core.COUNT_MODE = "badcase"
        core.load_trajectory = lambda row: load_report_trajectory(
            row, input_dir, max_steps=core.TRAJ_MAX_STEPS,
            step_maxlen=core.TRAJ_STEP_MAXLEN, prompt_maxlen=core.TRAJ_PROMPT_MAXLEN,
        )
        try:
            stats = core.build_stats(_renderer_rows(rows))
            draft = core.fallback_draft(stats)
            draft["_meta"] = {"source": "离线统计模板", "generated_at": stats["generated_at"]}
            meta = deepcopy(renderer.PAGE_META)
            meta["updated"] = stats["generated_at"][:10]
            meta.pop("pdf_path", None)
            return renderer.build_html(stats, draft, meta)
        finally:
            core.load_trajectory = trajectory_loader
            core.COUNT_MODE = count_mode
            core._PHASE_COLOR.clear()
            core._PHASE_COLOR.update(colors)
