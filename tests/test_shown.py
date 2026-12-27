"""Charts, tables and views the agent shows in its chat (exuvia/shown.py)."""

import json
import time

import pytest
from fastapi.testclient import TestClient

from exuvia.agent import TOOLS, Agent
from exuvia.llm import ToolCall, Turn
from exuvia.server import create_app
from exuvia.shown import make
from exuvia.workspace import Workspace

SALES = "select * from (values ('Jan', {}), ('Feb', 20)) as t(month, revenue)\n"
BARS = {"mark": "bar", "encoding": {"x": {"field": "month"}, "y": {"field": "revenue", "type": "quantitative"}}}


class Shows:
    """Calls `show` with the arguments it is given, then answers in words."""

    label = "scripted"
    project = None

    def __init__(self, args):
        self.args = args
        self.read = []

    def add_user(self, history, text):
        history.append({"role": "user", "content": text})

    def add_tool_results(self, history, results):
        self.read += results

    async def turn(self, system, tools, history):
        if not self.read:
            yield {"type": "turn_end", "turn": Turn("tool_use", [ToolCall("call_0", "show", self.args)])}
        else:
            yield {"type": "text", "text": "February was better."}
            yield {"type": "turn_end", "turn": Turn(status="end", calls=[])}


@pytest.fixture
def project(tmp_path):
    (tmp_path / "nodes").mkdir()
    (tmp_path / "nodes" / "sales.sql").write_text(SALES.format(10))
    (tmp_path / "nodes" / "other.sql").write_text("select 1 as revenue\n")
    app = create_app(tmp_path)
    with TestClient(app) as client:
        run(client)
        yield client, app.state._ctx.agent, tmp_path


def run(client, node="sales"):
    r = client.post("/api/run", json={"nodes": [node], "force": True})
    assert r.status_code == 200, r.text
    end = time.time() + 30
    while time.time() < end:
        runs = client.get(f"/api/nodes/{node}/runs").json()
        if runs and all(x["status"] not in ("queued", "running") for x in runs):
            assert runs[0]["status"] == "success"
            return runs[0]["id"]
        time.sleep(0.05)
    raise AssertionError("the run did not end")


def ask(client, agent, args):
    """The events of a turn in which the model calls `show`, and the chat's id."""
    agent.provider = Shows(args)
    r = client.post("/api/agent", json={"message": "how are sales?"})
    events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
    return events, next(e["session_id"] for e in events if e["type"] == "session")


def test_a_chart_is_shown_and_is_still_there_after_a_reload(project):
    client, agent, _ = project
    events, chat = ask(client, agent, {"title": "Revenue by month (EUR)", "sql": "select month, revenue from sales", "chart": BARS})
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["ok"] and result["name"] == "show"
    block = result["shown"]
    assert block["title"] == "Revenue by month (EUR)" and block["chart"] == BARS
    # The model reads the figures it writes about; the conversation keeps how the block was made, not its rows.
    said = json.loads(agent.provider.read[0][1])
    assert said["rows"] == "2" and said["data"] == [["Jan", 10], ["Feb", 20]]
    assert "rows" not in block and list(block["runs"]) == ["sales"]

    saved = client.get(f"/api/agent/{chat}").json()["events"]
    again = next(e for e in saved if e["type"] == "tool_result")["shown"]
    assert again == block
    got = client.get(f"/api/agent/{chat}/shown/{block['id']}").json()
    assert got["rows"] == [["Jan", 10], ["Feb", 20]] and got["changed"] == got["gone"] == []
    assert client.get(f"/api/agent/{chat}/shown/nope").status_code == 404
    assert client.get(f"/api/agent/nochat/shown/{block['id']}").status_code == 404


def test_it_keeps_the_figures_of_the_answer_and_offers_the_current_ones(project):
    client, agent, root = project
    _, chat = ask(client, agent, {"title": "Sales", "sql": "select revenue from sales order by month desc"})
    block = client.get(f"/api/agent/{chat}").json()["events"][2]["shown"]
    url = f"/api/agent/{chat}/shown/{block['id']}"
    assert block["chart"] is None

    run(client)  # the same data again is not news
    run(client, "other")  # nor is a node it does not read, though a column has its name
    assert client.get(url).json()["changed"] == []

    source = client.get("/api/nodes/sales/source").json()
    r = client.put("/api/nodes/sales", json={"source": SALES.format(99), "kind": "sql", "base": source.get("hash")})
    assert r.status_code == 200, r.text
    run(client)
    was = client.get(url).json()
    assert was["rows"] == [[10], [20]] and was["changed"] == ["sales"] and was["gone"] == []
    assert client.get(url, params={"current": True}).json()["rows"] == [[99], [20]]


