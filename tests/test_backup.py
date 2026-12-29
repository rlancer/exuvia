"""The hub backs up every project's code to a git repository (exuvia/backup.py)."""

import base64
import shutil
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from exuvia.backup import BackupError, check_branch, check_remote, folder_for, rmtree
from exuvia.db import close_shared
from exuvia.server import create_hub_app
from exuvia.workspace import acting_as

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

V1 = "import exuvia\n\n\n@exuvia.node()\ndef nums():\n    return [1, 2, 3]\n"
V2 = V1.replace("[1, 2, 3]", "[4, 5]")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH", "EXUVIA_DB", "EXUVIA_DB_SCOPE", "EXUVIA_BACKUP_REMOTE",
                 "EXUVIA_BACKUP_TOKEN", "EXUVIA_BACKUP_WORK", "EXUVIA_BACKUP_MANAGE_URL", "EXUVIA_BACKUP_DELAY"):
        monkeypatch.delenv(name, raising=False)
    close_shared()
    yield
    close_shared()


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def project(hub_dir, pid, name):
    root = hub_dir / pid
    (root / "nodes").mkdir(parents=True)
    (root / "nodes" / "nums.py").write_text(V1, encoding="utf-8")
    (root / "exuvia.json").write_text(f'{{"name": "{name}"}}\n', encoding="utf-8")


def bare(path):
    subprocess.run(["git", "init", "-q", "--bare", "-b", "exuvia", str(path)], check=True)
    return path


def files(repo, ref="exuvia"):
    return sorted(git(repo, "ls-tree", "-r", "--name-only", ref).splitlines())


def load(c, *pids):
    """Open the projects: a project's files become saved code when it loads."""
    for pid in pids:
        c.portal.call(c.app.state.hub.get, pid)


def save(c, pid, source):
    hub = c.app.state.hub
    ctx = c.portal.call(hub.get, pid)
    with acting_as("agent"):
        ctx.ws.project.write_node("nums", source, "python")
        ctx.ws.reload()


def until(check, timeout=40.0, detail=None):
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return
        time.sleep(0.1)
    extra = f": {detail()}" if detail is not None else ""
    raise AssertionError(f"timed out{extra}")


def test_settings_are_checked():
    assert check_remote("https://github.com/me/backup.git") == "https://github.com/me/backup.git"
    assert check_remote("git@github.com:me/backup.git") == "git@github.com:me/backup.git"
    for bad in ("http://github.com/me/x.git", "https://me:tok@github.com/me/x.git", "-oProxy", "github.com/me/x", ""):
        with pytest.raises(BackupError):
            check_remote(bad)
    assert check_branch("backup/code") == "backup/code"
    for bad in ("a..b", "-x", "x.lock", "x/"):
        with pytest.raises(BackupError):
            check_branch(bad)
    assert folder_for("Vol regime", set()) == "vol-regime"
    assert folder_for("Vol regime", {"vol-regime"}) == "vol-regime-2"
    assert folder_for("!!!", set()) == "project"
    assert folder_for(".hidden", set()) == "hidden"


