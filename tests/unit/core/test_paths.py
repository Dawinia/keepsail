from pathlib import Path

import pytest

from keepsail.core.paths import (
    HarnessNotInitialized,
    find_harness_root,
    gates_yaml_path,
    sensors_yaml_path,
    verification_yaml_path,
)
from keepsail.store import _layout
from keepsail.store.verification_results import new_run


def test_gate_blocks_path_is_under_harness(tmp_path: Path):
    assert _layout.gate_blocks(tmp_path) == tmp_path / ".harness" / "gate-blocks.jsonl"


def test_find_harness_root_walks_up(tmp_path: Path):
    (tmp_path / ".harness").mkdir()
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    assert find_harness_root(nested) == tmp_path


def test_find_harness_root_returns_immediate_if_at_root(tmp_path: Path):
    (tmp_path / ".harness").mkdir()
    assert find_harness_root(tmp_path) == tmp_path


def test_find_harness_root_raises_when_missing(tmp_path: Path):
    with pytest.raises(HarnessNotInitialized) as exc:
        find_harness_root(tmp_path)
    assert ".harness" in str(exc.value)


def test_path_helpers(tmp_path: Path):
    assert _layout.change_log(tmp_path, "c1") == (
        tmp_path / ".harness" / "changes" / "c1" / "events.jsonl"
    )
    assert not _layout.changes_dir(tmp_path).exists()  # computing a path creates nothing
    assert _layout.finished_changes(tmp_path) == (
        tmp_path / ".harness" / "changes" / ".finished.json"
    )
    assert _layout.state_lock(tmp_path) == tmp_path / ".harness" / ".state.lock"


def test_sensors_and_gates_yaml_paths(tmp_path: Path):
    """Direct coverage for the registry-config path helpers (I-3 review fix).

    Prior to this test the helpers were only exercised indirectly via the
    Phase 3.5 CLI tests; if Phase 5/8/11/13 change the signature we now get
    a localized failure here rather than a cascade through the CLI suite.
    """
    assert sensors_yaml_path(tmp_path) == tmp_path / ".harness" / "sensors.yaml"
    assert gates_yaml_path(tmp_path) == tmp_path / ".harness" / "gates.yaml"


def test_verification_path_helpers(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """Phase 8 verification path helpers (verification.yaml + per-run archive)."""
    assert (
        verification_yaml_path(tmp_path)
        == tmp_path / ".harness" / "verification.yaml"
    )
    # Hyphen in the `verification-results` segment; change_id then the run stamp
    # (the start time, ":" made "-") nest under it; computing it creates nothing.
    monkeypatch.setattr("keepsail.store.verification_results.utc_now_iso",
                        lambda: "2026-05-29T00:00:00Z")
    archive = new_run(tmp_path, "my-change")
    assert Path(archive.text) == (
        tmp_path / ".harness" / "verification-results" / "my-change" / "2026-05-29T00-00-00Z"
    )
    assert not Path(archive.text).exists()
