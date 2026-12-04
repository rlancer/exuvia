"""See what a node's email looks like, as the mail apps it goes to would show it.

    uv run --extra charts --with playwright scripts/email_preview.py OUT_DIR [--view-png FILE]

Builds sample emails the way a run sends them (exuvia.email through
mail.node_email and mail.message): a daily report with a table, a line chart
and a bar chart; a short alert; and, with ``--view-png``, a picture of a
view (a screenshot of the view as an app). Each is written as ``.eml`` (open
it in a mail app, or send it to a real inbox) and drawn by Chromium in the
ways the apps differ:

* ``desktop``: as Apple Mail, Gmail on the web and Outlook on the web show
  it (inline styles, a 1024 pixel window).
* ``phone``: a 390 pixel screen (the Gmail and Apple Mail apps).
* ``outlook``: an approximation of Outlook on Windows, which lays out with
  Word: its ``<!--[if mso]>`` markup made live, and the CSS Word ignores
  (rounded corners, max-width, margins, a link's padding) taken out.
* ``dark``: the colours inverted as the Gmail apps and Outlook do in dark
  mode, pictures left as they are.
* ``blocked``: pictures not loaded (Outlook's default for a new sender), so
  their words show.

These are approximations from one engine. For the real thing, the ``.eml``
goes to a test inbox, or to a paid preview service (Litmus, Email on Acid).

Playwright's own Chromium is used, or the one ``CHROMIUM`` names.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import sys
from pathlib import Path

import pandas as pd

import exuvia
from exuvia import mail


def samples(view_png: Path | None) -> list[tuple[str, dict, str]]:
    """(file stem, email as a run reports it, node) of each sample."""
    exuvia._runtime = None
    days = pd.date_range("2026-11-02", periods=30, freq="D")
    pnl = pd.DataFrame({"day": days, "pnl": [((i * 37) % 23 - 9) * 1.7 + i * 0.6 for i in range(30)]})
    pnl["cumulative"] = pnl["pnl"].cumsum()
    desks = pd.DataFrame({
        "desk": ["Rates", "FX", "Credit", "Equities", "Commodities"],
        "pnl_mm": [12.48, -3.05, 7.25, 4.1, -1.2],
        "var_mm": [3.2, 1.1, 2.4, 2.9, 1.7],
        "trades": [412, 1290, 233, 877, 95],
    })
    line = exuvia.chart(pnl, {
        "title": "Cumulative P&L, last 30 days ($mm)",
        "mark": {"type": "line", "point": True},
        "encoding": {
            "x": {"field": "day", "type": "temporal", "title": None},
            "y": {"field": "cumulative", "type": "quantitative", "title": "$mm"},
        },
    })
    bar = exuvia.chart(desks, {
        "title": "P&L by desk today ($mm)",
        "mark": "bar",
        "encoding": {
            "x": {"field": "desk", "type": "nominal", "sort": "-y", "title": None},
            "y": {"field": "pnl_mm", "type": "quantitative", "title": "$mm"},
            "color": {"condition": {"test": "datum.pnl_mm < 0", "value": "#cf222e"}, "value": "#1a7f37"},
        },
    }, height=180)
    report = (
        "# Daily P&L: Tuesday 1 December\n\n"
        "Total **+19.6mm**, the best day this month. Rates led on the curve trade; "
        "FX gave back part of last week's gain.\n\n"
        f"{line}\n\n## By desk\n\n{bar}\n\n{exuvia.table(desks)}\n\n"
        "See [[view:pnl_board]] for positions, and [[node:desk_pnl|how this is computed]]."
    )
    alert = (
        "**Credit VaR is above its limit**: 2.4mm against 2.0mm, at 14:05.\n\n"
        "- Largest contributor: CDX IG 5y, 1.1mm\n- Limit set in [[doc:risk_limits]]\n\n"
        "> Reply-all is off; talk to the desk head."
    )
    out = [
        ("daily_report", mail.compose("desk@example.com", "Daily P&L 2026-12-01", report, view="pnl_board"), "desk_pnl"),
        ("alert", mail.compose("risk@example.com", "Credit VaR above limit", alert), "risk_check"),
    ]
    if view_png:
        shot = exuvia.image(view_png.read_bytes(), alt="Volatility board", width=mail.CONTENT_WIDTH)
        text = (
            "# Volatility board, 2026-12-01\n\nThe board as it was when the run finished.\n\n"
            f"{shot}\n\nStaples has the highest 20-day vol (45.3%)."
        )
        out.append(("view", mail.compose("desk@example.com", "Volatility board", text, view="pnl_board"), "rolling_vol"))
    return out


def build(out: Path, view_png: Path | None) -> list[Path]:
    """Write each sample as .eml, and as .html with its pictures as files beside it."""
    from email.policy import SMTP

    r = mail.Relay("smtp", "localhost", 25, None, None, "exuvia <exuvia@example.com>")
    pages = []
    for stem, raw, node in samples(view_png):
        [e] = mail.clean([raw])
        subject, plain, html = mail.node_email(
            e, project="desk", node=node, trigger="schedule", params={"as_of": "2026-12-01"},
            ui="https://exuvia.example.com/p/desk/", views={"pnl_board": "P&L board"},
        )
        inline = [(f"{i['id']}@exuvia", i["type"], i["data"]) for i in e["images"]]
        msg = mail.message(r, e["to"], subject, plain, html=html, inline=inline)
        (out / f"{stem}.eml").write_bytes(msg.as_bytes(policy=SMTP))
        for cid, mime, data in inline:
            name = f"{stem}-{cid.partition('@')[0]}.{mime.rpartition('/')[2]}"
            (out / name).write_bytes(data)
            html = html.replace(f"cid:{cid}", name)
        page = out / f"{stem}.html"
        page.write_text(html, encoding="utf-8")
        pages.append(page)
        print(f"{stem}: {len(html.encode()):,} bytes of HTML, {len(msg.as_bytes()):,} bytes in all", file=sys.stderr)
    return pages


WORD_IGNORES = re.compile(r"(?:border-radius|max-width|margin(?:-[a-z]+)?|opacity):[^;\"]*;?")


def as_outlook(html: str) -> str:
    """Roughly what Word's engine lays out: its conditional markup, and not the CSS it ignores."""
    html = html.replace("<!--[if mso]>", "").replace("<![endif]-->", "")
    html = re.sub(r'style="([^"]*)"', lambda m: f'style="{WORD_IGNORES.sub("", m.group(1))}"', html)
    return re.sub(r"(<a [^>]*style=\"[^\"]*)padding:[^;\"]*;?", r"\1", html)