def test_saves_are_backed_up_each_project_in_its_folder(tmp_path, monkeypatch):
    hub_dir = tmp_path / "hub"
    project(hub_dir, "sales", "Sales")
    project(hub_dir, "mkt", "Marketing")
    remote = bare(tmp_path / "remote.git")
    monkeypatch.setenv("EXUVIA_BACKUP_REMOTE", str(remote))
    monkeypatch.setenv("EXUVIA_BACKUP_DELAY", "0")
    monkeypatch.setenv("EXUVIA_BACKUP_MANAGE_URL", "https://host.example/backup")
    with TestClient(create_hub_app(hub_dir)) as c:
        load(c, "sales", "mkt")
        st = c.get("/api/admin/backup").json()
        assert not st["enabled"] and st["managed"] and st["remote"] is None
        assert st["manage_url"] == "https://host.example/backup"
        assert {p["id"]: p["folder"] for p in st["projects"]} == {"sales": "sales", "mkt": "marketing"}
        # A host-managed hub: the remote is the host's.
        assert c.put("/api/admin/backup", json={"remote": "https://github.com/me/x.git"}).status_code == 400

        st = c.put("/api/admin/backup", json={"enabled": True}).json()
        assert st["enabled"] and st["pending"]
        until(
            lambda: c.get("/api/admin/backup").json()["last_ok_at"] is not None,
            detail=lambda: c.get("/api/admin/backup").json(),
        )
        assert files(remote) == ["marketing/exuvia.json", "marketing/nodes/nums.py", "sales/exuvia.json", "sales/nodes/nums.py"]
        st = c.get("/api/admin/backup").json()
        assert all(p["ok"] and p["folder_fixed"] for p in st["projects"]) and not st["pending"]
        assert c.patch("/api/admin/backup/projects/sales", json={"folder": "other"}).status_code == 400
        before = git(remote, "rev-parse", "exuvia")

        # A save: backed up after the delay (0 here), only that project.
        save(c, "sales", V2)
        until(lambda: git(remote, "rev-parse", "exuvia") != before)
        assert "[4, 5]" in git(remote, "show", "exuvia:sales/nodes/nums.py")
        subjects = git(remote, "log", "--format=%B", f"{before}..exuvia")
        assert "Exuvia-Prefix: sales" in subjects and "Exuvia-Prefix: marketing" not in subjects

        # Left out: not backed up.
        c.patch("/api/admin/backup/projects/mkt", json={"included": False})
        tip = git(remote, "rev-parse", "exuvia")
        save(c, "mkt", V2)
        until(lambda: not c.get("/api/admin/backup").json()["pending"])
        assert git(remote, "rev-parse", "exuvia") == tip

        # "Back up now" answers how it went.
        out = c.post("/api/admin/backup/run", json={"wait": True}).json()
        assert out["ok"] and [p["id"] for p in out["projects"]] == ["sales"]

        # The state a host reads to keep the hub up for a backup.
        state = c.get("/api/hub/state").json()
        assert state["backup_due_at"] is None and state["backing_up"] is False


def test_a_project_is_backed_up_before_it_is_deleted_and_kept_when_that_fails(tmp_path, monkeypatch):
    hub_dir = tmp_path / "hub"
    project(hub_dir, "sales", "Sales")
    project(hub_dir, "gone", "Gone")
    remote = bare(tmp_path / "remote.git")
    monkeypatch.setenv("EXUVIA_BACKUP_REMOTE", str(remote))
    monkeypatch.setenv("EXUVIA_BACKUP_DELAY", "3600")
    with TestClient(create_hub_app(hub_dir)) as c:
        load(c, "sales", "gone")
        c.put("/api/admin/backup", json={"enabled": True})
        assert c.post("/api/admin/backup/run", json={"wait": True}).json()["ok"]
        save(c, "gone", V2)  # not backed up yet: the delay is an hour
        assert "[1, 2, 3]" in git(remote, "show", "exuvia:gone/nodes/nums.py")
        assert c.delete("/api/projects/gone").status_code == 200
        assert "[4, 5]" in git(remote, "show", "exuvia:gone/nodes/nums.py"), "its last save went first"

        # Its folder stays its own: a new project of that name gets another.
        project(hub_dir, "gone2", "Gone")
        folders = {p["id"]: p["folder"] for p in c.get("/api/admin/backup").json()["projects"]}
        assert folders["gone2"] == "gone-2"

        # When the last backup fails, the project stays.
        remote.rename(tmp_path / "moved.git")  # the remote is gone
        save(c, "sales", V2)
        r = c.delete("/api/projects/sales")
        assert r.status_code == 409 and "last backup failed" in r.json()["detail"]
        assert (hub_dir / "sales" / "nodes").is_dir()
        st = c.get("/api/admin/backup").json()
        assert st["failures"] == 0, "a project's final backup is not the regular run"
        # Left out of the backup, it can go.
        c.patch("/api/admin/backup/projects/sales", json={"included": False})
        assert c.delete("/api/projects/sales").status_code == 200


