import json

from keepsail.cli.output import json_envelope


def test_envelope_omits_no_keys():
    """All 6 top-level keys are always present (deterministic schema for CI parsers)."""
    out = json_envelope(command="x", status="pass", exit_code=0)
    parsed = json.loads(out)
    assert set(parsed.keys()) == {"command", "version", "status", "exit_code", "data", "errors"}


def test_envelope_single_line():
    """Output must be a single line (newline-delimited JSON-friendly)."""
    out = json_envelope(command="x", status="pass", exit_code=0, data={"a": 1, "b": "two"})
    assert "\n" not in out
    assert out == json.dumps(json.loads(out), separators=(",", ":"), sort_keys=False)
