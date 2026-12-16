"""Knowledge records — the recognized unit that binds later work.

One file per record at ``<records_dir>/<id>.md`` (markdown + YAML frontmatter;
``records_dir`` defaults to ``docs/knowledge`` and is configurable in
``.harness/knowledge.yaml``). Pure apart from reading those files: parse /
validate / load / serialize. No CLI, no events. Historically these were
"decision records" under ``docs/decisions/``; the identifiers keep that name.
"""
# @knowledge:d-knowledge-records
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import yaml

from keepsail.core.frontmatter import split_frontmatter
from keepsail.core.paths import knowledge_config_path

DecisionStatus = Literal["proposed", "ratified", "superseded", "retired"]
Authority = Literal["constraint", "guidance"]
_AUTHORITIES = frozenset({"constraint", "guidance"})
DEFAULT_RECORDS_DIR = "docs/knowledge"
CONFIG_PATH = ".harness/knowledge.yaml"
# A recognition written before this carrier existed: the record's ratify stamp
# is its provenance and only stays valid while its authority fields are unchanged.
LEGACY_RECOGNITION = "legacy-ratify"
RECOGNITION_DECISIONS = frozenset({"ratify", "supersede", "retire", "reject"})
_VALID_STATUSES = frozenset({"proposed", "ratified", "superseded", "retired"})
_ID_RE = re.compile(r"^[a-z0-9_-]+$")
_RESERVED_NAMES = frozenset({"README.md"})


@dataclass
class Counterexample:
    path: str
    content: str


LEGACY_RECONCILE_FIELDS = (
    "reconciled_anchors", "last_reconciled_by", "last_reconciled_at", "last_reconcile_kind",
    "last_reconcile_justification", "last_betrayed_by", "last_betrayed_at",
    "last_betray_justification",
)


@dataclass
class Decision:
    id: str
    status: DecisionStatus
    ratified_by: str | None = None
    ratified_at: str | None = None
    supersedes: str | None = None
    superseded_by: str | None = None
    ratified_text_hash: str | None = None
    body: str = ""
    path: Path | None = None
    check: str | None = None
    counterexample: Counterexample | None = None
    acceptance: str | None = None
    authoring_time: bool = False
    # Retired reconcile stamps present in the file (read and ignored, never written):
    # reconcile is now a statement in a Change's trace (core/reconcile.py).
    legacy_fields: tuple[str, ...] = ()
    authority: Authority | None = None
    applies_to: dict[str, object] | None = None
    source: list[object] | None = None
    recognition: dict[str, object] | None = None
    # Not authority fields (like source): when the owner wants the record re-checked, and
    # which Change proposed a candidate and when. Editing them needs no recognition.
    revisit: dict[str, str] | None = None
    proposed: dict[str, str] | None = None


_FENCE_RE = re.compile(r"^```(?P<info>[^\n]*)\n(?P<inner>.*?)\n```", re.DOTALL | re.MULTILINE)


def _blocks(body: str, kind: str) -> list[re.Match[str]]:
    return [m for m in _FENCE_RE.finditer(body) if m.group("info").split()[:1] == [kind]]


def parse_check(body: str) -> str | None:
    ms = _blocks(body, "check")
    if not ms:
        return None
    if len(ms) > 1:
        raise ValueError("at most one ```check block per decision")
    stripped = ms[0].group("inner").strip()
    return stripped or None


def parse_counterexample(body: str) -> Counterexample | None:
    ms = _blocks(body, "counterexample")
    if not ms:
        return None
    if len(ms) > 1:
        raise ValueError("at most one ```counterexample block per decision")
    info = ms[0].group("info")
    m = re.search(r"\bpath=(\S+)", info)
    if not m:
        raise ValueError("```counterexample block needs path=<relative-path>")
    from pathlib import PurePosixPath
    raw = m.group(1)
    pp = PurePosixPath(raw)
    if pp.is_absolute() or ".." in pp.parts:
        raise ValueError("counterexample path must be relative and stay inside the repo "
                         "(no absolute paths, no '..')")
    return Counterexample(path=raw, content=ms[0].group("inner").strip())


