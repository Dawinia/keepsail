"""Claude-specific context delivery and actual native CLI-return observation."""
from __future__ import annotations

import json
import os
import sys
from hashlib import sha256
from pathlib import Path
from typing import Any

from keepsail.cli.knowledge import _submit_logged, deliver_knowledge_logged
from keepsail.core.approval import digest_record
from keepsail.core.change_log import ChangeLog
from keepsail.core.knowledge import (
    ACQUISITION_OBSERVATION_SCHEMA,
    CLAUDE_RETURN_TRANSPORT,
    CONTEXT_OBSERVATION_SCHEMA,
    NOTE_EVENT,
    PROTOCOL,
    KnowledgeError,
    KnowledgeInputs,
    change_revision,
    load_ledger,
    load_policy,
    read_inputs,
)
from keepsail.core.state import ChangeState
from keepsail.store import changes
from keepsail.store.context import (
    acquired_versions,
    callback_matches_workspace,
    cleanup_context_returns,
    compact_context_observation,
    context_invocation,
    entry_command,
    has_current_manifest,
    make_manifest,
    new_entry,
    observed_pages,
    page_data,
    project_context,
    read_announced,
    read_entry,
    read_manifest,
    returned_stdout,
    save_announced,
    save_manifest,
    save_rejected_return,
    save_return_receipt,
    save_session_start,
    save_statement,
    session_entry,
    set_current_manifest,
    validate_return,
)


def _supplied(knowledge: dict[str, Any]) -> list[dict[str, Any]]:
    """Every version a delivery supplies: constraints, then guidance (v3 packets had none)."""
    return list(knowledge.get("constraints") or []) + list(knowledge.get("guidance") or [])


def merge_hint(root: Path, state: ChangeState | None = None) -> dict[str, Any]:
    """What a session start must say about Changes merged but not archived here: the
    session's own Change STATE, and without one every such Change."""
    from keepsail.core.merged_change import find_merge, merge_details

    if state is not None:
        found = find_merge(root, state)
        findings = [] if found is None else [found]
    else:
        findings = changes.merged_changes(root)
    if not findings:
        return {}
    hint: dict[str, Any] = {
        "merged_not_archived": [merge_details(root, finding) for finding in findings[:5]],
        "merged_instructions": "Tell the human; the human runs archive_command.",
    }
    if len(findings) > 5:
        hint["merged_not_shown"] = f"{len(findings) - 5} more; run `keepsail status --all`"
    return hint


def _summary(root: Path, entry: dict[str, Any], projection: dict[str, Any],
             merges: dict[str, Any]) -> str:
    approval = projection["authorization"] or {}
    knowledge = projection["knowledge"]
    summary = {
        "change": entry["change_id"], "state": projection["identity"]["current_state"],
        **merges,
        "session": entry["session_id"], "entry": entry["entry_id"],
        "approval": approval.get("approval_id"), "complete_context_required": True,
        "constraints": [{"id": v["knowledge_id"], "version": v["version_digest"]}
                        for v in (knowledge["constraints"] or [])[:10]],
        "constraint_count": len(knowledge["constraints"] or []),
        "guidance_count": len(knowledge.get("guidance") or []),
        "unresolved_challenges": len(knowledge.get("unresolved_challenges") or []),
        "unresolved_project_declarations": len(projection["recovery"]["unresolved_declarations"]),
        "problems": projection["problems"][:5],
        "next_command": entry_command(entry),
        "instructions": (
            "Run this exact command through Bash, then retrieve every next_page in this entry. "
            "Read the returned approved commitments/restrictions, conventions and knowledge before "
            "editing. Supply is not acquisition; declare adoption or challenge explicitly. "
            "Checks and action-local authorization remain separate; "
            "no understanding/compliance claim."
        ),
    }
    queue = _queue_summary(root)
    if queue is not None:
        summary["knowledge_queue"] = queue
    text = json.dumps(summary, ensure_ascii=False)
    if len(text.encode("utf-8")) > 7 * 1024:
        summary["constraints"] = []
        summary["problems"] = ["Details require the complete context pages."]
        text = json.dumps(summary, ensure_ascii=False)
    if len(text.encode("utf-8")) > 7 * 1024:
        raise KnowledgeError("entry hint exceeds context budget")
    return text


