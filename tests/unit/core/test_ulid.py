"""Event ids: their form, and that only making one loads the third-party package."""

import re
import subprocess
import sys

import pytest

from keepsail.core.ulid import new_event_id


def test_event_ids_are_a_prefixed_ulid_and_differ():
    first, second = new_event_id(), new_event_id()
    assert first != second
    for value in (first, second):
        assert re.fullmatch(r"ev_[0-7][0-9A-HJKMNP-TV-Z]{25}", value)


@pytest.mark.parametrize("program", [
    "import keepsail.cli",
    "import keepsail.daemon.hook_entry",
    "import keepsail.core.ulid",
    "from click.testing import CliRunner; from keepsail.cli import main; "
    "assert CliRunner().invoke(main, ['change', 'list']).exit_code == 0",
])
def test_nothing_loads_the_ulid_package_before_an_id_is_made(tmp_path, program):
    (tmp_path / ".harness").mkdir()
    probe = f"import sys; {program}; sys.exit('ulid was loaded' if 'ulid' in sys.modules else 0)"
    result = subprocess.run([sys.executable, "-c", probe], cwd=tmp_path, capture_output=True,
                            text=True, encoding="utf-8")
    assert result.returncode == 0, result.stdout + result.stderr
