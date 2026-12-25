"""The agent's tools run against the real workspace; no API key needed."""

import asyncio
import json

from exuvia.agent import Agent, _validate
from exuvia.workspace import Workspace

SRC = '''import exuvia


@exuvia.node()
def nums():
    """Three numbers."""
    import pandas as pd

    return pd.DataFrame({"n": [1, 2, 3]})
'''


def call(agent, name, args):
    async def go():
        agent.ws.bus.bind(asyncio.get_running_loop())
        return await agent._call(name, args)

    return asyncio.run(go())


def test_write_run_query_roundtrip(tmp_path):
    agent = Agent(Workspace(tmp_path))

    ok, text, extra = call(agent, "write_node", {"name": "nums", "kind": "python", "source": SRC})
    assert ok and extra["node"] == "nums"

    ok, text, _ = call(agent, "write_node", {"name": "total", "kind": "sql", "source": "select sum(n) as s from nums\n"})
    assert ok and json.loads(text)["deps"] == ["nums"]

    ok, text, _ = call(agent, "run_node", {"name": "total"})
    out = json.loads(text)
    assert ok and out["runs"] == {"nums": "success", "total": "success"}
    assert out["head"] == [{"s": 6}]

    ok, text, _ = call(agent, "query_data", {"sql": "select max(n) as m from nums"})
    assert ok and json.loads(text) == [{"m": 3}]
    ok, text, _ = call(agent, "query_data", {"sql": "select * from range(60)"})
    assert ok and text.endswith("(the first 50 rows: more follow. Aggregate, count or filter in SQL rather than reading them all)")

    ok, text, _ = call(agent, "list_nodes", {})
    names = {n["name"]: n for n in json.loads(text)}
    assert names["total"]["state"] == "fresh" and names["nums"]["kind"] == "python"
    assert "cascade" not in names["total"] and "run_params" not in names["total"]  # defaults left out


def test_wide_rows_are_cut_to_whole_rows_and_say_so(tmp_path):
    """run_node and query_data answer at most 12,000 characters: wide rows used
    to be cut mid-value, leaving JSON that does not parse and no word why."""
    agent = Agent(Workspace(tmp_path))
    wide = SRC.replace(
        'return pd.DataFrame({"n": [1, 2, 3]})',
        'return pd.DataFrame({f"column_{i}": ["some text value"] * 60 for i in range(80)})',
    )
    call(agent, "write_node", {"name": "wide", "kind": "python", "source": wide})
    ok, text, _ = call(agent, "run_node", {"name": "wide"})
    out = json.loads(text)
    assert ok and len(text) <= 12000 and out["rows"] == 60
    assert 0 < len(out["head"]) < 8 and out["head_note"].startswith(f"the first {len(out['head'])} of 8 rows")
    ok, text, _ = call(agent, "query_data", {"sql": "select * from wide"})
    rows, note = text.rsplit("\n", 1)
    assert ok and len(text) <= 12000 and note.startswith(f"(the first {len(json.loads(rows))} of 50+ rows: they are wide")


def _cut(text: str) -> tuple[object, str]:
    """A cut answer's JSON, which must parse, and the note after it."""
    body, note = text.rsplit("\n", 1)
    return json.loads(body), note


def test_fit_cuts_any_answer_to_whole_json_and_says_what_it_left_out():
    from exuvia.agent import _fit

    rows = [{"i": i, "text": "x" * 90} for i in range(500)]
    got, note = _cut(_fit(rows, 5000, "ask for less"))
    assert 0 < len(got) < 500 and got == rows[: len(got)]
    assert note == f"(cut to fit 5000 characters: `the answer` to its first {len(got)} of 500 items. For the rest, ask for less)"

    run = {"status": "running", "log_tail": "".join(f"line {i}\n" for i in range(5000)), "runs": {"a": "queued"}}
    text = _fit(run, 3000)
    got, note = _cut(text)
    assert len(text) <= 3000 and got["runs"] == {"a": "queued"} and got["log_tail"].endswith("line 4999\n")
    assert got["log_tail"].startswith("…") and "`log_tail` to its last" in note

    # One item too large itself: cut inside it, not to nothing.
    one = [{"name": "a", "description": "y" * 20000}]
    text = _fit(one, 2000)
    got, note = _cut(text)
    assert len(text) <= 2000 and got[0]["name"] == "a" and got[0]["description"].startswith("yyy")
    assert "`[0].description` to its first" in note
    assert _fit({"a": 1}, 10) == '{"a": 1}'


