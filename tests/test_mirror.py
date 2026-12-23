"""`exuvia mirror`: code revisions as git commits, pushed with the user's own git."""

import json
import os
import shutil
import socket
import subprocess
import sys
import threading
import time

import pytest
from fastapi.testclient import TestClient

from exuvia.mirror import LocalSource, MirrorError, RemoteSource, github_remote, mirror
from exuvia.server import create_app
from exuvia.workspace import Workspace, acting_as

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="needs git")

TOKEN = "mirror-test-token"
V1 = "import exuvia\n\n\n@exuvia.node()\ndef nums():\n    return [1, 2, 3]\n"
V2 = V1.replace("[1, 2, 3]", "[4, 5]")


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=True).stdout.strip()


def project(root):
    (root / "nodes").mkdir(parents=True)
    (root / "nodes" / "nums.py").write_text(V1, encoding="utf-8")
    (root / "exuvia.json").write_text('{"name": "p"}\n', encoding="utf-8")
    return Workspace(root)


def save(ws, name, source, origin="agent"):
    with acting_as(origin):
        ws.project.write_node(name, source, "python")
        ws.reload()


def log(dest, branch="exuvia"):
    """(author name, author email, subject, files at that commit) oldest first."""
    out = []
    for line in git(dest, "log", "--reverse", "--format=%H%x00%an%x00%ae%x00%s", branch).splitlines():
        sha, name, email, subject = line.split("\0")
        out.append((name, email, subject, sorted(git(dest, "ls-tree", "-r", "--name-only", sha).splitlines())))
    return out


def test_the_api_pages_through_revisions_oldest_first(tmp_path):
    ws = project(tmp_path)
    save(ws, "nums", V2)
    save(ws, "more", V1)
    with TestClient(create_app(tmp_path)) as c:
        newest_first = c.get("/api/code/revisions").json()
        everything = c.get("/api/code/revisions", params={"after": ""}).json()
        assert [r["id"] for r in everything] == [r["id"] for r in reversed(newest_first)]
        assert {"path", "hash", "origin", "author", "saved_at", "view"} <= set(everything[0])
        page = c.get("/api/code/revisions", params={"after": "", "limit": 2}).json()
        rest = c.get("/api/code/revisions", params={"after": page[-1]["id"]}).json()
        assert page + rest == everything
        assert c.get("/api/code/revisions", params={"after": everything[-1]["id"]}).json() == []
        assert c.get("/api/code/revisions", params={"after": "nope"}).status_code == 404
        assert c.get("/api/code/revisions", params={"after": "", "node": "nums"}).status_code == 400


def test_each_save_is_a_commit_and_a_rerun_carries_on(tmp_path):
    ws = project(tmp_path / "p")
    save(ws, "nums", V2, origin="agent")
    save(ws, "more", V1, origin="ui")
    (tmp_path / "p" / "nodes" / "more.py").unlink()  # deleted in an editor
    with acting_as("file"):
        ws.reload()
    dest = tmp_path / "mirror"

    done = mirror(LocalSource(tmp_path / "p"), dest)
    # The load recorded two files at once: one commit. Then one per save.
    assert done["commits"] == 4 and not done["pushed"]
    commits = log(dest)
    assert commits[0] == ("load", "load@exuvia.invalid", "load: 2 files", ["exuvia.json", "nodes/nums.py"])
    assert commits[1][:3] == ("agent", "agent@exuvia.invalid", "agent: nodes/nums.py")
    assert commits[2][2:] == ("ui: nodes/more.py", ["exuvia.json", "nodes/more.py", "nodes/nums.py"])
    assert commits[3][2:] == ("file: delete nodes/more.py", ["exuvia.json", "nodes/nums.py"])
    # A fresh folder gets the branch checked out, files and all, with the text exactly as saved.
    assert git(dest, "symbolic-ref", "HEAD") == "refs/heads/exuvia"
    assert git(dest, "show", "exuvia:nodes/nums.py") + "\n" == V2
    assert (dest / "nodes" / "nums.py").is_file()
    body = git(dest, "log", "-1", "--format=%B")
    revs = ws.code_revisions()
    assert f"Exuvia-Revision: {revs[0]['id']}" in body and "Exuvia-Origin: file" in body

    tip = done["tip"]
    again = mirror(LocalSource(tmp_path / "p"), dest)
    assert again == {
        "commits": 0, "tip": tip, "revision": revs[0]["id"], "prefix": None, "pushed": False, "remote": None,
        "tags": 0, "tags_pushed": 0,
    }

    save(ws, "nums", V1, origin="restore")
    more = mirror(LocalSource(tmp_path / "p"), dest)
    assert more["commits"] == 1 and git(dest, "rev-parse", "exuvia~1") == tip
    assert (dest / "nodes" / "nums.py").read_text(encoding="utf-8").replace("\r\n", "\n") == V1

    # The same history mirrored again from nothing gives the same commits.
    assert mirror(LocalSource(tmp_path / "p"), tmp_path / "again")["tip"] == more["tip"]


