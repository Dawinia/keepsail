"""Commits holding file names the test platform's file system may not allow."""
from __future__ import annotations

import subprocess
from pathlib import Path

SPECIAL_NAMES = ("数据 表.txt", "é.txt", 'say "hi".txt', "tab\there", " around ", "\tedge\t",
                 "\rcarriage\rreturn\r", "\nline\nfeed\n", "crlf\r\nend", "back\\slash")


def commit_names(root: Path, names: list[bytes], *, content: bytes = b"x\n",
                 parent: str = "HEAD") -> str:
    """A commit on PARENT that adds NAMES as regular files, written without a worktree."""
    base = subprocess.run(["git", "rev-parse", parent], cwd=root, check=True,
                          capture_output=True).stdout.strip()
    stream = (b"commit refs/heads/from-objects\ncommitter t <t@example.com> 0 +0000\n"
              b"data 1\nm\nfrom " + base + b"\n")
    for name in names:
        quoted = b"".join(b"\\%03o" % byte for byte in name)
        stream += b'M 100644 inline "' + quoted + b'"\ndata %d\n' % len(content) + content + b"\n"
    # Git for Windows refuses names its file system reads differently; none is checked out.
    subprocess.run(["git", "-c", "core.protectNTFS=false", "fast-import", "--quiet", "--force"],
                   cwd=root, check=True, capture_output=True, input=stream)
    return subprocess.run(["git", "rev-parse", "from-objects"], cwd=root, check=True,
                          capture_output=True).stdout.decode("ascii").strip()
