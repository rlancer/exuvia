"""Makes the typefaces in views/drawn_by_cabs, cut down to the letters the view needs.

    uv run --with fonttools --with brotli python tools/fonts.py

A view may load nothing from another site, so its fonts travel with it.
They are Overpass and Overpass Mono (Delve Withrington, Dave Bailey, Thomas
Jockin and Red Hat), under the SIL Open Font License 1.1: an open redrawing of
Highway Gothic, the lettering of American road signs.
"""

from __future__ import annotations

import io
import urllib.request
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

CDN = "https://cdn.jsdelivr.net/npm/@fontsource-variable/"
OUT = Path(__file__).resolve().parent.parent / "views" / "drawn_by_cabs"
TEXT = "".join(chr(c) for c in [*range(0x20, 0x7F), 0xA0, 0xB7, 0xD7, 0xE9, 0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2026, 0x2192, 0x2212])
FONTS = {
    "overpass": ("overpass@5.3.1/files/overpass-latin-wght-normal.woff2", (400, 900)),
    "overpass-mono": ("overpass-mono@5.3.1/files/overpass-mono-latin-wght-normal.woff2", (400, 700)),
}


def cut(path: str, weights: tuple[int, int]) -> bytes:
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
    font = instancer.instantiateVariableFont(TTFont(small), {"wght": weights})
    font.flavor = "woff2"
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def main() -> None:
    for name, (path, weights) in FONTS.items():
        data = cut(path, weights)
        (OUT / f"{name}.woff2").write_bytes(data)
        print(f"{name}.woff2", f"{len(data) / 1024:.0f} KB")


if __name__ == "__main__":
    main()
