"""Paths as Git records them, read from NUL-delimited output.

Line-based output is for people: Git quotes and escapes non-ASCII and special names
there (`core.quotepath`), and text-mode decoding adds the system code page and newline
conversion. Every command whose output keepsail reads paths from uses `-z` and is
captured as bytes; tests/unit/core/test_git_paths_guard.py keeps it so.
"""
from __future__ import annotations


def nul_paths(output: bytes) -> list[str]:
    """The paths in the NUL-delimited OUTPUT of a listing command, in Git's order.

    Names are UTF-8. keepsail does not support others; their invalid bytes come out as
    `\\xNN`, so that a listing with an unrelated such name can still be read and an
    attempt to read that file fails with a name that can be shown.
    """
    return [name.decode("utf-8", errors="backslashreplace")
            for name in output.split(b"\0") if name]
