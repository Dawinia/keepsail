"""Guard: every runtime store under `.harness/` has exactly one owner module.

Outside `keepsail.store` (and the owner-input location functions of
`keepsail.core.paths`), code must not build a path to keepsail's runtime data,
import the store's private parts or take a file lock; the store's public functions
return values, never runtime file locations; core derivations take values, not log
paths. Each form the scan recognizes has a minimal counterexample below.

Ceiling (also recorded in the knowledge record): strings computed at run time
(configuration, variables, external input) cannot be recognized statically, and
neither can display path text (e.g. `summary_path`) being used to open a file.
Code review covers those against the record's review clause.
"""
from __future__ import annotations

import ast
from pathlib import Path

import pytest

SRC = Path(__file__).resolve().parents[3] / "src" / "keepsail"

# Owner modules: the whole store package, and the owner-input location functions.
OWNERS = ("store/", "core/paths.py")

RUNTIME_SEGMENTS = frozenset({
    "changes", "events.jsonl", "state.yaml", "summary.json", "operation-logs",
    "gate-blocks.jsonl", "verification-results", "daemon.pid", "daemon.log",
    "sensor-results", "pending-reviews", "context", ".switch.json",
})

# Same-named segments that are not keepsail runtime data, each with its reason.
EXCEPTIONS: dict[tuple[str, str], str] = {
    ("adapters/framework/openspec.py", "changes"):
        "openspec's own `openspec/changes/` artifact directory (framework input)",
    ("adapters/reviewer/codex_cli.py", "events.jsonl"):
        "the Codex CLI's own telemetry file inside a reviewer run directory",
}

_PATH_CALLS = frozenset({"Path", "PurePath", "PurePosixPath", "joinpath", "join", "open"})
_PRIVATE = ("keepsail.store._",)


def _is_runtime_text(value: str) -> bool:
    return (value == ".harness" or value.startswith(".harness/")
            or value in RUNTIME_SEGMENTS or value.endswith(".lock"))


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def scan(source: str, rel: str,
         exceptions: dict[tuple[str, str], str] = EXCEPTIONS) -> list[str]:
    """Every runtime-location construction, private-store import and file lock in SOURCE."""
    found: list[str] = []

    def hit(node: ast.AST, what: str) -> None:
        found.append(f"{rel}:{getattr(node, 'lineno', 0)}: {what}")

    def literal(node: ast.AST, ctx: ast.AST) -> None:
        if isinstance(node, ast.Constant) and isinstance(node.value, str) and _is_runtime_text(
                node.value) and (rel, node.value) not in exceptions:
            hit(ctx, f"runtime location {node.value!r}")

    for node in ast.walk(ast.parse(source)):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            literal(node.left, node)
            literal(node.right, node)
        elif isinstance(node, ast.Call):
            name = _call_name(node)
            if name in _PATH_CALLS:
                for arg in node.args:
                    literal(arg, node)
            if name == "exclusive_file_lock":
                hit(node, "file lock outside the store")
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module.startswith(_PRIVATE) or (
                    node.module == "keepsail.store"
                    and any(alias.name.startswith("_") for alias in node.names)):
                hit(node, f"private store import {node.module}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith(_PRIVATE):
                    hit(node, f"private store import {alias.name}")
    return found


def _sources() -> list[tuple[str, str]]:
    out = []
    for path in sorted(SRC.rglob("*.py")):
        rel = path.relative_to(SRC).as_posix()
        if rel.startswith(OWNERS):
            continue
        out.append((rel, path.read_text(encoding="utf-8")))
    return out


def test_no_runtime_location_outside_its_owner() -> None:
    violations = [v for rel, text in _sources() for v in scan(text, rel)]
    assert violations == []


def test_exceptions_are_still_needed() -> None:
    """An exception that no longer matches anything is removed, not kept as a hole."""
    sources = dict(_sources())
    for (rel, segment), reason in EXCEPTIONS.items():
        assert reason
        hits = scan(sources[rel], rel, exceptions={})
        assert any(h.endswith(f"runtime location {segment!r}") for h in hits), (rel, segment)


@pytest.mark.parametrize("snippet", [
    'p = root / ".harness/state.yaml"',                       # complete location literal
    'p = root / ".harness" / "changes"',                      # segment-by-segment join
    'p = harness / "operation-logs"',                         # segment on a variable
    'import os\np = os.path.join(root, ".harness", "x")',     # os.path.join
    'from pathlib import Path\np = Path(".harness/gate-blocks.jsonl")',  # Path(...)
    'p = base.joinpath("daemon.pid")',                        # joinpath
    'f = open(".harness/events.jsonl")',                      # open(...)
    'p = d / ".events.lock"',                                 # lock file name
    'from keepsail.store._layout import change_log',          # private store import
    'from keepsail.store import _lock',                       # private part via package
    'import keepsail.store._writer',                          # private module import
    'with exclusive_file_lock(p):\n    pass',                # lock outside the store
])
def test_counterexample_is_caught(snippet: str) -> None:
    assert scan(snippet, "cli/example.py"), snippet


def test_unrelated_names_pass() -> None:
    assert scan('p = root / "docs" / "plans"\nq = Path("README.md")', "cli/example.py") == []


# --------------------------------------------------------------------------- #
# Interface shape
# --------------------------------------------------------------------------- #

def _public_store_modules() -> list[Path]:
    return sorted(p for p in (SRC / "store").glob("*.py") if not p.name.startswith("_"))


def _returns_path(fn: ast.FunctionDef) -> bool:
    return fn.returns is not None and "Path" in ast.unparse(fn.returns)


def _public_functions(tree: ast.Module) -> list[ast.FunctionDef]:
    found: list[ast.FunctionDef] = []
    for node in tree.body:
        if isinstance(node, ast.FunctionDef) and not node.name.startswith("_"):
            found.append(node)
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            found.extend(item for item in node.body if isinstance(item, ast.FunctionDef)
                         and not item.name.startswith("_"))
    return found


def test_store_public_functions_return_no_runtime_path() -> None:
    offenders = [f"{module.name}:{fn.name}"
                 for module in _public_store_modules()
                 for fn in _public_functions(ast.parse(module.read_text(encoding="utf-8")))
                 if _returns_path(fn)]
    assert offenders == []


def test_path_returning_public_store_function_is_caught() -> None:
    tree = ast.parse("from pathlib import Path\ndef log_path(root: Path) -> Path: ...")
    assert [fn.name for fn in _public_functions(tree) if _returns_path(fn)] == ["log_path"]


_LOG_PARAMS = frozenset({"events_file", "events_path", "log_path", "log_file", "events_files"})


def _log_path_params(tree: ast.Module) -> list[str]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            args = [*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs]
            for arg in args:
                annotated_path = arg.annotation is not None and "Path" in ast.unparse(
                    arg.annotation)
                if arg.arg in _LOG_PARAMS or (annotated_path and (
                        "log" in arg.arg or "events" in arg.arg)):
                    found.append(f"{node.name}({arg.arg})")
    return found


def test_core_derivations_take_no_log_path() -> None:
    offenders = {p.relative_to(SRC).as_posix(): _log_path_params(
        ast.parse(p.read_text(encoding="utf-8"))) for p in sorted((SRC / "core").glob("*.py"))}
    assert {k: v for k, v in offenders.items() if v} == {}


def test_log_path_parameter_is_caught() -> None:
    tree = ast.parse("def derive(events_file: Path) -> dict: ...\n"
                     "def fold(log: Path) -> dict: ...")
    assert _log_path_params(tree) == ["derive(events_file)", "fold(log)"]