def test_failures_back_off_and_say_so(tmp_path, monkeypatch):
    hub_dir = tmp_path / "hub"
    project(hub_dir, "sales", "Sales")
    monkeypatch.setenv("EXUVIA_BACKUP_REMOTE", str(tmp_path / "missing.git"))
    with TestClient(create_hub_app(hub_dir)) as c:
        load(c, "sales")
        c.put("/api/admin/backup", json={"enabled": True})
        backup = c.app.state.hub.backup
        # Switching it on runs it at once: the first failure.
        until(lambda: c.get("/api/admin/backup").json()["failures"] == 1)
        st = c.get("/api/admin/backup").json()
        assert st["pending"] and 200 < st["due_at"] - time.time() <= 300 and not st["attention"]
        for n in (2, 3):
            out = c.post("/api/admin/backup/run", json={"wait": True}).json()
            assert not out["ok"] and "sales" in out["error"]
            st = c.get("/api/admin/backup").json()
            assert st["failures"] == n and st["attention"] == (n >= 3)
        due = backup.store.state()["due_at"]
        assert due - time.time() > 1000, "the third failure waits 20 minutes"
        p = next(p for p in st["projects"] if p["id"] == "sales")
        assert p["ok"] is False and p["error"]


def test_a_token_is_sealed_and_reaches_git_only_as_a_header(tmp_path):
    hub_dir = tmp_path / "hub"
    project(hub_dir, "sales", "Sales")
    with TestClient(create_hub_app(hub_dir)) as c:
        st = c.put("/api/admin/backup", json={
            "remote": "https://git.example.com/me/backup.git", "token": "ghp_secretvalue", "branch": "code",
        }).json()
        assert st["token"] == "saved" and st["remote"] == "https://git.example.com/me/backup.git" and st["branch"] == "code"
        assert "ghp_secretvalue" not in str(st)
        backup = c.app.state.hub.backup
        stored = backup.store.settings()["token"]
        assert stored and "ghp_secretvalue" not in stored
        env = backup.git_env(backup.store.settings())
        assert env["GIT_CONFIG_KEY_0"] == "http.extraHeader"
        assert env["GIT_CONFIG_VALUE_0"] == "Authorization: Basic " + base64.b64encode(b"x-access-token:ghp_secretvalue").decode()
        assert not (hub_dir / ".exuvia" / "backup").exists() or not any(
            "ghp_secretvalue" in f.read_text(errors="ignore") for f in (hub_dir / ".exuvia" / "backup").rglob("*") if f.is_file()
        )
        # Switched on without a repository: refused.
        c.put("/api/admin/backup", json={"remote": ""})
        assert c.put("/api/admin/backup", json={"enabled": True}).status_code == 400
        st = c.delete("/api/admin/backup").json()
        assert st["token"] is None and not st["enabled"]


def test_the_whole_history_downloads_as_a_git_bundle(tmp_path):
    hub_dir = tmp_path / "hub"
    project(hub_dir, "sales", "Sales")
    project(hub_dir, "mkt", "Marketing")
    with TestClient(create_hub_app(hub_dir)) as c:
        save(c, "sales", V2)
        load(c, "mkt")
        r = c.get("/api/admin/backup/bundle")
        assert r.status_code == 200 and r.headers["content-type"] == "application/x-git-bundle"
    bundle = tmp_path / "code.bundle"
    bundle.write_bytes(r.content)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "-b", "exuvia", str(bundle), str(clone)], check=True)
    assert sorted(p.name for p in clone.iterdir() if p.name != ".git") == ["marketing", "sales"]
    assert "[4, 5]" in (clone / "sales" / "nodes" / "nums.py").read_text()


