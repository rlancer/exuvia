"""What a node emails with exuvia.email (exuvia/mail.py): sent when its run
succeeds, as HTML and plain text with a link to a view at the run's
parameters and its attachments; to the addresses it names from a scheduled
run, as a test to whoever started a run by hand, and not at all from a live
refresh or a backfill."""

import asyncio
import base64
import io
import json
import re
import textwrap
import zipfile
from pathlib import Path

import pandas as pd
import pytest

import exuvia
from exuvia import auth, mail
from exuvia.auth import Identity
from exuvia.workspace import Workspace

from test_engine import run
from tests.test_mail import relay  # noqa: F401 - the fixture

LEVEL = '''
import duckdb
import exuvia
from pathlib import Path

@exuvia.node()
def level():
    """What level.txt says."""
    return duckdb.sql(f"select {int(Path('level.txt').read_text())}::bigint as v")
'''

REPORT = r'''
import exuvia

@exuvia.node(params=["as_of"])
def report(level: "duckdb.DuckDBPyRelation"):
    v = int(level.fetchall()[0][0])
    if v > 50:
        exuvia.email("ops@example.com", "too high", "never sent")
        raise RuntimeError("far too high")
    exuvia.email(
        ["Desk <desk@example.com>", "ops@other.org"],
        f"Daily report {exuvia.param('as_of')}",
        f"# Level is {v}\n\nSee [[view:board]] and [[node:level|the level]], not `[[node:x]]`.",
        view="board",
    )
    return {"v": v}
'''

REPORT_FULL = r'''
import exuvia
import pandas as pd

@exuvia.node(params=["as_of"])
def report(level: "duckdb.DuckDBPyRelation"):
    v = int(level.fetchall()[0][0])
    if v > 50:
        exuvia.email("ops@example.com", "too high", "never sent")
        raise RuntimeError("far too high")
    movers = pd.DataFrame({"ticker": ["AAA", "B|B"], "move": [0.0123, -1234.5]})
    exuvia.email(
        ["Desk <desk@example.com>", "ops@other.org"],
        f"Daily report {exuvia.param('as_of')}",
        f"# Level is {v}\n\nSee [[view:board]] and [[node:level|the level]], not `[[node:x]]`.\n\n"
        + exuvia.table(movers),
        view="board",
        attach={"movers.csv": movers, "movers.xlsx": movers, "notes.txt": "hi"},
    )
    return {"v": v}
'''


def project(root: Path, level: int = 7, *, full: bool = False) -> Path:
    (root / "nodes").mkdir(parents=True, exist_ok=True)
    cfg = {"name": "desk", "params": {"as_of": {"type": "date", "default": "2026-03-02"}}}
    (root / "exuvia.json").write_text(json.dumps(cfg), encoding="utf-8")
    for name, body in (("level", LEVEL), ("report", REPORT_FULL if full else REPORT)):
        (root / "nodes" / f"{name}.py").write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")
    board = root / "views" / "board"
    board.mkdir(parents=True, exist_ok=True)
    (board / "view.json").write_text(json.dumps({"title": "Desk board", "reads": ["level"]}), encoding="utf-8")
    (board / "App.tsx").write_text("export default function App() { return <div/>; }\n", encoding="utf-8")
    (root / "level.txt").write_text(str(level), encoding="utf-8")
    return root


def report(ws, trigger: str = "schedule", level: int | None = None) -> dict:
    if level is not None:
        (ws.project.root / "level.txt").write_text(str(level), encoding="utf-8")
    return run(ws, ["level", "report"], force={"level", "report"}, trigger=trigger)


def parts(msg) -> tuple[str, str, dict[str, bytes]]:
    """(plain text, HTML, {attachment name: bytes}) of a message."""
    text = msg.get_body(("plain",)).get_content()
    html = msg.get_body(("html",)).get_content()
    files = {a.get_filename(): a.get_content() for a in msg.iter_attachments()}
    return text, html, {k: v.encode() if isinstance(v, str) else v for k, v in files.items()}


@pytest.fixture
def env(monkeypatch):
    for name in ("EXUVIA_MAIL_DOMAINS", "EXUVIA_PUBLIC_URL"):
        monkeypatch.delenv(name, raising=False)


