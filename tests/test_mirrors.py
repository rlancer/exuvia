"""Each person mirrors the projects they pick to a repository of their own (exuvia/mirrors.py)."""

import base64
import os
import shutil
import subprocess
import time

import pytest
from fastapi.testclient import TestClient

from exuvia.backup import BackupError, check_remote, rmtree
from exuvia.db import close_shared
from exuvia.server import create_hub_app

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

NODE = "import exuvia\n\n\n@exuvia.node()\ndef nums():\n    return [1, 2, 3]\n"
NODE2 = NODE.replace("[1, 2, 3]", "[4, 5]")
ALICE = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
BOB = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}
CAROL = {"X-Forwarded-User": "carol", "X-Forwarded-Email": "carol@example.com"}


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH", "EXUVIA_DB", "EXUVIA_DB_SCOPE", "EXUVIA_BACKUP_REMOTE",
                 "EXUVIA_BACKUP_TOKEN", "EXUVIA_BACKUP_WORK", "EXUVIA_BACKUP_DELAY", "EXUVIA_MIRRORS",
                 "EXUVIA_MIRROR_REMOTE", "EXUVIA_MIRROR_MANAGE_URL", "EXUVIA_DEFAULT_ACCESS", "EXUVIA_ADMINS",
                 "EXUVIA_SHARING", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH_USER_HEADER", "EXUVIA_AUTH_EMAIL_HEADER",
                 "EXUVIA_AUTH_TRUSTED_PROXIES"):
        monkeypatch.delenv(name, raising=False)
    close_shared()
    yield
    close_shared()


@pytest.fixture
def people(monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "carol")


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def bare(path):
    subprocess.run(["git", "init", "-q", "--bare", "-b", "exuvia", str(path)], check=True)
    return path


def files(repo, ref="exuvia"):
    return sorted(git(repo, "ls-tree", "-r", "--name-only", ref).splitlines())


def until(check, timeout=40.0):
    end = time.time() + timeout
    while time.time() < end:
        if check():
            return
        time.sleep(0.1)
    raise AssertionError("timed out")


def make(c, who, pid, access=None):
    body = {"id": pid, **({"access": access} if access else {})}
    assert c.post("/api/projects", json=body, headers=who).status_code == 200
    assert c.put(f"/p/{pid}/api/nodes/nums", json={"source": NODE}, headers=who).status_code == 200


def settled(c, who):
    """No push of their mirror running or waiting."""
    st = c.get("/api/mirror", headers=who).json()
    return not st["running"] and not st["pending"]


def listed(status):
    return {p["id"]: (p["included"], p["owned"], p["allowed"]) for p in status["projects"]}


def test_a_mirror_is_https_only():
    assert check_remote("https://github.com/me/code.git", ssh=False) == "https://github.com/me/code.git"
    for bad in ("git@github.com:me/code.git", "ssh://git@github.com/me/code.git", "http://github.com/me/x.git", "/srv/x.git"):
        with pytest.raises(BackupError):
            check_remote(bad, ssh=False)


