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
any ``@``, ``:``, ``/``, ``?`` or ``#`` in them. Or leave them out of the URL and set
``EXUVIA_SMTP_USERNAME`` and ``EXUVIA_SMTP_PASSWORD``, taken as they are.
Each of the three can come from a file, ``<NAME>_FILE`` (a mounted secret):
the CLI reads those at start, and ``relay()`` reads them too when exuvia was
started some other way. A message about a setting names the setting and the
file, never what is in them.

What is sent (hub_* by routes_sharing.py, failed runs and what nodes send by
workspace.py):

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
* **What a node sends.** ``exuvia.email(to, subject, markdown, view=...,
  attach=...)`` in a node, like ``exuvia.post``: kept with the run and sent
  only when it succeeds, as HTML and plain text, with a link to the view
  at the run's parameters. Runs exuvia starts on its own (a schedule, a
  cascade) and ``exuvia run`` send to the addresses given; a run someone
  started in the workbench, the agent or the API sends a test to that
  person alone; a live refresh or a backfill sends nothing. A cascade sends
  as the run that set it off (``timeline.as_trigger``): after a schedule, a
  push or ``exuvia run`` to the addresses given, after someone's run a test
  to that person.
  ``EXUVIA_MAIL_DOMAINS`` limits where nodes (and a project's
  ``failure_email``) may send. Pictures in a node's message
  (``exuvia.chart``, ``exuvia.image``, the view with ``picture=True``) are
  parts of the message; what the node could not draw itself a headless
  browser (render.py, ``EXUVIA_RENDER_URL``) draws as the email is sent.

Links come from ``EXUVIA_PUBLIC_URL``; without it a message names the
project and the hub can't be linked. Delivery is one try on a short-lived
thread with a short timeout, so it never holds up the request or run that
caused it; a failure is printed to stderr and dropped (no retries, no
queue). What a node sends is also recorded on its run (``runs.emails``, see
``Outcomes``): queued when it is handed to its thread, then accepted once the
relay has taken it, or failed with the reason; the run's log says the same.
"""

from __future__ import annotations

import base64
import inspect
import mimetypes
import os
import re
import smtplib
import ssl
import sys
import threading
from dataclasses import dataclass
from datetime import datetime, timezone
from email.message import EmailMessage
from email.utils import formatdate, getaddresses, make_msgid, parseaddr
from pathlib import Path
from typing import TYPE_CHECKING, Any, Callable
from urllib.parse import quote, unquote, urlencode, urlsplit

if TYPE_CHECKING:
    from .workspace import Workspace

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


_ENCODE = (
    "percent-encode any @, :, /, ? or # in its user name and password, "
    "or set EXUVIA_SMTP_USERNAME and EXUVIA_SMTP_PASSWORD"
)


def check_url(url: str) -> Any:
    """``EXUVIA_SMTP_URL`` split (urlsplit), or ValueError when it can't name
    a relay. The message never quotes the URL, which may hold a password.

    A relay URL is ``scheme://[user:password@]host[:port]`` and nothing
    more: anything after the host is turned away, since it is most often
    the rest of a password with an unencoded ``/``, ``?`` or ``#`` in it
    (``smtp://me:p@ss/word@host`` reads as the host ``ss``, the path
    ``/word@host``)."""
    parts = urlsplit(url.strip())
    if parts.scheme.lower() not in SCHEMES:
        raise ValueError(f"EXUVIA_SMTP_URL must start with {', '.join(s + '://' for s in SCHEMES)}")
    if not parts.hostname:
        raise ValueError("EXUVIA_SMTP_URL names no host")
    try:
        parts.port  # noqa: B018 - raises for a port that is not a number
    except ValueError:
        # urllib's own message would quote what came after the ":".
        raise ValueError(f"EXUVIA_SMTP_URL has a port that is not a number ({_ENCODE})") from None
    if parts.path not in ("", "/") or parts.query or parts.fragment or "?" in url or "#" in url:
        raise ValueError(f"EXUVIA_SMTP_URL has something after its host and port ({_ENCODE})")
    return parts


def parse_relay(url: str, sender: str, user: str | None = None, password: str | None = None) -> Relay:
    """The relay a ``EXUVIA_SMTP_URL`` names, logging in as ``user`` with
    ``password`` (``EXUVIA_SMTP_USERNAME`` / ``_PASSWORD``) when the URL
    carries no credentials of its own. ValueError when it can't be used; the
    message never quotes the URL, which may hold a password."""
    parts = check_url(url)
    scheme = parts.scheme.lower()
    port = parts.port or SCHEMES[scheme]
    name, addr = parseaddr(sender)
    if "@" not in addr:
        raise ValueError(f"EXUVIA_MAIL_FROM {sender!r} is not an email address")
    url_user = unquote(parts.username) if parts.username else None
    url_password = unquote(parts.password) if parts.password is not None else None
    if user or password is not None:
        if url_user or url_password is not None:
            raise ValueError(
                "EXUVIA_SMTP_URL has a user name or password and EXUVIA_SMTP_USERNAME or "
                "EXUVIA_SMTP_PASSWORD is set too: give the login in one place"
            )
        if not user:
            raise ValueError("EXUVIA_SMTP_PASSWORD is set but EXUVIA_SMTP_USERNAME is not")
        url_user, url_password = user, password
    return Relay(scheme, parts.hostname, port, url_user, url_password, sender.strip())


def setting(name: str) -> str | None:
    """A setting from the environment, or else from the file its
    ``<name>_FILE`` names (surrounding whitespace dropped), as the CLI's
    ``load_secret_files`` reads it at start. None when neither is given.
    ValueError, naming the setting and the path but not the contents, when
    the file can't be read or is empty."""
    value = os.environ.get(name, "").strip()
    if value:
        return value
    path = os.environ.get(f"{name}_FILE", "").strip()
    if not path:
        return None
    try:
        value = Path(path).expanduser().read_text(encoding="utf-8").strip()
    except OSError as e:
        raise ValueError(f"{name}_FILE: cannot read {path}: {e.strerror or type(e).__name__}") from None
    if not value:
        raise ValueError(f"{name}_FILE: {path} is empty")
    return value


def relay() -> Relay | None:
    """The configured relay, or None when email is off (or misconfigured,
    which is said once on stderr)."""
    try:
        url = setting("EXUVIA_SMTP_URL")
        if not url:
            return None
        user = setting("EXUVIA_SMTP_USERNAME")
        password = setting("EXUVIA_SMTP_PASSWORD")
    except ValueError as e:
        _warn_once(f"setting:{e}", f"{e}, so no email is sent")
        return None
    sender = os.environ.get("EXUVIA_MAIL_FROM", "").strip()
    if not sender:
        _warn_once("from", "EXUVIA_SMTP_URL is set but EXUVIA_MAIL_FROM is not, so no email is sent")
        return None
    try:
        return parse_relay(url, sender, user, password)
    except ValueError as e:
        # Keyed by the message, not the URL: the key never needs the secret.
        _warn_once(f"url:{e}", f"{e}, so no email is sent")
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


def _deliver(r: Relay, msg: EmailMessage) -> dict[str, Any]:
    """Hand one message to the relay. Raises what smtplib raises (every
    recipient refused among it); returns the recipients the relay refused
    when it took the message for the others, as smtplib reports them."""
    with _connect(r) as smtp:
        if r.user:
            smtp.login(r.user, r.password or "")
        return smtp.send_message(msg) or {}


def _send(
    r: Relay, msg: EmailMessage, what: str, on_error: Callable[[str], None] | None = None,
    on_sent: Callable[[list[str]], None] | None = None,
) -> None:
    """Deliver ``msg``; ``on_sent`` hears that the relay took it, with the
    addresses it refused (usually none), ``on_error`` why it did not."""
    try:
        refused = _deliver(r, msg)
    except Exception as e:  # noqa: BLE001 - an email that fails must never fail what it reports
        text = f"could not email {what} to {msg['To']}: {type(e).__name__}: {e}"
        print(f"exuvia: {text}", file=sys.stderr)
        if on_error is not None:
            try:
                on_error(text)
            except Exception:  # noqa: BLE001 - nor may saying so
                pass
    else:
        if on_sent is not None:
            try:
                on_sent(sorted(str(a) for a in refused))
            except Exception:  # noqa: BLE001 - nor may saying it went
                pass


