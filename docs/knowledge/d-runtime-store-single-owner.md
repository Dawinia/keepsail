---
id: d-runtime-store-single-owner
status: proposed
authority: constraint
applies_to:
  global: true
source:
- owner decisions 2026-12-09 (docs/plans/2026-12-09-runtime-store.md, PRINCIPLE/GUARD)
- '#179 code review rounds 5-9: repeated path/consistency defects'
proposed:
  change: 2026-12-09-runtime-store
  at: '2026-12-09T09:16:21.311477Z'
---
Every runtime store keepsail writes under .harness/ has exactly one owner module in keepsail.store; other code asks it by identity and gets values, never a runtime file path.

The runtime data keepsail writes (Change logs, their summaries and the state.yaml index with the one-time switch and locks; context session records; operation logs; gate-block records; verification run archives; the observer host's pid file and log) each has one owner module in `keepsail.store`. That module alone decides the location, takes the locks and keeps reads consistent. Callers (cli, daemon, gates, sensors, engineering, adapters) ask it by Change id, session or run and receive immutable values (e.g. `ChangeLog`); derivations in `keepsail.core` take those values and `keepsail.core` does not import `keepsail.store`. The store's private parts (`_layout`, `_lock`, `_atomic`, `_writer`, `_switch`, `_index`, `_legacy_log`) are imported only inside `keepsail.store`. Owner input under `.harness/` is located only through `keepsail.core.paths`; the agent hosts' own configuration (`.claude/`, `.codex/`) is owned by `keepsail.adapters.agent`.

Why: while callers held log paths, each command re-read and re-derived the same Change in several places, and code review of #179 (rounds 5-9) kept finding the same class of defect: facts taken from different reads, and locations reconstructed from other paths.

Recognized by the check below, a coarse denylist of exactly these forms: the two import contracts (`keepsail.core` does not import `keepsail.store`; the store's private parts are imported only inside `keepsail.store`); and a static scan of src outside `keepsail.store` and `keepsail.core.paths` that fails on (1) a string literal, or a module-level string constant, that is itself an operand of `/` or an argument, positional or keyword, of a call named `Path`, `PurePath`, `PurePosixPath`, `PureWindowsPath`, `joinpath`, `join` or `open` (by the called name or the last name of its attribute, so `os.path.join`, `posixpath.join`, `str.join` and `io.open` count alike) and has a `/`- or `\\`-separated segment that is `.harness`, a listed runtime segment or a `*.lock` file name; (2) importing the store's private parts; (3) a lock: importing `fcntl`/`msvcrt`, or calling (by the same naming rule) `exclusive_file_lock`, `flock`, `lockf` or `locking`. The test also checks three interface shapes, from declarations only: no public function or public-class method of a public store module has a return annotation naming `Path`; no public store module binds a private part under a public name it does not export (neither a private module nor an object defined in one); no function in `keepsail.core` has a parameter named events_file, events_path, log_path, log_file or events_files, or a `Path`-annotated parameter whose name contains "log" or "events". Each same-named segment that is not runtime data is an exception with a fixed number of uses.

Ceiling: every other form is not recognized. For example: strings computed at run time (from configuration, function arguments, variables other than module-level string constants, or external input); a value such as `harness_dir(...)` bound or passed before a path is built from it (owner input is outside this record; its locations are kept in `keepsail.core.paths` and checked by review); file names not in the listed runtime segments; the agent hosts' configuration (owned by `keepsail.adapters.agent`); path text kept for display or evidence (e.g. `summary_path`) later used to open a file; a literal nested inside another argument (e.g. in a list or tuple passed to `join`); a path call or lock primitive reached under another name (e.g. `from pathlib import Path as P`); a store function that returns a path without a return annotation naming `Path` (unannotated, or annotated otherwise), or one nested in another function or a private class; a core function that takes a log path under another parameter name (e.g. an unannotated `path`). Review covers those against this record.

```check
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src lint-imports --config .importlinter --contract core-without-store --contract store-private --no-cache && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -m pytest -q -p no:cacheprovider tests/unit/store/test_runtime_store_guard.py
```

```counterexample path=src/keepsail/cli/_ce_runtime_store.py
LOG = ROOT / ".harness" / "changes"  # forbidden: a runtime location built outside keepsail.store
```
