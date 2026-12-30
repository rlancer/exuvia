"""The hub's Admin → Secrets page keeps a key's lines, pasted or read from its file (#983: a one-line field dropped them).

Drives a real headless Chrome over CDP, named by EXUVIA_TEST_CHROME, against the built UI; skipped without them."""

import json

import pytest

from exuvia import render
from tests.test_integrations_page import named, press
from tests.test_render import PATIENCE, UI, Browser, chrome  # noqa: F401 - the fixture
from tests.test_workbench_page import serving, wait_for

pytestmark = pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")

PEM = "-----BEGIN PRIVATE KEY-----\nbWFkZSB1cA==\nbm90IGEga2V5\n-----END PRIVATE KEY-----\n"


def field(label):
    return ("[...document.querySelectorAll('dialog[open] :is(input, textarea)')]"
            f".find((e) => [...e.labels].some((l) => l.innerText.includes({json.dumps(label)})))")


def paste(page, label, text):
    wait_for(page, f"!!{field(label)}")
    page.eval(f"((e) => {{ e.focus(); e.select(); }})({field(label)})")
    page.cmd("Input.insertText", {"text": text})


def choose(page, path):
    found = page.cmd("Runtime.evaluate", {"expression": "document.querySelector('dialog[open] input[type=file]')"})
    page.cmd("DOM.setFileInputFiles", {"files": [str(path)], "objectId": found["result"]["objectId"]})


def test_a_key_keeps_its_lines_pasted_or_from_its_file(chrome, tmp_path, monkeypatch):  # noqa: F811 - the fixture
    from exuvia.server import create_hub_app

    for name in ("EXUVIA_API_TOKEN", "EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_USERS"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(render, "CONNECT_TIMEOUT", PATIENCE)
    apps = []

    def app(root):
        apps.append(create_hub_app(root))
        return apps[0]

    def saved():
        hub = apps[0].state.hub
        return {r["name"]: hub.keyring.open(r["value"]) for r in hub.resources.db.query("select name, value from hub_resources")}

    root = tmp_path / "hub"
    root.mkdir()
    with serving(root, app) as url, Browser(chrome) as b:
        page = render._Page(b, 1280, 900, 1)
        page.cmd("Page.navigate", {"url": f"{url}admin?section=secrets"})

        press(page, "New secret")
        paste(page, "Name", "PASTED_KEY")
        paste(page, "Secret value", PEM)
        press(page, "Create")
        wait_for(page, "!document.querySelector('dialog[open]')")
        assert saved() == {"PASTED_KEY": PEM}

        press(page, "New secret")
        paste(page, "Name", "LOADED_KEY")
        (tmp_path / "binary.key").write_bytes(b"\x00\xff\x00")
        choose(page, tmp_path / "binary.key")
        wait_for(page, "document.querySelector('dialog[open]').innerText.includes('binary.key is not a text file')")
        assert page.eval(f"{field('Secret value')}.value") == ""
        (tmp_path / "signing.pem").write_text(PEM.replace("\n", "\r\n"), newline="")  # as Windows writes it
        choose(page, tmp_path / "signing.pem")
        wait_for(page, f"{field('Secret value')}.value.includes('PRIVATE KEY')")
        # What a screen reader was told stays a moment longer than what is on the page.
        wait_for(page, "!document.querySelector('dialog[open]').innerText.includes('not a text file')")
        press(page, "Create")
        wait_for(page, f"!document.querySelector('dialog[open]') && !!{named('New secret')}")
        page.close()
        assert saved() == {"PASTED_KEY": PEM, "LOADED_KEY": PEM}
