"""Mirror a project's code revisions into a git repository: ``exuvia mirror``.

exuvia keeps every version of every code file (code revisions). This turns
that history into git commits, so it can be browsed, diffed, blamed and
cloned with ordinary tools, and pushes them where you say:

    exuvia mirror ./sales-code --url https://hub.example.com/p/sales --remote origin
    exuvia mirror ./sales-code --url https://hub.example.com/p/sales --github me/sales-code

It runs on your machine with your own ``git``: a push uses whatever git
already uses there (SSH keys, a credential helper, ``gh auth``), so exuvia
never holds a git credential, and nothing runs on the server. With
``--github`` it also uses the ``gh`` CLI to find the repository, creating it
(private) when it does not exist.

The revisions stay the record; the repository is derived from them, one way:

- One commit per save. Files one save changed together (a template, a view's
  files) are one commit. The author is the signed-in person who saved it, or
  how it was saved (``agent``, ``ui``, ``api``, ``file``, ...), with an
  ``@exuvia.invalid`` address; the date is the save's.
- Each commit's message ends in ``Exuvia-Revision: <id>`` trailers. The last
  one on the branch's tip says where the next run carries on, so there is no
  state file: the repository is the cursor.
- The committer is always ``exuvia`` and every date comes from the revision,
  so mirroring the same history again gives the same commit hashes.
- It writes one branch (``exuvia`` unless ``--branch``) and never
  force-pushes. A commit on that branch that this command did not make stops
  it, rather than being overwritten: edit the code in exuvia, not here.
- Each code tag becomes an annotated git tag of the same name on the commit
  of the save it was made at (tagger and date from the tag, so these are
  the same every run too). A git tag of that name that points elsewhere is
  left as it is, here and on the remote, with a line saying so.
- With ``--prefix DIR`` the project's files go under ``DIR/`` and the rest
  of the branch is left alone, so one branch can hold several projects. The
  cursor is then the last commit carrying ``Exuvia-Prefix: DIR``, only a
  commit that changed ``DIR/`` without being one of those stops it, and
  tags are named ``DIR/<tag>``.
- Into a new, empty repository (or a shallow clone) it fetches only as much
  of the remote's branch as it needs: the tip, then deeper only until it
  finds where the project left off. A run's download is its new saves, not
  the whole history; a project mirrored for the first time, or a code tag
  on a save older than what was fetched, still reads all of it.
"""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote

from .project import code_bytes
from .store import saves

BRANCH = "exuvia"
TRAILER = "Exuvia-Revision"
PREFIX_TRAILER = "Exuvia-Prefix"
COMMITTER = "exuvia <mirror@exuvia.invalid>"
PAGE = 1000
# Where fast-import builds the new commits before the branch moves to them.
IMPORT_REF = "refs/exuvia/import"
ZERO = "0" * 40


class MirrorError(RuntimeError):
    """The mirror did not happen; the message says why and what to do."""


