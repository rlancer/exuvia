"""Makes the pictures in views/since_sputnik: the Earth by day and by night, and the Milky Way behind it.

    uv run --with pillow python tools/pictures.py

They are NASA's, whose pictures are free to use. The Earth is the Blue Marble
(day, July 2004) and the Black Marble (night, 2016). The sky is Deep Star Maps
2020 by NASA's Scientific Visualization Studio, made from the stars that the
Hipparcos, Tycho and Gaia missions measured (Gaia: ESA/Gaia/DPAC).
"""

from __future__ import annotations

import io
import urllib.request
from pathlib import Path

from PIL import Image

NASA = "https://assets.science.nasa.gov"
EARTH = NASA + "/content/dam/science/esd/eo/images"
OUT = Path(__file__).resolve().parent.parent / "views" / "since_sputnik"
Image.MAX_IMAGE_PIXELS = None


def get(url: str) -> Image.Image:
    with urllib.request.urlopen(url, timeout=120) as r:
        return Image.open(io.BytesIO(r.read())).convert("RGB")


def save(picture: Image.Image, name: str, width: int, quality: int) -> None:
    """Twice as wide as it is high, as wide as a power of two: what every graphics card takes."""
    picture.resize((width, width // 2), Image.Resampling.LANCZOS).save(OUT / name, "WEBP", quality=quality, method=6)
    print(name, (OUT / name).stat().st_size // 1024, "KB")


def main() -> None:
    day = get(EARTH + "/bmng/bmng-topography-bathymetry/july/world.topo.bathy.200407.3x5400x2700.jpg")
    night = get(EARTH + "/imagerecords/144000/144898/BlackMarble_2016_01deg.jpg")
    galaxy = get(NASA + "/dynamicimage/assets/science/cds/svs/a000000/a004800/a004851/milkyway_2020_4k_print.jpg?w=2048")
    save(day, "day.webp", 4096, 80)
    save(day, "day-small.webp", 2048, 78)
    save(night, "night.webp", 2048, 80)
    save(galaxy, "galaxy.webp", 2048, 75)


if __name__ == "__main__":
    main()
