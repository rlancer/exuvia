"""The hub's Admin → Integrations page: what can be installed is on the page, an install or a save that fails says
why in its dialog until it is tried again (it was a toast, gone after 8 s), and what is installed is managed there.

Drives a real headless Chrome over CDP, named by EXUVIA_TEST_CHROME, against the built UI; skipped without them."""

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from exuvia import render
from tests.test_render import PATIENCE, UI, Browser, chrome  # noqa: F401 - the fixture
from tests.test_workbench_page import serving, wait_for

pytestmark = pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")

URLS = {"authorize_url": "https://login.example.com/authorize", "token_url": "https://login.example.com/token"}


@pytest.fixture
def hub(tmp_path, monkeypatch):
    """A hub with three plugins of its own beside the bundled ones, and one integration its host manages: its URL,
    and the provider's answers to a registration, taken from the front."""
    from exuvia.server import create_hub_app

    answers = []

    class Provider(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers.get("Content-Length") or 0))
            status, said = answers.pop(0)
            body = json.dumps(said).encode()
            self.send_response(status)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    provider = ThreadingHTTPServer(("127.0.0.1", 0), Provider)
    threading.Thread(target=provider.serve_forever, daemon=True).start()
    register = {**URLS, "registration_url": f"http://127.0.0.1:{provider.server_port}/register"}
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_USERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://hub.example.com")
    monkeypatch.setenv("EXUVIA_PLUGINS", json.dumps([
        {"id": "initech", "name": "Initech", "env_var": "INITECH_TOKEN", "config": register},
        {"id": "globex", "name": "Globex", "env_var": "GLOBEX_TOKEN", "description": "Orders " * 50,
         "config": {**URLS, "setup_notes": "Make an app at https://globex.example.com/apps first."}},
    ]))
    monkeypatch.setenv("EXUVIA_INTEGRATIONS", json.dumps([
        {"id": "warehouse", "name": "Warehouse", "env_var": "WAREHOUSE_TOKEN", "config": {**URLS, "client_id": "made-up"}},
    ]))
    try:
        with serving(tmp_path, create_hub_app) as url:
            yield url, answers
    finally:
        provider.shutdown()
        provider.server_close()


@pytest.fixture
def page(chrome, hub, monkeypatch):  # noqa: F811 - the fixture
    monkeypatch.setattr(render, "CONNECT_TIMEOUT", PATIENCE)
    with Browser(chrome) as b:
        p = render._Page(b, 1280, 900, 1)
        p.cmd("Page.navigate", {"url": f"{hub[0]}admin?section=integrations"})
        wait_for(p, f"!!{named('View Warehouse')}")
        yield p
        p.close()


def named(name: str) -> str:
    """The button of this accessible name; in the dialog, when one is open."""
    return ("[...(document.querySelector('dialog[open]') ?? document).querySelectorAll('button')]"
            f".find((b) => (b.ariaLabel ?? b.innerText).trim() === {json.dumps(name)})")


def press(page, name):
    wait_for(page, f"((b) => !!b && !b.disabled && b.ariaDisabled !== 'true')({named(name)})")
    page.eval(f"{named(name)}.click()")


def field(label: str) -> str:
    return f"[...document.querySelectorAll('dialog[open] input')].find((e) => [...e.labels].some((l) => l.innerText.includes({json.dumps(label)})))"


def write(page, label, text):
    wait_for(page, f"!!{field(label)}")
    page.eval(f"((e) => {{ e.focus(); e.select(); }})({field(label)})")
    page.cmd("Input.insertText", {"text": text})


DIALOG = "(document.querySelector('dialog[open]')?.innerText ?? '')"
ALERT = "(document.querySelector('dialog[open] [role=alert]')?.innerText ?? '')"


def test_what_can_be_installed_is_on_the_page(page):
    """It was behind Install plugin, and squeezed into a column on a phone."""
    text = page.eval("document.querySelector('main').innerText")
    for name in ("Alpaca Market Data", "Google BigQuery", "Globex", "Initech"):
        assert name in text
    # What needs an app at the provider first is told apart from what installs as it is.
    assert page.eval(f"!!{named('Set up Globex')} && !!{named('Install Initech')}")
    page.size(390, 844)
    # The width changes a moment before the page's media queries are answered again, and until then it is laid out for the old one.
    wait_for(page, "innerWidth === 390 && document.documentElement.scrollWidth === 390")
    rows = page.eval("[...document.querySelectorAll('main li')].map((r) => r.getBoundingClientRect().height)")
    assert len(rows) >= 7 and max(rows) < 180, rows  # Globex's 350 characters among them


