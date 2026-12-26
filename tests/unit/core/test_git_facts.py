"""Operation-scoped reuse of immutable Git facts (plan C4)."""

import re
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest

from keepsail.core import git_facts, git_objects
from keepsail.core.canonical_record import ApprovalError
from keepsail.core.git_facts import GitFactCache, git_fact_scope, memoized
from keepsail.core.git_objects import (
    optional_regular_blob_bytes,
    regular_blob_text,
    regular_blob_texts,
)
from keepsail.core.scope_match import (
    GitScopeError,
    merge_base_commit,
    resolve_commit,
)
from tests.git_counter import count_git


def git(root, *args):
    return subprocess.check_output(["git", *args], cwd=root, text=True, encoding="utf-8").strip()


@pytest.fixture
def repo(tmp_path):
    harness = tmp_path / ".harness"
    harness.mkdir()
    (harness / "review-recognition.yaml").write_bytes(b"enabled: false\n")
    (harness / "verification.yaml").write_bytes(b"checks: []\n")
    (harness / "bad.yaml").write_bytes(b"\xff\xfe")
    (harness / "nested").mkdir()
    (harness / "nested/file.txt").write_bytes(b"nested\n")
    git(tmp_path, "init", "-q", "-b", "main")
    git(tmp_path, "config", "user.email", "fixture@example.invalid")
    git(tmp_path, "config", "user.name", "fixture")
    git(tmp_path, "config", "core.autocrlf", "false")
    git(tmp_path, "add", ".")
    git(tmp_path, "commit", "-qm", "one")
    first = git(tmp_path, "rev-parse", "HEAD")
    (harness / "verification.yaml").write_bytes(b"checks: [] # two\n")
    git(tmp_path, "commit", "-qam", "two")
    return tmp_path, first, git(tmp_path, "rev-parse", "HEAD")


def test_no_scope_means_no_caching(repo, monkeypatch):
    root, first, _ = repo
    with count_git(monkeypatch) as calls:
        for _ in range(2):
            regular_blob_text(root, first, ".harness/verification.yaml")
            resolve_commit(root, first)
    assert calls.total == 6  # ls-tree + cat-file + rev-parse, twice
    assert git_facts.active_cache() is None


def test_object_ids_are_reused_but_refs_are_always_reread(repo, monkeypatch):
    root, first, second = repo
    with count_git(monkeypatch) as calls, git_fact_scope():
        for _ in range(3):
            assert regular_blob_text(root, first, ".harness/verification.yaml") == "checks: []\n"
            assert regular_blob_text(root, first, ".harness/review-recognition.yaml")
            assert resolve_commit(root, first) == first
            assert merge_base_commit(root, first, second) == first
        once = calls.total
        for _ in range(3):
            assert resolve_commit(root, "HEAD") == second
            assert regular_blob_text(root, "HEAD", ".harness/verification.yaml")
    # One .harness listing, one persistent cat-file, rev-parse and merge-base.
    assert once == 4
    assert calls.named("cat-file") == 1
    # HEAD is mutable: every read re-runs rev-parse and ls-tree (blobs are OID-keyed).
    assert calls.total - once == 3 + 3


def test_missing_paths_are_cached_and_failures_are_not(repo, monkeypatch):
    root, first, _ = repo
    with count_git(monkeypatch) as calls, git_fact_scope():
        assert optional_regular_blob_bytes(root, first, ".harness/absent.yaml") is None
        assert optional_regular_blob_bytes(root, first, ".harness/absent.yaml") is None
        assert calls.total == 1
        for _ in range(2):
            with pytest.raises(GitScopeError):
                resolve_commit(root, "f" * 40)
        assert calls.named("rev-parse") == 2


