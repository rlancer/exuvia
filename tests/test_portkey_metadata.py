"""Every call through Portkey says who asked (#478): ``x-portkey-metadata``
with ``_user`` from the sign-in of the request that started it, the project,
and the hub's own tags. No Portkey account needed: the gateway is a local
fake that keeps the headers of every request it is sent."""

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest
from fastapi.testclient import TestClient

from exuvia import auth, llm
from exuvia.agent import _compact
from exuvia.llm import resolve_provider
from exuvia.server import create_app

PORTKEY_ENV = ("EXUVIA_PROVIDER", "EXUVIA_MODEL", "EXUVIA_BASE_URL", "ANTHROPIC_API_KEY", "ANTHROPIC_AUTH_TOKEN",
               "OPENROUTER_API_KEY", "OPEN_ROUTER_KEY", "OPENAI_API_KEY", "PORTKEY_API_KEY", "PORTKEY_BASE_URL",
               "PORTKEY_USER_ID", "PORTKEY_SERVICE_USER", "PORTKEY_METADATA", *llm.PORTKEY_HEADERS)
ALICE = auth.Identity("alice", "alice@example.com", "headers", uid="a1a1a1a1a1a1")


@pytest.fixture
def portkey(monkeypatch):
    for k in PORTKEY_ENV:
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("EXUVIA_PROVIDER", "portkey")
    monkeypatch.setenv("PORTKEY_API_KEY", "pk-test")
    monkeypatch.setenv("EXUVIA_MODEL", "@openai-prod/gpt-5")
    return monkeypatch


def sent(project=None):
    return llm.call_headers("portkey", project)


def test_the_person_signed_in_is_the_user(portkey):
    with auth.signed_in(ALICE):
        meta = json.loads(sent("wf")[llm.PORTKEY_METADATA_HEADER])
    assert meta == {"project": "wf", "_user": "a1a1a1a1a1a1", "user_id_type": "uid"}

    portkey.setenv("PORTKEY_USER_ID", "email")
    with auth.signed_in(ALICE):
        assert llm.portkey_metadata() == {"_user": "alice@example.com", "user_id_type": "email"}
    portkey.setenv("PORTKEY_USER_ID", "name")
    with auth.signed_in(ALICE):
        assert llm.portkey_metadata() == {"_user": "alice", "user_id_type": "name"}

    # No id of the kind asked for yet: the sign-in name, saying so.
    portkey.setenv("PORTKEY_USER_ID", "uid")
    with auth.signed_in(auth.Identity(None, "bob@example.com", "headers")):
        assert llm.portkey_metadata() == {"_user": "bob@example.com", "user_id_type": "name"}
    portkey.setenv("PORTKEY_USER_ID", "email")
    with auth.signed_in(auth.Identity("carol", None, "headers", uid="c3c3c3c3c3c3")):
        assert llm.portkey_metadata() == {"_user": "carol", "user_id_type": "name"}


def test_nobody_signed_in_is_the_service_user_or_no_user(portkey):
    assert sent() == {}  # no tags, no user: no header at all
    assert llm.portkey_metadata("wf") == {"project": "wf"}
    link_only = auth.Identity(None, None, "link", link="wf")  # a share link opens it, nobody signed in
    with auth.signed_in(link_only):
        assert llm.portkey_metadata() == {}
    portkey.setenv("PORTKEY_SERVICE_USER", "exuvia-scheduler")
    assert llm.portkey_metadata() == {"_user": "exuvia-scheduler", "user_id_type": "service"}
    with auth.signed_in(link_only):
        assert llm.portkey_metadata()["_user"] == "exuvia-scheduler"
    with auth.signed_in(ALICE):  # a person, when there is one, not the service
        assert llm.portkey_metadata()["_user"] == "a1a1a1a1a1a1"


def test_the_hubs_tags_go_with_every_call(portkey):
    portkey.setenv("PORTKEY_METADATA", '{"app": "exuvia", "environment": "prod"}')
    with auth.signed_in(ALICE):
        assert llm.portkey_metadata("wf") == {
            "app": "exuvia", "environment": "prod", "project": "wf", "_user": "a1a1a1a1a1a1", "user_id_type": "uid",
        }
    # Portkey keeps 128 characters of a value: a longer one is cut, not refused.
    with auth.signed_in(auth.Identity("x" * 200, None, "headers")):
        assert llm.portkey_metadata()["_user"] == "x" * 128


@pytest.mark.parametrize(("name", "value", "error"), [
    ("PORTKEY_METADATA", "app=exuvia", "not JSON"),
    ("PORTKEY_METADATA", '["exuvia"]', "JSON object"),
    ("PORTKEY_METADATA", '{"env": 3}', "'env' must be a string"),
    ("PORTKEY_METADATA", '{"env": "' + "p" * 129 + '"}', "at most 128"),
    ("PORTKEY_METADATA", '{"_user": "ops"}', "PORTKEY_SERVICE_USER"),
    ("PORTKEY_METADATA", '{"project": "x"}', "set by exuvia"),
    ("PORTKEY_USER_ID", "phone", "uid | email | name"),
])
def test_a_mistake_in_the_settings_shows_when_the_server_starts(portkey, name, value, error):
    portkey.setenv(name, value)
    with pytest.raises(ValueError, match=error):
        resolve_provider()


def test_other_providers_send_no_metadata(portkey):
    portkey.setenv("PORTKEY_SERVICE_USER", "exuvia-scheduler")
    with auth.signed_in(ALICE):
        assert llm.call_headers("openrouter", "wf") == {}
        assert llm.call_headers("openai") == {}


