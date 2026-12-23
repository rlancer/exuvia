"""`exuvia setup cloudflare`: the files that deploy a view with GitHub Actions and Cloudflare Workers."""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

from exuvia import cli
from exuvia import setup_cloudflare as cf

REPO = Path(__file__).resolve().parents[1]


def project(root: Path, *views: str) -> Path:
    (root / "nodes").mkdir(parents=True)
    for view in views:
        (root / "views" / view).mkdir(parents=True)
        (root / "views" / view / "view.json").write_text(json.dumps({"reads": ["sales"]}), encoding="utf-8")
    return root


def run(monkeypatch: pytest.MonkeyPatch, *args: str) -> None:
    monkeypatch.setattr("sys.argv", ["exuvia", "setup", "cloudflare", *args])
    cli.main()


def snapshot(root: Path) -> dict[str, str]:
    return {p.relative_to(root).as_posix(): p.read_text() for p in root.rglob("*") if p.is_file() and ".git/" not in p.as_posix()}


def test_the_docs_show_the_files_the_command_writes() -> None:
    doc = (REPO / "docs" / "deploy-free.md").read_text(encoding="utf-8")

    def block(info: str) -> str:
        found = re.search(rf"^```{re.escape(info)}\n(.*?)^```$", doc, re.M | re.S)
        assert found, info
        return found[1]

    assert block("jsonc file=wrangler.jsonc") == cf.wrangler_config("my-data-app")
    assert block("yaml file=.github/workflows/deploy.yml") == cf.workflow("my_view")


def test_writes_the_files_and_says_what_is_left(tmp_path, monkeypatch, capsys) -> None:
    root = project(tmp_path / "My Sales_App", "board")
    (root / ".gitignore").write_text("notes\ndist", encoding="utf-8")
    (root / ".env").write_text("API_KEY=hunter2\n# OLD=1\n", encoding="utf-8")
    run(monkeypatch, str(root))
    assert '"name": "my-sales-app"' in (root / "wrangler.jsonc").read_text()
    flow = (root / ".github/workflows/deploy.yml").read_text()
    assert flow == cf.workflow("board") and "publish-view . board " in flow and "@v5" in flow
    assert not re.search(r"@[A-Z_]+@", flow)
    assert (root / ".gitignore").read_text() == "notes\ndist\n.exuvia/\n.env\n.wrangler/\n"
    out = capsys.readouterr().out
    assert "public" in out and "sales" in out and "API_KEY" in out and "hunter2" not in out and "OLD" not in out

    before = snapshot(root)
    run(monkeypatch, str(root))  # again: nothing changes
    assert snapshot(root) == before and "wrote" not in capsys.readouterr().out


@pytest.mark.parametrize(
    "before, did, after",
    [
        (None, "wrote", b".exuvia/\n.env\ndist/\n.wrangler/\n"),
        (b"a\r\n.env", "updated", b"a\r\n.env\r\n.exuvia/\r\ndist/\r\n.wrangler/\r\n"),
    ],
)
def test_gitignore_line_endings_are_kept(tmp_path, before, did, after) -> None:
    path = tmp_path / ".gitignore"
    if before is not None:
        path.write_bytes(before)
    assert cf._ignore(path) == did and path.read_bytes() == after
    assert cf._ignore(path) == "unchanged" and path.read_bytes() == after


def test_never_overwrites_without_force(tmp_path, monkeypatch) -> None:
    root = project(tmp_path / "app", "board")
    (root / "wrangler.jsonc").write_text("{}", encoding="utf-8")
    before = snapshot(root)
    with pytest.raises(SystemExit, match="nothing was written"):
        run(monkeypatch, str(root))
    assert snapshot(root) == before
    run(monkeypatch, str(root), "--force")
    assert '"name": "app"' in (root / "wrangler.jsonc").read_text()

    (root / "wrangler.toml").write_text("", encoding="utf-8")
    with pytest.raises(SystemExit, match="wrangler.toml"):
        run(monkeypatch, str(root), "--force")


