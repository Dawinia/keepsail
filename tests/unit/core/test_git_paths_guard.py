"""Guard: a Git command that prints paths is read as NUL-delimited bytes.

Without `-z` Git quotes and escapes non-ASCII names, and text mode adds the system code
page and newline conversion, so a path read that way is not the real path.

The scan looks at the Python code under src/ and recognizes a Git command written as

1. a list or tuple literal that starts with "git",
2. the arguments of a call to a helper named `_git...`, or
3. one string that starts with "git " and is the first argument of a call in RUNNERS,

with the subcommand and its options as string literals. So that the way the output is
read can be told, such a list must be written inside the call that runs it, the call may
not hide options behind `**`, and the helper must be defined in the same module.
Ceiling: a command assembled at run time, a helper under another name, and scripts inside
workflow templates are not seen; code review covers those.
"""
from __future__ import annotations

import ast
import re
from collections import Counter
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3] / "src"

ALWAYS_LIST = {"ls-files", "ls-tree", "status", "diff-tree", "diff-index", "diff-files"}
DIFF_LISTS = {"--name-only", "--name-status", "--raw", "--numstat", "--stat"}
LIST_WITH = {
    "diff": DIFF_LISTS, "log": DIFF_LISTS, "show": DIFF_LISTS,
    "grep": {"-l", "-L", "--name-only", "--files-with-matches", "--files-without-match"},
}
TEXT_MODE = {"text", "universal_newlines", "encoding", "errors", None}  # None: `**options`
RUNNERS = {"run", "Popen", "call", "check_call", "check_output", "getoutput",
           "getstatusoutput", "system", "popen", "run_command", "run_shell", "run_text"}
ALWAYS_TEXT = {"getoutput", "getstatusoutput", "popen", "run_command", "run_shell", "run_text"}

# (file, subcommand) -> (uses allowed, why the output is not read as paths).
ALLOWED = {
    ("keepsail/core/scope_match.py", "status"):
        (1, "working_tree_dirty only asks whether there is any output"),
    ("keepsail/core/git_subject.py", "status"):
        (1, "a submodule's status is one opaque value inside a digest"),
}


def _words(nodes: list[ast.expr]) -> list[str]:
    """String literals; anything else holds its place as an empty word."""
    return [n.value if isinstance(n, ast.Constant) and isinstance(n.value, str) else ""
            for n in nodes]


def _command(words: list[str]) -> list[str]:
    """WORDS from the subcommand on: `-C dir` and `-c name=value` come before it."""
    start = next((i for i, word in enumerate(words)
                  if word and word[0] != "-" and words[i - 1:i] not in (["-C"], ["-c"])),
                 len(words))
    return words[start:]


def _lists_paths(words: list[str]) -> bool:
    return bool(words) and (words[0] in ALWAYS_LIST
                            or bool(LIST_WITH.get(words[0], set()) & set(words[1:])))


def _nul(words: list[str]) -> bool:
    return any(re.fullmatch(r"-[A-Za-z]*z[A-Za-z]*", word) for word in words[1:])


def _callee(call: ast.Call) -> str:
    return getattr(call.func, "id", getattr(call.func, "attr", ""))


def _text_mode(call: ast.Call) -> bool:
    return _callee(call) in ALWAYS_TEXT or any(k.arg in TEXT_MODE for k in call.keywords)


