"""screenshot_view (#321): a picture of a view, taken by the server's headless
browser (render.py), handed to whoever called the tool as an image: the
built-in agent's model, an MCP client, `POST /api/tools`, `exuvia tool`."""

import asyncio
import base64
import json
import os

import pytest
from fastapi.testclient import TestClient

from exuvia import render
from exuvia.agent import Agent
from exuvia.llm import AnthropicProvider, OpenAICompatProvider
from exuvia.server import create_app
from exuvia.workspace import Workspace

from tests.test_node_email import _png, project


class Shots:
    """Stands in for render.render_view, keeping what it was asked for."""

    def __init__(self, monkeypatch, fail: bool = False):
        self.asked: list[dict] = []
        self.padding = b""

        def view(url, headers, width, max_height=render.MAX_HEIGHT, *, height=None, dark=False, scale=2):
            self.asked.append({"url": url, "headers": headers, "width": width, "height": height,
                               "dark": dark, "scale": scale})
            self.max_height = max_height
            if fail:
                raise RuntimeError("the view did not render (runtime error)")
            return _png(width * scale, height or 900) + self.padding

        monkeypatch.setattr(render, "render_view", view)
        monkeypatch.setenv("EXUVIA_RENDER_URL", "ws://browser.internal:3000")
        monkeypatch.setenv("EXUVIA_RENDER_SOURCE_URL", "http://hub.internal:7420")
        monkeypatch.delenv("EXUVIA_API_TOKEN", raising=False)


@pytest.fixture
def shots(monkeypatch):
    return Shots(monkeypatch)


def call(ws, name, args):
    return asyncio.run(Agent(ws).call_tool(name, args))


def test_a_picture_of_a_view(tmp_path, shots):
    ws = Workspace(project(tmp_path))
    ok, text, extra = call(ws, "screenshot_view", {"name": "board"})
    assert ok, text
    assert "A picture of view board (1024x900 px, light mode)" in text
    [img] = extra["images"]
    assert img["type"] == "image/png" and base64.b64decode(img["data"])[:4] == b"\x89PNG"
    assert shots.asked == [{"url": "http://hub.internal:7420/?app=board", "headers": {}, "width": 1024,
                            "height": None, "dark": False, "scale": 1}]

    ok, text, _ = call(ws, "screenshot_view", {"name": "board", "width": 390, "height": 700, "dark": True,
                                                "params": {"as_of": "2026-03-04"}})
    assert ok and "(390x700 px, dark mode, as_of=2026-03-04)" in text
    assert shots.asked[-1] == {"url": "http://hub.internal:7420/?app=board&p.as_of=2026-03-04", "headers": {},
                               "width": 390, "height": 700, "dark": True, "scale": 1}

    # Sizes are kept to what a browser window can be, and a model takes: at most
    # 2000 px a side (the API's limit once a request has more than 20 pictures,
    # and they stay in the conversation), the whole view included.
    call(ws, "screenshot_view", {"name": "board", "width": 10, "height": 99999})
    assert (shots.asked[-1]["width"], shots.asked[-1]["height"]) == (320, 2000)
    call(ws, "screenshot_view", {"name": "board", "width": 9000})
    assert (shots.asked[-1]["width"], shots.max_height) == (2000, 2000)
    # A picture too large for the API (5 MB as base64) is not handed on.
    shots.padding = b"\0" * 3_800_000
    ok, text, extra = call(ws, "screenshot_view", {"name": "board"})
    assert not ok and "more than a model takes" in text and "narrower `width`" in text and "images" not in extra


