"""Edge inputs keep main's behaviour (code review round 5, non-blocking 8)."""
from __future__ import annotations

from pathlib import Path

import pytest
from click.testing import CliRunner

from keepsail.cli import main
from keepsail.core.knowledge import KnowledgeError
from keepsail.store import _layout, changes


def _harness(root: Path) -> None:
    (root / ".harness").mkdir()


def test_an_existing_empty_log_is_a_log(tmp_path: Path) -> None:
    _harness(tmp_path)
    path = _layout.change_log(tmp_path, "empty")
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    assert changes.read(tmp_path, "empty").exists is True
    assert changes.read(tmp_path, "missing").exists is False


def test_attest_of_an_empty_log_reports_its_state_not_a_missing_log(tmp_path: Path) -> None:
    from keepsail.core.canonical_record import ApprovalError
    from keepsail.engineering.attestation import build_attestation

    _harness(tmp_path)
    path = _layout.change_log(tmp_path, "empty")
    path.parent.mkdir(parents=True)
    path.write_bytes(b"")
    with pytest.raises(ApprovalError, match="requires a completed Change"):
        build_attestation(tmp_path, "empty")


def test_switch_abandon_open_treats_any_existing_marker_as_switched(tmp_path: Path) -> None:
    _harness(tmp_path)
    marker = _layout.switch_record(tmp_path)
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.write_text("", encoding="utf-8")
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "state", "switch",
                                       "--abandon-open"])
    assert result.exit_code == 0, result.output
    assert "already in use" in result.output


def test_a_knowledge_request_without_change_is_diagnosed_not_a_key_error(
        tmp_path: Path) -> None:
    from keepsail.cli.knowledge import NOTE_EVENT, _submit

    _harness(tmp_path)
    with pytest.raises(KnowledgeError):
        _submit(tmp_path, NOTE_EVENT, {})
