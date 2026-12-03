"""Email through an SMTP relay: who was shared on what, access requests, and
failed runs.

Off until ``EXUVIA_SMTP_URL`` names the relay and ``EXUVIA_MAIL_FROM`` the
sender::

    EXUVIA_SMTP_URL=smtp://relay.internal:25            # plain, no login
    EXUVIA_SMTP_URL=smtp+starttls://user:pw@smtp.example.com:587
    EXUVIA_SMTP_URL=smtps://user:pw@smtp.example.com     # TLS from the start, port 465
    EXUVIA_MAIL_FROM="exuvia <exuvia@example.com>"

``smtp://`` sends in the clear (the usual internal relay on port 25);
``smtp+starttls://`` (port 587) and ``smtps://`` (port 465) insist on TLS and
check the relay's certificate against the system's CAs (``SSL_CERT_FILE``
adds your own). A user name and password in the URL log in; percent-encode
any ``@``, ``:`` or ``/`` in them.

What is sent (hub_* by server.py, failed runs by workspace.py):

* **Shared with you.** A project or group shared with someone by name or by
  email, or their role on it changed, or their access request approved: to
  them. Nothing goes to whoever made the change, nor about ownership a
  person gave themselves.
* **Made owner.** Ownership of a project or group handed to someone: to them.
* **Access requested.** Someone asks for a role on a project: to its owner,
  or to the hub's admins when it has none. Asking again for the same role
  sends nothing new.
* **Run failed.** As the failure webhook (notify.py), to the addresses in a
  project's ``failure_email`` or ``EXUVIA_FAILURE_EMAIL``.

Links come from ``EXUVIA_PUBLIC_URL``; without it a message names the
project and the hub can't be linked. Delivery is one try on a short-lived
thread with a short timeout, so it never holds up the request or run that
caused it; a failure is printed to stderr and dropped (no retries, no
queue).
"""

from __future__ import annotations

import os
import smtplib
import ssl
import sys
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, make_msgid, parseaddr
from typing import Any
from urllib.parse import unquote, urlsplit

from .notify import DEFAULT_TRIGGERS, MAX_ERROR, _triggers

TIMEOUT = 10.0
SCHEMES = {"smtp": 25, "smtp+starttls": 587, "smtps": 465}

_threads: set[threading.Thread] = set()
_lock = threading.Lock()
_warned: set[str] = set()


@dataclass(frozen=True)
class Relay:
    scheme: str
    host: str
    port: int
    user: str | None
    password: str | None
    sender: str


def _warn_once(key: str, text: str) -> None:
    with _lock:
        if key in _warned:
            return
        _warned.add(key)
    print(f"exuvia: {text}", file=sys.stderr)


def parse_relay(url: str, sender: str) -> Relay:
    """The relay a ``EXUVIA_SMTP_URL`` names. ValueError when it can't be used."""
    parts = urlsplit(url.strip())
    scheme = parts.scheme.lower()
    if scheme not in SCHEMES:
        raise ValueError(f"EXUVIA_SMTP_URL must start with {', '.join(s + '://' for s in SCHEMES)}")
    if not parts.hostname:
        raise ValueError("EXUVIA_SMTP_URL names no host")
    try:
        port = parts.port or SCHEMES[scheme]
    except ValueError as e:
        raise ValueError(f"EXUVIA_SMTP_URL: {e}") from None
    name, addr = parseaddr(sender)
    if "@" not in addr:
        raise ValueError(f"EXUVIA_MAIL_FROM {sender!r} is not an email address")
    return Relay(
        scheme, parts.hostname, port,
        unquote(parts.username) if parts.username else None,
        unquote(parts.password) if parts.password is not None else None,
        sender.strip(),
    )


def relay() -> Relay | None:
    """The configured relay, or None when email is off (or misconfigured,
    which is said once on stderr)."""
    url = os.environ.get("EXUVIA_SMTP_URL", "").strip()
    if not url:
        return None
    sender = os.environ.get("EXUVIA_MAIL_FROM", "").strip()
    if not sender:
        _warn_once("from", "EXUVIA_SMTP_URL is set but EXUVIA_MAIL_FROM is not, so no email is sent")
        return None
    try:
        return parse_relay(url, sender)
    except ValueError as e:
        _warn_once(f"url:{url}", f"{e}, so no email is sent")
        return None


def enabled() -> bool:
    return relay() is not None


def public_url() -> str:
    return os.environ.get("EXUVIA_PUBLIC_URL", "").strip().rstrip("/")


# -- sending ---------------------------------------------------------------------


def _connect(r: Relay) -> smtplib.SMTP:
    if r.scheme == "smtps":
        return smtplib.SMTP_SSL(r.host, r.port, timeout=TIMEOUT, context=ssl.create_default_context())
    smtp = smtplib.SMTP(r.host, r.port, timeout=TIMEOUT)
    if r.scheme == "smtp+starttls":
        smtp.starttls(context=ssl.create_default_context())
    return smtp


