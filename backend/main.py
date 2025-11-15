from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse
from typing import AsyncGenerator
from loguru import logger
from pathlib import Path
from pydantic import BaseModel
from backend import codex
from backend import branches
from backend import sources
from typing import Any
from datetime import datetime
from threading import Thread, Lock
import uuid
from backend.post_install import supervise_create_flow
from backend.post_install import supervise_debug_flow
from backend.task_control import TaskControl
import asyncio
import os
import time
import subprocess
import shlex
from urllib.parse import urlparse, parse_qs, unquote

app = FastAPI(title="Softpack Agent API")

# Configure loguru file sink
try:
    logs_dir = Path("/home/ubuntu/work/softpack-agent/logs")
    logs_dir.mkdir(parents=True, exist_ok=True)
    logger.add(logs_dir / "backend.log", rotation="5 MB", retention=5, enqueue=True, backtrace=True, diagnose=False)
except Exception:
    # Fallback silently; stdout logging remains
    pass

# Enable permissive CORS for the lightweight frontend
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)




@app.get("/status/busy")
async def status_busy() -> dict[str, bool]:
    return {"busy": TASK_LOCK.locked()}


@app.get("/status/queue")
async def status_queue() -> dict[str, Any]:
    with QUEUE_LOCK:
        queued = [
            {
                "id": item.get("id"),
                "kind": item.get("kind"),
                "summary": item.get("summary"),
                "enqueued_at": item.get("enqueued_at"),
                "user": ((item.get("data") or {}).get("sanger_id")),
            }
            for item in TASK_QUEUE
        ]
        current = None
        if CURRENT_TASK is not None:
            current = {
                "id": CURRENT_TASK.get("id"),
                "kind": CURRENT_TASK.get("kind"),
                "summary": CURRENT_TASK.get("summary"),
                "started_at": CURRENT_TASK.get("started_at"),
                "log": CURRENT_TASK.get("log"),
                "user": CURRENT_TASK.get("user"),
                "cancel_requested": bool(CURRENT_TASK.get("cancel_requested")),
            }
    return {"busy": TASK_LOCK.locked(), "current": current, "queue": queued, "length": len(queued)}


def _ensure_log_path(path: str) -> Path:
    p = Path(path).resolve()
    logs_dir = Path("/home/ubuntu/work/softpack-agent/logs").resolve()
    if not str(p).startswith(str(logs_dir)):
        raise HTTPException(status_code=400, detail="invalid log path")
    if not p.exists():
        raise HTTPException(status_code=404, detail="log not found")
    return p


async def _sse_log_stream(path: Path, poll_interval_s: float = 0.5) -> AsyncGenerator[bytes, None]:
    try:
        # Start near end for large files: read last ~8KB initial chunk if available
        with open(path, "rb") as fh:
            try:
                fh.seek(0, 2)
                size = fh.tell()
                start = max(0, size - 8192)
                fh.seek(start)
                initial = fh.read()
                if initial:
                    for line in initial.splitlines():
                        yield f"data: {line.decode(errors='ignore')}\n\n".encode()
            except Exception:
                pass

        # Follow new content
        last_pos = path.stat().st_size
        while True:
            await asyncio.sleep(poll_interval_s)
            try:
                current_size = path.stat().st_size
                if current_size < last_pos:
                    last_pos = 0
                if current_size > last_pos:
                    with open(path, "rb") as fh2:
                        fh2.seek(last_pos)
                        chunk = fh2.read(current_size - last_pos)
                        last_pos = current_size
                        for line in chunk.splitlines():
                            yield f"data: {line.decode(errors='ignore')}\n\n".encode()
            except FileNotFoundError:
                break
            except Exception:
                continue
    except asyncio.CancelledError:
        return


@app.get("/logs/stream")
async def stream_log(path: str):
    p = _ensure_log_path(path)
    return StreamingResponse(_sse_log_stream(p), media_type="text/event-stream")


