"""The process's standard streams.

One place decides whether a stream is a terminal and which encoding keepsail writes, so
that neither depends on the machine's locale. Every entry point imports this module:
keep it light.
"""

from __future__ import annotations

import os
import sys
from typing import Any


def is_terminal(stream: Any) -> bool:
    """Whether a person can be at the other end of STREAM, a standard stream.

    Windows reports every character device as a tty, NUL included; only a console has a
    console mode. A stream without a file descriptor is taken at its word.
    """
    try:
        if not stream.isatty():
            return False
    except Exception:  # missing, closed or failing: nobody can be asked there
        return False
    if sys.platform != "win32":
        return True
    try:
        descriptor = stream.fileno()
    except (AttributeError, OSError, ValueError):
        return True
    standard = {0: -10, 1: -11, 2: -12}.get(descriptor)  # STD_INPUT_HANDLE and so on
    if standard is None:
        return False  # not one of the streams the process was started with
    import ctypes

    kernel32 = ctypes.windll.kernel32
    kernel32.GetStdHandle.restype = ctypes.c_void_p
    mode = ctypes.c_ulong()
    return bool(kernel32.GetConsoleMode(ctypes.c_void_p(kernel32.GetStdHandle(standard)),
                                        ctypes.byref(mode)))


def prepare_output() -> None:
    """Make standard output and standard error independent of the locale; every entry
    point calls this first.

    A redirected stream is written in UTF-8, which agents, hooks and CI read. A terminal
    keeps its own encoding. In both, a character that cannot be encoded is escaped: a
    message must not make a command fail after it did its work. What the user set in
    PYTHONIOENCODING comes first: with an encoding the streams are left alone, and an
    error handler alone (`:strict`) replaces the escaping on standard output. Python
    itself always escapes on standard error.
    """
    encoding, _, handler = os.environ.get("PYTHONIOENCODING", "").partition(":")
    if encoding:
        return
    for stream, errors in ((sys.stdout, handler or "backslashreplace"),
                           (sys.stderr, "backslashreplace")):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is None:
            continue
        if is_terminal(stream):
            reconfigure(errors=errors)
        else:
            reconfigure(encoding="utf-8", errors=errors)