def message(
    r: Relay, to: list[str], subject: str, body: str, *, html: str | None = None,
    attachments: list[tuple[str, str, bytes]] | None = None,
    inline: list[tuple[str, str, bytes]] | None = None,
) -> EmailMessage:
    """One message: ``body`` as plain text, ``html`` as its alternative, and
    ``attachments`` as (file name, MIME type, bytes). ``inline`` are the
    pictures the HTML shows, as (Content-ID, MIME type, bytes): parts beside
    the HTML (multipart/related), each shown where ``cid:<id>`` names it."""
    msg = EmailMessage()
    msg["From"] = r.sender
    msg["To"] = ", ".join(to)
    msg["Subject"] = subject
    msg["Date"] = formatdate(localtime=True)
    msg["Message-ID"] = make_msgid(domain=parseaddr(r.sender)[1].rpartition("@")[2] or None)
    msg["Auto-Submitted"] = "auto-generated"  # RFC 3834: out-of-office replies stay away
    msg.set_content(body)
    if html is not None:
        msg.add_alternative(html, subtype="html")
        if inline:
            part = msg.get_payload()[-1]
            for cid, mime, data in inline:
                maintype, _, subtype = mime.partition("/")
                part.add_related(data, maintype=maintype, subtype=subtype, cid=f"<{cid}>", disposition="inline",
                                 filename=f"{cid.partition('@')[0]}.{subtype.replace('jpeg', 'jpg')}")
    for name, mime, data in attachments or ():
        maintype, _, subtype = mime.partition("/")
        msg.add_attachment(data, maintype=maintype, subtype=subtype or "octet-stream", filename=name)
    return msg


def send(to: list[str] | str, subject: str, body: str, what: str = "a notification") -> bool:
    """Send in the background, when email is on and there is someone to send
    to. Not a daemon thread, so a CLI run still delivers before it exits
    (waiting at most TIMEOUT). Returns whether a send was started."""
    r = relay()
    addrs = [a for a in (to if isinstance(to, list) else [to]) if a and "@" in a]
    if r is None or not addrs:
        return False
    _start(_send, r, message(r, list(dict.fromkeys(addrs)), subject, body), what)
    return True


def _start(target: Callable[..., None], *args: Any) -> None:
    """Run ``target`` on a mail thread of its own, which ``wait`` joins."""

    def go() -> None:
        try:
            target(*args)
        finally:
            with _lock:
                _threads.discard(threading.current_thread())

    t = threading.Thread(target=go, name="exuvia-mail")
    with _lock:
        _threads.add(t)
    t.start()


def wait(timeout: float | None = TIMEOUT + 1) -> None:
    """Block until messages in flight are handed over (tests, shutdown),
    waiting at most ``timeout`` seconds for each; None waits for them all
    to end, which every step's own timeout bounds (the relay's, and the
    browser's for a picture)."""
    with _lock:
        threads = list(_threads)
    for t in threads:
        t.join(timeout)


# -- what the hub sends ----------------------------------------------------------

ROLE_WORDS = {"viewer": "view", "editor": "edit"}
# What the owner can let viewers do (sharing.VIEWER_OPTIONS), after "can" or "asks to".
OPTION_WORDS = {"run": "run what the views offer", "chat": "chat with the agent"}
FOOTER = "\n\n--\nSent by exuvia{where}.\n"


def _footer() -> str:
    base = public_url()
    return FOOTER.format(where=f" at {base}" if base else "")


def project_link(project: str) -> str | None:
    base = public_url()
    return f"{base}/p/{project}/" if base else None


def table_link(project: str, table: str) -> str | None:
    """One editable table's own page (ui/src/TableApp.tsx)."""
    base = public_url()
    return f"{base}/p/{project}/?table={table}" if base else None


def admin_project_link(project: str) -> str | None:
    """The project on the admin page, where an admin shares it."""
    base = public_url()
    return f"{base}/admin?section=projects&q={project}" if base else None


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


def tables_given(to: str, *, actor: str, name: str, tables: list[tuple[str, str | None]]) -> bool:
    """Tell ``to`` which editable tables of a project they may fill in: ``(name, link)`` each."""
    names = ", ".join(t for t, _ in tables)
    them = "it" if len(tables) == 1 else "them"
    body = (
        f"{actor} asked you to fill in {names}, in the project \"{name}\". You can add and change rows; what you enter is "
        f"saved as you go, with your name, and used by what the project builds on {them}."
        + "".join(_open(link, t) for t, link in tables) + _footer()
    )
    return send(to, f"{actor} gave you {names} to fill in", body, "a table to fill in")


def made_owner(to: str, *, actor: str, kind: str, name: str, link: str | None) -> bool:
    body = (
        f"{actor} made you the owner of the {kind} \"{name}\". You now decide who can open and change it."
        + _open(link, f"the {kind}") + _footer()
    )
    return send(to, f"You now own \"{name}\"", body, f"{kind} ownership")


def access_requested(
    to: list[str], *, requester: str, name: str, link: str | None, role: str, message_text: str = "",
) -> bool:
    if role in OPTION_WORDS:
        body = f"{requester} asks to {OPTION_WORDS[role]} in the project \"{name}\", which they can view."
    else:
        body = f"{requester} asks to {ROLE_WORDS.get(role, role)} the project \"{name}\" ({role})."
    if message_text.strip():
        quoted = "\n".join(f"> {line}" for line in message_text.strip().splitlines())
        body += f"\n\nTheir message:\n{quoted}"
    if role in OPTION_WORDS:
        body += "\n\nTurn it on for the project's viewers, or dismiss it, in the project's Share dialog."
    else:
        body += "\n\nApprove or dismiss it in the project's Share dialog."
    return send(to, f"{requester} requests access to \"{name}\"", body + _open(link, "the project") + _footer(),
                "an access request")


def option_allowed(to: str, *, actor: str, name: str, link: str | None, option: str) -> bool:
    """Tell ``to`` that what they asked for as a viewer is on."""
    lead = f"{actor} approved your request: viewers of the project \"{name}\" can now {OPTION_WORDS[option]}."
    return send(to, f"{actor} approved your request for {name}", lead + _open(link, "the project") + _footer(), "project sharing")


