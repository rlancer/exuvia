"""Finding your way in the workbench, and not losing what you typed there: a
node's unsaved edits outlive its editor (#698), Back returns to where you were
and an address opened in the page is followed (#699), and a node picked in
Ctrl+K comes into view on the canvas (#702). The gear opens the settings, and
closing them goes back. A project with nothing in it opens
on one question instead of an empty workbench. The first Markdown shown waits
for its renderer as plain text, and nothing around it goes (#775). A notebook
opened on a cell, or taken to one picked elsewhere, keeps it in view while the
page takes its shape. A plugin manifest that does not load says why by its field
(#800).

Drives a real headless Chrome over CDP, named by EXUVIA_TEST_CHROME, against
the built UI; skipped without them."""

import contextlib
import json
import socket
import sys
import threading
import time

import pytest
import uvicorn

from exuvia import render
from exuvia.workspace import Workspace
from tests.test_hub_windowed import PATIENCE, Browser, wait_for
from tests.test_render import UI, chrome  # noqa: F401 - the fixture

pytestmark = pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")

N = 40  # a chain this long is taller than the canvas shows at its smallest readable size
LAST = f"n{N:02}"
EDITOR = "document.querySelector('.cm-content')"


@contextlib.contextmanager
def serving(root, app=None):
    """The project at `root` (or `app` of it), served on a free port: its URL."""
    from exuvia.server import create_app

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config((app or create_app)(root), host="127.0.0.1", port=port, log_level="warning"))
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


@pytest.fixture(scope="module")
def workbench(tmp_path_factory):
    """A project of one long chain of nodes: its URL."""
    root = tmp_path_factory.mktemp("chain")
    (root / "nodes").mkdir()
    for i in range(1, N + 1):
        body = "select 1 as x" if i == 1 else f"select * from n{i - 1:02}"
        (root / "nodes" / f"n{i:02}.sql").write_text(body + "\n")
    with serving(root) as url:
        yield url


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
    """Pick a node in Ctrl+K (⌘K on macOS)."""
    mod = "metaKey" if sys.platform == "darwin" else "ctrlKey"
    page.eval(f"window.dispatchEvent(new KeyboardEvent('keydown', {{ key: 'k', {mod}: true, bubbles: true }}))")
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


def test_catalog_tip_and_setup_notes_show_inline_code(page):
    page.eval("location.hash = '#sources/huggingface'")
    wait_for(page, "document.body.innerText.includes('Select a sample Hugging Face repo')")
    code = "[...document.querySelectorAll('code')].map((c) => c.innerText)"
    assert {"schema", "table"} <= set(page.eval(code))
    page.eval("[...document.querySelectorAll('button')].find((b) => b.innerText.trim() === 'Configuration').click()")
    wait_for(page, "document.body.innerText.includes('Zero credentials needed')")
    assert {"hf.parquet(repo, path)", "select * from hf._tables"} <= set(page.eval(code))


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
    # At minZoom (0.15) the 40-node chain is taller than the canvas, so initial
    # fitView can leave both ends ~1 px outside the viewport (#949). Pick n01
    # first to zoom onto it, then jump to LAST and back from another tab.
    pick(page, "n01")
    wait_for(page, in_view % "n01")
    assert not page.eval(in_view % LAST)
    pick(page, LAST)
    wait_for(page, in_view % LAST)
    assert not page.eval(in_view % "n01")
    # And from another tab, where the canvas is drawn anew.
    tab(page, "Data")
    at(page, "#data")
    pick(page, "n01")
    wait_for(page, in_view % "n01")