def test_every_tool_answer_is_whole_json_or_says_where_it_was_cut(tmp_path, monkeypatch):
    """A long JSON answer of any tool is cut to whole items within
    TOOL_ANSWER_MAX, with a word on how to read the rest; read_timeline
    shows the posts that fit and pages on from them."""
    from exuvia import agent as agent_mod

    agent = Agent(Workspace(tmp_path))
    agent.ws.store.add_posts([
        {"id": f"p{i}", "run_id": f"r{i}", "node": "n", "seq": 0, "trigger": "schedule", "created_at": 1000.0 - i,
         "body": "z" * 2000}
        for i in range(60)
    ])

    async def go(name, args):
        return await agent.call_tool(name, args)

    seen, args = [], {"limit": 60}
    while True:
        ok, text, _ = asyncio.run(go("read_timeline", args))
        got = json.loads(text)
        assert ok and len(text) <= agent_mod.TOOL_ANSWER_MAX and len(got["posts"]) < 60
        seen += [p["id"] for p in got["posts"]]
        if not got["more"]:
            break
        args = {"limit": 60, "before": got["next_before"]}
    assert seen == [f"p{i}" for i in range(60)]


def test_list_nodes_pages_through_a_project_too_long_for_one_answer(tmp_path):
    """#531: 36 nodes whose listing is longer than TOOL_ANSWER_MAX come back
    a page at a time, as JSON with a `next` to go on from, every name once,
    the unreferenced node sorting last included; `brief` lists them in one."""
    from exuvia import agent as agent_mod

    agent = Agent(Workspace(tmp_path))
    words = "x" * 1300

    def source(name, dep):
        return f'import exuvia\n\n\n@exuvia.node()\ndef {name}({dep}):\n    """{words}"""\n    return {dep or "None"}\n'

    names = [f"n{i:02}" for i in range(35)] + ["zz_alone"]
    for name in names:
        dep = "" if name in ("n00", "zz_alone") else "n00"
        assert call(agent, "write_node", {"name": name, "kind": "python", "source": source(name, dep)})[0]
    call(agent, "set_stage", {"name": "all", "nodes": names[:10]})

    def go(args):
        ok, text, _ = asyncio.run(agent.call_tool("list_nodes", args))
        assert ok and len(text) <= agent_mod.TOOL_ANSWER_MAX
        return json.loads(text)  # whole JSON, no note after it

    seen, args = [], {}
    while True:
        page = go(args)
        assert page["total"] == 36 and page["nodes"]
        assert all(n["description"] == words for n in page["nodes"])
        seen += [n["name"] for n in page["nodes"]]
        if page["next"] is None:
            break
        assert page["next"] == seen[-1]
        args = {"after": page["next"]}
    assert len(seen) > len(page["nodes"]) and seen == names  # more than one page, each name once, in order

    brief = go({"brief": True})  # all of them fit: the plain array
    assert [n["name"] for n in brief] == names
    assert brief[1] == {"name": "n01", "kind": "python", "stage": "all", "deps": ["n00"]}
    assert brief[-1] == {"name": "zz_alone", "kind": "python"}

    page = go({"brief": True, "limit": 5, "after": "n31"})
    assert [n["name"] for n in page["nodes"]] == ["n32", "n33", "n34", "zz_alone"] and page["next"] is None
    page = go({"brief": True, "limit": 2})
    assert [n["name"] for n in page["nodes"]] == ["n00", "n01"] and page["next"] == "n01"
    assert go({"after": "zz_alone"}) == {"nodes": [], "total": 36, "next": None}
    ok, text, _ = asyncio.run(agent.call_tool("list_nodes", {"limit": 0}))
    assert not ok and "limit" in text


def test_failures_come_back_to_the_model(tmp_path):
    agent = Agent(Workspace(tmp_path))
    bad = SRC.replace('return pd.DataFrame({"n": [1, 2, 3]})', "return undefined_name")
    call(agent, "write_node", {"name": "nums", "kind": "python", "source": bad})
    ok, text, _ = call(agent, "run_node", {"name": "nums"})
    out = json.loads(text)
    assert not ok and "NameError" in out["error"] and "undefined_name" in out["log_tail"]

    ok, text, _ = call(agent, "write_node", {"name": "broken", "kind": "python", "source": "def x(:\n"})
    assert not ok and "SyntaxError" in text

    ok, text, _ = call(agent, "query_data", {"sql": "select * from nope"})
    assert not ok and "nope" in text