# -- where the revisions come from ---------------------------------------------------
class RemoteSource:
    """A project served by exuvia: a hub project (``<hub>/p/<project>``) or an
    ``exuvia serve`` address, read with ``EXUVIA_API_TOKEN``."""

    def __init__(self, url: str, token: str | None = None, allow_http: bool = False):
        from .remote import FROM_ENV, connect

        try:
            self.http = connect(url, allow_http, origin="mirror", token=token or FROM_ENV, timeout=60.0)
        except ValueError as e:
            raise MirrorError(str(e)) from None
        self.where = self.http.where

    def _get(self, path: str, **params: Any) -> Any:
        from .remote import Unreachable, auth_error

        try:
            r = self.http.get(f"/api{path}", params=params)
        except Unreachable as e:
            raise MirrorError(str(e)) from e
        if r.status_code == 401:
            raise MirrorError(auth_error(self.where, r))
        # The address asked, without its query: a proxy in front of the
        # server that does not pass this path on shows in it.
        asked = str(r.request.url).split("?", 1)[0]
        if r.status_code == 404:
            try:
                detail = str(r.json().get("detail", ""))
            except (ValueError, AttributeError):
                detail = ""
            raise _NotFound(detail, asked)
        if r.status_code >= 400:
            raise MirrorError(f"{self.where}: GET {asked} answered {r.status_code}: {r.text[:500]}")
        try:
            return r.json()
        except ValueError:  # a proxy's sign-in page, say
            kind = r.headers.get("content-type", "").split(";")[0] or "no content type"
            raise MirrorError(
                f"{self.where}: GET {asked} answered {r.status_code} with {kind}, not exuvia's JSON. {ROUTES_HINT}"
            ) from None

    def revisions_after(self, after: str | None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while True:
            try:
                page = self._get("/code/revisions", after=after or "", limit=PAGE)
            except _NotFound as e:
                if str(e).startswith("no revision"):
                    raise KeyError(after) from None
                raise MirrorError(f"no exuvia project at {self.where}: {e.answer()}. {ROUTES_HINT}") from None
            # An exuvia from before ``after`` ignores it and answers newest first.
            if any(r["id"] == after for r in page) or page != sorted(page, key=lambda r: (r["saved_at"], r["id"])):
                raise MirrorError(f"{self.where} is too old to mirror (it cannot page through revisions): upgrade it")
            out += page
            if len(page) < PAGE:
                return out
            after = page[-1]["id"]

    def source(self, digest: str) -> str | None:
        try:
            return self._get(f"/code/blobs/{quote(digest, safe='')}")["source"]
        except _NotFound as e:
            if str(e).startswith("no saved version"):
                return None  # the server has no text for it: fast_import_stream says so
            raise MirrorError(f"{self.where} did not serve a saved version: {e.answer()}. {ROUTES_HINT}") from None

    def tags(self) -> list[dict[str, Any]]:
        """The code tags; raises _NotFound when the server has no tags route
        (an exuvia from before tags, or a proxy that does not pass it on)."""
        return list(self._get("/code/tags"))


# Every 404 from --url ends in this: what --url is, and what a proxy in front of it must pass on.
ROUTES_HINT = (
    "--url is the project's address (<hub>/p/<project>, or an `exuvia serve` address), "
    "where exuvia mirror reads GET /api/code/revisions, /api/code/blobs/<hash> and /api/code/tags: "
    "a proxy in front of it must pass those on"
)


class _NotFound(Exception):
    """A 404 from the server, with its detail and the address asked."""

    def __init__(self, detail: str, url: str):
        super().__init__(detail)
        self.url = url

    def answer(self) -> str:
        return f"GET {self.url} answered 404" + (f" ({self})" if str(self) else "")


class LocalSource:
    """A project folder on this machine, its records opened as the server
    opens them (``EXUVIA_DB`` included), without starting a workspace."""

    def __init__(self, root: Path):
        from .project import Project
        from .store import open_store

        if not (root / "nodes").is_dir():
            raise MirrorError(f"{root} is not an exuvia project (no nodes/ folder): pass its folder, or --url")
        self.where = str(root)
        self.root = root
        self.store = open_store(Project(root))

    def revisions_after(self, after: str | None) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        while True:
            page = self.store.code_revisions_after(after, PAGE)
            out += page
            if len(page) < PAGE:
                return out
            after = page[-1]["id"]

    def source(self, digest: str) -> str | None:
        return self.store.code_source(digest)

    def tags(self) -> list[dict[str, Any]]:
        return self.store.code_tags()


# -- revisions -> a git fast-import stream ---------------------------------------------
def _clean(text: str) -> str:
    """A name git takes in an ident: no angle brackets or line breaks."""
    return re.sub(r"[<>\n\r]", "", text).strip() or "exuvia"


def _quote(path: str) -> str:
    """A path as fast-import's C-style quoted string (always quoted, so a
    space, quote or backslash in a file name cannot break the stream)."""
    return '"' + path.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n") + '"'


def _data(blob: bytes) -> bytes:
    return b"data %d\n" % len(blob) + blob + b"\n"


def check_prefix(prefix: str | None) -> str | None:
    """``prefix`` as the folder it names (``sales/`` -> ``sales``), or None
    for the repository's root; MirrorError when it is not a plain relative
    folder."""
    if prefix is None:
        return None
    p = prefix.strip().strip("/")
    parts = p.split("/")
    if not p or any(
        not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9._-]*", part) or part.endswith((".", ".lock")) for part in parts
    ):
        raise MirrorError(
            f"--prefix takes a folder inside the repository, like sales or projects/sales: got {prefix!r}"
        )
    return p


def _in(prefix: str | None, path: str) -> str:
    return f"{prefix}/{path}" if prefix else path


