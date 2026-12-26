"""Behavioral tests of knowledge delivery from Git-resident records.

Records are written directly by these fixtures as an owner would after
`knowledge recognize` (recognition fields included); agents never recognize.
"""

from __future__ import annotations

import json
import subprocess
from copy import deepcopy
from hashlib import sha256
from pathlib import Path
from shutil import copytree

import pytest
import yaml
from click.testing import CliRunner

from keepsail.cli import main
from keepsail.core.knowledge import (
    POLICY_MINIMUM_READER,
    PROTOCOL,
    KnowledgeError,
    current_delivery,
    load_ledger,
    load_policy,
    policy_digest,
    validate_policy,
)
from keepsail.core.knowledge import check as _knowledge_check
from keepsail.core.knowledge import report as _knowledge_report
from keepsail.core.recognition import recognition_policy_digest
from keepsail.core.reducer import derive_state
from keepsail.store import changes
from tests.change_logs import log as change_log


def read_inputs(root: Path, change: str):
    """The Change's knowledge inputs, from one read of its log."""
    return changes.knowledge_inputs(root, change)


def report(root: Path, change: str, *, inputs=None, **kwargs) -> dict:
    """`core.knowledge.report` over the Change's current inputs (read now unless given)."""
    return _knowledge_report(root, change,
                             inputs=read_inputs(root, change) if inputs is None else inputs,
                             **kwargs)


def check(root: Path, change: str, **kwargs) -> dict:
    """`core.knowledge.check` over the Change's current inputs."""
    return _knowledge_check(root, change, inputs=read_inputs(root, change), **kwargs)


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True, encoding="utf-8").strip()


def policy() -> dict:
    result = {
        "version": "knowledge-recognition/v1",
        "enabled": True,
        "product_id": "test-product",
        "repository_id": "test-repo",
        "minimum_reader": POLICY_MINIMUM_READER,
        "owner_activation": {
            "id": "fixture-only",
            "source": "test",
            "by": "owner",
            "decision": "activate",
        },
        "human_issuers": ["owner"],
        "observation_issuers": ["test-observer"],
        "processes": [
            {
                "id": "test-process",
                "version": "1",
                "issuers": ["owner", "reviewer"],
                "kinds": ["recognition", "applicability", "disposition"],
            }
        ],
    }
    result["policy_digest"] = policy_digest(result)
    return result


def version(
    *,
    body: str = "持久化统一 PostgreSQL",
    previous: str | None = None,
    selector: dict | None = None,
    knowledge_id: str = "database-choice",
    authority: str = "constraint",
) -> dict:
    """A record as the owner recognizes it; `previous` is kept for callers only."""
    del previous
    return {
        "knowledge_id": knowledge_id,
        "body": body,
        "authority": authority,
        "applies_to": {"global": True} if selector is None else selector,
        "source": ["owner: Use PostgreSQL"],
    }


def write_record(root: Path, v: dict, *, status: str = "ratified",
                 change: str | None = "change-a") -> str:
    """Write a record as recognized by the owner; returns its version digest."""
    from keepsail.core.decisions import (
        Decision,
        authority_digest,
        compute_body_hash,
        decisions_dir,
        write_decision,
    )

    rid = v["knowledge_id"]
    d = Decision(id=rid, status=status, body=v["body"],  # type: ignore[arg-type]
                 authority=v["authority"], applies_to=v["applies_to"], source=v["source"],
                 path=decisions_dir(root) / f"{rid}.md")
    if status == "ratified":
        d.ratified_text_hash = compute_body_hash(d.body)
        d.ratified_by, d.ratified_at = "owner", "2026-12-01T00:00:00Z"
        d.recognition = {"decision": "ratify", "by": "owner", "process": "test-process",
                         "at": "2026-12-01T00:00:00Z", "fields_digest": authority_digest(d),
                         **({"change_id": change} if change else {}),
                         "human_authorization": {"by": "owner", "at": "2026-12-01T00:00:00Z",
                                                 "statement": "fixture"}}
    write_decision(d)
    return authority_digest(d).removeprefix("sha256:")


