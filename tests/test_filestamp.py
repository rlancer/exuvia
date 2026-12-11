"""Stamps (filestamp.py): what says that a project's files have not changed
since they were read. Each test edits a file so that its size, modification
time and folder stay as they were, as a copy that keeps times can."""

import os
import time
from pathlib import Path

import pytest

from exuvia import filestamp
from exuvia.executor import RemoteExecutor
from exuvia.hub import Hub
from exuvia.project import Project

OLD = (1_700_000_000, 1_700_000_000)
FILES = {
    "nodes/a.py": "import exuvia\nfrom lib.util import one\n\n\n@exuvia.node()\ndef a():\n    return {'x': one()}\n",
    "lib/util.py": "def one():\n    return 1\n",
    "views/dash/view.json": '{"reads": ["a"]}',
    "views/dash/App.tsx": "export default () => 1\n",
    "exuvia.json": '{"schedules": {"a": "0 6 * * *"}}',
}


def make(root: Path) -> Path:
    for rel, text in FILES.items():
        (root / rel).parent.mkdir(parents=True, exist_ok=True)
        (root / rel).write_text(text, encoding="utf-8")
    Project(root)  # makes the folders a project has
    for path in [*root.rglob("*"), root]:
        os.utime(path, OLD)
    return root


def edit(root: Path, rel: str, old: str, new: str) -> None:
    """Change a file, keeping its size, modification time and inode."""
    path = root / rel
    before = os.stat(path)
    text = path.read_text(encoding="utf-8")
    assert old in text and len(old) == len(new)
    # In a later tick of the filesystem's clock than the file's last change.
    clock = root.parent / ".clock"
    clock.write_bytes(b"x")
    tick = clock.stat().st_mtime_ns
    while clock.stat().st_mtime_ns == tick:
        clock.write_bytes(b"x")
    path.write_text(text.replace(old, new), encoding="utf-8")
    os.utime(path, OLD)
    after = os.stat(path)
    assert (after.st_size, after.st_mtime_ns, after.st_ino) == (before.st_size, before.st_mtime_ns, before.st_ino)


@pytest.fixture
def settled(monkeypatch):
    """Files count as left alone for a while as soon as they are written."""
    monkeypatch.setattr(filestamp, "SETTLE_NS", -3600 * 10**9)


@pytest.mark.parametrize(
    ("rel", "old", "new", "value"),
    [
        ("nodes/a.py", "one()}", "two()}", lambda g: g.nodes["a"].code_hash),
        ("lib/util.py", "return 1", "return 2", lambda g: g.nodes["a"].code_hash),
        ("views/dash/App.tsx", "=> 1", "=> 2", lambda g: g.views["dash"].hash),
        ("exuvia.json", "0 6", "0 7", lambda g: g.nodes["a"].schedule),
    ],
)
def test_an_edit_that_keeps_size_and_mtime_is_loaded(tmp_path, settled, rel, old, new, value):
    root = make(tmp_path / "p")
    p = Project(root)
    g = p.load()
    assert p.load() is g  # kept while nothing changes
    edit(root, rel, old, new)
    assert value(p.load()) != value(g)


def test_a_file_just_written_with_an_old_mtime_is_not_trusted_yet(tmp_path):
    """Its stamp could stay the same through another write in the same tick
    of the clock, so the graph is kept only once the file has been still."""
    p = Project(make(tmp_path / "p"))
    assert p.load() is not p.load()
    assert filestamp.settled(p._load_stamp(), time.time_ns() + 2 * filestamp.SETTLE_NS)


def test_a_stamp_is_the_same_without_the_call_that_answers_by_name(tmp_path, monkeypatch):
    """Windows has that call since 11 24H2; before, a stamp opens the file."""
    path = make(tmp_path / "p") / "lib" / "util.py"
    for p in (str(path), str(path.parent)):
        name, modified, changed, size, _ = filestamp.stamp(p)
        assert (name, modified) == (p, OLD[0] * 10**9)
        assert os.path.isdir(p) or size == os.stat(p).st_size
        # Changed just now, whatever its modification time says.
        assert abs(time.time_ns() - changed) < 600 * 10**9
        with monkeypatch.context() as m:
            m.setattr(filestamp, "_by_name", None, raising=False)
            assert filestamp.stamp(p)[1:3] == (modified, changed)
    with pytest.raises(OSError):
        filestamp.stamp(str(path.parent / "nope.py"))


def test_a_link_is_stamped_by_the_file_it_points_to(tmp_path, settled):
    root = make(tmp_path / "p")
    (root / "real.py").write_text("x = 1\n", encoding="utf-8")
    os.utime(root / "real.py", OLD)
    link = root / "lib" / "link.py"
    try:
        link.symlink_to(root / "real.py")
    except (OSError, NotImplementedError):
        pytest.skip("cannot create symlinks here")
    before = filestamp.stamp(str(link))
    edit(root, "real.py", "1", "2")
    assert filestamp.stamp(str(link)) != before


def test_a_hub_sees_a_schedule_taken_out_by_such_an_edit(tmp_path, settled):
    root = make(tmp_path / "hub" / "p1")
    hub = Hub(tmp_path / "hub")
    assert hub._with_schedules(["p1"]) == {"p1"}
    assert "p1" in hub._schedules
    edit(root, "exuvia.json", "0 6 * * *", " " * 9)
    assert hub._with_schedules(["p1"]) == set()


def test_a_remote_executor_is_sent_the_code_after_such_an_edit(tmp_path, settled, monkeypatch):
    class Http:
        def head(self, url):
            return type("Response", (), {"status_code": 200})

    root = make(tmp_path / "p")
    executor = RemoteExecutor("http://executor")
    executor.close()
    monkeypatch.setattr(executor, "http", Http())
    digest = executor._bundle(root)
    assert executor._bundle_cache and executor._bundle(root) == digest
    edit(root, "lib/util.py", "return 1", "return 2")
    assert executor._bundle(root) != digest
