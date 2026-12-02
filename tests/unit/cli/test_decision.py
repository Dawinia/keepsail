# tests/unit/cli/test_decision.py
import json
from pathlib import Path

from click.testing import CliRunner

from keepsail.cli import main
from keepsail.core.decision_check import fingerprint_file
from keepsail.core.decisions import (
    Decision,
    compute_body_hash,
    decisions_dir,
    parse_decision_file,
    write_decision,
)

NEW = ["knowledge", "new", "--authority", "constraint", "--global", "--source", "test"]


def _ratify(root: Path, did: str, *, dry_run: bool = False):
    """The owner's recognition of a record, as these fixtures need it.

    Agents never recognize; the CLI path is `knowledge recognize` (interactive or a
    recognized process's conclusion). This helper applies the same bite-test and
    writes the ratified record directly, so check/reconcile behavior can be tested.
    """
    from types import SimpleNamespace

    from keepsail.core.check_runner import bite_test
    from keepsail.core.decisions import authority_digest

    try:
        d = parse_decision_file(decisions_dir(root) / f"{did}.md")
    except ValueError as exc:
        return SimpleNamespace(exit_code=2, output=f"malformed: {exc}")
    if d.check is not None:
        if d.counterexample is None:
            return SimpleNamespace(exit_code=2, output="check but no counterexample")
        verdict = bite_test(root, d.check, d.counterexample)
        if not verdict.ok:
            return SimpleNamespace(exit_code=2, output=f"BITE-TEST FAILED: {verdict.reason}")
        if dry_run:
            return SimpleNamespace(exit_code=0, output=f"bite-test: {verdict.reason}")
    elif dry_run:
        return SimpleNamespace(exit_code=0, output="no check")
    d.status = "ratified"
    d.ratified_by, d.ratified_at = "owner", "2026-12-01T00:00:00Z"
    d.ratified_text_hash = compute_body_hash(d.body)
    d.authority = d.authority or "constraint"
    d.applies_to = d.applies_to or {"global": True}
    d.recognition = {"decision": "ratify", "by": "owner", "process": "test", "at": "t",
                     "fields_digest": authority_digest(d)}
    write_decision(d)
    return SimpleNamespace(exit_code=0, output=f"ratified {did}")


def _init(tmp_path: Path) -> Path:
    (tmp_path / ".harness").mkdir()
    return tmp_path


def _seed_clean_src(root):
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "src/app.py").write_text("clean = True\n", encoding="utf-8")


TIER1 = (
    "Passwords never stored with MD5.\n\n"
    "```check\n! grep -rIn \"md5(.*password\" src/\n```\n\n"
    "```counterexample path=src/legacy.py\npw = md5(user.password)\n```\n"
)


def test_ratify_accepts_when_check_bites(tmp_path):
    root = _init(tmp_path)
    _seed_clean_src(root)
    _w(root / "docs/knowledge/d-pw.md", f"---\nid: d-pw\nstatus: proposed\n---\n{TIER1}")
    r = _ratify(root, "d-pw")
    assert r.exit_code == 0, r.output
    assert parse_decision_file(root / "docs/knowledge/d-pw.md").status == "ratified"


def test_reratify_tier1_rejected_when_code_now_violates(tmp_path):
    root = _init(tmp_path)
    _seed_clean_src(root)
    _w(root / "docs/knowledge/d-pw.md", f"---\nid: d-pw\nstatus: proposed\n---\n{TIER1}")
    ok = _ratify(root, "d-pw")
    assert ok.exit_code == 0
    # code now violates the check
    (root / "src/legacy.py").write_text("pw = md5(user.password)\n")
    r = _ratify(root, "d-pw")
    assert r.exit_code == 2 and "current code" in r.output


def test_ratify_rejects_malformed_counterexample_path(tmp_path):
    root = _init(tmp_path)
    _seed_clean_src(root)
    body = ("x.\n\n```check\n! grep -rIn md5 src/\n```\n\n"
            "```counterexample path=../escape.py\nbad\n```\n")
    _w(root / "docs/knowledge/d-bad.md", f"---\nid: d-bad\nstatus: proposed\n---\n{body}")
    r = _ratify(root, "d-bad")
    assert r.exit_code == 2 and "malformed" in r.output  # clean error, NOT a traceback


