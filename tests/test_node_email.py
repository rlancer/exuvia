"""What a node emails with exuvia.email (exuvia/mail.py): sent when its run
succeeds, as HTML and plain text with a link to a view at the run's
parameters and its attachments; to the addresses it names from a scheduled
run, as a test to whoever started a run by hand, and not at all from a live
refresh or a backfill."""

import base64
import io
import json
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
import exuvia
from pathlib import Path

@exuvia.node()
def level():
    """What level.txt says."""
    import pandas as pd
    return pd.DataFrame({"v": [int(Path("level.txt").read_text())]})
'''

REPORT = r'''
import exuvia
import pandas as pd

@exuvia.node(params=["as_of"])
def report(level):
    v = int(level.v.iloc[0])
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
    return level
'''


def project(root: Path, level: int = 7) -> Path:
    (root / "nodes").mkdir(parents=True, exist_ok=True)
    cfg = {"name": "desk", "params": {"as_of": {"type": "date", "default": "2026-03-02"}}}
    (root / "exuvia.json").write_text(json.dumps(cfg), encoding="utf-8")
    for name, body in (("level", LEVEL), ("report", REPORT)):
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
    ws = Workspace(project(tmp_path))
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
    assert "<h1>Level is 7</h1>" in html
    assert "<table style=" in html and "B\\|B" not in html and "B|B" in html
    assert '<td style="border-bottom:1px solid #eaeef2;padding:6px 10px;text-align:right">-1,234.50</td>' in html
    assert f'href="{link.replace("&", "&amp;")}"' in html and ">Open Desk board</a>" in html
    # Attachments, made in the node's process.
    assert set(files) == {"movers.csv", "movers.xlsx", "notes.txt"}
    assert files["movers.csv"].decode().splitlines() == ["ticker,move", "AAA,0.0123", "B|B,-1234.5"]
    with zipfile.ZipFile(io.BytesIO(files["movers.xlsx"])) as book:  # a workbook, with the rows in it
        strings = book.read("xl/sharedStrings.xml").decode()
    assert all(f">{s}<" in strings for s in ("ticker", "move", "AAA", "B|B"))
    assert files["notes.txt"] == b"hi"
    assert 'emailed "Daily report 2026-03-02" to desk@example.com, ops@other.org' in ws.store.run(
        finals["report"]["id"]
    )["log"]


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

    # Nobody known: nothing is sent, and the log says why.
    finals = report(ws, trigger="agent")
    assert relay.take() == []
    assert "no address is known for them" in ws.store.run(finals["report"]["id"])["log"]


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
