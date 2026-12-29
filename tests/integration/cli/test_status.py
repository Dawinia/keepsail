"""Integration tests for `keepsail status` (Phase 2 Task 2.4).

Read-only command: replays per-Change logs through reducer and renders per-change
state. No event emission, no post_emit_refresh wiring needed.

Coverage map:
- test_status_no_harness_exits_3              — exit 3 when .harness/ missing
- test_status_with_slug_shows_change          — `status <slug>` for known slug
- test_status_unknown_slug_exits_validation_with_format_error
                                                — unknown slug is an
                                                  identifier-miss, NOT an
                                                  empty-filter; exit 2 + Hint
- test_status_rejects_slug_with_all_flag      — `<slug> --all` mutex → exit 2
- test_status_default_most_recent_active      — no args + no flag → most recently active
- test_status_all_includes_terminal           — `--all` includes ARCHIVED/ABANDONED
- test_status_json_envelope_schema            — `--json` shape: envelope.data.changes[]
"""
import json
from pathlib import Path

import pytest
from click.testing import CliRunner

from keepsail.cli import main
from keepsail.gates.decisions import SUGGESTIONS


def _init(tmp_path: Path) -> None:
    CliRunner().invoke(main, ["--workspace", str(tmp_path), "init"])


def _start(tmp_path: Path, slug: str) -> None:
    CliRunner().invoke(main, ["--workspace", str(tmp_path), "change", "start", slug])


def _abandon(tmp_path: Path, slug: str) -> None:
    CliRunner().invoke(main, ["--workspace", str(tmp_path), "change", "abandon", slug])


def test_status_no_harness_exits_3(tmp_path: Path) -> None:
    """No `.harness/` → HarnessNotInitialized → exit 3 (EXIT_NO_CONFIG)."""
    r = CliRunner().invoke(main, ["--workspace", str(tmp_path), "status"])
    assert r.exit_code == 3


def test_status_with_slug_shows_change(tmp_path: Path) -> None:
    """`status <slug>` renders that single change's current_state line."""
    _init(tmp_path)
    _start(tmp_path, "ch-alpha")
    r = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "status", "ch-alpha"]
    )
    assert r.exit_code == 0
    assert "ch-alpha" in r.output
    assert "INTENT_DECLARED" in r.output


def test_status_unknown_slug_exits_validation_with_format_error(tmp_path: Path) -> None:
    """Identifier semantics: unknown slug → EXIT_VALIDATION + actionable stderr.

    `status <slug>` is an identifier query (like `change resume <slug>`, `git
    show <sha>`, `docker inspect <name>`, `kubectl get pod <name>`, `gh pr view
    <num>`): naming a specific missing object is a user error, not "filter
    matched nothing". This contrasts with `change list` (filter command),
    which still returns exit 0 + empty result.

    Verifies the canonical format_error shape lands on stderr: subcommand
    prefix + the offending slug + a Hint line pointing at recovery.
    """
    _init(tmp_path)
    _start(tmp_path, "ch-known")
    r = CliRunner().invoke(
        main,
        ["--workspace", str(tmp_path), "status", "no-such-slug"],
    )
    assert r.exit_code == 2  # EXIT_VALIDATION — same as `change resume <unknown>`
    assert "keepsail status:" in r.stderr
    assert "unknown change slug" in r.stderr
    assert "no-such-slug" in r.stderr
    assert "Hint:" in r.stderr


def test_status_rejects_slug_with_all_flag(tmp_path: Path) -> None:
    """`status <slug> --all` is mutex-incoherent → EXIT_VALIDATION with hint.

    Symmetric with `change list --active --archived` (also exit 2): the user
    asked for one specific change AND every change simultaneously, which can't
    both be honored. Previously, `--all` silently shadowed the slug.
    """
    _init(tmp_path)
    r = CliRunner().invoke(
        main,
        ["--workspace", str(tmp_path), "status", "any-slug", "--all"],
    )
    assert r.exit_code == 2  # EXIT_VALIDATION
    assert "cannot be combined" in r.stderr
    assert "Hint:" in r.stderr


def test_status_default_most_recent_active(tmp_path: Path) -> None:
    """No args + no `--all` → fall back to the MOST RECENTLY active change.

    Two non-terminal changes: the fallback resolves the one most recently active
    (later `last_event_at`), not the oldest — so a stale, earlier change can't
    hijack the resolution (HG-STALE-MERGED-CHANGE).
    """
    _init(tmp_path)
    _start(tmp_path, "ch-first")
    _start(tmp_path, "ch-second")
    r = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "--json", "status"]
    )
    assert r.exit_code == 0
    payload = json.loads(r.output)
    changes = payload["data"]["changes"]
    assert len(changes) == 1
    # ch-second was started later → later last_event_at → it is the active one.
    assert changes[0]["change_id"] == "ch-second"