class Workspace:
    def __init__(self, root: Path, verification_config: dict | None = None, *,
                 clone_from: Path | None = None, change: str = "change-a"):
        self.root = root
        self.change = change
        self.runner = CliRunner()
        self.counter = 0
        if clone_from is not None:
            git(root.parent, "clone", "-q", str(clone_from), root.name)
            git(root, "config", "user.email", "test@example.com")
            git(root, "config", "user.name", "Test")
            self.review = yaml.safe_load(
                (root / ".harness/review-recognition.yaml").read_text(encoding="utf-8"))
        else:
            self._init_repository(verification_config)
        self._approve()

    def _init_repository(self, verification_config: dict | None) -> None:
        root = self.root
        (root / ".harness").mkdir()
        (root / ".harness/knowledge-recognition.yaml").write_text(
            yaml.safe_dump(policy()), encoding="utf-8"
        )
        review = {
            "version": "review-recognition/v1",
            "enabled": True,
            "process": {
                "id": "owner-review",
                "version": "1",
                "kinds": ["plan", "code"],
                "issuers": ["owner"],
                "evidence_forms": ["json"],
            },
        }
        review["process"]["policy_digest"] = recognition_policy_digest(review)
        self.review = review
        (root / ".harness/review-recognition.yaml").write_text(
            yaml.safe_dump(review), encoding="utf-8"
        )
        if verification_config is None:
            verification_config = {"layers": {"baseline": {"enabled": False},
                                               "framework_adapter": {"enabled": False},
                                               "user_checks": {"enabled": False}}}
        (root / ".harness/verification.yaml").write_text(
            yaml.safe_dump(verification_config), encoding="utf-8"
        )
        (root / "plan.md").write_text("# Persist with PostgreSQL\n", encoding="utf-8")
        (root / ".gitignore").write_text(
            ".harness/events.jsonl\n.harness/changes/\n.harness/state.yaml\n.harness/.*.lock\ninput*.json\n",
            encoding="utf-8",
        )
        git(root, "init", "-q", "-b", "main")
        git(root, "config", "user.email", "test@example.com")
        git(root, "config", "user.name", "Test")
        git(root, "add", ".")
        git(root, "commit", "-qm", "owner activation fixture")

    def _approve(self) -> None:
        root = self.root
        git(root, "switch", "-qc", f"candidate-{self.change}")
        self.cli("change", "start", self.change, "--framework", "plain")
        self.deliver(scope="[plan.md, src/db]")
        self.cli(
            "plan",
            "ready",
            self.change,
            "--plan",
            "plan.md",
            "--scope",
            "[plan.md, src/db]",
            "--commitment",
            "db=Use PostgreSQL",
        )
        state = derive_state(changes.read(root, self.change))[self.change]
        evidence = {
            "version": "review-evidence/v1",
            "evidence_id": f"plan-{self.change}",
            "kind": "plan",
            "subject_id": state.pending_revision["subject"]["subject_id"],
            "decision": "approve",
            "process": {"id": "owner-review", "version": "1"},
            "issuer": "owner",
            "original_evidence": {"decision": "approve"},
            "provenance": {"policy_digest": self.review["process"]["policy_digest"]},
        }
        p = self.write(evidence)
        self.cli("review", "import", self.change, "--evidence", str(p))
        self.deliver()
        self.cli("implementation", "start", self.change)

    def write(self, data: dict) -> Path:
        self.counter += 1
        p = self.root / f"input{self.counter}.json"
        p.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return p

    def cli(self, *args: str, code: int = 0) -> dict:
        result = self.runner.invoke(main, ["--workspace", str(self.root), "--json", *args])
        assert result.exit_code == code, (result.output, result.exception)
        return json.loads(result.stdout) if result.stdout.startswith("{") else {}

    def revision(self, change: str | None = None) -> str:
        from keepsail.core.knowledge import change_revision

        change = change or self.change
        ledger, _ = load_ledger(changes.read(self.root, change), load_policy(self.root))
        return change_revision(ledger, change)

    def operation(self, **payload) -> dict:
        self.counter += 1
        return {
            "schema_version": PROTOCOL,
            "operation_id": f"op-{self.counter}",
            "expected_revision": self.revision(),
            "change_id": self.change,
            **payload,
        }

    def submit(self, command: str, payload: dict, *, code: int = 0) -> dict:
        arg = "--evidence" if command == "import" else "--record"
        return self.cli("knowledge", command, arg, str(self.write(payload)), code=code)["data"]

    def deliver(self, *, scope: str | None = None, code: int = 0) -> dict:
        self.counter += 1
        return self.cli(
            "knowledge",
            "deliver",
            self.change,
            "--operation-id",
            f"delivery-{self.counter}",
            "--expected-revision",
            self.revision(),
            *(["--scope", scope] if scope is not None else []),
            code=code,
        ).get("data", {})

    def recognize(self, v: dict, *, decision: str = "ratify") -> str:
        """The owner's recognition for this Change, written as the record file it produces."""
        return write_record(self.root, v, status="ratified" if decision == "ratify" else "proposed",
                            change=self.change)

    def evidence(self, kind: str, subject: str, decision: str, **extra) -> dict:
        self.counter += 1
        return {
            "schema_version": "knowledge-evidence/v1",
            "evidence_id": f"e-{self.counter}",
            "kind": kind,
            "subject_id": subject,
            "decision": decision,
            "process": {"id": "test-process", "version": "1"},
            "issuer": "owner",
            "authorization_effect": "unchanged",
            "original_evidence": {"decision": decision},
            "provenance": {"policy_digest": policy()["policy_digest"]},
            **extra,
        }


