"""Knowledge signals and the owner's review queue.

A signal is a doubt about the value of one existing record -- an unresolved challenge,
an owner-authorized exemption, or a stated doubt -- kept as one Git file under
``<records_dir>/signals/`` so it survives the Change that raised it. A signal carries
no authority: it never enters delivery, export or the applicable set. The owner closes
signals with a recognition of their record (``keepsail knowledge recognize``).

The queue is computed from the records directory alone: candidates, signals grouped by
record, and records whose revisit date has passed. It never reads history.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass
from datetime import date
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from keepsail.core.frontmatter import split_frontmatter

SIGNAL_SCHEMA = "knowledge-signal/v1"
SIGNAL_KINDS = frozenset({"challenge", "exemption", "doubt"})
SIGNALS_DIR = "signals"
_FIELDS = ("record", "kind", "change", "raised_at", "text_hash", "authority", "ref")


@dataclass(frozen=True)
class Signal:
    record: str
    kind: str
    change: str
    raised_at: str
    text_hash: str | None
    authority: str | None
    ref: str
    reason: str
    path: str = ""

    def fields(self) -> dict[str, Any]:
        data = asdict(self)
        data.pop("path")
        return data


def signals_prefix(records_dir: str) -> str:
    return f"{records_dir.rstrip('/')}/{SIGNALS_DIR}/"


def signal_name(signal: Signal) -> str:
    canonical = json.dumps(signal.fields(), sort_keys=True, ensure_ascii=False,
                           separators=(",", ":"))
    digest = hashlib.sha256(canonical.encode("utf-8")).hexdigest()[:8]
    return f"{signal.record}.{digest}.md"


def serialize_signal(signal: Signal) -> str:
    fm: dict[str, Any] = {"schema_version": SIGNAL_SCHEMA}
    fm.update({k: getattr(signal, k) for k in _FIELDS})
    text = yaml.safe_dump(fm, sort_keys=False, allow_unicode=True).strip()
    return f"---\n{text}\n---\n{signal.reason.strip()}\n"


def parse_signal_text(text: str, path: str) -> Signal:
    parsed = split_frontmatter(text)
    if parsed is None:
        raise ValueError(f"{path}: missing or malformed frontmatter")
    data, body = parsed
    if data.get("schema_version") != SIGNAL_SCHEMA:
        raise ValueError(f"{path}: schema_version must be {SIGNAL_SCHEMA}")
    unknown = set(data) - {"schema_version", *_FIELDS}
    if unknown:
        raise ValueError(f"{path}: unknown signal fields {sorted(unknown)}")
    for key in ("record", "kind", "change", "raised_at", "ref"):
        if not isinstance(data.get(key), str) or not data[key]:
            raise ValueError(f"{path}: signal needs {key}")
    if data["kind"] not in SIGNAL_KINDS:
        raise ValueError(f"{path}: kind must be one of {sorted(SIGNAL_KINDS)}")
    for key in ("text_hash", "authority"):
        if data.get(key) is not None and not isinstance(data[key], str):
            raise ValueError(f"{path}: {key} must be a string")
    if not body.strip():
        raise ValueError(f"{path}: a signal needs its reason as the body")
    return Signal(record=data["record"], kind=data["kind"], change=data["change"],
                  raised_at=data["raised_at"], text_hash=data.get("text_hash"),
                  authority=data.get("authority"), ref=data["ref"], reason=body.strip(),
                  path=path)


@dataclass
class SignalSet:
    signals: dict[str, Signal]          # repository-relative POSIX path -> signal
    errors: list[str]

    def by_ref(self, change: str) -> dict[str, Signal]:
        """CHANGE's own signals by the fact they file (refs are unique only per Change)."""
        return {s.ref: s for s in self.signals.values() if s.change == change}


def _parse_all(texts: dict[str, str]) -> SignalSet:
    found: dict[str, Signal] = {}
    errors: list[str] = []
    for path, text in sorted(texts.items()):
        try:
            found[path] = parse_signal_text(text, path)
        except (ValueError, yaml.YAMLError) as exc:
            errors.append(str(exc))
    return SignalSet(found, errors)


def signals_in_workspace(root: Path) -> SignalSet:
    from keepsail.core.decisions import records_dir_name

    prefix = signals_prefix(records_dir_name(root))
    directory = root / prefix
    if not directory.is_dir():
        return SignalSet({}, [])
    texts = {f"{prefix}{p.name}": p.read_text(encoding="utf-8")
             for p in sorted(directory.glob("*.md")) if p.is_file()}
    return _parse_all(texts)


