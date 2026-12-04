"""End-to-end test of what a node emails, pictures and all, through real parts.

A hub with sign-in on (``EXUVIA_AUTH=headers``), a headless Chrome
(``chromedp/headless-shell``) it draws pictures with over CDP, and a mail
catcher (Mailpit) it sends to over SMTP. The markets project gets one more
node, which emails a chart (drawn by the browser: the image has no
vl-convert) and the vol_board view with ``picture=True``. The node is run
over the API as a signed-in person, so the hub sends its ``[test]`` copy to
them, and the test reads the message back from Mailpit's API:

* one message, to that person, with the view's picture (1184 pixels wide,
  twice 592, and taller than the browser's window: the whole view) and the
  chart as inline PNGs that its HTML shows by ``cid:``;
* the run's log says what was emailed;
* the share link the hub gave the browser for the picture is gone again.

Run it at your discretion; CI does not, except by hand (the "E2E: email"
workflow)::

    python tests/e2e/email_e2e.py              # or: mise run e2e-email
    E2E_LOCAL=1 python tests/e2e/email_e2e.py  # the hub from this checkout (uv run), no image build

Environment (and those of container_e2e.py: CONTAINER_ENGINE, E2E_IMAGE,
E2E_SKIP_BUILD, E2E_RUN_TIMEOUT):

    E2E_LOCAL          1: run `exuvia hub` from this checkout instead of the image
    E2E_BROWSER_IMAGE  the browser (default: the one deploy/compose.yaml names)
    E2E_MAIL_IMAGE     the mail catcher (default: axllent/mailpit, pinned)
    E2E_OUT            a folder to keep the email in (email.eml), to open in a mail app

The browser and the mail catcher always run in containers; everything the
test starts is removed afterwards, and the hub's log printed when a step fails.
Not collected by ``pytest`` (no ``test_`` prefix).
"""

from __future__ import annotations

import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path
from typing import Any

sys.path.insert(0, str(Path(__file__).parent))
from container_e2e import (
    CONTAINER_PORT,
    REPO,
    RUN_TIMEOUT,
    TEMPLATES_DIR,
    Http,
    check,
    engine,
    log,
    sh,
    template_tar,
    wait_healthy,
)

BROWSER_IMAGE = os.environ.get("E2E_BROWSER_IMAGE", "chromedp/headless-shell:159.0.8154.59")
MAIL_IMAGE = os.environ.get("E2E_MAIL_IMAGE", "axllent/mailpit:v1.34.1")
ME = "ann@example.com"
WIDTH = 592  # mail.CONTENT_WIDTH

EMAILER = '''
"""Emails the sector summary: a chart of it, and the vol board as a picture."""
import sys

import exuvia


@exuvia.node()
def email_report(sector_summary):
    sys.modules["vl_convert"] = None  # as where it is not installed: the browser draws the chart
    chart = exuvia.chart(sector_summary, {
        "mark": "bar",
        "encoding": {
            "x": {"field": "sector", "type": "nominal", "sort": "-y"},
            "y": {"field": "avg_vol", "type": "quantitative"},
        },
    }, alt="Average vol by sector")
    exuvia.email(
        "desk@example.com", "E2E vol report",
        f"# Vol by sector\\n\\n{chart}\\n\\n" + exuvia.table(sector_summary),
        view="vol_board", picture=True,
    )
    return sector_summary
'''


class SignedIn(Http):
    """Requests as the person the sign-in proxy says they are."""

    def request(self, method: str, path: str, body: Any = None, timeout: float = 30):
        import urllib.error
        import urllib.request

        data = json.dumps(body).encode() if body is not None else None
        req = urllib.request.Request(self.base + path, data=data, method=method)
        if data is not None:
            req.add_header("Content-Type", "application/json")
        req.add_header("X-Forwarded-User", "ann")
        req.add_header("X-Forwarded-Email", ME)
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.status, dict(r.headers), r.read()
        except urllib.error.HTTPError as e:
            return e.code, dict(e.headers), e.read()


def published(eng: str, name: str, port: int) -> int:
    out = sh(eng, "port", name, f"{port}/tcp", capture=True)
    for line in out.splitlines():
        if line.strip():
            return int(line.strip().rsplit(":", 1)[1])
    raise RuntimeError(f"no host port published for {name}:{port}")


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def png_size(data: bytes) -> tuple[int, int]:
    check(data[:8] == b"\x89PNG\r\n\x1a\n", "the picture is a PNG")
    return struct.unpack(">II", data[16:24])