def test_a_scheduled_run_emails_its_report(tmp_path, relay, env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.example.com")
    ws = Workspace(project(tmp_path, full=True))
    finals = report(ws)
    assert finals["report"]["status"] == "success"
    [m] = relay.take()
    assert m["rcpt"] == ["desk@example.com", "ops@other.org"]
    msg = m["msg"]
    assert msg["Subject"] == "Daily report 2026-03-02"
    text, html, files = parts(msg)

    link = "https://exuvia.example.com/?app=board&p.as_of=2026-03-02"
    # Plain text: the Markdown, links spelled out, the view and where it came from.
    assert text.startswith("# Level is 7")
    assert f"[Desk board]({link})" in text and "[the level](https://exuvia.example.com/#notebook/level)" in text
    assert "`[[node:x]]`" in text  # code is left as written
    assert f"Open Desk board: {link}" in text
    assert "Sent by the report node in desk (as_of=2026-03-02), from a schedule run." in text
    # HTML: rendered, the table styled inline, a button to the view.
    assert re.search(r'<h1 style="[^"]*">Level is 7</h1>', html)
    assert '<table cellpadding="0" cellspacing="0" border="0" style=' in html
    assert "B\\|B" not in html and "B|B" in html
    assert '<td style="border-bottom:1px solid #eaeef2;padding:6px 10px;text-align:right">-1,234.50</td>' in html
    assert f'href="{link.replace("&", "&amp;")}"' in html and ">Open Desk board</a>" in html
    # Attachments, made in the node's process.
    assert set(files) == {"movers.csv", "movers.xlsx", "notes.txt"}
    assert files["movers.csv"].decode().splitlines() == ["ticker,move", "AAA,0.0123", "B|B,-1234.5"]
    with zipfile.ZipFile(io.BytesIO(files["movers.xlsx"])) as book:  # a workbook, with the rows in it
        strings = book.read("xl/sharedStrings.xml").decode()
    assert all(f">{s}<" in strings for s in ("ticker", "move", "AAA", "B|B"))
    assert files["notes.txt"] == b"hi"
    done = ws.store.run(finals["report"]["id"])
    assert done["log"].splitlines() == [
        'exuvia: queued "Daily report 2026-03-02" for desk@example.com, ops@other.org',
        'exuvia: the relay accepted "Daily report 2026-03-02" for desk@example.com, ops@other.org',
    ]
    assert done["emails"] == [{
        "subject": "Daily report 2026-03-02", "to": ["desk@example.com", "ops@other.org"], "status": "accepted",
    }]


def test_a_failed_run_emails_nothing_and_a_cached_one_nothing_new(tmp_path, relay, env):  # noqa: F811
    ws = Workspace(project(tmp_path))
    assert report(ws, level=60)["report"]["status"] == "failed"
    assert relay.take() == []
    report(ws, level=7)
    assert len(relay.take()) == 1
    run(ws, ["report"], trigger="schedule")  # fresh: served from cache
    assert relay.take() == []


def test_a_run_started_by_hand_emails_only_whoever_started_it(tmp_path, relay, env):  # noqa: F811
    ws = Workspace(project(tmp_path))
    me = Identity(user="ann", email="ann@example.com", method="headers")
    with auth.signed_in(me):
        report(ws, trigger="manual")
    [m] = relay.take()
    assert m["rcpt"] == ["ann@example.com"]
    assert m["msg"]["Subject"] == "[test] Daily report 2026-03-02"
    text, html, _ = parts(m["msg"])
    assert text.startswith("A test: you started this manual run, so it emails only you.")
    assert "desk@example.com, ops@other.org" in text and "A test:" in html

    # Nobody known: nothing is sent, and the log says why, in English.
    for trigger, what in (("agent", "an agent run"), ("api", "an API run"), ("manual", "a manual run")):
        finals = report(ws, trigger=trigger)
        assert relay.take() == []
        log = ws.store.run(finals["report"]["id"])["log"]
        assert f"{what} emails only whoever started it" in log and "no address is known for them" in log
        assert ws.store.run(finals["report"]["id"])["emails"][0]["error"].startswith(what)

    # A test from an API run says so in its foot.
    with auth.signed_in(me):
        report(ws, trigger="api")
    [m] = relay.take()
    text = parts(m["msg"])[0]
    assert text.startswith("A test: you started this API run, so it emails only you.")
    assert "from an API run." in text


def test_run_node_says_what_became_of_the_emails(tmp_path, relay, env):  # noqa: F811
    """The agent that runs a node to see what it emails reads it in run_node's
    answer, as read_run's ``emails``, without another call."""
    import asyncio

    from exuvia.agent import Agent

    agent = Agent(Workspace(project(tmp_path)))
    run(agent.ws, ["level"])
    relay.take()  # the cascade's
    with auth.signed_in(Identity(user="ann", email="ann@example.com", method="headers")):
        ok, text, _ = asyncio.run(agent._call("run_node", {"name": "report"}))
    got = json.loads(text)
    # As the run records them: `queued` until the relay has taken the message
    # (it is sent after the run, off its thread), `accepted` once it has.
    assert ok and [(e["subject"], e["to"]) for e in got["emails"]] == [("[test] Daily report 2026-03-02", ["ann@example.com"])]
    assert got["emails"][0]["status"] in ("queued", "accepted")
    mail.wait(None)
    stored = agent.ws.store.run(got["run_id"])["emails"]
    assert [(e["subject"], e["to"], e["status"]) for e in stored] == [("[test] Daily report 2026-03-02", ["ann@example.com"], "accepted")]
    assert [m["rcpt"] for m in relay.take()] == [["ann@example.com"]]


def test_a_cascade_emails_as_the_run_that_set_it_off(tmp_path, relay, env):  # noqa: F811
    ws = Workspace(project(tmp_path))
    me = Identity(user="ann", email="ann@example.com", method="headers")
    report(ws)
    relay.take()

    # Someone runs level by hand: report reruns as a cascade, and sends ann a
    # test, not the desk the real thing.
    (tmp_path / "level.txt").write_text("8", encoding="utf-8")
    with auth.signed_in(me):
        run(ws, ["level"], force={"level"})
    done = ws.store.runs_for("report")[0]
    assert (done["trigger"], done["started_by"], done["status"]) == ("cascade", "ann", "success")
    [m] = relay.take()
    assert m["rcpt"] == ["ann@example.com"]
    assert m["msg"]["Subject"] == "[test] Daily report 2026-03-02"
    assert parts(m["msg"])[0].startswith(
        "A test: you started the manual run this cascade follows, so it emails only you."
    )
    # Nobody known: nothing is sent.
    (tmp_path / "level.txt").write_text("9", encoding="utf-8")
    run(ws, ["level"], force={"level"}, trigger="agent")
    assert relay.take() == []
    assert "a cascade after the agent run emails only whoever started it" in ws.store.run(ws.store.runs_for("report")[0]["id"])["log"]

    # A schedule's cascade, and a push's (cascade_from), send to the addresses
    # given, whoever is signed in.
    (tmp_path / "level.txt").write_text("10", encoding="utf-8")
    run(ws, ["level"], force={"level"}, trigger="schedule")
    assert [m["rcpt"] for m in relay.take()] == [["desk@example.com", "ops@other.org"]]
    (tmp_path / "level.txt").write_text("11", encoding="utf-8")

    async def pushed():
        ws.bus.bind(asyncio.get_running_loop())
        with auth.signed_in(me):
            await ws.run(["level"], force={"level"}, cascade=False)
            started, task, _, _ = ws.cascade_from(["level"])
        assert started == ["report"]
        await task

    asyncio.run(pushed())
    assert [m["rcpt"] for m in relay.take()] == [["desk@example.com", "ops@other.org"]]
    assert ws.store.runs_for("report")[0]["started_by"] == "ann"


@pytest.mark.parametrize("trigger", ["live", "backfill"])
def test_a_live_refresh_or_a_backfill_emails_nothing(tmp_path, relay, env, trigger):  # noqa: F811
    ws = Workspace(project(tmp_path))
    with auth.signed_in(Identity(user="ann", email="ann@example.com", method="headers")):
        finals = report(ws, trigger=trigger)
    assert relay.take() == []
    assert f"a {trigger} run sends no email" in ws.store.run(finals["report"]["id"])["log"]


def test_mail_domains_limit_where_nodes_send(tmp_path, relay, env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("EXUVIA_MAIL_DOMAINS", "example.com")
    ws = Workspace(project(tmp_path))
    finals = report(ws, trigger="cli")
    assert [m["rcpt"] for m in relay.take()] == [["desk@example.com"]]
    assert "EXUVIA_MAIL_DOMAINS leaves out ops@other.org" in ws.store.run(finals["report"]["id"])["log"]


def test_with_email_off_the_log_says_so(tmp_path, env, monkeypatch):
    monkeypatch.delenv("EXUVIA_SMTP_URL", raising=False)
    ws = Workspace(project(tmp_path))
    finals = report(ws)
    assert finals["report"]["status"] == "success"
    assert 'email is off on this server (EXUVIA_SMTP_URL, EXUVIA_MAIL_FROM): "Daily report' in ws.store.run(
        finals["report"]["id"]
    )["log"]


def test_a_relay_that_refuses_the_connection_fails_the_email_not_the_run(tmp_path, env, monkeypatch):
    """The run succeeds; its email is recorded queued, then failed with why."""
    monkeypatch.setenv("EXUVIA_SMTP_URL", "smtp://127.0.0.1:1")
    monkeypatch.setenv("EXUVIA_MAIL_FROM", "exuvia@example.com")
    ws = Workspace(project(tmp_path))
    finals = report(ws)
    assert finals["report"]["status"] == "success"
    mail.wait(None)
    done = ws.store.run(finals["report"]["id"])
    [e] = done["emails"]
    assert e["status"] == "failed" and e["error"].startswith("ConnectionRefusedError")
    assert 'queued "Daily report 2026-03-02"' in done["log"]
    assert 'could not email "Daily report 2026-03-02" to desk@example.com, ops@other.org' in done["log"]


def test_an_email_not_sent_is_recorded_with_why(tmp_path, relay, env, monkeypatch):  # noqa: F811
    monkeypatch.setenv("EXUVIA_MAIL_DOMAINS", "nowhere.test")
    ws = Workspace(project(tmp_path))
    finals = report(ws)
    assert ws.store.run(finals["report"]["id"])["emails"] == [{
        "subject": "Daily report 2026-03-02", "to": [], "status": "not_sent",
        "error": "EXUVIA_MAIL_DOMAINS allows none of its addresses", "left_out": ["desk@example.com", "ops@other.org"],
    }]
    monkeypatch.delenv("EXUVIA_MAIL_DOMAINS")
    monkeypatch.delenv("EXUVIA_SMTP_URL")
    finals = report(ws)
    assert ws.store.run(finals["report"]["id"])["emails"][0]["status"] == "not_sent"


def test_exuvia_run_prints_what_the_relay_said(tmp_path, relay, env, monkeypatch, capsys):  # noqa: F811
    """`exuvia run`: the node's result, then each email's, and exit 0 when an
    email failed but every node succeeded."""
    import sys

    from exuvia import cli

    root = project(tmp_path)
    monkeypatch.setattr(sys, "argv", ["exuvia", "run", str(root), "report"])
    with pytest.raises(SystemExit) as ex:
        cli.main()
    assert ex.value.code == 0
    out = capsys.readouterr().out
    assert ' success  report\n   email  accepted  "Daily report 2026-03-02" to desk@example.com, ops@other.org' in out
    assert len(relay.take()) == 1

    monkeypatch.setenv("EXUVIA_SMTP_URL", "smtp://127.0.0.1:1")
    monkeypatch.setattr(sys, "argv", ["exuvia", "run", str(root), "report", "--force"])
    with pytest.raises(SystemExit) as ex:
        cli.main()
    assert ex.value.code == 0
    out = capsys.readouterr().out
    assert ' success  report\n   email  failed  "Daily report 2026-03-02" to desk@example.com, ops@other.org  — ConnectionRefusedError' in out


def test_exuvia_run_names_what_the_mail_domains_left_out():
    from exuvia.cli import email_line

    line = email_line({"subject": "R", "to": ["a@example.com"], "status": "accepted", "left_out": ["b@evil.com"]})
    assert line == '   email  accepted  "R" to a@example.com (EXUVIA_MAIL_DOMAINS left out: b@evil.com)'


def test_exuvia_run_waits_for_an_email_slower_than_the_relay_timeout(tmp_path, relay, env, monkeypatch, capsys):  # noqa: F811
    """A picture can take the browser longer than mail.wait's default (a view
    may have 30 s to render): `exuvia run` still waits for what the relay
    said instead of printing "queued"."""
    import sys
    import time

    from exuvia import cli

    real = mail._Job.charts
    monkeypatch.setattr(mail._Job, "charts", lambda self: (time.sleep(0.5), real(self)))
    monkeypatch.setattr(mail.wait, "__defaults__", (0.05,))  # as if the drawing outlasted the default
    monkeypatch.setattr(sys, "argv", ["exuvia", "run", str(project(tmp_path)), "report"])
    with pytest.raises(SystemExit):
        cli.main()
    assert '   email  accepted  "Daily report 2026-03-02"' in capsys.readouterr().out
    assert len(relay.take()) == 1


def test_without_a_public_url_the_email_names_the_view(tmp_path, relay, env):  # noqa: F811
    ws = Workspace(project(tmp_path))
    report(ws)
    text, html, _ = parts(relay.take()[0]["msg"])
    assert "See **Desk board** and **the level**" in text
    assert 'The view "Desk board" is in desk.' in text
    assert "Open the project" not in text and "<a " not in html


def test_email_outside_a_run_prints_and_checks(capsys, monkeypatch):
    monkeypatch.setattr(exuvia, "_runtime", None)
    exuvia.email("a@example.com", "Hi", "**there**", attach={"t.json": {"a": 1}})
    out = capsys.readouterr().out
    assert "not in a node run" in out and "a@example.com: Hi; attached: t.json" in out
    with pytest.raises(ValueError, match="no email address"):
        exuvia.email("nobody", "Hi", "x")
    with pytest.raises(ValueError, match="subject"):
        exuvia.email("a@example.com", "  ", "x")
    with pytest.raises(ValueError, match="empty"):
        exuvia.email("a@example.com", "Hi", " ")
    with pytest.raises(TypeError):
        exuvia.email("a@example.com", "Hi", 3)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="view"):
        exuvia.email("a@example.com", "Hi", "x", view="Not A View")
    with pytest.raises(ValueError, match="attaches as"):
        exuvia.email("a@example.com", "Hi", "x", attach={"t.txt": pd.DataFrame({"a": [1]})})
    with pytest.raises(TypeError, match="attach"):
        exuvia.email("a@example.com", "Hi", "x", attach={"t.bin": object()})
    with pytest.raises(ValueError, match="file name"):
        exuvia.email("a@example.com", "Hi", "x", attach={"../t.csv": "x"})
    with pytest.raises(ValueError, match="at most"):
        exuvia.email([f"p{i}@example.com" for i in range(mail.MAX_TO + 1)], "Hi", "x")


def test_email_inside_a_run_is_capped(monkeypatch):
    monkeypatch.setattr(exuvia, "_runtime", {"node": "n", "params": {}})
    for i in range(mail.MAX_EMAILS):
        exuvia.email("a@example.com, b@example.com", f"Hi\n{i}", "x")
    with pytest.raises(RuntimeError):
        exuvia.email("a@example.com", "one too many", "x")
    first = exuvia._runtime["emails"][0]
    assert first["to"] == ["a@example.com", "b@example.com"] and first["subject"] == "Hi 0"


def test_what_a_runner_sends_is_checked_again():
    ok = base64.b64encode(b"x").decode()
    raw = [
        {"to": ["a@example.com"], "subject": "s", "markdown": "m", "view": "Bad View",
         "attach": [{"name": "a.txt", "type": "text/plain", "data": ok}, {"name": "../b", "data": ok},
                    {"name": "c.txt", "data": "%%%"}]},
        {"to": "nobody", "subject": "s", "markdown": "m"},
        {"to": ["a@example.com"], "subject": "", "markdown": "m"},
        {"to": ["a@example.com"], "subject": "s", "markdown": 3},
        "junk",
    ] + [{"to": "a@example.com", "subject": "s", "markdown": "m"}] * 20
    got = mail.clean(raw)
    assert len(got) == mail.MAX_EMAILS
    assert got[0]["view"] is None and got[0]["attach"] == [("a.txt", "text/plain", b"x")]


def test_a_table_as_markdown():
    df = pd.DataFrame({
        "day": pd.to_datetime(["2026-03-02", "2026-03-03"]),
        "n": [2026, 7],
        "x": [1234567.891, float("nan")],
        "ok": [True, False],
        "note": ["a|b", None],
    })
    assert exuvia.table(df).splitlines() == [
        "| day | n | x | ok | note |",
        "|---|---:|---:|---|---|",
        "| 2026-03-02 | 2026 | 1,234,567.89 | true | a\\|b |",
        "| 2026-03-03 | 7 |  | false |  |",
    ]
    assert exuvia.table(df, limit=1).endswith("\n_… and 1 more row_")
    # A column of floats keeps one format, so its numbers line up.
    prices = pd.DataFrame({"close": [231.4, 251.0], "pct": [0.0123, -0.0231], "shares": [3.0, 4.0]})
    assert exuvia.table(prices).splitlines()[2:] == ["| 231.40 | 0.0123 | 3 |", "| 251.00 | -0.0231 | 4 |"]
    with pytest.raises(TypeError):
        exuvia.table([1, 2])


# -- pictures, and HTML every mail app lays out ----------------------------------------

CHARTS = r"""
import exuvia
import pandas as pd

@exuvia.node()
def charts():
    days = pd.DataFrame({"day": pd.date_range("2026-11-01", periods=30), "pnl": [i * 3 % 17 for i in range(30)]})
    desks = pd.DataFrame({"desk": ["Rates", "FX", "Credit"], "pnl": [12.5, -3.0, 7.25]})
    line = exuvia.chart(days, {"title": "P&L by day", "mark": "line", "encoding": {
        "x": {"field": "day", "type": "temporal"}, "y": {"field": "pnl", "type": "quantitative"}}})
    bar = exuvia.chart(desks, {"mark": "bar", "encoding": {
        "x": {"field": "desk", "type": "nominal"}, "y": {"field": "pnl", "type": "quantitative"}}},
        alt="P&L by desk", height=160)
    exuvia.email("desk@example.com", "Charts", f"# Today\n\n{line}\n\nBy desk:\n\n{bar}\n\n" + exuvia.table(desks))
    return desks
"""


def _png(width: int, height: int) -> bytes:
    import struct
    import zlib

    def chunk(kind: bytes, data: bytes) -> bytes:
        return struct.pack(">I", len(data)) + kind + data + struct.pack(">I", zlib.crc32(kind + data))

    rows = b"".join(b"\x00" + b"\xff\xff\xff" * width for _ in range(height))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(rows)) + chunk(b"IEND", b""))


