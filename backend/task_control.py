from __future__ import annotations

import os
import signal
import time
from threading import Event, Lock
from typing import Iterable

from loguru import logger


def _valid_pid(pid: int | None) -> bool:
    return isinstance(pid, int) and pid > 0


def _terminate_pid(pid: int, grace_s: float = 1.0) -> None:
    if not _valid_pid(pid):
        return
    try:
        logger.info("sending SIGTERM to pid={pid}", pid=pid)
        os.kill(pid, signal.SIGTERM)
    except ProcessLookupError:
        return
    except PermissionError as exc:
        logger.warning("permission error terminating pid {pid}: {err}", pid=pid, err=exc)
        return
    except Exception as exc:
        logger.warning("unexpected error terminating pid {pid}: {err}", pid=pid, err=exc)
        return

    deadline = time.time() + grace_s
    while time.time() < deadline:
        if not os.path.exists(f"/proc/{pid}"):
            return
        time.sleep(0.1)

    try:
        if os.path.exists(f"/proc/{pid}"):
            logger.warning("pid {pid} survived SIGTERM; sending SIGKILL", pid=pid)
            os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        return
    except Exception as exc:
        logger.warning("failed to SIGKILL pid {pid}: {err}", pid=pid, err=exc)


class TaskControl:
    """Lightweight helper to coordinate cancellation of long-running tasks."""

    def __init__(self, task_id: str):
        self.task_id = task_id
        self._cancel_event = Event()
        self._pid_lock = Lock()
        self._tracked_pids: set[int] = set()

    def track_pid(self, pid: int | None) -> None:
        if not _valid_pid(pid):
            return
        with self._pid_lock:
            self._tracked_pids.add(int(pid))

    def release_pid(self, pid: int | None) -> None:
        if not _valid_pid(pid):
            return
        with self._pid_lock:
            self._tracked_pids.discard(int(pid))

    def request_cancel(self) -> bool:
        """Signal cancellation and terminate all known child pids."""
        if self._cancel_event.is_set():
            return False
        logger.info("cancellation requested for task {task}", task=self.task_id)
        self._cancel_event.set()
        self._terminate_all_pids()
        return True

    def terminate_all(self) -> None:
        """Force terminate all tracked processes (idempotent)."""
        self._terminate_all_pids()

    def is_cancelled(self) -> bool:
        return self._cancel_event.is_set()

    def tracked_pids(self) -> list[int]:
        with self._pid_lock:
            return list(self._tracked_pids)

    def _terminate_all_pids(self) -> None:
        with self._pid_lock:
            pids: Iterable[int] = list(self._tracked_pids)
        for pid in pids:
            _terminate_pid(pid)


