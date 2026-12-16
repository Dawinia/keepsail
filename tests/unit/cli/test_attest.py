"""CLI tests for `keepsail attest write` / `attest verify`."""
from __future__ import annotations

import subprocess
from pathlib import Path

import pytest
from click.testing import CliRunner

import keepsail.cli.attest as attest_mod
from keepsail.cli import main
from tests.change_logs import all_bytes, write_lines


def _inactive_git_base(root: Path) -> None:
    if (root / ".git").exists():
        return
    # A mocked diff still needs a real commit proving policy absence.
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=root, check=True)
    subprocess.run(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "commit", "--allow-empty", "-qm", "inactive policy fixture"],
        cwd=root, check=True,
    )


def _init(root: Path) -> None:
    _inactive_git_base(root)
    (root / ".harness").mkdir(parents=True, exist_ok=True)
    write_lines(root, [
        '{"change_id":"s","type":"intent_declared","event_id":"e1",'
        '"timestamp":"2026-06-04T00:00:00Z","actor":{"type":"human","identifier":"t"},'
        '"framework":"plain","payload":{}}\n'
    ])


def test_external_disclosure_names_provenance_without_claiming_independence():
    row = {"classification": "external-evidence", "process": {"id": "review", "version": "1"},
           "issuer": "reviewer", "subject_id": "code:exact", "importer": "author",
           "evidence_id": "conclusion-1"}
    line = attest_mod._independence_line("code_review", row)
    assert "external evidence" in line and "process=review/1" in line
    assert "issuer=reviewer" in line and "subject=code:exact" in line
    assert "importer=author" in line and "independence not verified" in line
    assert "evidence=conclusion-1" in line
    assert "self-signed" not in line
    assert line.isascii()


def test_attest_write_help_names_the_one_format():
    result = CliRunner().invoke(main, ["attest", "write", "--help"])
    text = " ".join(result.output.split())
    assert result.exit_code == 0
    assert "attestation/v4" in text
    assert "--format" not in text


# --------------------------------------------------------------------------- #
# attest write (Task 6)
# --------------------------------------------------------------------------- #
def test_attest_write_refuses_an_incomplete_change_before_writing(tmp_path):
    _init(tmp_path)
    before = all_bytes(tmp_path)
    r = CliRunner().invoke(main, ["--workspace", str(tmp_path), "attest", "write", "s"])
    assert r.exit_code == 1
    assert "READY_TO_MERGE" in r.output
    assert all_bytes(tmp_path) == before
    assert not (tmp_path / ".harness/attestations").exists()


@pytest.mark.parametrize("output_format", ["v1", "v2", "v3"])
def test_older_output_formats_are_gone(tmp_path, output_format):
    _init(tmp_path)
    result = CliRunner().invoke(main, ["--workspace", str(tmp_path), "attest", "write",
                                      "s", "--format", output_format])
    assert result.exit_code == 2 and "--format" in result.output


def test_attest_write_no_events_for_slug_errors(tmp_path):
    _init(tmp_path)
    r = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "attest", "write", "other"]
    )
    assert r.exit_code == 1


def test_attest_write_no_config_exits_3(tmp_path):
    r = CliRunner().invoke(main, ["--workspace", str(tmp_path), "attest", "write", "s"])
    assert r.exit_code == 3


# --------------------------------------------------------------------------- #
# attest verify (Task 7)
# --------------------------------------------------------------------------- #
def test_attest_verify_fails_on_uncovered(tmp_path, monkeypatch):
    _init(tmp_path)
    monkeypatch.setattr(
        attest_mod, "_git_name_status", lambda base, head, cwd: "A\tsrc/snuck.py\n"
    )
    r = CliRunner().invoke(
        main,
        ["--workspace", str(tmp_path), "attest", "verify", "--base", "main", "--head", "HEAD"],
    )
    assert r.exit_code == 2
    assert "snuck.py" in r.output


def test_git_diff_uses_nul_protocol_and_preserves_rename_paths(tmp_path):
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.email", "test@example.invalid"],
                   cwd=tmp_path, check=True)
    subprocess.run(["git", "config", "user.name", "fixture"], cwd=tmp_path, check=True)
    (tmp_path / "old name.txt").write_text("same content\n", encoding="utf-8")
    subprocess.run(["git", "add", "."], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "base"], cwd=tmp_path, check=True)
    subprocess.run(["git", "switch", "-qc", "candidate"], cwd=tmp_path, check=True)
    subprocess.run(["git", "mv", "old name.txt", "new 雪 name.txt"], cwd=tmp_path, check=True)
    subprocess.run(["git", "commit", "-qm", "rename"], cwd=tmp_path, check=True)
    raw = attest_mod._git_name_status("main", "HEAD", tmp_path)
    assert raw.endswith("\0")
    entries = attest_mod.parse_name_status(raw)
    assert [(e.status, e.paths) for e in entries] == [
        ("R100", ("old name.txt", "new 雪 name.txt")),
    ]