def test_review_conclusion_is_stored_once_with_exact_preceding_reference(workspace):
    from keepsail.core.canonical_record import ApprovalError
    from keepsail.core.emit_validation import replay_authority
    from keepsail.core.events import parse_event_line
    from keepsail.core.review_evidence import resolve_review_reference

    log_text = change_log(workspace.root, workspace.change).read_text(encoding="utf-8")
    events = [parse_event_line(line) for line in log_text.splitlines()]
    imported = next(e for e in events if e.type == "review_evidence_imported")
    milestone = next(e for e in events if e.type == "plan_approved")
    evidence = imported.payload["evidence"]
    assert sum("evidence" in e.payload for e in events) == 1
    assert milestone.payload["review_reference_version"] == "review-reference/v2"
    assert "evidence" not in milestone.payload
    lines = log_text.splitlines()
    early = events.index(milestone), events.index(imported)
    assert replay_authority(lines, "change-a")[1] == []
    lines[early[0]], lines[early[1]] = lines[early[1]], lines[early[0]]
    assert replay_authority(lines, "change-a")[1]
    for mutation in ({"evidence_id": "missing"}, {"evidence_digest": "wrong"},
                     {"review_reference_version": "unknown"}, {"evidence": evidence}):
        with pytest.raises(ApprovalError):
            resolve_review_reference({**milestone.payload, **mutation}, [evidence],
                                     change_id="change-a", kind="plan", decision="approve",
                                     subject_id=evidence["subject_id"])
    with pytest.raises(ApprovalError, match="another outcome or subject"):
        resolve_review_reference(milestone.payload, [evidence], change_id="change-a",
                                 kind="plan", decision="approve", subject_id="plan:wrong")



