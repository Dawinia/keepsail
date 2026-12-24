"""Paths as Git records them, read from NUL-delimited output.

Line-based output is for people: Git quotes and escapes non-ASCII and special names
there (`core.quotepath`), and text-mode decoding adds the system code page and newline
conversion. Every command whose output keepsail reads paths from uses `-z` and is
captured as bytes; tests/unit/core/test_git_paths_guard.py keeps it so.
"""
from __future__ import annotations


def nul_paths(output: bytes) -> list[str]:
    """The paths in the NUL-delimited OUTPUT of a listing command, in Git's order.

    Names are UTF-8. keepsail does not support others: their invalid bytes come out as
    lone surrogates, so such a name equals no real path, a listing that has an unrelated
    one can still be used, and `not_utf8` finds the ones that matter.
    """
    return [name.decode("utf-8", errors="surrogateescape")
            for name in output.split(b"\0") if name]


class NameNotUtf8(ValueError):
    """A listing holds a name that is not UTF-8, which keepsail does not support."""


def utf8_paths(output: bytes) -> list[str]:
    """`nul_paths` for a reader that must not pass over a file: refuses the listing,
    naming the files, when a name in it is not UTF-8."""
    paths = nul_paths(output)
    if unsupported := not_utf8(paths):
        raise NameNotUtf8("file names that are not UTF-8 are not supported: "
                          + ", ".join(unsupported))
    return paths


def not_utf8(paths: list[str]) -> list[str]:
    """Those of PATHS (from `nul_paths`) whose name is not UTF-8, as text that can be
    shown: each invalid byte as `\\xNN`."""
    return [path.encode("utf-8", errors="surrogateescape").decode("utf-8", "backslashreplace")
            for path in paths if path.encode("utf-8", errors="ignore").decode("utf-8") != path]