def test_a_signed_in_author_is_the_commit_author(tmp_path):
    ws = project(tmp_path / "p")
    from exuvia.project import _hash

    ws.store.record_code(
        [("nodes/nums.py", "nums", None, _hash(V2), V2), ("lib/x.py", None, None, _hash("X = 1\n"), "X = 1\n")],
        "ui", author="Ada <Lovelace>", author_user="u/1 2",
    )
    mirror(LocalSource(tmp_path / "p"), tmp_path / "m")
    name, email, subject, files = log(tmp_path / "m")[-1]
    assert (name, email, subject) == ("Ada Lovelace", "u-1-2@exuvia.invalid", "ui: 2 files")
    assert "- lib/x.py" in git(tmp_path / "m", "log", "-1", "--format=%B")


def test_pushing_to_a_remote_and_picking_up_from_it(tmp_path):
    ws = project(tmp_path / "p")
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))

    first = mirror(LocalSource(tmp_path / "p"), tmp_path / "a", remote=str(remote))
    assert first["pushed"] and git(remote, "rev-parse", "exuvia") == first["tip"]

    # Another machine (or a CI job with a fresh checkout) carries on from the remote's branch.
    save(ws, "nums", V2)
    second = mirror(LocalSource(tmp_path / "p"), tmp_path / "b", remote=str(remote))
    assert second["commits"] == 1 and second["pushed"]
    assert git(remote, "rev-parse", "exuvia~1") == first["tip"]
    # The first folder is behind the remote: it fast-forwards and sends nothing new.
    assert mirror(LocalSource(tmp_path / "p"), tmp_path / "a", remote=str(remote)) == {
        "commits": 0, "tip": second["tip"], "revision": ws.code_revisions(limit=1)[0]["id"], "prefix": None,
        "pushed": False, "remote": str(remote), "tags": 0, "tags_pushed": 0,
    }

    # Someone commits to the branch by hand: the mirror stops rather than overwrite it.
    b = tmp_path / "b"
    (b / "notes.txt").write_text("hand edit\n", encoding="utf-8")
    git(b, "add", "notes.txt")
    git(b, "-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-qm", "hand edit")
    git(b, "push", "-q", str(remote), "exuvia")
    save(ws, "nums", V1)
    with pytest.raises(MirrorError, match="not made by exuvia mirror"):
        mirror(LocalSource(tmp_path / "p"), tmp_path / "c", remote=str(remote))
    with pytest.raises(MirrorError, match="not made by exuvia mirror"):
        mirror(LocalSource(tmp_path / "p"), tmp_path / "a", remote=str(remote))
    a = tmp_path / "a"
    git(a, "-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-q", "--allow-empty", "-m", "local edit")
    with pytest.raises(MirrorError, match="different ways"):
        mirror(LocalSource(tmp_path / "p"), a, remote=str(remote))


