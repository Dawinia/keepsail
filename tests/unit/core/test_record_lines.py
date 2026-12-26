"""One record per written line, whatever characters it holds (#184).

`str.splitlines()` also breaks at U+2028, U+2029 and U+0085. Every reader of
line-based machine records is tested with each of them, at the start, inside and at
the end of a value; the last test keeps new uses of `splitlines()` out of `src/`.
"""
from __future__ import annotations

import ast
import json
import subprocess
from collections import Counter
from hashlib import sha256
from pathlib import Path

import pytest

from keepsail.core.change_log import ChangeLog
from keepsail.core.check_runner import changed_files
from keepsail.core.completion_transaction import encode_completion
from keepsail.core.events import EventSchemaError, parse_event_line
from keepsail.core.git_subject import _read_contract_base_candidates
from keepsail.core.record_lines import record_lines
from keepsail.core.reducer import derive_state
from keepsail.core.scope_match import tracked_files_at_commit
from keepsail.engineering.attestation import parse_name_status
from keepsail.engineering.pr_metadata import METADATA_BEGIN, METADATA_END, parse_metadata_block
from keepsail.sensors.verification_runner import _baseline_scope_vs_plan
from keepsail.store import _layout, changes
from keepsail.store._legacy_log import legacy_states
from keepsail.store._switch import ensure_switched
from keepsail.store.context import codex_patch_paths
from keepsail.store.gate_blocks import read_blocks, record_block
from keepsail.store.verification_results import RunArchive
from tests.change_logs import EVENTS_TO, event_line
from tests.unit.core.test_completion_transaction import pair
from tests.unit.sensors.test_verification_runner import (
    _ctx,
    _git,
    _git_repo_with_main,
    _harness_root,
    _plan_items,
    _seed_events,
)
from tests.unit.store.test_switch import _recovered_lines

SRC = Path(__file__).resolve().parents[3] / "src"

separators = pytest.mark.parametrize(
    "char", ["\u2028", "\u2029", "\u0085"], ids=["U+2028", "U+2029", "U+0085"])


def around(char: str) -> str:
    return f"{char}a{char}b{char}"


def _before_completion() -> bytes:
    return "".join(event_line("delivery", kind)
                   for kind in EVENTS_TO["IMPLEMENTATION_IN_PROGRESS"]).encode("utf-8")


def _completion(char: str) -> bytes:
    events = pair()
    events[0].payload["code_subject"]["manifest"] = [{"path": around(char)}]
    data = encode_completion(events)
    assert char.encode("utf-8") in data and data.count(b"\n") == 1
    return data


@separators
def test_a_record_ends_at_the_newline_only(char: str) -> None:
    text = f"{around(char)}\n\n{around(char)}\r\nlast{char}"
    assert record_lines(text) == [around(char), "", around(char), f"last{char}"]
    kept = record_lines(text, keepends=True)
    assert kept == [f"{around(char)}\n", "\n", f"{around(char)}\r\n", f"last{char}"]
    assert "".join(kept) == text
    assert record_lines("a\n\r") == ["a", "\r"]  # a line end is dropped only where a line ends
    assert record_lines("") == record_lines("", keepends=True) == []


@separators
def test_change_log_keeps_a_completion_transaction_whole(tmp_path: Path, char: str) -> None:
    data = _completion(char)
    log = ChangeLog(tmp_path, "delivery", _before_completion() + data, present=True)
    assert log.lines[-1].encode("utf-8") == data
    assert derive_state(log)["delivery"].current_state == "READY_TO_MERGE"
    completed = parse_event_line(log.effective_lines[-2])
    assert completed.payload["code_subject"]["manifest"] == [{"path": around(char)}]


def test_change_log_with_crlf_reads_the_same_events(tmp_path: Path) -> None:
    content = _before_completion()
    unix = ChangeLog(tmp_path, "delivery", content, present=True)
    windows = ChangeLog(tmp_path, "delivery", content.replace(b"\n", b"\r\n"), present=True)
    assert windows.effective_lines == unix.effective_lines
    assert derive_state(windows) == derive_state(unix)
    # The writer never wrote a transaction with CRLF, and one is refused as before.
    refused = ChangeLog(tmp_path, "delivery",
                        content + encode_completion(pair()).replace(b"\n", b"\r\n"), present=True)
    with pytest.raises(EventSchemaError):
        derive_state(refused)


@separators
@pytest.mark.parametrize("crlf", [False, True], ids=["lf", "crlf"])
def test_a_former_log_with_such_a_completion_can_be_switched(
        tmp_path: Path, char: str, crlf: bool) -> None:
    before, after = _before_completion(), event_line("delivery", "merged").encode("utf-8")
    if crlf:
        before, after = (part.replace(b"\n", b"\r\n") for part in (before, after))
    legacy = tmp_path / ".harness" / "events.jsonl"
    legacy.parent.mkdir()
    legacy.write_bytes(before + _completion(char) + after)
    ensure_switched(tmp_path)  # an unfinished or unreadable Change would refuse this
    assert _layout.switch_record(tmp_path).is_file()


@separators
def test_a_recovery_envelope_and_its_retained_source_keep_their_lines(char: str) -> None:
    change, lines = _recovered_lines()
    envelope = json.loads(lines[-1])
    payload = envelope["payload"]
    first, rest = payload["source_text"].split("\n", 1)
    event = json.loads(first)
    event["payload"]["note"] = around(char)
    first = json.dumps(event, ensure_ascii=False)
    payload["source_text"] = f"{first}\n{rest}"
    payload["source_sha256"] = sha256(payload["source_text"].encode("utf-8")).hexdigest()
    text = "".join(line + "\n" for line in
                   [first, *lines[1:-1], json.dumps(envelope, ensure_ascii=False)])
    assert legacy_states(text)[change].current_state == "ARCHIVED"