def test_scheduler_does_not_lose_a_poke_during_due_check():
    """A poke() that fires while Scheduler.due() is running in its worker thread
    must wake wait_for() immediately instead of waiting IDLE_CHECK_S."""
    import asyncio
    import threading

    from exuvia.backup import Scheduler

    async def go():
        due_entered = threading.Event()
        release_due = threading.Event()
        ran = asyncio.Event()
        armed = False

        class FakeTarget:
            async def run(self):
                ran.set()

            def label(self):
                return "fake"

            def failed(self, _message):
                pass

        target = FakeTarget()

        def due():
            if not due_entered.is_set():
                due_entered.set()
                release_due.wait(timeout=5.0)
                return []
            return [(target, time.time() - 1.0)] if armed else []

        sched = Scheduler(due)
        sched.start()
        try:
            # Wait until the first due() call is inside its worker thread, then mark
            # the target due and poke() BEFORE due() returns empty.
            assert await asyncio.to_thread(due_entered.wait, 5.0)
            armed = True
            sched.poke()
            release_due.set()
            await asyncio.wait_for(ran.wait(), timeout=2.0)
        finally:
            release_due.set()
            await sched.close()

    asyncio.run(go())


def test_save_during_run_sync_keeps_backup_pending(tmp_path, monkeypatch):
    """A mark_pending() call that arrives while _run_sync() is pushing must
    not be wiped out to due_at=None when the in-flight run succeeds."""
    hub_dir, remote = tmp_path / "hub", bare(tmp_path / "remote.git")
    project(hub_dir, "sales", "Sales")
    monkeypatch.setenv("EXUVIA_BACKUP_REMOTE", str(remote))
    monkeypatch.setenv("EXUVIA_BACKUP_DELAY", "60")
    with TestClient(create_hub_app(hub_dir)) as c:
        load(c, "sales")
        b = c.app.state.hub.backup
        # Keep the background scheduler idle so only our deterministic _run_sync runs.
        monkeypatch.setattr(b, "poke", lambda: None)
        b.configure(enabled=True)
        orig_one = b._one
        injected = {"done": False}

        def spy_one(*args, **kwargs):
            res = orig_one(*args, **kwargs)
            if not injected["done"]:
                injected["done"] = True
                # Simulate a new save arriving while this backup run is in progress.
                b.mark_pending()
            return res

        monkeypatch.setattr(b, "_one", spy_one)
        outcome = b._run_sync(None, False)
        assert outcome.ok
        assert injected["done"] is True
        # Pending state MUST remain scheduled instead of being cleared to None!
        assert b.due_at() is not None