def _queue_summary(root: Path) -> dict[str, Any] | None:
    """The owner's review queue counts: not binding knowledge, never acquired or adopted."""
    from keepsail.core.knowledge_signals import build_queue, queue_line

    try:
        summary = build_queue(root)["summary"]
        line = queue_line(summary)
    except (OSError, ValueError):
        return None
    if line is None:
        return None
    return {**summary, "command": "keepsail knowledge queue",
            "note": "owner review queue (candidates, signals, due revisits); not binding "
                    "knowledge to acquire or adopt"}


def run_context_hook(event: str, cli: str | None) -> None:
    """Explicit opt-in dispatch; read/diagnostic hooks never block the whole turn."""
    from keepsail.core.paths import HarnessNotInitialized, find_harness_root
    from keepsail.daemon.hook_entry import _decide, _format_block, read_call, tell_claude
    from keepsail.gates.decisions import CONTEXT_EDIT_TOOLS

    names = {"session-start": "SessionStart", "user-prompt-submit": "UserPromptSubmit",
             "post-tool-use": "PostToolUse", "pre-tool-use": "PreToolUse"}
    if event not in names:
        return
    try:
        try:
            root = find_harness_root(Path.cwd())
        except HarnessNotInitialized:
            if event == "pre-tool-use":
                return  # no keepsail workspace: nothing to guard
            raise
        payload = read_call()
        if (not isinstance(payload, dict) or payload.get("hook_event_name") != names[event]
                or not callback_matches_workspace(root, payload.get("cwd"))):
            raise KnowledgeError("context callback identity unavailable")
        change = os.environ.get("KEEPSAIL_CHANGE_ID", "")
        if event == "pre-tool-use":
            tool = payload.get("tool_name")
            if tool not in CONTEXT_EDIT_TOOLS:
                return
            if (not isinstance(payload.get("session_id"), str) or not payload["session_id"]
                    or payload.get("agent_id")):
                raise KnowledgeError("current executor session identity unavailable")
            tool_input = payload.get("tool_input")
            if not isinstance(tool_input, dict):
                raise KnowledgeError("selected edit input unavailable")
            file = tool_input.get("file_path", tool_input.get("notebook_path"))
            if not isinstance(file, str):
                raise KnowledgeError("selected edit path unavailable")
            verdict = _decide(
                tool, file, context_session=payload.get("session_id", ""), context_change=change,
            )
            if verdict.decision == "block":
                sys.stderr.write(_format_block(verdict.reason, verdict.suggested) + "\n")
                raise SystemExit(2)
            if verdict.notice:
                tell_claude(verdict.notice)
            return
        if event == "post-tool-use":
            result = observe_return(root, payload)
            if result.get("ignored"):
                return
            text = json.dumps(result, ensure_ascii=False)
        else:
            if event == "session-start":
                if not cli:
                    raise KnowledgeError("installed context hook must pin --cli")
                # One view of the Change: the binding's validation, the projection and
                # the ledger that decides whether every page was observed.
                inputs = changes.knowledge_inputs(root, change)
                entry = start_session(root, payload, cli_executable=cli, change=change,
                                      inputs=inputs)
            else:
                entry = session_entry(root, payload.get("session_id", ""))
                if entry["change_id"] != change:
                    raise KnowledgeError("session Change binding changed; restart the task session")
                # One view of the Change: the projection and the ledger that decides
                # whether every page was observed come from the same read.
                inputs = changes.knowledge_inputs(root, change)
            projection = project_context(root, change, inputs=inputs)
            announced = {"authority_digest": projection["authority_digest"]}
            prior_announced = (read_announced(root, entry["entry_id"])
                               if event != "session-start" else None)
            if prior_announced is not None:
                if prior_announced == announced:
                    try:
                        manifest = read_manifest(root, entry)
                        ledger = inputs.ledger
                        compact = compact_context_observation(ledger, entry, manifest)
                        complete = compact is not None or len({
                            validate_return(root, entry, manifest, receipt)
                            for receipt in observed_pages(root, entry, manifest)
                        }) == len(manifest["chunks"])
                        required = {v["version_digest"]
                                    for v in _supplied(projection["knowledge"])}
                        if (manifest["authority_digest"] == projection["authority_digest"]
                                and complete
                                and (compact is not None or manifest.get("observation_schema")
                                     != CONTEXT_OBSERVATION_SCHEMA)
                                and required.issubset(
                                    acquired_versions(ledger, entry, manifest))):
                            return
                    except (ValueError, KeyError, TypeError, OSError):
                        pass  # A prepared hint is not proof that the session received it.
            merges = (merge_hint(root, inputs.states.get(change))
                      if event == "session-start" else {})
            text = _summary(root, entry, projection, merges)
            save_announced(root, entry["entry_id"], announced)
        sys.stdout.write(json.dumps({"hookSpecificOutput": {
            "hookEventName": names[event], "additionalContext": text,
        }}, ensure_ascii=False) + "\n")
    except Exception as exc:
        # Claude treats an uncaught exception's exit 1 as nonblocking. This
        # selected boundary must translate unavailable edit prerequisites to 2.
        message = "Keepsail context unavailable: " + str(exc)
        if event == "pre-tool-use":
            sys.stderr.write(message + "\n")
            raise SystemExit(2) from exc
        if event == "session-start":
            try:
                from keepsail.core.knowledge_signals import build_queue, queue_line
                from keepsail.core.paths import find_harness_root as _root

                line = queue_line(build_queue(_root(Path.cwd()))["summary"])
            except Exception:  # the queue line is best-effort here
                line = None
            if line:
                message += "\n" + line
            try:
                merges = merge_hint(_root(Path.cwd()))
            except Exception:  # so is this
                merges = {}
            if merges:
                message += "\n" + json.dumps(merges, ensure_ascii=False)
        sys.stdout.write(json.dumps({"hookSpecificOutput": {
            "hookEventName": names[event], "additionalContext": message,
        }}, ensure_ascii=False) + "\n")


