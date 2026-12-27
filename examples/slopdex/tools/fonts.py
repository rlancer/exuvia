"""Makes the typefaces in views/this_year_in_slop, cut down to the letters the view needs.

    uv run --with fonttools --with brotli python tools/fonts.py

A view may load nothing from another site, so its fonts travel with it. They are
Bowlby One (Vernon Adams) and Hanken Grotesk (Alfredo Marco Pradil), both under
the SIL Open Font License 1.1.
"""

from __future__ import annotations

import io
import urllib.request
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont

CDN = "https://cdn.jsdelivr.net/npm/"
OUT = Path(__file__).resolve().parent.parent / "views" / "this_year_in_slop"
TEXT = "".join(chr(c) for c in [*range(0x20, 0x7F), *range(0xA0, 0x100), 0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2026, 0x2212])
FONTS = {
    "bowlby": "@fontsource/bowlby-one@6.0.0/files/bowlby-one-latin-400-normal.woff2",
    "hanken": "@fontsource-variable/hanken-grotesk@6.0.1/files/hanken-grotesk-latin-wght-normal.woff2",
}


def cut(path: str) -> bytes:
    with urllib.request.urlopen(CDN + path, timeout=60) as r:
        font = TTFont(io.BytesIO(r.read()))
    options = subset.Options()
    options.flavor = "woff2"
    options.layout_features = ["kern", "liga", "tnum", "lnum", "mark", "ccmp"]
    cutter = subset.Subsetter(options)
    cutter.populate(text=TEXT)
    cutter.subset(font)
    font.flavor = "woff2"
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def main() -> None:
    for name, path in FONTS.items():
        data = cut(path)
        (OUT / f"{name}.woff2").write_bytes(data)
        print(f"{name}.woff2", f"{len(data) / 1024:.0f} KB")


if __name__ == "__main__":
    main()