def email_safe(html: str) -> None:
    """What the HTML must hold to, for the mail apps that render least
    (caniemail.com): no data: URLs or SVG (Gmail, Outlook), no stylesheet,
    flex, grid or positioning (Outlook on Windows lays out tables only),
    every picture sized and with words, and under Gmail's clipping size."""
    assert "data:" not in html and "<svg" not in html.lower()
    assert "<style" not in html and "<script" not in html.lower()
    assert not re.search(r"display:\s*(flex|grid)|position:\s*(absolute|fixed|relative)|float:", html)
    assert '<!--[if mso]><table role="presentation" cellpadding="0" cellspacing="0" border="0" width="640">' in html
    for img in re.findall(r"<img [^>]*>", html):
        assert re.search(r' alt="[^"]+"', img) and re.search(r' width="\d+"', img), img
    assert len(html.encode()) < 102_000  # Gmail clips a message's HTML past 102 KB


def test_a_report_with_charts_carries_them_as_pictures(tmp_path, relay, env):  # noqa: F811
    pytest.importorskip("vl_convert")
    (tmp_path / "nodes").mkdir()
    (tmp_path / "exuvia.json").write_text(json.dumps({"name": "desk"}), encoding="utf-8")
    (tmp_path / "nodes" / "charts.py").write_text(textwrap.dedent(CHARTS).lstrip(), encoding="utf-8")
    ws = Workspace(tmp_path)
    assert run(ws, ["charts"], trigger="schedule")["charts"]["status"] == "success"
    [m] = relay.take()
    msg = m["msg"]
    text, html, files = parts(msg)
    assert files == {}  # pictures are in the email, not attachments
    related = next(p for p in msg.walk() if p.get_content_type() == "multipart/related")
    pngs = [p for p in related.iter_parts() if p.get_content_type() == "image/png"]
    assert len(pngs) == 2
    cids = [p["Content-ID"].strip("<>") for p in pngs]
    assert all(f'src="cid:{cid}"' in html for cid in cids)
    assert all(p.get_content_disposition() == "inline" for p in pngs)
    # Drawn at twice the size they show at, as wide as the email's column.
    shown = dict(re.findall(r'src="cid:([^"]+)" alt="[^"]*" width="(\d+)"', html))
    for p in pngs:
        w, h = mail._image_size(p.get_content())
        assert int(shown[p["Content-ID"].strip("<>")]) == mail.CONTENT_WIDTH == w // 2
    assert 'alt="P&amp;L by day"' in html and 'alt="P&amp;L by desk"' in html
    assert "[P&L by day]" in text and "[P&L by desk]" in text and "exuvia-image" not in text
    email_safe(html)


