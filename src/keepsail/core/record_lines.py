"""Split line-based machine records at the one separator their writers use.

A log line, a gate-block record or a line printed by Git ends at `\\n`.
`str.splitlines()` also breaks at U+2028, U+2029 and U+0085, which JSON strings
and file names may hold unescaped, so it can turn one record into fragments. Text
written by people (Markdown, source, diffs shown to a reader) has no such record
per line and may keep using `str.splitlines()`.
"""
from __future__ import annotations


def record_lines(text: str, *, keepends: bool = False) -> list[str]:
    """The records of TEXT, one per `\\n`; a last one without its newline counts too.

    Without KEEPENDS the line end is dropped, `\\r\\n` as well as `\\n`; nothing else is.
    """
    records = text.split("\n")
    rest = records.pop()  # what follows the last newline: empty when the text is complete
    whole = ([record + "\n" for record in records] if keepends
             else [record.removesuffix("\r") for record in records])
    return whole + ([rest] if rest else [])
