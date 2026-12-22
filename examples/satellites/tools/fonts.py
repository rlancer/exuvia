"""Makes the typeface in views/since_sputnik, cut down to the letters the view needs.

    uv run --with fonttools --with brotli python tools/fonts.py

A view may load nothing from another site, so its font travels with it.
It is Jost (indestructible type*), under the SIL Open Font License 1.1: a cousin
of Futura, the face on the plaque that Apollo 11 left on the Moon.
"""

from __future__ import annotations

import io
import urllib.request
from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont
from fontTools.varLib import instancer

CDN = "https://cdn.jsdelivr.net/npm/"
OUT = Path(__file__).resolve().parent.parent / "views" / "since_sputnik"
# Latin, with every accent a name in the catalog has.
TEXT = "".join(chr(c) for c in [*range(0x20, 0x7F), *range(0xA0, 0x180), 0x2013, 0x2014, 0x2018, 0x2019, 0x201C, 0x201D, 0x2026, 0x2032, 0x2212])
FONT = "@fontsource-variable/jost@5.2.8/files/jost-latin{ext}-wght-normal.woff2"


def cut(path: str) -> bytes:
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
    font = instancer.instantiateVariableFont(TTFont(small), {"wght": (400, 700)})
    font.flavor = "woff2"
    out = io.BytesIO()
    font.save(out)
    return out.getvalue()


def main() -> None:
    for ext in ("", "-ext"):
        data = cut(FONT.format(ext=ext))
        (OUT / f"jost{ext}.woff2").write_bytes(data)
        print(f"jost{ext}.woff2", f"{len(data) / 1024:.0f} KB")


if __name__ == "__main__":
    main()
