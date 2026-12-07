"""The hub's long lists, drawn a window at a time (ui/src/ui/WindowedRows.tsx):
its home's projects, its left nav's, a group's in the group's dialog (#448).

Tab and Shift+Tab pressed back to back, quicker than the scroll that draws
the next rows, still reach every row in order, and each row drawn says where
it is in the whole list (aria-posinset of aria-setsize).

Drives a real headless Chrome over CDP, named by EXUVIA_TEST_CHROME, against
the built UI; skipped without them."""

import json
import socket
import threading
import time

import httpx
import pytest
import uvicorn

from exuvia import render
from tests.test_render import UI, chrome  # noqa: F401 - the fixture

pytestmark = pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")

N = 300
IDS = [f"p{i:03}" for i in range(1, N + 1)]
NAV = 'nav[aria-label="Side navigation"]'
# Rows' worth of presses sent at a time: more than a window draws past the rows in view.
BURST_ROWS = 30

# Where focus rests after each focus event: the project of the row it is in,
# or "out" with what it is. A focus moved on at once (the list's own, from a
# row about to be dropped) is not where it rested, and is left out.
WATCH = """
window.__seen = [];
document.addEventListener('focusin', (e) => {
  const el = e.target;
  if (el !== document.activeElement) return;
  const row = el.closest('li, [role="listitem"]');
  const link = el.closest('a[href^="/p/"]') || row?.querySelector('a[href^="/p/"]');
  window.__seen.push(link ? decodeURIComponent(link.getAttribute('href').split('/')[2]) : 'out:' + (el.getAttribute('aria-label') || el.textContent || el.tagName).slice(0, 40));
});
"""

# The rows of the list in `scope` drawn now, with the places Tab stops in them.
ROWS = """
((scope) => {
  const can = 'a[href], button:not([disabled]), [tabindex]:not([tabindex="-1"])';
  const stops = (el) => [...(el.matches(can) ? [el] : []), ...el.querySelectorAll(can)]
    .filter((f) => f.tabIndex >= 0 && f.getClientRects().length > 0);
  const rows = [...document.querySelectorAll(scope + ' a[href^="/p/"]')].map((a) => a.closest('li, [role="listitem"]') || a);
  return { rows, stops };
})
"""