def test_ratify_rejects_hollow_check(tmp_path):
    root = _init(tmp_path)
    _seed_clean_src(root)
    body = "Be safe.\n\n```check\ntrue\n```\n\n```counterexample path=src/x.py\nbad\n```\n"
    _w(root / "docs/knowledge/d-h.md", f"---\nid: d-h\nstatus: proposed\n---\n{body}")
    r = _ratify(root, "d-h")
    assert r.exit_code == 2
    assert "did not bite" in r.output
    assert parse_decision_file(root / "docs/knowledge/d-h.md").status == "proposed"


def test_ratify_rejects_check_without_counterexample(tmp_path):
    root = _init(tmp_path)
    _seed_clean_src(root)
    body = "No md5.\n\n```check\n! grep -rIn md5 src/\n```\n"
    _w(root / "docs/knowledge/d-n.md", f"---\nid: d-n\nstatus: proposed\n---\n{body}")
    r = _ratify(root, "d-n")
    assert r.exit_code == 2 and "counterexample" in r.output


def test_dry_run_does_not_change_status(tmp_path):
    root = _init(tmp_path)
    _seed_clean_src(root)
    _w(root / "docs/knowledge/d-pw.md", f"---\nid: d-pw\nstatus: proposed\n---\n{TIER1}")
    r = _ratify(root, "d-pw", dry_run=True)
    assert r.exit_code == 0 and "bites" in r.output
    assert parse_decision_file(root / "docs/knowledge/d-pw.md").status == "proposed"


def test_tier3_decision_ratifies_without_bite_test(tmp_path):
    root = _init(tmp_path)
    CliRunner().invoke(
        main, ["--workspace", str(root), *NEW, "d-c",
               "--text", "Code should be elegant."])
    r = _ratify(root, "d-c")
    assert r.exit_code == 0


def test_new_creates_proposed(tmp_path):
    root = _init(tmp_path)
    r = CliRunner().invoke(main, ["--workspace", str(root), *NEW,
                                  "d-auth", "--text", "Auth must be stateless."])
    assert r.exit_code == 0, r.output
    f = root / "docs/knowledge/d-auth.md"
    assert f.exists()
    assert "status: proposed" in f.read_text()
    assert "Auth must be stateless." in f.read_text()


def test_new_rejects_bad_id(tmp_path):
    root = _init(tmp_path)
    r = CliRunner().invoke(main, ["--workspace", str(root), *NEW,
                                  "d-Auth", "--text", "x"])
    assert r.exit_code == 2


def test_new_refuses_casefold_collision(tmp_path):
    root = _init(tmp_path)
    CliRunner().invoke(main, ["--workspace", str(root), *NEW,
                              "d-a", "--text", "x"])
    r = CliRunner().invoke(main, ["--workspace", str(root), *NEW,
                                  "d-A", "--text", "y"])
    assert r.exit_code == 2


def test_ratify_missing_decision(tmp_path):
    root = _init(tmp_path)
    import pytest

    with pytest.raises(FileNotFoundError):
        _ratify(root, "d-x")


def _new_ratified(root, did):
    CliRunner().invoke(main, ["--workspace", str(root), *NEW, did, "--text", "x"])
    _ratify(root, did)




def test_check_clean_exit0(tmp_path):
    root = _init(tmp_path)
    _new_ratified(root, "d-a")
    (root / "src").mkdir()
    (root / "src/x.py").write_text("# @knowledge:d-a\n", encoding="utf-8")
    r = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check"])
    assert r.exit_code == 0, r.output


def test_check_dangling_up_exit2(tmp_path):
    root = _init(tmp_path)
    (root / "src").mkdir()
    (root / "src/x.py").write_text("# @knowledge:d-ghost\n", encoding="utf-8")
    r = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check"])
    assert r.exit_code == 2
    assert "d-ghost" in r.output