def message(save: list[dict[str, Any]], prefix: str | None = None) -> str:
    """The commit message for one save: what it changed, then trailers."""
    origin = save[0]["origin"]

    def what(r: dict[str, Any]) -> str:
        return ("delete " if r["hash"] is None else "") + _in(prefix, r["path"])

    if len(save) == 1:
        lines = [f"{origin}: {what(save[0])}", ""]
    else:
        lines = [f"{origin}: {len(save)} files", "", *(f"- {what(r)}" for r in save), ""]
    lines.append(f"Exuvia-Origin: {origin}")
    if prefix:
        lines.append(f"{PREFIX_TRAILER}: {prefix}")
    lines += [f"{TRAILER}: {r['id']}" for r in save]
    return "\n".join(lines) + "\n"


def ident(save: list[dict[str, Any]]) -> str:
    r = save[0]
    name = _clean(r.get("author") or r["origin"])
    who = re.sub(r"[^A-Za-z0-9._-]", "-", r.get("author_user") or r["origin"]).strip("-.") or "exuvia"
    return f"{name} <{who}@exuvia.invalid> {int(r['saved_at'])} +0000"


def fast_import_stream(
    groups: list[list[dict[str, Any]]],
    source: Callable[[str], str | None],
    parent: str | None,
    prefix: str | None = None,
    *,
    ref: str = IMPORT_REF,
    keep_ref: bool = True,
    get_mark: bool = False,
) -> bytes:
    """The fast-import commands that add one commit per save onto
    ``parent`` (a root commit when None), building ``ref``. With
    ``prefix`` each file goes under that folder; the parent's other files
    stay as they are. When ``get_mark`` is true, fast-import prints the
    last commit's SHA on stdout; when ``keep_ref`` is false, ``ref`` is
    reset before and after so no temporary ref is written on disk."""
    out = bytearray()
    if get_mark:
        out += b"feature get-mark\n"
    if not keep_ref:
        out += f"reset {ref}\n".encode()
    texts: dict[str, bytes] = {}
    last = len(groups) - 1
    for i, save in enumerate(groups):
        when = int(save[0]["saved_at"])
        out += f"commit {ref}\n".encode()
        if get_mark and i == last:
            out += b"mark :1\n"
        out += f"author {ident(save)}\n".encode()
        out += f"committer {COMMITTER} {when} +0000\n".encode()
        out += _data(message(save, prefix).encode("utf-8"))
        if i == 0 and parent:
            out += f"from {parent}\n".encode()
        for r in save:
            path = _quote(_in(prefix, r["path"])).encode("utf-8")
            if r["hash"] is None:
                out += b"D " + path + b"\n"
                continue
            if r["hash"] not in texts:
                text = source(r["hash"])
                if text is None:
                    raise MirrorError(f"the text of {r['path']} (revision {r['id']}) is missing from the project's records")
                texts[r["hash"]] = code_bytes(r["path"], text)
            out += b"M 100644 inline " + path + b"\n" + _data(texts[r["hash"]])
        out += b"\n"
    if get_mark and groups:
        out += b"get-mark :1\n"
    if not keep_ref:
        out += f"reset {ref}\n".encode()
    out += b"done\n"
    return bytes(out)


# -- git ------------------------------------------------------------------------------------
@dataclass
class Git:
    exe: str
    cwd: Path
    # Added to every git process's environment (a hub's backup: its credential).
    env: dict[str, str] | None = None
    # Known repository properties, cached to avoid repeating rev-parse / for-each-ref.
    bare: bool | None = None
    shallow: bool | None = None
    empty: bool | None = None

    def run(
        self, *args: str, input: bytes | None = None, check: bool = True, env: dict[str, str] | None = None
    ) -> subprocess.CompletedProcess[bytes]:
        import os

        extra = {**(self.env or {}), **(env or {})}
        p = subprocess.run(
            [self.exe, *args], cwd=self.cwd, input=input, capture_output=True, env={**os.environ, **extra} if extra else None
        )
        if check and p.returncode != 0:
            err = (p.stderr or p.stdout).decode("utf-8", "replace").strip()
            raise MirrorError(f"git {args[0]} failed: {err}")
        return p

    def out(self, *args: str, input: bytes | None = None) -> str:
        return self.run(*args, input=input).stdout.decode("utf-8", "replace").strip()

    def sha(self, ref: str) -> str | None:
        p = self.run("rev-parse", "-q", "--verify", f"{ref}^{{commit}}", check=False)
        return p.stdout.decode().strip() or None if p.returncode == 0 else None

    def is_ancestor(self, a: str, b: str) -> bool:
        return self.run("merge-base", "--is-ancestor", a, b, check=False).returncode == 0


