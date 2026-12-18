from keepsail.cli.errors import format_error


def test_error_format_has_hint_and_docs():
    msg = format_error(
        subcommand="verify",
        message="verification_failed (2 of 3 must_pass failed)",
        hint="see .harness/verification-results/foo/2026-05-27T10:00:00Z/summary.json",
        docs_anchor="verify",
    )
    assert "keepsail verify:" in msg
    assert "Hint:" in msg
    assert "Docs:" in msg
    assert (
        "https://github.com/Dawinia/keepsail/blob/main/docs/cli-reference.md#keepsail-verify"
        in msg
    )