def test_check_dangling_down_is_warn_exit0(tmp_path):
    root = _init(tmp_path)
    _new_ratified(root, "d-a")  # ratified, no anchor
    r = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check"])
    assert r.exit_code == 0
    assert "d-a" in r.output  # warning surfaced


def test_check_malformed_exit3(tmp_path):
    root = _init(tmp_path)
    (root / "docs/knowledge").mkdir(parents=True)
    (root / "docs/knowledge/d-a.md").write_text("no frontmatter\n", encoding="utf-8")
    r = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check"])
    assert r.exit_code == 3


def test_check_error_dominates_dangling_up(tmp_path):
    # precedence: a record error (3) wins over a dangling-up (2)
    root = _init(tmp_path)
    (root / "docs/knowledge").mkdir(parents=True)
    (root / "docs/knowledge/d-a.md").write_text("no frontmatter\n", encoding="utf-8")
    (root / "src").mkdir()
    (root / "src/x.py").write_text("# @knowledge:d-ghost\n", encoding="utf-8")
    r = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check"])
    assert r.exit_code == 3


def test_check_json_envelope(tmp_path):
    # --json is the GLOBAL flag (root position) → frozen 6-key envelope.
    root = _init(tmp_path)
    (root / "src").mkdir()
    (root / "src/x.py").write_text("# @knowledge:d-ghost\n", encoding="utf-8")
    r = CliRunner().invoke(main, ["--workspace", str(root), "--json", "knowledge", "check"])
    payload = json.loads(r.output)
    assert payload["command"] == "knowledge check"
    assert payload["status"] == "fail"
    assert payload["exit_code"] == 2
    assert payload["data"]["dangling_up"] == [{"id": "d-ghost", "file": "src/x.py", "line": 1}]
    assert payload["data"]["dangling_down"] == []
    assert payload["errors"] == []


