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

Recognized by the check below: the two import contracts; and a static scan of src outside `keepsail.store` and `keepsail.core.paths` that fails on a string literal, or a module-level string constant, used where a path is built (an operand of `/`, an argument, positional or keyword, of `Path`, `joinpath`, `os.path.join` or `open`) with a `/`- or `\\`-separated segment that is `.harness`, a runtime segment or a lock file name; on `harness_dir(...)`, directly or through a name bound to it by `=`, an annotated `=` or `:=`, used as the left operand of `/`, the receiver of `joinpath` or an argument (positional or keyword) of `Path`, `os.path.join` or `open`; on importing the store's private parts; and on a file lock (`exclusive_file_lock`, `fcntl`/`msvcrt`, a `flock`/`lockf`/`locking` call). Each same-named segment that is not runtime data is an exception with a fixed number of uses.

Ceiling: the check cannot recognize strings computed at run time (from configuration, function arguments, variables other than module-level string constants, or external input), path text kept for display or evidence (e.g. `summary_path`) later used to open a file, a lock primitive reached under another name, or a `harness_dir(...)` value passed through other expressions (e.g. a function argument or a container) before a path is built from it. Review covers those against this record.

```check
PYTHONPATH=src lint-imports --config .importlinter --contract core-without-store --contract store-private --no-cache && PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=src python -m pytest -q -p no:cacheprovider tests/unit/store/test_runtime_store_guard.py
```

```counterexample path=src/keepsail/cli/_ce_runtime_store.py
LOG = ROOT / ".harness" / "changes"  # forbidden: a runtime location built outside keepsail.store
```