@app.get("/logs/latest")
async def latest_log() -> dict[str, str]:
    try:
        logs_dir = Path("/home/ubuntu/work/softpack-agent/logs")
        if not logs_dir.exists():
            raise HTTPException(status_code=404, detail="no logs directory")
        # Find newest *.log by modification time
        # Exclude server logs; we only want agent run logs
        excluded = {"backend.log", "worker.log"}
        candidates = sorted(
            [p for p in logs_dir.glob("*.log") if p.is_file() and p.name not in excluded],
            key=lambda p: p.stat().st_mtime,
            reverse=True,
        )
        if not candidates:
            raise HTTPException(status_code=404, detail="no logs found")
        latest = candidates[0].resolve()
        # Ensure path stays under logs dir as defense-in-depth
        if not str(latest).startswith(str(logs_dir.resolve())):
            raise HTTPException(status_code=400, detail="invalid log path")
        return {"path": str(latest)}
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=500, detail="failed to read latest log")

# Global single-task gate to avoid spack-repo branch conflicts
TASK_LOCK: asyncio.Lock = asyncio.Lock()

# Simple in-process FIFO queue and state for visibility
QUEUE_LOCK: Lock = Lock()
TASK_QUEUE: list[dict[str, Any]] = []
CURRENT_TASK: dict[str, Any] | None = None
CURRENT_TASK_CONTROL: TaskControl | None = None
WORKER_STARTED: bool = False


class CreateRecipeRequest(BaseModel):
    sanger_id: str
    pkg: str
    url: str
    pkg_type: str  # "python", "r", or "other"
    version: str | None = None
    notes: str | None = None


class DebugRecipeRequest(BaseModel):
    sanger_id: str
    pkg: str | None = None
    env_url: str | None = None
    notes: str | None = None


def _canonical_spack_name(pkg: str, pkg_type: str) -> str:
    prefix = ""
    base = pkg

    t = (pkg_type or "").lower()
    if t == "python":
        prefix = "py-"
        if pkg.startswith("py-"): # sometimes users may put redundant prefixes
            base = pkg[3:]
    elif t == "r":
        prefix = "r-"
        if pkg.startswith("r-"):
            base = pkg[2:]

    base = (
        base
        .lower()
        .replace(".", "-")
        .replace("_", "-")
        .replace(" ", "-")
        .split("[")[0]
    )
    return f"{prefix}{base}"


@app.post("/recipes/create")
async def create_recipe(req: CreateRecipeRequest, background_tasks: BackgroundTasks):
    # Validate sanger_id and pkg_type
    allowed = {"python", "r", "other"}
    if not (isinstance(req.sanger_id, str) and req.sanger_id.strip()):
        raise HTTPException(status_code=422, detail="sanger_id is required")
    if req.pkg_type.lower() not in allowed:
        raise HTTPException(status_code=422, detail=f"pkg_type must be one of {sorted(allowed)}")

    spack_name = _canonical_spack_name(req.pkg, req.pkg_type)
    item_id, position = _enqueue_task(
        "create",
        f"create {spack_name}",
        {
            "sanger_id": req.sanger_id,
            "pkg": req.pkg,
            "url": req.url,
            "pkg_type": req.pkg_type,
            "version": req.version,
            "notes": req.notes,
        },
    )
    logger.info("enqueued create for {spack} position={pos}", spack=spack_name, pos=position)
    return {"status": "queued", "spack_name": spack_name, "id": item_id, "position": position}


@app.post("/recipes/debug")
async def debug_recipe(req: DebugRecipeRequest, background_tasks: BackgroundTasks):
    if not (isinstance(req.sanger_id, str) and req.sanger_id.strip()):
        raise HTTPException(status_code=422, detail="sanger_id is required")
    has_pkg = isinstance(req.pkg, str) and bool(req.pkg.strip())
    has_env = isinstance(req.env_url, str) and bool(req.env_url.strip())
    if has_pkg == has_env:
        # Either both provided or neither provided
        raise HTTPException(status_code=422, detail="Provide exactly one of pkg or env_url")

    if has_pkg:
        summary = f"debug {req.pkg}"
    else:
        summary = f"debug env:{_env_slug_from_url(req.env_url) or 'env'}"

    item_id, position = _enqueue_task(
        "debug",
        summary,
        {
            "sanger_id": req.sanger_id,
            "pkg": req.pkg,
            "env_url": req.env_url,
            "notes": req.notes,
        },
    )
    logger.info("enqueued debug request: {summary} position={pos}", summary=summary, pos=position)
    return {"status": "queued", "id": item_id, "position": position}