class HubNotices:
    """The emails the hub's sharing routes send (routes_sharing.py), worked out from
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

    def tables_given(self, uid: str, tables: list[str], *, name: str, project: str) -> None:
        def go() -> None:
            me, actor = self._actor()
            to = self._address(f"user:{uid}", me)
            if to:
                tables_given(to, actor=actor, name=name, tables=[(t, table_link(project, t)) for t in tables])

        self._guard(f"the tables of {name}", go)

    def owner_changed(self, before: str | None, after: str, *, kind: str, name: str, link: str | None) -> None:
        if before == after:
            return

        def go() -> None:
            uid, actor = self._actor()
            to = self._address(f"user:{after}", uid)
            if to:
                made_owner(to, actor=actor, kind=kind, name=name, link=link)

        self._guard(f"the owner of {name}", go)

    def option_on(self, uids: list[str], option: str, *, name: str, link: str | None) -> None:
        """Viewers can do ``option`` now: tell those who had asked (``uids``)."""

        def go() -> None:
            me, actor = self._actor()
            for uid in uids:
                to = self._address(f"user:{uid}", me)
                if to:
                    option_allowed(to, actor=actor, name=name, link=link, option=option)

        self._guard(f"what viewers can do in {name}", go)

    def requested(
        self, owner_id: str | None, requester: str, role: str, message_text: str, *, name: str, link: str | None,
        admin_link: str | None = None,
    ) -> None:
        """Tell the project's owner (or, with none, the hub's admins, with
        ``admin_link``) that ``requester`` asks for ``role``, or for one of
        the viewers' options (OPTION_WORDS)."""

        def go() -> None:
            if self.users is None:
                return
            who = self.users.get(requester)
            owner = self.users.get(owner_id) if owner_id else None
            to_link = link
            if owner is not None and not owner.disabled:
                to = [owner.email] if owner.email else []
            else:
                # An admin answers it on the admin page: opened by its own link, the project is theirs only as it is anyone's.
                to_link = admin_link
                to = [
                    u["email"] for u in self.users.list()
                    if u["email"] and not u["disabled"] and (u["role"] == "admin" or u["pinned_admin"])
                ]
            access_requested(to, requester=who.name if who else requester, name=name, link=to_link, role=role,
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

    A project's own addresses are held to ``EXUVIA_MAIL_DOMAINS``, like a
    node's: the project file is its editors', the limit the admin's.
    """
    if "failure_email" in config:
        raw = config["failure_email"]
        if not raw:
            return None
        if isinstance(raw, dict):
            to, triggers = _addresses(raw.get("to")), _triggers(raw.get("triggers"))
        else:
            to, triggers = _addresses(raw), DEFAULT_TRIGGERS
        to, left_out = _allowed(to)
        if left_out:
            print(f"exuvia: EXUVIA_MAIL_DOMAINS leaves out {', '.join(left_out)}: failed runs are not emailed to them", file=sys.stderr)
        return (to, triggers) if to else None
    to = _addresses(os.environ.get("EXUVIA_FAILURE_EMAIL", "").split(","))
    if not to:
        return None
    return to, _triggers(os.environ.get("EXUVIA_FAILURE_TRIGGERS"))


def _when(ts: float | None) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d %H:%M UTC") if ts else "?"


def _which_run(run: dict[str, Any]) -> str:
    """"schedule run"; for a cascade, the run that set it off: "cascade run
    after a push of raw_orders (run 812)", "… after a schedule run of …"."""
    of = run.get("cascade_from") or {}
    if run.get("trigger") != "cascade" or not of.get("node"):
        return f"{trigger_word(run.get('trigger') or 'manual')} run"
    how = "a push" if of.get("trigger") == "push" else a_run(of.get("trigger") or "manual")
    return f"cascade run after {how} of {of['node']} (run {of.get('id')})"


def run_failed(to: list[str], project: str, run: dict[str, Any], *, ui: str | None, api: str | None) -> bool:
    """Tell ``to`` that a run failed. ``ui``: the project's page; ``api``:
    the run's record (both None without EXUVIA_PUBLIC_URL)."""
    error = (run.get("error") or "").strip() or "no error message"
    if len(error) > MAX_ERROR:
        error = error[: MAX_ERROR - 1] + "…"
    first = error.splitlines()[0]  # a run's error is "Type: message": this names the exception
    lines = [
        f"{run['node']} failed in {project} ({_which_run(run)}, finished {_when(run.get('finished_at'))}).",
        "",
        first,
    ]
    params = run.get("params") or {}
    if params:
        lines += ["", "Params: " + ", ".join(f"{k}={v}" for k, v in params.items())]
    lines += ["", "Error:", error]
    if ui:
        lines += ["", f"Open the project: {ui}"]
    if api:
        lines += [f"The run: {api}"]
    subject = f"[exuvia] {project} / {run['node']} failed: {first[:120]}"
    return send(to, subject, "\n".join(lines) + _footer(), f"the failure of {run['node']}")



# -- what nodes send (exuvia.email) ------------------------------------------------

# Per run, and per email. Checked in the node (exuvia.email) and again here,
# where what a runner on someone's machine sends is not trusted.
MAX_EMAILS = 10
MAX_CHARS = 64 * 1024
MAX_SUBJECT = 200
MAX_TO = 50
MAX_ATTACHMENTS = 10
MAX_ATTACH_BYTES = 10 * 1024 * 1024  # all of one email's attachments together
MAX_IMAGES = 10
MAX_IMAGE_BYTES = 5 * 1024 * 1024  # all of one email's pictures together
MAX_CHART_SPEC = 1024 * 1024  # a chart the browser draws: its spec, data inside, as JSON
# The email is a column this wide (pixels) on a wide screen, and narrower on a
# phone; a picture is drawn at most CONTENT_WIDTH wide inside its padding.
PAGE_WIDTH = 640
CONTENT_WIDTH = PAGE_WIDTH - 2 * 24
IMAGE_TYPES = {"image/png", "image/jpeg", "image/gif"}
# Runs that email the addresses a node names: the ones exuvia starts on its
# own, and `exuvia run` (the way to run a project from cron). A run someone
# asked for any other way (the workbench, the agent, the API) sends a test to
# that person alone. A live refresh or a backfill sends nothing: a view
# being opened, or a year replayed, is not news. A cascade goes by the run that
# set it off (timeline.as_trigger).
SEND_TRIGGERS = ("schedule", "cascade", "cli")
# How a trigger reads in a sentence ("an API run"), where it is not its own name.
TRIGGER_WORDS = {"api": "API", "mcp": "MCP"}
SILENT_TRIGGERS = ("live", "backfill")
TABLE_FORMATS = (".csv", ".xlsx", ".parquet", ".json")

_VIEW_NAME = re.compile(r"^[a-z_][a-z0-9_]*$")
_FILE_NAME = re.compile(r"^[^/\\\x00-\x1f]{1,120}$")
_DOC_LINK = re.compile(r"\[\[(node|view|doc):([^\]|\n]+?)(?:\|([^\]\n]*))?\]\]")


def _view_name(view: Any) -> str:
    if not isinstance(view, str) or not _VIEW_NAME.match(view):
        raise ValueError(f"exuvia.email: view must be a view's name (snake_case), not {view!r}")
    return view


def _frame(value: Any) -> Any:
    """A table-like value (pandas, polars, pyarrow) as a pandas DataFrame, else None."""
    if isinstance(value, (str, bytes, bytearray, memoryview, dict, list, tuple, int, float, bool)) or value is None:
        return None
    from .runner import _as_frame

    frame = _as_frame(value)
    if frame is not None and not hasattr(frame, "iloc"):
        frame = frame.to_pandas()
    return frame


def _table_bytes(df: Any, name: str) -> bytes:
    import io

    ext = os.path.splitext(name)[1].lower()
    if ext == ".csv":
        return df.to_csv(index=False).encode("utf-8")
    if ext == ".json":
        return df.to_json(orient="records", date_format="iso").encode("utf-8")
    buf = io.BytesIO()
    if ext == ".parquet":
        df.to_parquet(buf, index=False)
    elif ext == ".xlsx":
        out = df.copy()
        for col in out.columns:  # Excel has no time zones
            tz = getattr(getattr(out[col], "dt", None), "tz", None)
            if tz is not None:
                out[col] = out[col].dt.tz_localize(None)
        out.to_excel(buf, index=False, engine="xlsxwriter")
    else:
        raise ValueError(f"exuvia.email: a table attaches as {', '.join(TABLE_FORMATS)}, so name it so: not {name!r}")
    return buf.getvalue()


def _attachment(name: Any, value: Any) -> dict[str, Any]:
    if not isinstance(name, str) or not _FILE_NAME.match(name):
        raise ValueError(f"exuvia.email: {name!r} is not a file name for an attachment")
    if isinstance(value, (bytes, bytearray, memoryview)):
        data = bytes(value)
    elif isinstance(value, str):
        data = value.encode("utf-8")
    else:
        frame = _frame(value)
        if frame is not None:
            data = _table_bytes(frame, name)
        elif name.lower().endswith(".json"):
            import json

            data = json.dumps(value, default=str, indent=2).encode("utf-8")
        else:
            raise TypeError(
                f"exuvia.email: attach {name!r} as a table (DataFrame), text, bytes, or JSON-able value "
                f"named .json, not {type(value).__name__}"
            )
    mime = mimetypes.guess_type(name)[0] or "application/octet-stream"
    return {"name": name, "type": mime, "data": base64.b64encode(data).decode("ascii")}


def compose(
    to: Any, subject: Any, markdown: Any, *, view: Any = None, attach: Any = None, picture: Any = False,
) -> dict[str, Any]:
    """An email as ``exuvia.email`` keeps it with the run: checked, each
    attachment made into bytes (base64) in the node's own process. Raises
    TypeError or ValueError for one that can't be sent."""
    addrs = list(dict.fromkeys(_addresses(to)))
    if not addrs:
        raise ValueError("exuvia.email: `to` names no email address")
    if len(addrs) > MAX_TO:
        raise ValueError(f"exuvia.email: at most {MAX_TO} addresses an email; this one has {len(addrs)}")
    if not isinstance(subject, str) or not subject.strip():
        raise ValueError("exuvia.email: the subject is empty")
    subject = " ".join(subject.split())
    if len(subject) > MAX_SUBJECT:
        raise ValueError(f"exuvia.email: a subject is at most {MAX_SUBJECT} characters")
    if not isinstance(markdown, str):
        raise TypeError(f"exuvia.email takes Markdown text, not {type(markdown).__name__}")
    if not markdown.strip():
        raise ValueError("exuvia.email: the email is empty")
    if len(markdown) > MAX_CHARS:
        raise ValueError(f"exuvia.email: an email is at most {MAX_CHARS:,} characters; this one is {len(markdown):,}")
    if view is not None:
        _view_name(view)
    if not isinstance(picture, bool):
        raise TypeError("exuvia.email: picture is True or False")
    if picture and view is None:
        raise ValueError("exuvia.email: picture=True draws the view the email names: give view= too")
    if attach is not None and not isinstance(attach, dict):
        raise TypeError("exuvia.email: attach is a dict of {file name: value}")
    files = [_attachment(name, value) for name, value in (attach or {}).items()]
    if len(files) > MAX_ATTACHMENTS:
        raise ValueError(f"exuvia.email: at most {MAX_ATTACHMENTS} attachments")
    size = sum(len(base64.b64decode(f["data"])) for f in files)
    if size > MAX_ATTACH_BYTES:
        raise ValueError(
            f"exuvia.email: attachments are at most {MAX_ATTACH_BYTES // 2**20} MB together; these are {size / 2**20:.1f} MB"
        )
    images = _images_in(markdown)
    return {
        "to": addrs, "subject": subject, "markdown": markdown, "view": view, "picture": picture, "attach": files,
        "images": images,
    }


def clean(raw: Any) -> list[dict[str, Any]]:
    """The emails a run reported, checked again (a runner elsewhere is not
    trusted): at most MAX_EMAILS, each with addresses, a subject, Markdown,
    an optional view and attachments within the limits. Anything else is
    dropped."""
    out: list[dict[str, Any]] = []
    for e in raw if isinstance(raw, list) else []:
        if len(out) >= MAX_EMAILS:
            break
        if not isinstance(e, dict):
            continue
        to = list(dict.fromkeys(_addresses(e.get("to"))))[:MAX_TO]
        subject, text, view = e.get("subject"), e.get("markdown"), e.get("view")
        if not to or not isinstance(subject, str) or not subject.strip():
            continue
        if not isinstance(text, str) or not text.strip():
            continue
        if view is not None and not (isinstance(view, str) and _VIEW_NAME.match(view)):
            view = None
        files: list[tuple[str, str, bytes]] = []
        size = 0
        for f in (e.get("attach") or [])[:MAX_ATTACHMENTS] if isinstance(e.get("attach"), list) else []:
            if not isinstance(f, dict) or not isinstance(f.get("name"), str) or not _FILE_NAME.match(f["name"]):
                continue
            mime = f.get("type") if isinstance(f.get("type"), str) and "/" in f["type"] else "application/octet-stream"
            try:
                data = base64.b64decode(f.get("data") or "", validate=True)
            except (ValueError, TypeError):
                continue
            size += len(data)
            files.append((f["name"], mime, data))
        if size > MAX_ATTACH_BYTES:
            files = []
        out.append({
            "to": to, "subject": " ".join(subject.split())[:MAX_SUBJECT], "markdown": text[:MAX_CHARS],
            "view": view, "picture": bool(view) and e.get("picture") is True, "attach": files,
            "images": _clean_images(e.get("images")),
        })
    return out


# -- pictures in an email (exuvia.chart, exuvia.image) ------------------------------
#
# A picture is made in the node's own process (where the chart library and the
# data are) and kept here until the email that shows it is composed: the
# Markdown names it as ``![words](exuvia-image:<id>)``, and ``compose`` takes
# along the pictures its Markdown names. Sent, each is a part of the message
# the HTML shows by its Content-ID (``cid:``), which Gmail, Outlook and Apple
# Mail all show; ``data:`` URLs and SVG are not shown by Gmail or Outlook
# (caniemail.com), so neither is used.

_IMAGE_REF = re.compile(r"exuvia-image:([0-9a-f]{16})")
_made: dict[str, dict[str, Any]] = {}


def _image_size(data: bytes) -> tuple[int, int] | None:
    """(width, height) in pixels of a PNG, GIF or JPEG, else None."""
    import struct

    if data[:8] == b"\x89PNG\r\n\x1a\n" and len(data) >= 24:
        return struct.unpack(">II", data[16:24])
    if data[:6] in (b"GIF87a", b"GIF89a") and len(data) >= 10:
        return struct.unpack("<HH", data[6:10])
    if data[:2] == b"\xff\xd8":
        i = 2
        while i + 9 < len(data):
            if data[i] != 0xFF:
                i += 1
                continue
            marker = data[i + 1]
            if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
                h, w = struct.unpack(">HH", data[i + 5 : i + 9])
                return w, h
            if marker in (0xD8, 0x01) or 0xD0 <= marker <= 0xD7:
                i += 2
                continue
            i += 2 + struct.unpack(">H", data[i + 2 : i + 4])[0]
    return None


def _image_type(data: bytes) -> str | None:
    if data[:8] == b"\x89PNG\r\n\x1a\n":
        return "image/png"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:2] == b"\xff\xd8":
        return "image/jpeg"
    return None