def test_successive_scopes_share_nothing_and_close_the_reader(repo, monkeypatch):
    root, first, _ = repo
    with git_fact_scope() as cache:
        regular_blob_text(root, first, ".harness/verification.yaml")
        reader = cache.resource(git_facts.root_key(root), lambda: None)
        assert reader is not None and reader._process.poll() is None
        assert len(cache)
    assert reader._process.poll() is not None  # closed at the end of the operation
    with count_git(monkeypatch) as calls, git_fact_scope() as fresh:
        assert len(fresh) == 0
        regular_blob_text(root, first, ".harness/verification.yaml")
    assert calls.total == 2


def test_nested_scope_reuses_the_outer_operation(repo):
    with git_fact_scope() as outer, git_fact_scope() as inner:
        assert outer is inner


def test_entry_and_byte_limits_evict_least_recently_used():
    cache = GitFactCache(max_entries=3, max_bytes=10)
    for index in range(4):
        cache.put(("k", index), b"x")
    assert len(cache) == 3 and cache.get(("k", 0)) is git_facts._MISSING
    cache.get(("k", 1))
    cache.put(("big",), b"123456789")
    assert cache.size_bytes <= 10 and cache.get(("big",)) == b"123456789"
    cache.put(("huge",), b"x" * 11)  # larger than the whole budget: never cached
    assert cache.get(("huge",)) is git_facts._MISSING


def test_concurrent_reads_and_writes_keep_limits_consistent():
    cache = GitFactCache(max_entries=50, max_bytes=500)

    def work(thread):
        for index in range(500):
            cache.put((thread, index % 80), b"abcde")
            cache.get((thread, (index * 7) % 80))

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(work, range(8)))
    assert len(cache) <= 50 and cache.size_bytes <= 500
    assert cache.size_bytes == 5 * len(cache)


def test_threads_sharing_the_batch_reader_each_get_their_own_object(repo):
    root, first, second = repo
    expected = {first: "checks: []\n", second: "checks: [] # two\n"}
    with git_fact_scope() as cache:
        oids = {}
        for commit in expected:
            listing = git(root, "ls-tree", commit, "--", ".harness/verification.yaml")
            oids[commit] = listing.split()[2]
        reader = cache.resource(git_facts.root_key(root), lambda: git_objects._BatchReader(root))
        barrier = threading.Barrier(8)

        def fetch(index):
            commit = list(expected)[index % 2]
            barrier.wait(timeout=30)
            results = []
            for _ in range(25):
                kind, data = reader.read(oids[commit])
                results.append((commit, kind, data.decode("utf-8")))
            return results

        with ThreadPoolExecutor(max_workers=8) as pool:
            batches = list(pool.map(fetch, range(8), timeout=120))
    for batch in batches:
        for commit, kind, text in batch:
            assert kind == b"blob" and text == expected[commit]


@pytest.mark.parametrize("scoped", [False, True])
def test_batch_and_persistent_reads_fail_as_before(repo, scoped):
    root, first, _ = repo
    import contextlib

    context = git_fact_scope() if scoped else contextlib.nullcontext()
    with context:
        with pytest.raises(ApprovalError, match="not a regular blob"):
            regular_blob_text(root, first, ".harness/nested")
        with pytest.raises(ApprovalError, match="missing"):
            regular_blob_text(root, first, ".harness/absent.yaml")
        with pytest.raises(ApprovalError, match="not UTF-8"):
            regular_blob_text(root, first, ".harness/bad.yaml")
        with pytest.raises(ApprovalError, match=r"not exact regular blobs|not a regular blob"):
            regular_blob_texts(root, first, [".harness/nested", ".harness/verification.yaml"])
        with pytest.raises(ApprovalError, match="missing"):
            regular_blob_texts(root, first, [".harness/absent.yaml"])
        with pytest.raises(ApprovalError, match="not UTF-8"):
            regular_blob_texts(root, first, [".harness/bad.yaml"])
        with pytest.raises(ApprovalError, match="unique"):
            regular_blob_texts(root, first, [".harness/bad.yaml", ".harness/bad.yaml"])
        assert regular_blob_texts(root, first, [".harness/verification.yaml"]) == {
            ".harness/verification.yaml": "checks: []\n"}


