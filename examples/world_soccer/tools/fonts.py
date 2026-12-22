"""Makes views/every_match/font.css: the view's two typefaces, cut down and written into the stylesheet.

    uv run --with fonttools --with brotli python tools/fonts.py

A view may load nothing from another site, so its fonts travel with it.
Both are under the SIL Open Font License 1.1: Saira (Omnibus-Type) for
headlines and scores, Libre Franklin (Impallari Type) for reading.
"""

from __future__ import annotations

import base64
import io
import urllib.request
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

CDN = "https://cdn.jsdelivr.net/npm/"
OUT = Path(__file__).resolve().parent.parent / "views" / "every_match" / "font.css"
# Latin, with every accent a team or a city in the record has.
TEXT = "".join(chr(c) for c in [*range(0x20, 0x7F), *range(0xA0, 0x180), 0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2026, 0x2032, 0x2212])
FONTS = [
    ("Saira", "@fontsource-variable/saira@5.2.8/files/saira-latin{ext}-standard-normal.woff2", {"wdth": (50, 100), "wght": (400, 800)}, "50% 100%", "400 800"),
    ("Libre Franklin", "@fontsource-variable/libre-franklin@5.2.8/files/libre-franklin-latin{ext}-wght-normal.woff2", {"wght": (400, 700)}, "100%", "400 700"),
]


def cut(path: str, axes: dict[str, tuple[int, int]]) -> str:
    with urllib.request.urlopen(CDN + path, timeout=60) as r:
        font = TTFont(io.BytesIO(r.read()))
    options = subset.Options()
    options.flavor = "woff2"
    options.layout_features = ["kern", "liga", "tnum", "lnum", "mark", "ccmp"]
    cutter = subset.Subsetter(options)
    cutter.populate(text=TEXT)
    cutter.subset(font)
    # Read back in, so that the instancer sees only the glyphs that are left.
    small = io.BytesIO()
    font.save(small)
    font = instancer.instantiateVariableFont(TTFont(small), axes)
    font.flavor = "woff2"
    out = io.BytesIO()
    font.save(out)
    return base64.b64encode(out.getvalue()).decode("ascii")


def main() -> None:
    css = ["/* Saira (Omnibus-Type) and Libre Franklin (Impallari Type), SIL Open Font License 1.1. Made by tools/fonts.py. */"]
    for family, path, axes, stretch, weight in FONTS:
        for ext, unicode_range in (("", "U+0-FF,U+2000-206F,U+2212"), ("-ext", "U+100-17F")):
            data = cut(path.format(ext=ext), axes)
            print(family, ext or "latin", f"{len(data) / 1024:.0f} KiB")
            css.append(
                f'@font-face{{font-family:"{family}";font-style:normal;font-weight:{weight};font-stretch:{stretch};font-display:block;'
                f"unicode-range:{unicode_range};src:url(data:font/woff2;base64,{data})}}"
            )
    OUT.write_text("\n".join(css) + "\n", encoding="utf-8", newline="\n")


if __name__ == "__main__":
    main()