@pytest.mark.parametrize("command", ["review", "assessment", "import", "record", "statement"])
def test_structured_cli_stdin_retains_native_facts_without_input_files(workspace, command):
    from keepsail.store.context import new_entry

    w = workspace
    if command == "review":
        w.cli("plan", "redeclare", "change-a", "--plan", "plan.md",
              "--commitment", "db=Use PostgreSQL")
        state = derive_state(changes.read(w.root, "change-a"))["change-a"]
        value = {**state.evidence_references[0], "evidence_id": "stdin-plan",
                 "subject_id": state.pending_revision["candidate_id"]}
        args = ["review", "import", "change-a", "--evidence", "-"]
    elif command == "assessment":
        value = {"affected_commitments": ["db"], "conclusion": "within_approval",
                 "reasons": ["Same approved persistence behavior"], "references": ["plan.md"]}
        args = ["implementation", "record", "change-a", "--assessment", "-"]
    elif command == "import":
        digest = w.recognize(version())
        value = w.operation(evidence=w.evidence(
            "applicability", f"database-choice@{digest}", "apply", target_change_id="change-a"))
        args = ["knowledge", "import", "--evidence", "-"]
    elif command == "record":
        digest = w.recognize(version())
        delivery = w.deliver()
        value = w.operation(record={"kind": "statement", "decision": "adopt",
                                    "reason": "Explicit fixture declaration",
                                    "version_digest": digest,
                                    "delivery_id": delivery["delivery_id"]})
        args = ["knowledge", "record", "--record", "-"]
    else:
        entry = new_entry(w.root, "change-a", "stdin-fixture", "startup", "keepsail")
        data = w.cli("change", "context", "change-a", "--entry", entry["entry_id"])["data"]
        value = {"schema_version": "entry-statement/v1", "entry_id": entry["entry_id"],
                 "manifest_id": data["manifest_id"], "actor": "fixture", "decision": "adopt",
                 "project_context": True, "reason": "Explicit fixture; not acquisition"}
        args = ["change", "context", "change-a", "--entry", entry["entry_id"], "--statement", "-"]
    before = set(w.root.glob("input*.json"))
    raw = json.dumps(value, ensure_ascii=False, indent=1).encode("utf-8") + b"\n"
    result = w.runner.invoke(main, ["--workspace", str(w.root), "--json", *args], input=raw)
    assert result.exit_code == 0, (result.output, result.exception)
    assert set(w.root.glob("input*.json")) == before
    if command in {"import", "record"}:
        ledger, _ = load_ledger(changes.read(w.root, w.change), load_policy(w.root))
        assert ledger["operations"][value["operation_id"]]["request"]["_input_digest"] == (
            sha256(raw).hexdigest()
        )


@pytest.mark.parametrize("command", ["review", "assessment", "import", "record", "statement"])
def test_stdin_duplicate_keys_fail_without_writing_native_events(workspace, command):
    from keepsail.store.context import new_entry

    w = workspace
    args = {
        "review": ["review", "import", "change-a", "--evidence", "-"],
        "assessment": ["implementation", "record", "change-a", "--assessment", "-"],
        "import": ["knowledge", "import", "--evidence", "-"],
        "record": ["knowledge", "record", "--record", "-"],
    }
    if command == "statement":
        entry = new_entry(w.root, "change-a", "stdin-fixture", "startup", "keepsail")
        w.cli("change", "context", "change-a", "--entry", entry["entry_id"])
        args[command] = ["change", "context", "change-a", "--entry", entry["entry_id"],
                         "--statement", "-"]
    path = change_log(w.root, w.change)
    before = path.read_bytes()
    result = w.runner.invoke(main, ["--workspace", str(w.root), "--json", *args[command]],
                             input=b'{"duplicate":1,"duplicate":2}')
    assert result.exit_code == 2, (result.output, result.exception)
    assert "duplicate JSON key" in result.output
    assert path.read_bytes() == before


@pytest.fixture(scope="module")
def _workspace_template(_knowledge_template) -> Workspace:
    return _knowledge_template


@pytest.fixture
def workspace(tmp_path: Path, _workspace_template: Workspace) -> Workspace:
    copytree(_workspace_template.root, tmp_path, dirs_exist_ok=True)
    result = deepcopy(_workspace_template)
    result.root = tmp_path
    return result