@pytest.mark.parametrize("width, height, shown", [(1600, 900, True), (760, 760, False)])
def test_what_floats_on_a_small_canvas_is_in_nobodys_way(chrome, workbench, monkeypatch, width, height, shown):  # noqa: F811 - the fixture
    """The map lies on the nodes of a small canvas and takes their clicks (#822): it shows where there is room."""
    monkeypatch.setattr(render, "CONNECT_TIMEOUT", PATIENCE)
    with Browser(chrome) as b:
        p = render._Page(b, width, height, 1)
        try:
            p.cmd("Page.navigate", {"url": workbench})
            wait_for(p, "document.querySelectorAll('.react-flow__node-card').length > 0")
            wait_for(p, f"!!document.querySelector('.react-flow__minimap') === {json.dumps(shown)}")
        finally:
            p.close()


def test_on_a_phone_contents_and_activity_take_turns(chrome, workbench, monkeypatch):  # noqa: F811 - the fixture
    """Activity's button lay on Contents' way to close: the open one has a slim canvas to itself, and fits in it."""
    monkeypatch.setattr(render, "CONNECT_TIMEOUT", PATIENCE)
    with Browser(chrome) as b:
        p = render._Page(b, 390, 844, 1)
        try:
            p.cmd("Page.navigate", {"url": workbench})
            button = "[...document.querySelectorAll('.react-flow button')].find(b => b.textContent.trim() === '{}')".format
            wait_for(p, f"!!{button('Contents')} && !!{button('Activity')}")
            p.eval(f"{button('Contents')}.click()")
            wait_for(p, f"!{button('Contents')} && !{button('Activity')}")
            assert p.eval(
                "(() => { const c = document.querySelector('.react-flow').getBoundingClientRect(),"
                " p = document.querySelector('.react-flow__panel.top.left').getBoundingClientRect();"
                " return p.bottom <= c.bottom; })()"
            )
        finally:
            p.close()


def test_the_gear_opens_the_settings_and_closing_them_goes_back(page):
    """Settings is a page of its own, opened from the app bar; Schedule leads back to it, and closing it to where you were."""
    labelled = "document.querySelector('button[aria-label=\"%s\"]')"
    tab(page, "Data")
    at(page, "#data")
    page.eval("document.querySelector('header')?.querySelector('button[aria-label=\"Settings\"]').click()")
    at(page, "#settings")
    wait_for(page, f"!!{button('Manage packages')} && !!{button('Manage variables')} && !!{button('Open storage')}")
    page.eval(f"{button('Open schedule')}.click()")
    at(page, "#schedule")
    wait_for(page, f"!!{labelled % 'Back to the settings'}")
    page.eval(f"{labelled % 'Back to the settings'}.click()")
    at(page, "#settings")
    wait_for(page, f"!!{labelled % 'Close the settings'}")
    page.eval(f"{labelled % 'Close the settings'}.click()")
    at(page, "#data")


def test_the_settings_say_what_the_project_is(page):
    """Its name, description and tags are edited on the Settings page and saved together."""
    field = "[...document.querySelectorAll('label')].find((l) => l.innerText.trim().startsWith(%s)).control"
    page.eval("location.hash = '#settings'")
    wait_for(page, f"!!{button('Save')}")
    for name, text in (("Name", "Put selling"), ("Description", "Limits for the desk"), ("Tags", "#Risk")):
        page.eval(f"{field % json.dumps(name)}.focus()")
        page.cmd("Input.insertText", {"text": text})
    wait_for(page, f"!{button('Save')}.ariaDisabled")
    page.eval(f"{button('Save')}.click()")  # a tag still being typed is saved too
    wait_for(page, "fetch('api/project').then((r) => r.json()).then((p) => p.name === 'Put selling')")
    got = page.eval("fetch('api/project').then((r) => r.json()).then((p) => JSON.stringify([p.description, p.tags]))")
    assert json.loads(got) == ["Limits for the desk", ["risk"]]
    wait_for(page, f"document.querySelector('header').innerText.includes('Put selling') && {button('Save')}.ariaDisabled === 'true'")


