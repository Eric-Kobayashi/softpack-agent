from __future__ import annotations

from typing import Any
from pathlib import Path
import asyncio
import subprocess
import time
import os

from backend import codex
from backend import sources
from backend.notify import get_notifier
from loguru import logger


WORKSPACE = "/home/ubuntu/work/softpack-agent"
SPACK_REPO_DIR = Path(WORKSPACE) / "spack-repo"


def _proc_state(pid: int) -> str | None:
    """Return Linux /proc state code for pid if available (e.g., 'R','S','Z')."""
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
                    # Format: State:\tZ (zombie)
                    segs = line.split()
                    if len(segs) >= 2:
                        return segs[1]
    except Exception:
        pass
    return None


def _wait_for_pid_exit(pid: int, poll_interval_s: float = 2.0, timeout_s: int | None = None) -> None:
    start = time.time()
    logger.info("Waiting for pid {pid} to exit ...", pid=pid)
    while True:
        if not os.path.exists(f"/proc/{pid}"):
            logger.info("pid {pid} no longer exists", pid=pid)
            return
        state = _proc_state(pid)
        if state == "Z":
            # Treat zombie as exited to avoid hangs
            logger.warning("pid {pid} is zombie; treating as exited", pid=pid)
            return
        if timeout_s is not None and (time.time() - start) > timeout_s:
            logger.warning("timeout while waiting for pid {pid}; continuing", pid=pid)
            return
        time.sleep(poll_interval_s)


def _spack_is_installed(pkg: str) -> bool:
    try:
        proc = subprocess.run(
            ["spack", "find", "--json", pkg],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            check=False,
            text=True,
        )
        out = proc.stdout or ""
        installed = "\"packages\": []" not in out and "\"packages\":[]" not in out
        logger.info("spack is_installed({pkg}) => {installed}", pkg=pkg, installed=installed)
        return installed
    except Exception:
        return False


def _format_context(ctx: dict[str, Any]) -> str:
    local_exists = bool(ctx.get("local", {}).get("exists"))
    builtin_exists = bool(ctx.get("builtin", {}).get("exists"))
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


def _build_debug_prompt_for_pkg(pkg: str) -> str:
    do_pypi = pkg.startswith("py-")
    original_for_pypi = pkg[3:] if do_pypi else pkg
    ctx = asyncio.run(
        sources.gather_context(
            original_pkg_name=original_for_pypi,
            canonical_pkg_name=pkg,
            do_pypi=do_pypi,
        )
    )
    context_lines = _format_context(ctx)
    return (
        f"Try installing and validating {pkg} and debug the errors iteratively, until it succeeds.\n"
        f"{context_lines}"
    )


def _git_has_uncommitted_changes() -> bool:
    try:
        proc = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=str(SPACK_REPO_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        return (proc.stdout or "").strip() != ""
    except Exception:
        return False


def _git_branch_ahead_of_remote(branch: str) -> bool:
    try:
        # Check if remote branch exists
        ls = subprocess.run(
            ["git", "ls-remote", "--heads", "origin", branch],
            cwd=str(SPACK_REPO_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        remote_exists = (ls.stdout or "").strip() != ""
        if not remote_exists:
            # No remote branch yet => local is effectively ahead
            return True

        rev = subprocess.run(
            ["git", "rev-list", "--left-right", "--count", f"origin/{branch}...{branch}"],
            cwd=str(SPACK_REPO_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        out = (rev.stdout or "").strip()
        # Format: "behind ahead" counts
        parts = out.split()
        if len(parts) == 2:
            ahead = int(parts[1])
            return ahead > 0
        return False
    except Exception:
        return False


def _prompt_commit_and_push(branch: str) -> None:
    prompt = (
        "Commit all local changes in the spack-repo, then push to origin. "
        f"Ensure the current branch is {branch}. Use a concise, clear commit message summarizing the recipe changes."
    )
    result = codex.start_exec(prompt=prompt, mode="commit", pkg=branch)
    pid = result.get("pid")
    if isinstance(pid, int) and pid > 0:
        _wait_for_pid_exit(pid)


def supervise_create_flow(spack_name: str, creation_pid: int | None, branch: str, create_log_path: str | None = None, sanger_id: str | None = None) -> None:
    logger.info("supervise start for {spack} on branch {branch}; creation_pid={pid}", spack=spack_name, branch=branch, pid=creation_pid)
    # Wait for the creation agent, if present
    if isinstance(creation_pid, int) and creation_pid > 0:
        _wait_for_pid_exit(creation_pid)
    logger.info("creation phase finished for {spack}", spack=spack_name)

    # Track latest log for attachment
    latest_log: str | None = create_log_path

    # Up to 3 debug cycles until installed
    for i in range(3):
        if _spack_is_installed(spack_name):
            logger.info("already installed, skipping debug cycles")
            break
        logger.info("debug cycle {cycle} for {spack}", cycle=i+1, spack=spack_name)
        prompt = _build_debug_prompt_for_pkg(spack_name)
        result = codex.start_exec(prompt=prompt, mode="debug", pkg=spack_name)
        pid = result.get("pid")
        log = result.get("log")
        if isinstance(log, str):
            latest_log = log
        if isinstance(pid, int) and pid > 0:
            _wait_for_pid_exit(pid)

    # If installed, ensure commits are made and pushed
    if _spack_is_installed(spack_name):
        logger.info("installation confirmed for {spack}", spack=spack_name)
        needs_commit_or_push = _git_has_uncommitted_changes() or _git_branch_ahead_of_remote(branch)
        logger.info("needs_commit_or_push = {flag}", flag=needs_commit_or_push)
        if needs_commit_or_push:
            _prompt_commit_and_push(branch)
        # Notify success
        try:
            get_notifier().notify_success(
                spack_name,
                branch,
                log_path=latest_log,
                sender_email=(f"{sanger_id}@sanger.ac.uk" if sanger_id else None),
                recipient_email="hgi@sanger.ac.uk",
                sanger_id=sanger_id,
            )
        except Exception:
            pass
    else:
        # Notify failure
        try:
            get_notifier().notify_failure(
                spack_name,
                branch,
                cycles=3,
                log_path=latest_log,
                sender_email=(f"{sanger_id}@sanger.ac.uk" if sanger_id else None),
                recipient_email="hgi@sanger.ac.uk",
                sanger_id=sanger_id,
            )
        except Exception:
            pass


