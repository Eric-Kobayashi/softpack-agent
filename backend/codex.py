from __future__ import annotations

from pathlib import Path
from datetime import datetime
import subprocess
from loguru import logger


WORKSPACE = "/home/ubuntu/work/softpack-agent"
LOG_DIR = Path(WORKSPACE) / "logs"


def _ensure_logs_dir() -> None:
    LOG_DIR.mkdir(parents=True, exist_ok=True)


def _timestamp() -> str:
    return datetime.now().strftime("%Y%m%d%H%M%S")


def start_exec(prompt: str, mode: str, pkg: str) -> dict:
    """Start a Codex agent run with the given prompt.

    Returns a dict containing the process id and the log file path.
    """
    _ensure_logs_dir()
    ts = _timestamp()
    logfile = LOG_DIR / f"{mode}-recipe-{pkg}-{ts}.log"

    cmd = [
        "codex",
        "exec",
        "--sandbox",
        "danger-full-access",
        "--model",
        "gpt-5.1-codex",
        prompt,
    ]

    logger.info("starting codex exec mode={mode} pkg={pkg} log={log}", mode=mode, pkg=pkg, log=str(logfile))
    log_handle = open(logfile, "wb")
    proc = subprocess.Popen(
        cmd,
        stdout=log_handle,
        stderr=subprocess.STDOUT,
        cwd=WORKSPACE,
    )

    logger.info("codex started pid={pid}", pid=proc.pid)
    return {"pid": proc.pid, "log": str(logfile)}