@app.post("/queue/cancel/{task_id}")
async def cancel_task(task_id: str):
    removed = _remove_task_from_queue(task_id)
    if removed:
        logger.info("cancelled queued task {task_id}", task_id=task_id)
        return {
            "id": task_id,
            "status": "cancelled",
            "state": "queued",
            "kind": removed.get("kind"),
            "summary": removed.get("summary"),
        }

    control, snapshot = _snapshot_current_task_for_cancel(task_id)
    if snapshot is not None:
        logger.info("cancelling current task {task_id}", task_id=task_id)
        if control is not None:
            control.request_cancel()
        return {
            "id": task_id,
            "status": "cancelling",
            "state": "current",
            "kind": snapshot.get("kind"),
            "summary": snapshot.get("summary"),
        }

    raise HTTPException(status_code=404, detail="task not found")


def _format_context(ctx: dict[str, Any]) -> str:
    local_exists = bool(ctx.get("local", {}).get("exists"))
    builtin = ctx.get("builtin", {})
    builtin_exists = bool(builtin.get("exists"))
    builtin_ref = builtin.get("ref")
    pypi = ctx.get("pypi", {})
    if not pypi or not pypi.get("checked", True):
        pypi_phrase = "not applicable"
    else:
        pypi_phrase = "found" if bool(pypi.get("exists")) else "not found"

    return (
        f"In our spack-repo: {'found' if local_exists else 'not found'}. "
        f"In official builtin Spack: {'found' if builtin_exists else 'not found'}. "
        f"On PyPI: {pypi_phrase}."
    )


def _proc_state(pid: int) -> str | None:
    try:
        with open(f"/proc/{pid}/stat", "r") as fh:
            parts = (fh.read() or "").split()
            if len(parts) >= 3:
                return parts[2]
    except Exception:
        pass
    try:
        with open(f"/proc/{pid}/status", "r") as fh:
            for line in fh:
                if line.startswith("State:"):
                    segs = line.split()
                    if len(segs) >= 2:
                        return segs[1]
    except Exception:
        pass
    return None


def _download_spack_logs_via_helper(env_url: str) -> str | None:
    """Use the helpers.sh download_spack_logs to fetch logs and return the local folder path."""
    try:
        quoted = shlex.quote(env_url)
        cmd = (
            f"source /home/ubuntu/work/softpack-agent/helpers.sh; "
            f"download_spack_logs {quoted} >/dev/null 2>&1; "
            f"echo $logdir"
        )
        proc = subprocess.run(["bash", "-lc", cmd], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, timeout=900)
        out = (proc.stdout or "").strip()
        last = out.splitlines()[-1].strip() if out else ""
        if last and os.path.isdir(last):
            return last
    except Exception:
        pass
    return None


def _env_slug_from_url(env_url: str) -> str | None:
    """Parse envId from the URL and convert to a safe slug. Returns None on failure."""
    try:
        parsed = urlparse(env_url)
        env_id = parse_qs(parsed.query).get("envId", [None])[0]
        if not env_id:
            return None
        decoded = unquote(env_id).strip().lower()
        if not decoded:
            return None
        for ch in ["\\", "/", " ", "_", ".", ":", "@"]:
            decoded = decoded.replace(ch, "-")
        slug = "".join(c for c in decoded if (c.isalnum() or c == "-"))
        while "--" in slug:
            slug = slug.replace("--", "-")
        slug = slug.strip("-")
        return slug or None
    except Exception:
        return None

def _wait_for_pid_exit(pid: int | None, poll_interval_s: float = 2.0, timeout_s: int | None = None) -> None:
    if not isinstance(pid, int) or pid <= 0:
        return
    start = time.time()
    logger.info("waiting for pid {pid} ...", pid=pid)
    while True:
        if not os.path.exists(f"/proc/{pid}"):
            return
        state = _proc_state(pid)
        if state == "Z":
            logger.warning("pid {pid} is zombie; treating as exited", pid=pid)
            return
        if timeout_s is not None and (time.time() - start) > timeout_s:
            return
        time.sleep(poll_interval_s)


# --- Simple background worker to process queued tasks ---
APP_LOOP: asyncio.AbstractEventLoop | None = None