def keep_image(data: bytes, alt: str, width: int | None = None, scale: int = 1, *, what: str = "exuvia.image") -> str:
    """Keep a picture for the email whose Markdown shows it, and return that
    Markdown. ``width`` is how wide it is shown, in pixels (at most
    CONTENT_WIDTH); by default its own width divided by ``scale`` (2 for a
    picture drawn at twice the size for sharp screens)."""
    import hashlib

    mime = _image_type(data)
    if mime is None:
        raise ValueError(f"{what}: a picture is PNG, JPEG or GIF")
    if len(data) > MAX_IMAGE_BYTES:
        raise ValueError(f"{what}: a picture is at most {MAX_IMAGE_BYTES // 2**20} MB; this one is {len(data) / 2**20:.1f} MB")
    size = _image_size(data)
    if width is None:
        width = (size[0] // max(scale, 1)) if size else CONTENT_WIDTH
    if not isinstance(width, int) or width < 1:
        raise ValueError(f"{what}: width is a whole number of pixels")
    width = min(width, CONTENT_WIDTH)
    height = round(size[1] * width / size[0]) if size and size[0] else None
    ident = hashlib.sha256(data).hexdigest()[:16]
    _made[ident] = {"id": ident, "type": mime, "data": base64.b64encode(data).decode("ascii"), "width": width, "height": height}
    words = re.sub(r"[\[\]\\\n\r]", " ", alt or "").strip() or "chart"
    return f"![{words}](exuvia-image:{ident})"


def _images_in(markdown: str) -> list[dict[str, Any]]:
    """The pictures ``markdown`` shows, in order, once each (see keep_image)."""
    out: list[dict[str, Any]] = []
    size = 0
    for ident in dict.fromkeys(_IMAGE_REF.findall(markdown)):
        img = _made.get(ident)
        if img is None:
            raise ValueError(
                f"exuvia.email: exuvia-image:{ident} is no picture made in this run: "
                "write exuvia.chart(...) or exuvia.image(...) into the email's Markdown"
            )
        out.append(img)
        size += len(img["data"]) * 3 // 4 if img.get("data") else 0
    if len(out) > MAX_IMAGES:
        raise ValueError(f"exuvia.email: at most {MAX_IMAGES} pictures an email; this one has {len(out)}")
    if size > MAX_IMAGE_BYTES:
        raise ValueError(
            f"exuvia.email: pictures are at most {MAX_IMAGE_BYTES // 2**20} MB together; these are {size / 2**20:.1f} MB"
        )
    return out


def _clean_images(raw: Any) -> list[dict[str, Any]]:
    """The pictures an email from a run carries, checked again; a picture that
    is not a PNG, JPEG or GIF, or the lot past the limits, is dropped."""
    out: list[dict[str, Any]] = []
    size = 0
    for img in raw[:MAX_IMAGES] if isinstance(raw, list) else []:
        if not isinstance(img, dict) or not isinstance(img.get("id"), str) or not re.fullmatch(r"[0-9a-f]{16}", img["id"]):
            continue
        if isinstance(img.get("spec"), dict) and not img.get("data"):  # a chart for the browser to draw
            import json

            try:
                if len(json.dumps(img["spec"])) > MAX_CHART_SPEC:
                    continue
            except (TypeError, ValueError):
                continue
            width = img.get("width")
            if not isinstance(width, int) or isinstance(width, bool) or not 1 <= width <= CONTENT_WIDTH:
                width = CONTENT_WIDTH
            out.append({"id": img["id"], "type": "image/png", "data": None, "spec": img["spec"], "width": width, "height": None})
            continue
        try:
            data = base64.b64decode(img.get("data") or "", validate=True)
        except (ValueError, TypeError):
            continue
        mime = _image_type(data)
        if mime is None:
            continue
        size += len(data)
        if size > MAX_IMAGE_BYTES:
            break
        dims = _image_size(data)
        width = img.get("width")
        if not isinstance(width, int) or isinstance(width, bool) or not 1 <= width <= CONTENT_WIDTH:
            width = min(dims[0], CONTENT_WIDTH) if dims else CONTENT_WIDTH
        height = round(dims[1] * width / dims[0]) if dims and dims[0] else None
        out.append({"id": img["id"], "type": mime, "data": data, "width": width, "height": height})
    return out


def picture_bytes(value: Any, what: str = "exuvia.image") -> tuple[bytes, int]:
    """(PNG, JPEG or GIF bytes, scale) of what ``exuvia.image`` takes: bytes,
    a matplotlib figure (drawn at twice its size, for sharp screens) or a
    PIL image."""
    import io

    if isinstance(value, (bytes, bytearray, memoryview)):
        return bytes(value), 1
    if hasattr(value, "savefig"):  # a matplotlib Figure
        buf = io.BytesIO()
        value.savefig(buf, format="png", dpi=2 * value.get_dpi(), facecolor="white", bbox_inches="tight")
        return buf.getvalue(), 2
    if hasattr(value, "save") and hasattr(value, "mode"):  # a PIL Image
        buf = io.BytesIO()
        value.save(buf, format="PNG")
        return buf.getvalue(), 1
    raise TypeError(f"{what} takes PNG, JPEG or GIF bytes, a matplotlib figure or a PIL image, not {type(value).__name__}")


def _records(df: Any) -> list[dict[str, Any]]:
    import json

    return json.loads(df.to_json(orient="records", date_format="iso"))


def chart_spec(data: Any, spec: dict[str, Any], *, width: int = CONTENT_WIDTH, height: int | None = None) -> dict[str, Any]:
    """A Vega-Lite ``spec`` with ``data`` (a table) inside it, sized and
    styled for an email: ``width`` by ``height`` pixels on white."""
    if not isinstance(spec, dict):
        raise TypeError("exuvia.chart: spec is a Vega-Lite spec (a dict)")
    df = _frame(data)
    if df is None:
        raise TypeError(f"exuvia.chart draws a table (DataFrame), not {type(data).__name__}")
    full: dict[str, Any] = {"$schema": "https://vega.github.io/schema/vega-lite/v5.json", **spec}
    full["data"] = {"values": _records(df)}
    full.setdefault("background", "white")  # mail apps in dark mode darken around it, not through it
    # Type the size of the email's own small print (a chart is shown at the
    # size it was drawn), category names written across, not up; the
    # spec's own config wins.
    config = {
        "font": "Helvetica, Arial, sans-serif",
        "title": {"fontSize": 14, "fontWeight": 600, "anchor": "start", "color": INK, "offset": 10},
        "axis": {"labelFontSize": 12, "titleFontSize": 12, "titleFontWeight": 500, "labelColor": MUTED,
                 "titleColor": MUTED, "gridColor": "#eaeef2", "domainColor": RULE, "tickColor": RULE},
        "axisXDiscrete": {"labelAngle": 0},
        "legend": {"labelFontSize": 12, "titleFontSize": 12},
        "view": {"stroke": None},
    }
    for key, value in (full.get("config") or {}).items():
        config[key] = {**config[key], **value} if isinstance(config.get(key), dict) and isinstance(value, dict) else value
    full["config"] = config
    # Without a size of its own (or with "container", which means nothing
    # without a page) a chart fills the email's width, axes and legend
    # included.
    if full.get("width") in (None, "container"):
        full["width"] = width
        full.setdefault("autosize", {"type": "fit", "contains": "padding"})
    if full.get("height") in (None, "container") or height is not None:
        full["height"] = height or 240
    return full


def chart_png(full: dict[str, Any]) -> bytes | None:
    """``full`` (from chart_spec) drawn at twice its size by vl-convert, in
    this process; None when vl-convert-python is not installed here."""
    try:
        import vl_convert
    except ImportError:
        return None
    return vl_convert.vegalite_to_png(full, scale=2)


def keep_chart(full: dict[str, Any], alt: str, width: int) -> str:
    """A chart to be drawn later, by the browser (render.py), as the email is
    sent; its Markdown, as keep_image gives it."""
    import hashlib
    import json

    text = json.dumps(full, sort_keys=True, default=str)
    if len(text) > MAX_CHART_SPEC:
        raise ValueError(
            f"exuvia.chart: a chart's data is at most {MAX_CHART_SPEC // 2**20} MB as JSON without vl-convert-python "
            f"in the node; this one is {len(text) / 2**20:.1f} MB (aggregate it first, or install vl-convert-python)"
        )
    ident = hashlib.sha256(text.encode()).hexdigest()[:16]
    _made[ident] = {"id": ident, "type": "image/png", "data": None, "spec": json.loads(text), "width": min(width, CONTENT_WIDTH), "height": None}
    words = re.sub(r"[\[\]\\\n\r]", " ", alt or "").strip() or "chart"
    return f"![{words}](exuvia-image:{ident})"


def allowed_domains() -> frozenset[str]:
    """``EXUVIA_MAIL_DOMAINS``: the domains nodes may email (empty: any)."""
    raw = os.environ.get("EXUVIA_MAIL_DOMAINS", "")
    return frozenset(d.strip().lower().lstrip("@") for d in raw.split(",") if d.strip())


def _allowed(addrs: list[str]) -> tuple[list[str], list[str]]:
    domains = allowed_domains()
    if not domains:
        return addrs, []
    ok = [a for a in addrs if a.rpartition("@")[2].lower() in domains]
    return ok, [a for a in addrs if a not in ok]


# -- what a node's email looks like --------------------------------------------------


def _cell(v: Any) -> str:
    import math

    if v is None or (isinstance(v, float) and math.isnan(v)):
        return ""
    try:
        import pandas as pd

        if v is pd.NaT or (not isinstance(v, (str, bytes)) and pd.isna(v) is True):
            return ""
        if isinstance(v, pd.Timestamp):
            return v.date().isoformat() if v == v.normalize() and v.tzinfo is None else v.isoformat(sep=" ")
    except ImportError:
        pass
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, float):
        return f"{v:.4g}"
    text = str(v)
    return text.replace("\\", "\\\\").replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _float_format(col: Any) -> str | None:
    """One format for a column of floats, so its numbers line up: whole
    numbers as such, others to two places, and small ones (a rate, a
    weight) to four significant digits. None for any other column."""
    import pandas as pd

    if not pd.api.types.is_float_dtype(col):
        return None
    vals = col[col.notna() & (col.abs() != float("inf"))]
    if vals.empty:
        return None
    if (vals == vals.round()).all() and vals.abs().max() < 1e15:
        return "{:,.0f}"
    return "{:,.2f}" if vals.abs().max() >= 1 else None


