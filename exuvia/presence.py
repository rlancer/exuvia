"""Who has a project's workbench open right now, and on which node.

Each workbench tab makes up a session id when it loads and opens the
project's event stream (``GET /api/events?session=<id>``) with it: the
stream being open is the session being here, so a closed tab leaves as soon
as the server sees its stream end, with no heartbeat to miss. While it is
here the tab says what it is on (``POST /api/presence``): the node it has
selected, and whether it has edits to that node it has not saved.

Every change goes out on the project's event stream as
``{"type": "presence", "sessions": [...]}``, the whole list, so a page never
has to ask. Each entry is who the session is (the signed-in person's name and
user id, or none: a hub nobody signs in to, a share link, ``exuvia serve``),
what it is on, and when it came. Someone let in by a share link alone gets
the list without names, user ids or other tabs' session ids (``shown``).

It lives in the process, beside the event bus it rides on: a hub run as
several replicas sees, on each, the tabs whose streams that replica serves.
Nothing is written anywhere; a restart starts with nobody here, and every
tab joins again as its stream reconnects.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Callable

from . import auth

# A session id is the page's own, made by ``crypto.randomUUID()``; anything
# longer or stranger is not one.
MAX_SESSION = 64
MAX_NODE = 128


def valid_session(session: str | None) -> bool:
    return bool(session) and len(session) <= MAX_SESSION and all(c.isalnum() or c in "-_" for c in session)  # type: ignore[union-attr]


@dataclass
class _Session:
    name: str | None   # the signed-in person, by name (auth.Identity.id); None when nobody is
    user: str | None   # their user id (users.py)
    link: bool         # let in by a share link alone
    since: float
    streams: int = 0   # event streams open with this id (a reconnect can overlap the old one)
    node: str | None = None
    editing: bool = False

    def as_dict(self, session: str) -> dict[str, Any]:
        return {
            "session": session, "name": self.name, "user": self.user, "link": self.link,
            "since": self.since, "node": self.node, "editing": self.editing,
        }


@dataclass
class Presence:
    publish: Callable[[dict[str, Any]], None]
    _sessions: dict[str, _Session] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _salt: bytes = field(default_factory=lambda: secrets.token_bytes(16))

    @staticmethod
    def _who() -> tuple[str | None, str | None, bool]:
        ident = auth.current()
        if ident is None:
            return None, None, False
        if ident.method == "link" and not ident.uid and not ident.id:
            return None, None, True
        return ident.id or None, ident.uid, False

    @classmethod
    def by_link(cls) -> bool:
        """Whether the request being served was let in by a share link alone."""
        return cls._who()[2]

    def shown(self, sessions: list[dict[str, Any]], *, by_link: bool, own: str | None = None) -> list[dict[str, Any]]:
        """``sessions`` as a viewer may see them. Someone let in by a share
        link alone is not signed in: they see that others are here and on
        which node, not who (no name, no user id). Nor do they get another
        tab's session id (``own`` is theirs): every link visitor is the same
        nobody to ``_owns``, so one could speak for another's tab with it.
        In its place, an id of its own that stays the same for that tab."""
        if not by_link:
            return sessions
        return [
            s if own is not None and s["session"] == own
            else {**s, "session": hashlib.sha256(self._salt + s["session"].encode()).hexdigest()[:32], "name": None, "user": None}
            for s in sessions
        ]

    def _owns(self, s: _Session) -> bool:
        """Whether the request being served is the one who opened ``s``: a
        session's node is set only by whoever it is."""
        name, user, link = self._who()
        return (s.name, s.user, s.link) == (name, user, link)

    def join(self, session: str) -> bool:
        """An event stream with ``session`` opened (as the request's identity).
        False when the id is someone else's: that stream adds nobody, and must
        not ``leave`` when it closes (it would take them away)."""
        with self._lock:
            s = self._sessions.get(session)
            if s is not None and not self._owns(s):
                return False
            if s is None:
                name, user, link = self._who()
                s = self._sessions[session] = _Session(name, user, link, since=time.time())
            s.streams += 1
            fresh = s.streams == 1
        if fresh:
            self._announce()
        return True

    def leave(self, session: str) -> None:
        """An event stream that ``join`` counted for ``session`` closed."""
        with self._lock:
            s = self._sessions.get(session)
            if s is None:
                return
            s.streams -= 1
            if s.streams > 0:
                return
            del self._sessions[session]
        self._announce()

    def update(self, session: str, node: str | None, editing: bool) -> bool:
        """Say what ``session`` is on. False when no stream is open with it
        (or it is someone else's): the page joins with its stream first."""
        node = node or None
        editing = bool(editing and node)
        with self._lock:
            s = self._sessions.get(session)
            if s is None or not self._owns(s):
                return False
            if (s.node, s.editing) == (node, editing):
                return True
            s.node, s.editing = node, editing
        self._announce()
        return True

    def sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted((s.as_dict(k) for k, s in self._sessions.items()), key=lambda d: (d["since"], d["session"]))

    def _announce(self) -> None:
        self.publish({"type": "presence", "sessions": self.sessions()})