def test_attest_verify_fail_closed_on_git_error(tmp_path, monkeypatch):
    _init(tmp_path)

    def boom(base, head, cwd):
        raise attest_mod._GitError("no merge base")

    monkeypatch.setattr(attest_mod, "_git_name_status", boom)
    r = CliRunner().invoke(
        main,
        ["--workspace", str(tmp_path), "attest", "verify", "--base", "main", "--head", "HEAD"],
    )
    assert r.exit_code == 4


def test_attest_verify_passes_on_empty_diff(tmp_path, monkeypatch):
    _init(tmp_path)
    monkeypatch.setattr(attest_mod, "_git_name_status", lambda base, head, cwd: "")
    r = CliRunner().invoke(
        main,
        ["--workspace", str(tmp_path), "attest", "verify", "--base", "main", "--head", "HEAD"],
    )
    assert r.exit_code == 0, r.output


# --------------------------------------------------------------------------- #
# HG-12 cut 1: review-independence disclosure (non-failing)
# --------------------------------------------------------------------------- #
import json  # noqa: E402

from keepsail.core.clock import utc_now_iso  # noqa: E402
from keepsail.core.events import Actor, Event  # noqa: E402
from keepsail.core.ulid import new_event_id  # noqa: E402

_DIFF = "A\t.harness/attestations/v4/feat-x.jsonl\nM\tsrc/x.py\n"

# The gate's verdict for a validated record carries the disclosure derived from its
# lifecycle events (`derive_independence` / `gate_bypass_disclosure`); these CLI tests
# stand the verdict in for the gate (the gate itself: test_attestation_v4_gate.py).
_LIFECYCLES: dict[str, list[Event]] = {}


def _event(etype: str, slug: str, ident: str, payload=None) -> Event:
    return Event(event_id=new_event_id(), type=etype, change_id=slug, timestamp=utc_now_iso(),
                 actor=Actor(type="human", identifier=ident), framework="plain",
                 payload=payload or {})


def _attestation(root: Path, slug: str, author: str, reviewer: str) -> None:
    del root
    _LIFECYCLES[slug] = [
        _event("intent_declared", slug, author),
        _event("plan_approved", slug, "cli"),
        _event("implementation_complete", slug, "cli"),
        _event("code_review_passed", slug, reviewer),
    ]


def _fake_gate(root, entries, *, base, head, repository_id=None, target_ref=None):
    from keepsail.core.attestation_replay import derive_independence, gate_bypass_disclosure
    from keepsail.engineering.attestation import AttestationVerdict

    subjects = {p for e in entries for p in e.paths if not p.startswith(".harness/")}
    slugs = [p.rsplit("/", 1)[1][:-len(".jsonl")] for e in entries for p in e.paths
             if p.startswith(".harness/attestations/v4/") and p.rsplit("/", 1)[1][:-6]
             in _LIFECYCLES]
    covered = {"src/x.py"} if slugs else set()
    blockers = [f"changed file not covered by any complete lifecycle: {f}"
                for f in sorted(subjects - covered)]
    return AttestationVerdict(
        ok=not blockers, blockers=blockers, subjects=sorted(subjects),
        covered=sorted(covered), attestations=slugs,
        attestation_paths={s: f".harness/attestations/v4/{s}.jsonl" for s in slugs},
        independence={s: derive_independence(_LIFECYCLES[s]) for s in slugs},
        gate_bypasses={s: gate_bypass_disclosure(_LIFECYCLES[s]) for s in slugs})


@pytest.fixture(autouse=True)
def _reset_lifecycles():
    _LIFECYCLES.clear()
    yield
    _LIFECYCLES.clear()


def _verify(tmp_path, monkeypatch, diff: str, *, json_mode: bool = False):
    _init(tmp_path)
    monkeypatch.setattr(attest_mod, "_git_name_status", lambda b, h, c: diff)
    monkeypatch.setattr(attest_mod, "verify_attestations", _fake_gate)
    args = ["--workspace", str(tmp_path)]
    if json_mode:
        args.append("--json")
    args += ["attest", "verify", "--base", "main", "--head", "HEAD"]
    return CliRunner().invoke(main, args)