def test_candidate_record_has_no_authority(workspace: Workspace):
    w = workspace
    w.recognize(version(), decision="propose")
    assert report(w.root, "change-a")["constraints"] == []


def test_ratified_global_record_is_supplied_with_its_text_and_recognition(workspace):
    w = workspace
    digest = w.recognize(version())
    view = report(w.root, "change-a")
    assert [v["version_digest"] for v in view["constraints"]] == [digest]
    delivery = w.deliver()
    assert delivery["constraints"][0]["body"] == "持久化统一 PostgreSQL"
    assert delivery["constraints"][0]["recognition"]["by"] == "owner"
    inputs = read_inputs(w.root, "change-a")
    assert current_delivery(inputs.ledger, "change-a", report(w.root, "change-a",
                                                              inputs=inputs))


@pytest.mark.parametrize(("selector", "match"), [
    ({"paths": ["src/db"]}, "matched"),
    ({"paths": ["src/db2"]}, "non_matching"),
    ({"paths": ["src"]}, "matched"),
])
def test_explicit_matching_is_segment_aware(workspace: Workspace, selector: dict, match: str):
    w = workspace
    w.recognize(version(selector=selector))
    assert report(w.root, "change-a")["evaluated"][0]["match"] == match


def test_guidance_is_supplied_but_is_not_a_constraint(workspace):
    w = workspace
    w.recognize(version(knowledge_id="style", authority="guidance"))
    view = report(w.root, "change-a")
    assert view["constraints"] == [] and [v["knowledge_id"] for v in view["guidance"]] == ["style"]


def test_basis_binds_the_applicable_result_not_unrelated_paths(workspace):
    """#147: touching an unrelated path does not make a delivery stale."""
    w = workspace
    w.recognize(version(selector={"paths": ["src/db"]}))
    base = report(w.root, "change-a")["basis_digest"]
    assert report(w.root, "change-a", extra_paths=["docs/unrelated.md"])["basis_digest"] == base
    w.recognize(version(knowledge_id="docs-rule", selector={"paths": ["docs"]}))
    assert report(w.root, "change-a", extra_paths=["docs/unrelated.md"])["basis_digest"] != base


def test_a_new_record_version_makes_the_delivery_stale(workspace):
    w = workspace
    w.recognize(version())
    w.deliver()
    check(w.root, "change-a")
    w.recognize(version(body="PostgreSQL 17+"))
    with pytest.raises(KnowledgeError, match="exact retained delivery"):
        check(w.root, "change-a")
    w.deliver()
    check(w.root, "change-a")


def _challenge(w: Workspace, digest: str, delivery: str, **deps) -> str:
    op = w.operation(record={"kind": "challenge", "decision": "challenge",
                             "reason": "PostgreSQL is wrong here", "version_digest": digest,
                             "delivery_id": delivery, **deps})
    w.submit("record", op)
    return op["operation_id"]


def test_challenge_blocks_dependent_work_until_uphold(workspace):
    w = workspace
    digest = w.recognize(version())
    delivery = w.deliver()["delivery_id"]
    cid = _challenge(w, digest, delivery, dependent_paths=["src/db"])
    with pytest.raises(KnowledgeError, match="unresolved challenge"):
        check(w.root, "change-a")
    check(w.root, "change-a", paths=["docs"])  # independent work continues
    with pytest.raises(KnowledgeError, match="unresolved dependent challenge"):
        check(w.root, "change-a", paths=["src/db/schema.sql"])
    w.submit("import", w.operation(evidence=w.evidence("disposition", cid, "uphold")))
    w.deliver()
    check(w.root, "change-a")
    assert report(w.root, "change-a")["constraints"]  # the constraint still applies


def test_challenge_on_paths_this_change_does_not_touch_does_not_block_it(workspace):
    w = workspace
    digest = w.recognize(version())
    cid = _challenge(w, digest, w.deliver()["delivery_id"], dependent_paths=["docs/other"])
    view = report(w.root, "change-a")
    assert view["unresolved_challenges"] == [cid]
    assert not any(b.startswith("unresolved challenge") for b in view["blocking_reasons"])


