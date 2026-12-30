"""Canonical JSON records: strict parsing, one serialization, one digest."""

from __future__ import annotations

import json
import sys
from hashlib import sha256
from pathlib import Path
from typing import Any


class ApprovalError(ValueError):
    """A record cannot be used as authority or evidence."""


class DuplicateKeyError(ApprovalError):
    """A JSON object contains the same key more than once."""


def _pairs(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise DuplicateKeyError(f"duplicate JSON key {key!r}")
        result[key] = value
    return result


def load_json_record(path: Path) -> dict[str, Any]:
    """Read one JSON object with duplicate-key rejection."""
    return load_json_input(path)


def load_json_input(source: str | Path, *, input_digest: bool = False) -> dict[str, Any]:
    """Read a file or explicit CLI stdin once, using the same strict object parser.

    Path objects always name files, including Path('-'); only the CLI string '-'
    selects stdin. Callers retain responsibility for their existing path boundary.
    """
    try:
        data = sys.stdin.buffer.read() if source == "-" else Path(source).read_bytes()
    except OSError as exc:
        raise ApprovalError(f"cannot read JSON record {source}: {exc}") from exc
    value = parse_json_record(data, source)
    if input_digest:
        value["_input_digest"] = sha256(data).hexdigest()
    return value


def parse_json_record(data: bytes, source: str | Path) -> dict[str, Any]:
    """The JSON object in DATA, read from SOURCE, for a caller to whom failing to read it means
    something else than reading something else than a record."""
    try:
        value = json.loads(data.decode("utf-8"), object_pairs_hook=_pairs)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ApprovalError(f"cannot read JSON record {source}: {exc}") from exc
    if not isinstance(value, dict):
        raise ApprovalError(f"JSON record {source} must be an object")
    return value


def canonical_json(value: object) -> str:
    """Serialize structured records deterministically for identity hashes."""
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
            allow_nan=False,
        )
    except (TypeError, ValueError) as exc:
        raise ApprovalError(f"record is not canonically serializable: {exc}") from exc


def digest_record(value: object) -> str:
    return sha256(canonical_json(value).encode("utf-8")).hexdigest()


__all__ = [
    "ApprovalError",
    "DuplicateKeyError",
    "canonical_json",
    "digest_record",
    "load_json_record",
]