def markdown_table(value: Any, limit: int = 20) -> str:
    """A table (pandas, polars, pyarrow) as a Markdown table of its first
    ``limit`` rows, numbers aligned right, for ``exuvia.email`` or
    ``exuvia.post``."""
    df = _frame(value)
    if df is None:
        raise TypeError(f"exuvia.table takes a table (DataFrame), not {type(value).__name__}")
    if not isinstance(limit, int) or limit < 1:
        raise ValueError("exuvia.table: limit is a whole number of rows, at least 1")
    import pandas as pd

    cols = [str(c) for c in df.columns]
    numeric = [pd.api.types.is_numeric_dtype(df[c]) and not pd.api.types.is_bool_dtype(df[c]) for c in df.columns]
    head = "| " + " | ".join(_cell(c) or " " for c in cols) + " |"
    rule = "|" + "|".join("---:" if n else "---" for n in numeric) + "|"
    shown = df.head(limit)
    fmts = [_float_format(shown[c]) for c in shown.columns]
    rows = [
        "| " + " | ".join(f.format(v) if f and isinstance(v, float) and v == v else _cell(v) for f, v in zip(fmts, row, strict=True)) + " |"
        for row in shown.itertuples(index=False)
    ]
    more = len(df) - limit
    tail = [f"\n_… and {more:,} more row{'s' if more != 1 else ''}_"] if more > 0 else []
    return "\n".join([head, rule, *rows, *tail])