def signals_at_commit(root: Path, commit: str, records_dir: str) -> SignalSet:
    from keepsail.core.git_objects import regular_blob_texts
    from keepsail.core.scope_match import tracked_files_at_commit

    prefix = signals_prefix(records_dir)
    paths = sorted(p for p in tracked_files_at_commit(root, commit)
                   if p.startswith(prefix) and p.endswith(".md")
                   and "/" not in p[len(prefix):])
    return _parse_all(regular_blob_texts(root, commit, paths) if paths else {})


def write_signal(root: Path, signal: Signal) -> str:
    """Write one signal file; returns its repository-relative path."""
    from keepsail.core.decisions import records_dir_name

    rel = signals_prefix(records_dir_name(root)) + signal_name(signal)
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(serialize_signal(signal), encoding="utf-8")
    return rel


def delete_signals(root: Path, paths: list[str]) -> list[str]:
    removed = []
    for rel in sorted(paths):
        target = root / PurePosixPath(rel)
        if target.is_file():
            target.unlink()
            removed.append(rel)
    return removed


# --- The owner's queue ------------------------------------------------------------------

def _days(at: str | None, today: date) -> int | None:
    if not at:
        return None
    try:
        return (today - date.fromisoformat(str(at)[:10])).days
    except ValueError:
        return None


def build_queue(root: Path, *, today: date | None = None) -> dict[str, Any]:
    """Candidates, signals grouped by record, and due revisits (working tree only)."""
    from keepsail.core.decisions import load_decisions, records_dir_name

    today = today or date.today()
    records, record_errors = load_decisions(root)
    signal_set = signals_in_workspace(root)
    candidates = [
        {"id": r.id, "authority": r.authority, "applies_to": r.applies_to,
         "proposed_change": (r.proposed or {}).get("change"),
         "proposed_at": (r.proposed or {}).get("at"),
         "age_days": _days((r.proposed or {}).get("at"), today)}
        for r in sorted(records, key=lambda r: r.id) if r.status == "proposed"]
    grouped: dict[str, list[Signal]] = {}
    for signal in signal_set.signals.values():
        grouped.setdefault(signal.record, []).append(signal)
    signals = [
        {"record": rid, "count": len(items),
         "kinds": sorted({s.kind for s in items}),
         "oldest_raised_at": min(s.raised_at for s in items),
         "age_days": _days(min(s.raised_at for s in items), today),
         "items": [{"path": s.path, "kind": s.kind, "change": s.change,
                    "raised_at": s.raised_at, "reason": s.reason}
                   for s in sorted(items, key=lambda s: (s.raised_at, s.path))]}
        for rid, items in sorted(grouped.items())]
    revisits = []
    for r in sorted(records, key=lambda r: r.id):
        after = (r.revisit or {}).get("after")
        if r.status == "ratified" and after and str(after) <= today.isoformat():
            revisits.append({"id": r.id, "after": after, "when": (r.revisit or {}).get("when"),
                             "age_days": _days(after, today)})
    entries: list[dict[str, Any]] = [*candidates, *signals, *revisits]
    ages = [int(e["age_days"]) for e in entries if e.get("age_days") is not None]
    return {
        "records_dir": records_dir_name(root),
        "candidates": candidates, "signals": signals, "revisits": revisits,
        "summary": {"candidates": len(candidates),
                    "signals": sum(s["count"] for s in signals),
                    "signal_records": len(signals), "revisits": len(revisits),
                    "oldest_days": max(ages) if ages else None},
        "errors": [f"{e.file}: {e.detail}" for e in record_errors] + signal_set.errors,
    }


def queue_line(summary: dict[str, Any]) -> str | None:
    """One line for session start; None when the queue is empty."""
    if not (summary["candidates"] or summary["signals"] or summary["revisits"]):
        return None
    oldest = summary.get("oldest_days")
    age = f"; oldest {oldest} days" if oldest is not None else ""
    return (f"Owner knowledge queue: {summary['candidates']} candidates, {summary['signals']} "
            f"signals on {summary['signal_records']} records, {summary['revisits']} revisits "
            f"due{age}. Review with `keepsail knowledge queue` (not binding knowledge).")