def test_batched_session_preserves_isolation_tags_and_push_failure_recovery(tmp_path, monkeypatch):
    """Sharing one MirrorSession across projects still isolates per-project
    errors, pushes code tags, recovers after cache deletion, and records
    staged projects as failed when the final push fails."""
    hub_dir, remote = tmp_path / "hub", bare(tmp_path / "remote.git")
    project(hub_dir, "sales", "Sales")
    project(hub_dir, "mkt", "Marketing")
    monkeypatch.setenv("EXUVIA_BACKUP_REMOTE", str(remote))
    monkeypatch.setenv("EXUVIA_BACKUP_DELAY", "3600")
    with TestClient(create_hub_app(hub_dir)) as c:
        load(c, "sales", "mkt")
        b = c.app.state.hub.backup
        monkeypatch.setattr(b, "poke", lambda: None)
        b.configure(enabled=True)

        # Tag both projects and push together in one batched session.
        c.portal.call(c.app.state.hub.get, "sales").ws.create_tag("v1")
        c.portal.call(c.app.state.hub.get, "mkt").ws.create_tag("v1")
        out = b._run_sync(None, False)
        assert out.ok
        assert git(remote, "rev-parse", "sales/v1^{commit}")
        assert git(remote, "rev-parse", "marketing/v1^{commit}")

        # Delete local cache and push updates for both projects (shallow fetch + deepen).
        rmtree(b.work)
        assert not b.work.exists()
        save(c, "sales", V2)
        save(c, "mkt", V2)
        out = b._run_sync(None, False)
        assert out.ok
        assert "[4, 5]" in git(remote, "show", "exuvia:sales/nodes/nums.py")
        assert "[4, 5]" in git(remote, "show", "exuvia:marketing/nodes/nums.py")

        # Hand-edit sales/ on the remote: sales fails, but mkt still succeeds in the same run.
        clone = tmp_path / "clone"
        subprocess.run(["git", "clone", "-q", "-b", "exuvia", str(remote), str(clone)], check=True)
        (clone / "sales" / "nodes" / "nums.py").write_text("x = 99\n", encoding="utf-8")
        git(clone, "-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-qam", "hand edit")
        git(clone, "push", "-q", "origin", "exuvia")
        save(c, "sales", V1)
        save(c, "mkt", V1)
        out = b._run_sync(None, False)
        assert not out.ok
        by_id = {p["id"]: p for p in out.projects}
        assert not by_id["sales"]["ok"] and "did not make" in by_id["sales"]["error"]
        assert by_id["mkt"]["ok"]
        assert "[1, 2, 3]" in git(remote, "show", "exuvia:marketing/nodes/nums.py")

        # If the final push fails after commits are staged, mkt is recorded ok=False (not ok=True)
        # and succeeds on the next run once the remote accepts pushes again.
        c.patch("/api/admin/backup/projects/sales", json={"included": False})
        save(c, "mkt", V2)
        from exuvia.mirror import MirrorError, MirrorSession

        orig_flush = MirrorSession.flush
        monkeypatch.setattr(MirrorSession, "flush", lambda self: (_ for _ in ()).throw(MirrorError("git push failed: denied")))
        out = b._run_sync(None, False)
        assert not out.ok and "denied" in (out.error or "")
        rows = b.store.projects()
        assert rows["mkt"]["ok"] == 0 and "denied" in (rows["mkt"]["error"] or "")

        monkeypatch.setattr(MirrorSession, "flush", orig_flush)
        out = b._run_sync(None, False)
        assert out.ok
        assert "[4, 5]" in git(remote, "show", "exuvia:marketing/nodes/nums.py")


def test_rmtree_and_cache_recovery_remove_readonly_git_objects(tmp_path, monkeypatch):
    """#895: Read-only git object files (standard on Windows) do not break cache
    deletion or _open_cache recovery when HEAD is missing."""
    hub_dir, remote = tmp_path / "hub", bare(tmp_path / "remote.git")
    project(hub_dir, "sales", "Sales")
    monkeypatch.setenv("EXUVIA_BACKUP_REMOTE", str(remote))
    monkeypatch.setenv("EXUVIA_BACKUP_DELAY", "3600")
    with TestClient(create_hub_app(hub_dir)) as c:
        load(c, "sales")
        b = c.app.state.hub.backup
        monkeypatch.setattr(b, "poke", lambda: None)
        b.configure(enabled=True)
        out = b._run_sync(None, False)
        assert out.ok

        # Corrupt the cached bare repo by removing HEAD while read-only git objects remain.
        repos = list(b.work.glob("*.git"))
        assert len(repos) == 1
        repo = repos[0]
        obj_files = [p for p in (repo / "objects").rglob("*") if p.is_file()]
        assert obj_files
        for p in obj_files:
            p.chmod(0o444)
        (repo / "HEAD").unlink()

        # _open_cache must wipe the broken repo (including read-only objects) and re-initialize it.
        reopened, fresh = b._open_cache(str(remote), "exuvia")
        assert reopened == repo and fresh is True and (repo / "HEAD").is_file()

        # rmtree must also remove a tree with read-only files cleanly.
        rmtree(b.work)
        assert not b.work.exists()