def start_session(root: Path, payload: dict[str, Any], *, cli_executable: str,
                  change: str, inputs: KnowledgeInputs | None = None) -> dict[str, Any]:
    if (payload.get("hook_event_name") != "SessionStart" or payload.get("agent_id")
            or not callback_matches_workspace(root, payload.get("cwd"))):
        raise KnowledgeError("invalid session-start callback", code="entry_unbound")
    entry = new_entry(root, change, payload.get("session_id", ""),
                       payload.get("source", ""), cli_executable, inputs=inputs)
    save_session_start(root, entry["entry_id"], {
        "boundary": "session-start-callback-required-fields",
        "callback": {k: payload[k] for k in (
            "hook_event_name", "session_id", "cwd", "source", "model", "agent_type",
        ) if k in payload},
        "not_collected": ["full-transcript", "user-prompts", "credentials"],
    })
    return entry


def retrieve_context(root: Path, change: str, entry_id: str, page: int, *,
                     log: ChangeLog | None = None) -> dict[str, Any]:
    """Supply page `page`; `log` is the caller's view of the Change, used for the
    first attempt (a changed context reads again)."""
    entry = read_entry(root, entry_id)
    if entry["change_id"] != change:
        raise KnowledgeError("entry belongs to another Change", code="entry_unbound")
    for _ in range(3):
        # One view decides the projection, the operation and the delivery.
        if log is None or log.change_id != change:
            log = changes.read(root, change)
        inputs = read_inputs(log)
        projection = project_context(root, change, inputs=inputs)
        if has_current_manifest(root, entry_id):
            manifest = read_manifest(root, entry)
            if manifest["authority_digest"] == projection["authority_digest"]:
                return page_data(manifest, page)
            cleanup_context_returns(root, entry, manifest, reason="invalidated")
        if page != 1:
            raise KnowledgeError("context changed; retrieve page 1", code="context_stale")
        if projection["knowledge"]["coverage"] == "not_recorded":
            raise KnowledgeError("no owner-activated knowledge policy", exit_code=3)
        operation = "context-" + entry_id + "-" + projection["authority_digest"]
        ledger = inputs.ledger
        prior = ledger["operations"].get(operation)
        expected = (prior["request"]["expected_revision"] if prior
                    else change_revision(ledger, change))
        try:
            delivered, after = deliver_knowledge_logged(root, change, operation, expected,
                                                        log=log)
        except KnowledgeError as exc:
            if exc.exit_code == 5:
                log = None
                continue
            raise
        current = project_context(root, change, inputs=read_inputs(after))
        if delivered["stale"] or current["authority_digest"] != projection["authority_digest"]:
            log = None
            continue
        manifest = make_manifest(current, entry, delivered["delivery_id"])
        save_manifest(root, entry_id, manifest)
        read_entry(root, entry_id)  # A concurrent SessionStart must not revive the old epoch.
        set_current_manifest(root, entry_id, manifest["manifest_id"])
        return page_data(manifest, page)
    raise KnowledgeError("context changed during supply; retry page 1", exit_code=5,
                         code="context_stale")