def test_a_project_inside_a_repository(tmp_path, monkeypatch) -> None:
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    root = project(tmp_path / "apps" / "sales", "board")
    run(monkeypatch, str(root), "--cron", "5 6 * * MON-FRI")
    flow = (tmp_path / ".github/workflows/deploy-sales.yml").read_text()
    assert 'working-directory: "apps/sales"' in flow and "group: deploy-sales" in flow
    assert '- cron: "5 6 * * MON-FRI"' in flow
    assert (root / "wrangler.jsonc").exists() and not (root / ".github").exists()


@pytest.mark.parametrize(
    "views, args, message",
    [
        ((), (), "no view to publish"),
        (("a", "b"), (), "--view with one of: a, b"),
        (("a",), ("--view", "c"), "no view 'c'"),
        (("a",), ("--cron", "@daily"), "five-field"),
        (("a",), ("--cron", "99 1 * * *"), "five-field"),
        (("a",), ("--name", "My App"), "--name"),
    ],
)
def test_bad_input_writes_nothing(tmp_path, monkeypatch, views, args, message) -> None:
    root = project(tmp_path / "app", *views)
    before = snapshot(root)
    with pytest.raises(SystemExit, match=re.escape(message)):
        run(monkeypatch, str(root), *args)
    assert snapshot(root) == before


def test_a_folder_that_is_no_project_is_left_alone(tmp_path, monkeypatch) -> None:
    with pytest.raises(SystemExit, match="not an exuvia project"):
        run(monkeypatch, str(tmp_path))
    assert not list(tmp_path.iterdir())


# -- --publish: git is real, GitHub is a bare repository behind a stand-in `gh` ---------------------

GH = """#!{python}
import json, os, subprocess, sys
state = {state!r}
args = sys.argv[1:]
with open(state + "/calls", "a") as f:
    f.write(json.dumps(args) + "\\n")
if args[:2] == ["repo", "create"]:
    source = args[args.index("--source") + 1]
    subprocess.run(["git", "-C", source, "remote", "add", "origin", "https://github.com/me/" + args[2] + ".git"], check=True)
elif args[:2] == ["repo", "view"]:
    print(json.dumps({{"visibility": "PRIVATE"}}))
elif args[:2] == ["secret", "list"]:
    print(json.dumps([{{"name": n}} for n in os.listdir(state + "/secrets")]))
elif args[:2] == ["secret", "set"]:
    open(state + "/secrets/" + args[2], "w").write(sys.stdin.read())
"""