def test_challenge_lapses_when_the_version_is_replaced(workspace):
    w = workspace
    digest = w.recognize(version())
    cid = _challenge(w, digest, w.deliver()["delivery_id"], dependency="global")
    assert report(w.root, "change-a")["unresolved_challenges"] == [cid]
    w.recognize(version(body="Replaced"))
    assert report(w.root, "change-a")["unresolved_challenges"] == []


def test_exemption_needs_owner_authorization(workspace):
    w = workspace
    digest = w.recognize(version())
    subject = f"database-choice@{digest}"
    plain = w.evidence("applicability", subject, "not_applicable", target_change_id="change-a")
    w.submit("import", w.operation(evidence=plain), code=2)
    authorized = w.evidence("applicability", subject, "not_applicable",
                            target_change_id="change-a",
                            authorization_effect="requires-human-authorization",
                            human_authorization={"by": "owner", "statement": "exempt"})
    w.submit("import", w.operation(evidence=authorized))
    view = report(w.root, "change-a")
    assert view["constraints"] == [] and view["exemptions"][0]["subject"] == subject


def test_operation_replay_and_conflicts(workspace):
    w = workspace
    digest = w.recognize(version())
    delivery = w.deliver()
    op = w.operation(record={"kind": "statement", "decision": "adopt", "reason": "ok",
                             "version_digest": digest, "delivery_id": delivery["delivery_id"]})
    first = w.submit("record", op)
    assert w.submit("record", op)["record_id"] == first["record_id"]
    w.submit("record", {**op, "operation_id": "stale", "expected_revision": "0" * 64}, code=5)
    w.submit("record", {**op, "record": {**op["record"], "reason": "changed"}}, code=5)


def test_historical_knowledge_events_are_kept_ignored_and_never_written(workspace):
    from keepsail.core.clock import utc_now_iso
    from keepsail.core.emit_validation import EmitPreconditionError
    from keepsail.core.events import Actor, Event
    from keepsail.core.ulid import new_event_id

    w = workspace
    path = change_log(w.root, w.change)
    old = {"event_id": new_event_id(), "type": "knowledge_checkpointed", "change_id": "old",
           "timestamp": utc_now_iso(), "actor": {"type": "agent", "identifier": "x"},
           "framework": "plain", "payload": {"anything": "historical"}}
    with path.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(old) + "\n")
    report(w.root, "change-a")  # the retired event is not read
    event = Event(event_id=new_event_id(), type="knowledge_delivered", change_id="change-a",
                  timestamp=utc_now_iso(), actor=Actor("agent", "x"), framework="plain",
                  payload={"request": {}})
    with pytest.raises(EmitPreconditionError, match="retired"):
        changes.emit(w.root, event)


def test_malformed_records_fail_closed(workspace):
    w = workspace
    (w.root / "docs/knowledge").mkdir(parents=True, exist_ok=True)
    (w.root / "docs/knowledge/broken.md").write_text(
        "---\nid: broken\nstatus: ratified\nauthority: law\n---\nx\n",
                                                      encoding="utf-8")
    with pytest.raises(KnowledgeError, match="malformed"):
        report(w.root, "change-a")


def test_unknown_policy_requirements_cannot_be_silently_ignored():
    raw = policy()
    raw["unknown_requirement"] = True
    with pytest.raises(KnowledgeError):
        validate_policy(raw)


def test_fresh_clone_receives_the_trusted_base_constraint_without_seeding(tmp_path, workspace):
    """Scenario 1/2: knowledge reaches a new checkout through Git alone."""
    w = workspace
    digest = w.recognize(version())
    git(w.root, "switch", "-q", "main")
    git(w.root, "add", "docs/knowledge")
    git(w.root, "commit", "-qm", "recognize database-choice")
    other = Workspace(tmp_path / "clone", clone_from=w.root, change="change-b")
    view = report(other.root, "change-b")
    assert [v["version_digest"] for v in view["constraints"]] == [digest]
    assert report(w.root, "change-a")["constraints"] == view["constraints"]