def _record_observer_fact(root: Path, entry: dict[str, Any], operation: str,
                          record: dict[str, Any], *, log: ChangeLog | None = None,
                          ) -> ChangeLog:
    """Submit one observer fact; `log` is the caller's current view of the Change,
    used for the first attempt (a revision conflict reads again). Returns the
    Change's log value after the submission."""
    policy = load_policy(root)
    if not policy or "keepsail-cli-observer" not in policy["observation_issuers"]:
        raise KnowledgeError("CLI observer is not recognized", exit_code=3)
    for _ in range(3):
        if log is None:
            log = changes.read(root, entry["change_id"])
        ledger, _ = load_ledger(log, policy)
        prior = ledger["operations"].get(operation)
        if prior and prior["request"]["record"] != record:
            raise KnowledgeError("observation operation identity conflict; retry", exit_code=5)
        request = prior["request"] if prior else {
            "schema_version": PROTOCOL, "operation_id": operation,
            "expected_revision": change_revision(ledger, entry["change_id"]),
            "change_id": entry["change_id"], "record": record,
        }
        try:
            return _submit_logged(root, NOTE_EVENT, request, log=log)[1]
        except KnowledgeError as exc:
            if exc.exit_code != 5:
                raise
            log = None
    raise KnowledgeError("acquisition revision conflict; retrieve again", exit_code=5)