def test_pictures_from_bytes_a_figure_and_their_limits(monkeypatch):
    monkeypatch.setattr(exuvia, "_runtime", None)
    md = exuvia.image(_png(300, 100), alt="a strip")
    assert re.fullmatch(r"!\[a strip\]\(exuvia-image:[0-9a-f]{16}\)", md)
    [img] = mail._images_in(f"before {md} after {md}")  # once, however often shown
    assert (img["width"], img["height"], img["type"]) == (300, 100, "image/png")
    wide = mail._images_in(exuvia.image(_png(2000, 500), alt="wide"))[0]
    assert (wide["width"], wide["height"]) == (mail.CONTENT_WIDTH, 148)  # no wider than the column
    with pytest.raises(ValueError, match="PNG, JPEG or GIF"):
        exuvia.image(b"<svg/>")
    with pytest.raises(TypeError, match="matplotlib figure"):
        exuvia.image("x.png")
    with pytest.raises(ValueError, match="no picture made in this run"):
        mail.compose("a@example.com", "Hi", "![x](exuvia-image:0123456789abcdef)")
    msg = mail.compose("a@example.com", "Hi", f"look:\n\n{md}")
    assert [i["width"] for i in msg["images"]] == [300]

    # From elsewhere (a runner), checked again: what is not a picture is dropped.
    good = {"id": "0123456789abcdef", "data": base64.b64encode(_png(10, 10)).decode(), "width": 99999}
    bad = {"id": "fedcba9876543210", "data": base64.b64encode(b"<svg/>").decode()}
    [e] = mail.clean([{"to": "a@example.com", "subject": "s", "markdown": "m", "images": [good, bad, "x"]}])
    assert [(i["id"], i["width"]) for i in e["images"]] == [("0123456789abcdef", 10)]