# --- Recognition through the CLI (the owner's act, exercised in a temporary repository) ---

def _recognition_evidence(w: Workspace, ids: list[str], decision: str, **extra) -> Path:
    from keepsail.core.knowledge import policy_digest as _pd  # noqa: F401

    return w.write({
        "schema_version": "knowledge-evidence/v1", "evidence_id": f"rec-{w.counter}",
        "kind": "recognition", "subject_id": "knowledge-records:" + ",".join(sorted(ids)),
        "decision": decision, "process": {"id": "test-process", "version": "1"},
        "issuer": "owner", "authorization_effect": "unchanged",
        "original_evidence": {"decision": decision},
        "provenance": {"policy_digest": policy()["policy_digest"]}, **extra})


def _recognize_cli(w: Workspace, *args: str, code: int = 0) -> dict:
    return w.cli("knowledge", "recognize", *args, "--by", "owner", "--process", "test-process",
                 "--change", "change-a", code=code)


def test_recognize_without_a_terminal_or_conclusion_refuses(workspace):
    w = workspace
    w.recognize(version(), decision="propose")
    _recognize_cli(w, "database-choice", "--decision", "ratify", code=2)
    assert report(w.root, "change-a")["constraints"] == []


def test_recognize_rejects_an_empty_or_mismatched_conclusion(workspace):
    w = workspace
    w.recognize(version(), decision="propose")
    _recognize_cli(w, "database-choice", "--decision", "ratify",
                   "--evidence", str(w.write({})), code=2)
    wrong = _recognition_evidence(w, ["other-record"], "ratify")
    _recognize_cli(w, "database-choice", "--decision", "ratify", "--evidence", str(wrong),
                   code=2)
    assert report(w.root, "change-a")["constraints"] == []


def test_recognized_conclusion_makes_the_record_effective_for_its_change(workspace):
    from keepsail.core.decisions import parse_decision_file

    w = workspace
    w.recognize(version(), decision="propose")
    evidence = _recognition_evidence(w, ["database-choice"], "ratify")
    _recognize_cli(w, "database-choice", "--decision", "ratify", "--evidence", str(evidence))
    record = parse_decision_file(w.root / "docs/knowledge/database-choice.md")
    assert record.status == "ratified" and record.recognition["change_id"] == "change-a"
    assert [v["knowledge_id"] for v in report(w.root, "change-a")["constraints"]] == [
        "database-choice"]


def test_reject_retires_a_candidate_and_the_record_stays_readable(workspace):
    from keepsail.core.decisions import parse_decision_file

    w = workspace
    w.recognize(version(), decision="propose")
    evidence = _recognition_evidence(w, ["database-choice"], "reject")
    _recognize_cli(w, "database-choice", "--decision", "reject", "--evidence", str(evidence))
    record = parse_decision_file(w.root / "docs/knowledge/database-choice.md")
    assert record.status == "retired" and record.recognition["decision"] == "reject"
    report(w.root, "change-a")  # still parses


def test_supersede_recognizes_both_records_so_the_gate_accepts_them(workspace):
    from keepsail.core.knowledge_records import (
        recognition_problems,
        records_at_commit,
        records_in_workspace,
    )

    w = workspace
    write_record(w.root, version(), change=None)
    write_record(w.root, version(knowledge_id="db-v2", body="PostgreSQL 17+"), change=None)
    git(w.root, "add", "docs/knowledge")
    git(w.root, "commit", "-qm", "two ratified records")
    base = records_at_commit(w.root, git(w.root, "rev-parse", "HEAD"))
    authorized = _recognition_evidence(
        w, ["database-choice"], "supersede",
        authorization_effect="requires-human-authorization",
        human_authorization={"by": "owner", "statement": "replace with v2"})
    _recognize_cli(w, "database-choice", "--decision", "supersede", "--superseded-by", "db-v2",
                   "--evidence", str(authorized))
    head = records_in_workspace(w.root)
    assert head.records["db-v2"].supersedes == "database-choice"
    assert recognition_problems(base, head, policy(), change="change-a") == []