def test_the_gear_counts_what_waits_for_a_person(page):
    """What an agent asks for is answered on the Settings page, so the gear says how much of it waits there."""
    gear = "document.querySelector('header button[aria-label^=\"Settings\"]')"
    wait_for(page, f"{gear}?.innerText.trim() === ''")
    page.eval("""fetch('api/tools/request_secret', {method: 'POST', headers: {'content-type': 'application/json'},
        body: JSON.stringify({name: 'FRED_API_KEY', reason: 'rates'})}).then((r) => r.ok)""")
    wait_for(page, f"{gear}?.innerText.trim() === '1' && {gear}.ariaLabel === 'Settings: 1 request waits for you'")
    page.eval(f"{gear}.click()")
    wait_for(page, f"!!{button('Set it')}")
    page.eval(f"{button('Dismiss')}.click()")
    wait_for(page, f"{gear}?.innerText.trim() === '' && !{button('Set it')}")


def button(name: str) -> str:
    return f"[...document.querySelectorAll('button')].find((b) => b.innerText.trim() === {json.dumps(name)})"


@pytest.mark.parametrize("agent", [True, False])
def test_an_empty_project_starts_with_one_question(chrome, tmp_path, monkeypatch, agent):  # noqa: F811 - the fixture
    monkeypatch.setattr(render, "CONNECT_TIMEOUT", PATIENCE)
    for key in ("ANTHROPIC_API_KEY", "OPENROUTER_API_KEY", "OPEN_ROUTER_KEY", "PORTKEY_API_KEY", "EXUVIA_MODEL"):
        monkeypatch.delenv(key, raising=False)
    if agent:
        monkeypatch.setenv("ANTHROPIC_API_KEY", "not-a-key")  # the agent is on; nothing here sends to it
    side = "document.querySelector('aside[aria-label=\"Side panel\"]')"
    with serving(tmp_path) as url, Browser(chrome) as b:
        page = render._Page(b, 1400, 900, 1)
        page.cmd("Page.navigate", {"url": url})
        wait_for(page, f"!!{button('Python or SQL step')}")
        # The question, and nothing of the workbench that needs a node.
        assert page.eval("document.body.innerText.includes('What do you want to build?')")
        assert page.eval("!!document.querySelector('[contenteditable=true], textarea')") is agent
        assert page.eval(f"!!{button('Turn on the agent to build it for you')}") is not agent
        assert not page.eval("document.body.innerText.includes('Query outputs')")
        assert not page.eval(f"!!{button('New node')} || !!{side} || !!document.querySelector('.react-flow')")

        # The first node brings the workbench, side panel included.
        page.eval(f"{button('Python or SQL step')}.click()")
        wait_for(page, "document.activeElement?.placeholder === 'rolling_corr'")
        page.cmd("Input.insertText", {"text": "first"})
        page.eval(f"{button('Create')}.click()")
        wait_for(page, "document.querySelectorAll('.react-flow__node-card').length === 1")
        wait_for(page, f"!!{side} && !!{button('New node')} && !document.body.innerText.includes('What do you want to build?')")
        if agent:
            # At the panel's minimum width the prompt wraps above the model and Send button.
            page.eval(f"{side}.style.width = '280px'")
            wait_for(page, f"!!{side}.querySelector('[contenteditable=true]')")
            assert page.eval("""(async () => {
              await document.fonts.ready;
              const editor = document.querySelector('aside [contenteditable=true]');
              const prompt = editor.previousElementSibling;
              const send = document.querySelector('aside button[aria-label="Send"]');
              return prompt.getBoundingClientRect().bottom <= send.getBoundingClientRect().top;
            })()""")
        page.close()


@pytest.fixture(scope="module")
def written(tmp_path_factory):
    """A project with Markdown in each place that shows a document's: a README, and a post on the timeline."""
    root = tmp_path_factory.mktemp("written")
    (root / "nodes").mkdir()
    (root / "nodes" / "n01.sql").write_text("select 1 as x\n")
    (root / "README.md").write_text("The **readme** of [[node:n01]].\n")
    ws = Workspace(root)
    ws.store.add_posts([{
        "id": "p1", "run_id": "r1", "node": "n01", "seq": 0, "trigger": "schedule", "created_at": time.time(),
        "body": "The **post** of [[node:n01]].",
    }])
    ws.store.close()
    with serving(root) as url:
        yield url


