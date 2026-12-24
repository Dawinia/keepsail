"""What a stream is, what keepsail writes to it, and how program output is decoded."""

from __future__ import annotations

import io
import os
import subprocess
import sys
from pathlib import Path

import pytest

from tests.legacy_locale import LEGACY, SAMPLE, plain_env

CHECK = "\N{CHECK MARK}"
CHECK_ESCAPED = b"\\" + b"u2713"
UNDECODED = chr(0xDCFF)  # what surrogateescape makes of the byte 0xFF


@pytest.mark.parametrize("encoding", LEGACY)
def test_redirected_output_is_utf8_on_both_streams(encoding: str) -> None:
    program = f"""
import sys
for stream in (sys.stdout, sys.stderr):
    stream.reconfigure(encoding={encoding!r})
from keepsail.core.streams import prepare_output
prepare_output()
print({SAMPLE!r})
print({SAMPLE!r}, file=sys.stderr)
"""
    done = subprocess.run([sys.executable, "-c", program], capture_output=True, env=plain_env())
    assert done.returncode == 0, done.stderr
    assert done.stdout.decode("utf-8").strip() == SAMPLE
    assert done.stderr.decode("utf-8").strip() == SAMPLE


def test_an_explicit_pythonioencoding_wins_on_both_streams() -> None:
    program = """
import sys
from keepsail.core.streams import prepare_output
prepare_output()
print("中文")
print("中文", file=sys.stderr)
"""
    done = subprocess.run([sys.executable, "-c", program], capture_output=True,
                          env=plain_env(PYTHONIOENCODING="gbk"))
    assert done.returncode == 0, done.stderr
    assert done.stdout.decode("gbk").strip() == done.stderr.decode("gbk").strip() == "中文"


@pytest.mark.parametrize(("value", "errors"), [
    (":strict", "strict"), (":replace", "replace"), (":", "backslashreplace")])
def test_an_error_handler_alone_is_used_and_leaves_the_encoding(value: str, errors: str) -> None:
    program = """
import sys
from keepsail.core.streams import prepare_output
prepare_output()
print(sys.stdout.encoding, sys.stdout.errors, sys.stderr.encoding, sys.stderr.errors)
"""
    done = subprocess.run([sys.executable, "-X", "utf8=0", "-c", program], capture_output=True,
                          env=plain_env(PYTHONIOENCODING=value), check=True)
    assert done.stdout.decode("ascii").split() == ["utf-8", errors, "utf-8", "backslashreplace"]


def test_an_error_handler_alone_applies_to_a_terminal(monkeypatch) -> None:
    from keepsail.core.streams import prepare_output

    monkeypatch.setenv("PYTHONIOENCODING", ":strict")
    out, err = _Stream("cp1252", tty=True), _Stream("cp1252", tty=True)
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    prepare_output()
    with pytest.raises(UnicodeEncodeError):
        out.write(CHECK)
    err.write(CHECK)
    assert err.written() == CHECK_ESCAPED


class _Stream(io.TextIOWrapper):
    """A text stream over memory that says whether it is a terminal."""

    def __init__(self, encoding: str, *, tty: bool) -> None:
        self.memory = io.BytesIO()
        super().__init__(self.memory, encoding=encoding)
        self.tty = tty

    def isatty(self) -> bool:
        return self.tty

    def written(self) -> bytes:
        self.flush()
        return self.memory.getvalue()


def test_a_terminal_keeps_its_encoding_and_escapes_what_it_cannot_show(monkeypatch) -> None:
    from keepsail.core.streams import prepare_output

    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    out, err = _Stream("cp1252", tty=True), _Stream("gbk", tty=True)
    monkeypatch.setattr(sys, "stdout", out)
    monkeypatch.setattr(sys, "stderr", err)
    prepare_output()
    out.write("caf\xe9 " + CHECK)
    err.write("中文 " + CHECK)
    assert out.written() == b"caf\xe9 " + CHECK_ESCAPED
    assert err.written() == "中文 ".encode("gbk") + CHECK_ESCAPED