def test_code_tags_become_annotated_git_tags(tmp_path):
    ws = project(tmp_path / "p")
    ws.create_tag("v1", "first cut")
    save(ws, "nums", V2)
    save(ws, "more", V1)
    ws.create_tag("v2")
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))

    done = mirror(LocalSource(tmp_path / "p"), tmp_path / "m", remote=str(remote))
    m = tmp_path / "m"
    assert (done["tags"], done["tags_pushed"]) == (2, 2)
    # v1 is on the load's commit, v2 on the latest save's.
    assert git(m, "rev-parse", "v1^{commit}") == git(m, "rev-parse", "exuvia~2")
    assert git(m, "rev-parse", "v2^{commit}") == done["tip"]
    assert git(m, "cat-file", "-t", "v1") == "tag"
    assert git(m, "show", "v1:nodes/nums.py") + "\n" == V1
    body = git(m, "tag", "-l", "--format=%(contents)", "v1")
    assert body.startswith("first cut") and f"Exuvia-Revision: {ws.store.code_tag('v1')['revision']}" in body
    assert git(remote, "rev-parse", "v1^{commit}") == git(m, "rev-parse", "v1^{commit}")

    # Again: nothing new. From scratch elsewhere: the very same tag objects.
    assert mirror(LocalSource(tmp_path / "p"), m, remote=str(remote))["tags"] == 0
    again = mirror(LocalSource(tmp_path / "p"), tmp_path / "n")
    assert again["tags"] == 2 and git(tmp_path / "n", "rev-parse", "v1") == git(m, "rev-parse", "v1")

    # A tag deleted and made again elsewhere is left alone in git, with a line saying so.
    ws.delete_tag("v1")
    ws.create_tag("v1")
    lines: list[str] = []
    out = mirror(LocalSource(tmp_path / "p"), m, remote=str(remote), log=lines.append)
    assert out["tags"] == 0 and any("tag v1" in line for line in lines)
    assert git(m, "rev-parse", "v1^{commit}") == git(m, "rev-parse", "exuvia~2")


def test_refusals(tmp_path):
    project(tmp_path / "p")
    other = tmp_path / "other"
    project(other)
    mirror(LocalSource(tmp_path / "p"), tmp_path / "m")
    with pytest.raises(MirrorError, match="does not have"):
        mirror(LocalSource(other), tmp_path / "m")
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "x").write_text("x", encoding="utf-8")
    with pytest.raises(MirrorError, match="not empty"):
        mirror(LocalSource(tmp_path / "p"), tmp_path / "full")
    with pytest.raises(MirrorError, match="inside the git repository"):
        mirror(LocalSource(tmp_path / "p"), tmp_path / "m" / "nodes")
    with pytest.raises(MirrorError, match="not an exuvia project"):
        LocalSource(tmp_path / "full")
    with pytest.raises(MirrorError, match="not a branch name"):
        mirror(LocalSource(tmp_path / "p"), tmp_path / "m", branch="-x")