def _enqueue_task(kind: str, summary: str, data: dict[str, Any]) -> tuple[str, int]:
    item_id = uuid.uuid4().hex[:12]
    item = {
        "id": item_id,
        "kind": kind,
        "summary": summary,
        "data": data,
        "enqueued_at": datetime.utcnow().isoformat(),
    }
    with QUEUE_LOCK:
        TASK_QUEUE.append(item)
        position = len(TASK_QUEUE)
    return item_id, position


def _remove_task_from_queue(task_id: str) -> dict[str, Any] | None:
    with QUEUE_LOCK:
        for idx, item in enumerate(TASK_QUEUE):
            if item.get("id") == task_id:
                removed = TASK_QUEUE.pop(idx)
                return {
                    "kind": removed.get("kind"),
                    "summary": removed.get("summary"),
                    "user": (removed.get("data") or {}).get("sanger_id"),
                }
    return None


def _snapshot_current_task_for_cancel(task_id: str) -> tuple[TaskControl | None, dict[str, Any] | None]:
    with QUEUE_LOCK:
        if CURRENT_TASK is None or CURRENT_TASK.get("id") != task_id:
            return None, None
        CURRENT_TASK["cancel_requested"] = True
        control = CURRENT_TASK_CONTROL
        snapshot = {
            "kind": CURRENT_TASK.get("kind"),
            "summary": CURRENT_TASK.get("summary"),
            "user": CURRENT_TASK.get("user"),
        }
    return control, snapshot


async def _acquire_task_lock() -> None:
    await TASK_LOCK.acquire()


async def _release_task_lock_if_locked() -> None:
    if TASK_LOCK.locked():
        TASK_LOCK.release()


