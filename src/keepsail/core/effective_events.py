"""One lifecycle view of a Change log, with completion transactions expanded."""

from __future__ import annotations

import json
from collections.abc import Iterable, Iterator

from keepsail.core.completion_transaction import decode_completion
from keepsail.core.events import EventSchemaError, _event_from_object, serialize_event


def effective_event_lines(lines: Iterable[str]) -> Iterator[str]:
    """One lifecycle view of a Change log: completion transactions are expanded.

    Malformed legacy lines retain existing caller-specific tolerance. A
    completion transaction expands to its events; a malformed one fails closed
    rather than exposing a partial completion. Attestation records are not
    event lines and are refused.
    """
    identifiers: set[str] = set()
    for physical_line in lines:
        line = physical_line.rstrip("\r\n")
        try:
            raw = json.loads(line)
        except (ValueError, TypeError):
            raw = None
        if isinstance(raw, dict) and raw.get("schema_version") == "completion-transaction/v1":
            pair = decode_completion(physical_line.encode("utf-8"))
            if any(completed.event_id in identifiers for completed in pair):
                raise EventSchemaError("completion transaction has a conflicting event ID")
            for completed in pair:
                identifiers.add(completed.event_id)
                yield serialize_event(completed)
            continue
        if isinstance(raw, dict) and str(raw.get("schema_version", "")).startswith("attestation/"):
            raise EventSchemaError("an attestation record is not an event line")
        try:
            event = _event_from_object(raw)
        except EventSchemaError:
            yield line
            continue
        if event.type == "code_review_not_required":
            raise EventSchemaError("no-review completion requires a completion transaction")
        identifiers.add(event.event_id)
        yield line
