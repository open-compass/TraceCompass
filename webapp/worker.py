"""Run one web job using the existing converters, router and analyzer engine.

Usage: python -m webapp.worker JOB_DIR
Credentials are accepted only through the process environment. A stop.request
file stops scheduling; in-flight calls finish and are checkpointed. The launcher
must remove that file before resuming the same job.
"""

from __future__ import annotations

import argparse
import ast
import asyncio
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import traceback
from typing import Any, Iterator

from .execution import (ExecutionBusy, LAUNCH_TOKEN_ENV, LaunchSuperseded,
                        REFUSED_EXIT_CODE, worker_execution)
from .inputs import load_inputs
from .metadata import apply_metadata_overrides, extract_metadata
from .settings import normalize_run_settings


class _StopRequested(asyncio.CancelledError):
    """Leave a stopped, pending retry incomplete instead of recording failure."""


class _LogAnalyzerExceptions:
    """Emit the original cause chain before the engine converts it to a result."""

    def __init__(self, analyzer: Any, stop_path: Path):
        self.analyzer = analyzer
        self.stop_path = stop_path

    async def analyze(self, item: dict[str, Any]) -> Any:
        # The engine invokes this method again for each retry. A cancellation
        # bypasses its Exception handler, so no stopped retry becomes a failure.
        if self.stop_path.exists():
            raise _StopRequested()
        try:
            return await self.analyzer.analyze(item)
        except Exception:
            traceback.print_exc()
            raise


def redact(value: Any) -> Any:
    """Redact credential occurrences in user/result values, not protocol keys."""
    credential = os.environ.get("LLM_API_KEY", "")
    secrets = {secret for secret in (credential, credential.strip()) if secret}
    if isinstance(value, str):
        for secret in sorted(secrets, key=len, reverse=True):
            value = value.replace(secret, "[REDACTED]")
        return value
    if isinstance(value, dict):
        return {key: redact(data) for key, data in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(data) for data in value]
    return value


def atomic_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                         suffix=".tmp", delete=False) as stream:
            temporary = Path(stream.name)
            json.dump(value, stream, ensure_ascii=False, allow_nan=False, indent=2)
            stream.write("\n")
        # Windows readers can briefly deny replacement while polling progress.
        # Keep the old complete file until a replacement succeeds; never fall
        # back to truncating it. Other failures retain their original exception.
        for delay in (0.01, 0.02, 0.04, 0.08, 0.16, None):
            try:
                os.replace(temporary, path)
                break
            except OSError as error:
                if getattr(error, "winerror", None) not in {5, 32} or delay is None:
                    raise
                time.sleep(delay)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def read_settings(job_dir: Path) -> dict[str, Any]:
    settings = json.loads((job_dir / "settings.json").read_text(encoding="utf-8-sig"))
    if not isinstance(settings, dict):
        raise ValueError("settings.json must contain an object")
    for name in ("base_url", "model"):
        if not isinstance(settings.get(name), str) or not settings[name].strip():
            raise ValueError(f"settings.{name} must be a nonempty string")
    analyzers = settings.get("analyzers")
    if not isinstance(analyzers, list) or not analyzers or any(not isinstance(name, str) or not name for name in analyzers):
        raise ValueError("settings.analyzers must be a nonempty list of analyzer names")
    if len(analyzers) != len(set(analyzers)):
        raise ValueError("settings.analyzers contains duplicate names")
    return {"base_url": settings["base_url"].strip(), "model": settings["model"].strip(),
            "analyzers": analyzers, **normalize_run_settings(settings)}