@pytest.fixture
def github(tmp_path, monkeypatch):
    if os.name == "nt":
        pytest.skip("the stand-in gh is a script with a #! line")
    state = tmp_path / "github"
    (state / "secrets").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", "--bare", str(state / "repo.git")], check=True)
    gh = tmp_path / "bin" / "gh"
    gh.parent.mkdir()
    gh.write_text(GH.format(python=sys.executable, state=str(state)), encoding="utf-8")
    gh.chmod(0o755)
    config = tmp_path / "gitconfig"
    config.write_text(
        f'[user]\n name = T\n email = t@example.com\n[url "{state}/repo.git"]\n insteadOf = https://github.com/me/sales.git\n',
        encoding="utf-8",
    )
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(config))
    monkeypatch.setenv("PATH", f"{gh.parent}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("CLOUDFLARE_API_TOKEN", "cf-token")
    monkeypatch.setenv("CLOUDFLARE_ACCOUNT_ID", "cf-account")
    return state


def pushed(state: Path) -> list[str]:
    done = subprocess.run(["git", "-C", str(state / "repo.git"), "ls-tree", "-r", "--name-only", "main"],
                          capture_output=True, text=True)
    return done.stdout.split()


def test_publish_makes_the_repository_saves_the_secrets_and_pushes(tmp_path, monkeypatch, github, capsys) -> None:
    root = project(tmp_path / "sales", "board")
    (root / ".env").write_text("API_KEY=hunter2\n", encoding="utf-8")
    run(monkeypatch, str(root), "--publish", "--yes")
    calls = [json.loads(line) for line in (github / "calls").read_text().splitlines()]
    assert ["repo", "create", "sales", "--private"] == next(c for c in calls if c[:2] == ["repo", "create"])[:4]
    assert (github / "secrets/CLOUDFLARE_API_TOKEN").read_text() == "cf-token"
    assert "cf-token" not in (github / "calls").read_text()  # never an argument, which `ps` shows
    files = pushed(github)
    assert ".github/workflows/deploy.yml" in files and "views/board/view.json" in files and ".env" not in files
    out = capsys.readouterr().out
    assert "first deploy is starting: https://github.com/me/sales/actions" in out and "cf-token" not in out

    # Again: the repository and the secrets are there, and someone's unfinished work is not swept up.
    (root / "nodes" / "draft.py").write_text("x", encoding="utf-8")
    (github / "calls").write_text("")
    run(monkeypatch, str(root), "--publish", "--yes", "--force", "--cron", "5 6 * * *")
    assert "create" not in (github / "calls").read_text() and '"set"' not in (github / "calls").read_text()
    assert "nodes/draft.py" not in pushed(github)
    log = subprocess.run(["git", "-C", str(github / "repo.git"), "log", "--oneline", "main"], capture_output=True, text=True)
    assert len(log.stdout.splitlines()) == 2
    out = capsys.readouterr().out
    assert "deploy is starting" in out and "first" not in out

    # With nothing to push no deploy starts, so it neither asks nor says that one is running.
    monkeypatch.setattr("builtins.input", lambda prompt: pytest.fail("asked"))
    run(monkeypatch, str(root), "--publish", "--yes", "--cron", "5 6 * * *")
    out = capsys.readouterr().out
    assert "Already published" in out and "gh workflow run deploy.yml -R github.com/me/sales --ref main" in out
    assert "is starting" not in out and "will push" not in out

    # A secret that has gone missing is saved again all the same.
    (github / "secrets/CLOUDFLARE_API_TOKEN").unlink()
    run(monkeypatch, str(root), "--publish", "--yes", "--cron", "5 6 * * *")
    assert (github / "secrets/CLOUDFLARE_API_TOKEN").read_text() == "cf-token"


def test_publish_does_nothing_without_a_yes(tmp_path, monkeypatch, github) -> None:
    root = project(tmp_path / "sales", "board")
    before = snapshot(root)
    with pytest.raises(SystemExit, match="Nothing was written"):  # no terminal and no --yes
        run(monkeypatch, str(root), "--publish")
    assert snapshot(root) == before
    monkeypatch.setattr("sys.stdin.isatty", lambda: True, raising=False)
    monkeypatch.setattr("builtins.input", lambda prompt: "")
    with pytest.raises(SystemExit, match="not published"):
        run(monkeypatch, str(root), "--publish")
    assert not pushed(github) and "create" not in (github / "calls").read_text()


def test_publish_stops_at_a_file_that_may_hold_a_secret(tmp_path, monkeypatch, github) -> None:
    root = project(tmp_path / "sales", "board")
    (root / ".env.production").write_text("KEY=x", encoding="utf-8")
    (root / ".env.example").write_text("KEY=", encoding="utf-8")
    with pytest.raises(SystemExit, match=r"cloudflare: \.env\.production would go"):
        run(monkeypatch, str(root), "--publish", "--yes")
    assert not pushed(github) and "create" not in (github / "calls").read_text()


def test_publish_only_from_the_branch_that_deploys(tmp_path, monkeypatch, github) -> None:
    root = project(tmp_path / "sales", "board")
    run(monkeypatch, str(root), "--publish", "--yes")
    subprocess.run(["git", "-C", str(root), "switch", "-qc", "feature"], check=True)
    with pytest.raises(SystemExit, match="switch to main first"):
        run(monkeypatch, str(root), "--publish", "--yes")


@pytest.mark.parametrize(
    "url",
    ["https://github.com/me/app.git", "https://x:tok@github.com/me/app", "git@github.com:me/app.git",
     "ssh://git@github.com:22/me/app.git", "ssh://git@github.com/me/app"],
)
def test_the_repository_of_a_remote(url) -> None:
    assert cf._slug(url) == "github.com/me/app"