def _record_context_acquisition(
    root: Path, entry: dict[str, Any], manifest: dict[str, Any],
    receipts: list[dict[str, Any]], versions: list[dict[str, Any]],
    log: ChangeLog, ledger: dict[str, Any],
) -> tuple[str, ChangeLog]:
    """The observation id, and the Change's log value after recording it."""
    policy = load_policy(root)
    prior = compact_context_observation(ledger, entry, manifest)
    if prior:
        return str(prior["observation_id"]), log
    assert policy is not None
    identifier = "context-observation-" + digest_record([
        entry["entry_id"], manifest["manifest_id"],
    ])
    record = {
        "schema_version": CONTEXT_OBSERVATION_SCHEMA, "kind": "context-acquisition",
        "observation_id": identifier, "producer": "keepsail-cli-observer",
        "observer_version": "native-cli-observer/v2", "product_id": policy["product_id"],
        "repository_id": policy["repository_id"], "change_id": entry["change_id"],
        "entry_id": entry["entry_id"], "session_id": entry["session_id"],
        "delivery_id": manifest["delivery_id"], "manifest_id": manifest["manifest_id"],
        "authority_digest": manifest["authority_digest"],
        "context_digest": manifest["context_digest"],
        "harness": entry.get("harness", "claude-code"),
        "return_transport": entry.get("return_transport", CLAUDE_RETURN_TRANSPORT),
        "pages": [{"page": i, "total_pages": len(receipts),
                   "content_digest": sha256(manifest["chunks"][i - 1].encode("utf-8")).hexdigest(),
                   "tool_use_id": receipt["tool_use_id"],
                   "root_turn_id": (receipt.get("turn_id")
                                    if entry.get("harness") == "codex" else None)}
                  for i, receipt in enumerate(receipts, 1)],
        "versions": [{"version_digest": v["version_digest"],
                      "returned_content_digest": sha256(v["body"].encode("utf-8")).hexdigest()}
                     for v in sorted(versions, key=lambda v: v["version_digest"])],
        "status": "complete", "limits": ["local-observer-trust", "not-understanding-or-compliance"],
    }
    return identifier, _record_observer_fact(root, entry, identifier, record, log=log)


def _record_acquisition(root: Path, entry: dict[str, Any], manifest: dict[str, Any],
                        version: dict[str, Any], observation_id: str, *,
                        log: ChangeLog | None = None) -> ChangeLog:
    operation = "acquisition-v2-" + digest_record([
        entry["entry_id"], manifest["manifest_id"], version["version_digest"],
    ])
    return _record_observer_fact(root, entry, operation, {
        "schema_version": ACQUISITION_OBSERVATION_SCHEMA, "kind": "acquisition",
        "producer": "keepsail-cli-observer", "observation_id": observation_id,
        "delivery_id": manifest["delivery_id"], "version_digest": version["version_digest"],
        "session_id": entry["session_id"], "entry_id": entry["entry_id"],
        "returned_content_digest": sha256(version["body"].encode("utf-8")).hexdigest(),
    }, log=log)


def record_statement(root: Path, change: str, entry_id: str, path: str) -> dict[str, Any]:
    """Record only the executor's explicit statement; never infer adoption."""
    entry = read_entry(root, entry_id)
    manifest = read_manifest(root, entry)
    from keepsail.core.approval import load_json_input

    if path == "-":
        statement = load_json_input(path)
    else:
        source = (root / path).resolve()
        source.relative_to(root.resolve())
        statement = load_json_input(source)
    if (entry["change_id"] != change or statement.get("schema_version") != "entry-statement/v1"
            or statement.get("entry_id") != entry_id
            or statement.get("manifest_id") != manifest["manifest_id"]
            or statement.get("decision") not in {"adopt", "reject", "challenge"}
            or not isinstance(statement.get("actor"), str) or not statement["actor"].strip()
            or not isinstance(statement.get("reason"), str) or not statement["reason"].strip()):
        raise KnowledgeError("statement must explicitly identify entry, actor, decision and reason")
    selected = statement.get("knowledge_versions", [])
    content = json.loads("".join(manifest["chunks"]))
    supplied = {v["version_digest"] for v in _supplied(content["knowledge"])}
    if (not isinstance(selected, list) or any(not isinstance(v, str) for v in selected)
            or not set(selected).issubset(supplied)
            or (not selected and statement.get("project_context") is not True)):
        raise KnowledgeError("statement must identify supplied versions or project context")
    statement_id = digest_record(statement)
    # One view decides every version's record: each submission continues from the
    # value the previous one left; only a revision conflict reads again.
    log: ChangeLog | None = None
    for version in sorted(set(selected)):
        operation = "statement-" + digest_record([entry_id, statement_id, version])
        for _ in range(3):
            if log is None:
                log = changes.read(root, change)
            ledger, _ = load_ledger(log, load_policy(root))
            prior = ledger["operations"].get(operation)
            request = prior["request"] if prior else {
                "schema_version": PROTOCOL, "operation_id": operation,
                "expected_revision": change_revision(ledger, change), "change_id": change,
                "record": {
                    "kind": "challenge" if statement["decision"] == "challenge" else "statement",
                    "delivery_id": manifest["delivery_id"], "version_digest": version,
                    "session_id": entry["session_id"], "entry_id": entry_id,
                    **{str(k): statement[k] for k in (
                        "decision", "reason", "actor", "dependent_paths", "dependency",
                    ) if k in statement},
                },
            }
            try:
                log = _submit_logged(root, NOTE_EVENT, request, log=log)[1]
                break
            except KnowledgeError as exc:
                if exc.exit_code != 5:
                    raise
                log = None
        else:
            raise KnowledgeError("statement revision conflict", exit_code=5)
    save_statement(root, entry_id, statement_id, statement)
    return {"schema_version": "entry-statement/v1", "statement_id": statement_id,
            "recorded": True, "authority_effect": "unchanged", "check_result": "not_recorded"}