def test_verify_discloses_self_signed_line(tmp_path, monkeypatch):
    _attestation(tmp_path, "feat-x", "alice@x", "alice@x")  # author == reviewer
    r = _verify(tmp_path, monkeypatch, _DIFF)
    assert "code review independence: self-signed" in r.output
    assert r.exit_code == 0  # disclosure NEVER changes pass/fail


def test_verify_discloses_independent_line(tmp_path, monkeypatch):
    _attestation(tmp_path, "feat-x", "alice@x", "bob@x")
    r = _verify(tmp_path, monkeypatch, _DIFF)
    assert "code review independence: independent - bob@x" in r.output
    assert r.exit_code == 0


def test_verify_no_validated_attestation_prints_no_independence_line(tmp_path, monkeypatch):
    # subject file but NO added covering attestation → FAIL, and no disclosure line
    r = _verify(tmp_path, monkeypatch, "M\tsrc/x.py\n")
    assert "independence:" not in r.output


def test_verify_json_has_independence_and_stays_one_line(tmp_path, monkeypatch):
    _attestation(tmp_path, "feat-x", "alice@x", "bob@x")
    r = _verify(tmp_path, monkeypatch, _DIFF, json_mode=True)
    assert "independence:" not in r.output  # human text must not leak to JSON
    payload = json.loads(r.output)  # single parseable line
    assert "independence" in payload["data"]
    assert payload["data"]["independence"][0]["classification"] == "independent"


def test_verify_fail_still_discloses_validated_attestation(tmp_path, monkeypatch):
    # feat-x covers src/x.py; src/y.py is an uncovered subject → overall FAIL,
    # but the validated attestation still gets its disclosure line.
    _attestation(tmp_path, "feat-x", "alice@x", "alice@x")
    r = _verify(tmp_path, monkeypatch, _DIFF + "M\tsrc/y.py\n")
    assert r.exit_code == 2  # uncovered y.py fails the gate
    assert "code review independence: self-signed" in r.output  # still emitted


def test_verify_quiet_suppresses_disclosure(tmp_path, monkeypatch):
    _attestation(tmp_path, "feat-x", "alice@x", "bob@x")
    _init(tmp_path)
    monkeypatch.setattr(attest_mod, "_git_name_status", lambda b, h, c: _DIFF)
    monkeypatch.setattr(attest_mod, "verify_attestations", _fake_gate)
    r = CliRunner().invoke(main, [
        "--workspace", str(tmp_path), "--quiet",
        "attest", "verify", "--base", "main", "--head", "HEAD"])
    assert r.exit_code == 0
    assert "independence:" not in r.output


# --------------------------------------------------------------------------- #
# Part C.3: gate-bypass disclosure line (the blocker: test_attestation_v4_gate.py)
# --------------------------------------------------------------------------- #
def test_verify_prints_the_disclosed_bypass_reason(tmp_path, monkeypatch):
    _attestation(tmp_path, "feat-x", "alice@x", "bob@x")
    _LIFECYCLES["feat-x"] += [
        _event("gate_bypassed", "feat-x", "gate", {"tool": "Edit", "file": "src/x.py"}),
        _event("gate_bypass_disclosed", "feat-x", "alice@x", {"reason": "daemon was wedged"}),
    ]
    r = _verify(tmp_path, monkeypatch, _DIFF)
    assert r.exit_code == 0, r.output
    assert "gate bypass: 1 bypass(es), 1 disclosure(s) - daemon was wedged" in r.output


def test_independence_line_override_skip():
    from keepsail.cli.attest import _independence_line
    line = _independence_line(
        "code_review",
        {"classification": "skipped", "reviewer": "t", "skipped": True,
         "override": True, "reason": "deadlock"})
    assert "OVERRIDE" in line
    assert "deadlock" in line


def test_independence_line_names_its_role():
    """A bare `review independence:` beside a labelled plan row would read as "the
    review" and quietly claim the plan row's meaning."""
    from keepsail.cli.attest import _independence_line
    item = {"classification": "independent", "reviewer": "bob@x", "skipped": False,
            "override": False, "reason": None}
    assert _independence_line("code_review", item).startswith("code review independence:")
    assert _independence_line("plan_review", item).startswith("plan review independence:")
    assert _independence_line("code_review", item).isascii()