UNIQUE = "committed policy input paths must be non-empty and unique"


def add_symlink(root, path, target):
    """Commit a symbolic link without needing the right to create one on this system."""
    blob = subprocess.run(["git", "hash-object", "-w", "--stdin"], cwd=root, check=True,
                          input=target.encode(), capture_output=True).stdout.decode().strip()
    git(root, "update-index", "--add", "--cacheinfo", f"120000,{blob},{path}")


@pytest.mark.parametrize("scoped", [False, True])
def test_batch_reads_name_what_is_wrong_with_a_path(repo, scoped):
    import contextlib

    root, _, _ = repo
    (root / "docs").mkdir()
    (root / "docs/good.md").write_bytes(b"good\n")
    (root / "docs/bad.md").write_bytes(b"\xff\xfe")
    git(root, "add", ".")
    add_symlink(root, "docs/link.md", "good.md")
    git(root, "commit", "-qm", "docs")
    head = git(root, "rev-parse", "HEAD")
    not_regular = "committed policy input is not a regular blob: "
    cases = [
        (["docs/good.md", "docs/absent.md"], "committed policy input is missing: docs/absent.md"),
        (["docs"], not_regular + "docs"),
        (["docs", "docs/good.md"], not_regular + "docs"),
        (["docs/good.md", "docs"], not_regular + "docs"),
        ([".harness/nested/file.txt", ".harness/nested"], not_regular + ".harness/nested"),
        (["docs/good.md", "docs/link.md"], not_regular + "docs/link.md"),
        (["docs/good.md", "docs/bad.md"], "committed policy input is not UTF-8: docs/bad.md"),
        (["docs/good.md", "docs/good.md"], UNIQUE),
        ([], UNIQUE),
    ]
    with git_fact_scope() if scoped else contextlib.nullcontext():
        for paths, message in cases:
            with pytest.raises(ApprovalError) as caught:
                regular_blob_texts(root, head, paths)
            assert str(caught.value) == message, paths
        with pytest.raises(ApprovalError):
            regular_blob_texts(root, "f" * 40, ["docs/good.md"])
        assert regular_blob_texts(root, head, ["docs/good.md"]) == {"docs/good.md": "good\n"}
    assert git_facts.active_cache() is None


@pytest.mark.parametrize("scoped", [False, True])
def test_a_batch_longer_than_a_command_line_is_split(repo, monkeypatch, scoped):
    import contextlib

    root, _, _ = repo
    # Unusual names Git would quote, escape or treat as an option or a pattern elsewhere.
    odd = ["-dash.md", "docs/space name.md", "docs/记录 ✓.md", "docs/[a]*.md",
           'docs/quo"te.md', "docs/tab\tname.md"]
    paths = odd + [f"docs/{'long-' * 18}{index:04}.md" for index in range(450)]
    assert sum(map(len, paths)) > 40000
    lines = []
    for index in range(len(paths)):
        blob = f"text {index}\n".encode()
        lines.append(b"blob\nmark :%d\ndata %d\n%s\n" % (index + 1, len(blob), blob))
    lines.append(b"commit refs/heads/long\ncommitter f <f@example.invalid> 0 +0000\ndata 0\n")
    for index, path in enumerate(paths):
        quoted = path.replace('"', '\\"').replace("\t", "\\t")
        lines.append(f'M 100644 :{index + 1} "{quoted}"\n'.encode())
    # protectNTFS: these names are legal in Git, whatever the system running the test allows.
    subprocess.run(["git", "-c", "core.protectNTFS=false", "fast-import", "--quiet"], cwd=root,
                   input=b"".join(lines), check=True)
    head = git(root, "rev-parse", "refs/heads/long")
    with count_git(monkeypatch) as calls, (
            git_fact_scope() if scoped else contextlib.nullcontext()):
        texts = regular_blob_texts(root, head, paths)
    assert texts == {path: f"text {index}\n" for index, path in enumerate(paths)}
    assert list(texts) == paths
    assert 2 < calls.total < len(paths) / 10