def test_what_cannot_be_pictured(tmp_path, monkeypatch):
    ws = Workspace(project(tmp_path))
    monkeypatch.delenv("EXUVIA_RENDER_URL", raising=False)
    ok, text, _ = call(ws, "screenshot_view", {"name": "board"})
    assert not ok and "no browser to draw views with" in text and "interact_view" in text

    Shots(monkeypatch)
    ok, text, _ = call(ws, "screenshot_view", {"name": "nope"})
    assert not ok and "no view named nope" in text
    ok, text, _ = call(ws, "screenshot_view", {"name": "board", "params": {"as_of": "not a date"}})
    assert not ok and "as_of" in text
    ok, text, _ = call(ws, "screenshot_view", {"name": "board", "width": "wide"})
    assert not ok and "whole number" in text

    Shots(monkeypatch, fail=True)
    ok, text, extra = call(ws, "screenshot_view", {"name": "board"})
    assert not ok and "no picture of board: RuntimeError: the view did not render" in text and "images" not in extra


def test_the_api_and_mcp_hand_the_picture_on(tmp_path, shots):
    from mcp import Client

    from exuvia.mcp_server import LocalBackend, build_server

    root = project(tmp_path)
    with TestClient(create_app(root)) as client:
        r = client.post("/api/tools/screenshot_view", json={"name": "board"}).json()
        assert r["ok"] and r["view"] == "board"
        assert base64.b64decode(r["images"][0]["data"])[:4] == b"\x89PNG"

    async def over_mcp():
        backend = LocalBackend(root)
        await backend.start()
        try:
            async with Client(build_server(backend, await backend.instructions())) as client:
                return await client.call_tool("screenshot_view", {"name": "board", "width": 400})
        finally:
            await backend.stop()

    res = asyncio.run(over_mcp())
    assert not res.is_error
    kinds = [c.type for c in res.content]
    assert kinds == ["text", "image"]
    assert res.content[1].mime_type == "image/png" and base64.b64decode(res.content[1].data)[:4] == b"\x89PNG"


def test_the_models_get_the_picture_or_are_told_they_did_not():
    pic = {"type": "image/png", "data": base64.b64encode(_png(4, 4)).decode()}
    history: list = []
    AnthropicProvider.add_tool_results(object.__new__(AnthropicProvider), history, [
        ("t1", "plain", False), ("t2", "A picture of view board", False, [pic]),
    ])
    [msg] = history
    assert msg["content"][0] == {"type": "tool_result", "tool_use_id": "t1", "content": "plain", "is_error": False}
    blocks = msg["content"][1]["content"]
    assert blocks[0] == {"type": "text", "text": "A picture of view board"}
    assert blocks[1] == {"type": "image", "source": {"type": "base64", "media_type": "image/png", "data": pic["data"]}}

    history = []
    OpenAICompatProvider.add_tool_results(object.__new__(OpenAICompatProvider), history, [
        ("c1", "A picture of view board", False, [pic]), ("c2", "boom", True),
    ])
    assert history[0]["content"].endswith("(1 picture(s) not shown: this model is sent text only.)")
    assert history[1]["content"] == "ERROR: boom"


def test_exuvia_tool_saves_the_picture(tmp_path, monkeypatch, shots, capsys):
    from exuvia import toolcli

    root = project(tmp_path / "p")
    monkeypatch.chdir(tmp_path)
    code = asyncio.run(toolcli._run(None, str(root), "screenshot_view", {"name": "board"}, schema=False, raw=True))
    assert code == 0
    out = json.loads(capsys.readouterr().out.strip().splitlines()[-1])
    [path] = out["pictures"]
    assert os.path.dirname(path) == str(tmp_path) and path.endswith(".png")
    assert open(path, "rb").read()[:4] == b"\x89PNG"


@pytest.mark.parametrize("fail", [False, True])
def test_the_renderer_s_access_ends_with_the_picture(tmp_path, monkeypatch, fail):
    """What let the browser in (a hub's short share link) is revoked once the
    picture is taken, and also when it could not be."""
    shots = Shots(monkeypatch, fail=fail)
    ws = Workspace(project(tmp_path))
    revoked: list[bool] = []
    ws.render_access = lambda: ({"X-Exuvia-Link": "exs_t"}, lambda: revoked.append(True))
    ok, _, _ = call(ws, "screenshot_view", {"name": "board"})
    assert ok is not fail
    assert shots.asked[-1]["headers"] == {"X-Exuvia-Link": "exs_t"} and revoked == [True]