def test_a_failed_install_says_why_until_one_works(page, hub):
    _, answers = hub
    answers += [(400, {"error_description": "this host is not allowed"}), (201, {"client_id": "made-up"})]
    press(page, "Install Initech")
    press(page, "Register and install")
    wait_for(page, f"{ALERT}.includes('this host is not allowed')")
    press(page, "Cancel")  # and the page is there when it is closed
    press(page, "Install Initech")
    press(page, "Register and install")
    # Installed: the dialog is gone, and the keyboard is on what it made.
    wait_for(page, "document.activeElement?.ariaLabel === 'Manage Initech' && !document.querySelector('dialog[open]')")
    assert not page.eval(f"!!{named('Install Initech')}") and not answers


def test_a_plugin_that_needs_a_client_id_is_set_up_managed_and_copied(page):
    press(page, "Set up Globex")
    wait_for(page, f"{DIALOG}.includes('https://hub.example.com/api/integrations/globex/callback')")
    assert page.eval("document.querySelector('dialog[open] a[href=\"https://globex.example.com/apps\"]')?.target") == "_blank"
    press(page, "Install")  # without one: said by the field, which has the focus
    wait_for(page, f"document.activeElement === {field('Client ID')} && {field('Client ID')}.ariaInvalid === 'true'")
    write(page, "Client ID", "made-up")
    press(page, "Install")

    press(page, "Manage Globex")
    wait_for(page, f"{DIALOG}.includes('Not connected in any project')")
    press(page, "Install a copy")
    wait_for(page, f"{DIALOG}.includes('https://hub.example.com/api/integrations/globex-2/callback')")
    write(page, "Client ID", "another")
    press(page, "Install")
    wait_for(page, f"!!{named('Manage Globex 2')} && !document.querySelector('dialog[open]')")

    press(page, "Manage Globex 2")
    press(page, "Delete")
    wait_for(page, "document.querySelector('[role=alertdialog]')?.innerText.includes('Delete Globex 2?')")
    page.eval("[...document.querySelectorAll('[role=alertdialog] button')].find((b) => b.innerText.trim() === 'Delete').click()")
    wait_for(page, f"!document.querySelector('dialog[open]') && !{named('Manage Globex 2')} && !!{named('Manage Globex')}")


def test_agent_setup_instructions_for_bundled_and_custom_plugins(page):
    """Set up dialogs offer a copy-pasteable browser-automation prompt with the live callback URL."""
    press(page, "Set up Google Sheets")
    wait_for(page, f"{DIALOG}.includes('https://hub.example.com/api/integrations/google_sheets/callback')")
    press(page, "Hand it to an agent")
    wait_for(page, f"{DIALOG}.includes('Use browser automation to set up a Google OAuth 2.0 Web application client')")
    assert page.eval(f"{DIALOG}.includes('https://hub.example.com/api/integrations/google_sheets/callback')")
    assert page.eval(f"{DIALOG}.includes('https://hub.example.com/admin?section=integrations')")
    assert page.eval(f"!!{named('Copy')}")
    # Switching back to By hand restores the manual callback URL and link.
    press(page, "By hand")
    wait_for(page, f"!!{named('Copy callback URL')}")
    press(page, "Cancel")

    # A custom plugin with only setup_notes still gets a browser-automation prompt with its portal URL and callback.
    press(page, "Set up Globex")
    press(page, "Hand it to an agent")
    wait_for(page, f"{DIALOG}.includes('https://globex.example.com/apps') && {DIALOG}.includes('https://hub.example.com/api/integrations/globex/callback')")
    page.size(390, 844)
    wait_for(page, "innerWidth === 390 && document.documentElement.scrollWidth === 390")
    press(page, "Cancel")


def test_a_failed_save_says_why_and_keeps_what_was_typed(page):
    press(page, "New integration")
    for label, text in (("Name", "Acme"), ("Integration ID", "acme"), ("Environment variable", "1 BAD"), ("Client ID", "made-up"),
                        ("Authorize URL", URLS["authorize_url"]), ("Token URL", URLS["token_url"])):
        write(page, label, text)
    press(page, "Create integration")
    wait_for(page, f"{ALERT}.includes('Could not create the integration')")
    assert page.eval(f"{field('Client ID')}.value") == "made-up"
    write(page, "Environment variable", "ACME_TOKEN")
    press(page, "Create integration")
    wait_for(page, f"!document.querySelector('dialog[open]') && !!{named('Manage Acme')}")


def test_one_the_host_manages_is_read_only(page):
    press(page, "View Warehouse")
    wait_for(page, f"{DIALOG}.includes('Managed by the host')")
    assert page.eval(f"!!{named('Copy callback URL')} && !!{named('Copy manifest')} && !{named('Edit')} && !{named('Delete')}")


