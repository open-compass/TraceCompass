"""HTTP adapter; credentials and output logs are intentionally memory-only."""
from __future__ import annotations

import asyncio
from collections import deque
from contextlib import asynccontextmanager
from datetime import datetime, timezone
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import threading
import time
import traceback
from typing import Any
from urllib.parse import urlsplit
import uuid

from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from openai import AsyncOpenAI
from starlette.datastructures import UploadFile
from starlette.middleware.trustedhost import TrustedHostMiddleware

from .settings import DEFAULT_RUN_SETTINGS, normalize_run_settings
from .results import ResultNotReady, get_result, list_results, read_completed_results, read_result_snapshot
from .reports import render_report
from .report_context import prepare_report_rows
from .downloads import result_archive
from .uploads import upload_form
from .paths import filesystem_path
from .execution import (ExecutionBusy, REFUSED_EXIT_CODE, LAUNCH_TOKEN_ENV,
                        launch_reservation, execution_snapshot)
from .inputs import load_inputs
from .metadata import apply_metadata_overrides, normalize_overrides
from .storage import (LOCAL_OWNER_ID, JobRepository, JobStorage, LocalJobStorage,
                      SQLiteJobRepository, normalize_job)

ROOT = Path(__file__).resolve().parent.parent
ACTIVE = {"preparing", "running", "stopping"}
TERMINAL = {"stopped", "completed", "failed"}
MAX_BYTES = 2 * 1024**3
MAX_FILE_BYTES = 256 * 1024**2
MAX_METADATA_BYTES = 4 * 1024**2
OUTPUT_NAMES = ("analysis_results.json", "analysis_summary.json", "analysis_summary.md",
                "trajectory_metadata.json")


def now() -> str:
    return datetime.now(timezone.utc).isoformat()


def current_owner_id() -> str:
    """Local identity; replace this dependency with verified server authentication.

    Never take ownership from an upload field or an unverified request header.
    """
    return LOCAL_OWNER_ID


def upload_path(filename: str) -> Path:
    """Accept browser relative paths, including on Windows, never absolute paths."""
    normalized = filename.replace("\\", "/")
    parts = normalized.split("/")
    reserved = re.compile(r"^(CON|PRN|AUX|NUL|COM[1-9]|LPT[1-9])(?:\.|$)", re.I)
    if (not normalized or len(normalized) > 1800 or PurePosixPath(normalized).is_absolute()
            or any(p in {"", ".", ".."} or p.endswith((" ", "."))
                   or reserved.match(p) or re.search(r'[<>:"|?*\x00-\x1f]', p) for p in parts)):
        raise ValueError(f"无效的文件路径：{filename}")
    return Path(*parts)


def connection_settings(data: Any) -> tuple[dict, str]:
    if not isinstance(data, dict):
        raise ValueError("连接设置必须是 JSON 对象")
    values = {}
    for key, label in (("base_url", "Base URL"), ("model", "模型"), ("api_key", "API Key")):
        if not isinstance(data.get(key), str) or not data[key].strip():
            raise ValueError(f"请填写{label}")
        values[key] = data[key].strip()
        if any(ord(char) < 32 or ord(char) == 127 for char in values[key]):
            raise ValueError(f"{label} 不能包含换行或控制字符")
    parsed = urlsplit(values["base_url"])
    if (parsed.scheme not in {"http", "https"} or not parsed.hostname
            or parsed.username or parsed.password or parsed.query or parsed.fragment):
        raise ValueError("Base URL 需为不含账号、密码或查询参数的 HTTP(S) 地址")
    if len(values["model"]) > 200 or len(values["api_key"]) > 8192:
        raise ValueError("连接设置过长")
    return {"base_url": values["base_url"].rstrip("/"), "model": values["model"]}, values["api_key"]


