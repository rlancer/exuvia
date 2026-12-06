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
Changes that come together (a restart
reconnects every tab at once) go out as one list, ANNOUNCE_S after the first.

A stream can stay open on a connection that is gone without a word (a
laptop put to sleep): the server learns of it only when a write fails,
which can take a quarter of an hour. So a tab also says it is still here,
by posting what it is on every HEARTBEAT_S, and a session not heard from
for AWAY_S is off the list until it is heard from again.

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
# How long the announcement of a change waits for others to go out with it.
ANNOUNCE_S = 0.25
# How often a workbench tab says it is here (ui/src/App.tsx), and how long a
# session not heard from (no join, no POST /presence) stays on the list. A
# hidden tab closes its stream within a minute, so the tabs that heartbeat
# are visible ones, whose timers run on time.
HEARTBEAT_S = 30
AWAY_S = 90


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
    heard: float = field(default_factory=time.monotonic)  # its last join or POST /presence

    def as_dict(self, session: str) -> dict[str, Any]:
        return {
            "session": session, "name": self.name, "user": self.user, "link": self.link,
            "since": self.since, "node": self.node, "editing": self.editing,
        }


@dataclass
class Presence:
    publish: Callable[[dict[str, Any]], None]
    # How long an announcement waits for more changes to go out with it (0: not at all).
    delay: float = ANNOUNCE_S
    _sessions: dict[str, _Session] = field(default_factory=dict)
    # Sessions not heard from for AWAY_S, whose streams are still open: off the list.
    _away: dict[str, _Session] = field(default_factory=dict)
    _lock: threading.Lock = field(default_factory=threading.Lock)
    _salt: bytes = field(default_factory=lambda: secrets.token_bytes(16))
    _pending: threading.Timer | None = None
    _next_away: float = 0.0  # no session can be away before this (monotonic)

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
            s = self._sessions.get(session) or self._away.get(session)
            if s is not None and not self._owns(s):
                return False
            back = self._back(session)
            if s is None:
                name, user, link = self._who()
                s = self._sessions[session] = _Session(name, user, link, since=time.time())
            s.streams += 1
            s.heard = time.monotonic()
            fresh = s.streams == 1 or back
        if fresh:
            self._announce()
        return True

    def leave(self, session: str) -> None:
        """An event stream that ``join`` counted for ``session`` closed."""
        with self._lock:
            s = self._sessions.get(session) or self._away.get(session)
            if s is None:
                return
            s.streams -= 1
            if s.streams > 0:
                return
            if self._away.pop(session, None) is not None:
                return  # already off the list
            del self._sessions[session]
        self._announce()

    def update(self, session: str, node: str | None, editing: bool) -> bool:
        """Say what ``session`` is on. False when no stream is open with it
        (or it is someone else's): the page joins with its stream first."""
        node = node or None
        editing = bool(editing and node)
        with self._lock:
            s = self._sessions.get(session) or self._away.get(session)
            if s is None or not self._owns(s):
                return False
            s.heard = time.monotonic()  # the same again is the tab's heartbeat
            back = self._back(session)
            if (s.node, s.editing) == (node, editing) and not back:
                return True
            s.node, s.editing = node, editing
        self._announce()
        return True

    def _back(self, session: str) -> bool:
        """Put an away session back on the list (under the lock). True when it was away."""
        s = self._away.pop(session, None)
        if s is None:
            return False
        self._sessions[session] = s
        return True

    def sweep(self) -> None:
        """Take off the list every session not heard from for AWAY_S. Cheap
        to call often (each event stream calls it as it waits): it looks at
        the sessions only once one of them can have gone away."""
        now = time.monotonic()
        if now < self._next_away:
            return
        with self._lock:
            gone = [k for k, s in self._sessions.items() if now - s.heard >= AWAY_S]
            for k in gone:
                self._away[k] = self._sessions.pop(k)
            self._next_away = min((s.heard for s in self._sessions.values()), default=now) + AWAY_S
        if gone:
            self._announce()

    def sessions(self) -> list[dict[str, Any]]:
        with self._lock:
            return sorted((s.as_dict(k) for k, s in self._sessions.items()), key=lambda d: (d["since"], d["session"]))

    def _announce(self) -> None:
        """Send the list; with ``delay``, once for every change in that time:
        when 300 tabs joined at once, each join sent the whole list to every
        tab, and the work grew with the cube of the tabs."""
        if self.delay <= 0:
            self._send()
            return
        with self._lock:
            if self._pending is not None:
                return  # one is on its way, and will carry this change
            self._pending = timer = threading.Timer(self.delay, self._send)
            timer.daemon = True
        timer.start()

    def _send(self) -> None:
        with self._lock:
            self._pending = None
        self.publish({"type": "presence", "sessions": self.sessions()})