# A page on plain http: no clipboard API, so the text goes through a selection. `window.copies` is whether the browser lets it.
PLAIN_HTTP = """
Object.defineProperty(navigator, 'clipboard', { value: undefined, configurable: true });
window.copied = []; window.copies = true;
document.execCommand = () => { if (window.copies) window.copied.push(document.activeElement.value); return window.copies; };
"""


def test_copying_works_on_plain_http_and_says_how_it_went(page):
    """The callback URL and the manifest (fetched on the click) are copied without a clipboard API; a copy the browser
    refuses is said, not passed over."""
    page.eval(PLAIN_HTTP)
    press(page, "View Warehouse")
    press(page, "Copy callback URL")
    wait_for(page, "window.copied.length === 1")
    assert page.eval("window.copied[0]").endswith("/api/integrations/warehouse/callback")
    press(page, "Copy manifest")
    wait_for(page, "window.copied.length === 2")
    assert json.loads(page.eval("window.copied[1]"))["id"] == "warehouse"
    said = "[...document.querySelectorAll('[aria-live]')].some((e) => e.textContent.includes(%s))"
    wait_for(page, said % json.dumps("Copied"))
    page.eval("window.copies = false")
    press(page, "Copy callback URL")
    wait_for(page, said % json.dumps("Couldn't copy"))
    assert page.eval("window.copied.length") == 2


def test_why_a_load_failed_is_in_view_on_a_phone(page):
    """The text area is taller than what a phone shows of the dialog above its keyboard: the reason is below it."""
    page.size(390, 500)
    wait_for(page, "innerWidth === 390")
    press(page, "Load a manifest")
    press(page, "Paste JSON")
    area = "document.querySelector('dialog[open] textarea')"
    wait_for(page, f"!!{area}")
    page.eval(f"{area}.focus()")
    page.cmd("Input.insertText", {"text": "[1]"})
    press(page, "Load manifest")
    wait_for(page, f"{DIALOG}.includes('must be a JSON object')")
    shown = page.eval(f"""(async () => {{
      const said = document.getElementById({area}.getAttribute('aria-describedby').split(' ').at(-1));
      await Promise.all(said.getAnimations().map((a) => a.finished));  // it slides in
      let pane = said.parentElement;
      while (getComputedStyle(pane).overflowY !== 'auto') pane = pane.parentElement;
      const [r, p] = [said, pane].map((e) => e.getBoundingClientRect());
      return {{ text: said.innerText, scrolls: pane.scrollHeight > pane.clientHeight, above: p.top - r.top, below: r.bottom - p.bottom }};
    }})()""")
    assert "must be a JSON object" in shown["text"] and shown["scrolls"], shown
    assert shown["above"] < 1 and shown["below"] < 1, shown
    assert page.eval(f"document.activeElement === {area}")


def test_a_projects_data_sources_lead_to_the_setup_of_what_the_hub_lacks(page, hub):
    """A provider nobody had installed was on the admin page alone: nobody else knew the hub could have it."""
    base = hub[0]
    page.eval(f"fetch('{base}api/projects', {{method: 'POST', headers: {{'Content-Type': 'application/json'}}, "
              "body: JSON.stringify({id: 'p1', name: 'P1'})}).then((r) => r.status)")
    page.cmd("Page.navigate", {"url": f"{base}p/p1/#sources"})
    text = "(document.querySelector('main, #root')?.innerText ?? '')"
    wait_for(page, f"{text}.includes('Not set up yet') && {text}.includes('Charles Schwab')")

    search = "document.querySelector('input[placeholder=\"Search sources and datasets\"]')"
    page.eval(f"{search}.focus()")
    page.cmd("Input.insertText", {"text": "stations"})
    wait_for(page, f"{text}.includes('climate.noaa_stations') && !{text}.includes('Charles Schwab')")
    press(page, "Preview climate.noaa_stations")  # its explorer, on the table itself; and Back is to the search
    wait_for(page, f"location.hash === '#sources/public_s3' && !!{named('climate')}")
    press(page, "All sources")
    wait_for(page, f"{search}?.value === 'stations'")

    page.eval(f"{search}.select()")
    page.cmd("Input.insertText", {"text": "globex"})
    link = "[...document.querySelectorAll('a')].find((a) => a.ariaLabel === 'Set up Globex')"
    wait_for(page, f"!!{link}")
    page.eval(f"{link}.click()")
    wait_for(page, f"location.pathname === '/admin' && {DIALOG}.includes('/api/integrations/globex/callback')")
    assert page.eval("location.search") == "?section=integrations"  # a reload does not open it again