def _with_links(text: str, resolve: Callable[[str, str, str], str]) -> str:
    """``[[node:x]]``, ``[[view:x]]``, ``[[doc:x]]`` (and ``[[node:x|words]]``)
    outside code, each as ``resolve(kind, target, words)`` gives it."""
    out: list[str] = []
    fence: str | None = None
    for line in text.split("\n"):
        stripped = line.lstrip()
        if fence is not None:
            if stripped.startswith(fence):
                fence = None
            out.append(line)
            continue
        if stripped.startswith(("```", "~~~")):
            fence = stripped[:3]
            out.append(line)
            continue
        parts = re.split(r"(`+[^`]*`+)", line)
        out.append("".join(
            part if i % 2 else _DOC_LINK.sub(
                lambda m: resolve(m.group(1), m.group(2).strip(), (m.group(3) or "").strip() or m.group(2).strip()),
                part,
            )
            for i, part in enumerate(parts)
        ))
    return "\n".join(out)


def _md_words(s: str) -> str:
    return re.sub(r"([\\\[\]])", r"\\\1", s)


def render_html(text: str) -> str:
    """Markdown as HTML for an email: CommonMark with tables and
    strikethrough. HTML written in the Markdown is shown as text."""
    from markdown_it import MarkdownIt

    md = MarkdownIt("commonmark", {"html": False}).enable(["table", "strikethrough"])
    return md.render(text)


FONT = "-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif"
MONO = "ui-monospace,SFMono-Regular,Menlo,Consolas,monospace"
INK, MUTED, RULE, PAPER, BACK, LINK = "#1f2328", "#57606a", "#d0d7de", "#ffffff", "#f6f8fa", "#0969da"

# Each element's look, on the element: mail apps drop a stylesheet more often
# than a style attribute (Gmail keeps one only in some apps). Only what
# Outlook on Windows (Word's engine), Gmail and Apple Mail all honour carries
# the layout (caniemail.com): widths on tables and cells, padding on cells,
# colours. Rounded corners and margins are niceties Outlook leaves out.
_STYLE = {
    "h1": f"margin:0 0 12px;font-size:22px;line-height:1.3;font-weight:600;color:{INK};",
    "h2": f"margin:20px 0 10px;font-size:18px;line-height:1.3;font-weight:600;color:{INK};",
    "h3": f"margin:16px 0 8px;font-size:16px;line-height:1.3;font-weight:600;color:{INK};",
    "h4": f"margin:16px 0 8px;font-size:15px;font-weight:600;color:{INK};",
    "p": "margin:0 0 12px;",
    "ul": "margin:0 0 12px;padding-left:24px;",
    "ol": "margin:0 0 12px;padding-left:24px;",
    "li": "margin:0 0 4px;",
    "hr": f"border:0;border-top:1px solid {RULE};margin:20px 0;",
    "table": "border-collapse:collapse;margin:12px 0;font-size:14px;width:100%;",
    "th": f"border-bottom:2px solid {RULE};padding:6px 10px;text-align:left;background:{BACK};",
    "td": "border-bottom:1px solid #eaeef2;padding:6px 10px;",
    "pre": f"background:{BACK};padding:12px;border-radius:6px;font-size:13px;white-space:pre-wrap;",
    "code": f"font-family:{MONO};",
    "blockquote": f"margin:0 0 12px;padding:0 12px;border-left:3px solid {RULE};color:{MUTED};",
    "a": f"color:{LINK};",
}
_TABLE_ATTRS = ' role="presentation" cellpadding="0" cellspacing="0" border="0"'
_DATA_TABLE_ATTRS = ' cellpadding="0" cellspacing="0" border="0"'


def _inline_styles(html: str) -> str:
    """Put the styles on the elements: mail clients drop or ignore a
    stylesheet more often than a ``style`` attribute."""

    def add(m: re.Match[str]) -> str:
        tag, attrs = m.group(1), m.group(2) or ""
        style = _STYLE[tag]
        if tag == "table":
            attrs = _DATA_TABLE_ATTRS + attrs
        own = re.search(r'\sstyle="([^"]*)"', attrs)
        if own:  # markdown-it's column alignment comes after, so it wins
            return f"<{tag}{attrs[: own.start()]} style=\"{style}{own.group(1)}\"{attrs[own.end():]}>"
        return f"<{tag}{attrs} style=\"{style}\">"

    names = "|".join(_STYLE)
    return re.sub(rf"<({names})(\s[^>]*)?>", add, html)


def _with_images(html: str, images: dict[str, dict[str, Any]]) -> str:
    """Each ``exuvia-image:`` picture as an ``<img>`` its message part
    (``cid:``) fills: as wide as it was made to be shown, and no wider than
    the screen; its words show where pictures are blocked. One the email
    doesn't carry is left as its words."""
    from html import escape

    def img(m: re.Match[str]) -> str:
        ident, alt = m.group(1), m.group(2)
        found = images.get(ident)
        if found is None:
            return f"<em>{alt}</em>"
        w, h = found["width"], found.get("height")
        size = f' width="{w}"' + (f' height="{h}"' if h else "")
        return (
            f'<img src="cid:{escape(ident)}@exuvia" alt="{alt}"{size} style="display:block;width:100%;'
            f'max-width:{w}px;height:auto;border:0;outline:none;text-decoration:none;'
            f'font-size:13px;color:{MUTED};">'
        )

    return re.sub(r'<img src="exuvia-image:([0-9a-f]{16})" alt="([^"]*)"\s*/?>', img, html)


def _page(subject: str, content: str, button: str, foot: str, preheader: str = "") -> str:
    """The email around ``content``: a column PAGE_WIDTH wide (all of a
    phone's width on a phone) on a light grey page, built from tables, as
    Outlook on Windows lays out nothing else; a hidden first line (the
    preview a mail list shows); and a light colour scheme only, so Apple
    Mail doesn't recolour it (Gmail and Outlook darken it their own way)."""
    from html import escape

    hidden = (
        f'<div style="display:none;font-size:1px;line-height:1px;max-height:0;max-width:0;opacity:0;'
        f'overflow:hidden;mso-hide:all;">{escape(preheader)}</div>\n' if preheader else ""
    )
    return (
        "<!DOCTYPE html>\n"
        '<html lang="en" xmlns:v="urn:schemas-microsoft-com:vml" xmlns:o="urn:schemas-microsoft-com:office:office">\n'
        '<head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width,initial-scale=1">'
        '<meta name="x-apple-disable-message-reformatting">'
        '<meta name="color-scheme" content="light"><meta name="supported-color-schemes" content="light">'
        f"<title>{escape(subject)}</title>"
        "<!--[if mso]><noscript><xml><o:OfficeDocumentSettings><o:PixelsPerInch>96</o:PixelsPerInch>"
        "</o:OfficeDocumentSettings></xml></noscript><![endif]-->"
        "</head>\n"
        f'<body style="margin:0;padding:0;background:{BACK};" bgcolor="{BACK}">\n'
        f"{hidden}"
        f'<table{_TABLE_ATTRS} width="100%" bgcolor="{BACK}" style="background:{BACK};">'
        '<tr><td align="center" style="padding:24px 8px;">\n'
        f'<!--[if mso]><table{_TABLE_ATTRS} width="{PAGE_WIDTH}"><tr><td><![endif]-->\n'
        f'<table{_TABLE_ATTRS} width="100%" bgcolor="{PAPER}" style="width:100%;max-width:{PAGE_WIDTH}px;'
        f'background:{PAPER};border:1px solid #eaeef2;border-radius:8px;">\n'
        f'<tr><td style="padding:24px;font-family:{FONT};font-size:15px;line-height:1.5;color:{INK};text-align:left;">\n'
        f"{_inline_styles(content)}{button}"
        "</td></tr>\n"
        f'<tr><td style="padding:12px 24px 20px;border-top:1px solid #eaeef2;font-family:{FONT};'
        f'font-size:12px;line-height:1.5;color:{MUTED};">{foot}</td></tr>\n'
        "</table>\n"
        "<!--[if mso]></td></tr></table><![endif]-->\n"
        "</td></tr></table>\n"
        "</body></html>\n"
    )