# --------------------------------------------------------------------------- #
# GitHub #96: the round-budget count reaches the merge disclosure
# --------------------------------------------------------------------------- #
def _attestation_with_holds(root: Path, slug: str, holds: list[tuple[str, int]]) -> None:
    """A complete lifecycle whose review was held by the budget `len(holds)` times."""
    _attestation(root, slug, "alice@x", "bob@x")
    for reviewer, attempted in holds:
        _LIFECYCLES[slug].append(_event("review_budget_exceeded", slug, "review-protocol",
                                        {"reviewer": reviewer, "attempted_round": attempted}))


def test_verify_prints_round_budget_holds(tmp_path, monkeypatch):
    """The count `derive_independence` computes must reach the human line.

    The change that added the counter argued in its own plan that shipping only the
    `report` half drops the half an agent cannot decline to relay — and shipped exactly
    that half. `docs/getting-started.md` already promised this line.
    """
    _attestation_with_holds(tmp_path, "feat-x", [("plan-reviewer", 7), ("plan-reviewer", 8)])
    r = _verify(tmp_path, monkeypatch, _DIFF)
    assert "round budget: held 2 automatic round(s) for a human funding decision" in r.output
    assert r.exit_code == 0  # disclosure NEVER changes pass/fail


def test_verify_budget_hold_is_not_attached_to_the_independence_line(tmp_path, monkeypatch):
    """A hold must not read as a claim about either reviewer.

    `derive_independence` counts every `review_budget_exceeded` whatever role raised it,
    so the figure belongs to the change and to no single role's row. Attaching it to one
    would misattribute it (#96) and — now that there are two rows — print it twice. The
    two numbers therefore travel on separate lines and in separate envelope keys.
    """
    _attestation_with_holds(tmp_path, "feat-x", [("plan-reviewer", 7)])
    r = _verify(tmp_path, monkeypatch, _DIFF)
    assert [ln for ln in r.output.splitlines() if "independence:" in ln] == [
        "code review independence: independent - bob@x",
        'plan review independence: unattributed (legacy "cli" placeholder)',
    ]
    assert sum(ln.startswith("round budget:") for ln in r.output.splitlines()) == 1


def test_verify_without_a_hold_prints_no_budget_line(tmp_path, monkeypatch):
    """A `held 0 round(s)` line on every clean change would be noise."""
    _attestation(tmp_path, "feat-x", "alice@x", "bob@x")
    r = _verify(tmp_path, monkeypatch, _DIFF)
    assert "round budget:" not in r.output


def test_verify_json_carries_per_slug_budget_holds(tmp_path, monkeypatch):
    _attestation_with_holds(tmp_path, "feat-x", [("code-reviewer", 5)])
    r = _verify(tmp_path, monkeypatch, _DIFF, json_mode=True)
    assert "round budget:" not in r.output  # human text must not leak into the envelope
    payload = json.loads(r.output)
    assert payload["data"]["budget_holds"] == [{"slug": "feat-x", "rounds_held": 1}]
    # and the independence item keeps exactly its published shape
    assert "review_budget_rounds_held" not in payload["data"]["independence"][0]


def test_verify_attributes_each_hold_to_its_own_attestation(tmp_path, monkeypatch):
    """Two holding attestations in one base..head range must be attributable.

    The budget line sits in the SAME per-slug loop as `_independence_line`, so each hold
    follows the independence line of the change it belongs to. Emitted from a separate
    loop they were byte-identical and unattributable (code review HDS-002).
    """
    _attestation_with_holds(tmp_path, "feat-x", [("plan-reviewer", 7)])
    _attestation_with_holds(tmp_path, "feat-y", [("code-reviewer", 5), ("code-reviewer", 6)])
    diff = (
        "A\t.harness/attestations/v4/feat-x.jsonl\n"
        "A\t.harness/attestations/v4/feat-y.jsonl\n"
        "M\tsrc/x.py\n"
    )
    r = _verify(tmp_path, monkeypatch, diff)
    prefixes = ("code review independence:", "plan review independence:", "round budget:")
    lines = [ln for ln in r.output.splitlines() if ln.startswith(prefixes)]
    # each hold immediately follows ITS OWN change's pair of independence lines, and is
    # emitted once per attestation rather than once per role
    assert [ln.split(":")[0] for ln in lines] == [
        "code review independence", "plan review independence", "round budget",
        "code review independence", "plan review independence", "round budget",
    ]
    assert "held 1 automatic round(s)" in lines[2]
    assert "held 2 automatic round(s)" in lines[5]