def parse_review(body: str) -> str | None:
    ms = _blocks(body, "review")
    if not ms:
        return None
    if len(ms) > 1:
        raise ValueError("at most one ```review block per decision")
    stripped = ms[0].group("inner").strip()
    return stripped or None


def decision_tier(d: Decision) -> int:
    """1 = executable check (hard); 2 = reviewable acceptance criterion; 3 = context."""
    if d.check is not None:
        return 1
    if d.acceptance is not None:
        return 2
    return 3


@dataclass
class RecordError:
    kind: Literal["duplicate_id", "malformed"]
    file: str
    detail: str
    id: str | None = None


def records_dir_name(workspace_root: Path) -> str:
    """The configured records directory (repository-relative POSIX path)."""
    config = knowledge_config_path(workspace_root)
    if not config.is_file():
        return DEFAULT_RECORDS_DIR
    raw = yaml.safe_load(config.read_text(encoding="utf-8"))
    return parse_records_config(raw)


def parse_records_config(raw: object) -> str:
    """Validate a parsed ``.harness/knowledge.yaml``; fail closed on anything odd."""
    if raw is None:
        return DEFAULT_RECORDS_DIR
    if not isinstance(raw, dict) or set(raw) - {"version", "records_dir"}:
        raise ValueError(f"{CONFIG_PATH} must be a mapping with only version and records_dir")
    if raw.get("version", "knowledge-config/v1") != "knowledge-config/v1":
        raise ValueError(f"{CONFIG_PATH}: unsupported version")
    value = raw.get("records_dir", DEFAULT_RECORDS_DIR)
    from pathlib import PurePosixPath
    if (not isinstance(value, str) or not value or value.strip("./") == "" or "\\" in value
            or PurePosixPath(value).is_absolute() or ".." in PurePosixPath(value).parts):
        raise ValueError(f"{CONFIG_PATH}: records_dir must be a relative POSIX path")
    return PurePosixPath(value).as_posix()


def decisions_dir(workspace_root: Path) -> Path:
    return workspace_root / records_dir_name(workspace_root)


def validate_applies_to(value: object) -> dict[str, object]:
    """``{global: true}`` or ``{paths: [segment prefixes]}`` (no globs)."""
    if value == {"global": True}:
        return {"global": True}
    if not isinstance(value, dict) or set(value) != {"paths"}:
        raise ValueError("applies_to must be {global: true} or {paths: [...]}")
    paths = value["paths"]
    if not isinstance(paths, list) or not paths:
        raise ValueError("applies_to.paths must be a nonempty list")
    from pathlib import PurePosixPath
    result = []
    for path in paths:
        if (not isinstance(path, str) or not path or any(c in path for c in "*?[]\\")
                or PurePosixPath(path).is_absolute() or ".." in PurePosixPath(path).parts):
            raise ValueError(f"applies_to path {path!r} must be a relative segment prefix")
        result.append(PurePosixPath(path).as_posix().rstrip("/"))
    return {"paths": sorted(set(result))}


def authority_fields(d: Decision) -> dict[str, object]:
    """The fields that decide whether and how a record binds later work."""
    return {"status": d.status, "authority": d.authority,
            "applies_to": d.applies_to, "text_hash": compute_body_hash(d.body),
            "supersedes": d.supersedes, "superseded_by": d.superseded_by}


def authority_digest(d: Decision) -> str:
    import json
    canonical = json.dumps(authority_fields(d), sort_keys=True, ensure_ascii=False,
                           separators=(",", ":"), allow_nan=False)
    return "sha256:" + hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _iso_day(value: object, what: str) -> str:
    import datetime as _dt

    if isinstance(value, _dt.datetime):
        return value.date().isoformat()
    if isinstance(value, _dt.date):
        return value.isoformat()
    if isinstance(value, str):
        try:
            return _dt.date.fromisoformat(value).isoformat()
        except ValueError:
            pass
    raise ValueError(f"{what} must be a date YYYY-MM-DD")


