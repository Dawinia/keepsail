"""Observer-host process files: the owner of `.harness/daemon.pid` and `.harness/daemon.log`.

The observer host holds an exclusive flock on the pid file for its lifetime; that
lock is the liveness signal. This module alone opens, locks, writes and probes the
pid file and opens the log (POSIX-only, like the observer host).
"""
from __future__ import annotations

import importlib
import logging
import os
from pathlib import Path
from typing import Any

from keepsail.store import _layout


def _posix_fcntl() -> Any:
    """The POSIX locking module, imported where a lock is taken or probed.

    Imported on use so this module itself imports on every platform (the observer
    host that locks is POSIX-only); opaque to mypy's Windows stubs."""
    return importlib.import_module("fcntl")


# The pid-file descriptor of this process while it holds the lock (kept open for
# the process lifetime: the kernel releases the flock on death).
_held: list[int] = []


def can_host(root: Path) -> bool:
    """Whether the workspace has a `.harness/` area for the host's files."""
    return _layout.harness(root).is_dir()


def open_log_descriptor(root: Path) -> int:
    """An append descriptor on the host log (the daemon's stdout/stderr)."""
    return os.open(str(_layout.daemon_log(root)), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)


def log_handler(root: Path) -> logging.Handler:
    """A file handler appending to the host log."""
    return logging.FileHandler(_layout.daemon_log(root), mode="a", encoding="utf-8")


def hold_pid_lock(root: Path) -> bool:
    """Take the exclusive pid-file lock for this process and record its pid.

    False when another live host holds it (single instance)."""
    fcntl = _posix_fcntl()
    fd = os.open(str(_layout.daemon_pid(root)), os.O_WRONLY | os.O_CREAT, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return False
    os.ftruncate(fd, 0)
    os.write(fd, f"{os.getpid()}\n".encode())
    _held.append(fd)
    return True


def is_running(root: Path) -> bool:
    """True iff a live observer host holds the pid-file flock. No ping, no socket.

    Opens the pidfile O_RDONLY (flock is mode-independent, so a read-only mount or
    pidfile adds no failure mode) and probes with a SHARED lock: the host holds
    LOCK_EX, so the probe still conflicts with a live host, while concurrent probes
    of an unheld file are mutually compatible and all report not-running. Any
    OSError other than BlockingIOError means "cannot determine -> not running"."""
    pid_path = _layout.daemon_pid(root)
    if not pid_path.exists():
        return False
    fcntl = _posix_fcntl()
    try:
        fd = os.open(str(pid_path), os.O_RDONLY)
    except OSError:
        return False
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_SH | fcntl.LOCK_NB)
        except BlockingIOError:
            return True  # held by a live host's LOCK_EX
        except OSError:
            return False  # can't probe -> treat as not-running
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        except OSError:
            pass
        return False
    finally:
        os.close(fd)


def read_pid(root: Path, *, default: int = 0) -> int:
    try:
        return int(_layout.daemon_pid(root).read_text(encoding="utf-8").strip())
    except (ValueError, OSError):  # FileNotFoundError is an OSError
        return default