def _button(label: str, link: str) -> str:
    """A button that is a button in Outlook too: the colour on a table cell
    (Outlook drops it from a link), the link inside it."""
    from html import escape

    return (
        f'<table{_TABLE_ATTRS} style="margin:20px 0 4px;"><tr>'
        f'<td bgcolor="{INK}" style="background:{INK};border-radius:6px;mso-padding-alt:10px 18px;">'
        f'<a href="{escape(link)}" style="display:inline-block;padding:10px 18px;color:#ffffff;'
        f'text-decoration:none;border-radius:6px;font-weight:600;font-family:{FONT};font-size:15px;">'
        f"{escape(label)}</a></td></tr></table>\n"
    )


def _preheader(markdown: str) -> str:
    """The first words of the email, as a mail list previews them."""
    text = re.sub(r"!\[[^\]]*\]\([^)]*\)", " ", markdown)
    text = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", text)
    lines = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith(("|", "```", "~~~", ">"))]
    words = " ".join(re.sub(r"[#*_`~]+", "", ln).strip() for ln in lines)
    return " ".join(words.split())[:140]


def view_link(ui: str | None, view: str, params: dict[str, Any]) -> str | None:
    """The view as an app (``?app=<view>``) at ``params``, as the UI's
    appMode.ts writes it: ``p.<name>=<value>``, names in order."""
    if not ui:
        return None
    q = {"app": view}
    for k in sorted(params):
        v = params[k]
        if v is not None and v != "":
            q[f"p.{k}"] = str(v).lower() if isinstance(v, bool) else str(v)
    return f"{ui}?{urlencode(q)}"


def node_email(
    e: dict[str, Any], *, project: str, node: str, trigger: str, params: dict[str, Any],
    ui: str | None, views: dict[str, str], test_note: str | None = None, view_picture: dict[str, Any] | None = None,
) -> tuple[str, str, str]:
    """(subject, plain text, HTML) of what a node sends. ``views``: each
    view's title by name; ``ui`` the project's page (None without
    EXUVIA_PUBLIC_URL); ``test_note`` heads a test send; ``view_picture``
    the picture of the view (``picture=True``), as an image of ``images``,
    shown above its button."""
    from html import escape

    def link(kind: str, target: str, words: str) -> str:
        if kind == "view" and target in views:
            words = words if words != target else views[target]
            href = view_link(ui, target, params)
        elif ui and kind in ("node", "doc"):
            href = f"{ui}#{'notebook' if kind == 'node' else 'docs'}/{quote(target)}"
        else:
            href = None
        return f"[{_md_words(words)}]({href})" if href else f"**{_md_words(words)}**"

    text = _with_links(e["markdown"], link)
    subject = e["subject"]
    view, href = e.get("view"), None
    if view and view in views:
        href = view_link(ui, view, params)
    lead_md = f"> {test_note}\n\n" if test_note else ""
    images = {img["id"]: img for img in e.get("images") or () if img.get("data")}
    content = _with_images(render_html(lead_md + text), images)
    if view_picture is not None and view and view in views:
        shot = _with_images(
            f'<img src="exuvia-image:{view_picture["id"]}" alt="{escape(views[view])}">', {view_picture["id"]: view_picture}
        )
        content += (
            f'<div style="margin:16px 0 0;"><a href="{escape(href)}" style="text-decoration:none;">{shot}</a></div>\n'
            if href else f'<div style="margin:16px 0 0;">{shot}</div>\n'
        )
    button = _button(f"Open {views[view]}", href) if href and view else ""

    shown = ", ".join(f"{k}={v}" for k, v in sorted(params.items()) if v not in (None, ""))
    where = f"the {node} node in {project}" + (f" ({shown})" if shown else "")
    foot_text = f"Sent by {where}, from {a_run(trigger)}."
    project_line = f"Open the project: {ui}" if ui else ""
    foot_html = escape(foot_text) + (
        f" <a href=\"{escape(ui)}\" style=\"color:#57606a;\">Open the project</a>" if ui else ""
    )
    html = _page(subject, content, button, foot_html, preheader=_preheader(text))

    shown_text = re.sub(r"!\[([^\]]*)\]\(exuvia-image:[0-9a-f]{16}\)", r"[\1]", text)
    plain = [f"{test_note}\n" if test_note else "", shown_text.rstrip()]
    if view and view in views:
        plain.append(f"\nOpen {views[view]}: {href}" if href else f"\nThe view \"{views[view]}\" is in {project}.")
    plain.append(f"\n--\n{foot_text}" + (f"\n{project_line}" if project_line else ""))
    return subject, "\n".join(p for p in plain if p) + "\n", html


def render_access(
    ws: "Workspace",
    *,
    view: str | None = None,
    params: dict[str, Any] | None = None,
) -> tuple[dict[str, str], Callable[[], None]]:
    """The headers that let the browser (render.py) open this project's pages, and what
    to do once it has. A hub gives a short-lived principal- and view-scoped render
    pass for a signed-in preview (or a short-lived share link for non-policy
    views without a signed-in user, Workspace.render_access, hub.py); a single
    project with any auth (``EXUVIA_AUTH=headers``, ``EXUVIA_API_TOKEN`` or both)
    a short-lived pass of its own (auth.RenderPasses, set up by
    server.create_app), never the API token: the view's own code runs in
    that browser. One without auth needs nothing. Each is made here, in the
    server, for one picture, and revoked once it is taken: never in a
    node's environment, a log or an email. A process that is not the
    server (``exuvia run``, ``exuvia mcp`` on a folder) holds no passes the
    server would know, and lets the browser in with ``EXUVIA_API_TOKEN``."""
    access = getattr(ws, "render_access", None)
    if access is not None:
        if view is not None or params is not None:
            sig = inspect.signature(access)
            kw: dict[str, Any] = {}
            if "view" in sig.parameters:
                kw["view"] = view
            if "params" in sig.parameters:
                kw["params"] = params
            if kw:
                return access(**kw)
        return access()
    token = os.environ.get("EXUVIA_API_TOKEN", "").strip()
    return ({"Authorization": f"Bearer {token}"} if token else {}), (lambda: None)