def test_each_person_mirrors_the_projects_they_can_edit(tmp_path, monkeypatch, people):
    remote = bare(tmp_path / "remote.git")
    monkeypatch.setenv("EXUVIA_MIRROR_REMOTE", str(remote))
    monkeypatch.setenv("EXUVIA_MIRROR_MANAGE_URL", "https://host.example/code")
    monkeypatch.setenv("EXUVIA_BACKUP_DELAY", "0")
    with TestClient(create_hub_app(tmp_path / "hub")) as c:
        make(c, ALICE, "a")  # view: others can open it, only Alice can change it
        make(c, BOB, "b", access="edit")  # anyone signed in can change it

        # Alice owns a (in from the start) and can edit b (hers to add).
        st = c.get("/api/mirror", headers=ALICE).json()
        assert listed(st) == {"a": (True, True, True), "b": (False, False, True)}
        assert st["managed"] and st["remote"] is None and st["branch"] == "exuvia" and not st["enabled"]
        assert st["manage_url"] == "https://host.example/code" and st["can_edit"]
        # Bob can only view a: not his to mirror.
        assert listed(c.get("/api/mirror", headers=BOB).json()) == {"b": (True, True, True)}
        r = c.patch("/api/mirror/projects/a", json={"included": True}, headers=BOB)
        assert r.status_code == 403 and "can edit" in r.json()["detail"]
        # The host picks where to and on what branch.
        assert c.put("/api/mirror", json={"remote": "https://github.com/a/x.git"}, headers=ALICE).status_code == 400
        assert c.put("/api/mirror", json={"branch": "main"}, headers=ALICE).status_code == 400

        c.patch("/api/mirror/projects/b", json={"included": True}, headers=ALICE)
        st = c.put("/api/mirror", json={"enabled": True}, headers=ALICE).json()
        assert st["enabled"] and st["pending"]
        until(lambda: c.get("/api/mirror", headers=ALICE).json()["last_ok_at"] is not None)
        assert files(remote) == ["a/nodes/nums.py", "b/nodes/nums.py"]
        # Bob's mirror is not on: it has no run of its own.
        assert c.get("/api/mirror", headers=BOB).json()["last_run_at"] is None

        # A save is mirrored after the delay (0 here).
        tip = git(remote, "rev-parse", "exuvia")
        assert c.put("/p/a/api/nodes/nums", json={"source": NODE2}, headers=ALICE).status_code == 200
        until(lambda: git(remote, "rev-parse", "exuvia") != tip and settled(c, ALICE))
        assert "[4, 5]" in git(remote, "show", "exuvia:a/nodes/nums.py")

        # Bob takes edit access away: Alice's mirror skips b from then on.
        assert c.patch("/api/projects/b/sharing", json={"general": "private"}, headers=BOB).status_code == 200
        st = c.get("/api/mirror", headers=ALICE).json()
        assert listed(st)["b"] == (True, False, False)
        c.put("/p/b/api/nodes/nums", json={"source": NODE2}, headers=BOB)
        out = c.post("/api/mirror/run", json={"wait": True}, headers=ALICE).json()
        assert out["ok"] and [p["id"] for p in out["projects"]] == ["a"]
        assert "[1, 2, 3]" in git(remote, "show", "exuvia:b/nodes/nums.py"), "b is no longer hers to mirror"

        # The state a host reads to keep the hub up for a push, and the admin's view.
        state = c.get("/api/hub/state", headers=CAROL).json()
        assert state["mirror_due_at"] is None and state["mirroring"] is False
        assert c.get("/api/admin/mirrors", headers=ALICE).status_code == 403
        [row] = c.get("/api/admin/mirrors", headers=CAROL).json()["mirrors"]
        assert row["name"] == "alice" and row["enabled"] and row["projects"] == 2 and row["managed"]


def test_a_token_is_sealed_and_git_uses_nothing_of_the_machine(tmp_path, people):
    with TestClient(create_hub_app(tmp_path / "hub")) as c:
        make(c, ALICE, "a")
        assert c.put("/api/mirror", json={"remote": "git@github.com:alice/code.git"}, headers=ALICE).status_code == 400
        st = c.put("/api/mirror", json={"remote": "https://github.com/alice/code.git", "branch": "mine"}, headers=ALICE).json()
        assert st["remote"] == "https://github.com/alice/code.git" and st["branch"] == "mine" and st["token"] is None
        # No token: nothing to push with (never the machine's own credentials).
        r = c.put("/api/mirror", json={"enabled": True}, headers=ALICE)
        assert r.status_code == 400 and "token" in r.json()["detail"]
        st = c.put("/api/mirror", json={"token": "ghp_alicesecret", "enabled": True}, headers=ALICE).json()
        assert st["enabled"] and st["token"] == "saved" and "ghp_alicesecret" not in str(st)
        # Bob's mirror is his own: none of Alice's settings.
        bob = c.get("/api/mirror", headers=BOB).json()
        assert bob["remote"] is None and bob["token"] is None and not bob["enabled"]

        m = c.app.state.hub.mirrors.of(c.get("/api/me", headers=ALICE).json()["user"]["uid"])
        settings = m.store.settings()
        assert "ghp_alicesecret" not in settings["token"]
        env = m.git_env(settings)
        assert env["GIT_CONFIG_NOSYSTEM"] == "1" and env["GIT_CONFIG_GLOBAL"] == os.devnull
        assert (env["GIT_CONFIG_KEY_0"], env["GIT_CONFIG_VALUE_0"]) == ("credential.helper", "")
        assert env["GIT_CONFIG_COUNT"] == "2" and env["GIT_CONFIG_KEY_1"] == "http.extraHeader"
        assert env["GIT_CONFIG_VALUE_1"] == "Authorization: Basic " + base64.b64encode(b"x-access-token:ghp_alicesecret").decode()

        st = c.delete("/api/mirror", headers=ALICE).json()
        assert st["token"] is None and not st["enabled"] and st["remote"] is None