@dataclass
class MirrorSession:
    """State shared across several ``mirror()`` calls in one run against the
    same repository, branch and remote (a hub backup or mirror pushing
    several projects into one branch). Call ``flush()`` at the end to push
    the branch and any tags in one ``git push``."""

    git: Git
    branch: str
    remote: str | None = None
    synced: bool = False
    sync_error: str | None = None
    local: str | None = None
    theirs: str | None = None
    base: str | None = None
    branch_started_empty: bool = False
    written_prefixes: set[str] = field(default_factory=set)
    remote_tags_cache: dict[str, str] | None = None
    pending_tags: list[str] = field(default_factory=list)

    def remote_tags(self) -> dict[str, str]:
        assert self.remote is not None
        if self.remote_tags_cache is None:
            self.remote_tags_cache = remote_tags(self.git, self.remote)
        return self.remote_tags_cache

    def flush(self) -> bool:
        """Push the branch and any staged tags to ``remote`` in one call."""
        if not self.remote:
            return False
        refspecs: list[str] = []
        if self.base and self.base != self.theirs:
            refspecs.append(f"{self.base}:refs/heads/{self.branch}")
        refspecs.extend(self.pending_tags)
        if not refspecs:
            return False
        self.git.run("push", "-q", self.remote, *refspecs)
        self.theirs = self.base
        self.pending_tags.clear()
        return True


def find(exe: str) -> str | None:
    return shutil.which(exe)


def open_repo(dest: Path, branch: str) -> Git:
    """``dest`` as a git repository, made (on ``branch``) when it is missing
    or an empty folder."""
    exe = find("git")
    if exe is None:
        raise MirrorError("exuvia mirror needs git: install it (https://git-scm.com) and put it on PATH")
    if dest.exists() and not dest.is_dir():
        raise MirrorError(f"{dest} is a file, not a folder")
    git = Git(exe, dest)
    if dest.is_dir():
        probe = git.run(
            "rev-parse", "--git-dir", "--is-bare-repository", "--is-shallow-repository",
            "--is-inside-work-tree", "--show-cdup", check=False,
        )
        if probe.returncode == 0:
            lines = probe.stdout.decode("utf-8", "replace").splitlines()
            if len(lines) >= 4:
                git.bare = lines[1] == "true"
                git.shallow = lines[2] == "true"
                in_worktree = lines[3] == "true"
                cdup = lines[4] if len(lines) > 4 else ""
                if in_worktree and cdup:
                    top = git.run("rev-parse", "--show-toplevel", check=False)
                    where = top.stdout.decode("utf-8", "replace").strip()
                    if top.returncode == 0 and where and Path(where).resolve() != dest.resolve():
                        raise MirrorError(f"{dest} is inside the git repository {where}: pass its top folder, or a new one")
            return git
    if dest.is_dir() and any(dest.iterdir()):
        raise MirrorError(f"{dest} is not a git repository and not empty: pass a repository, or a new folder")
    dest.mkdir(parents=True, exist_ok=True)
    git.run("init", "-q", "-b", branch)
    git.bare = False
    git.shallow = False
    git.empty = True
    return git


def github_remote(repo: str, run: Callable[..., subprocess.CompletedProcess[str]] | None = None) -> str:
    """The URL to push to for GitHub repository ``owner/name``, through the
    ``gh`` CLI and its sign-in: created (private) when it does not exist. SSH
    or HTTPS as ``gh`` is set to use (``gh config get git_protocol``)."""
    import json

    if not re.fullmatch(r"[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+", repo):
        raise MirrorError(f"--github takes owner/name, e.g. me/sales-code: got {repo!r}")
    if run is None:
        exe = find("gh")
        if exe is None:
            raise MirrorError("--github needs the GitHub CLI (https://cli.github.com), signed in (gh auth login); or pass --remote")

        def run(*args: str) -> subprocess.CompletedProcess[str]:
            return subprocess.run([exe, *args], capture_output=True, text=True)

    view = run("repo", "view", repo, "--json", "url,sshUrl")
    if view.returncode != 0:
        if "could not resolve" not in (view.stderr or "").lower() and "not found" not in (view.stderr or "").lower():
            raise MirrorError(f"gh repo view {repo} failed: {(view.stderr or view.stdout).strip()}")
        made = run("repo", "create", repo, "--private", "--description", "Code history mirrored from exuvia")
        if made.returncode != 0:
            raise MirrorError(f"gh repo create {repo} failed: {(made.stderr or made.stdout).strip()}")
        view = run("repo", "view", repo, "--json", "url,sshUrl")
        if view.returncode != 0:
            raise MirrorError(f"gh repo view {repo} failed: {(view.stderr or view.stdout).strip()}")
    urls = json.loads(view.stdout)
    proto = run("config", "get", "git_protocol")
    if proto.returncode == 0 and proto.stdout.strip() == "ssh":
        return urls["sshUrl"]
    return urls["url"] + ".git"