def _deliver(r: Relay, msg: EmailMessage) -> None:
    """Hand one message to the relay. Raises what smtplib raises."""
    with _connect(r) as smtp:
        if r.user:
            smtp.login(r.user, r.password or "")
        smtp.send_message(msg)


def _send(r: Relay, msg: EmailMessage, what: str) -> None:
    try:
        _deliver(r, msg)
    except Exception as e:  # noqa: BLE001 - an email that fails must never fail what it reports
        print(f"exuvia: could not email {what} to {msg['To']}: {e}", file=sys.stderr)
    finally:
        with _lock:
            _threads.discard(threading.current_thread())


def message(r: Relay, to: list[str], subject: str, body: str) -> EmailMessage:
    msg = EmailMessage()
    msg["From"] = r.sender
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=parseaddr(r.sender)[1].rpartition("@")[2] or None)
    msg["Auto-Submitted"] = "auto-generated"  # RFC 3834: out-of-office replies stay away
    msg.set_content(body)
    return msg


def send(to: list[str] | str, subject: str, body: str, what: str = "a notification") -> bool:
    """Send in the background, when email is on and there is someone to send
    to. Not a daemon thread, so a CLI run still delivers before it exits
    (waiting at most TIMEOUT). Returns whether a send was started."""
    r = relay()
    addrs = [a for a in (to if isinstance(to, list) else [to]) if a and "@" in a]
    if r is None or not addrs:
        return False
    msg = message(r, list(dict.fromkeys(addrs)), subject, body)
    t = threading.Thread(target=_send, args=(r, msg, what), name="exuvia-mail")
    with _lock:
        _threads.add(t)
    t.start()
    return True


def wait(timeout: float = TIMEOUT + 1) -> None:
    """Block until messages in flight are handed over (tests, shutdown)."""
    with _lock:
        threads = list(_threads)
    for t in threads:
        t.join(timeout)


# -- what the hub sends ----------------------------------------------------------

ROLE_WORDS = {"viewer": "view", "editor": "edit"}
FOOTER = "\n\n--\nSent by exuvia{where}.\n"


def _footer() -> str:
    base = public_url()
    return FOOTER.format(where=f" at {base}" if base else "")


def project_link(project: str) -> str | None:
    base = public_url()
    return f"{base}/p/{project}/" if base else None


def group_link(gid: str) -> str | None:
    base = public_url()
    return f"{base}/?group={gid}" if base else None


def _open(link: str | None, what: str) -> str:
    return f"\n\nOpen {what}: {link}" if link else ""


def shared(
    to: str, *, actor: str, kind: str, name: str, link: str | None, role: str,
    change: str = "new",
) -> bool:
    """Tell ``to`` they got ``role`` on a project or group (``kind``).
    ``change``: ``new`` (shared with them), ``changed`` (another role) or
    ``approved`` (what they asked for)."""
    can = ROLE_WORDS.get(role, role)
    if change == "approved":
        subject = f"{actor} approved your request for {name}"
        lead = f"{actor} approved your request: you can now {can} the {kind} \"{name}\" ({role})."
    elif change == "changed":
        subject = f"Your access to {name} changed"
        lead = f"{actor} changed your access to the {kind} \"{name}\": you can now {can} it ({role})."
    else:
        subject = f"{actor} shared \"{name}\" with you"
        lead = f"{actor} shared the {kind} \"{name}\" with you: you can {can} it ({role})."
        if kind == "group":
            subject = f"{actor} added you to the group \"{name}\""
            lead = f"{actor} added you to the group \"{name}\": you can {can} its projects ({role})."
    return send(to, subject, lead + _open(link, f"the {kind}") + _footer(), f"{kind} sharing")


def made_owner(to: str, *, actor: str, kind: str, name: str, link: str | None) -> bool:
    body = (
        f"{actor} made you the owner of the {kind} \"{name}\". You now decide who can open and change it."
        + _open(link, f"the {kind}") + _footer()
    )
    return send(to, f"You now own \"{name}\"", body, f"{kind} ownership")


def access_requested(
    to: list[str], *, requester: str, name: str, link: str | None, role: str, message_text: str = "",
) -> bool:
    can = ROLE_WORDS.get(role, role)
    body = f"{requester} asks to {can} the project \"{name}\" ({role})."
    if message_text.strip():
        quoted = "\n".join(f"> {line}" for line in message_text.strip().splitlines())
        body += f"\n\nTheir message:\n{quoted}"
    body += "\n\nApprove or dismiss it in the project's Share dialog."
    return send(to, f"{requester} requests access to \"{name}\"", body + _open(link, "the project") + _footer(),
                "an access request")