def test_it_says_when_the_output_it_was_drawn_from_is_gone(project):
    client, agent, _ = project
    _, chat = ask(client, agent, {"title": "Sales", "sql": "select revenue from sales"})
    block = client.get(f"/api/agent/{chat}").json()["events"][2]["shown"]
    source = client.get("/api/nodes/sales/source").json()
    client.put("/api/nodes/sales", json={"source": SALES.format(99), "kind": "sql", "base": source.get("hash")})
    run(client)
    client.put("/api/storage/retention", json={"default": None, "nodes": {"sales": {"keep_versions": 1}}})
    assert client.post("/api/storage/retention/apply", json={"node": "sales"}).json()["audit"]["expired_runs"] == 1
    url = f"/api/agent/{chat}/shown/{block['id']}"
    got = client.get(url).json()
    assert got["gone"] == got["changed"] == ["sales"] and got["rows"] == []
    assert client.get(url, params={"current": True}).json()["rows"] == [[99], [20]]


def test_a_model_is_told_why_nothing_was_shown(project):
    _, agent, _ = project

    def why(**args):
        ok, text, extra = make(agent.ws, {"title": "t", "sql": "select month, revenue from sales", **args})
        assert not ok and not extra
        return text

    assert "no table named" in why(sql="select * from nope").lower() or "nope" in why(sql="select * from nope")
    assert "no rows" in why(sql="select * from sales where revenue > 1000")
    assert "`mark`" in why(chart={"encoding": {}})
    wrong = {"layer": [{"mark": "line", "encoding": {"y": {"field": "profit"}, "tooltip": [{"field": "month"}]}}]}
    assert "`profit`" in why(chart=wrong) and "`month`" in why(chart=wrong)
    assert "more than 5,000" in why(sql="select month, i as revenue from sales, range(4000) r(i)", chart=BARS)
    # A table that long is shown to its 5,000th row; a transform makes columns of its own.
    ok, said, _ = make(agent.ws, {"title": "t", "sql": "select * from sales, range(4000)"})
    said = json.loads(said)
    assert ok and said["rows"] == "5000+" and len(said["first_100_rows"]) == 100 and "first 100 rows" in said["note"]
    made = {**wrong, "transform": [{"calculate": "datum.revenue / 2", "as": "profit"}]}
    assert make(agent.ws, {"title": "t", "sql": "select month, revenue from sales", "chart": made})[0]


def test_a_chart_draws_the_query_at_the_size_of_the_chat(project):
    _, agent, _ = project
    spec = {**BARS, "data": {"url": "https://example.com/x.csv"}, "width": 900, "height": 400, "title": "twice"}
    assert make(agent.ws, {"title": "t", "sql": "select * from sales", "chart": spec})[2]["shown"]["chart"] == BARS
    steps = {**BARS, "height": {"step": 18}}
    assert make(agent.ws, {"title": "t", "sql": "select * from sales", "chart": steps})[2]["shown"]["chart"] == steps


def test_only_the_chat_has_the_tool(tmp_path):
    agent = Agent(Workspace(tmp_path))
    assert "show" not in {t["name"] for t in TOOLS}
    for agent.compact in (True, False):
        assert "show" in {t["name"] for t in agent._offered_tools()}


BOARD = '''import { rows, useTable } from "exuvia";
export default function Board() { return <p>{rows(useTable("sales")).length}</p>; }
'''


@pytest.fixture
def board(project):
    """The project with a view of `sales`, which the agent showed: the client, the agent, its folder, the block and its address."""
    client, agent, root = project
    folder = root / "views" / "board"
    folder.mkdir(parents=True)
    (folder / "view.json").write_text(json.dumps({"title": "Sales board", "reads": ["sales"]}))
    (folder / "App.tsx").write_text(BOARD)
    agent.ws.reload()
    events, chat = ask(client, agent, {"view": "board"})  # titled as the view is
    result = next(e for e in events if e["type"] == "tool_result")
    assert result["ok"], agent.provider.read
    return client, agent, folder, result["shown"], f"/api/agent/{chat}/shown/{result['shown']['id']}"


