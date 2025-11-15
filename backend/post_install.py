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
from backend.task_control import TaskControl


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

def _git_merge_base_with_main() -> str | None:
    try:
        proc = subprocess.run(
            ["git", "merge-base", "origin/main", "HEAD"],
            cwd=str(SPACK_REPO_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        base = (proc.stdout or "").strip()
        return base or None
    except Exception:
        return None


def _git_changed_recipe_packages() -> list[str]:
    """Return a list of package names whose package.py changed on this branch vs main."""
    try:
        base = _git_merge_base_with_main() or "origin/main"
        diff = subprocess.run(
            ["git", "diff", "--name-only", f"{base}..HEAD"],
            cwd=str(SPACK_REPO_DIR),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            check=False,
        )
        files = (diff.stdout or "").splitlines()
        pkgs: list[str] = []
        for path in files:
            # Expect: packages/<name>/package.py
            parts = path.strip().split("/")
            if len(parts) == 3 and parts[0] == "packages" and parts[2] == "package.py":
                pkgs.append(parts[1])
        # Deduplicate preserving order
        seen: set[str] = set()
        out: list[str] = []
        for p in pkgs:
            if p not in seen:
                seen.add(p)
                out.append(p)
        return out
    except Exception:
        return []

def _push_remaining_changes(branch: str) -> None:
    """Stage and commit any remaining changes, then push the branch to origin."""
    try:
        # Always attempt to stage everything; commit may no-op
        subprocess.run(["git", "add", "-A"], cwd=str(SPACK_REPO_DIR), check=False, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        commit = subprocess.run(
            ["git", "commit", "-m", "[auto] finalize remaining changes"],
            cwd=str(SPACK_REPO_DIR),
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if commit.returncode == 0:
            logger.info("finalize commit created for branch {branch}", branch=branch)
        # Ensure we push the branch; set upstream if needed
        push = subprocess.run(
            ["git", "push", "-u", "origin", branch],
            cwd=str(SPACK_REPO_DIR),
            check=False,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        if push.returncode != 0:
            logger.warning("final push returned non-zero for {branch}: rc={rc} err={err}", branch=branch, rc=push.returncode, err=(push.stderr or '').strip())
    except Exception as e:
        logger.exception("final push step failed for {branch}: {err}", branch=branch, err=e)

def _prompt_commit_and_push(branch: str) -> None:
    prompt = (
        "If the installation of the changed recipe is successful, commit that recipe changes to the spack-repo at /home/ubuntu/spack-repo, then push to origin (there is a pre-commit hook that will check if the recipe has been installed to help you). Otherwise, do not commit that recipe. Do the above for all the changed recipes."
        f"Ensure the current branch is {branch}. Use a concise, clear commit message summarizing the recipe changes."
    )
    result = codex.start_exec(prompt=prompt, mode="commit", pkg=branch)
    pid = result.get("pid")
    if isinstance(pid, int) and pid > 0:
        _wait_for_pid_exit(pid)


def _cancelled(task_control: TaskControl | None) -> bool:
    return bool(task_control and task_control.is_cancelled())


def supervise_create_flow(
    spack_name: str,
    creation_pid: int | None,
    branch: str,
    create_log_path: str | None = None,
    sanger_id: str | None = None,
    task_control: TaskControl | None = None,
) -> None:
    logger.info("supervise start for {spack} on branch {branch}; creation_pid={pid}", spack=spack_name, branch=branch, pid=creation_pid)
    # Wait for the creation agent, if present
    if isinstance(creation_pid, int) and creation_pid > 0:
        if task_control:
            task_control.track_pid(creation_pid)
        _wait_for_pid_exit(creation_pid)
        if task_control:
            task_control.release_pid(creation_pid)
    logger.info("creation phase finished for {spack}", spack=spack_name)

    if _cancelled(task_control):
        logger.info("cancellation detected for {spack}; skipping debug cycles", spack=spack_name)
        return

    # Track latest log for attachment
    latest_log: str | None = create_log_path

    # Up to 3 debug cycles until installed
    for i in range(3):
        if _spack_is_installed(spack_name):
            logger.info("already installed, skipping debug cycles")
            break
        logger.info("debug cycle {cycle} for {spack}", cycle=i+1, spack=spack_name)
        prompt = _build_debug_prompt_for_pkg(spack_name)
        if _cancelled(task_control):
            logger.info("cancel requested before starting debug cycle for {spack}", spack=spack_name)
            return
        result = codex.start_exec(prompt=prompt, mode="debug", pkg=spack_name)
        pid = result.get("pid")
        log = result.get("log")
        if isinstance(log, str):
            latest_log = log
        if isinstance(pid, int) and pid > 0:
            if task_control:
                task_control.track_pid(pid)
            _wait_for_pid_exit(pid)
            if task_control:
                task_control.release_pid(pid)

        if _cancelled(task_control):
            logger.info("cancel requested after debug cycle for {spack}; exiting", spack=spack_name)
            return

    # If installed, ensure commits are made and pushed
    if _spack_is_installed(spack_name):
        logger.info("installation confirmed for {spack}", spack=spack_name)
        needs_commit_or_push = _git_has_uncommitted_changes() or _git_branch_ahead_of_remote(branch)
        logger.info("needs_commit_or_push = {flag}", flag=needs_commit_or_push)
        if needs_commit_or_push:
            _prompt_commit_and_push(branch)
        _push_remaining_changes(branch)
        if _cancelled(task_control):
            logger.info("skip notifications for {spack}; task cancelled", spack=spack_name)
            return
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
        if _cancelled(task_control):
            logger.info("skip failure notification for {spack}; task cancelled", spack=spack_name)
            return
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



def supervise_debug_flow(
    spack_name: str,
    debug_pid: int | None,
    branch: str,
    debug_log_path: str | None = None,
    sanger_id: str | None = None,
    env_url: str | None = None,
    task_control: TaskControl | None = None,
) -> None:
    """Wait for a single debug run to finish, then email status to HGI similar to create flow."""
    logger.info("supervise_debug_flow start for {spack} on branch {branch}; debug_pid={pid}", spack=spack_name, branch=branch, pid=debug_pid)
    # Wait for the debug agent, if present
    if isinstance(debug_pid, int) and debug_pid > 0:
        if task_control:
            task_control.track_pid(debug_pid)
        _wait_for_pid_exit(debug_pid)
        if task_control:
            task_control.release_pid(debug_pid)

    if _cancelled(task_control):
        logger.info("debug flow cancelled for {spack}; exiting", spack=spack_name)
        return

    # Determine success based on installation status
    if env_url:
        # Environment debug completion: finalize changes, then evaluate modified recipes
        needs_commit_or_push = _git_has_uncommitted_changes() or _git_branch_ahead_of_remote(branch)
        logger.info("[env-debug] needs_commit_or_push = {flag}", flag=needs_commit_or_push)
        if needs_commit_or_push:
            _prompt_commit_and_push(branch)
        _push_remaining_changes(branch)

        if _cancelled(task_control):
            logger.info("env debug flow cancelled before notification; exiting", spack=spack_name)
            return

        modified_pkgs = _git_changed_recipe_packages()
        installed_pkgs = [p for p in modified_pkgs if _spack_is_installed(p)]
        failed_pkgs = [p for p in modified_pkgs if p not in installed_pkgs]
        pr_url = f"https://github.com/wtsi-hgi/spack-repo/compare/main...{branch}"

        # Success iff all modified packages installed and at least one was modified
        success = len(modified_pkgs) > 0 and len(failed_pkgs) == 0
        try:
            if _cancelled(task_control):
                logger.info("env debug flow cancelled during notification; aborting emails")
                return
            if success:
                get_notifier().notify_debug_success(
                    None,
                    branch,
                    log_path=debug_log_path,
                    env_url=env_url,
                    sanger_id=sanger_id,
                    modified_packages=modified_pkgs,
                    installed_packages=installed_pkgs,
                    failed_packages=failed_pkgs,
                    pr_url=pr_url,
                )
            else:
                get_notifier().notify_debug_failure(
                    None,
                    branch,
                    log_path=debug_log_path,
                    env_url=env_url,
                    sanger_id=sanger_id,
                    modified_packages=modified_pkgs,
                    installed_packages=installed_pkgs,
                    failed_packages=failed_pkgs,
                    pr_url=pr_url,
                )
        except Exception:
            pass
        return

    if _spack_is_installed(spack_name):
        logger.info("debug install success for {spack}", spack=spack_name)
        # As with create flow: ensure commits are made and pushed before notifying
        needs_commit_or_push = _git_has_uncommitted_changes() or _git_branch_ahead_of_remote(branch)
        logger.info("[debug] needs_commit_or_push = {flag}", flag=needs_commit_or_push)
        if needs_commit_or_push:
            _prompt_commit_and_push(branch)
        _push_remaining_changes(branch)
        if _cancelled(task_control):
            logger.info("cancel requested before debug success notification for {spack}", spack=spack_name)
            return
        try:
            # Align with env debug: include PR link and modified package lists
            modified_pkgs = _git_changed_recipe_packages()
            installed_pkgs = [p for p in modified_pkgs if _spack_is_installed(p)]
            failed_pkgs = [p for p in modified_pkgs if p not in installed_pkgs]
            pr_url = f"https://github.com/wtsi-hgi/spack-repo/compare/main...{branch}"
            get_notifier().notify_debug_success(
                spack_name if spack_name != "env" else None,
                branch,
                log_path=debug_log_path,
                env_url=env_url,
                sanger_id=sanger_id,
                modified_packages=modified_pkgs,
                installed_packages=installed_pkgs,
                failed_packages=failed_pkgs,
                pr_url=pr_url,
            )
        except Exception:
            pass
    else:
        logger.info("debug install failed for {spack}", spack=spack_name)
        if _cancelled(task_control):
            logger.info("cancel requested before debug failure notification for {spack}", spack=spack_name)
            return
        try:
            # Align with env debug: include PR link and modified package lists
            modified_pkgs = _git_changed_recipe_packages()
            installed_pkgs = [p for p in modified_pkgs if _spack_is_installed(p)]
            failed_pkgs = [p for p in modified_pkgs if p not in installed_pkgs]
            pr_url = f"https://github.com/wtsi-hgi/spack-repo/compare/main...{branch}"
            get_notifier().notify_debug_failure(
                spack_name if spack_name != "env" else None,
                branch,
                log_path=debug_log_path,
                env_url=env_url,
                sanger_id=sanger_id,
                modified_packages=modified_pkgs,
                installed_packages=installed_pkgs,
                failed_packages=failed_pkgs,
                pr_url=pr_url,
            )
        except Exception:
            pass