@dataclass
class _Job:
    """One email of a run, finished on a mail thread: its pictures drawn by
    the browser (charts the node could not draw, the view with
    ``picture=True``), then composed and handed to the relay. The run does
    not wait for any of it."""

    ws: Any
    relay: Relay
    e: dict[str, Any]
    to: list[str]
    subject_prefix: str
    note: str | None
    node: str
    trigger: str
    params: dict[str, Any]
    ui: str | None
    views: dict[str, str]
    log: Callable[[str], None]
    outcome: Callable[..., None] = lambda **_: None  # what Outcomes.add gave for this email

    def charts(self) -> None:
        from . import render

        waiting = [img for img in self.e["images"] if not img.get("data") and img.get("spec")]
        if not waiting:
            return
        if not render.available():
            self.log(
                f"\"{self.e['subject']}\": {len(waiting)} chart(s) not drawn: the node has no vl-convert-python "
                "and this server no browser to draw them (EXUVIA_RENDER_URL), so the email shows their words"
            )
            return
        for img in waiting:
            try:
                img["data"] = render.render_chart(img["spec"])
                size = _image_size(img["data"])
                img["height"] = round(size[1] * img["width"] / size[0]) if size and size[0] else None
            except Exception as ex:  # noqa: BLE001 - the email goes with the chart's words
                self.log(f"\"{self.e['subject']}\": a chart was not drawn: {type(ex).__name__}: {ex}")

    def view_picture(self) -> dict[str, Any] | None:
        import hashlib

        from . import render

        view = self.e.get("view")
        if not self.e.get("picture") or not view or view not in self.views:
            return None
        source = render.source_url()
        if not render.available() or not source:
            self.log(
                f"\"{self.e['subject']}\": no picture of {view}: it takes a browser (EXUVIA_RENDER_URL) "
                "and the address it opens this server at (EXUVIA_RENDER_SOURCE_URL or EXUVIA_PUBLIC_URL); "
                "the email links to the view"
            )
            return None
        url = view_link(f"{source}{self.ws.api_prefix.removesuffix('api')}", view, self.params)
        assert url is not None
        done: Callable[[], None] | None = None
        try:
            sig = inspect.signature(render_access)
            if "view" in sig.parameters:
                headers, done = render_access(self.ws, view=view, params=self.params)
            else:
                headers, done = render_access(self.ws)
            png = render.render_view(url, headers, CONTENT_WIDTH)
        except Exception as ex:  # noqa: BLE001 - the email goes with its link
            self.log(f"\"{self.e['subject']}\": no picture of {view}: {type(ex).__name__}: {ex}; the email links to it")
            return None
        finally:
            if done is not None:
                try:
                    done()
                except Exception:  # noqa: BLE001
                    pass
        size = _image_size(png)
        height = round(size[1] * CONTENT_WIDTH / size[0]) if size and size[0] else None
        ident = hashlib.sha256(png).hexdigest()[:16]
        return {"id": ident, "type": "image/png", "data": png, "width": CONTENT_WIDTH, "height": height}

    def run(self) -> None:
        e = self.e
        what = f"\"{e['subject']}\""
        try:
            self.charts()
            shot = self.view_picture()
            subject, plain, html = node_email(
                e, project=self.ws.project.name, node=self.node, trigger=self.trigger, params=self.params,
                ui=self.ui, views=self.views, test_note=self.note, view_picture=shot,
            )
            pictures = [img for img in e["images"] if img.get("data")] + ([shot] if shot else [])
            inline = [(f"{img['id']}@exuvia", img["type"], img["data"]) for img in pictures if img["id"] in html]
            msg = message(self.relay, self.to, self.subject_prefix + subject, plain, html=html,
                          attachments=e["attach"], inline=inline)
        except Exception as ex:  # noqa: BLE001 - the run succeeded; its emails are not the run
            reason = f"{type(ex).__name__}: {ex}"
            self.log(f"{what} was not sent: {reason}")
            self.outcome(status="failed", error=f"not written: {reason}")
            return
        to = ", ".join(self.to)

        def failed(text: str) -> None:
            self.log(text)
            self.outcome(status="failed", error=text.removeprefix(f"could not email {what} to {to}: "))

        def sent(refused: list[str]) -> None:
            if refused:
                self.log(f"the relay accepted {what} for {to}, except {', '.join(refused)}, which it refused")
                self.outcome(status="accepted", refused=refused)
            else:
                self.log(f"the relay accepted {what} for {to}")
                self.outcome(status="accepted")

        _send(self.relay, msg, what, failed, sent)


class Outcomes:
    """What became of each email a run sent, kept on the run (``runs.emails``)
    as a list of ``{subject, to, status, error?, refused?, left_out?}``
    (``left_out``: the addresses EXUVIA_MAIL_DOMAINS kept it from): ``queued`` when
    it is handed to its thread, then ``accepted`` (the relay took it; any
    addresses it refused are in ``refused``) or ``failed`` (``error`` says
    why). An email not sent at all is there too, as ``not_sent`` with the
    reason. Written again on every change, under a lock, since each email
    finishes on a thread of its own."""

    _lock = threading.Lock()

    def __init__(self, store: Any, run_id: str):
        self.store, self.run_id, self.items = store, run_id, []

    def add(self, subject: str, to: list[str], status: str, **extra: Any) -> Callable[..., None]:
        with self._lock:
            self.items.append({"subject": subject, "to": list(to), "status": status, **extra})
            i = len(self.items) - 1
            self._save()

        def set_(**fields: Any) -> None:
            with self._lock:
                self.items[i].update(fields)
                self._save()

        return set_

    def _save(self) -> None:
        import json

        try:
            self.store.update_run(self.run_id, emails=json.dumps(self.items))
        except Exception:  # noqa: BLE001 - the run succeeded; its emails are not the run
            pass


def trigger_word(trigger: str) -> str:
    return TRIGGER_WORDS.get(trigger, trigger)


def a_run(trigger: str) -> str:
    """"a schedule run", "an agent run", "an API run"."""
    word = trigger_word(trigger)
    return f"{'an' if word[:1].lower() in 'aeiou' or word == 'MCP' else 'a'} {word} run"


def send_run(ws: "Workspace", run_id: str, raw: Any, params: dict[str, Any]) -> int:
    """Send what a successful run emailed (``exuvia.email``), as its trigger
    allows (see SEND_TRIGGERS), and say in the run's log what went where.
    Returns how many emails were queued for the relay (``Outcomes`` records
    what became of each). Never raises: the run
    succeeded; its emails are not the run."""
    from . import auth

    def log(text: str) -> None:
        try:
            ws.store.append_log(run_id, f"exuvia: {text}\n")
        except Exception:  # noqa: BLE001
            pass

    try:
        emails = clean(raw)
        run = ws.store.run(run_id) if emails else None
        if run is None:
            return 0
        outcomes = Outcomes(ws.store, run_id)
        r = relay()
        if r is None:
            for e in emails:
                log(f"email is off on this server (EXUVIA_SMTP_URL, EXUVIA_MAIL_FROM): \"{e['subject']}\" was not sent")
                outcomes.add(e["subject"], e["to"], "not_sent", error="email is off on this server")
            return 0
        from .timeline import as_trigger

        # A cascade set off by someone's run sends as that run does.
        own = run.get("trigger") or "manual"
        trigger = as_trigger(own)
        what = a_run(trigger) if own == trigger else f"a {own} after the {trigger_word(trigger)} run"
        if trigger in SILENT_TRIGGERS:
            for e in emails:
                log(f"{what} sends no email: \"{e['subject']}\" to {', '.join(e['to'])} was not sent")
                outcomes.add(e["subject"], e["to"], "not_sent", error=f"{what} sends no email")
            return 0
        me: str | None = None
        if trigger not in SEND_TRIGGERS:
            ident = auth.current()
            me = (ident.email or None) if ident else None
            if me is None:
                for e in emails:
                    log(
                        f"{what} emails only whoever started it, as a test, and no address is known for "
                        f"them: \"{e['subject']}\" was not sent (a scheduled run, or `exuvia run`, sends it to "
                        f"{', '.join(e['to'])})"
                    )
                    outcomes.add(e["subject"], e["to"], "not_sent",
                                 error=f"{what} emails whoever started it, and no address is known for them")
                return 0
        base = public_url()
        ui = f"{base}{ws.api_prefix.removesuffix('api')}" if base else None
        views = {name: (v.title or name) for name, v in ws.graph.views.items()}
        node = run["node"]
        sent = 0
        for e in emails:
            if e["view"] and e["view"] not in views:
                log(f"\"{e['subject']}\" names a view {e['view']} there is none of: it links to no view")
            note = None
            if me is not None:
                to, subject_prefix = [me], "[test] "
                word = trigger_word(trigger)
                started = f"this {word} run" if own == trigger else f"the {word} run this {own} follows"
                note = (
                    f"A test: you started {started}, so it emails only you. "
                    f"A scheduled run sends it to {', '.join(e['to'])}."
                )
            else:
                to, subject_prefix = e["to"], ""
            to, left_out = _allowed(to)
            extra: dict[str, Any] = {}
            if left_out:
                log(f"EXUVIA_MAIL_DOMAINS leaves out {', '.join(left_out)}: \"{e['subject']}\" is not sent to them")
                extra["left_out"] = left_out
            if not to:
                outcomes.add(subject_prefix + e["subject"], [], "not_sent",
                             error="EXUVIA_MAIL_DOMAINS allows none of its addresses", **extra)
                continue
            # Logged and recorded before the thread starts, so "queued" always
            # comes before what the relay said.
            log(f"queued \"{subject_prefix}{e['subject']}\" for {', '.join(to)}")
            outcome = outcomes.add(subject_prefix + e["subject"], to, "queued", **extra)
            job = _Job(
                ws=ws, relay=r, e=e, to=to, subject_prefix=subject_prefix, note=note, node=node, trigger=trigger,
                params=params, ui=ui, views=views, log=log, outcome=outcome,
            )
            _start(job.run)
            sent += 1
        return sent
    except Exception as e:  # noqa: BLE001 - the run succeeded; its emails are not the run
        log(f"the run's emails were not sent: {type(e).__name__}: {e}")
        return 0