DARK = (
    "<style>html{filter:invert(1) hue-rotate(180deg);background:#fff}"
    "img{filter:invert(1) hue-rotate(180deg)}</style>"
)
VARIANTS = {
    "desktop": {"width": 1024},
    "phone": {"width": 390, "scale": 3},
    "outlook": {"width": 1024, "html": as_outlook},
    "dark": {"width": 390, "scale": 3, "html": lambda h: h.replace("</head>", DARK + "</head>")},
    "blocked": {"width": 1024, "block": True},
}


def shoot(pages: list[Path], out: Path) -> list[Path]:
    from playwright.sync_api import sync_playwright

    shots = []
    with sync_playwright() as pw:
        exe = os.environ.get("CHROMIUM")
        browser = pw.chromium.launch(**({"executable_path": exe} if exe else {}))
        for page_file in pages:
            source = page_file.read_text(encoding="utf-8")
            for name, v in VARIANTS.items():
                variant = out / f"{page_file.stem}.{name}.html"
                variant.write_text(v.get("html", lambda h: h)(source), encoding="utf-8")
                page = browser.new_page(viewport={"width": v["width"], "height": 600}, device_scale_factor=v.get("scale", 1))
                if v.get("block"):
                    page.route(re.compile(r".*\.(png|jpe?g|gif)$"), lambda route: route.abort())
                page.goto(variant.resolve().as_uri())
                page.wait_for_load_state("networkidle")
                shot = out / f"{page_file.stem}.{name}.png"
                page.screenshot(path=str(shot), full_page=True)
                page.close()
                variant.unlink()
                shots.append(shot)
        browser.close()
    return shots


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("out", type=Path)
    ap.add_argument("--view-png", type=Path, help="a screenshot of a view, to send as a picture")
    ap.add_argument("--no-shots", action="store_true", help="write the emails, without Chromium")
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    pages = build(args.out, args.view_png)
    shots = [] if args.no_shots else shoot(pages, args.out)
    print(json.dumps({"emails": [str(p.with_suffix(".eml")) for p in pages], "shots": [str(s) for s in shots]}, indent=1))


if __name__ == "__main__":
    main()