def test_a_view_is_shown_at_the_files_and_runs_of_the_answer(board):
    client, agent, folder, block, url = board
    said = json.loads(agent.provider.read[0][1])
    assert said["shown"] == "view" and said["reads"] == ["sales"] and said["state"] == "ready"
    got = client.get(url).json()
    assert got["view"]["bundle"]["ok"] and got["view"]["title"] == "Sales board"
    assert (got["edited"], got["changed"], got["gone"]) == (False, [], [])

    source = client.get("/api/nodes/sales/source").json()
    client.put("/api/nodes/sales", json={"source": SALES.format(99), "kind": "sql", "base": source.get("hash")})
    run(client)
    (folder / "App.tsx").write_text(BOARD.replace("<p>", "<b>").replace("</p>", "</b>"))
    agent.ws.reload()

    then, now = client.get(url).json(), client.get(url + "?current=true").json()
    assert then["edited"] and then["changed"] == ["sales"]
    code = lambda a: next(f["source"] for f in a["view"]["sources"] if f["path"] == "App.tsx")  # noqa: E731
    assert "<p>" in code(then) and "<b>" in code(now)
    assert client.get(url + "/data/sales").json()["rows"] == [["Jan", 10], ["Feb", 20]]
    query = {"sql": "select max(revenue) from sales"}
    assert client.post(url + "/query", json=query).json()["rows"] == [[20]]
    r = client.post(url + "/query", json=query, headers={"Accept": "application/vnd.apache.arrow.stream"})
    assert r.status_code == 200 and r.headers["content-type"] == "application/vnd.apache.arrow.stream"


def test_a_shown_view_reads_only_its_own_nodes_and_only_in_its_own_chat(board):
    client, agent, _, block, url = board
    run(client, "other")
    assert client.get(url + "/data/other").status_code == 403
    assert client.post(url + "/query", json={"sql": "select * from other"}).status_code == 400
    elsewhere = f"/api/agent/nochat/shown/{block['id']}"
    assert client.get(elsewhere + "/data/sales").status_code == 404
    assert client.post(elsewhere + "/query", json={"sql": "select * from sales"}).status_code == 404

    _, chat = ask(client, agent, {"title": "Sales", "sql": "select revenue from sales"})
    table = next(e for e in client.get(f"/api/agent/{chat}").json()["events"] if e.get("shown"))["shown"]
    assert client.post(f"/api/agent/{chat}/shown/{table['id']}/query", json={"sql": "select 1"}).status_code == 400
    assert client.get(f"/api/agent/{chat}/shown/{table['id']}/data/sales").status_code == 403


def test_a_shown_view_outlives_the_view_and_says_when_its_output_is_gone(board):
    client, agent, folder, _, url = board
    for f in folder.iterdir():
        f.unlink()
    folder.rmdir()
    agent.ws.reload()
    then = client.get(url).json()
    assert then["edited"] and then["view"]["bundle"]["ok"]
    r = client.get(url + "?current=true")
    assert r.status_code == 400 and r.json()["detail"] == "there is no view named board"

    source = client.get("/api/nodes/sales/source").json()
    client.put("/api/nodes/sales", json={"source": SALES.format(99), "kind": "sql", "base": source.get("hash")})
    run(client)
    client.put("/api/storage/retention", json={"default": None, "nodes": {"sales": {"keep_versions": 1}}})
    assert client.post("/api/storage/retention/apply", json={"node": "sales"}).json()["audit"]["expired_runs"] == 1
    then = client.get(url).json()
    assert then["gone"] == ["sales"] and then["view"] is None


@pytest.mark.parametrize(
    "args, why",
    [
        ({"view": "nope"}, "`board`"),
        ({"view": "board", "sql": "select 1"}, "leave out"),
        ({}, "takes `sql`"),
        ({"title": "", "sql": "select 1"}, "needs a `title`"),
    ],
)
def test_a_model_is_told_why_no_view_was_shown(board, args, why):
    ok, text, extra = make(board[1].ws, {"title": "x", **args})
    assert not ok and why in text and not extra


def test_a_choice_made_in_a_view_is_not_a_run_parameter(board):
    client, agent, folder, *_ = board
    asks = {"view": "board", "params": {"region": "South"}}
    ok, text, extra = make(agent.ws, asks)
    assert ok and json.loads(text)["not_applied"].startswith("region: ") and extra["shown"]["asked"] is None
    # With parameters declared it may be one misspelled, so it is refused.
    (folder.parent.parent / "exuvia.json").write_text(json.dumps({"params": {"as_of": {"type": "date", "default": "2024-01-01"}}}))
    agent.ws.reload()
    ok, text, extra = make(agent.ws, asks)
    assert not ok and "region" in text and not extra


def test_a_view_that_cannot_be_drawn_is_not_shown(board):
    _, agent, folder, _, _ = board
    (folder / "App.tsx").write_text("export default function (")
    agent.ws.reload()
    ok, text, _ = make(agent.ws, {"title": "x", "view": "board"})
    assert not ok and "does not compile" in text
    (folder / "App.tsx").write_text(BOARD.replace("sales", "later"))
    (folder / "view.json").write_text(json.dumps({"reads": ["later"]}))
    (folder.parent.parent / "nodes" / "later.sql").write_text("select 1 as v\n")
    agent.ws.reload()
    ok, text, _ = make(agent.ws, {"title": "x", "view": "board"})
    assert not ok and "run later first" in text