def test_the_email_is_laid_out_for_every_mail_app():
    e = mail.clean([{
        "to": "a@example.com", "subject": "Daily", "view": "board",
        "markdown": "# Daily\n\nThe *first* line, previewed.\n\n| a | b |\n|---|--:|\n| x | 1 |\n\n"
                    "![missing](exuvia-image:0123456789abcdef)",
    }])[0]
    subject, text, html = mail.node_email(
        e, project="desk", node="report", trigger="schedule", params={}, ui="https://x.example.com/",
        views={"board": "Board"},
    )
    email_safe(html)
    assert '<meta name="color-scheme" content="light">' in html
    assert "mso-hide:all;\">Daily The first line, previewed.</div>" in html  # the preview line
    assert "<em>missing</em>" in html and "cid:" not in html  # a picture it doesn't carry is its words
    # The button is a table cell with the colour on it, which Outlook keeps.
    assert re.search(r'<td bgcolor="#1f2328"[^>]*><a href="https://x\.example\.com/\?app=board"', html)


# -- pictures drawn by a browser: views, and charts the node could not draw (render.py)------------------

class FakeBrowser:
    """Stands in for render.py's browser: answers every picture with a PNG, or
    fails, and keeps what it was asked to draw."""

    def __init__(self, monkeypatch, fail: bool = False):
        from exuvia import render

        self.views: list[tuple[str, dict, int]] = []
        self.charts: list[dict] = []

        def view(url, headers, width, max_height=render.MAX_HEIGHT):
            self.views.append((url, headers, width))
            if fail:
                raise RuntimeError("the view did not render (runtime error)")
            return _png(2 * width, 600)

        def chart(spec):
            self.charts.append(spec)
            return _png(1184, 480)

        monkeypatch.setattr(render, "render_view", view)
        monkeypatch.setattr(render, "render_chart", chart)
        monkeypatch.setenv("EXUVIA_RENDER_URL", "ws://browser.internal:3000")
        monkeypatch.setenv("EXUVIA_RENDER_SOURCE_URL", "http://hub.internal:7420")


