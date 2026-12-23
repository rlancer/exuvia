"""Email through an SMTP relay (exuvia/mail.py): the relay setting, delivery
to a real (tiny, in-process) SMTP server, the hub's sharing and access
request notices, and failed runs."""

import asyncio
import email
import os
import socketserver
import threading
from email import policy

import pytest
from fastapi.testclient import TestClient

from exuvia import mail, notify
from exuvia.db import close_shared
from exuvia.server import create_hub_app
from exuvia.workspace import Workspace

from tests.test_notify import drive, project, run
from tests.test_sharing import ALICE, BOB, ROOT, uid


class _Session(socketserver.StreamRequestHandler):
    """Just enough SMTP for smtplib: EHLO, AUTH PLAIN, MAIL, RCPT, DATA."""

    def say(self, line: str) -> None:
        self.wfile.write(line.encode() + b"\r\n")

    def handle(self) -> None:
        box = self.server.box  # type: ignore[attr-defined]
        self.say("220 relay.test ESMTP")
        sender, rcpts = None, []
        while True:
            raw = self.rfile.readline()
            if not raw:
                return
            line = raw.decode().rstrip("\r\n")
            verb = line[:4].upper()
            if verb == "EHLO":
                self.wfile.write(b"250-relay.test\r\n250 AUTH PLAIN\r\n")
            elif verb == "HELO":
                self.say("250 relay.test")
            elif verb == "AUTH":
                import base64

                box.logins.append(base64.b64decode(line.split()[-1]).split(b"\0")[1:])
                self.say("235 ok")
            elif verb == "MAIL":
                sender, rcpts = line.split(":", 1)[1].strip().split()[0].strip("<>"), []
                self.say("250 ok")
            elif verb == "RCPT":
                rcpts.append(line.split(":", 1)[1].strip().strip("<>"))
                self.say("250 ok")
            elif verb == "DATA":
                self.say("354 go on")
                data = b""
                while True:
                    chunk = self.rfile.readline()
                    if chunk in (b".\r\n", b""):
                        break
                    data += chunk[1:] if chunk.startswith(b"..") else chunk
                msg = email.message_from_bytes(data, policy=policy.default)
                box.messages.append({"from": sender, "rcpt": rcpts, "msg": msg})
                self.say("250 queued")
            elif verb == "QUIT":
                self.say("221 bye")
                return
            else:
                self.say("250 ok")


class Relay:
    def __init__(self):
        self.messages: list[dict] = []
        self.logins: list = []
        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), _Session)
        self.server.daemon_threads = True
        self.server.box = self  # type: ignore[attr-defined]
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def take(self) -> list[dict]:
        mail.wait(None)  # until each in flight ends: a picture takes the browser's time, past TIMEOUT
        out, self.messages = self.messages, []
        return out

    def to(self) -> list[tuple[str, str]]:
        """(recipient, subject) of each message delivered since the last look."""
        return [(", ".join(m["rcpt"]), m["msg"]["Subject"]) for m in self.take()]


@pytest.fixture
def relay(monkeypatch):
    r = Relay()
    for name in ("EXUVIA_FAILURE_WEBHOOK", "EXUVIA_FAILURE_EMAIL", "EXUVIA_FAILURE_TRIGGERS", "EXUVIA_PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_SMTP_URL", f"smtp://127.0.0.1:{r.port}")
    monkeypatch.setenv("EXUVIA_MAIL_FROM", "exuvia <exuvia@example.com>")
    yield r
    r.server.shutdown()
    r.server.server_close()


# -- the relay ---------------------------------------------------------------------------


def test_the_relay_url():
    r = mail.parse_relay("smtp://relay.internal", "exuvia@example.com")
    assert (r.scheme, r.host, r.port, r.user, r.password) == ("smtp", "relay.internal", 25, None, None)
    r = mail.parse_relay("smtp+starttls://me%40corp:p%2Fw@smtp.example.com", "exuvia@example.com")
    assert (r.port, r.user, r.password) == (587, "me@corp", "p/w")
    assert mail.parse_relay("smtps://smtp.example.com:2465", "x@example.com").port == 2465
    assert mail.parse_relay("smtps://smtp.example.com", "x@example.com").port == 465
    for bad in ("http://relay", "smtp://", "relay.internal:25"):
        with pytest.raises(ValueError):
            mail.parse_relay(bad, "x@example.com")
    with pytest.raises(ValueError, match="EXUVIA_MAIL_FROM"):
        mail.parse_relay("smtp://relay", "exuvia")