def test_supersede_of_a_constraint_needs_human_authorization(workspace):
    w = workspace
    write_record(w.root, version(), change=None)
    write_record(w.root, version(knowledge_id="db-v2", body="PostgreSQL 17+"), change=None)
    git(w.root, "add", "docs/knowledge")
    git(w.root, "commit", "-qm", "two ratified records")
    git(w.root, "branch", "-f", "main", "HEAD")
    plain = _recognition_evidence(w, ["database-choice"], "supersede")
    _recognize_cli(w, "database-choice", "--decision", "supersede", "--superseded-by", "db-v2",
                   "--evidence", str(plain), code=2)


def test_a_record_recognized_in_another_change_waits_until_it_merges(workspace):
    from keepsail.core.knowledge_records import (
        recognition_problems,
        records_at_commit,
        records_in_workspace,
    )

    w = workspace
    write_record(w.root, version(), change="change-b")  # recognized in an unmerged Change
    assert report(w.root, "change-a")["constraints"] == []
    base = records_at_commit(w.root, git(w.root, "rev-parse", "main"))
    problems = recognition_problems(base, records_in_workspace(w.root), policy(), change="change-a")
    assert any("recognized for another Change" in p for p in problems)


def test_independence_check_treats_a_parent_path_as_dependent(workspace):
    w = workspace
    digest = w.recognize(version())
    _challenge(w, digest, w.deliver()["delivery_id"], dependent_paths=["src/db"])
    with pytest.raises(KnowledgeError, match="unresolved dependent challenge"):
        check(w.root, "change-a", paths=["src"])


def test_a_source_only_edit_keeps_the_delivery_current(workspace: Workspace):
    """#168: source is not part of a supplied version's identity; the text is."""
    from keepsail.core.knowledge import stale_detail

    w = workspace
    w.recognize(version())
    w.deliver()
    w.recognize({**version(), "source": ["owner: Use PostgreSQL", "later note"]})
    inputs = read_inputs(w.root, "change-a")
    assert current_delivery(inputs.ledger, "change-a", report(w.root, "change-a", inputs=inputs))
    w.recognize(version(body="持久化统一 PostgreSQL 16"))
    inputs = read_inputs(w.root, "change-a")
    view = report(w.root, "change-a", inputs=inputs)
    assert current_delivery(inputs.ledger, "change-a", view) is None
    assert "changed: database-choice" in stale_detail(inputs.ledger, "change-a", view)


def test_the_writer_uses_the_same_delivery_comparison(workspace: Workspace):
    """#168 at the writer: a delivery computed before a source-only edit is still written;
    one computed before a text edit is refused."""
    from keepsail.cli.knowledge import _submit
    from keepsail.core.knowledge import SUPPLY_EVENT

    w = workspace
    w.recognize(version())

    def request(op: str) -> dict:
        view = report(w.root, "change-a")
        return {"schema_version": PROTOCOL, "operation_id": op,
                "expected_revision": w.revision(), "change_id": "change-a",
                "delivery": {k: view[k] for k in ("change_id", "constraints", "guidance",
                                                  "basis_digest", "evaluated", "context",
                                                  "exemptions")}}

    before_source_edit = request("writer-source")
    w.recognize({**version(), "source": ["owner: Use PostgreSQL", "later note"]})
    _submit(w.root, SUPPLY_EVENT, before_source_edit)
    before_text_edit = request("writer-text")
    w.recognize(version(body="持久化统一 PostgreSQL 16"))
    with pytest.raises(KnowledgeError, match="does not equal the current applicable set"):
        _submit(w.root, SUPPLY_EVENT, before_text_edit)