def wait_for_mail(mail: Http, timeout: float = 120) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        listing = mail.json("GET", "/api/v1/messages")
        if listing.get("messages"):
            check(len(listing["messages"]) == 1, "one email arrived", [m.get("Subject") for m in listing["messages"]])
            return mail.json("GET", f"/api/v1/message/{listing['messages'][0]['ID']}")
        time.sleep(2)
    raise AssertionError(f"no email arrived within {timeout:.0f}s")


def exercise(hub: Http, mail: Http) -> None:
    created = hub.json("POST", "/api/projects", {"id": "desk", "template": "markets"})
    check(created["id"] == "desk", "the markets project is created, signed in", created)
    api = "/p/desk/api"
    hub.json("PUT", f"{api}/nodes/email_report", {"source": EMAILER.lstrip(), "kind": "python"})
    run = hub.json("POST", f"{api}/nodes/email_report/run", {"wait": RUN_TIMEOUT}, timeout=RUN_TIMEOUT + 30)
    check(run["ok"] is True, "the emailing node and its upstream run", run)

    msg = wait_for_mail(mail)
    to = [a["Address"] for a in msg.get("To") or []]
    check(to == [ME] and msg["Subject"] == "[test] E2E vol report", "a test copy, to whoever ran it", (to, msg["Subject"]))
    inline = [p for p in msg.get("Inline") or [] if p.get("ContentType") == "image/png"]
    check(len(inline) == 2 and not msg.get("Attachments"), "two inline pictures, no attachments",
          [(p.get("FileName"), p.get("ContentType")) for p in msg.get("Inline") or []])
    html = msg["HTML"]
    for p in inline:
        check(f'cid:{p["ContentID"]}' in html, f"the HTML shows {p['ContentID']}")
    sizes = {}
    for p in inline:
        status, _, raw = mail.request("GET", f"/api/v1/message/{msg['ID']}/part/{p['PartID']}")
        check(status == 200, f"part {p['PartID']} is readable", status)
        sizes[p["ContentID"]] = png_size(raw)
    view = next(cid for cid in sizes if f'cid:{cid}" alt="Volatility board"' in html)
    chart = next(cid for cid in sizes if cid != view)
    check(sizes[view][0] == 2 * WIDTH and sizes[view][1] > 2 * 800, "the view, whole: 592 wide at 2x, taller than a window", sizes[view])
    check(sizes[chart][0] == 2 * WIDTH, "the chart, drawn by the browser, as wide as the email at 2x", sizes[chart])
    check('alt="Average vol by sector"' in html and "Vol by sector" in msg.get("Text", ""), "the chart's words and the text", None)

    runs = hub.json("GET", f"{api}/nodes/email_report/runs")
    runs = runs.get("runs", runs) if isinstance(runs, dict) else runs
    log_text = hub.json("GET", f"{api}/runs/{runs[0]['id']}").get("log", "")
    check(f'emailed "[test] E2E vol report" to {ME}' in log_text, "the run's log says what was emailed", log_text[-2000:])
    check("no picture" not in log_text and "not drawn" not in log_text, "the log reports no picture missing", log_text[-2000:])

    out = os.environ.get("E2E_OUT")
    if out:
        Path(out).mkdir(parents=True, exist_ok=True)
        _, _, raw = mail.request("GET", f"/api/v1/message/{msg['ID']}/raw")
        (Path(out) / "email.eml").write_bytes(raw)
        log(f"the email is in {Path(out) / 'email.eml'}")

    sharing = hub.json("GET", "/api/projects/desk/sharing")
    check(sharing.get("links") == [], "the browser's share link was revoked", sharing.get("links"))


def hub_env(render_url: str, source_url: str, smtp: str) -> dict[str, str]:
    return {
        "EXUVIA_AUTH": "headers",
        "EXUVIA_ADMINS": ME,
        "EXUVIA_SCHEDULER": "external",
        "EXUVIA_SMTP_URL": smtp,
        "EXUVIA_MAIL_FROM": "exuvia <exuvia@example.com>",
        "EXUVIA_PUBLIC_URL": source_url,
        "EXUVIA_RENDER_URL": render_url,
        "EXUVIA_RENDER_SOURCE_URL": source_url,
    }