def test_a_project_is_mirrored_before_it_is_deleted(tmp_path, monkeypatch, people):
    remote = bare(tmp_path / "remote.git")
    monkeypatch.setenv("EXUVIA_MIRROR_REMOTE", str(remote))
    monkeypatch.setenv("EXUVIA_BACKUP_DELAY", "3600")
    with TestClient(create_hub_app(tmp_path / "hub")) as c:
        make(c, ALICE, "a")
        make(c, ALICE, "shared", access="edit")
        c.put("/api/mirror", json={"enabled": True}, headers=ALICE)
        assert c.post("/api/mirror/run", json={"wait": True}, headers=ALICE).json()["ok"]
        c.put("/p/a/api/nodes/nums", json={"source": NODE2}, headers=ALICE)  # not mirrored yet: an hour away
        assert "[1, 2, 3]" in git(remote, "show", "exuvia:a/nodes/nums.py")
        assert c.delete("/api/projects/a", headers=ALICE).status_code == 200
        assert "[4, 5]" in git(remote, "show", "exuvia:a/nodes/nums.py"), "its last save went first"

        # Alice's own mirror failing keeps the project; leaving it out lets it go.
        remote.rename(tmp_path / "moved.git")
        c.put("/p/shared/api/nodes/nums", json={"source": NODE2}, headers=ALICE)
        r = c.delete("/api/projects/shared", headers=ALICE)
        assert r.status_code == 409 and "your mirror" in r.json()["detail"]
        c.patch("/api/mirror/projects/shared", json={"included": False}, headers=ALICE)

        # Bob mirrors it too, and his mirror fails: that does not keep it from Alice.
        c.patch("/api/mirror/projects/shared", json={"included": True}, headers=BOB)
        c.put("/api/mirror", json={"enabled": True}, headers=BOB)
        assert c.delete("/api/projects/shared", headers=ALICE).status_code == 200
        bob = c.get("/api/mirror", headers=BOB).json()
        assert "shared" not in listed(bob)


def test_the_operator_mirrors_everything_and_a_hub_can_turn_mirrors_off(tmp_path, monkeypatch):
    remote = bare(tmp_path / "remote.git")
    monkeypatch.setenv("EXUVIA_MIRROR_REMOTE", str(remote))
    with TestClient(create_hub_app(tmp_path / "hub")) as c:
        for pid in ("x", "y"):
            c.post("/api/projects", json={"id": pid})
            c.put(f"/p/{pid}/api/nodes/nums", json={"source": NODE})
        st = c.get("/api/mirror").json()
        assert st["user"] is None and listed(st) == {"x": (True, True, True), "y": (True, True, True)}
        c.put("/api/mirror", json={"enabled": True})
        out = c.post("/api/mirror/run", json={"wait": True}).json()
        assert out["ok"] and sorted(p["id"] for p in out["projects"]) == ["x", "y"]
        assert "x/nodes/nums.py" in files(remote)
        [row] = c.get("/api/admin/mirrors").json()["mirrors"]
        assert row["name"] == "the operator" and row["user"] is None

    monkeypatch.setenv("EXUVIA_MIRRORS", "off")
    close_shared()
    with TestClient(create_hub_app(tmp_path / "hub")) as c:
        assert c.get("/api/mirror").status_code == 404
        assert c.get("/api/admin/mirrors").json() == {"available": False, "mirrors": []}
        assert c.get("/api/hub/state").json()["mirror_due_at"] is None


