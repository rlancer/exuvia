"""Adds to a published Slopdex what a view can't make: a page with a picture for each project with 1,000 stars or more or an award, the README badges, and the snout as the tab's icon.

    uv run --with pillow python examples/slopdex/tools/pages.py <project> <published folder> [address]

A link to `p/<owner>/<name>/` shows the project's own picture where it is
shared, and leads to the project in the Slopdex. The address is the one the
folder is served at: without it the pages have no picture, because a site
fetches that by its whole address.
"""

from __future__ import annotations

import html
import json
import re
import shutil
import sys
from concurrent.futures import ProcessPoolExecutor
from functools import lru_cache
from pathlib import Path
from urllib.parse import quote

VIEW = Path(__file__).resolve().parent.parent / "views" / "this_year_in_slop"
STARS = 1000  # OWN_PAGE in the view's data.ts
NAME = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9._-]+")
INK, PIG, WHITE, SCREEN, GOLD = "#2b0b22", "#ffaccd", "#ffffff", "#c6ff4a", "#ffc933"
# The snout of the page's own mark (Snout in Pig.tsx), on a square.
ICON = "data:image/svg+xml," + quote(
    "<svg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 40 40'><rect width='40' height='40' rx='9' fill='#ffaccd'/>"
    "<ellipse cx='20' cy='20' rx='16.5' ry='13' fill='#f4699f' stroke='#2b0b22' stroke-width='3.4'/>"
    "<ellipse cx='14' cy='20' rx='2.8' ry='4.6' fill='#2b0b22'/><ellipse cx='26' cy='20' rx='2.8' ry='4.6' fill='#2b0b22'/></svg>",
    safe="/:='<> ",
).replace("<", "%3C").replace(">", "%3E")
# What card.png shows, for somebody who can't see it: change it with the picture.
SHOWS = "The Sloppies 2026. Made with agents. Judged by a pig. Beside the words, the film of the ceremony: a pig and an old computer, both in dinner jackets, on a stage."
BADGES = ("ai-built", "ai-heavy", "sloppy-diamond", "sloppy-winner", "sloppy-runner-up")


def awards() -> dict[str, str]:
    """What each project won at The Sloppies, from the view's awards.json."""
    picks = json.loads((VIEW / "awards.json").read_text(encoding="utf-8"))
    won = {picks["top"]["repo"]: picks["top"]["award"]}
    for c in picks["categories"]:
        won[c["winner"]["repo"]] = f"Winner, {c['name']}"
        won |= {r["repo"]: f"Runner-up, {c['name']}" for r in c["runners"]}
    return {repo: f"{award} · The Sloppies {picks['year']}" for repo, award in won.items()}


PAGE = """<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{title}</title>
<meta name="description" content="{about}">
<link rel="icon" href="{icon}">
<meta property="og:type" content="website">
<meta property="og:site_name" content="Slopdex">
<meta property="og:title" content="{title}">
<meta property="og:description" content="{about}">
{picture}<meta http-equiv="refresh" content="0; url=../../../#project={repo}">
</head>
<body><p><a href="../../../#project={repo}">{repo} in the Slopdex</a></p></body>
</html>
"""
PICTURE = """<meta property="og:url" content="{address}">
<link rel="canonical" href="{address}">
<meta property="og:image" content="{address}card.png">
<meta property="og:image:width" content="1200">
<meta property="og:image:height" content="630">
<meta property="og:image:alt" content="{title}">
<meta name="twitter:card" content="summary_large_image">
"""


def page(p: dict, base: str | None) -> str:
    """The page of one project. Its description is a stranger's words, so everything is escaped."""
    title = html.escape(f"{p['repo']}: {p['award']}" if p.get("award") else f"{p['repo']} in the Slopdex")
    about = html.escape(p["about"] or f"{'AI-built' if p['built'] else 'AI-heavy'}, with {p['stars']:,} stars.")
    picture = PICTURE.format(address=html.escape(f"{base}p/{p['repo']}/"), title=title) if base else ""
    return PAGE.format(title=title, about=about, repo=html.escape(p["repo"]), picture=picture, icon=ICON)


def front(text: str) -> str:
    """The front page as it was published, with what `publish-view` can't be told: its icon, whose it is and what its picture shows."""
    text, icons = re.subn(r'<link rel="icon" href="[^"]*">', lambda _: f'<link rel="icon" href="{ICON}">\n<meta property="og:site_name" content="The Sloppies">', text, count=1)
    text, alts = re.subn(r'(<meta property="og:image:alt" content=")[^"]*', lambda m: m[1] + html.escape(SHOWS), text, count=1)
    if not icons or (not alts and "og:image" in text):
        raise SystemExit("index.html has no icon, or a picture without words: has publish-view changed its tags?")
    return text