def _w(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


TAMPERED = ("---\nid: d-pw\nstatus: ratified\nratified_by: a@b.com\n"
            "ratified_text_hash: sha256:deadbeef\n---\nClaim.\n")


def test_check_blocks_on_integrity_violation(tmp_path):
    root = _init(tmp_path)
    _w(root / "docs/knowledge/d-pw.md", TAMPERED)
    r = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check"])
    assert r.exit_code == 2                       # EXIT_VALIDATION
    assert "INTEGRITY" in r.output


def test_check_json_lists_integrity_violations(tmp_path):
    root = _init(tmp_path)
    _w(root / "docs/knowledge/d-pw.md", TAMPERED)
    r = CliRunner().invoke(main, ["--workspace", str(root), "--json", "knowledge", "check"])
    payload = json.loads(r.output)
    assert payload["data"]["integrity_violations"] == [
        {"id": "d-pw", "file": "docs/knowledge/d-pw.md"}
    ]
    assert payload["status"] == "fail"


UNHASHED = ("---\nid: d-old\nstatus: ratified\nratified_by: a@b.com\n"
            "---\nlegacy claim.\n")


def test_check_warns_not_blocks_on_unhashed_ratified(tmp_path):
    root = _init(tmp_path)
    _w(root / "docs/knowledge/d-old.md", UNHASHED)
    # text path: warns, exit 0, mentions the id
    r = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check"])
    assert r.exit_code == 0, r.output
    assert "d-old" in r.output and "warning" in r.output.lower()
    # json path: status warning, key populated, not an integrity violation
    rj = CliRunner().invoke(main, ["--workspace", str(root), "--json", "knowledge", "check"])
    payload = json.loads(rj.output)
    assert payload["status"] == "warning"
    assert payload["data"]["unhashed_ratified"] == ["d-old"]
    assert payload["data"]["integrity_violations"] == []


def test_text_lock_full_lifecycle(tmp_path):
    root = _init(tmp_path)
    def inv(*a):
        if a[0] == "ratify":
            return _ratify(root, a[1])
        group = "knowledge" if a[0] in {"new", "check"} else "decision"
        extra = NEW[2:] if a[0] == "new" else []
        return CliRunner().invoke(
            main, ["--workspace", str(root), group, a[0], *extra, *a[1:]])

    # 1. author + ratify → clean
    inv("new", "d-pw", "--text", "Passwords never stored with MD5.")
    inv("ratify", "d-pw")
    assert inv("check").exit_code == 0

    # 2. tamper the claim (soften it) → check blocks
    p = root / "docs/knowledge/d-pw.md"
    p.write_text(p.read_text().replace(
        "never stored with MD5", "preferably not MD5"), encoding="utf-8")
    assert inv("check").exit_code == 2

    # 3. human re-ratifies → fresh hash → clean again
    inv("ratify", "d-pw")
    assert inv("check").exit_code == 0


def _ratify_tier1(root, did="d-pw"):
    _seed_clean_src(root)
    _w(root / f"docs/knowledge/{did}.md", f"---\nid: {did}\nstatus: proposed\n---\n{TIER1}")
    _ratify(root, did)


def test_check_blocks_when_code_violates_decision(tmp_path):
    root = _init(tmp_path)
    _ratify_tier1(root)
    (root / "src/bad.py").write_text("pw = md5(user.password)\n")   # violate
    r = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check"])
    assert r.exit_code == 2
    assert "CHECK-FAILED" in r.output and "d-pw" in r.output


def test_check_green_when_code_honors_decision(tmp_path):
    root = _init(tmp_path)
    _ratify_tier1(root)
    r = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check"])
    assert r.exit_code == 0


def test_check_json_has_failures_and_ratio(tmp_path):
    root = _init(tmp_path)
    _ratify_tier1(root)
    (root / "src/bad.py").write_text("pw = md5(user.password)\n")
    r = CliRunner().invoke(main, ["--workspace", str(root), "--json", "knowledge", "check"])
    payload = json.loads(r.output)
    assert payload["data"]["check_failures"][0]["id"] == "d-pw"
    assert payload["data"]["hard_context"] == {"hard": 1, "context": 0}
    assert payload["status"] == "fail"


def test_check_skips_executable_check_for_tampered_decision(tmp_path):
    root = _init(tmp_path)
    _seed_clean_src(root)
    _w(root / "docs/knowledge/d-pw.md", f"---\nid: d-pw\nstatus: proposed\n---\n{TIER1}")
    _ratify(root, "d-pw")
    # tamper the body so the stored hash no longer matches (integrity violation)
    p = root / "docs/knowledge/d-pw.md"
    p.write_text(p.read_text().replace("Passwords never stored with MD5.",
                                       "Passwords PREFERABLY not MD5."), encoding="utf-8")
    # also make the code violate the check, to prove the check is SKIPPED (not the block reason)
    (root / "src/bad.py").write_text("pw = md5(user.password)\n")
    r = CliRunner().invoke(main, ["--workspace", str(root), "--json", "knowledge", "check"])
    payload = json.loads(r.output)
    assert payload["data"]["integrity_violations"][0]["id"] == "d-pw"
    assert payload["data"]["check_failures"] == []          # check NOT run for tampered decision
    assert payload["data"]["hard_context"]["hard"] == 0     # violated not counted as hard
    assert r.exit_code == 2


def test_changed_nongit_falls_back_to_full(tmp_path):
    root = _init(tmp_path)
    _ratify_tier1(root)
    (root / "src/bad.py").write_text("pw = md5(user.password)\n")
    r = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check", "--changed"])
    assert r.exit_code == 2   # fallback-to-full caught it


def test_changed_runs_touched_anchor_and_skips_untouched(tmp_path):
    """Real git --changed: a per-file check anchored in a-file runs only when a-file
    moved; a violation committed (untouched vs HEAD) is skipped (the honest miss)."""
    import subprocess
    root = _init(tmp_path)
    (root / "src").mkdir()

    def mk(did, fname):
        body = (f"No BAD in {fname}.\n\n```check\n! grep -rIn BAD src/{fname}\n```\n\n"
                f"```counterexample path=src/{fname}\nBAD\n```\n")
        (root / f"src/{fname}").write_text(f"# @knowledge:{did}\nclean = True\n")
        _w(root / f"docs/knowledge/{did}.md", f"---\nid: {did}\nstatus: proposed\n---\n{body}")

    def sh(*a):
        return subprocess.run(["git", *a], cwd=root, capture_output=True, check=True)

    def inv(*a):
        if a[0] == "ratify":
            return _ratify(root, a[1])
        group = "knowledge" if a[0] in {"new", "check"} else "decision"
        extra = NEW[2:] if a[0] == "new" else []
        return CliRunner().invoke(
            main, ["--workspace", str(root), group, a[0], *extra, *a[1:]])

    mk("d-a", "a.py")
    mk("d-b", "b.py")
    sh("init")
    sh("config", "user.email", "t@t")
    sh("config", "user.name", "t")
    sh("add", "-A")
    sh("commit", "-m", "clean")
    inv("ratify", "d-a")
    inv("ratify", "d-b")
    (root / "src/b.py").write_text("# @knowledge:d-b\nBAD\n")
    sh("add", "src/b.py")
    sh("commit", "-m", "b")
    (root / "src/a.py").write_text("# @knowledge:d-a\nBAD\n")          # uncommitted -> in diff HEAD
    r = inv("check", "--changed")
    assert r.exit_code == 2 and "d-a" in r.output       # touched anchor's check ran + caught
    assert "d-b" not in r.output                         # committed (untouched vs HEAD) -> skipped
    assert "d-b" in inv("check").output                  # full run catches both


def test_check_ratio_zero_when_no_ratified(tmp_path):
    root = _init(tmp_path)
    # a proposed (not ratified) decision -> hard=0, context=0
    CliRunner().invoke(main, ["--workspace", str(root), *NEW, "d-x", "--text", "x"])
    r = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check"])
    assert "hard:context = 0:0" in r.output
    assert "% hard" not in r.output   # no percent suffix when total is zero


def _seed_tier2(root, *, baseline="none", changed=False):
    (root / ".harness").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "knowledge").mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir(parents=True, exist_ok=True)
    src = root / "src" / "x.py"
    src.write_text("v = 1  # @knowledge:d-t2\n", encoding="utf-8")
    anchors = None
    if baseline == "match":
        anchors = {"src/x.py": fingerprint_file(root, "src/x.py")}
    elif baseline == "stale":
        anchors = {"src/x.py": "sha256:" + "0" * 64}
    body = "Body.\n\n```review\ncrit\n```"
    d = Decision(id="d-t2", status="ratified", ratified_by="seed@x",
                 ratified_at="2026-06-20T00:00:00Z", body=body,
                 path=decisions_dir(root) / "d-t2.md", reconciled_anchors=anchors,
                 ratified_text_hash=compute_body_hash(body))
    write_decision(d)
    if changed:
        src.write_text("v = 2  # @knowledge:d-t2\n", encoding="utf-8")
    return root