def test_input_validation():
    assert _validate("run_node", {"name": "x"}) is None
    assert "missing" in _validate("run_node", {})
    assert "one of" in _validate("write_node", {"name": "a", "kind": "rust", "source": "x"})
    assert "unexpected" in _validate("read_node", {"name": "a", "extra": 1})
    assert "unknown tool" in _validate("rm_rf", {})
    # What the schemas allow, the validator allows: an edit that deletes text,
    # the empty name rename_project documents, a backfill over numbers.
    assert _validate("edit_node", {"name": "a", "old_string": "x", "new_string": ""}) is None
    assert _validate("rename_project", {"name": ""}) is None
    assert "missing" in _validate("read_node", {"name": ""})
    assert _validate("backfill", {"param": "k", "values": [1, 2.5, "x"]}) is None
    assert "list of strings" in _validate("backfill", {"param": "k", "targets": [1]})
    assert "must be one of" in _validate("write_view", {"name": "v", "actions": ["copyLink", "delete"]})


def test_report_issue_drafts_but_sends_nothing(tmp_path):
    from urllib.parse import parse_qs, urlsplit

    agent = Agent(Workspace(tmp_path))
    ok, text, _ = call(agent, "report_issue", {"title": "write_node  fails\non  valid input", "details": "Steps: ...\n\nError: KeyError 'x'"})
    out = json.loads(text)
    assert ok and out["title"] == "write_node fails on valid input"
    assert out["labels"] == ["bug"] and "Error: KeyError 'x'" in out["body"]
    assert "exuvia:" in out["body"] and "Python:" in out["body"]  # environment is added
    assert "NOTHING HAS BEEN SENT" in out["next"] and "gh issue create --repo rlancer/exuvia" in out["next"]

    url = urlsplit(out["url"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://github.com/rlancer/exuvia/issues/new"
    query = parse_qs(url.query)
    assert query["title"] == [out["title"]] and query["body"] == [out["body"]] and query["labels"] == ["bug"]

    ok, text, _ = call(agent, "report_issue", {"title": "a chart helper", "details": "d", "kind": "idea"})
    assert json.loads(text)["labels"] == ["enhancement"]
    ok, text, _ = call(agent, "report_issue", {"title": "t", "details": "d", "kind": "feedback"})
    assert json.loads(text)["labels"] == [] and "labels=" not in json.loads(text)["url"]


def test_report_issue_link_stays_within_what_github_accepts(tmp_path):
    agent = Agent(Workspace(tmp_path))
    ok, text, _ = call(agent, "report_issue", {"title": "huge traceback", "details": "line é\n" * 5000})
    out = json.loads(text)
    assert ok and len(out["url"]) <= 7000 and "Shortened" in out["url"].replace("%20", " ")
    assert out["body"].count("line é") == 5000  # the draft itself is whole
    assert "prefer `gh`" in out["next"]


def test_report_issue_validates_its_input(tmp_path):
    agent = Agent(Workspace(tmp_path))
    assert not asyncio.run(agent.call_tool("report_issue", {"title": "x"}))[0]
    ok, text, _ = asyncio.run(agent.call_tool("report_issue", {"title": "x", "details": "y", "kind": "rant"}))
    assert not ok and "must be one of" in text


def test_the_guide_tells_the_agent_where_to_report(tmp_path):
    text = Agent(Workspace(tmp_path)).instructions()
    assert "report_issue" in text and "github.com/rlancer/exuvia" in text


def test_the_guide_names_what_nodes_and_views_can_do(tmp_path):
    """An agent learns a capability only from the guide or a tool's description:
    each of these was added to exuvia and has to be discoverable there."""
    text = Agent(Workspace(tmp_path)).instructions()
    for said in (
        "exuvia.email(", "exuvia.chart(", "exuvia.image(", "picture=True", "[test]", "`emails`",  # email
        "exuvia.post(", "by_hand",  # timeline
        "-- attach:", "push_many", "LazyFrame", "exports Arrow", "llm.complete(",  # nodes
        "/export?format=parquet", "truncated", "409",  # over HTTP
        "useSession()", "useDoc(", "<Link to=", "interact_view", "screenshot_view", "read_view_log",  # views
    ):
        assert said in text, said


def test_the_guide_says_what_rows_makes_of_large_numbers(tmp_path):
    """rows() in a view (ui/src/views/sdk.ts) keeps a 64-bit integer or a
    DECIMAL a number only where a double holds it exactly; the guide said all
    64-bit integers became numbers."""
    text = Agent(Workspace(tmp_path)).instructions()
    assert "64-bit integers become numbers" not in text
    assert "a 64-bit integer becomes a number within ±2^53 and a string of digits beyond it" in text
    assert "a DECIMAL a number when that keeps its digits at its scale, else a string of digits" in text
    assert "model=" in text  # llm.complete picks a model in the call (#455)


def test_list_packages_can_list_the_whole_environment(tmp_path):
    agent = Agent(Workspace(tmp_path))
    ok, text, _ = call(agent, "list_packages", {})
    assert ok and "environment" not in json.loads(text)

    ok, text, _ = call(agent, "list_packages", {"environment": True})
    env = json.loads(text)["environment"]
    assert ok and env["pandas"] and env["exuvia"] and "duckdb" in env
    assert "INVALID_INPUT" in asyncio.run(agent.call_tool("list_packages", {"environment": "yes"}))[1]


def test_invalid_input_names_the_fields_the_tool_takes():
    """A caller that guessed a tool's input (#281) learns the right fields from the error."""
    assert _validate("run_node", {"node": "hello"}) == (
        "missing or invalid `name`. `run_node` takes: `name` (string, required), `params` (object), "
        "`full_refresh` (boolean), `wait_seconds` (integer)"
    )
    assert _validate("write_node", {"name": "a", "source": "x"}).endswith(
        '`kind` ("python" or "sql", required), `source` (string, required)'
    )
    assert _validate("list_files", {"node": "x"}) == "unexpected field(s): node. `list_files` takes no fields: send {}"
    assert _validate("list_nodes", {"node": "x"}) == (
        "unexpected field(s): node. `list_nodes` takes: `brief` (boolean), `after` (string), `limit` (integer)"
    )
    assert _validate("run_node", {"name": "hello"}) is None


def test_runs_can_be_listed_and_read(tmp_path):
    agent = Agent(Workspace(tmp_path))
    bad = SRC.replace('return pd.DataFrame({"n": [1, 2, 3]})', 'print("about to fail")\n    return undefined_name')
    call(agent, "write_node", {"name": "nums", "kind": "python", "source": bad})
    ok, text, _ = call(agent, "run_node", {"name": "nums"})
    failed_id = json.loads(text)["run_id"]
    call(agent, "write_node", {"name": "nums", "kind": "python", "source": SRC})
    call(agent, "run_node", {"name": "nums"})

    ok, text, extra = call(agent, "list_runs", {"name": "nums"})
    runs = json.loads(text)
    assert ok and extra == {"node": "nums"}
    assert [r["status"] for r in runs] == ["success", "failed"] and runs[1]["id"] == failed_id
    assert runs[0]["finished"].endswith("Z") and "log" not in runs[0]
    ok, text, _ = call(agent, "list_runs", {"limit": 1})
    assert ok and len(json.loads(text)) == 1
    ok, text, _ = call(agent, "list_runs", {"name": "nope"})
    assert not ok and "no node" in text

    ok, text, extra = call(agent, "read_run", {"run_id": failed_id})
    run = json.loads(text)
    assert ok and extra == {"node": "nums"} and run["status"] == "failed" and "NameError" in run["error"]
    assert "about to fail" in run["log_tail"]
    # The code has changed since: the run's own code comes back with it.
    assert run["code_current"] is False and "undefined_name" in run["source"]

    ok, text, _ = call(agent, "read_run", {"run_id": runs[0]["id"]})
    assert ok and json.loads(text)["code_current"] is True and "source" not in json.loads(text)
    ok, text, _ = call(agent, "read_run", {"run_id": "nope"})
    assert not ok and "no run" in text
    assert "INVALID_INPUT" in asyncio.run(agent.call_tool("list_runs", {"limit": 0}))[1]


def test_delete_param(tmp_path):
    agent = Agent(Workspace(tmp_path))
    ok, _, _ = call(agent, "define_param", {"name": "as_of", "type": "date", "default": "today"})
    assert ok and "as_of" in agent.ws.project.params
    reader = SRC.replace("@exuvia.node()", '@exuvia.node(params=["as_of"])')
    call(agent, "write_node", {"name": "nums", "kind": "python", "source": reader})

    ok, text, _ = call(agent, "delete_param", {"name": "as_of"})
    assert ok and json.loads(text) == {"deleted": "as_of", "still_declared_by": ["nums"]}
    assert "as_of" not in agent.ws.project.params
    ok, text, _ = call(agent, "delete_param", {"name": "as_of"})
    assert not ok and "no parameter" in text


def test_rename_project(tmp_path):
    agent = Agent(Workspace(tmp_path / "wf"))
    ok, text, _ = call(agent, "rename_project", {"name": "  Put selling  "})
    assert ok and json.loads(text) == {"id": "wf", "name": "Put selling", "was": "wf"}
    assert agent.ws.snapshot()["name"] == "Put selling" and agent.ws.snapshot()["id"] == "wf"
    ok, text, _ = call(agent, "rename_project", {"name": "two\nlines"})
    assert not ok and "one line" in text and agent.ws.project.name == "Put selling"
    ok, text, _ = call(agent, "rename_project", {"name": ""})
    assert ok and json.loads(text)["name"] == "wf" and "name" not in agent.ws.project.config


def test_describe_project(tmp_path):
    agent = Agent(Workspace(tmp_path / "wf"))
    ok, text, _ = call(agent, "describe_project", {"description": " Limits\n for the desk. ", "tags": ["#Risk", "daily", "risk"]})
    assert ok and json.loads(text) == {"description": "Limits for the desk.", "tags": ["risk", "daily"]}
    assert "## What this project is about\nLimits for the desk.\nTags: risk, daily" in agent.instructions()
    ok, text, _ = call(agent, "describe_project", {"tags": []})  # only what is given changes
    assert ok and json.loads(text) == {"description": "Limits for the desk.", "tags": []}
    ok, text, _ = call(agent, "describe_project", {"tags": ["x" * 31]})
    assert not ok and "at most 30" in text
    ok, text, _ = call(agent, "describe_project", {})
    assert not ok and "`description`, `tags`" in text


def test_viewers_get_the_new_read_tools():
    from exuvia.agent import READ_TOOLS

    assert {"list_runs", "read_run", "list_packages", "docs", "version"} <= READ_TOOLS
    assert "delete_param" not in READ_TOOLS and "rename_project" not in READ_TOOLS and "describe_project" not in READ_TOOLS


def test_every_tool_is_one_entry_with_a_handler_and_a_read_only_flag():
    """TOOL_SPECS is the one list of tools: TOOLS, READ_TOOLS, VIEW_TOOLS and
    the dispatch derive from it, so a tool cannot be listed without a
    handler, or be forgotten as read-only (which made it editor-only)."""
    import inspect

    from exuvia.agent import READ_TOOLS, TOOL_SPECS, TOOLS, VIEW_TOOLS

    names = [t["name"] for t in TOOL_SPECS]
    assert len(names) == len(set(names))
    for t in TOOL_SPECS:
        assert isinstance(t.get("read_only"), bool), t["name"]
        handler = getattr(Agent, t.get("handler", ""), None)
        assert callable(handler), t["name"]
        assert list(inspect.signature(handler).parameters)[:4] == ["self", "name", "args", "origin"], t["name"]
    assert [t["name"] for t in TOOLS] == names and all(set(t) == {"name", "description", "input_schema"} for t in TOOLS)
    assert READ_TOOLS == {t["name"] for t in TOOL_SPECS if t["read_only"]}
    assert VIEW_TOOLS <= set(names) and "read_view" in VIEW_TOOLS


def test_the_claude_loop_caches_the_conversation_as_well_as_the_guide():
    """Each turn of the tool loop resends every earlier tool result: the
    request marks the conversation for the cache, not only the system prompt."""
    from types import SimpleNamespace

    from exuvia.llm import AnthropicProvider

    seen = {}

    class Stream:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *_):
            return False

        def __aiter__(self):
            return self

        async def __anext__(self):
            raise StopAsyncIteration

        async def get_final_message(self):
            return SimpleNamespace(content=[], stop_reason="end_turn")

    def stream(**kw):
        seen.update(kw)
        return Stream()

    provider = object.__new__(AnthropicProvider)
    provider.model, provider.effort = "m", "high"
    provider.client = SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(stream=stream)))

    async def go():
        return [ev async for ev in provider.turn("guide", [], [{"role": "user", "content": "hi"}])]

    asyncio.run(go())
    assert seen["cache_control"] == {"type": "ephemeral"}
    assert seen["system"][0]["cache_control"] == {"type": "ephemeral"}