def test_several_projects_share_a_branch_under_prefixes(tmp_path):
    sales, marketing = project(tmp_path / "sales"), project(tmp_path / "marketing")
    save(sales, "nums", V2)
    sales.create_tag("v1")
    marketing.create_tag("v1")
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    # The repository's default branch holds a workflow; the projects go on it too, each in its folder.
    seed = tmp_path / "seed"
    git(tmp_path, "init", "-q", "-b", "main", str(seed))
    (seed / ".github").mkdir()
    (seed / ".github" / "mirror.yml").write_text("on: push\n", encoding="utf-8")
    git(seed, "add", ".")
    git(seed, "-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-qm", "workflow")
    git(seed, "push", "-q", str(remote), "main")

    m = tmp_path / "m"
    a = mirror(LocalSource(tmp_path / "sales"), m, branch="main", remote=str(remote), prefix="sales/")
    b = mirror(LocalSource(tmp_path / "marketing"), m, branch="main", remote=str(remote), prefix="marketing")
    assert (a["commits"], b["commits"]) == (2, 1) and a["pushed"] and b["pushed"]
    files = git(remote, "ls-tree", "-r", "--name-only", "main").splitlines()
    assert sorted(files) == [
        ".github/mirror.yml", "marketing/exuvia.json", "marketing/nodes/nums.py", "sales/exuvia.json", "sales/nodes/nums.py",
    ]
    assert git(remote, "show", "main:sales/nodes/nums.py") + "\n" == V2
    assert git(remote, "show", "main:marketing/nodes/nums.py") + "\n" == V1
    body = git(remote, "log", "-1", "--format=%B", "main")
    assert body.startswith("load: 2 files") and "- marketing/nodes/nums.py" in body and "Exuvia-Prefix: marketing" in body
    # The same tag name in each project: one git tag per folder.
    assert git(remote, "rev-parse", "sales/v1^{commit}") == git(m, "rev-parse", "main~1")
    assert git(remote, "rev-parse", "marketing/v1^{commit}") == b["tip"]
    assert (a["tags"], b["tags"]) == (1, 1)

    # Each carries on from its own last commit, past the other's and past commits outside its folder.
    (m / "README.md").write_text("projects\n", encoding="utf-8")
    git(m, "add", "README.md")
    git(m, "-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-qm", "readme")
    save(sales, "nums", V1)
    again = mirror(LocalSource(tmp_path / "sales"), tmp_path / "fresh", branch="main", remote=str(remote), prefix="sales")
    assert again["commits"] == 1 and again["pushed"]
    assert mirror(LocalSource(tmp_path / "marketing"), m, branch="main", prefix="marketing")["commits"] == 0
    assert mirror(LocalSource(tmp_path / "marketing"), tmp_path / "fresh", branch="main", prefix="marketing")["commits"] == 0

    # A project on its own, from scratch, under the same folder: the same file contents and messages.
    alone = mirror(LocalSource(tmp_path / "marketing"), tmp_path / "alone", prefix="marketing")
    assert git(tmp_path / "alone", "rev-parse", f"{alone['tip']}^{{tree}}:marketing") == git(
        remote, "rev-parse", "main:marketing"
    )

    # The branch without --prefix is refused, rather than read as one project's mirror.
    with pytest.raises(MirrorError, match="pass --prefix"):
        mirror(LocalSource(tmp_path / "marketing"), tmp_path / "fresh", branch="main")
    # Another project under a folder that already holds one: refused.
    with pytest.raises(MirrorError, match="does not have"):
        mirror(LocalSource(tmp_path / "marketing"), tmp_path / "fresh", branch="main", prefix="sales")
    # A hand edit inside a project's folder stops that project, and only that one.
    f = tmp_path / "fresh"
    (f / "sales" / "nodes" / "nums.py").write_text("x = 1\n", encoding="utf-8")
    git(f, "-c", "user.name=x", "-c", "user.email=x@example.com", "commit", "-qam", "hand edit")
    save(sales, "nums", V2)
    save(marketing, "nums", V2)
    with pytest.raises(MirrorError, match="did not make"):
        mirror(LocalSource(tmp_path / "sales"), f, branch="main", prefix="sales")
    assert mirror(LocalSource(tmp_path / "marketing"), f, branch="main", prefix="marketing")["commits"] == 1

    # A CI job's shallow checkout of the branch carries on as well.
    save(marketing, "more", V1)
    ci = tmp_path / "ci"
    git(tmp_path, "clone", "-q", "--depth", "1", "--branch", "main", f"file://{remote}", str(ci))
    assert git(ci, "rev-parse", "--is-shallow-repository") == "true"
    out = mirror(LocalSource(tmp_path / "marketing"), ci, branch="main", remote="origin", prefix="marketing")
    assert out["commits"] == 2 and out["pushed"] and (ci / "marketing" / "nodes" / "more.py").is_file()

    for bad in ("", "/", "../x", "a/../b", "-x", ".git", "a b", "x.lock"):
        with pytest.raises(MirrorError, match="--prefix takes"):
            mirror(LocalSource(tmp_path / "sales"), tmp_path / "bad", prefix=bad)


def test_github_through_gh(tmp_path):
    calls = []

    def fake(created, proto):
        def run(*args):
            calls.append(args)
            if args[:2] == ("repo", "view"):
                if not created:
                    return subprocess.CompletedProcess(args, 1, "", "GraphQL: Could not resolve to a Repository")
                return subprocess.CompletedProcess(
                    args, 0, json.dumps({"url": "https://github.com/me/code", "sshUrl": "git@github.com:me/code.git"}), ""
                )
            if args[:2] == ("repo", "create"):
                created.append(True)
                return subprocess.CompletedProcess(args, 0, "", "")
            if args[:2] == ("config", "get"):
                return subprocess.CompletedProcess(args, 0, proto + "\n", "")
            raise AssertionError(args)

        return run

    assert github_remote("me/code", fake([True], "https")) == "https://github.com/me/code.git"
    assert not any(c[:2] == ("repo", "create") for c in calls)
    assert github_remote("me/code", fake([], "ssh")) == "git@github.com:me/code.git"
    assert ("repo", "create", "me/code", "--private", "--description", "Code history mirrored from exuvia") in calls
    with pytest.raises(MirrorError, match="owner/name"):
        github_remote("not a repo", fake([True], "https"))


@pytest.fixture
def served(tmp_path, monkeypatch):
    import uvicorn

    monkeypatch.setenv("EXUVIA_API_TOKEN", TOKEN)
    ws = project(tmp_path / "p")
    save(ws, "nums", V2)
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(tmp_path / "p"), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert time.monotonic() < deadline
        time.sleep(0.05)
    monkeypatch.delenv("EXUVIA_API_TOKEN")
    yield f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=10)


