"""Guard: every runtime store under `.harness/` has exactly one owner module.

Outside `keepsail.store` (and the owner-input location functions of
`keepsail.core.paths`), code must not build a path to keepsail's runtime data,
import the store's private parts or take a file lock; the store's public functions
return values, never runtime file locations, and bind no private-part object they do
not export; core derivations take values, not log paths. Each form the scan
recognizes has a minimal counterexample below.

The scan is a coarse denylist of literal forms; it recognizes exactly these and
nothing else:

1. a string literal, or a module-level string constant of the same module, that is
   itself an operand of `/` or an argument (positional or keyword) of a call named in
   _PATH_CALLS -- `Path`, `PurePath`, `PurePosixPath`, `PureWindowsPath`,
   `joinpath`, `join` or `open`, by the called name or the last name of its
   attribute (so `os.path.join`, `posixpath.join`, `str.join` and `io.open` count
   alike) -- whose `/`- or `\\`-separated segments include `.harness`, a name in
   RUNTIME_SEGMENTS or a `*.lock` file name;
2. importing the store's private parts (`keepsail.store._*`);
3. a lock: importing `fcntl`/`msvcrt`, or calling (by the same naming rule)
   `exclusive_file_lock`, `flock`, `lockf` or `locking`.

An exception names a same-named segment that is not keepsail runtime data and how
many uses it allows, so a new use still fails.

Ceiling (also recorded in the knowledge record): every other form is not recognized --
for example strings computed at run time (configuration, function arguments,
variables other than module-level string constants, external input), a value such as
`harness_dir(...)` bound or passed before a path is built from it, file names not in
RUNTIME_SEGMENTS, the agent hosts' own configuration (`.claude/`, `.codex/`, owned by
`keepsail.adapters.agent`), display path text (e.g. `summary_path`) used to open a
file, a literal nested inside another argument (e.g. in a list or tuple passed to
`join`), and a path call or lock primitive reached under another name (e.g.
`from pathlib import Path as P`). Code review covers those
against the record's review clause.
"""
from __future__ import annotations

import ast
import importlib
from pathlib import Path
from types import ModuleType

import pytest

SRC = Path(__file__).resolve().parents[3] / "src" / "keepsail"

# Owner modules: the whole store package, and the owner-input location functions.
OWNERS = ("store/", "core/paths.py")

RUNTIME_SEGMENTS = frozenset({
    "changes", "events.jsonl", "state.yaml", "summary.json", "operation-logs",
    "gate-blocks.jsonl", "verification-results", "daemon.pid", "daemon.log",
    "sensor-results", "pending-reviews", "context", ".switch.json", ".finished.json",
    "completion-transaction-pending.json",
})

# Same-named segments that are not keepsail runtime data: (file, segment) -> (the
# number of uses allowed, the reason). A further use in that file still fails.
EXCEPTIONS: dict[tuple[str, str], tuple[int, str]] = {
    ("adapters/framework/openspec.py", "changes"): (
        5, "openspec's own `openspec/changes/` artifact directory (framework input)"),
}

_PATH_CALLS = frozenset({"Path", "PurePath", "PurePosixPath", "PureWindowsPath", "joinpath",
                         "join", "open"})
_LOCK_CALLS = frozenset({"exclusive_file_lock", "flock", "lockf", "locking"})
_LOCK_MODULES = frozenset({"fcntl", "msvcrt"})
_PRIVATE = ("keepsail.store._",)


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


def scan(source: str, rel: str,
         exceptions: dict[tuple[str, str], tuple[int, str]] = EXCEPTIONS) -> list[str]:
    """Every runtime-location literal used to build a path, private-store import and
    file lock in SOURCE."""
    tree = ast.parse(source)
    constants = _module_constants(tree)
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

    for node in ast.walk(tree):
        if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Div):
            literal(node.left, node)
            literal(node.right, node)
        elif isinstance(node, ast.Call):
            name = _call_name(node)
            if name in _PATH_CALLS:
                # Positional and keyword arguments alike (e.g. `open(file=...)`).
                arguments = [*node.args, *(kw.value for kw in node.keywords)]
                for arg in arguments:
                    literal(arg, node)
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
    rel, segment = "example.py", "events.jsonl"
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
    'import io\nf = io.open(".harness/events.jsonl")',          # attribute call: io.open
    'import posixpath\np = posixpath.join(root, "changes")',   # attribute call: any .join
    'from pathlib import PurePosixPath\np = PurePosixPath(".harness/state.yaml")',  # PurePath*
    'p = d / ".events.lock"',                                 # lock file name
    'from keepsail.store._layout import change_log',          # private store import
    'from keepsail.store import _lock',                       # private part via package
    'import keepsail.store._writer',                          # private module import
    'with exclusive_file_lock(p):\n    pass',                # lock outside the store
    'p = base / "changes/events.jsonl"',                      # several segments in one literal
    'from pathlib import Path\np = Path(r".harness\\state.yaml")',  # Windows separator
    'LOG = ".harness/events.jsonl"\np = root / LOG',          # module-level constant
    'f = open(file=".harness/state.yaml")',                   # keyword argument
    'import fcntl',                                           # lock module
    'from msvcrt import locking',                             # lock module (Windows)
    'os.lockf(fd, 1, 0)',                                     # lock call
    'p = d / "completion-transaction-pending.json"',          # completion journal name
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