def run() -> bool:
    eng = engine()
    tag = uuid.uuid4().hex[:8]
    net, browser, mailer, hub_name = f"exuvia-e2e-{tag}", f"browser-{tag}", f"mail-{tag}", f"hub-{tag}"
    local = os.environ.get("E2E_LOCAL") == "1"
    image = os.environ.get("E2E_IMAGE", "exuvia:e2e")
    proc: subprocess.Popen[bytes] | None = None
    hub_log = Path(tempfile.mkdtemp(prefix="exuvia-e2e-")) / "hub.log"
    started: list[str] = []
    ok = False
    try:
        if not local and os.environ.get("E2E_SKIP_BUILD") != "1":
            log(f"building {image}")
            sh(eng, "build", "-t", image, str(REPO))
        sh(eng, "network", "create", net, capture=True)
        # The browser reaches a hub on this machine as host.docker.internal.
        sh(eng, "run", "-d", "--name", mailer, "--network", net, "--network-alias", "mail",
           "-p", "127.0.0.1::8025", "-p", "127.0.0.1::1025", MAIL_IMAGE, capture=True)
        started.append(mailer)
        sh(eng, "run", "-d", "--name", browser, "--network", net, "--network-alias", "browser",
           "--add-host", "host.docker.internal:host-gateway", "-p", "127.0.0.1::9222", BROWSER_IMAGE, capture=True)
        started.append(browser)
        mail = Http(f"http://127.0.0.1:{published(eng, mailer, 8025)}")
        wait_mail = time.monotonic() + 60
        while time.monotonic() < wait_mail:
            try:
                mail.json("GET", "/api/v1/messages")
                break
            except (OSError, AssertionError):
                time.sleep(1)
        log(f"browser {BROWSER_IMAGE}, mail catcher {MAIL_IMAGE}")

        if local:
            port = free_port()
            env = {**os.environ, **hub_env(
                f"http://127.0.0.1:{published(eng, browser, 9222)}",
                f"http://host.docker.internal:{port}",
                f"smtp://127.0.0.1:{published(eng, mailer, 1025)}",
            )}
            data, templates = Path(tempfile.mkdtemp(prefix="exuvia-e2e-hub-")), Path(tempfile.mkdtemp(prefix="exuvia-e2e-tpl-"))
            (templates / "markets").symlink_to(REPO / "examples" / "markets")
            proc = subprocess.Popen(
                ["uv", "run", "exuvia", "hub", str(data), "--host", "0.0.0.0", "--port", str(port), "--templates", str(templates)],
                cwd=REPO, env=env, stdout=hub_log.open("wb"), stderr=subprocess.STDOUT,
            )
            hub = SignedIn(f"http://127.0.0.1:{port}")
            wait_healthy(hub, lambda: proc is not None and proc.poll() is None)
        else:
            args = [eng, "run", "-d", "--name", hub_name, "--network", net, "--network-alias", "hub",
                    "-p", f"127.0.0.1::{CONTAINER_PORT}"]
            for k, v in hub_env("http://browser:9222", f"http://hub:{CONTAINER_PORT}", "smtp://mail:1025").items():
                args += ["-e", f"{k}={v}"]
            sh(*args, image, "exuvia", "hub", "/data", "--host", "0.0.0.0", "--port", str(CONTAINER_PORT),
               "--templates", TEMPLATES_DIR, capture=True)
            started.append(hub_name)
            sh(eng, "exec", "-i", hub_name, "sh", "-c", f"mkdir -p {TEMPLATES_DIR} && tar -xf - -C {TEMPLATES_DIR}",
               stdin=template_tar())
            hub = SignedIn(f"http://127.0.0.1:{published(eng, hub_name, CONTAINER_PORT)}")
            wait_healthy(hub)
        log(f"hub at {hub.base} ({'this checkout' if local else image})")
        exercise(hub, mail)
        ok = True
    except Exception as e:  # noqa: BLE001 -- report any failure, then clean up
        log(f"FAILED: {type(e).__name__}: {e}")
    finally:
        if not ok:
            log("hub log:")
            if local:
                print(hub_log.read_text(errors="replace")[-8000:] if hub_log.exists() else "(none)")
            else:
                sh(eng, "logs", hub_name, check=False)
        if proc is not None:
            proc.terminate()
            try:
                proc.wait(10)
            except subprocess.TimeoutExpired:
                proc.kill()
        for name in started:
            sh(eng, "rm", "-f", name, check=False, capture=True)
        sh(eng, "network", "rm", net, check=False, capture=True)
    return ok


def main() -> int:
    ok = run()
    log("PASSED" if ok else "FAILED")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