def test_complete_says_who_asked(portkey, monkeypatch):
    import openai

    clients = []

    class FakeClient:
        def __init__(self, **kwargs):
            clients.append(kwargs)
            self.chat = type("C", (), {"completions": type("X", (), {"create": staticmethod(self.create)})})

        @staticmethod
        def create(**kwargs):
            from types import SimpleNamespace as NS
            return NS(choices=[NS(message=NS(content="ok"), finish_reason="stop")])

    monkeypatch.setattr(openai, "OpenAI", FakeClient)
    with auth.signed_in(ALICE):
        assert llm.complete("Which rows?") == "ok"
    meta = json.loads(clients[-1]["default_headers"][llm.PORTKEY_METADATA_HEADER])
    assert meta == {"_user": "a1a1a1a1a1a1", "user_id_type": "uid"}
    assert clients[-1]["default_headers"]["x-portkey-api-key"] == "pk-test"


def test_the_summary_call_says_who_asked(portkey):
    provider = resolve_provider()
    provider.project = "wf"
    asked = []

    async def create(**kw):
        from types import SimpleNamespace as NS
        asked.append(kw)
        return NS(choices=[NS(message=NS(content="SUMMARY"), finish_reason="stop")])

    provider.client = type("C", (), {"chat": type("X", (), {"completions": type("Y", (), {"create": staticmethod(create)})})})
    history = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "ok"}, {"role": "user", "content": "now"}]
    with auth.signed_in(ALICE):
        assert asyncio.run(_compact(provider, history, "now", begun=False)) is True
    assert "SUMMARY" in history[0]["content"] and history[-1]["content"] == "now"
    meta = json.loads(asked[0]["extra_headers"][llm.PORTKEY_METADATA_HEADER])
    assert meta == {"project": "wf", "_user": "a1a1a1a1a1a1", "user_id_type": "uid"}


# -- two people at once, through the server, to a gateway that keeps every request ------
class Gateway:
    """An OpenAI-compatible gateway on localhost. Each conversation's first
    call is answered with a tool call, the follow-up after the tool result
    with text. First calls are held until ``together`` of them have come in,
    so the turns are running at the same time."""

    def __init__(self, together: int):
        self.requests: list[tuple[dict, dict]] = []  # (headers, body)
        self.lock = threading.Lock()
        self.firsts = threading.Semaphore(0)
        self.together = together
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                with gateway.lock:
                    gateway.requests.append(({k.lower(): v for k, v in self.headers.items()}, body))
                first = not any(m["role"] == "tool" for m in body["messages"])
                if first:
                    gateway.firsts.release()
                    deadline = time.monotonic() + 30
                    while time.monotonic() < deadline:  # wait until every turn has made its first call
                        with gateway.lock:
                            started = sum(1 for _, b in gateway.requests if not any(m["role"] == "tool" for m in b["messages"]))
                        if started >= gateway.together:
                            break
                        time.sleep(0.02)
                    delta = {"role": "assistant", "tool_calls": [
                        {"index": 0, "id": "call_1", "type": "function", "function": {"name": "list_nodes", "arguments": "{}"}},
                    ]}
                    finish = "tool_calls"
                else:
                    delta, finish = {"role": "assistant", "content": "Done."}, "stop"
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for chunk in (
                    {"choices": [{"index": 0, "delta": delta, "finish_reason": None}]},
                    {"choices": [{"index": 0, "delta": {}, "finish_reason": finish}]},
                ):
                    payload = {"id": "c", "object": "chat.completion.chunk", "created": 0, "model": "m", **chunk}
                    self.wfile.write(f"data: {json.dumps(payload)}\n\n".encode())
                self.wfile.write(b"data: [DONE]\n\n")
                self.wfile.flush()

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}/v1"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


def test_two_people_at_once_are_each_the_user_of_every_call_of_their_turn(portkey, tmp_path):
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_AUTH_USER_HEADER",
                 "EXUVIA_AUTH_EMAIL_HEADER", "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_DB"):
        portkey.delenv(name, raising=False)
    portkey.setenv("EXUVIA_AUTH", "headers")
    portkey.setenv("PORTKEY_METADATA", '{"app": "exuvia", "environment": "test"}')
    gateway = Gateway(together=2)
    portkey.setenv("PORTKEY_BASE_URL", gateway.url)
    people = {
        "alice": {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"},
        "bob": {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"},
    }
    try:
        with TestClient(create_app(tmp_path / "proj")) as client:
            uids = {who: client.get("/api/me", headers=h).json()["user"]["uid"] for who, h in people.items()}
            assert len(set(uids.values())) == 2
            answers: dict[str, str] = {}

            def ask(who):
                r = client.post("/api/agent", json={"message": f"question from {who}"}, headers=people[who])
                answers[who] = r.text

            threads = [threading.Thread(target=ask, args=(who,)) for who in people]
            for t in threads:
                t.start()
            for t in threads:
                t.join(60)
            for who in people:
                assert "Done." in answers[who] and '"tool_result"' in answers[who], answers[who]
    finally:
        gateway.close()

    # Each turn: its first call, and the follow-up after the tool result.
    assert len(gateway.requests) == 4
    seen = []
    for headers, body in gateway.requests:
        who = next(w for w in people if any(m.get("content") == f"question from {w}" for m in body["messages"]))
        followup = any(m["role"] == "tool" for m in body["messages"])
        meta = json.loads(headers[llm.PORTKEY_METADATA_HEADER])
        assert meta == {"app": "exuvia", "environment": "test", "project": "proj",
                        "_user": uids[who], "user_id_type": "uid"}, (who, followup, meta)
        assert headers["x-portkey-api-key"] == "pk-test"
        seen.append((who, followup))
    assert sorted(seen) == [("alice", False), ("alice", True), ("bob", False), ("bob", True)]