_FUNCTIONS = (ast.FunctionDef, ast.AsyncFunctionDef)


def _returns_path(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> bool:
    return fn.returns is not None and "Path" in ast.unparse(fn.returns)


def _public_functions(tree: ast.Module) -> list[ast.FunctionDef | ast.AsyncFunctionDef]:
    found: list[ast.FunctionDef | ast.AsyncFunctionDef] = []
    for node in tree.body:
        if isinstance(node, _FUNCTIONS) and not node.name.startswith("_"):
            found.append(node)
        elif isinstance(node, ast.ClassDef) and not node.name.startswith("_"):
            found.extend(item for item in node.body if isinstance(item, _FUNCTIONS)
                         and not item.name.startswith("_"))
    return found


def test_store_public_functions_return_no_runtime_path() -> None:
    offenders = [f"{module.name}:{fn.name}"
                 for module in _public_store_modules()
                 for fn in _public_functions(ast.parse(module.read_text(encoding="utf-8")))
                 if _returns_path(fn)]
    assert offenders == []


def test_path_returning_public_store_function_is_caught() -> None:
    tree = ast.parse("from pathlib import Path\ndef log_path(root: Path) -> Path: ...\n"
                     "async def run_dir(root: Path) -> Path: ...")
    assert [fn.name for fn in _public_functions(tree) if _returns_path(fn)] == [
        "log_path", "run_dir"]


def _private_origin(value: object) -> str:
    """The module a bound value comes from: a module's own name, else the module
    that defines the object."""
    if isinstance(value, ModuleType):
        return value.__name__
    return str(getattr(value, "__module__", ""))


def _leaked_private_objects(module: ModuleType) -> list[str]:
    """Public names a public store module binds to a private part without exporting
    it: a private module itself (`from keepsail.store import _layout as layout`) or
    an object defined in one (`from keepsail.store.changes import ChangeWriter`
    would otherwise reach a private part). Private parts are bound only under
    `_`-prefixed names."""
    exported = set(getattr(module, "__all__", ()))
    return sorted(
        name for name, value in vars(module).items()
        if not name.startswith("_") and name not in exported
        and _private_origin(value).startswith(_PRIVATE))


def test_public_store_modules_bind_no_private_part() -> None:
    offenders = {}
    for path in _public_store_modules():
        try:
            module = importlib.import_module(f"keepsail.store.{path.stem}")
        except ModuleNotFoundError as exc:  # POSIX-only owner (daemon files) on Windows
            if exc.name in _LOCK_MODULES:
                continue
            raise
        leaked = _leaked_private_objects(module)
        if leaked:
            offenders[path.name] = leaked
    assert offenders == {}


def _names_of(wanted: object, module: ModuleType) -> list[str]:
    return sorted(name for name, value in vars(module).items()
                  if not name.startswith("_") and value is wanted)


def test_no_public_name_updates_the_caches() -> None:
    """Exported names included: the store updates the caches itself, with every event it
    writes, and offers nobody else a way to do it."""
    from keepsail.store import _index

    offenders = {}
    for path in _public_store_modules():
        try:
            module = importlib.import_module(f"keepsail.store.{path.stem}")
        except ModuleNotFoundError as exc:  # POSIX-only owner (daemon files) on Windows
            if exc.name in _LOCK_MODULES:
                continue
            raise
        if names := _names_of(_index.note, module):
            offenders[path.name] = names
    assert offenders == {}


def test_a_public_name_for_the_update_is_caught() -> None:
    from keepsail.store import _index

    module = ModuleType("keepsail.store.example")
    module.__all__ = ["refresh"]  # type: ignore[attr-defined]
    module.refresh = _index.note  # type: ignore[attr-defined]
    module._note = _index.note  # type: ignore[attr-defined]  # private name: allowed
    assert _names_of(_index.note, module) == ["refresh"]


def test_leaked_private_object_is_caught() -> None:
    module = ModuleType("keepsail.store.example")
    module.__all__ = ["read"]  # type: ignore[attr-defined]

    class ChangeWriter:
        pass

    ChangeWriter.__module__ = "keepsail.store._writer"
    module.ChangeWriter = ChangeWriter  # type: ignore[attr-defined]
    module.layout = ModuleType("keepsail.store._layout")  # type: ignore[attr-defined]
    module._layout = module.layout  # type: ignore[attr-defined]  # private name: allowed
    assert _leaked_private_objects(module) == ["ChangeWriter", "layout"]


_LOG_PARAMS = frozenset({"events_file", "events_path", "log_path", "log_file", "events_files"})


def _log_path_params(tree: ast.Module) -> list[str]:
    found = []
    for node in ast.walk(tree):
        if isinstance(node, _FUNCTIONS):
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
                     "def fold(log: Path) -> dict: ...\n"
                     "async def replay(events_path: Path) -> dict: ...")
    assert _log_path_params(tree) == ["derive(events_file)", "fold(log)", "replay(events_path)"]