def test_mirroring_a_served_project_from_the_command_line(served, tmp_path):
    with pytest.raises(MirrorError, match="needs a token"):
        mirror(RemoteSource(served), tmp_path / "x")
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    cmd = [sys.executable, "-m", "exuvia.cli", "mirror", str(tmp_path / "m"), "--url", served, "--remote", str(remote)]
    env = {**os.environ, "EXUVIA_API_TOKEN": TOKEN}
    out = subprocess.run(cmd, capture_output=True, text=True, env=env)
    assert out.returncode == 0, out.stderr
    assert out.stdout.startswith("2 new commits on exuvia at ") and ", pushed to " in out.stdout
    assert git(remote, "show", "exuvia:nodes/nums.py") + "\n" == V2
    # The hash shown is the branch's tip, next to the branch's name.
    assert out.stdout.startswith(f"2 new commits on exuvia at {git(remote, 'rev-parse', 'exuvia')[:12]} in ")
    # The same history read over HTTP and from the folder makes the same commits.
    assert mirror(LocalSource(tmp_path / "p"), tmp_path / "local")["tip"] == git(remote, "rev-parse", "exuvia")

    out = subprocess.run(cmd, capture_output=True, text=True, env=env)
    assert out.returncode == 0 and "is up to date" in out.stdout
    out = subprocess.run(cmd + ["--github", "me/x"], capture_output=True, text=True, env=env)
    assert out.returncode == 1 and "not both" in out.stderr


def test_a_fresh_repository_fetches_only_what_it_needs(tmp_path, monkeypatch):
    sales, marketing = project(tmp_path / "sales"), project(tmp_path / "marketing")
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    first_sales = LocalSource(tmp_path / "sales").revisions_after(None)[0]["id"]
    m = tmp_path / "m"
    mirror(LocalSource(tmp_path / "sales"), m, remote=str(remote), prefix="sales")
    sales.create_tag("v1")
    # Distinct saved_at per save so all 30 become separate commits in one fast-import push
    # instead of spawning 30 full git mirror round-trips (which timed out on Windows, #537).
    base_time = time.time()
    for i in range(30):
        monkeypatch.setattr("exuvia.store.time.time", lambda t=base_time + (i + 1) * 0.01: t)
        save(sales, "nums", V1.replace("[1, 2, 3]", f"[{i}]"))
    monkeypatch.undo()
    mirror(LocalSource(tmp_path / "sales"), m, remote=str(remote), prefix="sales")
    mirror(LocalSource(tmp_path / "marketing"), m, remote=str(remote), prefix="marketing")
    total = int(git(remote, "rev-list", "--count", "exuvia"))
    assert total == 32

    # A new save, mirrored by a job with an empty repository (a CI job, a container):
    # it fetches the branch's tip, then deeper only until it finds sales' last commit.
    monkeypatch.setattr("exuvia.store.time.time", lambda: base_time + 1.0)
    save(sales, "nums", V2)
    monkeypatch.undo()
    before = git(remote, "rev-parse", "exuvia")
    fresh = tmp_path / "fresh"
    out = mirror(LocalSource(tmp_path / "sales"), fresh, remote=str(remote), prefix="sales")
    assert out["commits"] == 1 and out["pushed"] and out["tags"] == 0
    assert git(remote, "rev-parse", "exuvia~1") == before
    assert git(remote, "show", "exuvia:sales/nodes/nums.py") + "\n" == V2
    assert git(fresh, "rev-parse", "--is-shallow-repository") == "true"
    assert int(git(fresh, "rev-list", "--count", "exuvia")) < total
    # The commit is the very one a whole copy of the history would have made.
    whole = tmp_path / "whole"
    git(tmp_path, "clone", "-q", "--bare", "--branch", "exuvia", f"file://{remote}", str(whole))
    git(whole, "update-ref", "refs/heads/exuvia", before)
    assert mirror(LocalSource(tmp_path / "sales"), whole, prefix="sales")["tip"] == out["tip"]

    # A project mirrored for the first time reads the whole history (it has no last commit to find).
    save(marketing, "more", V1)
    other = mirror(LocalSource(tmp_path / "marketing"), tmp_path / "fresh2", remote=str(remote), prefix="marketing")
    assert other["commits"] == 1 and other["pushed"]
    project(tmp_path / "newcomer")
    new = mirror(LocalSource(tmp_path / "newcomer"), tmp_path / "fresh3", remote=str(remote), prefix="newcomer")
    assert new["commits"] == 1 and git(tmp_path / "fresh3", "rev-parse", "--is-shallow-repository") == "false"

    # A tag on an old save, made after it was mirrored: the rest of the history is fetched for it.
    sales.create_tag("old", None, first_sales)
    lines: list[str] = []
    tagged = mirror(LocalSource(tmp_path / "sales"), tmp_path / "fresh4", remote=str(remote), prefix="sales", log=lines.append)
    assert (tagged["commits"], tagged["tags"], tagged["tags_pushed"]) == (0, 2, 1)
    assert git(remote, "rev-parse", "sales/old^{commit}") == git(remote, "rev-list", "--reverse", "exuvia").split()[0]
    # Tags already on the remote need nothing more: the job stays shallow and says nothing about them.
    lines.clear()
    again = mirror(LocalSource(tmp_path / "sales"), tmp_path / "fresh5", remote=str(remote), prefix="sales", log=lines.append)
    assert (again["commits"], again["tags"], again["tags_pushed"]) == (0, 0, 0) and not lines
    assert git(tmp_path / "fresh5", "rev-parse", "--is-shallow-repository") == "true"
    # What it found there is sales' last revision, though the branch's tip is another project's.
    assert again["revision"] == newest(sales) and again["prefix"] == "sales"