@pytest.fixture
def renderer(monkeypatch):
    return FakeBrowser(monkeypatch)


PICTURE = r"""
import sys
import exuvia
import pandas as pd

@exuvia.node(params=["as_of"])
def report(level):
    sys.modules["vl_convert"] = None  # as in a project without vl-convert-python: the browser draws it
    desks = pd.DataFrame({"desk": ["Rates", "FX"], "pnl": [12.5, -3.0]})
    bar = exuvia.chart(desks, {"mark": "bar", "encoding": {
        "x": {"field": "desk", "type": "nominal"}, "y": {"field": "pnl", "type": "quantitative"}}}, alt="P&L by desk")
    exuvia.email("desk@example.com", "With pictures", f"# Today\n\n{bar}", view="board", picture=True)
    return level
"""


def test_the_renderer_draws_the_view_and_the_charts_the_node_could_not(tmp_path, relay, env, renderer, monkeypatch):  # noqa: F811
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.example.com")
    monkeypatch.setenv("EXUVIA_API_TOKEN", "tok")
    root = project(tmp_path)
    (root / "nodes" / "report.py").write_text(textwrap.dedent(PICTURE).lstrip(), encoding="utf-8")
    ws = Workspace(root)
    assert report(ws)["report"]["status"] == "success"
    [m] = relay.take()
    text, html, files = parts(m["msg"])

    [chart] = renderer.charts
    assert chart["data"]["values"] == [{"desk": "Rates", "pnl": 12.5}, {"desk": "FX", "pnl": -3.0}]
    assert chart["width"] == mail.CONTENT_WIDTH and chart["config"]["axisXDiscrete"] == {"labelAngle": 0}
    # The view as an app at the run's parameters, opened where the browser finds the server, with its token.
    assert renderer.views == [
        ("http://hub.internal:7420/?app=board&p.as_of=2026-03-02", {"Authorization": "Bearer tok"}, mail.CONTENT_WIDTH)
    ]

    related = next(p for p in m["msg"].walk() if p.get_content_type() == "multipart/related")
    assert len([p for p in related.iter_parts() if p.get_content_type() == "image/png"]) == 2
    assert 'alt="P&amp;L by desk"' in html and 'alt="Desk board"' in html
    # The picture of the view links to it, above its button.
    link = "https://exuvia.example.com/?app=board&amp;p.as_of=2026-03-02"
    shot = re.search(rf'<a href="{re.escape(link)}" style="[^"]*"><img src="cid:[0-9a-f]{{16}}@exuvia" alt="Desk board"', html)
    assert shot and shot.start() < html.index(">Open Desk board</a>")
    assert "[P&L by desk]" in text and "exuvia-image" not in text and files == {}
    email_safe(html)


