"""A project's code history: every saved version of its files (code
revisions), named versions of the whole project (code tags), and restoring
an old version. ``RevisionsMixin`` is that part of ``Workspace``
(workspace.py); ``acting_as`` says who a change is from."""

from __future__ import annotations

import re
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path
from typing import Any, Iterator

from . import auth
from .project import NODE_SUFFIXES, VIEW_DIR, _hash
from .store import CodeChange, clean_origin

# Project files besides nodes/ whose versions are kept as code revisions.
VERSIONED_FILES = ("exuvia.json", "AGENTS.md", "pyproject.toml", "package.json")
# A code tag's name: what git takes as a tag (`exuvia mirror` makes one of
# each), kept short and plain: v1, v1.2.0, q3-review, before_refactor.
TAG_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9_])?")
TAG_MESSAGE_CHARS = 2000

# Who is changing the code right now (the agent, an API caller, ...). Code
# revisions record it; a change nobody claimed came from editing the files.
_ORIGIN: ContextVar[str | None] = ContextVar("exuvia_origin", default=None)


@contextmanager
def acting_as(origin: str) -> Iterator[None]:
    """Attribute code changes made inside this block to ``origin``."""
    token = _ORIGIN.set(clean_origin(origin, "api"))
    try:
        yield
    finally:
        _ORIGIN.reset(token)


