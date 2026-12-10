"""Guard: every runtime store under `.harness/` has exactly one owner module.

Outside `keepsail.store` (and the owner-input location functions of
`keepsail.core.paths`), code must not build a path to keepsail's runtime data,
import the store's private parts or take a file lock; the store's public functions
return values, never runtime file locations; core derivations take values, not log
paths. Each form the scan recognizes has a minimal counterexample below.

Recognized forms: a string literal, or a module-level string constant of the same
module, used where a path is built (an operand of `/`, an argument of `Path`,
`joinpath`, `os.path.join` or `open`, positional or keyword) whose `/`- or
`\\`-separated segments include `.harness`, a runtime segment or a lock file name;
`harness_dir(...)`, directly or through a name bound to it (`=`, annotated `=`, `:=`),
as the left operand of `/`, the receiver of `joinpath` or an argument (positional or
keyword) of `Path`, `os.path.join` or `open`; importing the store's private parts; and
taking a file lock (`exclusive_file_lock`, `fcntl`/`msvcrt`, or a
`flock`/`lockf`/`locking` call). An exception names a same-named segment that is not
keepsail runtime data and how many uses it allows, so a new use still fails.

Ceiling (also recorded in the knowledge record): strings computed at run time
(configuration, function arguments, variables other than module-level string
constants, external input) cannot be recognized statically; neither can display
path text (e.g. `summary_path`) being used to open a file, nor a lock primitive
reached under another name than those above. Code review covers those against the
record's review clause.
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

# Same-named segments that are not keepsail runtime data: (file, segment) -> (the
# number of uses allowed, the reason). A further use in that file still fails.
EXCEPTIONS: dict[tuple[str, str], tuple[int, str]] = {
    ("adapters/framework/openspec.py", "changes"): (
        5, "openspec's own `openspec/changes/` artifact directory (framework input)"),
    ("adapters/reviewer/codex_cli.py", "events.jsonl"): (
        1, "the Codex CLI's own telemetry file inside a reviewer run directory"),
}

_PATH_CALLS = frozenset({"Path", "PurePath", "PurePosixPath", "PureWindowsPath", "joinpath",
                         "join", "open"})
_LOCK_CALLS = frozenset({"exclusive_file_lock", "flock", "lockf", "locking"})
_LOCK_MODULES = frozenset({"fcntl", "msvcrt"})
_PRIVATE = ("keepsail.store._",)
_OWNER_DIR = "harness_dir"


def _segments(value: str) -> list[str]:
    return [s for s in value.replace("\\", "/").split("/") if s]


def _runtime_segment(value: str) -> str | None:
    """The first segment of VALUE that names runtime data (or `.harness`), else None."""
    for segment in _segments(value):
        if segment == ".harness" or segment in RUNTIME_SEGMENTS or segment.endswith(".lock"):
            return segment
    return None


def _call_name(node: ast.Call) -> str | None:
    if isinstance(node.func, ast.Name):
        return node.func.id
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return None


def _module_constants(tree: ast.Module) -> dict[str, str]:
    """Module-level names bound once to a string literal (`NAME = "..."`)."""
    seen: dict[str, list[ast.AST]] = {}
    for node in tree.body:
        targets = (node.targets if isinstance(node, ast.Assign)
                   else [node.target] if isinstance(node, ast.AnnAssign) and node.value else [])
        for target in targets:
            if isinstance(target, ast.Name):
                seen.setdefault(target.id, []).append(node.value)  # type: ignore[union-attr]
    return {name: values[0].value for name, values in seen.items()
            if len(values) == 1 and isinstance(values[0], ast.Constant)
            and isinstance(values[0].value, str)}


def _owner_dir_names(tree: ast.Module) -> set[str]:
    """Names bound to `harness_dir(...)` anywhere in the module: plain, annotated and
    assignment-expression bindings (`h = ...`, `h: Path = ...`, `(h := ...)`)."""
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign):
            value, targets = node.value, node.targets
        elif isinstance(node, (ast.AnnAssign, ast.NamedExpr)):
            value, targets = node.value, [node.target]
        else:
            continue
        if isinstance(value, ast.Call) and _call_name(value) == _OWNER_DIR:
            names.update(t.id for t in targets if isinstance(t, ast.Name))
    return names


def scan(source: str, rel: str,
         exceptions: dict[tuple[str, str], tuple[int, str]] = EXCEPTIONS) -> list[str]:
    """Every runtime-location construction, owner-input location built outside
    `keepsail.core.paths`, private-store import and file lock in SOURCE."""
    tree = ast.parse(source)
    constants = _module_constants(tree)
    owner_dirs = _owner_dir_names(tree)
    found: list[str] = []
    excepted: dict[str, int] = {}

    def hit(node: ast.AST, what: str) -> None:
        found.append(f"{rel}:{getattr(node, 'lineno', 0)}: {what}")

    def literal(node: ast.AST, ctx: ast.AST) -> None:
        value = (node.value if isinstance(node, ast.Constant) and isinstance(node.value, str)
                 else constants.get(node.id) if isinstance(node, ast.Name) else None)
        segment = _runtime_segment(value) if value is not None else None
        if segment is None:
            return
        if (rel, segment) in exceptions:
            excepted[segment] = excepted.get(segment, 0) + 1
            if excepted[segment] <= exceptions[(rel, segment)][0]:
                return
        hit(ctx, f"runtime location {value!r}")

    def owner_dir(node: ast.AST) -> bool:
        return ((isinstance(node, ast.Call) and _call_name(node) == _OWNER_DIR)
                or (isinstance(node, ast.Name) and node.id in owner_dirs))

    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            literal(node.left, node)
            literal(node.right, node)
            if owner_dir(node.left):
                hit(node, "owner-input location built outside keepsail.core.paths")
        elif isinstance(node, ast.Call):
            name = _call_name(node)
            if name in _PATH_CALLS:
                # Positional and keyword arguments alike (e.g. `open(file=...)`).
                arguments = [*node.args, *(kw.value for kw in node.keywords)]
                for arg in arguments:
                    literal(arg, node)
                receiver = (node.func.value if name == "joinpath"
                            and isinstance(node.func, ast.Attribute) else None)
                if (receiver is not None and owner_dir(receiver)) or any(
                        owner_dir(arg) for arg in arguments):
                    hit(node, "owner-input location built outside keepsail.core.paths")
            if name in _LOCK_CALLS:
                hit(node, "file lock outside the store")
        elif isinstance(node, ast.ImportFrom) and node.module:
            if node.module in _LOCK_MODULES:
                hit(node, f"file lock module {node.module} outside the store")
            if node.module.startswith(_PRIVATE) or (
                    node.module == "keepsail.store"
                    and any(alias.name.startswith("_") for alias in node.names)):
                hit(node, f"private store import {node.module}")
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.startswith(_PRIVATE):
                    hit(node, f"private store import {alias.name}")
                if alias.name in _LOCK_MODULES:
                    hit(node, f"file lock module {alias.name} outside the store")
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
    """Each exception allows exactly the uses its file has: one that no longer matches
    is removed, not kept as a hole, and a further use is not silently admitted."""
    sources = dict(_sources())
    for (rel, segment), (count, reason) in EXCEPTIONS.items():
        assert reason
        hits = [h for h in scan(sources[rel], rel, exceptions={})
                if _runtime_segment(h.split("runtime location ", 1)[-1].strip("'\"")) == segment]
        assert len(hits) == count, (rel, segment, hits)


def test_an_excepted_segment_used_once_more_is_caught() -> None:
    rel, segment = "adapters/reviewer/codex_cli.py", "events.jsonl"
    snippet = 'a = run / "events.jsonl"\nb = other / "events.jsonl"'
    assert len(scan(snippet, rel, exceptions={(rel, segment): (1, "x")})) == 1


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
    'p = base / "changes/events.jsonl"',                      # several segments in one literal
    'from pathlib import Path\np = Path(r".harness\\state.yaml")',  # Windows separator
    'LOG = ".harness/events.jsonl"\np = root / LOG',          # module-level constant
    'p = harness_dir(root) / "adapters.yaml"',                # owner input outside core.paths
    'h = harness_dir(root)\np = h / "sensors.yaml"',          # ... through a bound name
    'p = harness_dir(root).joinpath("gates.yaml")',           # ... through joinpath
    'import os\np = os.path.join(harness_dir(root), "x.yaml")',  # ... through os.path.join
    'h = harness_dir(root)\np = os.path.join(h, "x.yaml")',     # ... bound, os.path.join
    'p = Path(harness_dir(root), "x.yaml")',                  # ... through Path(...)
    'h = harness_dir(root)\np = Path(h) / "x.yaml"',           # ... bound, Path(h)
    'f = open(file=".harness/state.yaml")',                   # keyword argument
    'f = open(file=harness_dir(root))',                       # owner dir as keyword argument
    'h: Path = harness_dir(root)\np = h / "x.yaml"',           # annotated binding
    'if (h := harness_dir(root)):\n    p = h.joinpath("x.yaml")',  # assignment expression
    'import fcntl',                                           # lock module
    'from msvcrt import locking',                             # lock module (Windows)
    'os.lockf(fd, 1, 0)',                                     # lock call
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