def test_a_name_that_is_not_utf8_does_not_make_redirected_output_fail(monkeypatch) -> None:
    from keepsail.core.streams import prepare_output

    monkeypatch.delenv("PYTHONIOENCODING", raising=False)
    out = _Stream("gbk", tty=False)
    monkeypatch.setattr(sys, "stdout", out)
    prepare_output()
    out.write("a" + UNDECODED)
    assert out.written() == b"a\\" + b"udcff"


def test_streams_that_cannot_be_changed_are_left_alone(monkeypatch) -> None:
    from keepsail.core.streams import prepare_output

    monkeypatch.setattr(sys, "stdout", io.StringIO())
    monkeypatch.setattr(sys, "stderr", None)
    prepare_output()


# --- terminals -------------------------------------------------------------------

def test_the_null_device_is_not_a_terminal() -> None:
    from keepsail.core.streams import is_terminal

    with open(os.devnull, encoding="utf-8") as reader:
        assert is_terminal(reader) is False
    with open(os.devnull, "w", encoding="utf-8") as writer:
        assert is_terminal(writer) is False


def test_missing_closed_and_failing_streams_are_not_terminals() -> None:
    from keepsail.core.streams import is_terminal

    class Failing:
        def isatty(self) -> bool:
            raise OSError("probe failed")

    closed = io.StringIO()
    closed.close()
    assert not is_terminal(None) and not is_terminal(closed) and not is_terminal(Failing())


_PROBE = """
import sys
from pathlib import Path
from keepsail.cli.init_ui import detect_runtime_terminal_capabilities
from keepsail.core.streams import is_terminal
mode = detect_runtime_terminal_capabilities(sys.stdin, sys.stdout, {"TERM": "xterm"}).mode
Path(sys.argv[1]).write_text(
    f"{is_terminal(sys.stdin)} {is_terminal(sys.stdout)} {mode.name}", encoding="utf-8")
"""


@pytest.mark.skipif(sys.platform != "win32", reason="a Windows console")
def test_a_real_console_is_still_a_terminal(tmp_path: Path) -> None:
    result = tmp_path / "result.txt"
    hidden = subprocess.STARTUPINFO()
    hidden.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    subprocess.run([sys.executable, "-c", _PROBE, str(result)], check=True, timeout=60,
                   startupinfo=hidden, env=plain_env(),
                   creationflags=subprocess.CREATE_NEW_CONSOLE)
    assert result.read_text(encoding="utf-8") == "True True GUIDED"


@pytest.mark.skipif(sys.platform == "win32", reason="a POSIX pseudo-terminal")
def test_a_pseudo_terminal_is_still_a_terminal(tmp_path: Path) -> None:
    import pty

    result = tmp_path / "result.txt"
    parent, child = pty.openpty()
    try:
        subprocess.run([sys.executable, "-c", _PROBE, str(result)], check=True, timeout=60,
                       stdin=child, stdout=child, stderr=child, env=plain_env())
    finally:
        os.close(parent)
        os.close(child)
    assert result.read_text(encoding="utf-8") == "True True GUIDED"


def test_only_the_shared_judgement_asks_isatty() -> None:
    source = Path(__file__).resolve().parents[3] / "src"
    users = [path.relative_to(source).as_posix() for path in source.rglob("*.py")
             if ".isatty(" in path.read_text(encoding="utf-8")]
    assert users == ["keepsail/core/streams.py"]


# --- output of other programs ------------------------------------------------------

def _prints(data: bytes) -> list[str]:
    return [sys.executable, "-c", f"import sys; sys.stdout.buffer.write({data!r})"]


def test_run_text_decodes_utf8_whatever_the_locale() -> None:
    from keepsail.core.program_output import run_text

    assert run_text(_prints(SAMPLE.encode("utf-8"))).stdout == SAMPLE


def test_run_text_raises_in_the_caller_for_undecodable_output() -> None:
    from keepsail.core.program_output import run_text

    with pytest.raises(UnicodeDecodeError):
        run_text(_prints(b"ok \xff\xfe"))