def _prefix_of(body: str) -> str | None:
    found = re.findall(rf"^{PREFIX_TRAILER}: (\S+)\s*$", body, re.M)
    return found[-1] if found else None


def cursor(git: Git, tip: str, prefix: str | None = None) -> str | None:
    """The last revision the branch up to ``tip`` mirrored: from its tip,
    or with ``prefix``, from the last commit that mirrored into that folder
    (None when none has yet)."""
    if prefix:
        return _prefix_cursor(git, tip, prefix)
    body = git.out("log", "-1", "--format=%B", tip)
    found = re.findall(rf"^{TRAILER}: (\S+)\s*$", body, re.M)
    if not found:
        raise MirrorError(
            f"the tip of this branch ({tip[:12]}) was not made by exuvia mirror: something else committed to it. "
            "Mirror into another branch (--branch) or repository, or under a folder of this one (--prefix)"
        )
    if _prefix_of(body):
        raise MirrorError(
            f"this branch holds projects mirrored under folders (its tip is under {_prefix_of(body)}/): "
            "pass --prefix, or mirror into another branch (--branch)"
        )
    return found[-1]


def _mine(git: Git, tip: str, prefix: str) -> list[tuple[str, str]]:
    """(commit, message) of each commit up to ``tip`` that mirrored into
    ``prefix``, newest first."""
    log = git.run(
        "log", "--topo-order", "-F", f"--grep={PREFIX_TRAILER}: {prefix}", "--format=%H%x1f%B%x1e", tip
    ).stdout.decode("utf-8", "replace")
    out = []
    for entry in log.split("\x1e"):
        sha, _, body = entry.strip().partition("\x1f")
        if sha and _prefix_of(body) == prefix:
            out.append((sha, body))
    return out


def _prefix_cursor(git: Git, tip: str, prefix: str) -> str | None:
    raw = git.run("log", "--topo-order", "-1", "--format=%H%x1f%B", tip, "--", f"{prefix}/").stdout.decode("utf-8", "replace")
    touched, _, body = raw.strip().partition("\x1f")
    if not touched:
        return None
    if _prefix_of(body) != prefix:
        mine = _mine(git, tip, prefix)
        if not mine or (touched != mine[0][0] and not git.is_ancestor(touched, mine[0][0])):
            raise MirrorError(
                f"{prefix}/ on this branch was changed by a commit exuvia mirror did not make ({touched[:12]}). "
                "Mirror under another folder (--prefix), branch (--branch) or repository"
            )
        body = mine[0][1]
    found = re.findall(rf"^{TRAILER}: (\S+)\s*$", body, re.M)
    return found[-1] if found else None


def tag_message(tag: dict[str, Any], prefix: str | None = None) -> str:
    lines = [(tag.get("message") or tag["name"]).strip(), ""]
    if prefix:
        lines.append(f"{PREFIX_TRAILER}: {prefix}")
    lines.append(f"{TRAILER}: {tag['revision']}")
    return "\n".join(lines) + "\n"


def commits_by_revision(git: Git, tip: str, prefix: str | None = None) -> dict[str, str]:
    """Every revision the branch up to ``tip`` mirrored (into ``prefix``,
    when given) -> its commit."""
    out: dict[str, str] = {}
    if prefix:
        entries = _mine(git, tip, prefix)
    else:
        log = git.run("log", "--format=%H%x1f%B%x1e", tip).stdout.decode("utf-8", "replace")
        entries = [tuple(e.strip().partition("\x1f")[::2]) for e in log.split("\x1e")]
    for sha, body in entries:
        if not prefix and _prefix_of(body):
            continue
        for rid in re.findall(rf"^{TRAILER}: (\S+)\s*$", body, re.M):
            out.setdefault(rid, sha)
    return out