# The text of the first Markdown in each place, and what is beside it there and has to stay too.
MARKDOWN = {
    "Timeline": ("The **post** of [[node:n01]].", "post", "aside[aria-label='Filter the timeline']"),
    "Docs": ("The **readme** of [[node:n01]].", "readme", "[aria-label=Documents]"),
    "notebook": ("The **readme** of [[node:n01]].", "readme", "article[aria-label=README]"),
}


@pytest.mark.parametrize("width", [1280, 390])
@pytest.mark.parametrize("place", MARKDOWN)
def test_the_first_markdown_does_not_blank_the_page(chrome, written, monkeypatch, place, width):  # noqa: F811 - the fixture
    monkeypatch.setattr(render, "CONNECT_TIMEOUT", PATIENCE)
    plain, bold, beside = MARKDOWN[place]
    with Browser(chrome) as b:
        page = render._Page(b, width, 800, 1)
        page.cmd("Page.navigate", {"url": written})
        wait_for(page, "document.querySelectorAll('.react-flow__node-card').length > 0")
        # The renderer's script is held until the test lets it go: no race with it.
        held, let_go = [], False

        def release(request):
            b.post("Fetch.continueRequest", {"requestId": request}, page.session)

        def paused(e):
            if e.get("method") == "Fetch.requestPaused" and e.get("sessionId") == page.session:
                held.append(e["params"]["requestId"])
                if let_go:
                    release(held[-1])

        b.on_event = paused
        page.cmd("Fetch.enable", {"patterns": [{"urlPattern": "*/assets/Markdown-*.js"}]})
        # Every change to the page is looked at: did one leave it without its bars?
        page.eval("""(() => {
          const shown = (s) => [...document.querySelectorAll(s)].some((e) => e.getClientRects().length > 0);
          window.__bars = () => shown('header') && shown('[role=tablist]');
          window.__blank = 0;
          new MutationObserver(() => { if (!window.__bars()) window.__blank++; })
            .observe(document, { subtree: true, childList: true, attributes: true });
        })()""")
        assert page.eval("window.__bars()")
        if place == "notebook":
            page.eval("location.hash = '#notebook'")
        else:
            tab(page, place)

        waiting = f"document.body.innerText.includes({json.dumps(plain)})"
        wait_for(page, f"!window.__bars() || {waiting}")
        # The browser says it holds the script a moment after the page asks for it, which can be after the text shows.
        deadline = time.monotonic() + PATIENCE
        while not held and time.monotonic() < deadline:
            b.pump(0.1)
        assert held, "the Markdown renderer was not asked for: is its script named otherwise now?"
        assert page.eval("window.__blank") == 0
        assert page.eval(f"document.querySelector({json.dumps(beside)}).getClientRects().length > 0")

        let_go = True
        for request in list(held):
            release(request)
        wait_for(page, f"[...document.querySelectorAll('strong')].some((e) => e.innerText === {json.dumps(bold)})")
        assert not page.eval(waiting)
        assert page.eval("window.__blank") == 0
        page.close()


@pytest.fixture(scope="module")
def noted(tmp_path_factory):
    """A chain of 12 nodes, nothing run, and a README: its URL."""
    root = tmp_path_factory.mktemp("noted")
    (root / "nodes").mkdir()
    for i in range(1, 13):
        (root / "nodes" / f"n{i:02}.sql").write_text(("select 1 as x" if i == 1 else f"select * from n{i - 1:02}") + "\n")
    (root / "README.md").write_text("# Notes\n\n" + "A **line** of the README.\n\n" * 20)
    with serving(root) as url:
        yield url


