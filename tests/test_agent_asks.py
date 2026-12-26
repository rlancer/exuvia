"""What the built-in agent asks in its chat, and what becomes of the answer (exuvia/asked.py)."""

import json

import pytest
from fastapi.testclient import TestClient

from exuvia.llm import ToolCall, Turn
from exuvia.server import create_app


class Scripted:
    """Makes the calls it is given, a round each, then says a word; keeps what it was told."""

    label = "scripted"
    project = None

    def __init__(self):
        self.rounds, self.heard, self.results = [], [], []

    def add_user(self, history, text):
        self.heard.append(text)
        history.append({"role": "user", "content": text})

    def add_tool_results(self, history, results):
        self.results += [r[1] for r in results]
        history += [{"role": "tool", "tool_call_id": r[0], "content": r[1]} for r in results]

    async def turn(self, system, tools, history):
        self.offered = {t["name"] for t in tools}
        if self.rounds:
            name, args = self.rounds.pop(0)
            if name == "fail":
                yield {"type": "error", "error": "no answer"}
                yield {"type": "turn_end", "turn": Turn(status="fatal", calls=[])}
                return
            history.append({"role": "assistant", "content": None})
            yield {"type": "turn_end", "turn": Turn(status="tools", calls=[ToolCall(f"c{len(history)}", name, args)])}
            return
        yield {"type": "text", "text": "Done."}
        yield {"type": "turn_end", "turn": Turn(status="end", calls=[])}


class Chat:
    def __init__(self, client, app):
        self.client, self.app, self.id = client, app, None
        self.model = app.state._ctx.agent.provider = Scripted()
        self.ws, self.agent = app.state._ctx.ws, app.state._ctx.agent

    def send(self, message, *rounds):
        self.model.rounds = list(rounds)
        r = self.client.post("/api/agent", json={"message": message, "session_id": self.id})
        assert r.status_code == 200, r.text
        self.id = json.loads(r.text.split("data: ")[1])["session_id"]
        return self.model.heard[-1].removeprefix(message)

    def events(self):
        return self.client.get(f"/api/agent/{self.id}").json()["events"]

    def cards(self):
        return [e["asked"] for e in self.events() if e.get("asked")]

    def state(self, card=-1):
        r = self.client.get(f"/api/agent/{self.id}/asked")
        assert r.status_code == 200, r.text
        return r.json()[self.cards()[card]["id"]]


@pytest.fixture
def chat(tmp_path):
    app = create_app(tmp_path)
    with TestClient(app) as client:
        client.put("/api/env/LIMIT", json={"value": "5", "secret": False})
        yield Chat(client, app)


def limit(value="10", reason="more rows"):
    return "request_env", {"name": "LIMIT", "value": value, "reason": reason}


def test_a_change_is_approved_from_the_chat_and_the_model_is_told_once(chat):
    chat.send("raise it", limit())
    [card] = chat.cards()
    assert {k: card[k] for k in ("kind", "name", "value", "current", "reason")} == {
        "kind": "env", "name": "LIMIT", "value": "10", "current": "5", "reason": "more rows",
    }
    assert chat.state() == {"status": "waiting", "current": "5"}
    assert "card in this chat" in chat.model.results[-1]
    assert chat.send("yes, do it") == ""  # writing it approves nothing
    assert chat.ws.env_vars()[0]["value"] == "5" and chat.state()["status"] == "waiting"

    assert chat.client.post("/api/env/changes/LIMIT", json={"value": "10"}).status_code == 200
    assert chat.state()["status"] == "approved" and chat.state()["at"]
    told = chat.send("go on")
    assert 'approved changing LIMIT: it is now "10"' in told and told.strip().startswith("<ui_context>")
    assert chat.send("and?") == ""
    # What was answered stays said, whatever the variable is later, over a restart too.
    chat.client.put("/api/env/LIMIT", json={"value": "7", "secret": False})
    chat.agent.sessions.clear()
    chat.agent.transcripts.clear()
    assert chat.state()["status"] == "approved"


def test_declining_is_told_too_and_again_when_the_turn_failed(chat):
    chat.send("raise it", limit())
    chat.client.delete("/api/env/changes/LIMIT")
    assert chat.state()["status"] == "declined"
    assert "declined changing LIMIT" in chat.send("hm", ("fail", {}))
    assert "declined changing LIMIT" in chat.send("hm")
    assert chat.send("hm") == ""


