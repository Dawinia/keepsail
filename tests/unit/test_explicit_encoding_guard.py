"""Text files and program output name their encoding.

Without one Python uses the machine's locale: the code works where that is UTF-8 and
breaks, or silently garbles text, where it is not. This reads the syntax only; a call
made under another name (an alias, `functools.partial`) is not seen.
"""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
AREAS = ("src", "tests", "scripts")
# Position of the encoding, and of the mode, among the positional arguments.
TEXT_METHODS = {"read_text": 0, "write_text": 1}
OPENERS = {"open": (3, 1), "fdopen": (3, 1), "NamedTemporaryFile": (2, 0),
           "TemporaryFile": (2, 0), "SpooledTemporaryFile": (3, 1), "TextIOWrapper": (1, None)}
BINARY_BY_DEFAULT = {"NamedTemporaryFile", "TemporaryFile", "SpooledTemporaryFile"}
# `open` of these modules is not the built-in one: descriptors and archives, no text.
OTHER_OPEN = {"os", "tarfile", "zipfile", "webbrowser"}


def _is_true(node: ast.expr | None) -> bool:
    return isinstance(node, ast.Constant) and node.value is True


def _unnamed(call: ast.Call) -> bool:
    keywords = {item.arg: item.value for item in call.keywords}
    if "encoding" in keywords:
        return False
    if _is_true(keywords.get("text")) or _is_true(keywords.get("universal_newlines")):
        return True
    if None in keywords:  # **options: whoever builds them names the encoding
        return False
    method = isinstance(call.func, ast.Attribute)
    name = call.func.attr if isinstance(call.func, ast.Attribute) else (
        call.func.id if isinstance(call.func, ast.Name) else "")
    if name in TEXT_METHODS:
        return method and len(call.args) <= TEXT_METHODS[name]
    if name not in OPENERS:
        return False
    encoding_at, mode_at = OPENERS[name]
    owner = call.func.value if isinstance(call.func, ast.Attribute) else None
    if name == "open" and owner is not None:
        if isinstance(owner, ast.Name) and owner.id in OTHER_OPEN:
            return False
        if not (isinstance(owner, ast.Name) and owner.id == "io"):
            encoding_at, mode_at = 2, 0  # Path.open has no file argument
    if len(call.args) > encoding_at:
        return False
    if mode_at is None:
        return True
    mode = keywords.get("mode") or (call.args[mode_at] if len(call.args) > mode_at else None)
    if mode is None:
        return name not in BINARY_BY_DEFAULT
    return not (isinstance(mode, ast.Constant) and "b" in str(mode.value))


def violations(source: str) -> list[int]:
    return sorted(node.lineno for node in ast.walk(ast.parse(source))
                  if isinstance(node, ast.Call) and _unnamed(node))


def test_every_text_read_and_write_names_its_encoding() -> None:
    found = [f"{path.relative_to(ROOT).as_posix()}:{line}"
             for area in AREAS for path in sorted((ROOT / area).rglob("*.py"))
             for line in violations(path.read_text(encoding="utf-8"))]
    assert not found, "name the encoding (usually utf-8) of:\n" + "\n".join(found)


@pytest.mark.parametrize("bad", [
    "p.read_text()", "p.write_text('x')", "p.write_text('x', newline='')", "open(p)",
    "open(p, 'w')", "open(p, mode='a')", "p.open()", "p.open('w')", "io.open(p)",
    "os.fdopen(fd, 'w')", "tempfile.NamedTemporaryFile('w')", "io.TextIOWrapper(raw)",
    "subprocess.run(a, text=True)", "subprocess.Popen(a, universal_newlines=True)",
    "check_output(a, text=True, **options)",
])
def test_the_guard_reports(bad: str) -> None:
    assert violations(bad) == [1]


@pytest.mark.parametrize("good", [
    "p.read_text(encoding='utf-8')", "p.read_text('utf-8')", "p.write_text('x', 'utf-8')",
    "open(p, 'rb')", "open(p, encoding='utf-8')", "p.open('ab')", "p.open('w', -1, 'utf-8')",
    "os.open(p, flags)", "os.fdopen(fd, 'wb')", "tempfile.NamedTemporaryFile()",
    "subprocess.run(a)", "subprocess.run(a, text=True, encoding='utf-8')",
    "subprocess.run(a, **options)",
])
def test_the_guard_accepts(good: str) -> None:
    assert violations(good) == []