def test_status_all_includes_terminal(tmp_path: Path) -> None:
    """`--all` returns every change, including ABANDONED (terminal state)."""
    _init(tmp_path)
    _start(tmp_path, "ch-active")
    _start(tmp_path, "ch-doomed")
    _abandon(tmp_path, "ch-doomed")
    r = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "--json", "status", "--all"]
    )
    assert r.exit_code == 0
    payload = json.loads(r.output)
    slugs = {c["change_id"] for c in payload["data"]["changes"]}
    assert slugs == {"ch-active", "ch-doomed"}
    # Verify the terminal one is actually marked ABANDONED (proves `--all`
    # isn't just "active + something else"; it's truly everything).
    by_id = {c["change_id"]: c for c in payload["data"]["changes"]}
    assert by_id["ch-doomed"]["current_state"] == "ABANDONED"


def test_status_json_envelope_schema(tmp_path: Path) -> None:
    """`--json` emits the standard 6-key envelope; `data.changes` is a list of dicts."""
    _init(tmp_path)
    _start(tmp_path, "ch-only")
    r = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "--json", "status", "ch-only"]
    )
    assert r.exit_code == 0
    payload = json.loads(r.output)
    assert payload["command"] == "status"
    assert payload["status"] == "pass"
    assert payload["exit_code"] == 0
    assert payload["errors"] == []
    assert isinstance(payload["data"]["changes"], list)
    assert len(payload["data"]["changes"]) == 1
    entry = payload["data"]["changes"][0]
    # ChangeState fields the contract leans on (per cli/status.py text format)
    assert entry["change_id"] == "ch-only"
    assert entry["current_state"] == "INTENT_DECLARED"
    assert entry["last_event_type"] == "intent_declared"
    assert entry["last_event_at"]


def test_status_shows_next_step_for_blocking_state(tmp_path: Path) -> None:
    """A change in a blocking state surfaces a `next:` step from SUGGESTIONS.

    After `change start`, the change is INTENT_DECLARED (blocking), so the
    human render carries a `next:` line and the `--json` entry a `next` key,
    both holding SUGGESTIONS["INTENT_DECLARED"]. The block-message redirect
    from Task 3 ("run `keepsail status` for the next valid step") lands
    on a real next step, not a dead end.
    """
    _init(tmp_path)
    _start(tmp_path, "ch1")
    human = CliRunner().invoke(main, ["--workspace", str(tmp_path), "status", "ch1"])
    assert human.exit_code == 0, human.output
    assert "next:" in human.output.lower()
    assert SUGGESTIONS["INTENT_DECLARED"] in human.output
    js = CliRunner().invoke(
        main, ["--workspace", str(tmp_path), "--json", "status", "ch1"]
    )
    assert js.exit_code == 0, js.output
    changes = json.loads(js.output)["data"]["changes"]
    assert any(SUGGESTIONS["INTENT_DECLARED"] in str(e.get("next", "")) for e in changes)


# --- HG-02.C: status surfaces the reviewer strategy in review states ----------


def _seed_awaiting_plan_review(tmp_path: Path, slug: str) -> None:
    from keepsail.core.events import Actor, Event
    from keepsail.core.ulid import new_event_id
    from keepsail.store import changes, history

    for t in ("intent_declared", "plan_ready"):
        changes.emit(
            tmp_path,
            Event(
                event_id=new_event_id(), type=t, change_id=slug,
                timestamp="2026-06-02T00:00:00Z",
                actor=Actor(type="human", identifier="cli"),
                framework="plain", payload={},
            )
        )
    history.load_summaries(tmp_path)


def _seed_awaiting_code_review(tmp_path: Path, slug: str) -> None:
    from keepsail.core.events import Actor, Event
    from keepsail.core.ulid import new_event_id
    from keepsail.store import changes, history

    for t in (
        "intent_declared",
        "plan_ready",
        "plan_approved",
        "implementation_started",
        "verification_passed",
        "implementation_complete",
    ):
        changes.emit(
            tmp_path,
            Event(
                event_id=new_event_id(), type=t, change_id=slug,
                timestamp="2026-06-02T00:00:00Z",
                actor=Actor(type="human", identifier="cli"),
                framework="plain", payload={},
            )
        )
    history.load_summaries(tmp_path)