# What a tag's name starts with and holds (revisions.TAG_NAME is stricter): never a dash first.
_TAG_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def mirror_tags(
    git: Git,
    source: RemoteSource | LocalSource,
    tip: str,
    remote: str | None,
    log: Callable[[str], None],
    prefix: str | None = None,
    *,
    session: MirrorSession | None = None,
) -> tuple[int, int]:
    """An annotated git tag for each of ``source``'s code tags on the commit
    of its revision (named ``<prefix>/<tag>`` with ``prefix``), pushed to
    ``remote`` when given. Returns (made here, pushed); a git tag of the
    same name on another commit is left alone."""
    try:
        tags = source.tags()
    except _NotFound as e:
        log(f"tags: none mirrored: {e.answer()} (an exuvia from before tags, or a proxy that does not pass it on)")
        return 0, 0
    if not tags:
        return 0, 0
    commits = commits_by_revision(git, tip, prefix)
    theirs: dict[str, str] | None = None
    if remote and is_shallow(git) and any(t["revision"] not in commits for t in tags):
        # Only part of the branch is here: a tag whose save is older than it
        # is found on the remote, or needs the rest of the history.
        theirs = session.remote_tags() if session is not None else remote_tags(git, remote)
        if any(_in(prefix, str(t["name"])) not in theirs for t in tags if t["revision"] not in commits):
            unshallow(git, remote)
            commits = commits_by_revision(git, tip, prefix)
    made, ready = 0, []
    for tag in sorted(tags, key=lambda t: (t["created_at"], t["name"])):
        name, commit = str(tag["name"]), commits.get(tag["revision"])
        # A name comes from the server at --url, and goes to git as an
        # argument: only a name exuvia itself makes (it never starts with a
        # dash, so git cannot read it as an option).
        if not _TAG_NAME.fullmatch(name):
            log(f"tag {name!r}: not a tag name exuvia makes; left out")
            continue
        name = _in(prefix, name)
        if commit is None and theirs is not None and name in theirs:
            continue  # pushed by an earlier run, on a save older than the history fetched here
        if commit is None or git.run("check-ref-format", f"refs/tags/{name}", check=False).returncode != 0:
            log(f"tag {name}: its revision {tag['revision']} is not on this branch; left out")
            continue
        have = git.sha(f"refs/tags/{name}")
        if have is None:
            who = _clean(tag.get("author") or "exuvia")
            email = re.sub(r"[^A-Za-z0-9._-]", "-", tag.get("author_user") or "exuvia").strip("-.") or "exuvia"
            env = {
                "GIT_COMMITTER_NAME": who,
                "GIT_COMMITTER_EMAIL": f"{email}@exuvia.invalid",
                "GIT_COMMITTER_DATE": f"{int(tag['created_at'])} +0000",
            }
            git.run("-c", "tag.gpgSign=false", "tag", "-a", "-F", "-", name, commit, input=tag_message(tag, prefix).encode("utf-8"), env=env)
            made += 1
        elif have != commit:
            log(f"tag {name}: a git tag of that name is on another commit here; left as it is")
            continue
        ready.append((name, commit))
    if not remote or not ready:
        return made, 0
    if theirs is None:
        theirs = session.remote_tags() if session is not None else remote_tags(git, remote)
    push = []
    for name, commit in ready:
        if name not in theirs:
            push.append(f"refs/tags/{name}")
        elif theirs[name] != commit:
            log(f"tag {name}: {remote} has a tag of that name on another commit; left as it is")
    if push:
        if session is not None:
            session.pending_tags.extend(push)
        else:
            git.run("push", "-q", remote, *push)
    return made, len(push)


def remote_tags(git: Git, remote: str) -> dict[str, str]:
    """The remote's tags: name -> the commit it points at."""
    theirs: dict[str, str] = {}
    for line in git.out("ls-remote", "--tags", remote).splitlines():
        sha, _, ref = line.partition("\t")
        ref = ref.removeprefix("refs/tags/")
        if ref.endswith("^{}"):
            theirs[ref[:-3]] = sha  # an annotated tag, peeled to its commit
        else:
            theirs.setdefault(ref, sha)
    return theirs