def observe_return(root: Path, payload: dict[str, Any]) -> dict[str, Any]:
    """Only recognized context invocations are retained; unrelated Bash is ignored."""
    entry = session_entry(root, payload.get("session_id", ""))
    tool_input = payload.get("tool_input")
    command = tool_input.get("command", "") if isinstance(tool_input, dict) else ""
    if not context_invocation(entry, command):
        return {"ignored": True}
    policy = load_policy(root)
    if not policy or "keepsail-cli-observer" not in policy["observation_issuers"]:
        raise KnowledgeError("CLI observer is not recognized", exit_code=3)
    manifest = read_manifest(root, entry)
    # Retain only the necessary callback fields, not prompts or full transcripts.
    receipt: dict[str, Any] = {k: payload[k] for k in (
        "hook_event_name", "session_id", "cwd", "tool_name", "tool_use_id",
        "tool_input", "tool_response", "agent_id", "turn_id",
    ) if k in payload}
    try:
        page = validate_return(root, entry, manifest, receipt)
    except (ValueError, KeyError, TypeError) as exc:
        save_rejected_return(root, entry, manifest, receipt, error=str(exc),
                             error_code=getattr(exc, "code", "page_incomplete"))
        raise
    save_return_receipt(root, entry, manifest, receipt)
    log = changes.read(root, entry["change_id"])
    ledger, _ = load_ledger(log, policy)
    compact = compact_context_observation(ledger, entry, manifest)
    required = {v["version_digest"] for v in _supplied(json.loads("".join(manifest["chunks"]))[
        "knowledge"])}
    if compact and required.issubset(acquired_versions(ledger, entry, manifest)):
        cleanup_context_returns(root, entry, manifest)
        return {"observed_page": page, "complete": True, "native_acquisition": "recorded"}
    observed = observed_pages(root, entry, manifest)
    by_page = {validate_return(root, entry, manifest, r): r for r in observed}
    if len(by_page) != len(manifest["chunks"]):
        return {"observed_page": page, "complete": False}
    if entry.get("harness") == "codex":
        # Never perform slow ledger transactions within the fixed hook budget.
        # The CLI consumes these actual immutable returns, not a self-reported hash.
        return {"observed_page": page, "complete": True, "native_acquisition": "pending",
                "next_command": entry_command(entry, finalize=True)}
    _record_complete_returns(root, entry, manifest, by_page, log=log)
    return {"observed_page": page, "complete": True, "boundary": "cli-tool-return",
            "empty_set_observed": not _supplied(json.loads("".join(manifest["chunks"]))[
                "knowledge"])}