def test_check_warns_on_suspect_tier2_exit0(tmp_path):
    root = _seed_tier2(tmp_path, baseline="match", changed=True)  # suspect
    result = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check"])
    assert result.exit_code == 0
    assert "REVIEW-NEEDED" in result.output and "d-t2" in result.output


def test_check_json_exposes_tier2(tmp_path):
    root = _seed_tier2(tmp_path, baseline="match", changed=True)
    result = CliRunner().invoke(main, ["--workspace", str(root), "--json", "knowledge", "check"])
    data = json.loads(result.output)["data"]
    assert data["suspect_tier2"] and data["suspect_tier2"][0]["id"] == "d-t2"
    assert "unreconciled_tier2" in data


def test_executable_check_full_lifecycle(tmp_path):
    root = _init(tmp_path)
    _seed_clean_src(root)
    def inv(*a):
        if a[0] == "ratify":
            return _ratify(root, a[1])
        group = "knowledge" if a[0] in {"new", "check"} else "decision"
        extra = NEW[2:] if a[0] == "new" else []
        return CliRunner().invoke(
            main, ["--workspace", str(root), group, a[0], *extra, *a[1:]])
    # 1. author a tier-1 decision (prose + check + counterexample) + ratify -> bite-test passes
    _w(root / "docs/knowledge/d-pw.md", f"---\nid: d-pw\nstatus: proposed\n---\n{TIER1}")
    assert inv("ratify", "d-pw").exit_code == 0
    assert inv("check").exit_code == 0                      # code honors it

    # 2. code starts violating the decision -> check blocks
    (root / "src/bad.py").write_text("pw = md5(user.password)\n")
    assert inv("check").exit_code == 2

    # 3. fix the code -> green again (no re-ratify needed; the claim never changed)
    (root / "src/bad.py").write_text("pw = bcrypt(user.password)\n")
    assert inv("check").exit_code == 0


