from __future__ import annotations

from pathlib import Path
from datetime import datetime
import subprocess
from loguru import logger


WORKSPACE = "/home/ubuntu/work/softpack-agent"
SPACK_REPO_DIR = Path(WORKSPACE) / "spack-repo"


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d%H%M%S")


def _run_git(args: list[str]) -> None:
    if not SPACK_REPO_DIR.exists():
        raise FileNotFoundError(f"Missing spack-repo directory at {SPACK_REPO_DIR}")
    subprocess.run(["git", *args], cwd=SPACK_REPO_DIR, check=True)


def _create_branch_name(prefix: str, pkg: str) -> str:
    return f"{prefix}-{pkg}-{_timestamp()}"


def create_branch_for_create(pkg: str) -> str:
    branch = _create_branch_name("add-recipe", pkg)
    _run_git(["reset", "--hard", "origin/main"])
    _run_git(["checkout", "main"])  # align with upstream
    _run_git(["pull"])               # update
    _run_git(["checkout", "-b", branch])
    logger.info("created branch {branch} for package {pkg}", branch=branch, pkg=pkg)
    return branch


def create_branch_for_debug(pkg: str) -> str:
    branch = _create_branch_name("debug-recipe", pkg)
    _run_git(["reset", "--hard", "origin/main"])
    _run_git(["checkout", "main"])  # align with upstream
    _run_git(["pull"])               # update
    _run_git(["checkout", "-b", branch])
    logger.info("created debug branch {branch} for package {pkg}", branch=branch, pkg=pkg)
    return branch