class Manager:
    def __init__(self, runtime: Path, *, repository: JobRepository | None = None,
                 storage: JobStorage | None = None):
        self.runtime = runtime.resolve()
        self.runtime.mkdir(parents=True, exist_ok=True)
        self.repository = repository if repository is not None else SQLiteJobRepository(self.runtime / "jobs.sqlite3")
        self.storage = storage if storage is not None else LocalJobStorage(self.runtime)
        # Compatibility for local diagnostics; HTTP handlers do not use SQLite.
        self.db = getattr(self.repository, "path", None)
        self.lock = threading.RLock()
        self.logs: dict[str, deque] = {}
        self.cursors: dict[str, int] = {}
        self.active: str | None = None
        self.process: subprocess.Popen | None = None
        self.watcher: threading.Thread | None = None
        self.orphans: set[str] = set()
        self.resume_cache: dict[str, tuple[tuple, tuple[bool, str | None]]] = {}
        # Recover only workers whose OS execution lock has been released.
        for job in self.repository.all():
            if job["status"] in ACTIVE:
                self.orphans.add(job["id"])
                self.recover_orphan(job)

    def recover_orphan(self, job: dict) -> None:
        """Reconcile an inherited worker without launching or interrupting it."""
        with self.lock:
            if job["id"] not in self.orphans or (self.process is not None and self.active == job["id"]):
                return
            folder = self.workspace(job)
            try:
                # Rotate the pending token under both locks. A child which had
                # not yet acquired execution when its parent died is now stale.
                with launch_reservation(folder):
                    try:
                        progress = json.loads((folder / "progress.json").read_text(encoding="utf-8"))
                        state = progress.get("status")
                    except (OSError, ValueError):
                        state = None
                    job["status"] = state if state in TERMINAL else "stopped"
                    self.storage.publish(job["storage_key"])
                    self.save(job)
            except ExecutionBusy:
                self.active = job["id"]
                if job["status"] not in ACTIVE:
                    job["status"] = "running"
                    self.save(job)
                return
            except Exception:
                self.append(job["id"], traceback.format_exc())
                job["status"] = "failed"
                self.save(job)
            self.orphans.discard(job["id"])
            if self.active == job["id"] and self.process is None:
                self.active = None

    def refresh_orphans(self) -> None:
        with self.lock:
            for job_id in tuple(self.orphans):
                job = self.repository.get(job_id)
                if job is not None:
                    self.recover_orphan(job)

    def save(self, job: dict) -> dict:
        job.update(normalize_job(job))
        job["updated_at"] = now()
        self.repository.save(job)
        return job

    def workspace(self, job: dict) -> Path:
        return self.storage.workspace(job["storage_key"])

    def get(self, job_id: str, *, owner_id: str | None = None) -> dict:
        # Omitting owner_id is reserved for internal worker lifecycle handling.
        if not re.fullmatch(r"[0-9a-f]{32}", job_id):
            raise HTTPException(404, "任务不存在")
        with self.lock:
            job = self.repository.get(job_id, owner_id=owner_id)
            if job is None:
                raise HTTPException(404, "任务不存在")
            if job_id in self.orphans:
                self.recover_orphan(job)
        # Verify both the stored ID and request owner before accessing files.
        folder = self.workspace(job)
        if "run_settings" not in job:
            # Older tasks stored only concurrency alongside connection settings.
            try:
                saved = json.loads((folder / "settings.json").read_text(encoding="utf-8"))
                job["run_settings"] = normalize_run_settings(saved)
            except (OSError, ValueError, TypeError):
                job["run_settings"] = dict(DEFAULT_RUN_SETTINGS)
        try:
            progress = json.loads((folder / "progress.json").read_text(encoding="utf-8"))
            job["completed"] = progress["completed"]
            job["total"] = progress["total"]
            if job["status"] == "running" and progress.get("status") in {"preparing", "running"}:
                job["status"] = progress["status"]
        except (OSError, ValueError, KeyError):
            pass
        job["results_available"] = ((folder / "analysis_results.json").is_file()
                                    or any((folder / "checkpoint").glob("*.json")))
        # The report is rendered only when opened, using this job's own results.
        job["report_available"] = job["status"] == "completed" and job["results_available"]
        job["resume_available"], job["resume_unavailable_reason"] = self.resume_state(job)
        return job

    def resume_state(self, job: dict, *, refresh: bool = False) -> tuple[bool, str | None]:
        """Cache terminal validation; every actual resume validates again.

        Polls stat only a few job files. They never repeatedly parse all uploaded
        trajectories or hash the engine. Out-of-band input changes are caught by
        fresh validation under the execution lock at the resume endpoint.
        """
        if job["status"] not in {"stopped", "failed"}:
            return False, None
        folder = self.workspace(job)
        paths = ("progress.json", "checkpoint.json", "checkpoint", "settings.json", "trajectory_metadata.json")
        try:
            stamp = (job["status"], *( (path.stat().st_mtime_ns, path.stat().st_size)
                       if path.exists() else None for path in (folder / name for name in paths)))
            with self.lock:
                cached = self.resume_cache.get(job["id"])
                if not refresh and cached is not None and cached[0] == stamp:
                    return cached[1]
            progress = json.loads((folder / "progress.json").read_text(encoding="utf-8")) if (folder / "progress.json").exists() else {}
            if job["status"] == "failed" and progress.get("failure_kind") == "analysis":
                state = (False, "分析调用已全部结束，没有待继续的调用")
            else:
                from .worker import validate_resume
                validate_resume(folder, require_checkpoint=job["status"] == "failed")
                state = (True, None)
        except (ValueError, TypeError, KeyError) as exc:
            message = str(exc)
            reason = message if message in {"没有可继续的检查点", "分析调用已全部结束，没有待继续的调用"} else "检查点缺失、损坏或与当前输入、配置及代码不兼容"
            state = (False, reason)
        except Exception:
            state = (False, "检查点缺失、损坏或与当前输入、配置及代码不兼容")
            # Failed stat/read operations are not cached because they may recover.
            return state
        with self.lock:
            self.resume_cache[job["id"]] = (stamp, state)
        return state

    def current(self, *, owner_id: str = LOCAL_OWNER_ID) -> dict | None:
        job = self.repository.latest(owner_id=owner_id)
        return self.get(job["id"], owner_id=owner_id) if job else None

    def append(self, job_id: str, text: str, secret: str = "") -> None:
        if secret:
            text = text.replace(secret, "[REDACTED]")
        with self.lock:
            for line in text.replace("\r", "\n").splitlines():
                number = self.cursors.get(job_id, 0) + 1
                self.cursors[job_id] = number
                self.logs.setdefault(job_id, deque(maxlen=1000)).append({"id": number, "text": line[:16000]})

    def start(self, job: dict, secret: str) -> dict:
        with self.lock:
            self.refresh_orphans()
            if self.active is not None and self.active != job["id"]:
                raise HTTPException(409, "已有任务正在运行")
            if self.process is not None:
                raise HTTPException(409, "任务仍在停止，请稍后继续")
            self.active = job["id"]
            try:
                folder = self.workspace(job)
                with launch_reservation(folder) as reservation:
                    (folder / "stop.request").unlink(missing_ok=True)
                    # An old terminal status must not survive startup.
                    (folder / "progress.json").unlink(missing_ok=True)
                    job.update(status="preparing", resume_available=False, resume_unavailable_reason=None)
                    self.save(job)
                    env = os.environ.copy()
                    env.update(LLM_API_KEY=secret, PYTHONUNBUFFERED="1", PYTHONIOENCODING="utf-8")
                    env[LAUNCH_TOKEN_ENV] = reservation.token
                    self.process = subprocess.Popen(
                        [sys.executable, "-u", "-m", "webapp.worker", str(folder)], cwd=ROOT,
                        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                        encoding="utf-8", errors="replace", bufsize=1,
                        creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    )
            except ExecutionBusy:
                self.orphans.add(job["id"])
                # The other worker owns the existing progress and stop marker.
                raise HTTPException(409, "该任务的分析进程仍在运行，请稍后再继续") from None
            except Exception as exc:
                self.append(job["id"], "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)), secret)
                self.active = None
                job["status"] = "failed"
                return self.save(job)
            self.watcher = threading.Thread(target=self.watch, args=(job["id"], self.process, secret), daemon=True)
            self.watcher.start()
            job["status"] = "running"
            return self.save(job)

    def watch(self, job_id: str, proc: subprocess.Popen, secret: str) -> None:
        assert proc.stdout is not None
        # The process owns its secret only until it exits; logs never go to disk.
        try:
            for line in proc.stdout:
                self.append(job_id, line, secret)
            code = proc.wait()
            with self.lock:
                job = self.get(job_id)
                folder = self.workspace(job)
                if code == REFUSED_EXIT_CODE:
                    # A duplicate/stale launch must not overwrite the live
                    # worker's status or publish its unfinished workspace.
                    self.orphans.add(job_id)
                    return
                try:
                    progress = json.loads((folder / "progress.json").read_text(encoding="utf-8"))
                    state = progress.get("status")
                except (OSError, ValueError):
                    state = None
                if state not in TERMINAL:
                    state = "stopped" if (folder / "stop.request").exists() else "failed"
                    if state == "failed":
                        self.append(job_id, f"Worker exited with code {code}")
                if code != 0 and state == "completed":
                    state = "failed"
                # Persist completed output and partial checkpoints before the
                # repository advertises a terminal job. Local storage is immediate.
                self.storage.publish(job["storage_key"])
                job["status"] = state
                self.save(job)
        except Exception as exc:
            self.append(job_id, "".join(traceback.format_exception(type(exc), exc, exc.__traceback__)), secret)
            try:
                with self.lock:
                    # Do not re-read a workspace that may itself have failed.
                    job = self.repository.get(job_id)
                    if job is not None:
                        job["status"] = "failed"
                        self.save(job)
            except Exception as save_error:
                self.append(job_id, "".join(traceback.format_exception(
                    type(save_error), save_error, save_error.__traceback__)), secret)
        finally:
            try:
                proc.stdout.close()
            finally:
                with self.lock:
                    self.active = None
                    self.process = None
                    if job_id in self.orphans:
                        self.refresh_orphans()

    def stop(self, job_id: str, *, owner_id: str | None = None) -> dict:
        with self.lock:
            job = self.get(job_id, owner_id=owner_id)
            if job["status"] in ACTIVE:
                (self.workspace(job) / "stop.request").touch()
                job["status"] = "stopping"
                self.save(job)
            return job

    def close(self) -> None:
        with self.lock:
            proc, job_id = self.process, self.active
            if proc and job_id:
                self.stop(job_id)
        if proc:
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=5)
            if self.watcher:
                self.watcher.join(timeout=5)