def test_without_a_renderer_the_email_goes_with_words_and_a_link(tmp_path, relay, env, monkeypatch):  # noqa: F811
    monkeypatch.delenv("EXUVIA_RENDER_URL", raising=False)
    root = project(tmp_path)
    (root / "nodes" / "report.py").write_text(textwrap.dedent(PICTURE).lstrip(), encoding="utf-8")
    ws = Workspace(root)
    finals = report(ws)
    [m] = relay.take()
    _, html, _ = parts(m["msg"])
    assert "<em>P&amp;L by desk</em>" in html and "cid:" not in html
    log = ws.store.run(finals["report"]["id"])["log"]
    assert "1 chart(s) not drawn: the node has no vl-convert-python and this server no browser" in log
    assert "no picture of board: it takes a browser (EXUVIA_RENDER_URL)" in log


def test_a_renderer_that_fails_leaves_the_link(tmp_path, relay, env, monkeypatch):  # noqa: F811
    FakeBrowser(monkeypatch, fail=True)
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.example.com")
    root = project(tmp_path)
    (root / "nodes" / "report.py").write_text(textwrap.dedent(PICTURE).lstrip(), encoding="utf-8")
    ws = Workspace(root)
    finals = report(ws)
    [m] = relay.take()
    _, html, _ = parts(m["msg"])
    assert ">Open Desk board</a>" in html and 'alt="Desk board"' not in html  # the link, no picture
    log = ws.store.run(finals["report"]["id"])["log"]
    assert "no picture of board: RuntimeError: the view did not render (runtime error); the email links to it" in log