# Where n09's cell is once the page has been still for half a second and the cells in or near view have their previews
# (a wait for one is taller than what it says here, and on a busy machine can be long): how far its middle is from the
# notebook's (its top from the notebook's top, less its margin, when it is the taller), and whether the README is there.
CELL = """
(async () => {
  const cell = () => [...document.querySelectorAll('article')].find((a) => a.innerText.trim().startsWith('n09'));
  const pane = () => { let e = cell().parentElement; while (getComputedStyle(e).overflowY !== 'auto') e = e.parentElement; return e; };
  const shape = () => cell() ? [pane().scrollTop, pane().scrollHeight, cell().getBoundingClientRect().top].join() : '';
  const NEAR = 390;  // cells load from 400 px away (useSeen)
  const waits = () => {
    const { top, bottom } = pane().getBoundingClientRect();
    return [...document.querySelectorAll('article')].some((a) => {
      const r = a.getBoundingClientRect();
      return /^n\\d\\d$/.test(a.ariaLabel) && r.bottom > top - NEAR && r.top < bottom + NEAR && !a.innerText.includes('No output yet.');
    });
  };
  for (let was = shape(), since = performance.now(); !was || performance.now() - since < 500;) {
    await new Promise((then) => requestAnimationFrame(then));
    const now = shape();
    if (now !== was || (now && waits())) { was = now; since = performance.now(); }
  }
  const [c, p] = [cell().getBoundingClientRect(), pane().getBoundingClientRect()];
  const off = c.height > p.height ? c.top - p.top - parseFloat(getComputedStyle(cell()).scrollMarginTop) : (c.top + c.bottom - p.top - p.bottom) / 2;
  return { off, top: c.top, x: p.left + p.width / 2, y: p.top + p.height / 2, readme: !!document.querySelector('article[aria-label=README] strong') };
})()"""


# What the notebook does to its scroll after the last turn of the wheel, and that it has scrolled at all.
SCROLLS = """(() => {
  window.__brought = 0; window.__moved = false;
  const own = Element.prototype.scrollIntoView;
  Element.prototype.scrollIntoView = function (...a) { if (this.tagName === 'ARTICLE') window.__brought++; return own.apply(this, a); };
  window.addEventListener('wheel', () => { window.__brought = 0; }, { capture: true, passive: true });
  document.addEventListener('scroll', (e) => { if (e.target.querySelector?.('article')) window.__moved = true; }, true);
})()"""


@pytest.mark.parametrize("scrolled", [False, True], ids=["left", "scrolled"])
@pytest.mark.parametrize("size", [(1280, 720), (390, 844)], ids=["1280", "390"])
@pytest.mark.parametrize("how", ["opened", "picked"])
def test_a_notebook_taken_to_a_cell_stays_on_it(chrome, noted, monkeypatch, how, size, scrolled):  # noqa: F811 - the fixture
    monkeypatch.setattr(render, "CONNECT_TIMEOUT", PATIENCE)
    with Browser(chrome) as b:
        page = render._Page(b, *size, 1)
        page.cmd("Page.navigate", {"url": noted})
        wait_for(page, "document.querySelectorAll('.react-flow__node-card').length > 0")
        # The README's text is held until the cells have their shape, and the person has scrolled.
        held = []

        def paused(e):
            if e.get("method") == "Fetch.requestPaused" and e.get("sessionId") == page.session:
                held.append(e["params"]["requestId"])

        b.on_event = paused
        page.cmd("Fetch.enable", {"patterns": [{"urlPattern": "*/api/docs/README*"}]})
        page.eval(SCROLLS)
        if how == "opened":
            page.eval("location.hash = '#notebook/n09'")
        else:  # from the top of the notebook, where the cells on the way have not been drawn yet
            page.eval("location.hash = '#notebook'")
            assert page.eval(CELL)["off"] > size[1]
            page.eval("window.__moved = false")
            pick(page, "n09")
            wait_for(page, "window.__moved")
        # Picked, the wheel turns while the page still scrolls to the cell; opened, once it is there.
        if how == "opened" or not scrolled:
            before = page.eval(CELL)
            assert abs(before["off"]) <= 2 and not before["readme"], before
        if scrolled:
            at = page.eval("(() => { const r = document.querySelector('article').parentElement.getBoundingClientRect(); return r.left + r.width / 2; })()")
            page.cmd("Input.dispatchMouseEvent", {"type": "mouseWheel", "x": at, "y": 300, "deltaX": 0, "deltaY": -120})
            before = page.eval(CELL)
            assert how == "picked" or before["off"] > 50, before
        deadline = time.monotonic() + PATIENCE
        while not held and time.monotonic() < deadline:
            b.pump(0.1)
        assert held, "the README was not asked for"

        b.on_event = None
        for request in held:
            b.post("Fetch.continueRequest", {"requestId": request}, page.session)
        page.cmd("Fetch.disable")
        wait_for(page, "!!document.querySelector('article[aria-label=README] strong')")
        after = page.eval(CELL)
        assert after["readme"]
        if scrolled:  # not touched since
            assert page.eval("window.__brought") == 0, (before, after)
            assert how == "picked" or abs(after["top"] - before["top"]) <= 2, (before, after)
        else:
            assert abs(after["off"]) <= 2, (before, after)
        page.close()


