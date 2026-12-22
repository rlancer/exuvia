"""`exuvia init` in a folder that already has a .gitignore (#663)."""

import shutil
import subprocess
import sys

import pytest

from exuvia import cli


def init(folder, monkeypatch):
    monkeypatch.setattr(sys, "argv", ["exuvia", "init", str(folder)])
    cli.main()
    return (folder / ".gitignore").read_bytes()


def test_a_new_project_gets_a_gitignore(tmp_path, monkeypatch):
    assert init(tmp_path / "app", monkeypatch) == b".exuvia/\n.env\n.venv/\n"


@pytest.mark.parametrize(
    ("before", "added"),
    [
        (b"secrets/\n", b".exuvia/\n.env\n.venv/\n"),
        (b"secrets/", b"\n.exuvia/\n.env\n.venv/\n"),  # no newline at the end
        (b"secrets/\r\n*.log\r\n", b".exuvia/\r\n.env\r\n.venv/\r\n"),
        (b"secrets/\r\n*.log", b"\r\n.exuvia/\r\n.env\r\n.venv/\r\n"),
        (b"", b".exuvia/\n.env\n.venv/\n"),
        (b".env\nsecrets/\n", b".exuvia/\n.venv/\n"),
        (b"caf\xe9/\n", b".exuvia/\n.env\n.venv/\n"),  # Latin-1
        (b"\xef\xbb\xbf.env\n", b".exuvia/\n.venv/\n"),  # a BOM is not part of the first rule
        # Not the same rule: a comment, a folder named .env, a longer name.
        (b"# .env\n.env/\n.venv2\n", b".exuvia/\n.env\n.venv/\n"),
        # All there, in other spellings: nothing to add.
        (b".exuvia\n/.env\n.venv", b""),
        (b"/.exuvia/\r\n**/.env\r\n/.venv/\r\n", b""),
        (b".venv/**\n.env  \n.exuvia/*\n!.exuvia/keep\n", b""),
        # Un-ignored on purpose: a rule added at the end would undo it.
        (b".*\n!.env\n", b".exuvia/\n.venv/\n"),
    ],
)
def test_an_existing_gitignore_is_kept_and_only_what_is_missing_added(tmp_path, monkeypatch, before, added):
    (tmp_path / ".gitignore").write_bytes(before)
    assert init(tmp_path, monkeypatch) == before + added
    assert init(tmp_path, monkeypatch) == before + added  # a second time changes nothing


@pytest.mark.skipif(not shutil.which("git"), reason="needs git")
@pytest.mark.parametrize("encoding", ["utf-8", "utf-16-le", "utf-16-be"])
def test_git_ignores_the_env_file_whatever_the_encoding(tmp_path, monkeypatch, capsys, encoding):
    bom = "" if encoding == "utf-8" else "\ufeff"  # as Windows PowerShell's `>` writes it
    (tmp_path / ".gitignore").write_bytes(f"{bom}secrets/\r\n".encode(encoding))
    init(tmp_path, monkeypatch)
    assert ("git cannot read" in capsys.readouterr().out) == (encoding != "utf-8")
    subprocess.run(["git", "init", "-q"], cwd=tmp_path, check=True)
    paths = [".env", ".exuvia/x", ".venv/x", "nodes/hello.py"]
    out = subprocess.run(["git", "check-ignore", *paths], cwd=tmp_path, capture_output=True, text=True)
    assert out.stdout.split() == paths[:3]