class RevisionsMixin:
    """The code revisions and tags of a ``Workspace``. Uses the workspace's
    ``project``, ``store``, ``graph`` and ``bus``, its ``editing()`` and
    ``reload()``, ``view_info()`` (views.py), and its edit lock
    (``_edit_lock``, held while a tag is made)."""

    # -- code revisions ------------------------------------------------------
    def _code_files(self) -> dict[str, tuple[str | None, str | None, Path]]:
        """Every versioned file: relative path -> (node, view, path), where
        node / view name what the file belongs to (None for neither)."""
        root = self.project.root
        files: dict[str, tuple[str | None, str | None, Path]] = {}
        for p in sorted(self.project.nodes_dir.iterdir()):
            if p.is_file() and p.suffix in NODE_SUFFIXES:
                node = None if p.name.startswith("_") else p.stem
                files[p.relative_to(root).as_posix()] = (node, None, p)
        for rel in self.project.helper_files():  # shared modules under lib/
            files[rel] = (None, None, root / rel)
        for view, rel in self.project.all_view_files():  # views/<name>/...
            files[rel] = (None, view, root / rel)
        for rel in self.project.doc_files():  # README.md and docs/**/*.md
            files[rel] = (None, None, root / rel)
        for name in VERSIONED_FILES:
            p = root / name
            if p.is_file():
                files[name] = (None, None, p)
        return files

    def record_code(self, origin: str, author: str | None = None, author_user: str | None = None) -> int:
        """Store a revision for every versioned file whose content differs
        from its latest revision, and for every one that disappeared, saved
        by ``author`` (a signed-in person's name; ``author_user`` their user
        id) through ``origin``. Returns how
        many were recorded."""
        latest = self.store.latest_code()
        changes: list[CodeChange] = []
        files = self._code_files()
        for rel, (node, view, path) in files.items():
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue  # mid-write or not text; the next reload sees it
            digest = _hash(text)
            if latest.get(rel) != digest:
                changes.append((rel, node, view, digest, text))
        for rel, digest in latest.items():
            if digest is not None and rel not in files:
                changes.append((rel, _node_of(rel), _view_of(rel), None, None))
        n = self.store.record_code(changes, origin, author=author, author_user=author_user)
        if n:
            self.bus.touch()
            self._code_saved()
        return n

    def _code_saved(self) -> None:
        """Tell the hub (its backup) the code or its tags changed."""
        hook = getattr(self, "code_saved", None)
        if hook is not None:
            hook()

    def code_revisions(
        self, node: str | None = None, limit: int = 200, *, view: str | None = None, path: str | None = None
    ) -> list[dict[str, Any]]:
        """Saved versions newest first (one node's, one view's files, one file's, or every file's)."""
        current = self._current_hashes()
        return [
            {**r, "current": r["hash"] is not None and current.get(r["path"]) == r["hash"]}
            for r in self.store.code_revisions(node=node, view=view, path=path, limit=limit)
        ]

    def code_source(self, digest: str) -> str | None:
        return self.store.code_source(digest)

    def run_source(self, run_id: str) -> dict[str, Any] | None:
        """The code a run executed, when its version was recorded."""
        run = self.store.run(run_id)
        if run is None:
            return None
        digest = run.get("code_hash")
        return {
            "run_id": run_id,
            "node": run["node"],
            "code_hash": digest,
            "source": self.store.code_source(digest) if digest else None,
            "code_current": bool(
                digest and (n := self.graph.nodes.get(run["node"])) is not None and n.code_hash == digest
            ),
        }

    def _current_hashes(self) -> dict[str, str]:
        """Each code file's content hash as it is on disk now, by path."""
        out = {}
        for rel, (_, _, p) in self._code_files().items():
            try:
                out[rel] = _hash(p.read_text(encoding="utf-8"))
            except (OSError, UnicodeDecodeError):
                continue
        return out

    # -- code tags ---------------------------------------------------------
    def create_tag(self, name: str, message: str | None = None, revision: str | None = None) -> dict[str, Any]:
        """Name the whole project's code as it is now, or as of ``revision``
        (the save it belongs to, whole). ValueError for a bad or taken name,
        KeyError when there is no such revision (or no code at all yet)."""
        name = (name or "").strip()
        if not TAG_NAME.fullmatch(name) or ".." in name or name.endswith(".lock"):
            raise ValueError(
                f"not a tag name: {name!r}. Use letters, digits, '.', '_' and '-' (up to 64, starting and ending "
                "with a letter or digit), e.g. v1, v1.2.0 or q3-review"
            )
        message = (message or "").strip()
        if len(message) > TAG_MESSAGE_CHARS:
            raise ValueError(f"the message is {len(message)} characters: keep it under {TAG_MESSAGE_CHARS}")
        with self._edit_lock:
            if not revision:
                # Edits on disk nobody recorded yet are part of "now".
                self.record_code("file")
            end = self.store.save_end(revision or "")
            if end is None:
                raise KeyError(f"no revision {revision}" if revision else "there is no saved code to tag yet")
            tag = self.store.create_tag(name, end, message, author=auth.current_id(), author_user=auth.current_uid())
        self.bus.publish({"type": "tags"})
        self._code_saved()
        return tag

    def code_tags(self) -> list[dict[str, Any]]:
        """Every tag, newest first, each with how many files it holds and how
        many of them differ from the code now (changed, deleted or added since)."""
        current = self._current_hashes()
        out = []
        for t in self.store.code_tags():
            files = self.store.code_at(t["revision"])
            changed = sum(1 for p, r in files.items() if current.get(p) != r["hash"])
            changed += sum(1 for p in current if p not in files)
            out.append({**t, "files": len(files), "changed_since": changed})
        return out

    def code_tag(self, name: str) -> dict[str, Any]:
        """One tag and every file it holds, each beside the file now:
        ``status`` is ``same``, ``changed``, ``deleted`` (gone since) or
        ``added`` (new since; ``hash`` is null). KeyError when there is no such tag."""
        tag = self.store.code_tag(name)
        if tag is None:
            raise KeyError(f"no tag {name}")
        files = self.store.code_at(tag["revision"])
        current = self._current_hashes()
        rows = []
        for path in sorted(set(files) | set(current)):
            r = files.get(path)
            now = current.get(path)
            status = "added" if r is None else "deleted" if now is None else "same" if now == r["hash"] else "changed"
            rows.append({
                "path": path,
                "node": r["node"] if r else _node_of(path),
                "view": r["view"] if r else _view_of(path),
                "hash": r["hash"] if r else None,
                "revision": r["id"] if r else None,
                "saved_at": r["saved_at"] if r else None,
                "current_hash": now,
                "status": status,
            })
        return {**tag, "files": rows}

    def tag_source(self, name: str, path: str) -> str:
        """The text of ``path`` as tag ``name`` holds it. KeyError when there
        is no such tag, or the tag holds no such file."""
        tag = self.store.code_tag(name)
        if tag is None:
            raise KeyError(f"no tag {name}")
        r = self.store.code_at(tag["revision"]).get(path)
        source = self.store.code_source(r["hash"]) if r else None
        if source is None:
            raise KeyError(f"tag {name} holds no file {path}")
        return source

    def delete_tag(self, name: str) -> None:
        """Remove a tag (the code it named stays in the history). KeyError when there is none."""
        if not self.store.delete_tag(name):
            raise KeyError(f"no tag {name}")
        self.bus.publish({"type": "tags"})
        self._code_saved()

    def restore_node(self, name: str, digest: str) -> None:
        """Write a recorded version of node ``name`` back as its current
        code. A restore is itself a new revision; history only grows."""
        rev = self.store.code_revision_of(digest, node=name)
        source = self.store.code_source(digest)
        if rev is None or source is None:
            raise KeyError(f"no saved version {digest} of {name}")
        kind = NODE_SUFFIXES.get(Path(rev["path"]).suffix, "python")
        with acting_as("restore"):
            with self.editing():
                self.project.write_node(name, source, kind)
                self.reload()

    def restore_view_file(self, name: str, rel: str, digest: str) -> dict[str, Any]:
        """Write a recorded version of file ``rel`` of view ``name`` back (a
        deleted file or view comes back). Raises KeyError when no such version
        was recorded, ValueError for a bad name or path."""
        self.project.view_file_path(name, rel)
        path = f"{VIEW_DIR}/{name}/{rel}"
        source = self.store.code_source(digest)
        if source is None or self.store.code_revision_of(digest, path=path) is None:
            raise KeyError(f"no saved version {digest} of {path}")
        with acting_as("restore"):
            with self.editing():
                self.project.write_view_file(name, rel, source)
                self.reload()
        return self.view_info(name)


def _view_of(rel: str) -> str | None:
    parts = rel.split("/")
    return parts[1] if len(parts) >= 3 and parts[0] == VIEW_DIR else None


def _node_of(rel: str) -> str | None:
    p = Path(rel)
    if p.parent.as_posix() == "nodes" and p.suffix in NODE_SUFFIXES and not p.name.startswith("_"):
        return p.stem
    return None