def is_shallow(git: Git) -> bool:
    if git.shallow is None:
        git.shallow = git.out("rev-parse", "--is-shallow-repository") == "true"
    return git.shallow


def _is_bare(git: Git) -> bool:
    if git.bare is None:
        git.bare = git.out("rev-parse", "--is-bare-repository") == "true"
    return git.bare


def unshallow(git: Git, remote: str) -> None:
    """Fetch the rest of the history of a shallow repository from remote
    (its branches by name: a bare remote's HEAD may name none)."""
    git.run("fetch", "-q", "--unshallow", "--no-tags", remote, "+refs/heads/*:refs/exuvia/remote/*")
    git.shallow = False
    git.empty = False


def remote_tip(git: Git, remote: str, branch: str, depth: int | None = None, *, local: str | None = None) -> str | None:
    """Fetch ``branch`` from ``remote`` (only its last ``depth`` commits when
    given); its tip, or None when it has none yet."""
    listed = git.run("ls-remote", "--heads", remote, f"refs/heads/{branch}")
    out = listed.stdout.decode("utf-8", "replace").strip()
    if not out:
        return None
    target = f"refs/heads/{branch}"
    sha = next((line.split("\t", 1)[0] for line in out.splitlines() if line.partition("\t")[2] == target), None)
    if sha is None:
        return None
    if local is not None and sha == local:
        return sha
    ref = f"refs/exuvia/remote/{branch}"
    git.run("fetch", "-q", "--no-tags", *([f"--depth={depth}"] if depth else []), remote, f"+refs/heads/{branch}:{ref}")
    git.empty = False
    if depth:
        git.shallow = None
    return git.sha(ref)


# How many more commits each deepening fetches: 16, then 4 times more each time.
DEEPEN_FIRST = 16


def deepen_to_cursor(git: Git, remote: str, branch: str, tip: str, prefix: str) -> None:
    """In a shallow repository, fetch more of ``branch`` until the last
    commit that mirrored into ``prefix`` is here, or the whole history is
    (a project not mirrored yet)."""
    step = DEEPEN_FIRST
    while is_shallow(git) and not _mine(git, tip, prefix):
        git.run("fetch", "-q", "--no-tags", f"--deepen={step}", remote, f"+refs/heads/{branch}:refs/exuvia/remote/{branch}")
        git.shallow = None
        step *= 4


def _prefix_overlaps(prefix: str, others: set[str]) -> bool:
    return any(p == prefix or p.startswith(f"{prefix}/") or prefix.startswith(f"{p}/") for p in others)


def _sync_branch(git: Git, dest: Path, branch: str, remote: str | None) -> tuple[str | None, str | None, str | None]:
    """Resolve (local, theirs, base) for ``branch`` against ``remote``."""
    shallow = is_shallow(git)
    if shallow and not remote:
        raise MirrorError(f"{dest} is a shallow clone: fetch its whole history first (git fetch --unshallow)")
    if git.empty:
        local, empty = None, True
    else:
        local = git.sha(f"refs/heads/{branch}")
        # A new, empty repository fetches only the remote branch's tip; it and a
        # shallow clone (a CI checkout) then fetch deeper only as far as the
        # cursor needs (below). A repository with history of its own is left whole.
        empty = (not local) and bool(remote) and not git.out("for-each-ref", "--count=1", "--format=%(refname)")
    theirs = remote_tip(git, remote, branch, depth=1 if empty else None, local=local) if remote else None
    if remote and not theirs and is_shallow(git):
        unshallow(git, remote)
    if local and theirs and local != theirs:
        if git.is_ancestor(local, theirs):
            base = theirs
        elif git.is_ancestor(theirs, local):
            base = local  # an earlier push did not happen; this one sends it too
        else:
            raise MirrorError(
                f"{branch} here and on {remote} have gone different ways: something other than exuvia mirror "
                "committed to one of them. Mirror into another branch (--branch) or repository"
            )
    else:
        base = local or theirs
    return local, theirs, base