NESTED, DIRECT = ".harness/nested/file.txt", ".harness/verification.yaml"
CONTENT = {NESTED: "nested\n", DIRECT: "checks: []\n"}


def in_operation(scoped):
    import contextlib

    return git_fact_scope() if scoped else contextlib.nullcontext()


def spoil_listings(monkeypatch, spoil):
    real = subprocess.run

    def run(args, *rest, **options):
        done = real(args, *rest, **options)
        if args[1] == "ls-tree":
            done.stdout = spoil(done.stdout)
        return done

    monkeypatch.setattr(subprocess, "run", run)


def stand_in(monkeypatch, subcommand, script):
    """Run the Python SCRIPT, with Git's own arguments, in place of one Git subcommand."""
    real = subprocess.Popen

    class Popen(real):  # type: ignore[misc, valid-type]
        def __init__(self, args, *rest, **options):
            if args[:2] == ["git", subcommand]:
                args = [sys.executable, "-c", script, *args]
            super().__init__(args, *rest, **options)

    monkeypatch.setattr(subprocess, "Popen", Popen)


@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize("path", [NESTED, DIRECT])
@pytest.mark.parametrize("spoil", [
    pytest.param(lambda raw: raw + b"100644 blob " + b"a" * 40 + b"\t.harness/zz.md\0",
                 id="another entry"),
    pytest.param(lambda raw: raw + b"100644 blob " + b"a" * 40 + b"\0", id="entry without a name"),
    pytest.param(lambda raw: raw + b"junk\0", id="junk"),
    pytest.param(lambda raw: raw[:-1], id="no final NUL"),
])
def test_a_listing_with_more_or_less_than_asked_is_refused(repo, monkeypatch, scoped, path,
                                                           spoil):
    root, first, _ = repo
    spoil_listings(monkeypatch, spoil)
    with in_operation(scoped):
        if scoped and path == DIRECT:
            # Found in the shared listing of all of .harness/, as before: only the entry
            # for PATH itself is examined there.
            assert regular_blob_texts(root, first, [path]) == {path: CONTENT[path]}
            return
        with pytest.raises(ApprovalError):
            regular_blob_texts(root, first, [path])


@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize("path", [NESTED, DIRECT])
@pytest.mark.parametrize("spoil", [
    pytest.param(lambda raw: raw + raw, id="listed twice"),
    pytest.param(lambda raw: raw.replace(b"100644 ", b"120000 "), id="symlink mode"),
    pytest.param(lambda raw: raw.replace(b"100644 blob", b"160000 commit"), id="submodule"),
    pytest.param(lambda raw: raw.replace(b" blob ", b" tree "), id="not a blob"),
    pytest.param(lambda raw: raw.replace(b" blob ", b" blob x "), id="four fields"),
    pytest.param(lambda raw: raw.replace(b" blob ", b" "), id="two fields"),
    pytest.param(lambda raw: raw.replace(b"\t", b" "), id="no tab"),
    pytest.param(lambda raw: re.sub(rb"blob \w+", b"blob " + b"b" * 40, raw), id="no such object"),
    pytest.param(lambda raw: re.sub(rb"blob \w+", b"blob HEAD", raw), id="not an object id"),
])
def test_a_wrong_entry_for_the_path_is_refused_everywhere(repo, monkeypatch, scoped, path, spoil):
    root, first, _ = repo
    spoil_listings(monkeypatch, spoil)
    with in_operation(scoped), pytest.raises(ApprovalError):
        regular_blob_texts(root, first, [path])


