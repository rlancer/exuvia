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

What is sent (hub_* by server.py, failed runs and what nodes send by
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
  person alone; a live refresh or a backfill sends nothing.
  ``EXUVIA_MAIL_DOMAINS`` limits where nodes may send.

Links come from ``EXUVIA_PUBLIC_URL``; without it a message names the
project and the hub can't be linked. Delivery is one try on a short-lived
thread with a short timeout, so it never holds up the request or run that
caused it; a failure is printed to stderr and dropped (no retries, no
queue).
"""

from __future__ import annotations

import base64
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


def _send(r: Relay, msg: EmailMessage, what: str, on_error: Callable[[str], None] | None = None) -> None:
    try:
        _deliver(r, msg)
    except Exception as e:  # noqa: BLE001 - an email that fails must never fail what it reports
        text = f"could not email {what} to {msg['To']}: {type(e).__name__}: {e}"
        print(f"exuvia: {text}", file=sys.stderr)
        if on_error is not None:
            try:
                on_error(text)
            except Exception:  # noqa: BLE001 - nor may saying so
                pass
    finally:
        with _lock:
            _threads.discard(threading.current_thread())


def message(
    r: Relay, to: list[str], subject: str, body: str, *, html: str | None = None,
    attachments: list[tuple[str, str, bytes]] | None = None,
) -> EmailMessage:
    """One message: ``body`` as plain text, ``html`` as its alternative, and
    ``attachments`` as (file name, MIME type, bytes)."""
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
    return dispatch(r, message(r, list(dict.fromkeys(addrs)), subject, body), what)


def dispatch(r: Relay, msg: EmailMessage, what: str, on_error: Callable[[str], None] | None = None) -> bool:
    """Hand ``msg`` to the relay on a thread of its own (see ``send``).
    ``on_error`` hears why, if it could not be handed over."""
    t = threading.Thread(target=_send, args=(r, msg, what, on_error), name="exuvia-mail")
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



# -- what nodes send (exuvia.email) ------------------------------------------------

# Per run, and per email. Checked in the node (exuvia.email) and again here,
# where what a runner on someone's machine sends is not trusted.
MAX_EMAILS = 10
MAX_CHARS = 64 * 1024
MAX_SUBJECT = 200
MAX_TO = 50
MAX_ATTACHMENTS = 10
MAX_ATTACH_BYTES = 10 * 1024 * 1024  # all of one email's attachments together
# Runs that email the addresses a node names: the ones exuvia starts on its
# own, and `exuvia run` (the way to run a project from cron). A run someone
# asked for any other way (the workbench, the agent, the API) sends a test to
# that person alone. A live refresh or a backfill sends nothing: a view
# being opened, or a year replayed, is not news.
SEND_TRIGGERS = ("schedule", "cascade", "cli")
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
    to: Any, subject: Any, markdown: Any, *, view: Any = None, attach: Any = None,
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
    return {"to": addrs, "subject": subject, "markdown": markdown, "view": view, "attach": files}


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
            "view": view, "attach": files,
        })
    return out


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


_STYLE = {
    "table": "border-collapse:collapse;margin:12px 0;font-size:14px;",
    "th": "border-bottom:2px solid #d0d7de;padding:6px 10px;text-align:left;background:#f6f8fa;",
    "td": "border-bottom:1px solid #eaeef2;padding:6px 10px;",
    "pre": "background:#f6f8fa;padding:12px;border-radius:6px;overflow:auto;font-size:13px;",
    "code": "font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;",
    "blockquote": "margin:0;padding:0 12px;border-left:3px solid #d0d7de;color:#57606a;",
    "a": "color:#0969da;",
}


def _inline_styles(html: str) -> str:
    """Put the styles on the elements: mail clients drop or ignore a
    stylesheet more often than a ``style`` attribute."""

    def add(m: re.Match[str]) -> str:
        tag, attrs = m.group(1), m.group(2) or ""
        style = _STYLE[tag]
        own = re.search(r'\sstyle="([^"]*)"', attrs)
        if own:  # markdown-it's column alignment comes after, so it wins
            return f"<{tag}{attrs[: own.start()]} style=\"{style}{own.group(1)}\"{attrs[own.end():]}>"
        return f"<{tag}{attrs} style=\"{style}\">"

    return re.sub(r"<(table|th|td|pre|code|blockquote|a)(\s[^>]*)?>", add, html)


def _page(subject: str, content: str, button: str, foot: str) -> str:
    from html import escape

    return (
        "<!DOCTYPE html>\n<html><head><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        f"<title>{escape(subject)}</title></head>\n"
        "<body style=\"margin:0;padding:0;background:#ffffff;\">\n"
        "<div style=\"max-width:720px;margin:0 auto;padding:24px 20px;"
        "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Helvetica,Arial,sans-serif;"
        "font-size:15px;line-height:1.5;color:#1f2328;\">\n"
        f"{_inline_styles(content)}{button}"
        "<p style=\"margin-top:32px;padding-top:12px;border-top:1px solid #eaeef2;font-size:12px;color:#57606a;\">"
        f"{foot}</p>\n</div>\n</body></html>\n"
    )


def _button(label: str, link: str) -> str:
    from html import escape

    return (
        f"<p style=\"margin:24px 0;\"><a href=\"{escape(link)}\" style=\"display:inline-block;padding:10px 18px;"
        "background:#1f2328;color:#ffffff;text-decoration:none;border-radius:6px;font-weight:600;\">"
        f"{escape(label)}</a></p>\n"
    )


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
    ui: str | None, views: dict[str, str], test_note: str | None = None,
) -> tuple[str, str, str]:
    """(subject, plain text, HTML) of what a node sends. ``views``: each
    view's title by name; ``ui`` the project's page (None without
    EXUVIA_PUBLIC_URL); ``test_note`` heads a test send."""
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
    content = render_html(lead_md + text)
    button = _button(f"Open {views[view]}", href) if href and view else ""

    shown = ", ".join(f"{k}={v}" for k, v in sorted(params.items()) if v not in (None, ""))
    where = f"the {node} node in {project}" + (f" ({shown})" if shown else "")
    foot_text = f"Sent by {where}, from a {trigger} run."
    project_line = f"Open the project: {ui}" if ui else ""
    foot_html = escape(foot_text) + (
        f" <a href=\"{escape(ui)}\" style=\"color:#57606a;\">Open the project</a>" if ui else ""
    )
    html = _page(subject, content, button, foot_html)

    plain = [f"{test_note}\n" if test_note else "", text.rstrip()]
    if view and view in views:
        plain.append(f"\nOpen {views[view]}: {href}" if href else f"\nThe view \"{views[view]}\" is in {project}.")
    plain.append(f"\n--\n{foot_text}" + (f"\n{project_line}" if project_line else ""))
    return subject, "\n".join(p for p in plain if p) + "\n", html


def send_run(ws: "Workspace", run_id: str, raw: Any, params: dict[str, Any]) -> int:
    """Send what a successful run emailed (``exuvia.email``), as its trigger
    allows (see SEND_TRIGGERS), and say in the run's log what went where.
    Returns how many emails were handed to the relay. Never raises: the run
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
        r = relay()
        if r is None:
            for e in emails:
                log(f"email is off on this server (EXUVIA_SMTP_URL, EXUVIA_MAIL_FROM): \"{e['subject']}\" was not sent")
            return 0
        trigger = run.get("trigger") or "manual"
        if trigger in SILENT_TRIGGERS:
            for e in emails:
                log(f"a {trigger} run sends no email: \"{e['subject']}\" to {', '.join(e['to'])} was not sent")
            return 0
        me: str | None = None
        if trigger not in SEND_TRIGGERS:
            ident = auth.current()
            me = (ident.email or None) if ident else None
            if me is None:
                for e in emails:
                    log(
                        f"a {trigger} run emails only whoever started it, as a test, and no address is known for "
                        f"them: \"{e['subject']}\" was not sent (a scheduled run, or `exuvia run`, sends it to "
                        f"{', '.join(e['to'])})"
                    )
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
                note = (
                    f"A test: you started this {trigger} run, so it emails only you. "
                    f"A scheduled run sends it to {', '.join(e['to'])}."
                )
            else:
                to, subject_prefix = e["to"], ""
            to, left_out = _allowed(to)
            if left_out:
                log(f"EXUVIA_MAIL_DOMAINS leaves out {', '.join(left_out)}: \"{e['subject']}\" is not sent to them")
            if not to:
                continue
            subject, plain, html = node_email(
                e, project=ws.project.name, node=node, trigger=trigger, params=params, ui=ui, views=views,
                test_note=note,
            )
            msg = message(r, to, subject_prefix + subject, plain, html=html, attachments=e["attach"])
            dispatch(r, msg, f"\"{subject}\"", on_error=log)
            log(f"emailed \"{subject_prefix}{subject}\" to {', '.join(to)}")
            sent += 1
        return sent
    except Exception as e:  # noqa: BLE001 - the run succeeded; its emails are not the run
        log(f"the run's emails were not sent: {type(e).__name__}: {e}")
        return 0