def validate_revisit(value: object) -> dict[str, str]:
    """``{after: YYYY-MM-DD, when?: text}``: a date the owner wants the record re-checked."""
    if not isinstance(value, dict) or "after" not in value or set(value) - {"after", "when"}:
        raise ValueError("revisit must be {after: YYYY-MM-DD, when: <text>}")
    result = {"after": _iso_day(value["after"], "revisit.after")}
    when = value.get("when")
    if when is not None:
        if not isinstance(when, str) or not when.strip():
            raise ValueError("revisit.when must be nonempty text")
        result["when"] = when
    return result


def validate_proposed(value: object) -> dict[str, str]:
    if (not isinstance(value, dict) or set(value) - {"change", "at"}
            or not all(isinstance(v, str) and v for v in value.values())):
        raise ValueError("proposed must be {change: <slug>, at: <timestamp>}")
    return dict(value)


def validate_recognition(value: object) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ValueError("recognition must be a mapping")
    if value.get("decision") == LEGACY_RECOGNITION:
        if set(value) - {"decision", "note"}:
            raise ValueError("legacy-ratify recognition takes only decision and note")
        return dict(value)
    required = {"decision", "by", "process", "at", "fields_digest"}
    optional = {"human_authorization", "evidence", "change_id"}
    if not required <= set(value) or set(value) - required - optional:
        raise ValueError("recognition needs decision, by, process, at, fields_digest")
    if value["decision"] not in RECOGNITION_DECISIONS:
        raise ValueError(f"unsupported recognition decision {value['decision']!r}")
    if "change_id" in value and (not isinstance(value["change_id"], str)
                                 or not value["change_id"].strip()):
        raise ValueError("recognition.change_id must be a nonempty string")
    for key in ("by", "process", "at", "fields_digest"):
        if not isinstance(value[key], str) or not value[key].strip():
            raise ValueError(f"recognition.{key} must be a nonempty string")
    auth = value.get("human_authorization")
    if auth is not None and (not isinstance(auth, dict)
                             or not {"by", "at", "statement"} <= set(auth)):
        raise ValueError("human_authorization needs by, at and statement")
    return dict(value)


def is_valid_id(candidate: str) -> bool:
    return bool(_ID_RE.match(candidate))


def normalize_body(body: str) -> str:
    """Minimal normalization for fingerprinting: line endings, per-line trailing
    whitespace, leading/trailing blank lines. Nothing else (design §3)."""
    unified = body.replace("\r\n", "\n").replace("\r", "\n")
    lines = [ln.rstrip() for ln in unified.split("\n")]
    return "\n".join(lines).strip()


def compute_body_hash(body: str) -> str:
    digest = hashlib.sha256(normalize_body(body).encode("utf-8")).hexdigest()
    return f"sha256:{digest}"


def parse_decision_file(path: Path) -> Decision:
    """Parse one record. Raises ValueError if malformed (§4.4 predicate)."""
    decision = parse_decision_text(path.read_text(encoding="utf-8"), path.stem)
    decision.path = path
    return decision