def _queue_worker() -> None:
    global CURRENT_TASK, CURRENT_TASK_CONTROL
    while True:
        try:
            control: TaskControl | None = None
            # Fetch next task
            with QUEUE_LOCK:
                if not TASK_QUEUE:
                    next_item = None
                else:
                    next_item = TASK_QUEUE.pop(0)
                    CURRENT_TASK = {
                        "id": next_item.get("id"),
                        "kind": next_item.get("kind"),
                        "summary": next_item.get("summary"),
                        "started_at": datetime.utcnow().isoformat(),
                        "user": ((next_item.get("data") or {}).get("sanger_id")),
                        "cancel_requested": False,
                    }
                    CURRENT_TASK_CONTROL = TaskControl(str(next_item.get("id")))
                    control = CURRENT_TASK_CONTROL
            if not next_item:
                time.sleep(0.2)
                continue

            # Acquire the async lock via the main loop
            if APP_LOOP is not None:
                asyncio.run_coroutine_threadsafe(_acquire_task_lock(), APP_LOOP).result()

            kind = next_item.get("kind")
            data = next_item.get("data") or {}
            try:
                if kind == "create":
                    # Build context and prompt
                    spack_name = _canonical_spack_name(data["pkg"], data["pkg_type"])  # type: ignore[index]
                    do_pypi = (data.get("pkg_type", "").lower() == "python")
                    ctx = asyncio.run(sources.gather_context(
                        original_pkg_name=data["pkg"],  # type: ignore[index]
                        canonical_pkg_name=spack_name,
                        do_pypi=do_pypi,
                    ))
                    branch = branches.create_branch_for_create(spack_name)
                    version_clause = f" version {data.get('version')}" if data.get("version") else ""
                    context_lines = _format_context(ctx)
                    prompt = (
                        f"Create a new recipe for {spack_name}{version_clause} from {data['url']}\n"  # type: ignore[index]
                        f"{context_lines}"
                    )
                    notes = str(data.get("notes") or "").strip()
                    if notes:
                        prompt = prompt + f"\nAdditional notes: {notes}"
                    result = codex.start_exec(prompt=prompt, mode="add", pkg=spack_name)
                    try:
                        with QUEUE_LOCK:
                            if CURRENT_TASK is not None:
                                CURRENT_TASK["log"] = result.get("log")
                    except Exception:
                        pass
                    if control:
                        control.track_pid(result.get("pid"))
                    supervise_create_flow(
                        spack_name,
                        result.get("pid"),
                        branch,
                        result.get("log"),
                        data.get("sanger_id"),
                        task_control=control,
                    )
                elif kind == "debug":
                    has_pkg = isinstance(data.get("pkg"), str) and bool((data.get("pkg") or "").strip())
                    if has_pkg:
                        pkg = data.get("pkg")
                        do_pypi = str(pkg).startswith("py-")
                        original_for_pypi = str(pkg)[3:] if do_pypi and str(pkg).startswith("py-") else str(pkg)
                        ctx = asyncio.run(sources.gather_context(
                            original_pkg_name=original_for_pypi,
                            canonical_pkg_name=str(pkg),
                            do_pypi=do_pypi,
                        ))
                        branch = branches.create_branch_for_debug(str(pkg))
                        context_lines = _format_context(ctx)
                        prompt = (
                            f"Try installing and validating {pkg} and debug the errors iteratively, until it succeeds.\n"
                            f"{context_lines}"
                        )
                        notes = str(data.get("notes") or "").strip()
                        if notes:
                            prompt = prompt + f"\nAdditional notes: {notes}"
                        result = codex.start_exec(prompt=prompt, mode="debug", pkg=str(pkg))
                        try:
                            with QUEUE_LOCK:
                                if CURRENT_TASK is not None:
                                    CURRENT_TASK["log"] = result.get("log")
                        except Exception:
                            pass
                        if control:
                            control.track_pid(result.get("pid"))
                        supervise_debug_flow(
                            str(pkg),
                            result.get("pid"),
                            branch,
                            result.get("log"),
                            data.get("sanger_id"),
                            env_url=None,
                            task_control=control,
                        )
                    else:
                        env_url = str(data.get("env_url"))
                        target_slug = _env_slug_from_url(env_url) or "env"
                        branch = branches.create_branch_for_debug(target_slug)
                        logdir = _download_spack_logs_via_helper(env_url)
                        if not (isinstance(logdir, str) and os.path.isdir(logdir)):
                            raise RuntimeError("Failed to download environment logs")
                        prompt = (
                            f"A Softpack environment build failed; the environment logs have been downloaded locally to {logdir}.\n"
                            f"Use these logs to identify failing Spack package(s) and fix recipe(s) iteratively until installation succeeds.\n"
                            f"Start by inspecting the contents of {logdir}.\n"
                        )
                        notes = str(data.get("notes") or "").strip()
                        if notes:
                            prompt = prompt + f"\nAdditional notes: {notes}"
                        result = codex.start_exec(prompt=prompt, mode="debug", pkg="env")
                        try:
                            with QUEUE_LOCK:
                                if CURRENT_TASK is not None:
                                    CURRENT_TASK["log"] = result.get("log")
                        except Exception:
                            pass
                        if control:
                            control.track_pid(result.get("pid"))
                        supervise_debug_flow(
                            "env",
                            result.get("pid"),
                            branch,
                            result.get("log"),
                            data.get("sanger_id"),
                            env_url=env_url,
                            task_control=control,
                        )
                else:
                    logger.warning("unknown task kind: {kind}", kind=kind)
            finally:
                # Release lock and clear current
                if APP_LOOP is not None:
                    asyncio.run_coroutine_threadsafe(_release_task_lock_if_locked(), APP_LOOP).result()
                if control:
                    control.terminate_all()
                with QUEUE_LOCK:
                    CURRENT_TASK = None
                    CURRENT_TASK_CONTROL = None
        except Exception as e:
            logger.exception("Queue worker error: {err}", err=e)
            # Ensure we do not hold the lock on exceptions
            try:
                if APP_LOOP is not None:
                    asyncio.run_coroutine_threadsafe(_release_task_lock_if_locked(), APP_LOOP).result()
            except Exception:
                pass
            with QUEUE_LOCK:
                CURRENT_TASK = None
                CURRENT_TASK_CONTROL = None
            time.sleep(0.5)


def _start_worker_once() -> None:
    global WORKER_STARTED
    if WORKER_STARTED:
        return
    t = Thread(target=_queue_worker, name="queue-worker", daemon=True)
    t.start()
    WORKER_STARTED = True


@app.on_event("startup")
async def _startup_event() -> None:
    global APP_LOOP
    APP_LOOP = asyncio.get_running_loop()
    _start_worker_once()


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.main:app", host="0.0.0.0", port=8000)