@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize("path", [NESTED, DIRECT])
@pytest.mark.parametrize("status", [0, 3])
def test_a_listing_that_git_ends_with_an_error_is_refused(repo, monkeypatch, scoped, path,
                                                          status):
    root, first, _ = repo
    stand_in(monkeypatch, "ls-tree",
             f"import subprocess, sys; subprocess.run(sys.argv[1:]); sys.exit({status})")
    with in_operation(scoped):
        if status == 0:
            assert regular_blob_texts(root, first, [path]) == {path: CONTENT[path]}
            return
        with pytest.raises(ApprovalError):
            regular_blob_texts(root, first, [path])


@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize("answer", [
    pytest.param("head + b'\\n' + body", id="unchanged"),
    pytest.param("b''", id="nothing"),
    pytest.param("head", id="no line end"),
    pytest.param("oid + b' missing\\n'", id="missing"),
    pytest.param("b'c' * 40 + b' blob 7\\n' + body", id="another object"),
    pytest.param("oid + b' tree 7\\n' + body", id="not a blob"),
    pytest.param("oid + b' blob 7 x\\n' + body", id="four fields"),
    pytest.param("oid + b' blob x\\n' + body", id="size is no number"),
    pytest.param("oid + b' blob -1\\n' + body", id="negative size"),
    pytest.param("oid + b' blob 9\\n' + body", id="size too large"),
    pytest.param("oid + b' blob 6\\n' + body[:6] + b'x'", id="wrong terminator"),
])
def test_a_wrong_answer_from_cat_file_is_refused_everywhere(repo, monkeypatch, scoped, answer):
    root, first, _ = repo
    stand_in(monkeypatch, "cat-file", (
        "import subprocess, sys\n"
        "line = sys.stdin.buffer.readline()\n"
        "raw = subprocess.run(sys.argv[1:], input=line, capture_output=True).stdout\n"
        "head, body = raw.split(b'\\n', 1)\n"
        "oid = line.strip()\n"
        f"sys.stdout.buffer.write({answer})\n"))
    with in_operation(scoped):
        if answer.startswith("head + "):
            assert regular_blob_texts(root, first, [NESTED]) == {NESTED: CONTENT[NESTED]}
            return
        with pytest.raises(ApprovalError):
            regular_blob_texts(root, first, [NESTED])


@pytest.mark.parametrize("scoped", [False, True])
@pytest.mark.parametrize("path", [NESTED, DIRECT])
@pytest.mark.parametrize("ending", ["print('extra')", "sys.exit(3)"])
def test_a_read_outside_an_operation_requires_a_clean_end_of_cat_file(repo, monkeypatch, scoped,
                                                                      path, ending):
    root, first, _ = repo
    stand_in(monkeypatch, "cat-file",
             f"import subprocess, sys; subprocess.run(sys.argv[1:]); {ending}")
    with in_operation(scoped):
        if scoped:
            # The operation's reader stays open for later reads, as before: each answer is
            # checked when it is read, and how the process ends is not looked at.
            assert regular_blob_texts(root, first, [path]) == {path: CONTENT[path]}
            return
        with pytest.raises(ApprovalError):
            regular_blob_texts(root, first, [path])


@pytest.mark.parametrize("scoped", [False, True])
def test_a_workspace_below_the_top_of_its_work_tree_is_read_by_its_own_paths(repo, scoped):
    import contextlib

    root, first, _ = repo
    names = ["nested/file.txt", "verification.yaml"]
    with git_fact_scope() if scoped else contextlib.nullcontext():
        assert regular_blob_texts(root / ".harness", first, names) == {
            "nested/file.txt": "nested\n", "verification.yaml": "checks: []\n"}
        with pytest.raises(ApprovalError, match=r"missing: \.harness/verification\.yaml"):
            regular_blob_texts(root / ".harness", first, [".harness/verification.yaml"])


def test_a_repeated_batch_is_not_asked_again(repo, monkeypatch):
    root, first, _ = repo
    nested = ".harness/nested/file.txt"
    with count_git(monkeypatch) as calls, git_fact_scope():
        regular_blob_texts(root, first, [nested])
        once = calls.total
        assert regular_blob_texts(root, first, [nested]) == {nested: "nested\n"}
        assert calls.total == once


