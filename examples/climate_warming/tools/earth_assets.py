"""Makes the two binary assets of views/living_planet, as text files a view can hold.

    uv run --with pillow --with numpy --with fonttools --with brotli python tools/earth_assets.py

* ``earth.json``: one greyscale WebP of three 2048 x 1024 maps stacked top to
  bottom, as a data URL: elevation, city lights, land mask. The view unpacks
  them into the channels of one texture.
  Elevation and lights: NASA Visible Earth (public domain), as packaged by
  three-globe. Coastline: Natural Earth 1:50m (public domain), as packaged by
  world-atlas.
* ``font.css``: Archivo (SIL Open Font License 1.1), cut to the characters the
  view uses.

None of it changes with the climate, so it is made once and committed rather
than fetched by a node on every run.
"""

from __future__ import annotations

import base64
import io
import json
import urllib.request
from pathlib import Path

import numpy as np
from fontTools import subset
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw

CDN = "https://cdn.jsdelivr.net/npm/"
VIEW = Path(__file__).resolve().parent.parent / "views" / "living_planet"
W, H, OVERSAMPLE = 2048, 1024, 3


def get(path: str) -> io.BytesIO:
    with urllib.request.urlopen(CDN + path, timeout=60) as r:
        return io.BytesIO(r.read())


def land_mask() -> Image.Image:
    topo = json.load(get("world-atlas@2.0.2/land-50m.json"))
    (sx, sy), (tx, ty) = topo["transform"]["scale"], topo["transform"]["translate"]
    arcs = []
    for arc in topo["arcs"]:
        x = y = 0
        points = []
        for dx, dy in arc:
            x, y = x + dx, y + dy
            points.append((x * sx + tx, y * sy + ty))
        arcs.append(points)

    def ring(ids: list[int]) -> list[tuple[float, float]]:
        out: list[tuple[float, float]] = []
        for i in ids:
            points = arcs[i] if i >= 0 else arcs[~i][::-1]
            out += points[1:] if out else points
        # Unwrap, so a ring that crosses the antimeridian is one shape and not a stripe across the map.
        flat = [out[0]]
        for lon, lat in out[1:]:
            prev = flat[-1][0]
            flat.append((lon + 360 * round((prev - lon) / 360), lat))
        if abs(flat[-1][0] - flat[0][0]) > 180:  # Antarctica goes all the way round: close it over the pole.
            flat += [(flat[-1][0], -90), (flat[0][0], -90)]
        return flat

    image = Image.new("L", (W * OVERSAMPLE, H * OVERSAMPLE), 0)
    draw = ImageDraw.Draw(image)

    def fill(ids: list[int], value: int) -> None:
        points = ring(ids)
        for shift in (-360, 0, 360):
            draw.polygon(
                [((lon + shift + 180) / 360 * W * OVERSAMPLE, (90 - lat) / 180 * H * OVERSAMPLE) for lon, lat in points],
                fill=value,
            )

    for geometry in topo["objects"]["land"]["geometries"]:
        for polygon in geometry["arcs"] if geometry["type"] == "MultiPolygon" else [geometry["arcs"]]:
            fill(polygon[0], 255)
            for hole in polygon[1:]:
                fill(hole, 0)
    return image.resize((W, H), Image.LANCZOS)


def earth() -> str:
    relief = Image.open(get("three-globe@2.45.0/example/img/earth-topology.png")).convert("L").resize((W, H), Image.LANCZOS)
    # A square root keeps the low country's shape in 8 bits.
    relief = Image.fromarray((np.sqrt(np.asarray(relief) / 255) * 255).astype("uint8"))
    night = np.asarray(
        Image.open(get("three-globe@2.45.0/example/img/earth-night.jpg")).convert("RGB").resize((W, H), Image.LANCZOS)
    ).astype(float)
    # Lights are warm and the moonlit ground is blue: keep what is warm.
    glow = np.clip(night[..., 0] * 0.7 + night[..., 1] * 0.4 - night[..., 2] * 0.55 - 5, 0, None)
    lights = Image.fromarray((255 * np.clip(glow / np.percentile(glow, 99.7), 0, 1) ** 0.6).astype("uint8"))

    atlas = Image.new("L", (W, H * 3))
    for i, layer in enumerate((relief, lights, land_mask())):
        atlas.paste(layer, (0, H * i))
    out = io.BytesIO()
    atlas.save(out, "WEBP", quality=52, method=6)
    return "data:image/webp;base64," + base64.b64encode(out.getvalue()).decode("ascii")


def font() -> str:
    face = TTFont(get("@fontsource-variable/archivo@5.3.1/files/archivo-latin-wdth-normal.woff2"))
    options = subset.Options(flavor="woff2", layout_features=["kern", "tnum", "lnum", "liga"])
    cut = subset.Subsetter(options)
    cut.populate(text="".join(map(chr, range(32, 127))) + "°–—−’‘“”·×→←↑↓…©½éãçíóôüåøñ")
    cut.subset(face)
    face.flavor = "woff2"
    out = io.BytesIO()
    face.save(out)
    data = base64.b64encode(out.getvalue()).decode("ascii")
    return (
        "/* Archivo, (c) The Archivo Project Authors, SIL Open Font License 1.1. Made by tools/earth_assets.py. */\n"
        '@font-face{font-family:"Archivo";font-style:normal;font-weight:100 900;font-stretch:62% 125%;font-display:block;'
        f'src:url(data:font/woff2;base64,{data}) format("woff2")}}\n'
    )


if __name__ == "__main__":
    (VIEW / "earth.json").write_text(json.dumps({"image": earth(), "width": W, "height": H}) + "\n")
    (VIEW / "font.css").write_text(font())
    for name in ("earth.json", "font.css"):
        print(name, (VIEW / name).stat().st_size)