# -- `exuvia mirror --json`, for scripts that run it ----------------------------------------
EMPTY = {"commits": 0, "tip": None, "revision": None, "prefix": None, "pushed": False, "remote": None,
         "tags": 0, "tags_pushed": 0}


def mirror_json(*args, env=None):
    """`exuvia mirror ARGS --json` as a script runs it: (exit code, the JSON
    it printed, stderr). Its stdout is that one line and nothing else."""
    cmd = [sys.executable, "-m", "exuvia.cli", "mirror", *map(str, args), "--json"]
    out = subprocess.run(cmd, capture_output=True, text=True, env=env)
    assert out.stdout.count("\n") == 1 and out.stdout.endswith("\n"), (out.stdout, out.stderr)
    return out.returncode, json.loads(out.stdout), out.stderr


def newest(ws):
    return ws.code_revisions(limit=1)[0]["id"]


def trailer(dest, ref="exuvia"):
    return git(dest, "log", "-1", "--format=%(trailers:key=Exuvia-Revision,valueonly)", ref).split()[-1]


def test_json_says_what_a_run_did(tmp_path):
    ws = project(tmp_path / "p")
    save(ws, "nums", V2)
    ws.create_tag("v1")
    dest = tmp_path / "m"
    code, done, _ = mirror_json(dest, "--project", tmp_path / "p")
    assert code == 0 and done == {
        **EMPTY, "commits": 2, "tip": git(dest, "rev-parse", "exuvia"), "revision": newest(ws), "tags": 1,
    }
    # The revision is the one the branch's last commit carries: no need to read it from git.
    assert trailer(dest) == done["revision"]

    # Nothing new: the same tip and revision, and no commits.
    code, again, _ = mirror_json(dest, "--project", tmp_path / "p")
    assert code == 0 and again == {**done, "commits": 0, "tags": 0}

    save(ws, "nums", V1)
    code, more, _ = mirror_json(dest, "--project", tmp_path / "p")
    assert code == 0 and more["commits"] == 1 and more["revision"] == newest(ws) == trailer(dest)
    assert more["revision"] != done["revision"]


def test_json_with_a_prefix_is_that_projects_revision(tmp_path):
    sales, marketing = project(tmp_path / "sales"), project(tmp_path / "marketing")
    save(sales, "nums", V2)
    m = tmp_path / "m"
    code, first, _ = mirror_json(m, "--project", tmp_path / "sales", "--prefix", "sales/")
    assert code == 0 and first["prefix"] == "sales" and first["commits"] == 2 and first["revision"] == newest(sales)
    code, other, _ = mirror_json(m, "--project", tmp_path / "marketing", "--prefix", "marketing")
    assert code == 0 and other["prefix"] == "marketing" and other["revision"] == newest(marketing)
    # sales again: nothing new; the branch's tip is marketing's commit, but the revision is still sales' own.
    code, again, _ = mirror_json(m, "--project", tmp_path / "sales", "--prefix", "sales")
    assert code == 0 and again == {**first, "commits": 0, "tip": other["tip"]}
    assert trailer(m) == other["revision"] != again["revision"]