@pytest.fixture
def manifests(tmp_path, monkeypatch):
    """A hub, and a host of manifests: `/plugin.json` is one and anything else a 404. Their URLs."""
    from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

    from exuvia.server import create_hub_app

    class Host(BaseHTTPRequestHandler):
        def do_GET(self):
            body = json.dumps(MANIFEST).encode() if self.path == "/plugin.json" else b""
            self.send_response(200 if body else 404)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    for name in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_USERS"):
        monkeypatch.delenv(name, raising=False)
    host = ThreadingHTTPServer(("127.0.0.1", 0), Host)
    threading.Thread(target=host.serve_forever, daemon=True).start()
    try:
        with serving(tmp_path, create_hub_app) as hub:
            yield hub, f"http://127.0.0.1:{host.server_port}"
    finally:
        host.shutdown()
        host.server_close()


MANIFEST = {
    "schema_version": 1, "id": "example", "name": "Example", "env_var": "EXAMPLE_TOKEN",
    "config": {"authorize_url": "https://example.com/authorize", "token_url": "https://example.com/token"},
}


def test_a_plugin_that_does_not_load_says_why_by_its_field(chrome, manifests, monkeypatch):  # noqa: F811 - the fixture
    """It was said in a toast alone, gone after 8 s (#800)."""
    monkeypatch.setattr(render, "CONNECT_TIMEOUT", PATIENCE)
    hub, host = manifests

    def field(label):
        return f"[...document.querySelectorAll('input, textarea')].find((e) => [...e.labels].some((l) => l.innerText.includes({json.dumps(label)})))"

    def said(label):  # what the field is described by
        return f"((e) => (e.getAttribute('aria-describedby') ?? '').split(' ').map((id) => document.getElementById(id)?.innerText ?? '').join(' '))({field(label)})"

    def write(page, label, text):
        page.eval(f"((e) => {{ e.focus(); e.select(); }})({field(label)})")
        page.cmd("Input.insertText", {"text": text})

    def press(page, name):  # once it can be: not while the list or a manifest loads
        can = f"((b) => b && !b.disabled && b.ariaDisabled !== 'true')({button(name)})"
        wait_for(page, f"!!{can}")
        page.eval(f"{button(name)}.click()")

    with Browser(chrome) as b:
        page = render._Page(b, 1280, 800, 1)
        page.cmd("Page.navigate", {"url": f"{hub}admin?section=integrations"})
        press(page, "Load")
        wait_for(page, f"!!{field('Manifest URL')}")

        write(page, "Manifest URL", f"{host}/gone.json")
        press(page, "Load manifest")
        wait_for(page, f"{said('Manifest URL')}.includes('Manifest URL returned HTTP 404.')")
        write(page, "Manifest URL", f"{host}/plugin.json")  # another URL: it was not about this one
        wait_for(page, f"!{said('Manifest URL')}.includes('404')")

        press(page, "Paste JSON")
        wait_for(page, f"!!{field('Manifest JSON')}")
        write(page, "Manifest JSON", "[1]")
        press(page, "Load manifest")
        wait_for(page, f"{said('Manifest JSON')}.includes('must be a JSON object')")

        press(page, "From a URL")
        wait_for(page, f"!!{field('Manifest URL')}")
        press(page, "Load manifest")
        wait_for(page, f"!!{button('Back')}")  # its configuration
        page.close()