def configure_environment(settings: dict[str, Any]) -> None:
    # Validate before importing main.py, which otherwise loads the repository's
    # .env. Never let a missing web credential be replaced by that file.
    api_key = os.environ.get("LLM_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("LLM_API_KEY is not set in the worker environment")
    os.environ.update({
        "LLM_API_KEY": api_key,
        "LLM_MODEL": settings["model"],
        "LLM_API_BASE": settings["base_url"].rstrip("/"),
        "LLM_API_URL": settings["base_url"].rstrip("/"),
        "LLM_TIMEOUT": str(settings["request_timeout"]),
        "LLM_MAX_RETRIES": "0",
        "LLM_TEMPERATURE": "0",
        "LLM_DISABLE_JSON_MODE": "0",
        "PYTHON_DOTENV_DISABLED": "1",
    })


def compact_row(item: dict[str, Any], plan: Any, saved: dict[tuple[str, str], dict]) -> dict:
    metadata = item.get("trajectory_metadata") or extract_metadata(item, item.get("trajectory"))
    return {"task_id": item["task_id"], "attempt_id": item["attempt_id"],
            "category": item.get("category"), "routing": None if plan is None else plan.to_dict(),
            "model": metadata["model"], "models": metadata["models"],
            "harness": metadata["harness"], "harness_version": metadata["harness_version"],
            "trajectory_metadata": metadata, "import_provenance": item.get("import_provenance"),
            **{field: metadata[field] for field in ("benchmark", "scenario") if field in metadata},
            "analysis_result": dict(saved.get((item["task_id"], item["attempt_id"]), {}))}


def compact_rows(items: list[dict[str, Any]], plans: list[Any], saved: dict[tuple[str, str], dict]) -> list[dict]:
    return [compact_row(item, plan, saved) for item, plan in zip(items, plans)]


def identity_hash(task_id: str, attempt_id: str) -> str:
    return hashlib.sha256(json.dumps([task_id, attempt_id], ensure_ascii=False).encode("utf-8")).hexdigest()


def _engine_files() -> list[Path]:
    project_dir = Path(__file__).resolve().parents[1]
    files = [*project_dir.joinpath("src").rglob("*.py"), Path(__file__).resolve(),
             Path(__file__).with_name("execution.py").resolve(),
             Path(__file__).with_name("inputs.py").resolve(),
             Path(__file__).with_name("metadata.py").resolve(),
             Path(__file__).with_name("paths.py").resolve(),
             Path(__file__).with_name("settings.py").resolve()]
    return sorted(files, key=lambda entry: entry.relative_to(project_dir).as_posix())


# Reviewed predecessors before the ownership fix and before the master merge.
# The merge changed only main.py's unused CLI loader/entrypoint and added the
# separately invoked jev package; all helpers called by this worker are unchanged.
# The value freezes ALL current engine sources, not merely a version label. Any
# later code change disables this migration until it is deliberately reviewed.
# This assignment alone is omitted from the worker's AST fingerprint to avoid a
# self-referential digest; input/settings signatures are still checked in full.
_COMPATIBLE_CHECKPOINTS = {
    "e729ecba0b419bbe291171167713d112efef08addef4e132ef9315cad920cc34": "344cf4b30a2d1d0335d77d5a5e2ee39cd7094c12acb36e53ef81ac27ceb343eb",
    "93278af20a6beb44d71e5f05684d6834c7b1c2f4919310a7f7c5baf05712ed7b": "344cf4b30a2d1d0335d77d5a5e2ee39cd7094c12acb36e53ef81ac27ceb343eb",
}


def engine_version(*, compatibility: bool = False) -> str:
    project_dir = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for path in _engine_files():
        source = path.read_bytes()
        if compatibility and path == Path(__file__).resolve():
            tree = ast.parse(source)
            tree.body = [node for node in tree.body if not (
                isinstance(node, ast.Assign)
                and any(isinstance(target, ast.Name) and target.id == "_COMPATIBLE_CHECKPOINTS"
                        for target in node.targets))]
            source = ast.dump(tree, include_attributes=False).encode("utf-8")
        digest.update(path.relative_to(project_dir).as_posix().encode("utf-8"))
        digest.update(b"\0")
        digest.update(source)
        digest.update(b"\0")
    return digest.hexdigest()


def load_checkpoint(job_dir: Path, settings: dict, items: list[dict]) -> tuple[dict, dict, bool]:
    """Validate resumable state without importing or invoking the LLM engine."""
    version = engine_version()
    signature_data = {"settings": settings, "items": items, "engine_version": version}
    signature = hashlib.sha256(json.dumps(signature_data, ensure_ascii=False, sort_keys=True,
                                         allow_nan=False).encode("utf-8")).hexdigest()
    manifest = {"version": 2, "signature": signature, "engine_version": version}
    checkpoint_path = job_dir / "checkpoint.json"
    checkpoint_dir = job_dir / "checkpoint"
    paths = sorted(checkpoint_dir.glob("*.json"))
    if not checkpoint_path.exists():
        if paths:
            raise ValueError("checkpoint item files exist without their signature manifest")
        return {}, manifest, False
    checkpoint = json.loads(checkpoint_path.read_text(encoding="utf-8"))
    if not isinstance(checkpoint, dict):
        raise ValueError("checkpoint manifest must contain an object")
    compatible = False
    if checkpoint.get("version") == 2 and checkpoint.get("signature") != signature:
        predecessor = checkpoint.get("engine_version")
        approved = _COMPATIBLE_CHECKPOINTS.get(predecessor)
        if approved is not None and engine_version(compatibility=True) == approved:
            old_signature = hashlib.sha256(json.dumps(
                {**signature_data, "engine_version": predecessor}, ensure_ascii=False,
                sort_keys=True, allow_nan=False).encode("utf-8")).hexdigest()
            compatible = checkpoint.get("signature") == old_signature
    if checkpoint.get("version") != 2 or (checkpoint.get("signature") != signature and not compatible):
        raise ValueError("checkpoint does not match the current input and settings")
    identities = {identity_hash(item["task_id"], item["attempt_id"]):
                  (item["task_id"], item["attempt_id"]) for item in items}
    saved = {}
    for path in paths:
        row = json.loads(path.read_text(encoding="utf-8"))
        key = identities.get(row.get("identity_hash")) if isinstance(row, dict) else None
        if key is None or path.stem != row.get("identity_hash"):
            raise ValueError("checkpoint item identity does not match the current input")
        analysis = row.get("analysis_result")
        if (not isinstance(analysis, dict)
                or any(name not in settings["analyzers"] or not isinstance(result, dict)
                       for name, result in analysis.items())):
            raise ValueError("checkpoint analyzer results are invalid")
        saved[key] = dict(analysis)
    return saved, manifest, compatible


def validate_resume(job_dir: Path, *, require_checkpoint: bool) -> None:
    """Read-only validation shared by the HTTP resume gate and the worker."""
    if require_checkpoint and not (job_dir / "checkpoint.json").is_file():
        raise ValueError("没有可继续的检查点")
    settings = read_settings(job_dir)
    items = load_inputs(job_dir / "input", log=lambda _: None)
    metadata_path = job_dir / "trajectory_metadata.json"
    if metadata_path.exists():
        apply_metadata_overrides(items, json.loads(metadata_path.read_text(encoding="utf-8-sig")))
    saved, _, _ = load_checkpoint(job_dir, settings, items)
    # A completed analyzer failure is a result, not an interrupted operation.
    # Legacy jobs do not have failure_kind, so inspect completeness as well.
    if (saved and len(saved) == len(items)
            and any((result.get("details") or {}).get("analyzer_error")
                    for results in saved.values() for result in results.values())):
        from .results import _complete
        rows = [json.loads(path.read_text(encoding="utf-8"))
                for path in (job_dir / "checkpoint").glob("*.json")]
        if all(_complete(row, settings["analyzers"]) for row in rows):
            raise ValueError("分析调用已全部结束，没有待继续的调用")


@contextmanager
def web_llm_clients() -> Iterator[None]:
    """Let the web worker own retries across both supported core clients.

    Older core clients do not read LLM_MAX_RETRIES. Force the SDK constructor
    argument only while this isolated worker runs, then restore both factories
    even on cancellation or failure. CLI callers keep their original defaults.
    """
    import llm_client

    original_sync, original_async = llm_client.OpenAI, llm_client.AsyncOpenAI

    def sync_client(*args: Any, **kwargs: Any) -> Any:
        return original_sync(*args, **{**kwargs, "max_retries": 0})

    def async_client(*args: Any, **kwargs: Any) -> Any:
        return original_async(*args, **{**kwargs, "max_retries": 0})

    llm_client.OpenAI, llm_client.AsyncOpenAI = sync_client, async_client
    try:
        yield
    finally:
        llm_client.OpenAI, llm_client.AsyncOpenAI = original_sync, original_async


async def run_job(job_dir: Path, *, record_failure: bool = False) -> int:
    # Even initial progress and exception reporting must belong to this worker.
    # A rejected duplicate must leave another worker's complete state untouched.
    with worker_execution(job_dir, os.environ.get(LAUNCH_TOKEN_ENV)), web_llm_clients():
        try:
            return await _run_job_owned(job_dir)
        except Exception:
            if not record_failure:
                raise
            traceback.print_exc()
            path = job_dir / "progress.json"
            progress = {"status": "failed", "completed": 0, "total": 0}
            try:
                if path.exists():
                    progress.update(json.loads(path.read_text(encoding="utf-8")))
                progress["status"] = "failed"
                progress["failure_kind"] = "execution"
                atomic_json(path, progress)
            except Exception:
                traceback.print_exc()
            return 1


async def _run_job_owned(job_dir: Path) -> int:
    progress = {"status": "preparing", "completed": 0, "total": 0}
    atomic_json(job_dir / "progress.json", progress)
    settings = read_settings(job_dir)
    configure_environment(settings)
    # inputs.py adds the existing src directory without importing its LLM code.
    import main as framework
    from analyzers.registry import discover, get_analyzers
    from router import AnalyzerRouter

    items = load_inputs(job_dir / "input", log=lambda message: print(message, flush=True))
    metadata_path = job_dir / "trajectory_metadata.json"
    if metadata_path.exists():
        overrides = json.loads(metadata_path.read_text(encoding="utf-8-sig"))
        apply_metadata_overrides(items, overrides)
    discover("analyzers")
    analyzers = get_analyzers(settings["analyzers"])
    router = None if settings["analysis_mode"] == "all" else AnalyzerRouter(
        threshold=settings["route_threshold"], max_analyzers=settings["max_analyzers"])
    plans = [None if router is None else router.plan(item, analyzers) for item in items]
    progress["total"] = len(items)
    # The key never enters this signature or any saved settings/checkpoint.
    saved, manifest, compatible = load_checkpoint(job_dir, settings, items)
    checkpoint_path = job_dir / "checkpoint.json"
    checkpoint_dir = job_dir / "checkpoint"
    item_plans = {(item["task_id"], item["attempt_id"]): plan for item, plan in zip(items, plans)}
    if checkpoint_path.exists():
        if compatible:
            # Publish the new manifest only after every existing shard validates.
            atomic_json(checkpoint_path, manifest)
            print("Checkpoint updated for the compatible worker ownership fix.", flush=True)
        print(f"Resuming {sum(len(value) for value in saved.values())} completed analyzer calls.", flush=True)
    else:
        atomic_json(checkpoint_path, manifest)

    stop_path = job_dir / "stop.request"

    def update_progress(status: str) -> None:
        progress["status"] = status
        atomic_json(job_dir / "progress.json", progress)

    def save_checkpoint(item: dict[str, Any]) -> None:
        key = (item["task_id"], item["attempt_id"])
        safe_row = redact(compact_row(item, item_plans[key], saved))
        # An opaque identity survives redaction when a short local API key
        # also happens to occur in a source filename or task/attempt label.
        item_hash = identity_hash(*key)
        safe_row["identity_hash"] = item_hash
        # Each completed call replaces only this trajectory's shard. Other
        # trajectories and the immutable signature manifest are left untouched.
        atomic_json(checkpoint_dir / f"{item_hash}.json", safe_row)

    queue: asyncio.Queue[tuple[dict, Any]] = asyncio.Queue()
    remaining: dict[tuple[str, str], int] = {}
    pending_calls = 0
    for item, plan in zip(items, plans):
        key = (item["task_id"], item["attempt_id"])
        previous = saved.get(key, {})
        remaining[key] = 0
        for analyzer in (analyzers if plan is None else plan.selected):
            # A recorded failure is completed too. Resume does not retry it.
            if analyzer.analyzer_name not in previous:
                queue.put_nowait((item, analyzer))
                remaining[key] += 1
        pending_calls += remaining[key]
        if remaining[key] == 0:
            progress["completed"] += 1
    print(f"Running {len(items)} trajectories; {queue.qsize()} pending analyzer calls.", flush=True)
    update_progress("stopping" if stop_path.exists() else "running")

    async def watch_stop() -> None:
        while True:
            if stop_path.exists():
                update_progress("stopping")
                return
            await asyncio.sleep(0.25)

    async def consume() -> None:
        nonlocal pending_calls
        while not stop_path.exists():
            try:
                item, analyzer = queue.get_nowait()
            except asyncio.QueueEmpty:
                return
            # No await occurs between the final stop check and entering the call.
            if stop_path.exists():
                return
            print(f"{item['task_id']} / {item['attempt_id']} / {analyzer.analyzer_name}", flush=True)
            try:
                result = await framework._call_analyzer(
                    _LogAnalyzerExceptions(analyzer, stop_path), item, retries=settings["retries"])
            except _StopRequested:
                queue.task_done()
                update_progress("stopping")
                return
            error = (result.get("details") or {}).get("analyzer_error")
            if error:
                # Keep the engine's original error string, with no added classes,
                # error-specific recovery, or special retry behavior.
                print(error, file=sys.stderr, flush=True)
            key = (item["task_id"], item["attempt_id"])
            saved.setdefault(key, {})[analyzer.analyzer_name] = result
            save_checkpoint(item)
            pending_calls -= 1
            remaining[key] -= 1
            if remaining[key] == 0:
                progress["completed"] += 1
            update_progress("stopping" if stop_path.exists() else "running")
            queue.task_done()

    watcher = asyncio.create_task(watch_stop())
    try:
        await asyncio.gather(*(consume() for _ in range(min(settings["concurrency"], queue.qsize()))))
    finally:
        watcher.cancel()
        try:
            await watcher
        except asyncio.CancelledError:
            pass

    compact = compact_rows(items, plans, saved)
    atomic_json(job_dir / "analysis_results.json", redact(compact))
    failed = any((result.get("details") or {}).get("analyzer_error")
                 for results in saved.values() for result in results.values())
    if stop_path.exists() and pending_calls:
        update_progress("stopped")
        return 0
    if failed:
        progress["failure_kind"] = "analysis"
        update_progress("failed")
        return 1

    rows = [{"item": item, "routing": row["routing"], "analysis_result": row["analysis_result"]}
            for item, row in zip(items, compact)]
    summary = framework.build_summary(rows, analyzers)
    summary["routing"] = framework.build_routing_summary(rows, analyzers)
    atomic_json(job_dir / "analysis_summary.json", redact(summary))
    (job_dir / "analysis_summary.md").write_text(
        redact(framework.markdown(summary, settings["model"]) + framework.routing_markdown(summary["routing"])),
        encoding="utf-8",
    )
    update_progress("completed")
    print(f"Completed {len(items)} trajectories.", flush=True)
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("job_dir", type=Path)
    args = parser.parse_args(argv)
    job_dir = args.job_dir.resolve()
    try:
        return asyncio.run(run_job(job_dir, record_failure=True))
    except (ExecutionBusy, LaunchSuperseded) as error:
        print(str(error), file=sys.stderr, flush=True)
        return REFUSED_EXIT_CODE
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