def mirror(
    source: RemoteSource | LocalSource,
    dest: Path,
    *,
    branch: str = BRANCH,
    remote: str | None = None,
    github: str | None = None,
    prefix: str | None = None,
    log: Callable[[str], None] = lambda _: None,
    env: dict[str, str] | None = None,
    session: MirrorSession | None = None,
) -> dict[str, Any]:
    """Add a commit to ``branch`` in the repository at ``dest`` for each
    save of ``source`` not mirrored yet (its files under the folder
    ``prefix`` when given), then push the branch to ``remote`` (a remote's
    name or URL) or ``github`` (``owner/name``, through ``gh``) when given,
    with a git tag for each code tag. ``env`` is added to every git
    process's environment. Returns ``{commits, tip, revision, prefix,
    pushed, remote, tags, tags_pushed}`` (``revision``: the newest code
    revision on the branch, in ``prefix`` when given, None when it holds
    none; ``prefix``: the folder, as given but without its slashes);
    raises MirrorError."""
    if remote and github:
        raise MirrorError("give --remote or --github, not both")
    prefix = check_prefix(prefix)
    if not re.fullmatch(r"[A-Za-z0-9._/-]+", branch) or branch.startswith(("-", "/")) or ".." in branch:
        raise MirrorError(f"not a branch name: {branch!r}")
    if session is not None:
        git = session.git
        remote = session.remote
        branch = session.branch
        if session.sync_error is not None:
            raise MirrorError(session.sync_error)
        if not session.synced:
            try:
                local, theirs, base = _sync_branch(git, dest, branch, remote)
            except MirrorError as e:
                session.sync_error = str(e)
                raise
            session.local, session.theirs, session.base = local, theirs, base
            session.branch_started_empty = base is None
            session.synced = True
        else:
            local, theirs, base = session.local, session.theirs, session.base
    else:
        git = open_repo(dest, branch)
        git.env = env
        if github:
            remote = github_remote(github)
            log(f"github: {github} -> {remote}")
        local, theirs, base = _sync_branch(git, dest, branch, remote)

    if base and prefix and remote and theirs and is_shallow(git):
        deepen_to_cursor(git, remote, branch, base, prefix)
    if not base:
        after = None
    elif session is not None and session.branch_started_empty and prefix and not _prefix_overlaps(prefix, session.written_prefixes):
        after = None
    else:
        after = cursor(git, base, prefix)

    try:
        revisions = source.revisions_after(after)
    except KeyError:
        raise MirrorError(
            f"{_in(prefix, '') if prefix else branch} last mirrored revision {after}, which {source.where} does not have: "
            "is this the mirror of another project? Mirror into another branch (--branch), folder (--prefix) or repository"
        ) from None
    groups = saves(revisions)
    tip = base
    checked_out = False
    if (groups or (tip and tip != local)) and not _is_bare(git):
        head = git.run("symbolic-ref", "-q", "HEAD", check=False).stdout.decode().strip()
        checked_out = head == f"refs/heads/{branch}"
    if groups:
        if checked_out:
            stream = fast_import_stream(groups, source.source, base, prefix, ref=IMPORT_REF, keep_ref=False, get_mark=True)
            tip = git.out("fast-import", "--quiet", "--done", input=stream)
            # The branch is checked out here: move its files along too (refused,
            # with git's message, if that would overwrite a change made here).
            git.run("merge", "--ff-only", "-q", tip)
        else:
            stream = fast_import_stream(
                groups, source.source, base, prefix, ref=f"refs/heads/{branch}", keep_ref=True, get_mark=True
            )
            tip = git.out("fast-import", "--quiet", "--done", input=stream)
        local = tip
        git.empty = False
    elif tip and tip != local:
        if checked_out:
            git.run("merge", "--ff-only", "-q", tip)
        else:
            git.run("update-ref", f"refs/heads/{branch}", tip, local or ZERO)
        local = tip
        git.empty = False
    if session is not None:
        session.local = local
        session.base = tip
        if groups and prefix:
            session.written_prefixes.add(prefix)
    pushed = False
    if session is None and remote and tip and tip != theirs:
        git.run("push", "-q", remote, f"{tip}:refs/heads/{branch}")
        pushed = True
    tags, tags_pushed = mirror_tags(git, source, tip, remote, log, prefix, session=session) if tip else (0, 0)
    return {
        "commits": len(groups),
        "tip": tip,
        # The newest revision the branch now holds (in ``prefix``): the last
        # one committed, else where it already was; None when it holds none.
        "revision": revisions[-1]["id"] if revisions else after,
        "prefix": prefix,
        "pushed": pushed,
        "remote": remote,
        "tags": tags,
        "tags_pushed": tags_pushed,
    }
