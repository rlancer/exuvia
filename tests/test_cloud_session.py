"""The cloud session example runs its real graph against a local stand-in for the API that starts sessions."""

import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import runpy
import shutil
import threading

import pytest

from exuvia.workspace import Workspace
from test_push import push

EXAMPLE = Path(__file__).resolve().parents[1] / "examples" / "cloud_session"
LINK = "https://claude.ai/code/session_test"


@pytest.fixture
def api():
    """Answers as ``status`` and ``body`` say (status 0: not until the test ends), and keeps what it was sent."""

    class Api(BaseHTTPRequestHandler):
        def do_POST(self):
            sent = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            server.sent.append(({k.lower(): v for k, v in self.headers.items()}, sent))
            if server.status == 0:
                server.over.wait(30)
                return
            body = json.dumps(server.body).encode()
            self.send_response(server.status)
            self.send_header("Retry-After", "90")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Api)
    server.sent, server.status, server.over = [], 200, threading.Event()
    server.body = {"type": "routine_fire", "claude_code_session_id": "session_test", "claude_code_session_url": LINK}
    server.url = f"http://127.0.0.1:{server.server_port}/fire"
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.over.set()
    server.shutdown()
    server.server_close()
    thread.join(5)


def lib():
    return runpy.run_path(str(EXAMPLE / "lib" / "cloud.py"))


def test_a_brief_starts_one_session_and_only_its_own_answer_is_accepted(tmp_path, api):
    root = shutil.copytree(EXAMPLE, tmp_path / "project", ignore=shutil.ignore_patterns(".exuvia"))
    ws = Workspace(root)
    ws.set_env_var("ROUTINE_FIRE_URL", api.url, False)
    ws.set_env_var("ROUTINE_FIRE_TOKEN", "fire-token", True)

    def give(node, value):
        push(ws, node, json.dumps(value), fmt="json", tmp=tmp_path)

    def last(node):
        return ws.store.run(ws.store.last_run(node)["id"])

    give("brief", {"task": "Café?"})
    assert ws.preview("session")["value"]["session_url"] == LINK
    assert last("decision")["status"] == "failed" and "answer has not been pushed yet" in last("decision")["error"]
    headers, sent = api.sent[0]
    assert headers["authorization"] == "Bearer fire-token" and headers["anthropic-version"]
    payload = json.loads(sent["text"])
    assert payload["brief"] == {"task": "Café?"}

    answer = {"brief_hash": payload["brief_hash"], "recommendation": "calls", "first_step": "list", "stop_condition": "a week"}
    give("answer", answer)
    assert last("decision")["status"] == "success", last("decision")
    assert ws.preview("decision")["value"] == {"recommendation": "calls", "first_step": "list", "stop_condition": "a week"}

    give("brief", {"task": "Café?"})
    assert len(api.sent) == 1  # the same brief starts nothing

    give("brief", {"task": "Bread?"})
    assert len(api.sent) == 2
    assert last("decision")["status"] == "failed" and "for another brief" in last("decision")["error"]
    give("answer", {**answer, "brief_hash": json.loads(api.sent[1][1]["text"])["brief_hash"], "first_step": " "})
    assert last("decision")["status"] == "failed" and "no text for first_step" in last("decision")["error"]

    # A request that fails is not sent again by itself.
    api.status = 500
    give("brief", {"task": "Tea?"})
    assert len(api.sent) == 3
    assert last("session")["status"] == "failed" and "may have started" in last("session")["error"]
    assert "fire-token" not in json.dumps(last("session"), default=str)


@pytest.mark.parametrize(("status", "body", "message"), [
    (401, {}, "No session was started.*401.*new token"),
    (429, {}, "No session was started.*Retry after 90 seconds"),
    (400, {}, "No session was started.*paused"),
    (503, {}, "503.*may have started"),
    (200, {"type": "routine_fire"}, "no session link.*may have started"),
    (0, {}, "No answer.*may have started"),
])
def test_the_error_says_whether_a_session_may_have_started(api, status, body, message):
    api.status, api.body = status, body
    with pytest.raises(RuntimeError, match=message):
        lib()["start"]({"task": "x"}, api.url, "t", timeout=1 if status == 0 else 30)
    assert len(api.sent) == 1


def test_nothing_is_sent_without_a_task_a_token_or_room(api):
    start = lib()["start"]
    with pytest.raises(ValueError, match="Push a brief like"):
        start({"task": " "}, api.url, "t")
    with pytest.raises(RuntimeError, match="ROUTINE_FIRE_URL"):
        start({"task": "x"}, api.url, None)
    with pytest.raises(ValueError, match="The API takes 65,536"):
        start({"task": "x" * 65_536}, api.url, "t")
    assert not api.sent


def test_the_prompt_asks_for_the_fields_the_decision_checks():
    prompt = (EXAMPLE / "prompt.md").read_text(encoding="utf-8")
    assert all(f"`{f}`" in prompt for f in ("brief_hash", *lib()["FIELDS"]))
