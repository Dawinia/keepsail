"""Knowledge delivery from Git-resident records; each Change keeps only its own trace.

Long-lived knowledge lives in the records directory (see core/decisions.py and
core/knowledge_records.py); a record binds later work once it is ratified. The
local event log keeps each Change's own knowledge process: what was supplied,
statements, challenges, observations and conclusions. Nothing here replays
another Change's history or a past checkpoint.
"""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from functools import lru_cache
from hashlib import sha256
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from keepsail.core.approval import plan_review_standing
from keepsail.core.canonical_record import ApprovalError, digest_record, load_json_input
from keepsail.core.change_log import ChangeLog
from keepsail.core.effective_events import effective_event_lines
from keepsail.core.events import KNOWLEDGE_EVENT_TYPES, Event, _event_from_object
from keepsail.core.git_subject import resolve_contract_base
from keepsail.core.paths import knowledge_recognition_path
from keepsail.core.reconcile import RECONCILE_KIND, validate_reconcile_note
from keepsail.core.scope_match import GitScopeError, covered_by_scope, file_text_at_commit

PROTOCOL = "knowledge-trace-op/v1"
# The policy file format is unchanged; this is the value it carries.
POLICY_MINIMUM_READER = "knowledge-operation/v1"
VIEW_SCHEMA = "knowledge-context/v2"
CONTEXT_OBSERVATION_SCHEMA = "context-acquisition/v2"
ACQUISITION_OBSERVATION_SCHEMA = "acquisition-observation/v2"
CODEX_RETURN_TRANSPORT = "powershell-exit/v1"
CLAUDE_RETURN_TRANSPORT = "claude-bash-output/v1"
SUPPLY_EVENT = "knowledge_supplied"
NOTE_EVENT = "knowledge_noted"
CONCLUSION_EVENT = "knowledge_concluded"
POLICY_PATH = ".harness/knowledge-recognition.yaml"
EVENT_TYPES = KNOWLEDGE_EVENT_TYPES
PREREQUISITES = frozenset(
    {
        "plan_ready",
        "implementation_started",
        "implementation_complete",
        "code_review_passed",
        "merged",
    }
)
# Capture notes (knowledge close-out and signals): not tied to a delivery.
CANDIDATE_KIND = "candidate"
DOUBT_KIND = "doubt"
CLOSE_SIGNALS_KIND = "close-signals"
CLOSE_OUT_KIND = "close-out"
CAPTURE_KINDS = frozenset({CANDIDATE_KIND, DOUBT_KIND, CLOSE_SIGNALS_KIND, CLOSE_OUT_KIND})
NOTE_KINDS = frozenset({"statement", "challenge", "acquisition", "context-acquisition", "emitted",
                        "reconcile"}) | CAPTURE_KINDS


class KnowledgeError(ApprovalError):
    """Invalid knowledge evidence or an unmet obligation."""

    def __init__(self, message: str, *, code: str = "knowledge_invalid", exit_code: int = 2):
        super().__init__(message)
        self.code = code
        self.exit_code = exit_code
        self.data: dict[str, Any] = {}


def _need(condition: object, message: str) -> None:
    if not condition:
        raise KnowledgeError(message)


