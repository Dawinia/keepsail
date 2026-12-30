"""Every contract in .importlinter holds, so a required check (pytest) guards them all."""

import configparser
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CONTRACTS = {"core-is-base", "core-without-store", "store-private", "history-by-name",
             "core-acyclic", "daemon-without-cli"}

HISTORY_IMPORTS = {  # file -> an import of the history module it may not have
    "cli/on_merge.py": "from keepsail.store import history",
    "cli/done.py": "def late():\n    from keepsail.store.history import load_summaries as past",
    "gates/__init__.py": "import keepsail.store.history as current",
    "store/changes.py": "from keepsail.store.history import read_all",
}


CACHE_IMPORTS = {  # file -> an import of what updates the caches it may not have
    "cli/done.py": "from keepsail.store._index import note",
    "daemon/hook_entry.py": "def late():\n    from keepsail.store import _index as caches",
    "sensors/dispatcher.py": "import keepsail.store._index",
}


def _lint(source: Path, *options: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", "from importlinter.cli import lint_imports_command as c; c()",
         "--config", str(ROOT / ".importlinter"), "--no-cache", *options],
        cwd=source.parent, env={**os.environ, "PYTHONPATH": str(source), "PYTHONUTF8": "1"},
        capture_output=True, text=True, encoding="utf-8")


def test_import_contracts_hold():
    config = configparser.ConfigParser()
    config.read(ROOT / ".importlinter", encoding="utf-8")
    declared = {name.rsplit(":", 1)[1] for name in config.sections() if ":contract:" in name}
    assert declared == CONTRACTS
    run = _lint(ROOT / "src")
    assert run.returncode == 0, run.stdout + run.stderr


def test_history_contract_catches_every_form_of_import(tmp_path):
    # The real contract on a tree that has only the files it is about.
    config = configparser.ConfigParser()
    config.read(ROOT / ".importlinter", encoding="utf-8")
    allowed = config["importlinter:contract:history-by-name"]["allowed_importers"].split()
    source = tmp_path / "src"
    files = {name.replace(".", "/") + ".py": "from keepsail.store import history"
             for name in allowed}
    files |= {"keepsail/store/history.py": "", "keepsail/store/__init__.py": "",
              "keepsail/cli/__init__.py": "", "keepsail/__init__.py": ""}
    for name, content in files.items():
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text(content + "\n", encoding="utf-8")
    kept = _lint(source, "--contract", "history-by-name")
    assert kept.returncode == 0, kept.stdout + kept.stderr
    for name, added in HISTORY_IMPORTS.items():
        (source / "keepsail" / name).parent.mkdir(exist_ok=True)
        (source / "keepsail" / name).write_text(added + "\n", encoding="utf-8")
    run = _lint(source, "--contract", "history-by-name")
    assert run.returncode != 0
    for name in HISTORY_IMPORTS:
        module = "keepsail." + name.removesuffix(".py").removesuffix("/__init__").replace("/", ".")
        assert f"{module} -> keepsail.store.history" in run.stdout, run.stdout


def test_only_the_store_can_update_the_caches(tmp_path):
    config = configparser.ConfigParser()
    config.read(ROOT / ".importlinter", encoding="utf-8")
    contract = config["importlinter:contract:store-private"]
    packages, private = contract["source_modules"].split(), contract["forbidden_modules"].split()
    source = tmp_path / "src"
    files = {name.replace(".", "/") + "/__init__.py": ""
             for name in ("keepsail", "keepsail.store", *packages)}
    files |= {name.replace(".", "/") + ".py": "" for name in private}
    files["keepsail/store/changes.py"] = "from keepsail.store import _index"
    files["keepsail/cli/status.py"] = "from keepsail.store import changes"
    for name, content in files.items():
        (source / name).parent.mkdir(parents=True, exist_ok=True)
        (source / name).write_text(content + "\n", encoding="utf-8")
    kept = _lint(source, "--contract", "store-private")
    assert kept.returncode == 0, kept.stdout + kept.stderr
    for name, added in CACHE_IMPORTS.items():
        (source / "keepsail" / name).write_text(added + "\n", encoding="utf-8")
    run = _lint(source, "--contract", "store-private")
    assert run.returncode != 0
    for name in CACHE_IMPORTS:
        module = "keepsail." + name.removesuffix(".py").replace("/", ".")
        assert f"{module} -> keepsail.store._index" in run.stdout, run.stdout