def _check_gate_reconcile(root):
    return CliRunner().invoke(
        main, ["--workspace", str(root), "knowledge", "check", "--gate-reconcile"])


def test_gate_reconcile_blocks_suspect_tier2(tmp_path):
    root = _seed_tier2(tmp_path, baseline="match", changed=True)
    r = _check_gate_reconcile(root)
    assert r.exit_code == 2


def test_gate_reconcile_blocks_unreconciled_tier2(tmp_path):
    root = _seed_tier2(tmp_path, baseline="none")
    r = _check_gate_reconcile(root)
    assert r.exit_code == 2


def test_gate_reconcile_passes_clean_tree(tmp_path):
    root = _seed_tier2(tmp_path, baseline="match")
    r = _check_gate_reconcile(root)
    assert r.exit_code == 0


def test_default_check_still_exit0_on_same_suspect_tree(tmp_path):
    root = _seed_tier2(tmp_path, baseline="match", changed=True)
    r = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check"])
    assert r.exit_code == 0  # routing, not gate


# --- Task 6: decision reconcile ----------------------------------------------
def _seed_tier1(root, did="d-tier1"):
    (root / ".harness").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "knowledge").mkdir(parents=True, exist_ok=True)
    body = "Body.\n\n```check\ntrue\n```\n\n```counterexample path=cx.txt\nx\n```"
    d = Decision(id=did, status="ratified", ratified_by="s@x",
                 ratified_at="2026-06-20T00:00:00Z", body=body,
                 path=decisions_dir(root) / f"{did}.md",
                 ratified_text_hash=compute_body_hash(body))
    write_decision(d)
    return root


def _seed_tier3(root, did="d-ctx"):
    (root / ".harness").mkdir(parents=True, exist_ok=True)
    (root / "docs" / "knowledge").mkdir(parents=True, exist_ok=True)
    body = "Just prose, no block."
    d = Decision(id=did, status="ratified", ratified_by="s@x",
                 ratified_at="2026-06-20T00:00:00Z", body=body,
                 path=decisions_dir(root) / f"{did}.md",
                 ratified_text_hash=compute_body_hash(body))
    write_decision(d)
    return root


def test_reconcile_sets_baseline_and_clears_suspect(tmp_path):
    root = _seed_tier2(tmp_path, baseline="match", changed=True)  # suspect
    r = CliRunner().invoke(main, ["--workspace", str(root), "decision", "reconcile", "d-t2"])
    assert r.exit_code == 0
    chk = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check",
                                    "--gate-reconcile"])
    assert chk.exit_code == 0


def test_reconcile_first_time_on_unreconciled(tmp_path):
    root = _seed_tier2(tmp_path, baseline="none")
    r = CliRunner().invoke(main, ["--workspace", str(root), "decision", "reconcile", "d-t2",
                                  "--kind", "independent"])
    assert r.exit_code == 0
    d = parse_decision_file(root / "docs/knowledge/d-t2.md")
    assert d.reconciled_anchors and d.last_reconcile_kind == "independent"


def test_reconcile_rejects_non_tier2(tmp_path):
    root = _seed_tier1(tmp_path, "d-tier1")
    r = CliRunner().invoke(main, ["--workspace", str(root), "decision", "reconcile", "d-tier1"])
    assert r.exit_code == 2


