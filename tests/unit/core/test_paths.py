from pathlib import Path

import pytest

from keepsail.core.paths import (
    HarnessNotInitialized,
    find_harness_root,
)


def test_find_harness_root_walks_up(tmp_path: Path):
    (tmp_path / ".harness").mkdir()
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    assert find_harness_root(nested) == tmp_path


def test_find_harness_root_raises_when_missing(tmp_path: Path):
    with pytest.raises(HarnessNotInitialized) as exc:
        find_harness_root(tmp_path)
    assert ".harness" in str(exc.value)