@pytest.fixture(scope="module")
def hub(tmp_path_factory):
    """A hub of 300 projects, all in one group, served on a free port: (its URL, the group's id)."""
    root = tmp_path_factory.mktemp("hub")
    for pid in IDS:
        (root / pid / "nodes").mkdir(parents=True)
    with pytest.MonkeyPatch.context() as mp:
        for name in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_USERS"):
            mp.delenv(name, raising=False)
        from exuvia.server import create_hub_app

        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(create_hub_app(root), host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 30
            while not server.started and time.monotonic() < deadline:
                time.sleep(0.05)
            base = f"http://127.0.0.1:{port}"
            with httpx.Client(base_url=base, timeout=30) as c:
                gid = c.post("/api/groups", json={"name": "Alpha"}).raise_for_status().json()["id"]
                for pid in IDS:
                    c.put(f"/api/projects/{pid}/group", json={"group": gid}).raise_for_status()
            yield base, gid
        finally:
            server.should_exit = True
            thread.join(10)


@pytest.fixture
def page(chrome):  # noqa: F811 - the fixture
    with render._Browser(chrome) as b:
        p = render._Page(b, 1400, 900, 1)
        # Without motion a tooltip shown on focus goes at once when focus moves on: else hundreds of quick
        # Tabs pile up tooltips on their way out, each slower to place than the last.
        p.cmd("Emulation.setEmulatedMedia", {"features": [{"name": "prefers-reduced-motion", "value": "reduce"}]})
        try:
            yield p
        finally:
            p.close()


def wait_for(page, expression: str, seconds: float = 30):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if page.eval(expression):
            return
        time.sleep(0.1)
    raise AssertionError(f"never true: {expression}")


def open_page(page, url: str, scope: str) -> None:
    page.cmd("Page.navigate", {"url": url})
    links = json.dumps(scope + ' a[href^="/p/"]')
    wait_for(page, f"document.querySelectorAll({links}).length > 5")
    time.sleep(0.5)  # the rows measured and the window drawn again with their heights
    page.eval(WATCH)


def press_tab(page, times: int, burst: int, back: bool = False) -> None:
    """Tab (Shift+Tab) `times` times, `burst` presses at a time sent back to back, each burst sent
    before the browser has answered any of it: far quicker than a scroll redraws the list."""
    b = page.b
    for done in range(0, times, burst):
        sent = set()
        for _ in range(min(burst, times - done)):
            for kind in ("rawKeyDown", "keyUp"):
                sent.add(b.post("Input.dispatchKeyEvent", {
                    "type": kind, "key": "Tab", "code": "Tab", "windowsVirtualKeyCode": 9, "modifiers": 8 if back else 0,
                }, page.session))
        # Only a guard against a browser that stops answering: a burst is 2 x 4 x BURST_ROWS key
        # events, each moving focus and a tooltip, and a loaded machine (two suites on 4 CPUs) took
        # over 30 s for one.
        deadline = time.monotonic() + 120
        while sent:
            try:
                data = json.loads(b.ws.recv(timeout=max(0.01, deadline - time.monotonic())))
            except TimeoutError:
                raise AssertionError(f"the browser left {len(sent)} of a burst's key events unanswered for 120 s") from None
            if "error" in data:
                raise AssertionError(data["error"])
            sent.discard(data.get("id"))
            if "method" in data:
                b.events.append(data)


def rested(page) -> list[str]:
    """Where focus rested, one entry for each row (or place out of the list) in turn."""
    out: list[str] = []
    for x in page.eval("window.__seen"):
        if not out or out[-1] != x:
            out.append(x)
    return out


def tab_through(page, scope: str, rows: int = N) -> None:
    """From the first row's first stop, Tab through `rows` rows (past the last, for all of them); then,
    from what is after the list on a fresh page (the list drawn from its top), Shift+Tab back through
    as many from the last."""
    url = page.eval("location.href")
    find = f"{ROWS}({json.dumps(scope)})"
    stops = page.eval(f"(() => {{ const r = {find}; return r.stops(r.rows[0]).length; }})()")
    page.eval(f"(() => {{ const r = {find}; r.stops(r.rows[0])[0].focus(); }})()")
    press_tab(page, stops * rows, burst=stops * BURST_ROWS)
    seen = rested(page)
    gap = next((want for want, got in zip(IDS, seen, strict=False) if want != got), None)
    assert seen[:rows] == IDS[:rows], f"Tab reached {len(set(seen) & set(IDS))} rows, the first missed {gap}"
    # Then one more: the next row, or past the last row, out of the list.
    [then] = seen[rows:]
    assert then == IDS[rows] if rows < N else then.startswith("out:")

    open_page(page, url, scope)
    # What Tab reaches after the list: past the last row drawn, the first stop in no project's row.
    page.eval(f"""(() => {{
      const r = {find};
      const last = r.rows[r.rows.length - 1];
      const after = r.stops(document.querySelector({json.dumps(scope)})).find((s) => (last.compareDocumentPosition(s) & Node.DOCUMENT_POSITION_FOLLOWING)
        && !last.contains(s) && !(s.closest('li, [role="listitem"]') || s).matches(':has(a[href^="/p/"]), a[href^="/p/"]'));
      after.focus();
      window.__seen = [];
    }})()""")
    assert page.eval(f"{find}.rows.length") < N  # the list is drawn a window at a time
    press_tab(page, stops * rows, back=True, burst=stops * BURST_ROWS)
    assert rested(page) == IDS[::-1][:rows]


def places(page, scope: str) -> list[tuple[str, str, str]]:
    """Each row drawn: its role (or tag), and the aria-posinset and aria-setsize it has."""
    return [tuple(x) for x in page.eval(
        f"{ROWS}({json.dumps(scope)}).rows.map((r) => [r.getAttribute('role') || r.tagName, r.ariaPosInSet, r.ariaSetSize])"
    )]


def check_places(page, scope: str) -> None:
    drawn = places(page, scope)
    assert 5 < len(drawn) < N
    assert {role for role, _, _ in drawn} <= {"listitem", "LI"}
    assert [(pos, size) for _, pos, size in drawn] == [(str(i), str(N)) for i in range(1, len(drawn) + 1)]


def test_the_home_list_tabs_through_every_project(page, hub):
    base, _ = hub
    open_page(page, base + "/", "main")
    check_places(page, "main")
    # A row here has four places Tab stops (its link, Rename, Group, Delete), each a while to focus (its
    # tooltip): 60 rows each way are past the rows drawn at first some forty times over.
    tab_through(page, "main", rows=60)


def test_the_nav_tabs_through_every_project(page, hub):
    base, _ = hub
    open_page(page, base + "/", NAV)
    check_places(page, NAV)
    # No projects out of a group here: no list of none.
    assert page.eval(f"document.querySelectorAll({json.dumps(NAV + ' [role=list]')}).length") == 1
    tab_through(page, NAV)


def test_a_group_dialog_tabs_through_every_project(page, hub):
    base, gid = hub
    open_page(page, f"{base}/?group={gid}", "dialog[open]")
    check_places(page, "dialog[open]")
    tab_through(page, "dialog[open]")