def _text(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _strings(value: object) -> bool:
    return isinstance(value, list) and bool(value) and all(_text(v) for v in value)


def _path(value: str) -> str:
    p = PurePosixPath(value)
    _need(
        value
        and "\\" not in value
        and not p.is_absolute()
        and ".." not in p.parts
        and ":" not in value
        and not any(c in value for c in "*?[]")
        and str(p) not in {".", ""},
        "paths must be relative segment prefixes, not globs",
    )
    return str(p).rstrip("/")


def read_record(root: Path, raw: str) -> dict[str, Any]:
    """Retain explicit stdin or workspace input, hashing the exact bytes read."""
    if raw == "-":
        return load_json_input(raw, input_digest=True)
    path = (root / raw).resolve()
    _need(path.is_relative_to(root.resolve()), "record path escapes workspace")
    return load_json_input(path, input_digest=True)


def policy_digest(policy: dict[str, Any]) -> str:
    return digest_record({k: v for k, v in policy.items() if k != "policy_digest"})


def validate_policy(raw: object) -> dict[str, Any]:
    _need(isinstance(raw, dict), "knowledge policy must be a mapping")
    assert isinstance(raw, dict)
    _need(
        set(raw)
        <= {
            "version",
            "enabled",
            "product_id",
            "repository_id",
            "minimum_reader",
            "owner_activation",
            "human_issuers",
            "observation_issuers",
            "processes",
            "policy_digest",
        },
        "unsupported knowledge policy requirement",
    )
    _need(
        raw.get("version") == "knowledge-recognition/v1" and raw.get("enabled") is True,
        "knowledge policy must explicitly enable protocol v1",
    )
    for key in ("product_id", "repository_id"):
        _need(_text(raw.get(key)), f"knowledge policy needs {key}")
    _need(raw.get("minimum_reader") == POLICY_MINIMUM_READER,
          "unsupported minimum knowledge reader")
    owner = raw.get("owner_activation")
    _need(
        isinstance(owner, dict)
        and owner.get("decision") == "activate"
        and all(_text(owner.get(k)) for k in ("id", "source", "by")),
        "knowledge activation requires retained owner authorization",
    )
    _need(_strings(raw.get("human_issuers")), "knowledge policy needs human issuers")
    processes = raw.get("processes")
    _need(isinstance(processes, list) and processes, "knowledge policy needs recognized processes")
    assert isinstance(processes, list)
    for process in processes:
        _need(
            isinstance(process, dict)
            and all(_text(process.get(k)) for k in ("id", "version"))
            and _strings(process.get("issuers"))
            and _strings(process.get("kinds")),
            "invalid recognized knowledge process",
        )
        _need(
            set(process["kinds"]) <= {"recognition", "applicability", "disposition"},
            "unsupported knowledge process kind",
        )
    _need(raw.get("policy_digest") == policy_digest(raw), "knowledge policy digest mismatch")
    return dict(raw)


@lru_cache(maxsize=128)
def _policy_at_commit(root: Path, commit: str) -> dict[str, Any] | None:
    """Only immutable Git objects are cached; mutable policy files are always reread."""
    from keepsail.core.scope_match import tracked_files_at_commit

    if POLICY_PATH not in tracked_files_at_commit(root, commit):
        return None
    return _configured_policy(yaml.safe_load(file_text_at_commit(root, commit, POLICY_PATH)))


def _configured_policy(raw: object) -> dict[str, Any]:
    try:
        return validate_policy(raw)
    except KnowledgeError as exc:
        raise KnowledgeError(str(exc), code="knowledge_config_invalid", exit_code=3) from exc


def policy_configuration(
    root: Path, *, ref: str | None = None, candidate_ref: str | None = None
) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    """Resolve effective authority separately from a validated delivery candidate.

    Explicit Git inputs never read the mutable worktree. A first candidate may
    be delivered normally, but only the trusted base can enable the protocol.
    """
    try:
        from keepsail.core.scope_match import resolve_commit

        current = None
        if candidate_ref is not None:
            current = _policy_at_commit(root.resolve(), resolve_commit(root, candidate_ref))
        elif ref is None:
            try:
                text = knowledge_recognition_path(root).read_text(encoding="utf-8")
            except FileNotFoundError:
                pass
            else:
                current = _configured_policy(yaml.safe_load(text))
        if (
            ref is None
            and candidate_ref is None
            and current is None
            and not any((p / ".git").exists() for p in (root, *root.parents))
        ):
            return None, None
        base = resolve_commit(root, ref) if ref else resolve_contract_base(root)
        trusted = _policy_at_commit(root.resolve(), base)
        if trusted is None:
            return None, deepcopy(current)
        if ref is None or candidate_ref is not None:
            if current is None:
                raise KnowledgeError("activated knowledge policy is missing", exit_code=3)
            _need(current == trusted, "candidate cannot replace the trusted knowledge policy")
        return deepcopy(trusted), None
    except KnowledgeError:
        raise
    except (GitScopeError, ApprovalError) as exc:
        raise KnowledgeError(str(exc), exit_code=4) from exc
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise KnowledgeError(f"knowledge configuration unreadable: {exc}", exit_code=3) from exc


def load_policy(root: Path, *, ref: str | None = None) -> dict[str, Any] | None:
    """Load trusted authority; a validated first candidate has none."""
    return policy_configuration(root, ref=ref)[0]


def _unique_pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        _need(key not in result, f"duplicate key: {key}")
        result[key] = value
    return result


# --- Records as supplied versions ---------------------------------------------------

def record_version(record: Any) -> dict[str, Any]:
    """The exact version of a ratified record that a delivery supplies."""
    from keepsail.core.decisions import authority_digest

    return {"knowledge_id": record.id,
            "version_digest": authority_digest(record).removeprefix("sha256:"),
            "authority": record.authority, "applies_to": deepcopy(record.applies_to),
            "body": record.body, "source": deepcopy(record.source),
            "recognition": deepcopy(record.recognition)}


def current_versions(root: Path, change: str) -> list[dict[str, Any]]:
    """The record versions in effect for ``change``: the trusted base's records, plus
    the records this Change itself recognized in the working tree."""
    from keepsail.core.knowledge_records import (
        effective_records,
        records_at_commit,
        records_in_workspace,
    )

    found = records_in_workspace(root)
    if found.errors:
        raise KnowledgeError("knowledge records are malformed: " + "; ".join(found.errors),
                             code="knowledge_corrupt")
    try:
        base = records_at_commit(root, resolve_contract_base(root))
    except (GitScopeError, ApprovalError, ValueError) as exc:
        raise KnowledgeError(f"trusted base records unavailable: {exc}", exit_code=4) from exc
    if base.errors:
        raise KnowledgeError("trusted base knowledge records are malformed: "
                             + "; ".join(base.errors), code="knowledge_corrupt")
    return [record_version(r) for r in effective_records(base, found, change)]


def _matches(applies_to: dict[str, Any], paths: list[str]) -> str:
    if applies_to.get("global") is True:
        return "matched"
    if not paths:
        return "unknown"
    prefixes = list(applies_to.get("paths", []))
    return "matched" if any(covered_by_scope(p, prefixes) or p in prefixes
                            or any(p.startswith(x + "/") for x in prefixes)
                            for p in paths) else "non_matching"


# --- Evidence and observations (unchanged rules) -----------------------------------

def _evidence(raw: object, policy: dict[str, Any]) -> dict[str, Any]:
    _need(isinstance(raw, dict), "knowledge conclusion must be an object")
    assert isinstance(raw, dict)
    for key in ("evidence_id", "kind", "subject_id", "decision", "issuer"):
        _need(_text(raw.get(key)), f"conclusion needs {key}")
    _need(raw.get("schema_version") == "knowledge-evidence/v1", "unsupported knowledge evidence")
    _need(
        raw.get("original_evidence") and isinstance(raw.get("provenance"), dict),
        "conclusion needs original evidence and provenance",
    )
    _need(
        raw["provenance"].get("policy_digest") == policy["policy_digest"],
        "conclusion names another recognition policy",
    )
    _need(
        raw.get("authorization_effect") in {"unchanged", "requires-human-authorization"},
        "conclusion must explicitly classify its authorization effect",
    )
    recognized = any(
        raw.get("process") == {"id": p["id"], "version": p["version"]}
        and raw["kind"] in p["kinds"]
        and raw["issuer"] in p["issuers"]
        for p in policy["processes"]
    )
    _need(recognized, "conclusion is not from a recognized process")
    if raw["authorization_effect"] == "requires-human-authorization":
        _need(
            raw["issuer"] in policy["human_issuers"] and raw.get("human_authorization"),
            "authority/risk changes require owner evidence",
        )
    return deepcopy(raw)



def validate_context_observation(
    record: dict[str, Any], policy: dict[str, Any], change: str, delivery: dict[str, Any],
) -> None:
    """Validate a recognized observer's compact conclusion, not understanding/compliance."""
    required = {
        "schema_version", "kind", "observation_id", "producer", "observer_version",
        "product_id", "repository_id", "change_id", "delivery_id", "session_id", "entry_id",
        "manifest_id", "authority_digest", "context_digest", "harness", "return_transport",
        "pages", "versions", "status", "limits",
    }
    _need(set(record) == required, "context observation has missing or unknown fields")
    _need(record["schema_version"] == CONTEXT_OBSERVATION_SCHEMA
          and record["kind"] == "context-acquisition", "unknown context observation version")
    _need(record["producer"] in policy["observation_issuers"]
          and record["observer_version"] == "native-cli-observer/v2",
          "context observation requires a recognized observer interpretation")
    _need(record["product_id"] == policy["product_id"]
          and record["repository_id"] == policy["repository_id"]
          and record["change_id"] == change and delivery["change_id"] == change,
          "context observation belongs to another product/repository/Change")
    for key in ("session_id", "entry_id", "delivery_id"):
        _need(_text(record[key]), f"context observation needs {key}")
    for key in ("manifest_id", "authority_digest", "context_digest"):
        _need(isinstance(record[key], str) and len(record[key]) == 64
              and all(c in "0123456789abcdef" for c in record[key]),
              f"context observation needs an exact {key}")
    _need(record["observation_id"] == "context-observation-" + digest_record(
        [record["entry_id"], record["manifest_id"]]), "context observation identity mismatch")
    _need(record["return_transport"] == {
        "codex": CODEX_RETURN_TRANSPORT, "claude-code": CLAUDE_RETURN_TRANSPORT,
    }.get(record["harness"]), "unsupported observation transport")
    _need(record["status"] == "complete" and record["limits"] == [
        "local-observer-trust", "not-understanding-or-compliance",
    ], "context observation must retain its completion and guarantee boundaries")
    pages = record["pages"]
    _need(isinstance(pages, list) and bool(pages), "context observation needs complete pages")
    tools = set()
    for number, page in enumerate(pages, 1):
        _need(isinstance(page, dict) and set(page) == {
            "page", "total_pages", "content_digest", "tool_use_id", "root_turn_id",
        }, "invalid context page observation")
        _need(type(page["page"]) is int and page["page"] == number
              and type(page["total_pages"]) is int and page["total_pages"] == len(pages)
              and _text(page["tool_use_id"]) and page["tool_use_id"] not in tools,
              "incomplete or ambiguous observed page set")
        digest = page["content_digest"]
        _need(isinstance(digest, str) and len(digest) == 64
              and all(c in "0123456789abcdef" for c in digest), "invalid observed page digest")
        _need(_text(page["root_turn_id"]) if record["harness"] == "codex"
              else page["root_turn_id"] is None, "observed root relationship missing")
        tools.add(page["tool_use_id"])
    expected = [{"version_digest": v["version_digest"],
                 "returned_content_digest": sha256(v["body"].encode("utf-8")).hexdigest()}
                for v in sorted(delivery["constraints"] + delivery["guidance"],
                                key=lambda v: v["version_digest"])]
    _need(record["versions"] == expected, "observed versions differ from exact delivery")



# --- Each Change's own knowledge trace ------------------------------------------------

def _empty() -> dict[str, Any]:
    return {
        "deliveries": {},
        "statements": [],
        "reconciles": [],
        "observations": [],
        "context_observations": {},
        "challenges": {},
        "applicability": {},
        "upholds": {},
        "evidence": {},
        "operations": {},
        "events": [],
        "by_change": {},
        # Capture notes, and the order of every operation and conclusion: a close-out
        # covers the facts before it, and a recognition closes only earlier facts.
        "candidates": [],
        "doubts": {},
        "closures": [],
        "closeouts": [],
        "positions": {},
    }


def change_revision(ledger: dict[str, Any], change: str) -> str:
    """The concurrency token of one Change's knowledge trace (its operations, in order)."""
    return digest_record(ledger["by_change"].get(change, []))


def _operation(request: dict[str, Any]) -> str:
    op = request.get("operation_id")
    _need(_text(op), "operation needs operation_id")
    assert isinstance(op, str)
    return op


def _apply(ledger: dict[str, Any], event_type: str, request: dict[str, Any],
           policy: dict[str, Any]) -> dict[str, Any]:
    _need(request.get("schema_version") == PROTOCOL, "unsupported knowledge operation version")
    _need(_text(request.get("change_id")), "knowledge operation needs change_id")
    op = _operation(request)
    _need(op not in ledger["operations"], "duplicate operation event")
    change = request["change_id"]
    if event_type == SUPPLY_EVENT:
        delivery = request.get("delivery")
        _need(isinstance(delivery, dict) and _text(delivery.get("basis_digest"))
              and delivery.get("change_id") == change, "delivery needs an exact basis")
        assert isinstance(delivery, dict)
        for key in ("constraints", "guidance"):
            _need(isinstance(delivery.get(key), list), f"delivery needs {key}")
        ledger["deliveries"][op] = deepcopy(delivery)
        result = {"delivery_id": op, "supply_status": "prepared", **deepcopy(delivery)}
    elif event_type == NOTE_EVENT:
        record = request.get("record")
        _need(isinstance(record, dict) and record.get("kind") in NOTE_KINDS,
              "knowledge note needs a supported kind")
        assert isinstance(record, dict)
        kind = record["kind"]
        if kind == RECONCILE_KIND:
            try:
                validate_reconcile_note(record)
            except ValueError as exc:
                raise KnowledgeError(str(exc)) from exc
            # Not tied to a delivery: a tier-2 record needs re-review when its anchored
            # code changes, whether or not it is in this Change's applicable set.
            ledger["reconciles"].append({**record, "change_id": change})
        elif kind in CAPTURE_KINDS:
            _validate_capture_note(record)
            entry = {**deepcopy(record), "change_id": change, "operation_id": op}
            if kind == CANDIDATE_KIND:
                ledger["candidates"].append(entry)
            elif kind == DOUBT_KIND:
                ledger["doubts"][op] = entry
            elif kind == CLOSE_SIGNALS_KIND:
                ledger["closures"].append(entry)
            else:
                ledger["closeouts"].append(entry)
        else:
            delivery = ledger["deliveries"].get(record.get("delivery_id"))
            _need(delivery is not None and delivery["change_id"] == change,
                  "record needs a delivery for this Change")
            assert delivery is not None
            supplied = {v["version_digest"]: v
                        for v in delivery["constraints"] + delivery["guidance"]}
            if kind == "context-acquisition":
                validate_context_observation(record, policy, change, delivery)
                identifier = record["observation_id"]
                _need(identifier not in ledger["context_observations"],
                      "context observation already recorded by another operation")
                ledger["context_observations"][identifier] = deepcopy(record)
            elif kind in {"statement", "challenge"}:
                _need(record.get("version_digest") in supplied,
                      "record names a version not supplied in that delivery")
                _need(record.get("decision") in {"adopt", "reject", "challenge"}
                      and _text(record.get("reason")), "statement needs decision and reason")
                ledger["statements"].append({**record, "change_id": change})
                if kind == "challenge" or record["decision"] == "challenge":
                    _need(_strings(record.get("dependent_paths"))
                          or record.get("dependency") == "global", "challenge needs dependencies")
                    for path in record.get("dependent_paths", []):
                        _path(path)
                    ledger["challenges"][op] = {**record, "change_id": change}
            elif kind == "acquisition":
                _need(record.get("producer") in policy.get("observation_issuers", []),
                      "acquisition needs a recognized observer")
                _need(record.get("schema_version") == ACQUISITION_OBSERVATION_SCHEMA
                      and set(record) == {
                    "schema_version", "kind", "producer", "delivery_id", "version_digest",
                    "session_id", "entry_id", "returned_content_digest", "observation_id",
                }, "acquisition has missing or unknown fields")
                observed = ledger["context_observations"].get(record["observation_id"])
                _need(observed is not None, "acquisition lacks its context observation")
                assert observed is not None
                _need(all(record[k] == observed[k] for k in (
                    "producer", "delivery_id", "session_id", "entry_id",
                )) and observed["change_id"] == change,
                      "acquisition observation belongs to another object")
                _need({"version_digest": record["version_digest"],
                       "returned_content_digest": record["returned_content_digest"]}
                      in observed["versions"], "acquisition version is not observed")
                version = supplied.get(record["version_digest"])
                _need(version is not None and record["returned_content_digest"]
                      == sha256(version["body"].encode("utf-8")).hexdigest(),
                      "acquisition content digest does not match supplied text")
                ledger["observations"].append({**record, "change_id": change})
            else:
                ledger["statements"].append({**record, "change_id": change,
                                             "category": "self-reported-output"})
        result = {"record_id": op, "kind": kind, "recorded": True}
    elif event_type == CONCLUSION_EVENT:
        evidence = _evidence(request.get("evidence"), policy)
        eid = evidence["evidence_id"]
        _need(eid not in ledger["evidence"], "evidence ID already imported")
        kind, decision, subject = evidence["kind"], evidence["decision"], evidence["subject_id"]
        if kind == "applicability":
            _need(decision in {"apply", "not_applicable"}, "no applicability conclusion")
            _need(evidence.get("target_change_id") == change,
                  "applicability conclusion names another Change")
            _need(isinstance(subject, str) and subject.count("@") == 1,
                  "applicability subject is <record id>@<version digest>")
            if decision == "not_applicable":
                _need(evidence["authorization_effect"] == "requires-human-authorization",
                      "an exemption requires explicit owner authorization")
            ledger["applicability"][subject] = eid
        elif kind == "disposition":
            _need(decision == "uphold", "a challenge is resolved by an uphold conclusion")
            challenge = ledger["challenges"].get(subject)
            _need(challenge is not None and challenge["change_id"] == change,
                  "uphold names no challenge of this Change")
            ledger["upholds"][subject] = eid
        else:
            raise KnowledgeError("unsupported conclusion kind")
        ledger["evidence"][eid] = evidence
        ledger["positions"][eid] = len(ledger["operations"])
        result = {"evidence_id": eid, "decision": decision, "effective": True}
    else:
        raise KnowledgeError("unsupported knowledge event")
    ledger["positions"][op] = len(ledger["operations"])
    ledger["operations"][op] = {"request": deepcopy(request), "result": deepcopy(result)}
    return result


def _ids(value: object) -> bool:
    from keepsail.core.decisions import is_valid_id

    return isinstance(value, list) and all(isinstance(v, str) and is_valid_id(v) for v in value)


def _validate_capture_note(record: dict[str, Any]) -> None:
    from keepsail.core.decisions import is_valid_id

    kind = record["kind"]
    if kind == CANDIDATE_KIND:
        _need(set(record) == {"kind", "record_id", "text_hash"}
              and isinstance(record["record_id"], str) and is_valid_id(record["record_id"])
              and _text(record["text_hash"]), "candidate note needs record_id and text_hash")
    elif kind == DOUBT_KIND:
        _need(set(record) == {"kind", "record_id", "text_hash", "authority", "reason"}
              and isinstance(record["record_id"], str) and is_valid_id(record["record_id"])
              and _text(record["text_hash"]) and _text(record["reason"])
              and record["authority"] in {"constraint", "guidance", None},
              "doubt note needs record_id, text_hash, authority and reason")
    elif kind == CLOSE_SIGNALS_KIND:
        _need(set(record) == {"kind", "record_ids", "facts", "signals"}
              and _ids(record["record_ids"]) and bool(record["record_ids"])
              and isinstance(record["facts"], list) and all(_text(f) for f in record["facts"])
              and isinstance(record["signals"], list)
              and all(_text(s) for s in record["signals"]),
              "close-signals note needs record_ids, facts and signals")
    else:
        _need(set(record) == {"kind", "candidates", "facts", "signals", "none_reason"}
              and _ids(record["candidates"])
              and record["candidates"] == sorted(set(record["candidates"]))
              and isinstance(record["facts"], list) and all(_text(f) for f in record["facts"])
              and record["facts"] == sorted(set(record["facts"]))
              and isinstance(record["signals"], list)
              and all(_text(s) for s in record["signals"]),
              "close-out note needs sorted candidates, facts and signals")
        if record["candidates"]:
            _need(record["none_reason"] is None,
                  "a close-out with candidates takes no none_reason")
        else:
            _need(_text(record["none_reason"]),
                  "a close-out without candidates needs a none_reason (--none \"<why>\")")


def load_ledger(log: ChangeLog, policy: dict[str, Any] | None) -> tuple[dict[str, Any], str]:
    """Replay the knowledge trace in one Change's log (a Change with no events has
    an empty trace).

    Historical knowledge event types (the former ledger-wide protocol) are kept
    in the log untouched and are not read. The revision is the digest of the
    knowledge operations in order: a concurrency token, not a proof.
    """
    ledger = _empty()
    content = log.content
    for number, raw_line in enumerate(content.splitlines(keepends=True), 1):
        line = raw_line.decode("utf-8")
        if not line.strip() or not any(t in line for t in EVENT_TYPES):
            continue
        try:
            raw = json.loads(line, object_pairs_hook=_unique_pairs)
            if not isinstance(raw, dict) or raw.get("type") not in EVENT_TYPES:
                continue
            event = _event_from_object(raw)
        except (ValueError, TypeError, KeyError) as exc:
            raise KnowledgeError(f"knowledge_corrupt: event {number}: {exc}",
                                 code="knowledge_corrupt") from exc
        _need(policy is not None, "knowledge events exist but activation policy is missing")
        assert policy is not None
        _need(event.payload.get("policy_digest") == policy["policy_digest"],
              "knowledge event policy mismatch")
        request = event.payload.get("request")
        _need(isinstance(request, dict) and request.get("change_id") == event.change_id,
              "knowledge event lacks its original request")
        assert isinstance(request, dict)
        result = _apply(ledger, event.type, request, policy)
        _need(result == event.payload.get("result"), "knowledge event result was corrupted")
        ledger["events"].append(raw)
        ledger["by_change"].setdefault(event.change_id, []).append(event.event_id)
    return ledger, digest_record([e["event_id"] for e in ledger["events"]])


# --- The view of one Change -----------------------------------------------------------

def _context(state: Any, extra_paths: list[str] | None = None,
             scope: list[str] | None = None) -> dict[str, Any]:
    """The path context of one Change.

    A given scope replaces the recorded scope estimate (it does not add to it): plan
    time evaluates the state after the plan_ready being prepared, whose scope replaces
    the stored one. extra_paths still adds.
    """
    if scope is None:
        recorded = state.scope.get("files", [])
        scope = recorded if isinstance(recorded, list) else []
    paths = set(scope)
    for row in state.coverage_manifest:
        paths.add(row["path"])
    if state.current_code_subject:
        for row in state.current_code_subject.get("manifest", []):
            paths.add(row["path"])
            if row.get("old_path"):
                paths.add(row["old_path"])
    paths.update(extra_paths or [])
    return {
        "paths": sorted(_path(p) for p in paths),
        "approval_id": (state.effective_approval or {}).get("approval_id"),
        "plan_subject_id": (state.effective_approval or {}).get("subject_id"),
    }


def _depends(challenge: dict[str, Any], paths: list[str]) -> bool:
    deps = challenge.get("dependent_paths") or []
    if challenge.get("dependency") == "global" or not deps:
        return True
    return any(p == d or p.startswith(d + "/") or d.startswith(p + "/")
               for p in paths for d in deps)


def _view(ledger: dict[str, Any], policy: dict[str, Any], change: str,
          context: dict[str, Any], versions: list[dict[str, Any]]) -> dict[str, Any]:
    """The applicable set, its basis and this Change's trace: one pure computation."""
    evaluated: list[dict[str, Any]] = []
    constraints: list[dict[str, Any]] = []
    guidance: list[dict[str, Any]] = []
    blockers: list[str] = []
    exemptions: list[dict[str, Any]] = []
    for version in versions:
        match = _matches(version["applies_to"], context["paths"])
        relation = "global" if version["applies_to"].get("global") else "explicit-rule"
        subject = f"{version['knowledge_id']}@{version['version_digest']}"
        eid = ledger["applicability"].get(subject)
        conclusion = ledger["evidence"].get(eid) if eid else None
        if conclusion and conclusion.get("target_change_id") == change:
            relation = "recognized-judgment"
            if conclusion["decision"] == "apply":
                match = "matched"
            else:
                match = "exempted"
                exemptions.append({"subject": subject, "evidence_id": eid})
        evaluated.append({"knowledge_id": version["knowledge_id"],
                          "version_digest": version["version_digest"],
                          "match": match, "relation_source": relation})
        if match == "matched":
            (constraints if version["authority"] == "constraint" else guidance).append(
                deepcopy(version))
        elif match == "unknown" and version["authority"] == "constraint":
            blockers.append(f"unknown applicability: {subject}")
    # #167: a challenge of guidance stays unresolved until upheld or the version stops
    # applying, like one of a constraint; only a constraint challenge blocks work.
    current = {v["version_digest"] for v in constraints + guidance}
    binding = {v["version_digest"] for v in constraints}
    challenges = {cid: c for cid, c in ledger["challenges"].items() if c["change_id"] == change}
    unresolved = {}
    for cid, challenge in challenges.items():
        resolved = (cid in ledger["upholds"]
                    or challenge["version_digest"] not in current)
        if not resolved:
            unresolved[cid] = challenge
            if challenge["version_digest"] in binding and _depends(challenge, context["paths"]):
                # Work on the disputed constraint's paths waits; independent work does not.
                blockers.append(f"unresolved challenge: {cid}")
    basis = digest_record({
        "policy": policy["policy_digest"],
        "approval_id": context["approval_id"], "plan_subject_id": context["plan_subject_id"],
        "constraints": sorted((v["knowledge_id"], v["version_digest"]) for v in constraints),
        "guidance": sorted((v["knowledge_id"], v["version_digest"]) for v in guidance),
        "challenges": sorted(unresolved), "exemptions": sorted(e["subject"] for e in exemptions),
    })
    supplied = [dict(v, delivery_id=did) for did, d in ledger["deliveries"].items()
                if d["change_id"] == change for v in d["constraints"] + d["guidance"]]
    acquisitions = [
        {"delivery_id": v["delivery_id"], "version_digest": v["version_digest"],
         "status": "observed" if any(
             o["change_id"] == change and o.get("delivery_id") == v["delivery_id"]
             and o.get("version_digest") == v["version_digest"]
             for o in ledger["observations"]) else "not_observed"}
        for v in supplied
    ]
    return {
        "schema_version": VIEW_SCHEMA,
        "coverage": "explicit-rules-only",
        "product_id": policy["product_id"],
        "repository_id": policy["repository_id"],
        "change_id": change,
        "basis_digest": basis,
        "context": context,
        "constraints": constraints,
        "guidance": guidance,
        "recognition_evidence": {v["version_digest"]: v["recognition"] for v in constraints},
        "evaluated": evaluated,
        "exemptions": exemptions,
        "supply_history": supplied,
        "challenges": challenges,
        "unresolved_challenges": sorted(unresolved),
        "acquisition_coverage": acquisitions,
        "blocking_reasons": blockers,
        "statements": [s for s in ledger["statements"] if s["change_id"] == change],
        "reconciles": [r for r in ledger["reconciles"] if r["change_id"] == change],
        "observations": [s for s in ledger["observations"] if s["change_id"] == change],
        "context_observations": [s for s in ledger["context_observations"].values()
                                 if s["change_id"] == change],
        "missing_observations": ["understanding", "compliance"] + (
            [] if acquisitions and all(a["status"] == "observed" for a in acquisitions)
            else ["recipient-acquisition"]),
        "limits": ["single-repository", "unidentified-semantic-relations-not-evaluated"],
    }


def _identity(entries: list[dict[str, Any]]) -> list[tuple[str, str]]:
    """What makes a supplied record the same version: its id and authority digest
    (authority fields plus text hash). The source and recognition details are retained
    in the delivery for the trace but do not make it a different version (#168)."""
    return sorted((v["knowledge_id"], v["version_digest"]) for v in entries)


def delivery_is_current(delivery: dict[str, Any], view: dict[str, Any]) -> bool:
    return bool(delivery["basis_digest"] == view["basis_digest"]
                and _identity(delivery["constraints"]) == _identity(view["constraints"])
                and _identity(delivery["guidance"]) == _identity(view["guidance"]))


def _well_formed_delivery(delivery: dict[str, Any]) -> bool:
    entries = [*(delivery.get("constraints") or []), *(delivery.get("guidance") or [])]
    return (isinstance(delivery.get("constraints"), list)
            and isinstance(delivery.get("guidance"), list)
            and all(isinstance(v, dict) and isinstance(v.get("knowledge_id"), str)
                    and isinstance(v.get("version_digest"), str) for v in entries))


def latest_delivery(ledger: dict[str, Any], change: str) -> tuple[str, dict[str, Any]] | None:
    latest = [(did, d) for did, d in ledger["deliveries"].items() if d["change_id"] == change]
    return (str(latest[-1][0]), latest[-1][1]) if latest else None


def current_delivery(ledger: dict[str, Any], change: str, view: dict[str, Any]) -> str | None:
    """The id of this Change's latest delivery when it is the same set as the current view."""
    latest = latest_delivery(ledger, change)
    if latest is None:
        return None
    did, d = latest
    return did if delivery_is_current(d, view) else None


def stale_detail(ledger: dict[str, Any], change: str, view: dict[str, Any]) -> str:
    """Which records were added, changed or no longer apply since the latest delivery."""
    latest = [d for d in ledger["deliveries"].values() if d["change_id"] == change]
    if not latest:
        return "no delivery yet"
    before = {v["knowledge_id"]: v["version_digest"]
              for v in latest[-1]["constraints"] + latest[-1]["guidance"]}
    now = {v["knowledge_id"]: v["version_digest"] for v in view["constraints"] + view["guidance"]}
    added = sorted(set(now) - set(before))
    gone = sorted(set(before) - set(now))
    changed = sorted(k for k in set(now) & set(before) if now[k] != before[k])
    parts = [f"{label}: {', '.join(ids)}" for label, ids in
             (("added", added), ("changed", changed), ("no longer applies", gone)) if ids]
    return "; ".join(parts) or "approval, challenges or exemptions changed"


@dataclass
class KnowledgeInputs:
    """One action's inputs. Never retained or reused by a later action."""

    policy: dict[str, Any] | None
    candidate: dict[str, Any] | None
    ledger: dict[str, Any]
    revision: str
    states: dict[str, Any]
    lines: list[str]
    effective_lines: list[str]
    versions: dict[str, list[dict[str, Any]]] | None = None


def read_inputs(log: ChangeLog) -> KnowledgeInputs:
    """One Change's inputs: its log value plus the trusted policy of its workspace."""
    policy, candidate = policy_configuration(log.root)
    ledger, revision = load_ledger(log, policy)
    return _inputs_from_log(policy, candidate, ledger, revision, log)


def _inputs_from_log(
    policy: dict[str, Any] | None, candidate: dict[str, Any] | None,
    ledger: dict[str, Any], revision: str, log: ChangeLog,
) -> KnowledgeInputs:
    return _inputs_from_lines(policy, candidate, ledger, revision, list(log.lines),
                              effective_lines=log.effective_lines)


def _inputs_from_lines(
    policy: dict[str, Any] | None, candidate: dict[str, Any] | None,
    ledger: dict[str, Any], revision: str, lines: list[str], *,
    effective_lines: Sequence[str] | None = None,
) -> KnowledgeInputs:
    from keepsail.core.reducer import derive_state_from_lines

    expanded = (list(effective_lines) if effective_lines is not None
                else list(effective_event_lines(lines)))
    return KnowledgeInputs(policy, candidate, ledger, revision,
                           derive_state_from_lines(expanded, _effective=True),
                           lines, expanded)


def _versions(root: Path, inputs: KnowledgeInputs, change: str) -> list[dict[str, Any]]:
    if inputs.versions is None:
        inputs.versions = {}
    if change not in inputs.versions:
        inputs.versions[change] = current_versions(root, change)
    return inputs.versions[change]


def report(root: Path, change: str, *, inputs: KnowledgeInputs,
           extra_paths: list[str] | None = None, scope: list[str] | None = None,
           ) -> dict[str, Any]:
    replay = inputs
    policy, candidate = replay.policy, replay.candidate
    if policy is None:
        view: dict[str, Any] = {"coverage": "not_recorded", "revision": replay.revision}
        if candidate is not None:
            view["policy_candidate"] = {"status": "candidate",
                                        "policy_digest": candidate["policy_digest"]}
        return view
    state = replay.states.get(change)
    _need(state is not None, "unknown Change")
    assert state is not None
    view = _view(replay.ledger, policy, change, _context(state, extra_paths, scope),
                 _versions(root, replay, change))
    view["revision"] = change_revision(replay.ledger, change)
    view["effective_approval"] = state.effective_approval
    return view


def prepare(
    root: Path, event_type: str, request: dict[str, Any], *, log: ChangeLog,
) -> tuple[dict[str, Any], bool]:
    """The exact payload for a new knowledge operation, or the original one on replay.

    `log` is the governing Change's log value the operation is prepared against."""
    policy = load_policy(root)
    _need(policy is not None, "no owner-activated knowledge policy")
    assert policy is not None
    ledger, revision = load_ledger(log, policy)
    normalized = {k: v for k, v in request.items() if k != "_input_digest"}
    op = _operation(normalized)
    prior = ledger["operations"].get(op)
    if prior:
        if {k: v for k, v in prior["request"].items() if k != "_input_digest"} != normalized:
            raise KnowledgeError("operation ID reused with different request", exit_code=5)
        return {"request": prior["request"], "result": prior["result"],
                "policy_digest": policy["policy_digest"]}, True
    # Operation and evidence ids share one namespace for new operations: both name facts
    # of a trace (close-out lists facts by id). Checked when writing, not on replay, so a
    # log that was valid when it was appended stays readable.
    _need(op not in ledger["evidence"], "operation ID already names imported evidence")
    evidence = normalized.get("evidence")
    if event_type == CONCLUSION_EVENT and isinstance(evidence, dict):
        eid = evidence.get("evidence_id")
        _need(eid == op or eid not in ledger["operations"],
              "evidence ID already names a knowledge operation")
    current_revision = change_revision(ledger, str(normalized.get("change_id")))
    if request.get("expected_revision") != current_revision:
        raise KnowledgeError("knowledge revision conflict", code="knowledge_conflict", exit_code=5)
    inputs = _inputs_from_log(policy, None, ledger, revision, log)
    state = inputs.states.get(str(normalized.get("change_id")))
    _need(state is not None, "unknown governing Change")
    if event_type == SUPPLY_EVENT:
        scope = normalized.get("scope")
        # An empty list is a valid scope estimate (plan ready accepts `--scope []`).
        _need(scope is None or (isinstance(scope, list)
                                and all(isinstance(p, str) and p for p in scope)),
              "delivery scope must be a list of paths")
        view = report(root, normalized["change_id"], inputs=inputs, scope=scope)
        expected = {k: view[k] for k in ("change_id", "constraints", "guidance", "basis_digest",
                                         "evaluated", "context", "exemptions")}
        supplied = normalized.get("delivery")
        # The same comparison as current_delivery and the merge gate (#168): the same
        # records by id and authority digest under the same basis. A source or
        # recognition-detail edit between computing and writing does not make it stale.
        _need(isinstance(supplied, dict) and set(supplied) == set(expected)
              and supplied.get("change_id") == view["change_id"]
              and _well_formed_delivery(supplied) and delivery_is_current(supplied, view),
              "delivery does not equal the current applicable set")
    trial = deepcopy(ledger)
    result = _apply(trial, event_type, normalized, policy)
    return {"policy_digest": policy["policy_digest"], "request": request, "result": result}, False


def validate_event(log: ChangeLog, event: Event, *,
                   inputs_factory: Callable[[], KnowledgeInputs] | None = None) -> None:
    """Strict-writer check: knowledge operations and the delivery prerequisites.

    `log` is the log value the event is validated against (the writer's in-lock read)."""
    from keepsail.core.events import HISTORICAL_KNOWLEDGE_EVENT_TYPES

    root = log.root
    if event.type in HISTORICAL_KNOWLEDGE_EVENT_TYPES:
        raise KnowledgeError(f"{event.type} belongs to the retired ledger-wide knowledge "
                             "protocol and is no longer written")
    if event.type in EVENT_TYPES:
        request = event.payload.get("request", {})
        _need(isinstance(request, dict) and event.change_id == request.get("change_id"),
              "knowledge governing Change mismatch")
        payload, replay = prepare(root, event.type, request, log=log)
        _need(not replay and payload == event.payload, "duplicate or corrupted knowledge event")
    elif event.type in PREREQUISITES:
        held = inputs_factory() if inputs_factory is not None else read_inputs(log)
        scope = plan_ready_scope(event)
        view = report(root, event.change_id, inputs=held, scope=scope)
        if view["coverage"] == "not_recorded":
            return
        _need(not view["blocking_reasons"], "; ".join(view["blocking_reasons"]))
        hint = " --scope <the plan's scope>" if event.type == "plan_ready" else ""
        _need(current_delivery(held.ledger, event.change_id, view) is not None,
              "current knowledge requires an exact retained delivery ("
              + stale_detail(held.ledger, event.change_id, view) + "); run "
              f"`keepsail knowledge deliver {event.change_id}{hint} --operation-id <a new id> "
              f"--expected-revision {change_revision(held.ledger, event.change_id)}`")
        if event.type == "implementation_complete":
            reconcile = reconcile_blockers(root, held.ledger, event.change_id)
            _need(not reconcile, "; ".join(reconcile))
            closing = workspace_close_out(root, held.ledger, event.change_id, view)
            _need(closing["status"] == "current",
                  "knowledge close-out is " + closing["status"] + ": "
                  + "; ".join(closing["reasons"])
                  + f"; run `keepsail knowledge close-out {event.change_id}`")
        if event.type == "plan_ready":
            subject = event.payload.get("plan_subject")
            if isinstance(subject, dict):
                basis = subject.get("knowledge_basis") or {}
                _need(basis.get("digest") == view["basis_digest"],
                      "the plan subject was not made under the current knowledge delivery")


# --- Knowledge close-out: the capture moment and the facts that become signals ---------

def _supplied_version(ledger: dict[str, Any], digest: str,
                      delivery_id: str | None = None) -> dict[str, Any] | None:
    deliveries = ([ledger["deliveries"][delivery_id]]
                  if delivery_id in ledger["deliveries"] else ledger["deliveries"].values())
    for delivery in deliveries:
        for v in delivery["constraints"] + delivery["guidance"]:
            if v["version_digest"] == digest:
                return dict(v)
    return None


def trace_facts(ledger: dict[str, Any], change: str, view: dict[str, Any]) -> list[dict[str, Any]]:
    """Every fact that occurred in CHANGE's trace, in order.

    Challenges count whether or not they were later resolved, so a challenge raised and
    upheld after a close-out still makes it stale; only unresolved challenges,
    exemptions and doubts need handling (a signal file or a later recognition).
    Candidate notes are facts that need no handling.
    """
    from keepsail.core.decisions import compute_body_hash

    pos = ledger["positions"]
    unresolved = set(view.get("unresolved_challenges") or [])
    facts: list[dict[str, Any]] = []

    def described(version: dict[str, Any] | None) -> dict[str, Any]:
        if version is None:
            return {"record": None, "text_hash": None, "authority": None}
        return {"record": version["knowledge_id"], "text_hash": compute_body_hash(version["body"]),
                "authority": version["authority"]}

    for cid, challenge in ledger["challenges"].items():
        if challenge["change_id"] != change:
            continue
        version = _supplied_version(ledger, challenge["version_digest"],
                                    challenge.get("delivery_id"))
        facts.append({"id": cid, "kind": "challenge", "pos": pos[cid],
                      "needs_handling": cid in unresolved, "reason": challenge["reason"],
                      **described(version)})
    for eid, evidence in ledger["evidence"].items():
        if (evidence.get("kind") != "applicability" or evidence.get("decision") != "not_applicable"
                or evidence.get("target_change_id") != change):
            continue
        rid, _, digest = str(evidence["subject_id"]).partition("@")
        info = described(_supplied_version(ledger, digest))
        facts.append({"id": eid, "kind": "exemption", "pos": pos[eid], "needs_handling": True,
                      "reason": f"owner-authorized exemption {eid} for Change {change}; its "
                                "applicability may be too broad",
                      **info, "record": rid})
    for op, doubt in ledger["doubts"].items():
        if doubt["change_id"] == change:
            facts.append({"id": op, "kind": "doubt", "pos": pos[op], "needs_handling": True,
                          "reason": doubt["reason"], "record": doubt["record_id"],
                          "text_hash": doubt["text_hash"], "authority": doubt["authority"]})
    for note in ledger["candidates"]:
        if note["change_id"] == change:
            op = note["operation_id"]
            facts.append({"id": op, "kind": "candidate", "pos": pos[op], "needs_handling": False,
                          "reason": None, "record": note["record_id"],
                          "text_hash": note["text_hash"], "authority": None})
    return sorted(facts, key=lambda f: f["pos"])


def recognized_by_change(base: Any, head: Any, change: str) -> set[str]:
    """Records whose recognition at HEAD is new and was made for CHANGE."""
    found = set()
    for rid, record in head.records.items():
        recognition = record.recognition or {}
        prior = base.records.get(rid)
        if recognition.get("change_id") == change and (
                prior is None or prior.recognition != record.recognition):
            found.add(rid)
    return found


def close_out_status(ledger: dict[str, Any], change: str, view: dict[str, Any], *,
                     new_record_ids: set[str], existing_record_ids: set[str],
                     head_signals: dict[str, Any], deleted_signals: dict[str, Any],
                     recognized: set[str], signal_errors: list[str] | None = None
                     ) -> dict[str, Any]:
    """Whether CHANGE's latest knowledge close-out is current (pure)."""
    facts = trace_facts(ledger, change, view)
    pos = ledger["positions"]
    closures = [c for c in ledger["closures"] if c["change_id"] == change]
    problems = [f"invalid signal file {e}" for e in (signal_errors or [])]
    problems += [f"signal {path} names {s.record}, which is not a knowledge record"
                for path, s in sorted(head_signals.items()) if s.record not in existing_record_ids]
    # A fact is filed only by a signal of this Change with its id: refs are operation ids,
    # unique within a Change's trace, not across Changes.
    signals_by_ref = {s.ref: s for s in head_signals.values() if s.change == change}
    noted = {c["record_id"] for c in ledger["candidates"] if c["change_id"] == change}
    for rid in sorted(noted - existing_record_ids):
        problems.append(f"candidate {rid} was proposed in this Change but its record is gone; a "
                       "candidate leaves only through `keepsail knowledge recognize "
                       "--decision reject`")
    candidates = sorted(noted | new_record_ids)

    def closed(fact_id: str, record: str | None, after: int, signal: str | None = None) -> bool:
        return any((signal in c["signals"] if signal else fact_id in c["facts"])
                   and pos[c["operation_id"]] > after
                   and record in c["record_ids"] and record in recognized
                   for c in closures)

    unhandled = [f for f in facts if f["needs_handling"] and f["id"] not in signals_by_ref
                 and not closed(f["id"], f["record"], f["pos"])]
    for path, signal in sorted(deleted_signals.items()):
        if not closed("", signal.record, -1, signal=path):
            problems.append(f"signal {path} was removed without a recognition of {signal.record} "
                           "by this Change (`keepsail knowledge recognize` closes signals)")
    latest = max((c for c in ledger["closeouts"] if c["change_id"] == change),
                 key=lambda c: pos[c["operation_id"]], default=None)
    fact_ids = sorted(f["id"] for f in facts)
    reasons = list(problems)
    if latest is None:
        status = "missing"
        reasons.append("this Change has no knowledge close-out")
    else:
        status = "current"
        if latest["candidates"] != candidates:
            status = "stale"
            reasons.append(f"candidates changed since the close-out (now {candidates})")
        if latest["facts"] != fact_ids:
            status = "stale"
            reasons.append("new challenges, exemptions, doubts or candidates since the close-out")
        if unhandled:
            status = "stale"
            reasons.append("facts without a signal file or a later recognition: "
                           + ", ".join(f"{f['kind']} {f['id']}" for f in unhandled))
    if reasons and status == "current":
        status = "invalid"
    return {"status": status, "reasons": reasons, "problems": problems,
            "candidates": candidates, "facts": facts, "unhandled": [f["id"] for f in unhandled]}


def close_out_inputs(root: Path, change: str) -> dict[str, Any]:
    """Records and signals of the working tree against the trusted base."""
    from keepsail.core.knowledge_records import records_at_commit, records_in_workspace
    from keepsail.core.knowledge_signals import signals_at_commit, signals_in_workspace

    base_commit = resolve_contract_base(root)
    base = records_at_commit(root, base_commit)
    current = records_in_workspace(root)
    head_signals = signals_in_workspace(root)
    base_signals = signals_at_commit(root, base_commit, base.records_dir)
    return {
        "new_record_ids": set(current.records) - set(base.records),
        "existing_record_ids": set(current.records),
        "head_signals": head_signals.signals,
        "deleted_signals": {p: s for p, s in base_signals.signals.items()
                            if p not in head_signals.signals},
        "recognized": recognized_by_change(base, current, change),
        "signal_errors": head_signals.errors,
    }


def workspace_close_out(root: Path, ledger: dict[str, Any], change: str,
                        view: dict[str, Any]) -> dict[str, Any]:
    return close_out_status(ledger, change, view, **close_out_inputs(root, change))


def reconcile_blockers(root: Path, ledger: dict[str, Any], change: str) -> list[str]:
    """This Change's missing or stale reconcile statements, against the trusted base."""
    from keepsail.core.reconcile import workspace_problems

    notes = [r for r in ledger["reconciles"] if r["change_id"] == change]
    try:
        return [p.message().replace("<change>", change) for p in workspace_problems(root, notes)]
    except (ApprovalError, GitScopeError, ValueError, OSError,
            subprocess.CalledProcessError) as exc:
        return [f"reconcile obligations cannot be computed: {exc}"]


def plan_ready_scope(event: Event) -> list[str] | None:
    """The scope a plan_ready leaves in effect: its own when it carries one (replacing
    the stored estimate), else None (the stored estimate stays)."""
    if event.type != "plan_ready":
        return None
    scope = (event.payload or {}).get("scope")
    if not isinstance(scope, dict):
        return None
    files = scope.get("files")
    return [f for f in files if isinstance(f, str)] if isinstance(files, list) else []


def check(root: Path, change: str, *, inputs: KnowledgeInputs,
          paths: list[str] | None = None) -> dict[str, Any]:
    replay = inputs
    view = report(root, change, inputs=replay)
    if view["coverage"] == "not_recorded":
        return view
    if paths:
        paths = [_path(p) for p in paths]
        relevant = []
        binding = {v["version_digest"] for v in view["constraints"]}
        for cid in view["unresolved_challenges"]:
            challenge = view["challenges"][cid]
            if challenge["version_digest"] in binding and _depends(challenge, paths):
                relevant.append(cid)
        unknown = any(b.startswith("unknown applicability:") for b in view["blocking_reasons"])
        view["blocking_reasons"] = [f"unresolved dependent challenge: {c}" for c in relevant]
        if unknown:
            view["blocking_reasons"].append("unknown applicability cannot establish independence")
    else:
        if current_delivery(replay.ledger, change, view) is None:
            view["blocking_reasons"].append(
                "current constraints require an exact retained delivery")
            view["stale"] = stale_detail(replay.ledger, change, view)
        view["blocking_reasons"].extend(reconcile_blockers(root, replay.ledger, change))
        # Reported, never blocking here: done and the merge gate require it, and the
        # independence check (--paths) must stay usable during implementation.
        try:
            view["close_out"] = workspace_close_out(root, replay.ledger, change, view)
        except (ApprovalError, GitScopeError, ValueError, OSError,
                subprocess.CalledProcessError) as exc:
            view["close_out"] = {"status": "unknown", "reasons": [str(exc)]}
    if view["blocking_reasons"]:
        error = KnowledgeError("; ".join(view["blocking_reasons"]))
        error.data = view
        raise error
    return view


# --- Export for a reviewer ------------------------------------------------------------

EXPORT_SCHEMA = "knowledge-export/v1"
EXPORT_KINDS = ("plan", "code")


def _plan_awaiting_review(state: Any) -> dict[str, Any]:
    """The plan subject awaiting review, or a refusal naming why there is none."""
    standing = plan_review_standing(state)
    subject = standing.subject
    if standing.situation == "awaiting" and subject is not None:
        return subject
    subject_id = subject.get("subject_id") if subject is not None else None
    raise KnowledgeError("no plan subject awaits review: " + {
        "finished": f"the Change is finished ({state.current_state})",
        "withdrawn": f"{subject_id} was withdrawn",
        "concluded": f"{subject_id} already has a review conclusion; the export is not used "
                     "after it",
    }.get(standing.situation, "no plan subject is submitted"))


def _plan_resubmission(state: Any, change: str, subject_id: str, deliver: str) -> str:
    """The commands, valid in the current state, that put a plan under a new delivery.

    Each names every option it needs; <...> is what only the caller can supply.
    """
    submit = "--plan <plan-file> --commitment <ID=TEXT>"
    if isinstance(state.effective_approval, dict):
        return (f"run `keepsail plan withdraw {change} --candidate {subject_id} --reason <why>`, "
                f"`{deliver}`, then submit the revision again with "
                f"`keepsail plan redeclare {change} {submit}`")
    return (f"run `keepsail plan redeclare {change}`, `{deliver} --scope <scope>`, then "
            f"`keepsail plan ready {change} {submit} --scope <scope>`")


def export_for_review(root: Path, change: str, kind: str, *,
                      inputs: KnowledgeInputs) -> dict[str, Any]:
    """The applicable constraints bound to the subject now awaiting review.

    Only valid while that exact subject awaits its review conclusion: the basis embeds
    the effective approval, so after a conclusion the subject's basis and a current
    delivery can no longer agree. Whether a plan awaits review is the judgement
    `review import` uses, not a lifecycle state: a revision submitted during
    implementation awaits review too. Read-only; writes nothing.
    """
    from keepsail.core.decisions import compute_body_hash

    _need(kind in EXPORT_KINDS, "export is for a plan or a code subject")
    replay = inputs
    if replay.policy is None:
        raise KnowledgeError("no owner-activated knowledge policy: no delivery obligation, "
                             "nothing to export", exit_code=3)
    state = replay.states.get(change)
    _need(state is not None, "unknown Change")
    assert state is not None
    if kind == "plan":
        subject = _plan_awaiting_review(state)
    else:
        _need(state.current_state == "AWAITING_CODE_REVIEW"
              and state.current_code_subject is not None,
              "no code subject awaits review; run `keepsail done` first")
        subject = state.current_code_subject
        concluded = {e.get("subject_id") for e in state.evidence_references}
        _need(subject["subject_id"] not in concluded,
              f"{subject['subject_id']} already has a review conclusion; the export is not "
              "used after it")
    subject_id = subject["subject_id"]
    basis = (subject.get("knowledge_basis") or {}).get("digest")
    view = report(root, change, inputs=replay)
    _need(not view["blocking_reasons"], "; ".join(view["blocking_reasons"]))
    if kind == "code":
        stale_step = f"run `keepsail knowledge deliver {change}` and refresh the subject"
        remake_step = "refresh the subject (`keepsail done`)"
    else:
        deliver = (f"keepsail knowledge deliver {change} --operation-id <new-id> "
                   f"--expected-revision {view['revision']}")
        remake_step = _plan_resubmission(state, change, subject_id, deliver)
        # A plan made under the current basis only lacks the delivery itself.
        stale_step = f"run `{deliver}`" if basis == view["basis_digest"] else remake_step
    latest = latest_delivery(replay.ledger, change)
    _need(latest is not None and delivery_is_current(latest[1], view),
          "the latest delivery is not current ("
          + stale_detail(replay.ledger, change, view) + f"); {stale_step}")
    assert latest is not None
    delivery_id, delivery = latest
    _need(basis == delivery["basis_digest"],
          f"{subject_id} was not made under the current delivery; {remake_step}")

    def entry(v: dict[str, Any]) -> dict[str, Any]:
        return {"knowledge_id": v["knowledge_id"], "version_digest": v["version_digest"],
                "authority": v["authority"], "applies_to": deepcopy(v["applies_to"]),
                "text_hash": compute_body_hash(v["body"]), "body": v["body"]}

    return {"schema_version": EXPORT_SCHEMA, "change_id": change, "kind": kind,
            "subject_id": subject_id, "basis_digest": delivery["basis_digest"],
            "delivery_id": delivery_id,
            "constraints": [entry(v) for v in delivery["constraints"]],
            "guidance": [entry(v) for v in delivery["guidance"]]}


def global_versions(root: Path) -> list[dict[str, Any]]:
    """The ratified global records in effect for work not bound to any Change."""
    return [v for v in current_versions(root, "") if v["applies_to"].get("global") is True]


def render_knowledge(view: dict[str, Any], *, heading: str) -> str:
    """Readable form of applicable records for an agent's session start."""
    lines = [f"## {heading}", ""]
    for label, key in (("constraint", "constraints"), ("guidance", "guidance")):
        for v in view.get(key, []):
            lines += [f"### {v['knowledge_id']} ({label})", "", v["body"].strip(), ""]
    if len(lines) == 2:
        lines += ["No ratified record applies.", ""]
    blockers = view.get("blocking_reasons") or []
    if blockers:
        lines += ["Blocking:"] + [f"- {b}" for b in blockers] + [""]
    if view.get("change_id"):
        lines.append("Delivery and trace: `keepsail knowledge show --change "
                     f"{view['change_id']}`; deliver with `keepsail knowledge deliver "
                     f"{view['change_id']}`.")
    return "\n".join(lines).rstrip() + "\n"