def test_reconcile_rejects_tier3(tmp_path):
    root = _seed_tier3(tmp_path, "d-ctx")
    r = CliRunner().invoke(main, ["--workspace", str(root), "decision", "reconcile", "d-ctx"])
    assert r.exit_code == 2


def test_reconcile_clears_betray_stamps(tmp_path):
    root = _seed_tier2(tmp_path, baseline="match", changed=True)
    CliRunner().invoke(main, ["--workspace", str(root), "decision", "betray", "d-t2",
                              "--justification", "x"])
    CliRunner().invoke(main, ["--workspace", str(root), "decision", "reconcile", "d-t2"])
    d = parse_decision_file(root / "docs/knowledge/d-t2.md")
    assert d.last_betrayed_by is None


def test_reconcile_persists_justification_and_stamps(tmp_path):
    root = _seed_tier2(tmp_path, baseline="none")
    r = CliRunner().invoke(main, ["--workspace", str(root), "decision", "reconcile", "d-t2",
                                  "--justification", "criterion still holds"])
    assert r.exit_code == 0
    d = parse_decision_file(root / "docs/knowledge/d-t2.md")
    assert d.last_reconcile_justification == "criterion still holds"
    assert d.last_reconciled_by and d.last_reconciled_at  # stamps populated


def test_betray_stamps_fields_and_stays_suspect(tmp_path):
    root = _seed_tier2(tmp_path, baseline="match", changed=True)
    r = CliRunner().invoke(main, ["--workspace", str(root), "decision", "betray", "d-t2",
                                  "--justification", "no longer masks 500s"])
    assert r.exit_code == 0
    d = parse_decision_file(root / "docs/knowledge/d-t2.md")
    assert d.last_betray_justification == "no longer masks 500s"
    # baseline NOT advanced → still blocks the gate
    chk = CliRunner().invoke(main, ["--workspace", str(root), "knowledge", "check",
                                    "--gate-reconcile"])
    assert chk.exit_code == 2


def test_betray_requires_justification(tmp_path):
    root = _seed_tier2(tmp_path, baseline="match", changed=True)
    r = CliRunner().invoke(main, ["--workspace", str(root), "decision", "betray", "d-t2"])
    assert r.exit_code == 2  # click missing required option


def test_betray_rejects_non_tier2(tmp_path):
    root = _seed_tier1(tmp_path, "d-tier1")
    r = CliRunner().invoke(main, ["--workspace", str(root), "decision", "betray", "d-tier1",
                                  "--justification", "x"])
    assert r.exit_code == 2


# --- Task 9: lifecycle interactions ------------------------------------------
def test_ratify_does_not_auto_reconcile(tmp_path):
    # ratify must NOT stamp a baseline → a ratified tier-2 with a code anchor
    # stays UNRECONCILED, so the first re-review is still forced.
    root = tmp_path
    (root / ".harness").mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir(parents=True, exist_ok=True)
    (root / "src" / "x.py").write_text("v = 1  # @knowledge:d-t2\n", encoding="utf-8")
    CliRunner().invoke(main, ["--workspace", str(root), *NEW, "d-t2",
                              "--text", "Body.\n\n```review\ncrit\n```"])
    _ratify(root, "d-t2")
    from keepsail.core.decision_check import run_check
    res = run_check(root)
    assert "d-t2" in res.unreconciled_tier2  # ratify did NOT baseline it


def test_reconcile_idempotent_noop(tmp_path):
    # reconcile twice with no code change between → second is a clean no-op that
    # leaves the recorded fingerprints unchanged (no drift introduced).
    root = _seed_tier2(tmp_path, baseline="none")
    CliRunner().invoke(main, ["--workspace", str(root), "decision", "reconcile", "d-t2"])
    a = parse_decision_file(root / "docs/knowledge/d-t2.md").reconciled_anchors
    CliRunner().invoke(main, ["--workspace", str(root), "decision", "reconcile", "d-t2"])
    b = parse_decision_file(root / "docs/knowledge/d-t2.md").reconciled_anchors
    assert a == b  # same fingerprints, no drift introduced