def test_status_pending_review_without_historical_governance(tmp_path: Path) -> None:
    _init(tmp_path)
    assert not (tmp_path / ".harness/review-governance.yaml").exists()
    for slug, seed, state in (
        ("plan", _seed_awaiting_plan_review, "AWAITING_PLAN_REVIEW"),
        ("code", _seed_awaiting_code_review, "AWAITING_CODE_REVIEW"),
    ):
        seed(tmp_path, slug)
        human = CliRunner().invoke(main, ["--workspace", str(tmp_path), "status", slug])
        assert human.exit_code == 0, human.output
        assert state in human.output
        assert "review import" in human.output

        machine = CliRunner().invoke(
            main, ["--workspace", str(tmp_path), "--json", "status", slug]
        )
        assert machine.exit_code == 0, machine.output
        entry = json.loads(machine.stdout)["data"]["changes"][0]
        assert entry["current_state"] == state
        assert "reviewer" not in entry
        assert "review import" in entry["next"]


def test_status_no_strategy_line_outside_review_state(tmp_path: Path) -> None:
    _init(tmp_path)
    _start(tmp_path, "demo")  # INTENT_DECLARED — not a review state
    r = CliRunner().invoke(main, ["--workspace", str(tmp_path), "status", "demo"])
    assert r.exit_code == 0, r.output
    assert "strategy" not in r.output.lower()


_OLD_GOVERNANCE = (
    "version: 1\nreview:\n  sources:\n    human:\n      kind: human\n  roles:\n"
    "    plan-reviewer:\n      participants: [human]\n      min_independent: 1\n"
    "    code-reviewer:\n      participants: [human]\n      min_independent: 1\n"
)
_OLD_PROFILES = "version: 1\nsources:\n  human:\n    protocol: human\n"


@pytest.mark.parametrize("profiles", [None, _OLD_PROFILES, "version: [1\n"],
                         ids=["no-profiles", "profiles", "broken-profiles"])
@pytest.mark.parametrize("governance", [None, _OLD_GOVERNANCE, "version: [1\n"],
                         ids=["no-governance", "governance", "broken-governance"])
def test_status_does_not_depend_on_the_retired_review_configuration(
    tmp_path: Path, governance: str | None, profiles: str | None
) -> None:
    """The retired reviewer configuration files stay the user's; status reads neither."""
    _init(tmp_path)
    _seed_awaiting_plan_review(tmp_path, "plan")
    _seed_awaiting_code_review(tmp_path, "code")

    def outputs() -> list[str]:
        out = []
        for argv in (["status"], ["status", "--all"], ["status", "plan"], ["status", "code"]):
            for mode in ([], ["--json"]):
                r = CliRunner().invoke(main, ["--workspace", str(tmp_path), *mode, *argv])
                assert r.exit_code == 0, (argv, r.output)
                out.append(r.output)
        return out

    without = outputs()
    files = {tmp_path / ".harness/review-governance.yaml": governance,
             tmp_path / ".harness/review-profiles.local.yaml": profiles}
    for path, text in files.items():
        if text is not None:
            path.write_text(text, encoding="utf-8")
    assert outputs() == without
    for path, text in files.items():
        assert (path.read_text(encoding="utf-8") if path.exists() else None) == text


def test_status_all_json_shows_only_the_summary_of_terminal_changes(tmp_path: Path) -> None:
    """`--all` reads terminal Changes from the index summary (plan C1.2): it emits
    only the summary fields and says so, never defaults standing in for log facts."""
    from keepsail.store.changes import SUMMARY_FIELDS

    _init(tmp_path)
    _start(tmp_path, "ch-active")
    _start(tmp_path, "ch-doomed")
    _abandon(tmp_path, "ch-doomed")
    r = CliRunner().invoke(main, ["--workspace", str(tmp_path), "--json", "status", "--all"])
    assert r.exit_code == 0, r.output
    by_id = {c["change_id"]: c for c in json.loads(r.output)["data"]["changes"]}
    doomed = by_id["ch-doomed"]
    assert doomed["shape"] == "summary"
    assert set(doomed) == {"shape", *SUMMARY_FIELDS}
    assert "effective_approval" not in doomed and "event_counts" not in doomed
    assert by_id["ch-active"]["shape"] == "full"
    assert "effective_approval" in by_id["ch-active"]