def test_a_replaced_blob_is_read_as_git_shows_it_and_nothing_is_cached(repo, monkeypatch):
    root, first, _ = repo
    path = ".harness/nested/file.txt"
    original = git(root, "rev-parse", f"{first}:{path}")
    other = git(root, "rev-parse", f"{first}:.harness/verification.yaml")
    git(root, "replace", original, other)
    with count_git(monkeypatch) as calls, git_fact_scope() as cache:
        for _ in range(2):
            assert regular_blob_texts(root, first, [path]) == {path: "checks: []\n"}
        assert len(cache) == 0
    assert calls.named("ls-tree") == 2
    assert git(root, "show", f"{first}:{path}") == "checks: []"


class _FakeProcess:
    def __init__(self, output):
        import io

        self.stdin = io.BytesIO()
        self.stdout = io.BytesIO(output)
        self.exited = False

    def poll(self):
        return 0 if self.exited else None


@pytest.mark.parametrize(("output", "message"), [
    (b"", "ended before answering"),
    (b"deadbeef missing\n", "missing"),
    (b"other blob 3\nabc\n", "header"),
    (b"OID blob 10\nabc", "truncated"),
    (b"OID blob x\n", "batch failed"),
])
def test_persistent_reader_protocol_anomalies_fail_closed(repo, output, message):
    root, _, _ = repo
    reader = git_objects._BatchReader(root)
    reader.close()
    oid = "a" * 40
    reader._process = _FakeProcess(output.replace(b"OID", oid.encode()).replace(
        b"deadbeef", oid.encode()))
    with pytest.raises(ApprovalError, match=message):
        reader.read(oid)
    reader._process.exited = True
    with pytest.raises(ApprovalError, match="exited"):
        reader.read(oid)


def test_memoized_caches_only_successful_results(repo):
    root = repo[0]
    attempts = []

    def compute():
        attempts.append(1)
        if len(attempts) == 1:
            raise RuntimeError("transient")
        return "value"

    with git_fact_scope():
        with pytest.raises(RuntimeError):
            memoized(("k",), compute, cacheable=True, root=root)
        assert memoized(("k",), compute, cacheable=True, root=root) == "value"
        assert memoized(("k",), compute, cacheable=True, root=root) == "value"
    assert len(attempts) == 2


def test_cli_operations_and_thread_pool_tasks_run_in_the_scope(tmp_path, monkeypatch):
    from click.testing import CliRunner

    from keepsail.cli import main

    seen = {}
    original = git_facts.active_cache

    def report_cmd(*args, **kwargs):
        seen["report"] = original()
        raise SystemExit(0)

    monkeypatch.setattr("keepsail.cli.report.build_value_report_from_summaries", report_cmd)
    (tmp_path / ".harness").mkdir()
    (tmp_path / ".harness/events.jsonl").touch()
    CliRunner().invoke(main, ["--workspace", str(tmp_path), "report"])
    assert isinstance(seen["report"], GitFactCache)
    assert original() is None

    from keepsail.sensors import verification_runner

    tasks_seen = []
    with git_fact_scope() as cache:
        import contextvars

        with ThreadPoolExecutor(max_workers=2) as pool:
            for future in [pool.submit(contextvars.copy_context().run, original)
                           for _ in range(4)]:
                tasks_seen.append(future.result())
    assert all(item is cache for item in tasks_seen)
    source = (verification_runner.__file__)
    text = open(source, encoding="utf-8").read()
    assert "pool.submit(contextvars.copy_context().run, run_task, task)" in text
    from keepsail.sensors import dispatcher

    assert "contextvars.copy_context().run, self._safe_run" in open(
        dispatcher.__file__, encoding="utf-8").read()
    assert sys.modules["keepsail.core.git_facts"] is git_facts