@separators
def test_gate_block_records_are_read_whole(tmp_path: Path, char: str) -> None:
    (tmp_path / ".harness").mkdir()
    for file in (around(char), "plain.py"):
        record_block(tmp_path, change_id="c", state="INTENT_DECLARED", tool="Write",
                     file=file, reason="why", gate="g")
    assert [block.file for block in read_blocks(tmp_path)] == [around(char), "plain.py"]
    path = _layout.gate_blocks(tmp_path)
    before = read_blocks(tmp_path)
    path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
    assert read_blocks(tmp_path) == before


@separators
def test_pr_metadata_values_stay_on_their_line(char: str) -> None:
    body = "\n".join(["Intro", METADATA_BEGIN, "Change: mine",
                      f"Risk boundary changes: added {char}Change: other{char}", METADATA_END])
    block = parse_metadata_block(body)
    assert block.present
    assert block.fields == {"Change": "mine",
                            "Risk boundary changes": f"added {char}Change: other{char}"}
    assert parse_metadata_block(body.replace("\n", "\r\n")) == block


@separators
def test_paths_listed_by_git_are_read_whole(tmp_path: Path, char: str) -> None:
    root = _harness_root(tmp_path)
    _git_repo_with_main(root)
    _git(root, "config", "core.quotepath", "false")  # otherwise Git escapes the character
    name = around(char)
    _seed_events(root, "ch", _plan_items(scope_files=[name], tier="Normal"))
    _git(root, "checkout", "-b", "feature")
    (root / name).write_text("x\n", encoding="utf-8")
    listed = changed_files(root)
    assert listed is not None and name in listed and not {"a", "b"} & listed
    _git(root, "add", name)
    _git(root, "commit", "-m", "add")
    assert tracked_files_at_commit(root, "HEAD") == sorted(["seed.txt", name])
    result = _baseline_scope_vs_plan(
        "ch", context=_ctx(root), archive=RunArchive(tmp_path / "arch"),
        log=changes.read(root, "ch"))
    assert result.status == "pass"
    status = subprocess.run(["git", "diff", "--name-status", "main...HEAD"], cwd=root, check=True,
                            capture_output=True).stdout.decode("utf-8")
    assert [(e.status, e.paths) for e in parse_name_status(status)] == [("A", (name,))]


@separators
def test_a_default_branch_name_is_read_whole(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, char: str) -> None:
    _git_repo_with_main(tmp_path)
    target = f"refs/remotes/origin/x{char}y"
    _git(tmp_path, "update-ref", target, "HEAD")
    _git(tmp_path, "symbolic-ref", "refs/remotes/origin/HEAD", target)
    _git(tmp_path, "branch", "-m", "main", "work")
    head = subprocess.run(["git", "rev-parse", "HEAD"], cwd=tmp_path, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout.strip()
    read: list[list[str]] = []

    def recorded(text: str) -> list[str]:
        read.append(record_lines(text))
        return read[-1]

    # The name is not part of the result, so the lines are observed as they are read.
    monkeypatch.setattr("keepsail.core.git_subject.record_lines", recorded)
    assert [row[0] for row in _read_contract_base_candidates(tmp_path)] == [
        "refs/remotes/origin/HEAD"]
    assert read == [[f"refs/remotes/origin/HEAD\t{head}\tcommit\t{target}"]]


@separators
def test_codex_patch_lines_are_read_whole(char: str) -> None:
    patch = "\n".join(["*** Begin Patch", f"*** Add File: {around(char)}", f"+a{char}b",
                       "*** Update File: z.py", "@@", f"-old{char}", f"+new{char}line",
                       "*** End Patch"])
    assert codex_patch_paths(patch) == [around(char), "z.py"]
    assert codex_patch_paths(patch.replace("\n", "\r\n")) == [around(char), "z.py"]


# Where `src/` may use splitlines(): file -> (number of uses, why no record is split).
ALLOWED = {
    "keepsail/adapters/framework/openspec.py": (1, "a proposal written by people"),
    "keepsail/adapters/framework/superpowers.py": (1, "a plan written by people"),
    "keepsail/core/anchor_scanner.py": (1, "line numbers of source text"),
    "keepsail/core/check_runner.py": (1, "the last output line of a check, shown to a reader"),
    "keepsail/core/doc_check.py": (4, "documents, and diffs shown to a reader"),
    "keepsail/core/doc_refs.py": (1, "line numbers of documents"),
    "keepsail/core/frontmatter.py": (1, "a document written by people"),
    "keepsail/core/knowledge.py": (1, "splits bytes, which breaks at ASCII line ends only"),
    "keepsail/engineering/gh.py": (1, "the first line of a version text"),
    "keepsail/engineering/sync_check.py": (3, "documents, and diffs shown to a reader"),
}


def test_splitlines_is_used_only_where_no_record_is_split() -> None:
    uses: Counter[str] = Counter()
    for path in SRC.rglob("*"):
        if path.is_dir() or "__pycache__" in path.parts:
            continue
        if path.suffix != ".py":  # templates may carry Python too
            assert b"splitlines" not in path.read_bytes(), path
            continue
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Attribute) and node.attr == "splitlines":
                uses[path.relative_to(SRC).as_posix()] += 1
    assert dict(uses) == {file: count for file, (count, _) in ALLOWED.items()}, (
        "read line-based records with keepsail.core.record_lines; register any other use here")