def test_email_is_off_without_a_relay_or_a_sender(monkeypatch, capsys):
    monkeypatch.delenv("EXUVIA_SMTP_URL", raising=False)
    monkeypatch.delenv("EXUVIA_MAIL_FROM", raising=False)
    assert not mail.enabled() and not mail.send("a@example.com", "hi", "there")
    monkeypatch.setenv("EXUVIA_SMTP_URL", "smtp://relay.internal")
    mail._warned.clear()
    assert not mail.enabled() and not mail.enabled()
    assert capsys.readouterr().err.count("EXUVIA_MAIL_FROM is not") == 1  # said once


def test_a_message_reaches_the_relay(relay, monkeypatch):
    monkeypatch.setenv("EXUVIA_SMTP_URL", f"smtp://bot:s%40cret@127.0.0.1:{relay.port}")
    assert mail.send(["a@example.com", "b@example.com", "a@example.com", "nobody"], "Hello", "Body text")
    [m] = relay.take()
    assert m["from"] == "exuvia@example.com" and m["rcpt"] == ["a@example.com", "b@example.com"]
    msg = m["msg"]
    assert msg["Subject"] == "Hello" and msg["From"] == "exuvia <exuvia@example.com>"
    assert msg["Auto-Submitted"] == "auto-generated" and msg["Message-ID"].endswith("@example.com>")
    assert msg.get_content().startswith("Body text")
    assert relay.logins == [[b"bot", b"s@cret"]]


def test_a_relay_that_is_down_is_reported_and_dropped(monkeypatch, capsys):
    monkeypatch.setenv("EXUVIA_SMTP_URL", "smtp://127.0.0.1:1")
    monkeypatch.setenv("EXUVIA_MAIL_FROM", "exuvia@example.com")
    assert mail.send("a@example.com", "Hello", "Body")
    mail.wait(None)
    assert "could not email a notification to a@example.com" in capsys.readouterr().err


def test_a_login_beside_the_url(relay, monkeypatch):
    """EXUVIA_SMTP_USERNAME / _PASSWORD log in as they are: no percent-encoding."""
    monkeypatch.setenv("EXUVIA_SMTP_USERNAME", "me@corp")
    monkeypatch.setenv("EXUVIA_SMTP_PASSWORD", "p/w:@%")
    assert mail.send("a@example.com", "Hello", "Body")
    assert len(relay.take()) == 1
    assert relay.logins == [[b"me@corp", b"p/w:@%"]]


def test_a_login_in_one_place_only(monkeypatch):
    with pytest.raises(ValueError, match="give the login in one place"):
        mail.parse_relay("smtp://u:p@relay", "x@example.com", "other", "pw")
    with pytest.raises(ValueError, match="EXUVIA_SMTP_USERNAME is not"):
        mail.parse_relay("smtp://relay", "x@example.com", None, "pw")
    r = mail.parse_relay("smtp://relay", "x@example.com", "bot", "s3cret")
    assert (r.user, r.password) == ("bot", "s3cret")


def test_settings_from_mounted_files(relay, tmp_path, monkeypatch, capsys):
    """The URL, user name and password from files, read even when exuvia was
    not started by its CLI (which reads them at start)."""
    monkeypatch.delenv("EXUVIA_SMTP_URL")
    (tmp_path / "url").write_text(f"smtp://127.0.0.1:{relay.port}\n")
    (tmp_path / "user").write_text("bot\n")
    (tmp_path / "pw").write_text("s3cret/@\n")
    monkeypatch.setenv("EXUVIA_SMTP_URL_FILE", str(tmp_path / "url"))
    monkeypatch.setenv("EXUVIA_SMTP_USERNAME_FILE", str(tmp_path / "user"))
    monkeypatch.setenv("EXUVIA_SMTP_PASSWORD_FILE", str(tmp_path / "pw"))
    assert mail.send("a@example.com", "Hello", "Body")
    assert len(relay.take()) == 1 and relay.logins == [[b"bot", b"s3cret/@"]]

    # The CLI's loader takes the same three.
    from exuvia.cli import load_secret_files

    env = {k: v for k, v in os.environ.items() if k.startswith("EXUVIA_SMTP")}
    load_secret_files(env)
    assert env["EXUVIA_SMTP_PASSWORD"] == "s3cret/@" and env["EXUVIA_SMTP_USERNAME"] == "bot"

    # A file that can't be read turns email off, naming the setting and the path.
    monkeypatch.setenv("EXUVIA_SMTP_PASSWORD_FILE", str(tmp_path / "missing"))
    mail._warned.clear()
    assert not mail.enabled()
    err = capsys.readouterr().err
    assert "EXUVIA_SMTP_PASSWORD_FILE: cannot read" in err and str(tmp_path / "missing") in err