def test_toast_does_not_cover_agent_prompt(chrome, tmp_path, monkeypatch):  # noqa: F811 - the fixture
    """A toast appears at bottom-left, never over the Agent prompt at bottom-right (#901)."""
    monkeypatch.setattr(render, "CONNECT_TIMEOUT", PATIENCE)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    root = tmp_path / "proj"
    (root / "nodes").mkdir(parents=True)
    (root / "nodes" / "a.sql").write_text("select 1 as x\n", encoding="utf-8")

    with serving(root) as url, Browser(chrome) as b:
        page = render._Page(b, 1280, 720, 1)
        page.cmd("Page.navigate", {"url": url})
        wait_for(page, "document.querySelectorAll('.react-flow__node-card').length > 0")
        prompt_sel = "[data-drop='agent'] [contenteditable='true'], [data-drop='agent'] textarea, [data-drop='agent'] [role='textbox']"
        wait_for(page, f"!!document.querySelector({json.dumps(prompt_sel)})")

        # Fail the next /api/run call so clicking "Run stale" raises a real notifyError toast.
        page.eval("""(() => {
            const orig = window.fetch.bind(window);
            window.fetch = (input, init) => {
                const u = typeof input === 'string' ? input : input.url;
                if (u.includes('/api/run')) {
                    return Promise.resolve(new Response(JSON.stringify({detail: 'simulated failure'}), {status: 500, headers: {'content-type': 'application/json'}}));
                }
                return orig(input, init);
            };
        })()""")
        page.eval("[...document.querySelectorAll('button')].find((b) => b.innerText.trim().startsWith('Run stale')).click()")
        wait_for(page, "!!document.querySelector('.astryx-toast')")

        boxes = page.eval(f"""(() => {{
            const toastEl = document.querySelector('.astryx-toast');
            const promptEl = document.querySelector({json.dumps(prompt_sel)});
            const toast = toastEl.getBoundingClientRect();
            const prompt = promptEl.getBoundingClientRect();
            const cx = prompt.left + prompt.width / 2;
            const cy = prompt.top + prompt.height / 2;
            const hit = document.elementFromPoint(cx, cy);
            return {{
                toast: {{left: toast.left, right: toast.right, top: toast.top, bottom: toast.bottom}},
                prompt: {{left: prompt.left, right: prompt.right, top: prompt.top, bottom: prompt.bottom}},
                hitInPrompt: hit === promptEl || promptEl.contains(hit),
                cx, cy,
            }};
        }})()""")

        # Toast sits in the bottom-left quadrant, completely left of the Agent prompt.
        assert boxes["toast"]["right"] < boxes["prompt"]["left"], boxes
        assert boxes["toast"]["left"] < 200, boxes
        assert boxes["hitInPrompt"], boxes

        # A real mouse click on the Agent prompt reaches it and accepts typed input while the toast is visible.
        page.cmd("Input.dispatchMouseEvent", {"type": "mousePressed", "x": boxes["cx"], "y": boxes["cy"], "button": "left", "clickCount": 1})
        page.cmd("Input.dispatchMouseEvent", {"type": "mouseReleased", "x": boxes["cx"], "y": boxes["cy"], "button": "left", "clickCount": 1})
        page.cmd("Input.insertText", {"text": "hello agent"})
        wait_for(
            page,
            f"((e) => (e.value ?? e.innerText ?? '').includes('hello agent'))(document.querySelector({json.dumps(prompt_sel)}))",
        )
        page.close()