def create_app(runtime: Path | None = None, *, repository: JobRepository | None = None,
               storage: JobStorage | None = None) -> FastAPI:
    manager = Manager(runtime or Path(os.environ.get("TA_WEB_DATA", ROOT / "webapp" / "runtime")),
                      repository=repository, storage=storage)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        yield
        await asyncio.to_thread(manager.close)

    app = FastAPI(title="TrajectoryAnalyzer", lifespan=lifespan, docs_url=None, redoc_url=None)
    app.state.manager = manager
    allowed_hosts = os.environ.get("TA_ALLOWED_HOSTS", "localhost,127.0.0.1,[::1],testserver").split(",")
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=allowed_hosts)

    @app.middleware("http")
    async def local_origin(request: Request, call_next):
        if request.method not in {"GET", "HEAD", "OPTIONS"}:
            origin = request.headers.get("origin")
            allowed = os.environ.get("TA_ALLOWED_ORIGINS", "http://localhost:8765,http://127.0.0.1:8765,http://localhost:5173,http://127.0.0.1:5173").split(",")
            if origin and origin not in allowed:
                return JSONResponse({"detail": "请求来源不允许"}, status_code=403)
        response = await call_next(request)
        if request.url.path.startswith("/api"):
            response.headers["Cache-Control"] = "no-store"
        response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/api/health")
    def health():
        return {"ok": True}

    @app.get("/api/settings")
    def settings():
        return {"default_config_name": "默认配置", "protocol": "responses", "concurrency": DEFAULT_RUN_SETTINGS["concurrency"],
                "runtime_defaults": dict(DEFAULT_RUN_SETTINGS)}

    @app.post("/api/connection/test")
    async def test_connection(request: Request):
        try:
            settings, secret = connection_settings(await request.json())
        except (ValueError, TypeError) as exc:
            raise HTTPException(400, str(exc)) from None
        started = time.monotonic()
        try:
            # One small Responses request verifies the supplied key and model,
            # not merely whether an unauthenticated health endpoint is reachable.
            async with AsyncOpenAI(api_key=secret, base_url=settings["base_url"],
                                   timeout=20, max_retries=0) as client:
                response = await asyncio.wait_for(client.responses.create(
                    model=settings["model"],
                    instructions="Connection test. Reply with a JSON object.",
                    # JSON-mode gateways may validate input independently of
                    # instructions, so the user message must also mention JSON.
                    input=[{"role": "user", "content": 'Return a JSON object: {"ok": true}.'}],
                    text={"format": {"type": "json_object"}},
                    max_output_tokens=16,
                ), timeout=20)
                if response.error:
                    error = response.error
                    raise RuntimeError(error.model_dump_json() if hasattr(error, "model_dump_json") else str(error))
                # Reasoning models may consume this deliberately tiny output
                # budget. A token-limited response still proves connectivity.
                if response.status not in {"completed", "incomplete"}:
                    raise RuntimeError(f"Response status: {response.status}")
        except Exception as exc:
            detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            raise HTTPException(502, detail.replace(secret, "[REDACTED]")) from None
        return {"ok": True, "elapsed_ms": round((time.monotonic() - started) * 1000)}

    @app.get("/api/jobs/current")
    def current(owner_id: str = Depends(current_owner_id)):
        return manager.current(owner_id=owner_id)

    @app.post("/api/jobs", status_code=201)
    async def create_job(request: Request, owner_id: str = Depends(current_owner_id)):
        job_id = uuid.uuid4().hex
        with manager.lock:
            manager.refresh_orphans()
            if manager.active is not None:
                raise HTTPException(409, "已有任务正在运行")
            manager.active = job_id  # Includes upload time, preventing concurrent submissions.
        secret = ""
        committed = False
        workspace_created = False
        try:
            async with upload_form(request, max_file_bytes=MAX_FILE_BYTES, max_total_bytes=MAX_BYTES,
                                   max_metadata_bytes=MAX_METADATA_BYTES) as form:
                settings_raw = form.get("settings", "{}")
                if not isinstance(settings_raw, str) or len(settings_raw.encode("utf-8")) > 1024 * 1024:
                    raise ValueError("无效或过长的运行设置")
                submitted = json.loads(settings_raw)
                settings, secret = connection_settings(submitted)
                run_settings = normalize_run_settings(submitted)
                settings.update(run_settings)
                metadata_raw = form.get("metadata", "[]")
                if (not isinstance(metadata_raw, str)
                        or len(metadata_raw.encode("utf-8")) > MAX_METADATA_BYTES):
                    raise ValueError("轨迹信息超过限制：4 MB")
                overrides = normalize_overrides(json.loads(metadata_raw))
                files = form.getlist("files")
                if not files or any(not isinstance(f, UploadFile) for f in files):
                    raise ValueError("请选择包含轨迹的文件夹")
                config = form.get("config")
                if config is not None and not isinstance(config, UploadFile):
                    raise ValueError("无效的配置文件")
                config_name = "默认配置"
                if config:
                    raw = await config.read(64 * 1024 + 1)
                    if len(raw) > 64 * 1024:
                        raise ValueError("配置文件超过 64 KB")
                    names = raw.decode("utf-8-sig")
                    config_name = PurePosixPath((config.filename or "配置.txt").replace("\\", "/")).name
                else:
                    names = (ROOT / "webapp" / "default_analyzers.txt").read_text(encoding="utf-8-sig")
                analyzers = [n.strip() for n in names.splitlines() if n.strip() and not n.lstrip().startswith("#")]
                if not analyzers or len(analyzers) > 500 or any(not re.fullmatch(r"[a-zA-Z_][a-zA-Z0-9_]*", n) for n in analyzers):
                    raise ValueError("配置文件需每行填写一个 Analyzer 名称")
                settings["analyzers"] = list(dict.fromkeys(analyzers))
                folder = manager.storage.create(job_id)
                workspace_created = True
                input_dir = folder / "input"
                input_dir.mkdir()
                accepted = 0
                paths = set()
                roots = set()
                for upload in files:
                    # Multipart parsers may strip legacy Windows absolute paths
                    # before exposing filename; reject those in the source header.
                    disposition = upload.headers.get("content-disposition", "")
                    if re.search(r'filename\s*=\s*"?(?:[a-zA-Z]:|\\\\|//)', disposition, re.I):
                        raise ValueError("无效的文件路径：请上传文件夹内的相对路径")
                    path = upload_path(upload.filename or "")
                    roots.add(path.parts[0])
                    # Only JSON inputs are needed by the analyzer; auxiliary assets remain local.
                    if path.suffix.lower() not in {".json", ".jsonl"} or path.name.lower().endswith(".source.json"):
                        continue
                    canonical = path.as_posix().casefold()
                    if canonical in paths:
                        raise ValueError(f"重复的文件路径：{path.as_posix()}")
                    paths.add(canonical)
                    target = filesystem_path(input_dir / path)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with target.open("xb") as output:
                        while chunk := await upload.read(1024 * 1024):
                            await asyncio.to_thread(output.write, chunk)
                    accepted += 1
                if not accepted:
                    raise ValueError("文件夹中没有 JSON 或 JSONL 文件")
                if overrides:
                    # Validate selectors against actual normalized trajectories before
                    # starting a worker; uploaded source files remain untouched.
                    items = await asyncio.to_thread(load_inputs, input_dir, log=lambda _: None)
                    apply_metadata_overrides(items, overrides)
                (folder / "trajectory_metadata.json").write_text(
                    json.dumps(overrides, ensure_ascii=False), encoding="utf-8")
                (folder / "settings.json").write_text(json.dumps(settings, ensure_ascii=False), encoding="utf-8")
                await asyncio.to_thread(manager.storage.publish, job_id)
                job = {"id": job_id, "status": "preparing", "folder_name": next(iter(roots)) if len(roots) == 1 else "上传的文件夹",
                       "owner_id": owner_id, "upload_id": job_id, "storage_key": job_id,
                       "config_name": config_name, "run_settings": run_settings,
                       "base_url": settings["base_url"], "model": settings["model"],
                       "completed": 0, "total": 0, "report_available": False, "results_available": False,
                       "created_at": now(), "updated_at": now()}
                with manager.lock:
                    manager.logs.clear()
                    manager.cursors.clear()
                    manager.save(job)
                    committed = True
                    return manager.start(job, secret)
        except (ValueError, UnicodeError, OSError) as exc:
            message = str(exc).replace(secret, "[REDACTED]") if secret else str(exc)
            raise HTTPException(400, message) from None
        finally:
            if not committed:
                with manager.lock:
                    manager.active = None
                # Storage validates the exact newly created key before deletion.
                if workspace_created:
                    manager.storage.discard(job_id)

    @app.get("/api/jobs/{job_id}")
    def get_job(job_id: str, owner_id: str = Depends(current_owner_id)):
        return manager.get(job_id, owner_id=owner_id)

    @app.get("/api/jobs/{job_id}/logs")
    def logs(job_id: str, after: int | None = None, owner_id: str = Depends(current_owner_id)):
        manager.get(job_id, owner_id=owner_id)
        with manager.lock:
            return {"lines": [line for line in manager.logs.get(job_id, ()) if after is not None and line["id"] > after],
                    "cursor": manager.cursors.get(job_id, 0)}

    @app.get("/api/jobs/{job_id}/results")
    def completed_results(job_id: str, owner_id: str = Depends(current_owner_id)):
        job = manager.get(job_id, owner_id=owner_id)
        try:
            return list_results(manager.workspace(job), terminal=job["status"] in TERMINAL)
        except ResultNotReady as exc:
            raise HTTPException(409, str(exc)) from None

    @app.get("/api/jobs/{job_id}/results/{result_id}")
    def trajectory_result(job_id: str, result_id: str, owner_id: str = Depends(current_owner_id)):
        job = manager.get(job_id, owner_id=owner_id)
        try:
            return get_result(manager.workspace(job), result_id, terminal=job["status"] in TERMINAL)
        except FileNotFoundError:
            raise HTTPException(404, "轨迹结果不存在") from None
        except ResultNotReady as exc:
            raise HTTPException(409, str(exc)) from None

    @app.post("/api/jobs/{job_id}/stop")
    def stop_job(job_id: str, owner_id: str = Depends(current_owner_id)):
        return manager.stop(job_id, owner_id=owner_id)

    @app.post("/api/jobs/{job_id}/resume")
    async def resume_job(job_id: str, request: Request, owner_id: str = Depends(current_owner_id)):
        try:
            body = await request.json()
            key = body.get("api_key") if isinstance(body, dict) else None
            if (not isinstance(key, str) or not key.strip() or len(key) > 8192
                    or any(ord(char) < 32 or ord(char) == 127 for char in key)):
                raise ValueError("请重新输入 API Key")
        except (ValueError, TypeError):
            raise HTTPException(400, "请重新输入 API Key") from None
        with manager.lock:
            job = manager.get(job_id, owner_id=owner_id)
            if job["status"] not in {"stopped", "failed"}:
                raise HTTPException(409, "任务当前不可继续")
            try:
                with execution_snapshot(manager.workspace(job)):
                    available, reason = manager.resume_state(job, refresh=True)
                    if not available:
                        raise HTTPException(409, reason or "任务当前不可继续")
            except ExecutionBusy:
                raise HTTPException(409, "该任务的分析进程仍在运行，请稍后再继续") from None
            return manager.start(job, key.strip())

    @app.get("/api/jobs/{job_id}/download")
    def download(job_id: str, owner_id: str = Depends(current_owner_id)):
        with manager.lock:
            job = manager.get(job_id, owner_id=owner_id)
            if job["status"] in ACTIVE or not job["results_available"]:
                raise HTTPException(409, "分析结果尚未就绪")
            folder = manager.workspace(job)
            try:
                # Keep both the process launch gate and the manager state stable
                # until the independent archive has been fully materialized.
                with execution_snapshot(folder):
                    rows = read_result_snapshot(folder)
                    names = OUTPUT_NAMES if job["status"] == "completed" else ("analysis_results.json", "trajectory_metadata.json")
                    return result_archive(folder, names, results=rows)
            except ExecutionBusy:
                raise HTTPException(409, "分析进程仍在运行，请稍后下载") from None
            except ResultNotReady as exc:
                raise HTTPException(409, str(exc)) from None

    @app.get("/api/jobs/{job_id}/report")
    def report(job_id: str, owner_id: str = Depends(current_owner_id)):
        job = manager.get(job_id, owner_id=owner_id)
        if not job["report_available"]:
            raise HTTPException(409, "报告入口尚不可用")
        try:
            folder = manager.workspace(job)
            rows = prepare_report_rows(read_completed_results(folder, terminal=True), folder / "input")
        except ResultNotReady as exc:
            raise HTTPException(409, str(exc)) from None
        if not rows:
            raise HTTPException(409, "没有已完成的轨迹结果")
        try:
            # Rendering uses only the authorized job ID. Query parameters cannot
            # redirect the renderer to another task or an arbitrary data URL.
            html = render_report(rows, folder / "input")
        except Exception as exc:
            detail = "".join(traceback.format_exception(type(exc), exc, exc.__traceback__))
            manager.append(job_id, detail)
            raise HTTPException(500, detail) from None
        return HTMLResponse(html, headers={"Content-Disposition": 'inline; filename="report.html"'})

    @app.get("/api/jobs/{job_id}/report-data")
    def report_data(job_id: str, owner_id: str = Depends(current_owner_id)):
        job = manager.get(job_id, owner_id=owner_id)
        if job["status"] != "completed":
            raise HTTPException(409, "分析尚未完成")
        try:
            folder = manager.workspace(job)
            return prepare_report_rows(read_completed_results(folder, terminal=True), folder / "input")
        except ResultNotReady as exc:
            raise HTTPException(409, str(exc)) from None

    dist = ROOT / "webapp" / "frontend" / "dist"
    if dist.is_dir():
        app.mount("/", StaticFiles(directory=dist, html=True), name="frontend")
    else:
        @app.get("/")
        def unbuilt():
            return JSONResponse({"detail": "请先在 webapp/frontend 执行 npm install 和 npm run build"}, status_code=503)
    return app
