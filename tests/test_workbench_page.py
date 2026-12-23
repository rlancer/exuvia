"""Finding your way in the workbench, and not losing what you typed there: a
node's unsaved edits outlive its editor (#698), Back returns to where you were
and an address opened in the page is followed (#699), and a node picked in
Ctrl+K comes into view on the canvas (#702).

Drives a real headless Chrome over CDP, named by EXUVIA_TEST_CHROME, against
the built UI; skipped without them."""

import json
import socket
import threading
import time

import pytest
import uvicorn

from exuvia import render
from tests.test_hub_windowed import PATIENCE, Browser, wait_for
from tests.test_render import UI, chrome  # noqa: F401 - the fixture

pytestmark = pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")

N = 40  # a chain this long is taller than the canvas shows at its smallest readable size
LAST = f"n{N:02}"
EDITOR = "document.querySelector('.cm-content')"


@pytest.fixture(scope="module")
def workbench(tmp_path_factory):
    """A project of one long chain of nodes, served on a free port: its URL."""
    root = tmp_path_factory.mktemp("chain")
    (root / "nodes").mkdir()
    for i in range(1, N + 1):
        body = "select 1 as x" if i == 1 else f"select * from n{i - 1:02}"
        (root / "nodes" / f"n{i:02}.sql").write_text(body + "\n")
    from exuvia.server import create_app

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(create_app(root), host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + PATIENCE
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        yield f"http://127.0.0.1:{port}/"
    finally:
        server.should_exit = True
        thread.join(10)


@pytest.fixture
def page(chrome, workbench, monkeypatch):  # noqa: F811 - the fixture
    monkeypatch.setattr(render, "CONNECT_TIMEOUT", PATIENCE)
    with Browser(chrome) as b:
        p = render._Page(b, 1400, 900, 1)
        p.cmd("Page.navigate", {"url": workbench})
        wait_for(p, "document.querySelectorAll('.react-flow__node-card').length > 0")
        try:
            yield p
        finally:
            p.close()


def tab(page, name: str) -> None:
    """Open one of the project's tabs."""
    page.eval(f"[...document.querySelectorAll('[role=tab]')].find((t) => t.innerText.trim().startsWith({json.dumps(name)})).click()")


def at(page, address: str) -> None:
    wait_for(page, f"location.hash === {json.dumps(address)}")


def pick(page, name: str) -> None:
    """Pick a node in Ctrl+K."""
    page.eval("window.dispatchEvent(new KeyboardEvent('keydown', { key: 'k', ctrlKey: true, bubbles: true }))")
    wait_for(page, "document.activeElement?.matches('input')")
    page.cmd("Input.insertText", {"text": name})
    option = f"[...document.querySelectorAll('[role=option]')].find((o) => o.innerText.includes({json.dumps(name)}))"
    wait_for(page, f"!!{option}")
    page.eval(f"{option}.click()")


def test_unsaved_edits_outlive_the_editor(page):
    asks = "!window.dispatchEvent(new Event('beforeunload', { cancelable: true }))"
    pick(page, "n01")
    wait_for(page, f"{EDITOR}?.innerText.includes('select 1 as x')")
    assert not page.eval(asks)
    page.eval(f"{EDITOR}.focus()")
    page.cmd("Input.insertText", {"text": "-- draft "})
    wait_for(page, asks)

    pick(page, "n02")
    wait_for(page, f"{EDITOR}?.innerText.includes('from n01')")
    assert "-- draft" not in page.eval(f"{EDITOR}.innerText")
    assert page.eval(asks)  # though the editor that has them is closed
    tab(page, "Docs")
    wait_for(page, f"!{EDITOR}")
    tab(page, "Graph")
    pick(page, "n01")
    wait_for(page, f"{EDITOR}?.innerText.includes('-- draft')")

    page.eval("[...document.querySelectorAll('button')].find((b) => b.innerText.trim() === 'Discard').click()")
    wait_for(page, f"!{EDITOR}.innerText.includes('-- draft')")
    assert not page.eval(asks)


def test_back_returns_to_where_you_were(page):
    tab(page, "Data")
    at(page, "#data")
    tab(page, "Timeline")
    at(page, "#timeline")
    page.eval("history.back()")
    at(page, "#data")
    wait_for(page, "document.querySelector('[role=tab][aria-selected=true]').innerText.trim().startsWith('Data')")
    page.eval("history.back()")
    at(page, "")
    wait_for(page, "!!document.querySelector('.react-flow__node-card')")
    page.eval("location.hash = '#timeline'")  # as a link to a part of the page does
    wait_for(page, "document.querySelector('[role=tab][aria-selected=true]').innerText.trim().startsWith('Timeline')")


def test_a_node_picked_in_the_menu_comes_into_view(page):
    in_view = """(() => {
      const c = document.querySelector('.react-flow')?.getBoundingClientRect();
      const n = document.querySelector('.react-flow__node[data-id="%s"]')?.getBoundingClientRect();
      return !!c && !!n && n.left >= c.left && n.right <= c.right && n.top >= c.top && n.bottom <= c.bottom;
    })()"""
    wait_for(page, in_view % "n01")
    assert not page.eval(in_view % LAST)
    pick(page, LAST)
    wait_for(page, in_view % LAST)
    # And from another tab, where the canvas is drawn anew.
    tab(page, "Data")
    at(page, "#data")
    pick(page, "n01")
    wait_for(page, in_view % "n01")