class HubNotices:
    """The emails the hub's sharing routes send (server.py), worked out from
    the user list. Each method sends nothing when email is off and never
    raises: the change it reports is already made."""

    def __init__(self, users: Any):
        self.users = users

    def _actor(self) -> tuple[str | None, str]:
        """(user id, name) of whoever made the change."""
        from . import auth

        ident = auth.current()
        if ident is None:
            return None, "The hub's admin"
        user = self.users.get(ident.uid) if ident.uid and self.users is not None else None
        return ident.uid, (user.name if user else ident.id) or "Someone"

    def _address(self, principal: str, actor_uid: str | None) -> str | None:
        """Where a member (``user:<id>`` or ``email:<address>``) gets mail:
        None for whoever made the change and for a disabled user."""
        kind, _, key = principal.partition(":")
        if kind == "email":
            if actor_uid and self.users is not None:
                me = self.users.get(actor_uid)
                if me is not None and (me.email or "") == key:
                    return None
            return key
        if kind != "user" or key == actor_uid or self.users is None:
            return None
        user = self.users.get(key)
        return user.email if user is not None and not user.disabled else None

    def _guard(self, what: str, fn: Any) -> None:
        if not enabled():
            return
        try:
            fn()
        except Exception as e:  # noqa: BLE001 - the change is made; a notice that fails must not undo it
            print(f"exuvia: no email about {what}: {e}", file=sys.stderr)

    def granted(
        self, principal: str, before: str | None, role: str, *, kind: str, name: str, link: str | None,
        approved: bool = False,
    ) -> None:
        """``principal`` has ``role`` now, and had ``before`` (None: nothing)."""
        if before == role and not approved:
            return

        def go() -> None:
            uid, actor = self._actor()
            to = self._address(principal, uid)
            if to:
                change = "approved" if approved else ("changed" if before else "new")
                shared(to, actor=actor, kind=kind, name=name, link=link, role=role, change=change)

        self._guard(f"sharing {name}", go)

    def owner_changed(self, before: str | None, after: str, *, kind: str, name: str, link: str | None) -> None:
        if before == after:
            return

        def go() -> None:
            uid, actor = self._actor()
            to = self._address(f"user:{after}", uid)
            if to:
                made_owner(to, actor=actor, kind=kind, name=name, link=link)

        self._guard(f"the owner of {name}", go)

    def requested(
        self, owner_id: str | None, requester: str, role: str, message_text: str, *, name: str, link: str | None,
    ) -> None:
        """Tell the project's owner (or, with none, the hub's admins) that
        ``requester`` asks for ``role``."""

        def go() -> None:
            if self.users is None:
                return
            who = self.users.get(requester)
            owner = self.users.get(owner_id) if owner_id else None
            if owner is not None and not owner.disabled:
                to = [owner.email] if owner.email else []
            else:
                to = [
                    u["email"] for u in self.users.list()
                    if u["email"] and not u["disabled"] and (u["role"] == "admin" or u["pinned_admin"])
                ]
            access_requested(to, requester=who.name if who else requester, name=name, link=link, role=role,
                             message_text=message_text)

        self._guard(f"an access request for {name}", go)


# -- failed runs -----------------------------------------------------------------


def _addresses(value: Any) -> list[str]:
    if isinstance(value, str):
        value = [value]
    if not isinstance(value, (list, tuple)):
        return []
    found = getaddresses([str(v) for v in value if v])
    return [addr for _, addr in found if "@" in addr]


def failure_email(config: dict[str, Any]) -> tuple[list[str], frozenset[str] | None] | None:
    """(addresses, triggers) for a project config, falling back to
    ``EXUVIA_FAILURE_EMAIL``. None when nobody is to be told (or the project
    turned it off)::

        "failure_email": "data-team@example.com"
        "failure_email": ["a@example.com", "b@example.com"]
        "failure_email": {"to": "a@example.com", "triggers": "all"}
        "failure_email": false
    """
    if "failure_email" in config:
        raw = config["failure_email"]
        if not raw:
            return None
        if isinstance(raw, dict):
            to, triggers = _addresses(raw.get("to")), _triggers(raw.get("triggers"))
        else:
            to, triggers = _addresses(raw), DEFAULT_TRIGGERS
        return (to, triggers) if to else None
    to = _addresses(os.environ.get("EXUVIA_FAILURE_EMAIL", "").split(","))
    if not to:
        return None
    return to, _triggers(os.environ.get("EXUVIA_FAILURE_TRIGGERS"))


def _when(ts: float | None) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if ts else "?"


def run_failed(to: list[str], project: str, run: dict[str, Any], *, ui: str | None, api: str | None) -> bool:
    """Tell ``to`` that a run failed. ``ui``: the project's page; ``api``:
    the run's record (both None without EXUVIA_PUBLIC_URL)."""
    error = (run.get("error") or "").strip() or "no error message"
    if len(error) > MAX_ERROR:
        error = error[: MAX_ERROR - 1] + "…"
    last = error.splitlines()[-1]  # tracebacks end with the exception
    lines = [
        f"{run['node']} failed in {project} ({run.get('trigger')} run, finished {_when(run.get('finished_at'))}).",
        "",
        last,
    ]
    params = run.get("params") or {}
    if params:
        lines += ["", "Params: " + ", ".join(f"{k}={v}" for k, v in params.items())]
    lines += ["", "Error:", error]
    if ui:
        lines += ["", f"Open the project: {ui}"]
    if api:
        lines += [f"The run: {api}"]
    subject = f"[exuvia] {project} / {run['node']} failed: {last[:120]}"
    return send(to, subject, "\n".join(lines) + _footer(), f"the failure of {run['node']}")