def test_json_when_there_is_nothing_to_mirror(tmp_path):
    (tmp_path / "empty" / "nodes").mkdir(parents=True)  # never opened: no code revisions recorded
    code, done, _ = mirror_json(tmp_path / "m", "--project", tmp_path / "empty")
    assert code == 0 and done == EMPTY
    out = subprocess.run([sys.executable, "-m", "exuvia.cli", "mirror", str(tmp_path / "m2"), "--project",
                          str(tmp_path / "empty")], capture_output=True, text=True)
    assert out.returncode == 0 and out.stdout.startswith("nothing to mirror: ")
    # Under a folder of a branch that holds another project: the branch has a tip, the folder no revision.
    project(tmp_path / "sales")
    code, sales, _ = mirror_json(tmp_path / "m", "--project", tmp_path / "sales", "--prefix", "sales")
    assert code == 0 and sales["commits"] == 1
    code, done, _ = mirror_json(tmp_path / "m", "--project", tmp_path / "empty", "--prefix", "empty")
    assert code == 0 and done == {**EMPTY, "tip": sales["tip"], "prefix": "empty"}


def test_json_errors_are_one_line_too(tmp_path):
    ws = project(tmp_path / "p")
    code, err, stderr = mirror_json(tmp_path / "m", "--project", tmp_path / "p", "--url", "http://127.0.0.1:9")
    assert code == 1 and err == {"error": "give --url or --project, not both"}
    (tmp_path / "full").mkdir()
    (tmp_path / "full" / "x").write_text("x", encoding="utf-8")
    code, err, _ = mirror_json(tmp_path / "full", "--project", tmp_path / "p")
    assert code == 1 and list(err) == ["error"] and "is not a git repository and not empty" in err["error"]
    # A setting that stops the command before it starts.
    env = {**os.environ, "EXUVIA_API_TOKEN_FILE": str(tmp_path / "missing")}
    env.pop("EXUVIA_API_TOKEN", None)
    code, err, _ = mirror_json(tmp_path / "m", "--project", tmp_path / "p", env=env)
    assert code == 1 and err["error"].startswith("EXUVIA_API_TOKEN_FILE: cannot read ")
    # A line a run says along the way (a tag left out) goes to stderr, not into the JSON.
    save(ws, "nums", V2)
    ws.create_tag("v1")
    mirror(LocalSource(tmp_path / "p"), tmp_path / "t")
    git(tmp_path / "t", "tag", "-d", "v1")
    git(tmp_path / "t", "tag", "v1", "exuvia~1")
    code, done, stderr = mirror_json(tmp_path / "t", "--project", tmp_path / "p")
    assert code == 0 and done["tags"] == 0 and "tag v1: a git tag of that name is on another commit" in stderr


def test_json_says_an_unexpected_error_and_still_raises(tmp_path, monkeypatch, capsys):
    import exuvia.mirror
    from exuvia import cli

    project(tmp_path / "p")

    def broken(*args, **kw):
        raise RuntimeError("a bug")

    monkeypatch.setattr(exuvia.mirror, "mirror", broken)
    monkeypatch.setattr(sys, "argv", ["exuvia", "mirror", str(tmp_path / "m"), "--project", str(tmp_path / "p"), "--json"])
    with pytest.raises(RuntimeError, match="a bug"):
        cli.main()
    assert capsys.readouterr().out == '{"error": "RuntimeError: a bug"}\n'


