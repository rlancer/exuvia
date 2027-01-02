"""The agent's chat in the workbench: what is asked is in view, wherever the chat was scrolled to.

Drives a real headless Chrome over CDP, named by EXUVIA_TEST_CHROME, against
the built UI; skipped without them."""

import pytest

from exuvia import render
from exuvia.llm import Turn
from exuvia.server import create_app
from tests.test_hub_windowed import PATIENCE, Browser, wait_for
from tests.test_render import UI, chrome  # noqa: F401 - the fixture
from tests.test_workbench_page import serving

pytestmark = pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")


class Talks:
    """Answers every question with more than the chat has room for."""

    label = "scripted"
    project = None

    def add_user(self, history, text):
        history.append({"role": "user", "content": text})

    async def turn(self, system, tools, history):
        asked = sum(m["role"] == "user" for m in history)
        yield {"type": "text", "text": "\n\n".join(f"Line {i}." for i in range(60)) + f"\n\nEnd of answer {asked}."}
        yield {"type": "turn_end", "turn": Turn(status="end", calls=[])}


def test_a_question_asked_from_further_up_the_chat_is_followed(chrome, tmp_path, monkeypatch):  # noqa: F811 - the fixture
    monkeypatch.setattr(render, "CONNECT_TIMEOUT", PATIENCE)
    (tmp_path / "nodes").mkdir()
    (tmp_path / "nodes" / "sales.sql").write_text("select 1 as v\n")

    def scripted(root):
        app = create_app(root)
        app.state._ctx.agent.provider = Talks()
        return app

    chat = "document.querySelector('.astryx-chat-layout')"
    from_end = f"({chat}.scrollHeight - {chat}.scrollTop - {chat}.clientHeight)"
    pill = "document.querySelector('.astryx-chat-layout-scroll-button').inert === false"

    def ask(page, text):
        page.eval("document.querySelector('aside [contenteditable=true]').focus()")
        page.cmd("Input.insertText", {"text": text})
        wait_for(page, "!!document.querySelector('aside button[aria-label=\"Send\"]:not([disabled]):not([aria-disabled=true])')")
        page.eval("document.querySelector('aside button[aria-label=\"Send\"]').click()")

    with serving(tmp_path, scripted) as url, Browser(chrome) as b:
        page = render._Page(b, 1400, 900, 1)
        page.cmd("Page.navigate", {"url": url})
        wait_for(page, "!!document.querySelector('aside [contenteditable=true]')")
        ask(page, "one")
        wait_for(page, f"{chat}.innerText.includes('End of answer 1.') && {from_end} < 5")
        page.eval(f"void ({chat}.scrollTop = 0)")
        wait_for(page, pill)
        ask(page, "two")
        wait_for(page, f"{chat}.innerText.includes('End of answer 2.') && {from_end} < 5")
        wait_for(page, f"!({pill})")  # nothing below is new; the button goes a moment after the scroll that hides it
        page.close()
