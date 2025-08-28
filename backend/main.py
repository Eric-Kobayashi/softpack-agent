from fastapi import FastAPI, HTTPException, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from fastapi.responses import StreamingResponse
from typing import AsyncGenerator
from loguru import logger
from pathlib import Path
from pydantic import BaseModel
from backend import codex
from backend import branches
from backend import sources
from typing import Any
from backend.post_install import supervise_create_flow
from backend.post_install import supervise_debug_flow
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

# Serve static frontend
FRONTEND_DIR = Path("/home/ubuntu/work/softpack-agent/frontend")
app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

# Root serves the SPA entrypoint if available
@app.get("/", include_in_schema=False)
async def index():
    index_path = FRONTEND_DIR / "index.html"
    if index_path.exists():
        return FileResponse(str(index_path))
    return {"status": "ok"}


@app.get("/status/busy")
async def status_busy() -> dict[str, bool]:
    return {"busy": TASK_LOCK.locked()}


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

# Global single-task gate to avoid spack-repo branch conflicts
TASK_LOCK: asyncio.Lock = asyncio.Lock()


class CreateRecipeRequest(BaseModel):
    sanger_id: str
    pkg: str
    url: str
    pkg_type: str  # "python", "r", or "other"
    version: str | None = None


class DebugRecipeRequest(BaseModel):
    sanger_id: str
    pkg: str | None = None
    env_url: str | None = None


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
    # Ensure only one task at a time
    if TASK_LOCK.locked():
        raise HTTPException(status_code=409, detail="Another task is in progress; please try again later")
    await TASK_LOCK.acquire()
    logger.info("/recipes/create lock acquired for {pkg} ({pkg_type})", pkg=req.pkg, pkg_type=req.pkg_type)
    # Validate sanger_id and pkg_type
    allowed = {"python", "r", "other"}
    if not (isinstance(req.sanger_id, str) and req.sanger_id.strip()):
        raise HTTPException(status_code=422, detail="sanger_id is required")
    if req.pkg_type.lower() not in allowed:
        raise HTTPException(status_code=422, detail=f"pkg_type must be one of {sorted(allowed)}")

    spack_name = _canonical_spack_name(req.pkg, req.pkg_type)

    try:
        do_pypi = req.pkg_type.lower() == "python"
        ctx = await sources.gather_context(
            original_pkg_name=req.pkg,
            canonical_pkg_name=spack_name,
            do_pypi=do_pypi,
        )
        branch = branches.create_branch_for_create(spack_name)
        version_clause = f" version {req.version}" if req.version else ""
        context_lines = _format_context(ctx)
        prompt = (
            f"Create a new recipe for {spack_name}{version_clause} from {req.url}.\n"
            f"{context_lines}"
        )
        result = codex.start_exec(prompt=prompt, mode="add", pkg=spack_name)
        # After creation completes, ensure it's installed; if not, run debug cycles (max 3)
        def _wrap_supervise_and_release() -> None:
            try:
                logger.info("supervise_create_flow starting for {spack}", spack=spack_name)
                supervise_create_flow(spack_name, result.get("pid"), branch, result.get("log"), req.sanger_id)
            finally:
                if TASK_LOCK.locked():
                    logger.info("releasing lock for {spack}", spack=spack_name)
                    TASK_LOCK.release()
        background_tasks.add_task(_wrap_supervise_and_release)
    except Exception as e:
        if TASK_LOCK.locked():
            TASK_LOCK.release()
        raise HTTPException(status_code=500, detail=str(e))
    return {"status": "started", "spack_name": spack_name, "branch": branch, **result}


@app.post("/recipes/debug")
async def debug_recipe(req: DebugRecipeRequest, background_tasks: BackgroundTasks):
    # Ensure only one task at a time
    if TASK_LOCK.locked():
        raise HTTPException(status_code=409, detail="Another task is in progress; please try again later")
    await TASK_LOCK.acquire()
    logger.info("/recipes/debug lock acquired for {pkg}", pkg=(req.pkg or "<env>"))
    if not (isinstance(req.sanger_id, str) and req.sanger_id.strip()):
        raise HTTPException(status_code=422, detail="sanger_id is required")
    has_pkg = isinstance(req.pkg, str) and bool(req.pkg.strip())
    has_env = isinstance(req.env_url, str) and bool(req.env_url.strip())
    if has_pkg == has_env:
        # Either both provided or neither provided
        raise HTTPException(status_code=422, detail="Provide exactly one of pkg or env_url")
    try:
        if has_pkg:
            do_pypi = req.pkg.startswith("py-")
            original_for_pypi = req.pkg[3:] if do_pypi and req.pkg.startswith("py-") else req.pkg
            ctx = await sources.gather_context(
                original_pkg_name=original_for_pypi,
                canonical_pkg_name=req.pkg,
                do_pypi=do_pypi,
            )
            branch = branches.create_branch_for_debug(req.pkg)
            context_lines = _format_context(ctx)
            prompt = (
                f"Try installing and validating {req.pkg} and debug the errors iteratively, until it succeeds.\n"
                f"{context_lines}"
            )
            result = codex.start_exec(prompt=prompt, mode="debug", pkg=req.pkg)
            pid = result.get("pid")
            log = result.get("log")
            # Supervise and notify, then release lock
            def _wrap_supervise_and_release() -> None:
                try:
                    logger.info("supervise_debug_flow starting for {spack}", spack=req.pkg)
                    supervise_debug_flow(req.pkg, pid, branch, log, req.sanger_id, env_url=None)
                finally:
                    if TASK_LOCK.locked():
                        logger.info("releasing lock for debug {pkg}", pkg=req.pkg)
                        TASK_LOCK.release()
            background_tasks.add_task(_wrap_supervise_and_release)
        else:
            # Environment URL flow: derive branch suffix from envId if possible
            target_slug = _env_slug_from_url(req.env_url) or "env"
            branch = branches.create_branch_for_debug(target_slug)
            logdir = _download_spack_logs_via_helper(req.env_url)
            if not (isinstance(logdir, str) and os.path.isdir(logdir)):
                if TASK_LOCK.locked():
                    TASK_LOCK.release()
                raise HTTPException(status_code=500, detail="Failed to download environment logs")
            prompt = (
                f"A Softpack environment build failed; the environment logs have been downloaded locally to {logdir}.\n"
                f"Use these logs to identify failing Spack package(s) and fix recipe(s) iteratively until installation succeeds.\n"
                f"Start by inspecting the contents of {logdir}.\n"
            )
            result = codex.start_exec(prompt=prompt, mode="debug", pkg="env")
            pid = result.get("pid")
            log = result.get("log")
            # Supervise and notify, then release lock (package is unknown; use 'env')
            def _wrap_supervise_and_release_env() -> None:
                try:
                    logger.info("supervise_debug_flow starting for env using logs at {path}", path=logdir)
                    supervise_debug_flow("env", pid, branch, log, req.sanger_id, env_url=req.env_url)
                finally:
                    if TASK_LOCK.locked():
                        logger.info("releasing lock for debug env")
                        TASK_LOCK.release()
            background_tasks.add_task(_wrap_supervise_and_release_env)
    except Exception as e:
        if TASK_LOCK.locked():
            TASK_LOCK.release()
        raise HTTPException(status_code=500, detail=str(e))
    return {"status": "started", "branch": branch, **result}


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


    


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("backend.main:app", host="0.0.0.0", port=8000)


