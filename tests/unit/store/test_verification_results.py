"""A run archive's output digest is the digest of one result's own archived output."""
from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from keepsail.store.verification_results import RunArchive


def _digest(*files: Path) -> str:
    """The digest of exactly these archived files, in order (bytes as stored)."""
    digest = sha256()
    for path in files:
        digest.update(path.name.encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def test_same_named_checks_keep_their_own_output_digest(tmp_path: Path) -> None:
    """Two layers may define a check with the same id (verification_config allows it):
    each result's digest covers only the output that result archived."""
    archive = RunArchive(tmp_path / "run")
    adapter_out = archive.write_output("foo", "stdout", "from the adapter\n")
    user_err = archive.write_output("foo", "stderr", "from the user check\n")
    assert archive.output_digest("foo", ("stdout",)) == _digest(Path(adapter_out))
    assert archive.output_digest("foo", ("stderr",)) == _digest(Path(user_err))
    assert _digest(Path(adapter_out)) != _digest(Path(adapter_out), Path(user_err))


def test_capture_none_has_no_digest_even_when_a_same_named_check_archived(
        tmp_path: Path) -> None:
    archive = RunArchive(tmp_path / "run")
    archive.write_output("foo", "stdout", "x\n")
    assert archive.output_digest("foo", ()) is None


def test_capture_both_digests_stdout_then_stderr_of_the_archive(tmp_path: Path) -> None:
    archive = RunArchive(tmp_path / "run")
    archive.write_output("foo", "stderr", "err\n")
    archive.write_output("foo", "stdout", "out\n")
    run = Path(archive.text)
    assert archive.output_digest("foo", ("stdout", "stderr")) == _digest(
        run / "foo.stdout", run / "foo.stderr")