def test_a_request_asked_again_or_lost_no_longer_waits(chat):
    chat.send("raise it", limit())
    chat.send("same", limit())  # the same proposal: the same request
    assert chat.cards()[0]["at"] == chat.cards()[1]["at"]
    chat.send("more", limit("20"))
    assert [chat.state(i)["status"] for i in range(3)] == ["replaced", "replaced", "waiting"]
    chat.ws._env_changes.clear()  # as a restart does
    assert chat.state()["status"] == "gone"
    chat.client.put("/api/env/LIMIT", json={"value": "20", "secret": False})  # set by hand meanwhile
    assert chat.state()["status"] == "set"


def test_a_secret_is_entered_on_its_card_and_never_reaches_the_chat(chat):
    chat.send("rates", ("request_secret", {"name": "FRED_API_KEY", "reason": "the rates node"}))
    assert chat.state() == {"status": "waiting"}
    chat.client.put("/api/env/FRED_API_KEY", json={"value": "fred-secret-1", "secret": True})
    assert chat.state()["status"] == "set"
    told = chat.send("go on")
    assert "set the secret FRED_API_KEY" in told
    assert "fred-secret-1" not in json.dumps([chat.events(), chat.agent.sessions[chat.id], chat.model.heard, chat.state()])

    chat.send("mail", ("request_secret", {"name": "MAIL_KEY", "reason": "x"}))
    chat.client.delete("/api/env/requests/MAIL_KEY")
    assert chat.state()["status"] == "declined" and "will not set MAIL_KEY" in chat.send("go on")


def test_packages_are_approved_or_dismissed_from_the_chat(chat, monkeypatch):
    monkeypatch.setattr(chat.ws.packages, "add", lambda specs: {"added": specs})
    chat.send("plot", ("request_packages", {"packages": ["polars"], "reason": "faster"}))
    [card] = chat.cards()
    assert card["packages"] == ["polars"] and chat.state() == {"status": "waiting"}
    assert chat.client.post(f"/api/packages/requests/{card['request']}/approve").json() == {"added": ["polars"]}
    assert chat.state()["status"] == "approved" and "approved installing polars" in chat.send("go on")
    chat.send("plot", ("request_packages", {"packages": ["six"], "reason": "x"}))
    chat.client.delete(f"/api/packages/requests/{chat.cards()[-1]['request']}")
    assert chat.state()["status"] == "declined"


def test_an_answer_after_the_chat_was_deleted_does_not_bring_it_back(chat):
    chat.send("raise it", limit())
    chat.client.delete(f"/api/agent/{chat.id}")
    assert chat.client.post("/api/env/changes/LIMIT", json={"value": "10"}).status_code == 200
    assert chat.events() == [] and chat.client.get("/api/agent").json()["sessions"] == []


def test_a_choice_ends_the_turn_and_the_answer_is_the_next_message(chat):
    options = ["By month", "By week", " By month "]
    chat.send("chart sales", ("ask", {"question": "Which period?", "options": options}), ("list_nodes", {}))
    assert "ask" in chat.model.offered
    assert len(chat.model.rounds) == 1  # the next round was not run: the turn ended with the question
    [card] = chat.cards()
    assert (card["kind"], card["question"], card["options"]) == ("choice", "Which period?", ["By month", "By week"])
    assert chat.agent.sessions[chat.id][-1] == {"role": "assistant", "content": "Which period?"}
    assert chat.client.get(f"/api/agent/{chat.id}/asked").json() == {}
    assert chat.send("By week") == ""


@pytest.mark.parametrize("args", [
    {"question": "Which?", "options": ["One"]},
    {"question": "Which?", "options": [str(i) for i in range(9)]},
    {"question": "Which?", "options": ["a", "b" * 200]},
    {"question": "", "options": ["a", "b"]},
    {"options": ["a", "b"]},
])
def test_a_choice_that_cannot_be_asked_goes_back_to_the_model(chat, args):
    chat.send("go", ("ask", args))
    assert "INVALID_INPUT" in chat.model.results[-1] and chat.cards() == []
    assert chat.events()[-1]["type"] == "text"  # and the turn went on


def test_an_outside_client_is_not_told_of_a_chat(chat):
    r = chat.client.post("/api/tools/request_env", json={"name": "LIMIT", "value": "10", "reason": "x"}).json()
    assert "Settings page" in json.dumps(r) and "asked" not in r and "card" not in json.dumps(r)
    assert chat.client.post("/api/tools/ask", json={"question": "a?", "options": ["b", "c"]}).json().get("ok") is not True