def test_a_person_downloads_the_history_of_what_they_can_edit(tmp_path, people):
    with TestClient(create_hub_app(tmp_path / "hub")) as c:
        make(c, ALICE, "a")
        make(c, BOB, "b", access="edit")
        r = c.get("/api/mirror/bundle", headers=BOB)
        assert r.status_code == 200 and r.headers["content-type"] == "application/x-git-bundle"
    bundle = tmp_path / "code.bundle"
    bundle.write_bytes(r.content)
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "-b", "exuvia", str(bundle), str(clone)], check=True)
    assert sorted(p.name for p in clone.iterdir() if p.name != ".git") == ["b"], "only what Bob can edit"


def test_mirror_push_avoids_redundant_git_processes(tmp_path, monkeypatch, people):
    """Pushing two projects in one mirror run shares repo inspection, remote
    sync and push instead of spawning dozens of git subprocesses (#816)."""
    remote = bare(tmp_path / "remote.git")
    monkeypatch.setenv("EXUVIA_MIRROR_REMOTE", str(remote))
    monkeypatch.setenv("EXUVIA_BACKUP_DELAY", "3600")
    real_run = subprocess.run
    calls: list[list[str]] = []

    def spy_run(cmd, *args, **kwargs):
        if cmd and "git" in os.path.basename(str(cmd[0])).lower():
            calls.append([str(c) for c in cmd[1:]])
        return real_run(cmd, *args, **kwargs)

    with TestClient(create_hub_app(tmp_path / "hub")) as c:
        make(c, ALICE, "a")
        make(c, BOB, "b", access="edit")
        c.patch("/api/mirror/projects/b", json={"included": True}, headers=ALICE)
        c.put("/api/mirror", json={"enabled": True}, headers=ALICE)
        m = c.app.state.hub.mirrors.of(c.get("/api/me", headers=ALICE).json()["user"]["uid"])
        # Wait for the initial due-now background push or drive it deterministically via _run_sync.
        # Clear state & cache first so we measure a clean first push synchronously.
        until(lambda: settled(c, ALICE))
        rmtree(m.work, ignore_errors=True)
        remote_fresh = bare(tmp_path / "remote2.git")
        monkeypatch.setenv("EXUVIA_MIRROR_REMOTE", str(remote_fresh))
        m.store.clear_heads()

        monkeypatch.setattr(subprocess, "run", spy_run)
        calls.clear()
        first = m._run_sync(None, False)
        first_calls = list(calls)
        assert first.ok and sorted(p["id"] for p in first.projects) == ["a", "b"]
        # Was 36 git calls before #816; now 5 (init, ls-remote, 2x fast-import, push).
        assert len(first_calls) <= 10, f"too many git calls on first push ({len(first_calls)}): {first_calls}"

        # Unchanged run spawns no git subprocesses at all.
        calls.clear()
        noop = m._run_sync(None, False)
        assert noop.ok and noop.projects == []
        assert calls == []

        # Second push after editing one project: was 21 git calls before #816; now 6.
        monkeypatch.setattr(subprocess, "run", real_run)
        assert c.put("/p/a/api/nodes/nums", json={"source": NODE2}, headers=ALICE).status_code == 200
        monkeypatch.setattr(subprocess, "run", spy_run)
        calls.clear()
        second = m._run_sync(None, False)
        second_calls = list(calls)
        assert second.ok and [p["id"] for p in second.projects] == ["a"]
        assert len(second_calls) <= 10, f"too many git calls on second push ({len(second_calls)}): {second_calls}"

    assert files(remote_fresh) == ["a/nodes/nums.py", "b/nodes/nums.py"]
    assert "[4, 5]" in git(remote_fresh, "show", "exuvia:a/nodes/nums.py")