def test_json_from_a_served_project_and_a_wrong_address(served, tmp_path):
    remote = tmp_path / "remote.git"
    git(tmp_path, "init", "-q", "--bare", str(remote))
    env = {**os.environ, "EXUVIA_API_TOKEN": TOKEN}
    code, done, _ = mirror_json(tmp_path / "m", "--url", served, "--remote", remote, env=env)
    assert code == 0 and done == {
        **EMPTY, "commits": 2, "tip": git(remote, "rev-parse", "exuvia"), "revision": trailer(remote),
        "pushed": True, "remote": str(remote),
    }
    code, again, _ = mirror_json(tmp_path / "m", "--url", served, "--remote", remote, env=env)
    assert code == 0 and again == {**done, "commits": 0, "pushed": False}

    # --url that is not the project's address: the error names the address it asked. (`exuvia serve`
    # answers it with a 404, or with its page when the UI is built: either way, not the project.)
    code, err, _ = mirror_json(tmp_path / "x", "--url", f"{served}/p/sales", env=env)
    assert code == 1 and f"{served}/p/sales: GET {served}/p/sales/api/code/revisions answered " in err["error"]
    assert err["error"].endswith(
        "--url is the project's address (<hub>/p/<project>, or an `exuvia serve` address), where exuvia mirror "
        "reads GET /api/code/revisions, /api/code/blobs/<hash> and /api/code/tags: a proxy in front of it must "
        "pass those on"
    )


class Proxy:
    """A proxy in front of a project's exuvia at https://proxy.example/p/sales
    that passes on only the paths given and answers the rest with its own
    404 page (or, with ``login``, a 200 sign-in page)."""

    URL = "https://proxy.example/p/sales"

    def __init__(self, client, passes, login=False, not_found=None):
        self.client, self.passes, self.login, self.not_found = client, passes, login, not_found

    def __call__(self, request):
        import httpx

        path = request.url.path.removeprefix("/p/sales")
        if not any(path.startswith(p) for p in self.passes):
            if self.login:
                return httpx.Response(200, text="<html>sign in</html>", headers={"content-type": "text/html; charset=utf-8"})
            if self.not_found is not None:  # an exuvia hub's own 404
                return httpx.Response(404, json=self.not_found)
            return httpx.Response(404, text="<html>Not Found</html>", headers={"content-type": "text/html"})
        r = self.client.get(path, params=dict(request.url.params))
        return httpx.Response(r.status_code, content=r.content, headers={"content-type": r.headers["content-type"]})

    def source(self):
        import httpx

        src = RemoteSource(self.URL, token="t")
        src.http = httpx.Client(base_url=self.URL, transport=httpx.MockTransport(self))
        return src


def test_a_proxy_that_does_not_pass_a_route_on_is_named(tmp_path):
    ws = project(tmp_path / "p")
    ws.create_tag("v1")
    with TestClient(create_app(tmp_path / "p")) as c:
        # Nothing passed on: the error names the address it asked, not only --url.
        with pytest.raises(MirrorError) as e:
            mirror(Proxy(c, []).source(), tmp_path / "x")
        assert str(e.value).startswith(
            f"no exuvia project at {Proxy.URL}: GET {Proxy.URL}/api/code/revisions answered 404. "
            "--url is the project's address"
        )
        with pytest.raises(MirrorError) as e:
            mirror(Proxy(c, [], not_found={"detail": "no project sales"}).source(), tmp_path / "x")
        assert str(e.value).startswith(
            f"no exuvia project at {Proxy.URL}: GET {Proxy.URL}/api/code/revisions answered 404 (no project sales). "
        )
        # Only the revisions: the first text it needs names the path it asked.
        with pytest.raises(MirrorError) as e:
            mirror(Proxy(c, ["/api/code/revisions"]).source(), tmp_path / "a")
        digests = {r["hash"] for r in ws.code_revisions()}
        message = str(e.value)
        assert message.startswith(f"{Proxy.URL} did not serve a saved version: GET {Proxy.URL}/api/code/blobs/")
        assert message.split("/api/code/blobs/")[1].split(" ")[0] in digests
        assert " answered 404. --url is the project's address" in message
        # Everything but the tags: mirrored, with a line saying why there are none.
        lines: list[str] = []
        done = mirror(Proxy(c, ["/api/code/revisions", "/api/code/blobs/"]).source(), tmp_path / "b", log=lines.append)
        assert done["commits"] == 1 and done["tags"] == 0
        assert lines == [
            f"tags: none mirrored: GET {Proxy.URL}/api/code/tags answered 404 "
            "(an exuvia from before tags, or a proxy that does not pass it on)"
        ]
        # Every route: the tag too.
        assert mirror(Proxy(c, ["/api/code/"]).source(), tmp_path / "c")["tags"] == 1
        # A sign-in page instead of the API.
        with pytest.raises(MirrorError, match=f"GET {Proxy.URL}/api/code/revisions answered 200 with text/html, not exuvia's JSON"):
            mirror(Proxy(c, [], login=True).source(), tmp_path / "d")