def test_picture_needs_a_view():
    with pytest.raises(ValueError, match="give view= too"):
        mail.compose("a@example.com", "Hi", "x", picture=True)
    # From a runner, picture without a view is dropped.
    [e] = mail.clean([{"to": "a@example.com", "subject": "s", "markdown": "m", "picture": True}])
    assert e["picture"] is False


def test_a_hub_lets_the_renderer_in_with_a_short_link(tmp_path):
    import time
    from types import SimpleNamespace

    from exuvia.hub import RENDER_LINK_LABEL, RENDER_LINK_SECONDS, Hub
    from exuvia.sharing import open_sharing

    sharing = open_sharing(tmp_path / "hub.db", None)
    hub = SimpleNamespace(sharing=sharing)
    headers, done = Hub.render_access(hub, "desk")
    token = headers["X-Exuvia-Link"]
    assert sharing.link_project(token) == "desk"
    [row] = sharing.links("desk")
    assert row["expires_at"] <= time.time() + RENDER_LINK_SECONDS
    # Named for what it is, also when the agent's screenshot_view asked for it (#387).
    assert row["name"] == RENDER_LINK_LABEL and "email" not in row["name"]
    done()
    assert sharing.links("desk") == [] and sharing.link_project(token) is None
    assert Hub.render_access(SimpleNamespace(sharing=None), "desk")[0] == {}