def parse_decision_text(text: str, stem: str) -> Decision:
    """Parse one record's text; ``stem`` is its file name without ``.md``."""
    parsed = split_frontmatter(text)
    if parsed is None:
        raise ValueError("missing or malformed frontmatter")
    data, body = parsed
    did = data.get("id")
    if not isinstance(did, str) or not _ID_RE.match(did):
        raise ValueError(f"missing or invalid id (must match {_ID_RE.pattern})")
    if stem != did:
        raise ValueError(f"filename stem {stem!r} != id {did!r}")
    status = data.get("status")
    if status not in _VALID_STATUSES:
        raise ValueError(f"invalid status {status!r}")
    authority = data.get("authority")
    if authority is not None and authority not in _AUTHORITIES:
        raise ValueError("authority must be constraint or guidance")
    applies_to = validate_applies_to(data["applies_to"]) if "applies_to" in data else None
    source = data.get("source")
    if source is not None and (not isinstance(source, list) or not source):
        raise ValueError("source must be a nonempty list")
    recognition = (validate_recognition(data["recognition"])
                   if "recognition" in data else None)
    revisit = validate_revisit(data["revisit"]) if "revisit" in data else None
    proposed = validate_proposed(data["proposed"]) if "proposed" in data else None
    if status == "ratified":
        # A record ratified before these fields existed reads as the migration wrote
        # the existing ones: a global constraint whose recognition is its ratify stamp.
        # The merge gate accepts legacy-ratify only on a record unchanged from base.
        authority = authority or "constraint"
        applies_to = applies_to or {"global": True}
        recognition = recognition or {"decision": LEGACY_RECOGNITION}
    legacy = tuple(k for k in LEGACY_RECONCILE_FIELDS if k in data)
    return Decision(
        id=did,
        status=status,
        ratified_by=data.get("ratified_by"),
        ratified_at=data.get("ratified_at"),
        supersedes=data.get("supersedes"),
        superseded_by=data.get("superseded_by"),
        ratified_text_hash=data.get("ratified_text_hash"),
        body=body,
        path=None,
        check=parse_check(body),
        counterexample=parse_counterexample(body),
        acceptance=parse_review(body),
        # STRICT: only a literal YAML boolean `true` opts a decision into the
        # interactive loop (a safety control). A quoted `"false"`/`"0"` string would be
        # truthy under bool(); `is True` refuses those (they are authoring-loop OFF).
        authoring_time=(data.get("authoring_time") is True),
        legacy_fields=legacy,
        authority=authority,
        applies_to=applies_to,
        source=source,
        recognition=recognition,
        revisit=revisit,
        proposed=proposed,
    )


def load_decisions(workspace_root: Path) -> tuple[list[Decision], list[RecordError]]:
    """Enumerate + validate every record. Fail-closed: malformed/dup → errors."""
    ddir = decisions_dir(workspace_root)
    decisions: list[Decision] = []
    errors: list[RecordError] = []
    if not ddir.is_dir():
        return decisions, errors

    # Build candidate list (same exclusion rules as before).
    candidates = [
        p
        for p in sorted(ddir.glob("*.md"))
        if p.name not in _RESERVED_NAMES and not p.name.startswith(("_", "."))
    ]

    # Group by casefolded stem BEFORE parsing so collisions are detectable
    # even on case-insensitive filesystems where only one of the two files
    # survives the write.
    from collections import defaultdict

    groups: dict[str, list[Path]] = defaultdict(list)
    for p in candidates:
        groups[p.stem.casefold()].append(p)

    # Iterate groups in sorted key order for deterministic output.
    for cf_key in sorted(groups):
        group = groups[cf_key]
        if len(group) > 1:
            first = group[0]
            rel = str(first.relative_to(workspace_root))
            filenames = ", ".join(sorted(p.name for p in group))
            errors.append(
                RecordError(
                    kind="duplicate_id",
                    id=first.stem,
                    file=rel,
                    detail=f"case-folded filename collision: {filenames}",
                )
            )
            continue
        # Singleton group — parse normally.
        p = group[0]
        rel = str(p.relative_to(workspace_root))
        try:
            d = parse_decision_file(p)
        except (ValueError, OSError, yaml.YAMLError) as e:
            errors.append(RecordError(kind="malformed", file=rel, detail=str(e)))
            continue
        decisions.append(d)
    return decisions, errors


def serialize_decision(decision: Decision) -> str:
    fm: dict[str, object] = {"id": decision.id, "status": decision.status}
    for key in ("ratified_by", "ratified_at", "supersedes", "superseded_by",
                "ratified_text_hash"):
        val = getattr(decision, key)
        if val:
            fm[key] = val
    for key in ("authority", "applies_to", "source", "recognition", "revisit", "proposed"):
        val = getattr(decision, key)
        if val is not None:
            fm[key] = val
    if decision.authoring_time:
        fm["authoring_time"] = True
    fm_text = yaml.safe_dump(fm, sort_keys=False).strip()
    return f"---\n{fm_text}\n---\n{decision.body}\n"


def write_decision(decision: Decision) -> None:
    if decision.path is None:
        raise ValueError("write_decision requires decision.path to be set")
    decision.path.parent.mkdir(parents=True, exist_ok=True)
    decision.path.write_text(serialize_decision(decision), encoding="utf-8")