def scan(source: str) -> list[tuple[int, str, str | None]]:
    """(line, subcommand, problem or None) for every listing command in SOURCE."""
    tree = ast.parse(source)
    text_helpers = {
        f.name: any(isinstance(n, ast.Call) and _text_mode(n) for n in ast.walk(f))
        for f in ast.walk(tree) if isinstance(f, ast.FunctionDef) and f.name.startswith("_git")}
    owner = {id(arg): call for call in ast.walk(tree) if isinstance(call, ast.Call)
             for arg in [*call.args, *(k.value for k in call.keywords)]}
    found: list[tuple[int, str, str | None]] = []
    for node in ast.walk(tree):
        reading: str | None = None
        if isinstance(node, (ast.List, ast.Tuple)) and _words(node.elts[:1]) == ["git"]:
            words = _words(node.elts)[1:]
            call = owner.get(id(node))
            if call is None or _callee(call) not in RUNNERS:
                reading = "not written inside the call that runs it"
            elif _text_mode(call):
                reading = "read in text mode"
        elif isinstance(node, ast.Call) and _callee(node).startswith("_git"):
            words = _words(node.args)
            if _callee(node) not in text_helpers:
                reading = "run by a helper of another module"
            elif text_helpers[_callee(node)]:
                reading = "read in text mode"
        elif (isinstance(node, ast.Call) and _callee(node) in RUNNERS
              and _words(node.args[:1])[:1] and _words(node.args[:1])[0].startswith("git ")):
            words = _words(node.args[:1])[0].split()[1:]
            reading = "read in text mode" if _text_mode(node) else None
        else:
            continue
        words = _command(words)
        if _lists_paths(words):
            found.append((node.lineno, words[0], reading if _nul(words) else "no -z"))
    return found


def test_src_reads_git_paths_as_nul_delimited_bytes() -> None:
    problems: list[str] = []
    allowed: Counter[tuple[str, str]] = Counter()
    sound = 0
    for path in sorted(SRC.rglob("*.py")):
        name = path.relative_to(SRC).as_posix()
        for line, command, problem in scan(path.read_text(encoding="utf-8")):
            if problem is None:
                sound += 1
            elif (name, command) in ALLOWED:
                allowed[(name, command)] += 1
            else:
                problems.append(f"{name}:{line}: git {command}: {problem}")
    assert problems == []
    assert allowed == {site: count for site, (count, _why) in ALLOWED.items()}
    assert sound >= 20, "the scan no longer sees the commands it is meant to guard"


@pytest.mark.parametrize(("source", "problem"), [
    ('run(["git", "diff", "--name-only", "HEAD"], check=True)', "no -z"),
    ('run(["git", "ls-files", "--others"], text=True)', "no -z"),
    ('run(("git", "grep", "-l", "x"))', "no -z"),
    ('args = ["git", "ls-tree", "-r", "--name-only", ref]', "no -z"),
    ('run(["git", "-C", "dir", "-c", "a.b=c", "ls-tree", ref])', "no -z"),
    ('run(["git", "-C", str(root), "ls-tree", ref])', "no -z"),
    ('run(["git", "ls-files", "-z"], text=True)', "read in text mode"),
    ('run(["git", "ls-files", "-z"], **options)', "read in text mode"),
    ('args = ["git", "ls-files", "-z"]\nrun(args, text=True)',
     "not written inside the call that runs it"),
    ('run(["git", "ls-files", "-z"] + more, text=True)',
     "not written inside the call that runs it"),
    ('_git(root, "ls-files", "-z")', "run by a helper of another module"),
    ('getoutput("git ls-files -z")', "read in text mode"),
    ('run("git ls-tree -r HEAD", shell=True)', "no -z"),
    ('run(["git", "log", "--name-status", "-z"], encoding="utf-8")', "read in text mode"),
    ('def _git(*a):\n    return run(["git", *a])\n_git(root, "ls-tree", "-r", ref)', "no -z"),
    ('def _git(*a):\n    return run(["git", *a], text=True)\n_git(root, "ls-tree", "-rz", ref)',
     "read in text mode"),
    ('def _git_b(*a):\n    return run(["git", *a])\n_git_b(root, "ls-tree", "-rz", ref)', None),
    ('run(["git", "status", "--porcelain=v1", "-z"], capture_output=True)', None),
])
def test_the_scan_recognizes(source: str, problem: str | None) -> None:
    assert [found for _line, _command, found in scan(source)] == [problem]


def test_the_scan_ignores_commands_that_print_no_paths() -> None:
    assert scan('run(["git", "rev-parse", "HEAD"], text=True)\n'
                'run(["git", "diff", "--quiet"], text=True)') == []