def test_errors_never_quote_the_password(monkeypatch, capsys):
    """An unencoded "/" in a password reads as a port: say so without it."""
    monkeypatch.setenv("EXUVIA_SMTP_URL", "smtp://bot:hunter/2@relay.internal")
    monkeypatch.setenv("EXUVIA_MAIL_FROM", "exuvia@example.com")
    mail._warned.clear()
    assert not mail.enabled()
    err = capsys.readouterr().err
    assert "port that is not a number" in err and "hunter" not in err

    from exuvia.admin import shown_url

    assert "hunter" not in shown_url("smtp://bot:hunter/2@relay.internal")


@pytest.mark.parametrize("url", [
    "smtp://bot:p@zz/zq9x@relay.internal:25",  # host "zz", path "/zq9x@relay.internal:25"
    "smtp://bot:12#zq9x@relay.internal",  # host "bot", port 12, fragment "zq9x@relay.internal"
    "smtp://bot:12?zq9x@relay.internal",
])
def test_the_rest_of_an_unencoded_password_is_never_shown(url, monkeypatch, capsys):
    """What urllib reads as a path, query or fragment after the host is the
    rest of the password: the URL is turned away, and neither the error nor
    the admin page shows any of it."""
    monkeypatch.setenv("EXUVIA_SMTP_URL", url)
    monkeypatch.setenv("EXUVIA_MAIL_FROM", "exuvia@example.com")
    for name in ("EXUVIA_SMTP_USERNAME", "EXUVIA_SMTP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    mail._warned.clear()
    assert not mail.enabled()
    err = capsys.readouterr().err
    assert "after its host" in err and "zq9x" not in err

    from exuvia.admin import _smtp_relay

    shown = _smtp_relay()["value"]
    assert shown.startswith("off: EXUVIA_SMTP_URL") and "zq9x" not in shown and "zz" not in shown
    assert mail.parse_relay("smtp://relay.internal:25/", "x@example.com").port == 25  # a bare "/" is fine


# -- the hub's notices ----------------------------------------------------------------------


@pytest.fixture
def hub(relay, tmp_path, monkeypatch):
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH_USER_HEADER", "EXUVIA_AUTH_EMAIL_HEADER",
                 "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB", "EXUVIA_DB_SCOPE", "EXUVIA_DEFAULT_ACCESS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "root")
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.example.com/")
    close_shared()
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        for who in (ALICE, BOB, ROOT):
            client.get("/api/me", headers=who)
        yield client
    close_shared()


def test_sharing_a_project_tells_the_person(hub, relay):
    hub.post("/api/projects", json={"id": "deck", "name": "Q3 deck", "access": "private"}, headers=ALICE)
    bob = uid(hub, BOB)
    hub.put("/api/projects/deck/sharing/people", json={"user": bob, "role": "viewer"}, headers=ALICE)
    [m] = relay.take()
    assert m["rcpt"] == ["bob@example.com"] and m["msg"]["Subject"] == 'alice shared "Q3 deck" with you'
    body = m["msg"].get_content()
    assert 'shared the project "Q3 deck" with you: you can view it (viewer)' in body
    assert "https://exuvia.example.com/p/deck/" in body

    # The same role again says nothing; another role says it changed.
    hub.put("/api/projects/deck/sharing/people", json={"user": bob, "role": "viewer"}, headers=ALICE)
    hub.put("/api/projects/deck/sharing/people", json={"user": bob, "role": "editor"}, headers=ALICE)
    assert relay.to() == [("bob@example.com", "Your access to Q3 deck changed")]

    # Someone who has never signed in hears at the address they were named by.
    hub.put("/api/projects/deck/sharing/people", json={"email": "Carol@Example.com", "role": "editor"}, headers=ALICE)
    assert relay.to() == [("carol@example.com", 'alice shared "Q3 deck" with you')]

    # Nobody is told about access they gave themselves.
    hub.put("/api/projects/deck/sharing/people", json={"user": uid(hub, ROOT), "role": "viewer"}, headers=ROOT)
    assert relay.to() == []


def test_handing_over_a_project_tells_the_new_owner(hub, relay):
    hub.post("/api/projects", json={"id": "deck", "name": "Q3 deck"}, headers=ALICE)
    hub.patch("/api/projects/deck/sharing", json={"owner": uid(hub, BOB)}, headers=ALICE)
    assert relay.to() == [("bob@example.com", 'You now own "Q3 deck"')]


def test_an_access_request_goes_to_the_owner_and_its_answer_back(hub, relay):
    hub.post("/api/projects", json={"id": "deck", "name": "Q3 deck", "access": "private"}, headers=ALICE)
    hub.post("/api/projects/deck/sharing/requests", json={"role": "editor", "message": "for the board"}, headers=BOB)
    [m] = relay.take()
    assert m["rcpt"] == ["alice@example.com"] and m["msg"]["Subject"] == 'bob requests access to "Q3 deck"'
    assert "> for the board" in m["msg"].get_content()

    # Asking again for the same thing doesn't nag the owner.
    hub.post("/api/projects/deck/sharing/requests", json={"role": "editor", "message": "please"}, headers=BOB)
    assert relay.to() == []

    hub.post(f"/api/projects/deck/sharing/requests/{uid(hub, BOB)}/approve", json={}, headers=ALICE)
    assert relay.to() == [("bob@example.com", "alice approved your request for Q3 deck")]


def test_a_request_on_a_project_without_an_owner_goes_to_the_admins(hub, relay, tmp_path, monkeypatch):
    # A project with no sharing settings of its own (made before sharing
    # existed) has no owner; with the hub's default made private, bob asks.
    (tmp_path / "hub" / "old" / "nodes").mkdir(parents=True)
    monkeypatch.setenv("EXUVIA_DEFAULT_ACCESS", "private")
    r = hub.post("/api/projects/old/sharing/requests", json={"role": "viewer"}, headers=BOB)
    assert r.status_code == 201
    [m] = relay.take()
    assert m["rcpt"] == ["root@example.com"] and m["msg"]["Subject"] == 'bob requests access to "old"'
    # On the admin page, where an admin can answer it: the project's own link opens it only as anyone's.
    assert "https://exuvia.example.com/admin?section=projects&q=old" in m["msg"].get_content()


def test_adding_someone_to_a_group_tells_them(hub, relay):
    g = hub.post("/api/groups", json={"name": "Research"}, headers=ALICE).json()
    hub.put(f"/api/groups/{g['id']}/people", json={"user": uid(hub, BOB), "role": "editor"}, headers=ALICE)
    [m] = relay.take()
    assert m["rcpt"] == ["bob@example.com"] and m["msg"]["Subject"] == 'alice added you to the group "Research"'
    assert f"https://exuvia.example.com/?group={g['id']}" in m["msg"].get_content()


# -- failed runs -------------------------------------------------------------------------------


def test_a_scheduled_failure_is_emailed(tmp_path, relay, monkeypatch):
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.example.com")
    project(tmp_path, failure_email=["ops@example.com", "Data <data@example.com>"])
    ws = Workspace(tmp_path)
    assert run(ws, ["ok"], trigger="schedule")["ok"]["status"] == "success"
    assert run(ws, ["boom"])["boom"]["status"] == "failed"  # manual: someone is watching
    assert relay.take() == []

    finals = run(ws, ["boom"], force={"boom"}, trigger="schedule")
    [m] = relay.take()
    assert m["rcpt"] == ["ops@example.com", "data@example.com"]
    assert m["msg"]["Subject"] == "[exuvia] desk / boom failed: ValueError: feed is empty for 2026-03-02"
    body = m["msg"].get_content()
    assert "boom failed in desk (schedule run" in body and "Params: as_of=2026-03-02" in body
    assert "Open the project: https://exuvia.example.com/" in body
    assert f"https://exuvia.example.com/api/runs/{finals['boom']['id']}" in body


def test_a_failure_is_named_by_its_exception_whatever_its_message(relay):
    run_ = {"node": "boom", "id": "r", "trigger": "schedule", "error": "RuntimeError: boom\nsecond line"}
    mail.run_failed(["ops@example.com"], "desk", run_, ui=None, api=None)
    [m] = relay.take()
    assert m["msg"]["Subject"] == "[exuvia] desk / boom failed: RuntimeError: boom"
    assert "Error:\nRuntimeError: boom\nsecond line" in m["msg"].get_content().replace("\r\n", "\n")


def test_a_cascade_after_someones_run_emails_no_failure(tmp_path, relay):
    """The failure email goes by the run a cascade follows, as the webhook
    does: not the team for a node someone is trying out upstream."""
    from tests.test_notify import cascade_after, cascading

    project(tmp_path, failure_email="ops@example.com")
    cascading(tmp_path)
    ws = Workspace(tmp_path)
    cascade_after(ws, "manual")
    assert relay.take() == []
    cascade_after(ws, "schedule")
    [m] = relay.take()
    assert m["msg"]["Subject"] == "[exuvia] desk / fragile failed: RuntimeError: cannot read source"
    # It names the run that set the cascade off (#447).
    source = ws.store.runs_for("source")[0]["id"]
    assert f"fragile failed in desk (cascade run after a schedule run of source (run {source}), finished " in (
        m["msg"].get_content()
    )


def test_a_failed_cascade_after_a_push_says_so(relay):
    run_ = {"node": "orders_daily", "id": "r2", "trigger": "cascade", "error": "KeyError: 'sku'",
            "cascade_from": {"node": "raw_orders", "id": "812", "trigger": "push"}}
    mail.run_failed(["ops@example.com"], "desk", run_, ui=None, api=None)
    [m] = relay.take()
    assert "orders_daily failed in desk (cascade run after a push of raw_orders (run 812), finished ?)." in (
        m["msg"].get_content()
    )
    # Someone's API run, as TRIGGER_WORDS writes it; a run that is not a cascade, as before.
    run_["cascade_from"]["trigger"] = "api"
    mail.run_failed(["ops@example.com"], "desk", run_, ui=None, api=None)
    assert "(cascade run after an API run of raw_orders (run 812)," in relay.take()[0]["msg"].get_content()
    mail.run_failed(["ops@example.com"], "desk", {**run_, "trigger": "schedule"}, ui=None, api=None)
    assert "orders_daily failed in desk (schedule run, finished ?)." in relay.take()[0]["msg"].get_content()


def test_failure_email_from_the_environment_and_opting_out(tmp_path, relay, monkeypatch):
    monkeypatch.setenv("EXUVIA_FAILURE_EMAIL", "ops@example.com, oncall@example.com")
    project(tmp_path)
    ws = Workspace(tmp_path)
    run(ws, ["boom"], trigger="cascade")
    assert [m["rcpt"] for m in relay.take()] == [["ops@example.com", "oncall@example.com"]]

    project(tmp_path, failure_email={"to": "me@example.com", "triggers": "all"})
    run(ws, ["boom"], force={"boom"})
    assert [m["rcpt"] for m in relay.take()] == [["me@example.com"]]

    project(tmp_path, failure_email=False)
    run(ws, ["boom"], force={"boom"}, trigger="cascade")
    assert relay.take() == []


def test_failure_email_is_held_to_the_mail_domains(tmp_path, relay, monkeypatch, capsys):
    # The project file is its editors'; EXUVIA_MAIL_DOMAINS is the admin's limit.
    monkeypatch.setenv("EXUVIA_MAIL_DOMAINS", "example.com")
    project(tmp_path, failure_email=["ops@example.com", "someone@elsewhere.test"])
    ws = Workspace(tmp_path)
    run(ws, ["boom"], trigger="schedule")
    assert [m["rcpt"] for m in relay.take()] == [["ops@example.com"]]
    assert "leaves out someone@elsewhere.test" in capsys.readouterr().err

    project(tmp_path, failure_email="someone@elsewhere.test")
    run(ws, ["boom"], force={"boom"}, trigger="schedule")
    assert relay.take() == []

    # The admin's own EXUVIA_FAILURE_EMAIL is the admin's to set.
    monkeypatch.setenv("EXUVIA_FAILURE_EMAIL", "oncall@elsewhere.test")
    project(tmp_path)
    run(ws, ["boom"], force={"boom"}, trigger="schedule")
    assert [m["rcpt"] for m in relay.take()] == [["oncall@elsewhere.test"]]


def test_failure_email_and_webhook_go_together(tmp_path, relay, monkeypatch):
    import httpx

    posted = []
    monkeypatch.setattr(notify, "_transport", httpx.MockTransport(lambda r: posted.append(r) or httpx.Response(200)))
    project(tmp_path, failure_email="ops@example.com", failure_webhook="https://hooks.test/x")
    ws = Workspace(tmp_path)
    drive(ws, lambda: ws.run(["boom"], trigger="schedule"))
    assert len(posted) == 1 and len(relay.take()) == 1


def test_hub_projects_link_to_their_own_page(tmp_path, relay, monkeypatch):
    from exuvia.hub import Hub

    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://hub.example.com")
    project(tmp_path / "desk", failure_email="ops@example.com")

    async def go():
        hub = Hub(tmp_path)
        try:
            ctx = await hub.get("desk")
            await ctx.ws.run(["boom"], trigger="schedule")
        finally:
            await hub.close()

    asyncio.run(go())
    [m] = relay.take()
    body = m["msg"].get_content()
    assert "Open the project: https://hub.example.com/p/desk/" in body
    assert "https://hub.example.com/p/desk/api/runs/" in body