@lru_cache(maxsize=None)
def _font(name: str, size: int, weight: int | None = None):
    from PIL import ImageFont

    font = ImageFont.truetype(str(VIEW / f"{name}.woff2"), size)
    if weight:
        font.set_variation_by_axes([weight])
    return font


def card(p: dict, to: Path) -> None:
    """The picture, 1200 x 630. Without the description: it can be in any script, and the typeface has one."""
    from PIL import Image, ImageDraw

    def fit(text: str, size: int, width: int):
        while (font := _font("bowlby", size)).getlength(text) > width and size > 24:
            size -= 2
        return font

    image = Image.new("RGB", (1200, 630), PIG)
    d = ImageDraw.Draw(image)
    owner, name = p["repo"].split("/")
    d.ellipse((60, 46, 116, 90), fill="#f4699f", outline=INK, width=5)
    for x in (78, 98):
        d.ellipse((x - 4, 60, x + 4, 76), fill=INK)
    d.text((132, 68), "Slopdex", font=_font("bowlby", 34), fill=INK, anchor="lm")
    if p.get("award"):
        font = _font("hanken", 30, 700)
        d.rounded_rectangle((1140 - font.getlength(p["award"]) - 48, 42, 1140, 94), 26, fill=GOLD, outline=INK, width=4)
        d.text((1116, 68), p["award"], font=font, fill=INK, anchor="rm")
    d.text((60, 176), f"{owner}/", font=_font("hanken", 38, 600), fill=INK, anchor="ls")
    d.text((60, 268), name, font=fit(name, 92, 1080), fill=INK, anchor="ls")
    label = "AI-built" if p["built"] else "AI-heavy"
    d.rounded_rectangle((60, 316, 1140, 432), 22, fill=INK)
    d.text((92, 374), label, font=_font("bowlby", 44), fill=SCREEN, anchor="lm")
    agents = " and ".join(p["agents"].rsplit(", ", 1)) if p["agents"] else ""
    tracks = f"{p['marked_pct']}% of recent commits marked" + (f" · {agents}" if agents else "")
    small = next(f for size in range(32, 0, -1) if (f := _font("hanken", size, 600)).getlength(tracks) <= 730)
    d.text((1108, 374), tracks, font=small, fill=WHITE, anchor="rm")
    facts = [(f"{p['stars']:,}", "stars"), (f"{p['first_month']:,}", "commits in its first month"), (p["created"][:4], "born")]
    for x, (n, what) in zip((60, 430, 900), facts, strict=True):
        d.text((x, 530), n, font=_font("bowlby", 60), fill=INK, anchor="ls")
        d.text((x, 576), what, font=_font("hanken", 30, 600), fill=INK, anchor="ls")
    image.quantize(64, method=Image.Quantize.FASTOCTREE, dither=Image.Dither.NONE).save(to, compress_level=6)


def make(job: tuple[dict, Path, str | None]) -> None:
    p, out, base = job
    folder = out / "p" / p["repo"]
    folder.mkdir(parents=True, exist_ok=True)
    (folder / "index.html").write_text(page(p, base), encoding="utf-8")
    if base:
        card(p, folder / "card.png")


def main(project: Path, out: Path, base: str | None) -> None:
    import pyarrow as pa

    from exuvia.workspace import Workspace

    ws = Workspace(project)
    try:
        sql = "select repo, built, stars, agents, marked_pct, first_month, created, about from specimens"
        projects = pa.ipc.open_stream(b"".join(ws.query_arrow(sql))).read_all().to_pylist()
    finally:
        ws.store.close()
    won = awards()
    projects = [p | {"award": won.get(p["repo"])} for p in projects if NAME.fullmatch(p["repo"]) and (p["stars"] >= STARS or p["repo"] in won)]
    shutil.rmtree(out / "p", ignore_errors=True)
    with ProcessPoolExecutor() as pool:
        list(pool.map(make, [(p, out, base) for p in projects], chunksize=20))
    index = out / "index.html"
    if "og:site_name" not in (text := index.read_text(encoding="utf-8")):
        index.write_text(front(text), encoding="utf-8")
    (out / "badge").mkdir(exist_ok=True)
    for label in BADGES:
        shutil.copyfile(VIEW / f"{label}.svg", out / "badge" / f"{label}.svg")
    print(f"{len(projects)} projects with a page of their own, and the badges")


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve(), sys.argv[3] if len(sys.argv) > 3 and sys.argv[3] else None)