def _record_complete_returns(root: Path, entry: dict[str, Any], manifest: dict[str, Any],
                             by_page: dict[int, dict[str, Any]], *,
                             log: ChangeLog | None = None) -> tuple[int, ChangeLog]:
    """Record the acquisition the complete returns prove: the number of versions, and
    the Change's log value after the records (decided on `log`, read when absent)."""
    if set(by_page) != set(range(1, len(manifest["chunks"]) + 1)):
        raise KnowledgeError("complete actual tool returns required", code="page_incomplete")
    ordered = [by_page[i] for i in range(1, len(manifest["chunks"]) + 1)]
    returned = "".join(json.loads(returned_stdout(entry, r))["data"]["content"] for r in ordered)
    if sha256(returned.encode("utf-8")).hexdigest() != manifest["context_digest"]:
        raise KnowledgeError("incomplete returned context", code="page_incomplete")
    content = json.loads(returned)
    versions = _supplied(content["knowledge"])
    # One view decides: what was acquired and whether the authority is current
    # (the caller's view when it has one).
    if log is None or log.change_id != entry["change_id"]:
        log = changes.read(root, entry["change_id"])
    inputs = read_inputs(log)
    ledger = inputs.ledger
    acquired = acquired_versions(ledger, entry, manifest)
    # Complete legacy acquisitions remain idempotent and keep their original raw.
    if manifest.get("observation_schema") != CONTEXT_OBSERVATION_SCHEMA and versions and (
        {v["version_digest"] for v in versions}.issubset(acquired)
    ):
        return len(versions), log
    current = project_context(root, entry["change_id"], inputs=inputs)
    if current["authority_digest"] != manifest["authority_digest"]:
        raise KnowledgeError("current authority requires context refresh", code="context_stale")
    observation_id, after = _record_context_acquisition(root, entry, manifest, ordered,
                                                        versions, log, ledger)
    for version in versions:
        if version["version_digest"] not in acquired:
            after = _record_acquisition(root, entry, manifest, version, observation_id,
                                        log=after)
    read_entry(root, entry["entry_id"])
    current = project_context(root, entry["change_id"], inputs=read_inputs(after))
    if current["authority_digest"] != manifest["authority_digest"]:
        raise KnowledgeError("authority changed during acquisition; refresh", code="context_stale")
    cleanup_context_returns(root, entry, manifest)
    return len(versions), after


def finalize_acquisition(root: Path, change: str, entry_id: str) -> dict[str, Any]:
    """Native writes outside Codex's hook deadline; preserved raw returns are mandatory."""
    entry = read_entry(root, entry_id)
    if entry.get("harness") != "codex" or entry["change_id"] != change:
        raise KnowledgeError("finalization requires the selected Codex entry")
    manifest = read_manifest(root, entry)
    # One view decides; the final check uses the value the records left.
    log = changes.read(root, change)
    inputs = read_inputs(log)
    if (project_context(root, change, inputs=inputs)["authority_digest"]
            != manifest["authority_digest"]):
        raise KnowledgeError("current authority requires context refresh", code="context_stale")
    ledger = inputs.ledger
    compact = compact_context_observation(ledger, entry, manifest)
    if compact and {v["version_digest"] for v in compact["versions"]}.issubset(
        acquired_versions(ledger, entry, manifest)
    ):
        count = len(compact["versions"])
        after = log
        cleanup_context_returns(root, entry, manifest)
    else:
        by_page = {validate_return(root, entry, manifest, r): r
                   for r in observed_pages(root, entry, manifest)}
        count, after = _record_complete_returns(root, entry, manifest, by_page, log=log)
    read_entry(root, entry_id)
    if (project_context(root, change, inputs=read_inputs(after))["authority_digest"]
            != manifest["authority_digest"]):
        raise KnowledgeError("authority changed during acquisition; refresh", code="context_stale")
    return {"entry_id": entry_id, "manifest_id": manifest["manifest_id"],
            "native_acquisition": "recorded" if count else "not_applicable",
            "version_count": count, "empty_set_observed": count == 0,
            "boundary": "retained-cli-tool-returns",
            "understanding": "not_observed", "compliance": "not_checked"}
