# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy==2.3.5", "pillow==12.0.0", "shapely==2.1.2"]
# ///
"""The dots of the home page's hero and of /examples/, from the data the live apps publish.

    uv run site/tools/clouds.py [https://exuvia.run]

Reads each app under /demos/ (the Sloppies' address forwards to their own) the way its own page does (manifest.json and the
files it names) and writes one cloud of DOTS dots per app to
src/assets/clouds/, with what the page needs to draw them in clouds.json.
src/lib/clouds.ts reads both. The same data gives the same files. The site's
deploy runs this on main (.github/workflows/deploy-site.yml), so the hero is as
fresh as the apps; when it fails there, the committed files are used. Run it by
hand when an app's data or a pose changes, and look at the page.

A cloud is gzip over byte planes: x, y and z as unsigned 16-bit (all the high
bytes, then all the low ones) over -reach..reach, one byte of tone (a row of
the palette: red, green, blue, size), and for a cloud with `orbits` the axis
each dot turns around, three signed bytes, 0 0 0 for one that stands still.
A label stands still while its cloud turns by itself. Dots are in order of x, so that when one cloud turns into the next each dot
has a short way to go. x is right, y is up and z is toward the viewer.
"""

from __future__ import annotations

import base64
import gzip
import io
import json
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import shapely
from PIL import Image

SITE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "https://exuvia.run"
OUT = Path(__file__).resolve().parent.parent / "src" / "assets" / "clouds"
DOTS = 30_000
TAU = 2 * np.pi
rng = np.random.default_rng(1957)
FILES: dict[str, bytes] = {}


# -- reading an app --------------------------------------------------------------


def fetch(path: str) -> dict:
    request = urllib.request.Request(f"{SITE}/demos/{path}", headers={"User-Agent": "exuvia-site-clouds"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response)


class App:
    """One published app: its tables by name, and its queries by a phrase of their SQL."""

    def __init__(self, slug: str):
        self.slug = slug
        manifest = fetch(f"{slug}/manifest.json")
        self.sets = manifest["paramSets"][manifest["defaultKey"]]

    def _rows(self, entry: dict) -> dict[str, list]:
        data = entry.get("inline") or fetch(f"{self.slug}/{entry['path']}")
        return {field[0]: column for field, column in zip(data["f"], data["c"], strict=True)}

    def table(self, name: str) -> dict[str, list]:
        return self._rows(self.sets["tables"][name])

    def query(self, phrase: str) -> dict[str, list]:
        found = [entry for sql, entry in self.sets["queries"].items() if phrase in sql]
        if len(found) != 1:
            raise SystemExit(f"{self.slug}: {len(found)} queries have {phrase!r}, expected one")
        return self._rows(found[0])


def unpack(text: str, dtype: str) -> np.ndarray:
    return np.frombuffer(base64.b64decode(text), dtype=dtype)


# -- shared shapes ----------------------------------------------------------------


def on_globe(lon: np.ndarray, lat: np.ndarray, r: float = 1.0) -> np.ndarray:
    lon, lat = np.radians(lon), np.radians(lat)
    return r * np.stack([np.cos(lat) * np.cos(lon), np.sin(lat), -np.cos(lat) * np.sin(lon)], axis=1)


def spread(count: int) -> tuple[np.ndarray, np.ndarray]:
    """Longitudes and latitudes evenly over a sphere: a Fibonacci spiral."""
    i = np.arange(count) + 0.5
    lat = np.degrees(np.arcsin(1 - 2 * i / count))
    lon = (i * 180 * (3 - np.sqrt(5))) % 360 - 180
    return lon, lat


def along(lines: list[np.ndarray], count: int) -> np.ndarray:
    """`count` points evenly spaced along some lines, as if they were one."""
    starts = np.concatenate([line[:-1] for line in lines])
    ends = np.concatenate([line[1:] for line in lines])
    reach = np.concatenate([[0], np.cumsum(np.linalg.norm(ends - starts, axis=1))])
    at = (np.arange(count) + 0.5) / count * reach[-1]
    i = np.searchsorted(reach, at, side="right") - 1
    t = (at - reach[i]) / (reach[i + 1] - reach[i])
    return starts[i] + (ends[i] - starts[i]) * t[:, None]


def cloud(name: str, points: np.ndarray, tones: np.ndarray, palette: list, axes: np.ndarray | None = None, **facts) -> dict:
    if len(points) != DOTS or len(tones) != DOTS:
        raise SystemExit(f"{name} has {len(points)} dots, expected {DOTS}")
    order = np.argsort(points[:, 0], kind="stable")
    points, tones = points[order], tones[order]
    reach = float(np.ceil(np.abs(points).max() * 100) / 100)
    whole = np.rint((points / reach * 0.5 + 0.5) * 65535).astype(np.uint16)
    planes = [(whole[:, k] >> shift).astype(np.uint8) for k in range(3) for shift in (8, 0)]
    planes.append(tones.astype(np.uint8))
    if axes is not None:
        planes += [np.rint(axes[order][:, k] * 127).astype(np.int8) for k in range(3)]
    packed = gzip.compress(b"".join(p.tobytes() for p in planes), 9, mtime=0)
    FILES[f"{name}.bin"] = packed
    print(f"{name}: {len(packed) / 1024:.0f} KiB, reach {reach}, {facts}")
    return {"reach": reach, "orbits": axes is not None, "palette": palette, **facts}


def anchor(text: str, x: float, y: float, z: float) -> dict:
    return {"text": text, "at": [round(float(v), 3) for v in (x, y, z)]}


# -- the clouds -------------------------------------------------------------------


def satellites(app: App, land: shapely.Geometry) -> dict:
    row = {k: v[0] for k, v in app.table("sky_pack").items()}
    first, latest = unpack(row["first_km"], "<u2").astype(float), unpack(row["latest_km"], "<u2").astype(float)
    start = np.cumsum(unpack(row["start"], "<u2").astype(int))
    launch = start - unpack(row["since_launch"], "<u2")
    flags, country = unpack(row["flags"], "u1"), unpack(row["country"], "u1").astype(int)
    lean = np.radians(unpack(row["inclination"], "u1").astype(float))
    ecc = unpack(row["eccentricity"], "u1") / 250
    kind, up = flags & 3, (flags >> 2 & 3) == 0
    in_orbit = int(up.sum())
    a = 1 + np.where(latest > 0, latest, np.where(first > 0, first, 300)) / 6371

    ground = 5_500
    pick = rng.choice(np.flatnonzero(up & (a < 7.2)), DOTS - ground, replace=False)
    a, ecc, lean, kind = a[pick], ecc[pick], lean[pick], kind[pick]
    # Which way an orbit faces is not in the catalog: it is drawn, the same for everything that went up together.
    _, flight = np.unique(launch[pick] * 256 + country[pick], return_inverse=True)
    node = rng.uniform(0, TAU, flight.max() + 1)[flight] + np.where(kind == 3, rng.uniform(0, TAU, len(pick)), 0)
    arg, m = rng.uniform(0, TAU, len(pick)), rng.uniform(0, TAU, len(pick))
    e0 = m + ecc * np.sin(m)
    for _ in range(8):
        e0 -= (e0 - ecc * np.sin(e0) - m) / (1 - ecc * np.cos(e0))
    px, py = a * (np.cos(e0) - ecc), a * np.sqrt(1 - ecc**2) * np.sin(e0)
    x, y = px * np.cos(arg) - py * np.sin(arg), px * np.sin(arg) + py * np.cos(arg)
    flying = np.stack(
        [
            x * np.cos(node) - y * np.cos(lean) * np.sin(node),
            y * np.sin(lean),
            -(x * np.sin(node) + y * np.cos(lean) * np.cos(node)),
        ],
        axis=1,
    )
    flying *= np.maximum(1, 1.02 / np.linalg.norm(flying, axis=1))[:, None]
    axis = np.stack([np.sin(node) * np.sin(lean), np.cos(lean), np.cos(node) * np.sin(lean)], axis=1)
    keep = np.linalg.norm(flying, axis=1) < 9  # the far end of a long orbit is off any screen
    flying[~keep] *= (9 / np.linalg.norm(flying[~keep], axis=1))[:, None]

    lon, lat = spread(ground * 5)
    dry = np.flatnonzero(shapely.contains_xy(land, lon, lat))
    dry = np.sort(rng.choice(dry, ground, replace=False))
    return cloud(
        "satellites",
        np.concatenate([flying, on_globe(lon[dry], lat[dry])]),
        np.concatenate([kind, np.full(ground, 4)]),
        [[150, 205, 255, 1], [190, 196, 214, 1], [190, 196, 214, 1], [255, 122, 58, 1], [74, 122, 240, 1.25]],
        np.concatenate([axis, np.zeros((ground, 3))]),
        in_orbit=in_orbit,
        through=row["packed_through"],
        labels=[],
    )


# The heat ramp of the app (views/living_planet/ramp.ts), through its exposure.
STOPS = [
    (-4, (0.45, 1.5, 2.6)), (-2, (0.03, 0.42, 1.25)), (-1, (0.006, 0.12, 0.46)), (-0.4, (0.002, 0.03, 0.13)),
    (0, (0, 0, 0)), (0.4, (0.05, 0.002, 0.004)), (1, (0.26, 0.007, 0.005)), (2, (0.85, 0.075, 0.008)),
    (3, (1.6, 0.3, 0.018)), (4.5, (2.4, 0.95, 0.1)), (6.5, (3.2, 2.2, 0.75)), (8, (4, 3.7, 2.9)),
]  # fmt: skip
GLOBAL_GAIN = 3.2


def heat(v: float) -> list[int]:
    at = [s[0] for s in STOPS]
    floor = (0.03, 0.032, 0.05)  # no change is dim, not gone
    rgb = [np.interp(v, at, [s[1][k] for s in STOPS]) + floor[k] for k in range(3)]
    return [round(255 * float(1 - np.exp(-1.35 * c)) ** (1 / 2.2)) for c in rgb]


def climate(app: App, land: shapely.Geometry) -> dict:
    frames, monthly = app.table("planet_frames"), app.table("planet_monthly")
    whole = max(i for i, months in enumerate(frames["months"]) if months == 12)
    grid = unpack(frames["cells"][whole], "i1").reshape(36, 72) * 0.1
    tone = lambda v: np.rint((np.clip(v, -4, 8) + 4) / 12 * 239).astype(int)  # noqa: E731

    year, month = np.array(monthly["year"]), np.array(monthly["month"])
    value = np.array(monthly["anomaly_c"], dtype=float)
    radius = 1.38 + (year - year[0]) / (year[-1] - year[0]) * 1.12
    globe = 9_000
    share = np.cumsum(radius) / radius.sum()
    i = np.searchsorted(share, (np.arange(DOTS - globe) + 0.5) / (DOTS - globe))
    # Within its month, each dot takes the next place along the ring. Each ring starts a little
    # farther on than the one inside it, or the dots would line up into spokes.
    turn = (np.arange(len(i)) - np.searchsorted(i, i) + year[i] * 0.618034 % 1 - 0.5) % np.bincount(i)[i]
    many = np.bincount(i, minlength=len(value))[i]
    angle = (month[i] - 1 + (turn + 0.5) / many) / 12 * TAU
    rings = np.stack([radius[i] * np.sin(angle), np.zeros(len(i)), -radius[i] * np.cos(angle)], axis=1)

    # Three dots on land to one at sea, so the continents show.
    lon, lat = spread(40_000)
    dry = shapely.contains_xy(land, lon, lat)
    weight = np.where(dry, 3.0, 1.0)
    pick = np.sort(rng.choice(len(lon), globe, replace=False, p=weight / weight.sum()))
    lon, lat = lon[pick], lat[pick]
    gx, gy = (lon + 177.5) / 5, np.clip((lat + 87.5) / 5, 0, 34.999)
    x0, y0 = np.floor(gx).astype(int), np.floor(gy).astype(int)
    fx, fy = gx - x0, gy - y0
    cell = lambda r, c: grid[r, c % 72]  # noqa: E731
    here = (cell(y0, x0) * (1 - fx) + cell(y0, x0 + 1) * fx) * (1 - fy) + (
        cell(y0 + 1, x0) * (1 - fx) + cell(y0 + 1, x0 + 1) * fx
    ) * fy
    return cloud(
        "climate",
        np.concatenate([on_globe(lon, lat), rings]),
        np.concatenate([tone(here), tone(value[i] * GLOBAL_GAIN)]),
        [[*heat(-4 + 12 * k / 239), 1.15] for k in range(240)],
        years=int(year[-1] - year[0] + 1),
        through=f"{year[-1]}-{month[-1]:02}",
        labels=[
            anchor(str(year[0]), radius[0] * 0.96, 0, radius[0] * 0.28),
            anchor(str(year[-1]), radius[-1] * 0.8, 0, radius[-1] * 0.6),
        ],
    )


def soccer(app: App) -> dict:
    row = {k: v[0] for k, v in app.table("match_pack").items()}
    teams = app.query("from teams order by team")["team"]
    day, home, away = (unpack(row[k], "<u2").astype(int) for k in ("day", "home", "away"))
    swing = unpack(row["swing"], "<i2")
    now = np.full(len(teams), 15_000)
    after = np.zeros((2, len(day)))
    for i, (h, a, s) in enumerate(zip(home, away, swing, strict=True)):
        now[h] += s
        now[a] -= s
        after[:, i] = now[h] / 10, now[a] / 10
    cup = unpack(row["tournament"], "<u2") == row["tournaments"].split("|").index("FIFA World Cup")

    # The field lies flat: time runs along it and a better team is farther up it.
    half, deep = 2.55, 1.6
    x = np.tile((day - day[0]) / (day[-1] - day[0]) * 2 - 1, 2) * half * 0.97
    rating = after.reshape(-1)
    low, high = rating.min(), rating.max()
    z = deep * 0.94 - (rating - low) / (high - low) * 2 * deep * 0.94
    gold = np.tile(cup, 2)
    chalk = 4_000
    plain = rng.choice(np.flatnonzero(~gold), DOTS - chalk - int(gold.sum()), replace=False)
    pick = np.concatenate([np.flatnonzero(gold), plain])
    dots = np.stack([x[pick], np.full(len(pick), 0.015), z[pick]], axis=1)

    box = lambda x0, z0, x1, z1: np.array([(x0, z0), (x1, z0), (x1, z1), (x0, z1), (x0, z0)], dtype=float)  # noqa: E731
    circle = np.linspace(0, TAU, 73)
    m = 2 * half / 105  # a real field is 105 by 68 meters
    lines = [box(-half, -deep, half, deep), np.array([(0, -deep), (0, deep)], dtype=float)]
    lines.append(np.stack([np.cos(circle), np.sin(circle)], axis=1) * 9.15 * m)
    for side in (-1, 1):
        lines.append(box(side * half, -20.16 * m, side * (half - 16.5 * m), 20.16 * m))
        lines.append(box(side * half, -9.16 * m, side * (half - 5.5 * m), 9.16 * m))
    flat = along(lines, chalk)
    painted = np.stack([flat[:, 0], np.zeros(chalk), flat[:, 1]], axis=1)

    best = int(np.argmax(rating))
    team = teams[np.concatenate([home, away])[best]]
    when = np.datetime64("1872-01-01") + np.tile(day, 2)[best]
    return cloud(
        "soccer",
        np.concatenate([dots, painted]),
        np.concatenate([gold[pick].astype(int), np.full(chalk, 2)]),
        [[104, 134, 114, 0.95], [235, 178, 30, 1.45], [58, 146, 92, 1]],
        matches=int(row["matches"]),
        through=row["packed_through"],
        labels=[
            anchor("1872", x[0], 0, deep + 0.12),
            anchor(str(row["packed_through"])[:4], x[len(day) - 1], 0, deep + 0.12),
            anchor(f"Top rating ever: {team}, {str(when)[:4]}", x[best], 0, z[best] - 0.05),
        ],
    )


RIDES = 40  # rides to a dot


def halves(text: str) -> np.ndarray:
    """Two bytes a number, all the low ones first (examples/nyc_taxi/lib/packing.py)."""
    low, high = unpack(text, "u1").reshape(2, -1).astype(int)
    return low | high << 8


def swings(text: str) -> np.ndarray:
    step = halves(text)
    return np.cumsum(np.where(step & 1, -(step + 1) // 2, step // 2))


def taxi(app: App) -> dict:
    day = {k: v[0] for k, v in app.table("friday_pack").items()}
    prints = app.table("city_print")
    city = {k: v[prints["print"].index("city")] for k, v in prints.items()}
    # Seen from across the East River: x runs uptown along the avenues, 29 degrees off north, and z crosstown.
    sin, cos = np.sin(np.radians(29)), np.cos(np.radians(29))
    turned = lambda x, y: (x * sin + y * cos, x * cos - y * sin)  # noqa: E731
    down, up, hudson, queens = -8_000, 10_500, -3_600, 7_900  # meters from Midtown
    scale = 4.6 / (up - down)
    flat = lambda u, v: ((u - (down + up) / 2) * scale, (v - (hudson + queens) / 2) * scale)  # noqa: E731

    # Towers: every square of 150 m is as tall as the rides that began in it, less steeply than in proportion.
    x, y = turned(
        day["west"] + swings(day["from_x"]) * day["step"] + rng.uniform(-5, 5, int(day["rides"])),
        day["south"] + swings(day["from_y"]) * day["step"] + rng.uniform(-5, 5, int(day["rides"])),
    )
    inside = (x > down) & (x < up) & (y > hudson) & (y < queens)
    x, y = x[inside], y[inside]
    side = 150
    _, first, where, many = np.unique((x // side) * 1_000 + y // side, return_index=True, return_inverse=True, return_counts=True)
    cx, cy = ((np.floor(v[first] / side) + 0.5) * side for v in (x, y))
    order = np.lexsort((rng.random(len(x)), where))
    pick = order[RIDES // 2 :: RIDES]
    tall = (many / many.max()) ** 0.62 * 1.45
    share = rng.uniform(0, 1, len(pick))
    height = tall[where[pick]] * share
    tx, tz = flat(*(np.floor(v[pick] / side) * side + rng.uniform(0.12, 0.88, len(pick)) * side for v in (x, y)))
    towers = np.stack([tx, height + 0.01, tz], axis=1)

    # The ground: the spots where people got in and out, as the app prints them.
    ink = np.asarray(Image.open(io.BytesIO(base64.b64decode(city["webp"]))).convert("L"), dtype=float)
    meters = city["wide_m"] / ink.shape[1]
    j, i = np.indices(ink.shape)
    gx, gy = turned(city["west"] + (i + 0.5) * meters, city["north"] - (j + 0.5) * meters)
    weight = np.where((gx > down) & (gx < up) & (gy > hudson) & (gy < queens) & (ink > 45), ink**1.6, 0).ravel()
    ground = rng.choice(ink.size, DOTS - len(pick), replace=False, p=weight / weight.sum())
    sx, sz = flat(gx.ravel()[ground], gy.ravel()[ground])
    streets = np.stack([sx, np.zeros(len(ground)), sz], axis=1)

    def top(text: str, lat: float, lon: float, within: float) -> dict:
        """A label over the tallest tower near a place."""
        px, py = turned((lon + 73.98) * 84333, (lat - 40.75) * 111050)
        k = int(np.argmax(np.where(np.hypot(cx - px, cy - py) < within, tall, -1)))
        ax, az = flat(cx[k], cy[k])
        return anchor(text, ax, tall[k] + 0.05, az)

    glow = [[255, 206, 40], [255, 224, 120]]
    # Dots add up, so the more crowded a tower is, the dimmer each of its dots.
    crowd = np.rint(tall[where[pick]] / 1.45 * 9).astype(int)
    palette = [[*(round(c * 0.72 * (1 - 0.7 * (k / 9) ** 0.7)) for c in glow[k > 6]), 1.15] for k in range(10)]
    return cloud(
        "taxi",
        np.concatenate([towers, streets]),
        np.concatenate([crowd, np.full(len(ground), 10)]),
        [*palette, [120, 86, 22, 0.9]],
        rides=int(day["rides"]),
        rides_per_dot=RIDES,
        friday=day["friday"],
        labels=[top("Penn Station", 40.7505, -73.9925, 500), top("LaGuardia", 40.7735, -73.8715, 1_500)],
    )


def sloppies(app: App) -> dict:
    """The judge of the Sloppies: a pig's head, looking at the viewer. Every project of the catalogue is in it."""
    months = app.query("from arrivals")
    projects, built, heavy = (sum(months[k]) for k in ("how_many", "ai_built", "ai_heavy"))
    per = int(np.ceil(projects / (DOTS * 0.91)))  # projects to a dot; the dots left over draw the eyes and the mouth
    lit = np.repeat([1, 2], [round(built / per), round(heavy / per)])  # AI-built, AI-heavy
    plain, chalk = round(projects / per) - len(lit), DOTS - round(projects / per)

    def disc(count: int, rx: float, ry: float, holes: list[tuple[float, float, float, float]] = []) -> np.ndarray:  # noqa: B006
        """Points evenly over an ellipse, with none in its holes (x, y, and half as wide and as high)."""
        r, a = np.sqrt(rng.uniform(0, 1, count * 4)), rng.uniform(0, TAU, count * 4)
        x, y = rx * r * np.cos(a), ry * r * np.sin(a)
        clear = np.all([((x - hx) / hw) ** 2 + ((y - hy) / hh) ** 2 > 1 for hx, hy, hw, hh in holes] or [x < 9], axis=0)
        return np.stack([x[clear], y[clear]], axis=1)[:count]

    def on_face(x: np.ndarray, y: np.ndarray, r: float = 1.01) -> np.ndarray:
        """The place on the front of the head behind a point of the picture."""
        return np.stack([x, y, np.sqrt(np.maximum(0, r * r - x * x - y * y))], axis=1)

    # The snout: its front is where the projects made with agents are.
    low, wide, high, front = -0.2, 0.43, 0.31, 1.3
    nose = disc(len(lit), wide, high, [(side * 0.155, 0, 0.075, 0.125) for side in (-1, 1)])
    nose = np.stack([nose[:, 0], nose[:, 1] + low, np.full(len(nose), front)], axis=1)
    around = rng.uniform(0, TAU, round(plain * 0.12))
    rim = rng.random(len(around)) < 0.45
    deep = np.where(rim, front, rng.uniform(0.82, front, len(around)))
    side = np.stack([wide * np.cos(around), low + high * np.sin(around), deep], axis=1)

    # Two ears: leaves that go up and out and flop over at the tip, a quarter of their dots along the edge.
    ears = []
    for left in (-1, 1):
        count = round(plain * 0.11)
        root, bend, tip = np.array([(0.54, 0.7, 0.12), (0.8, 1.42, 0.05), (1.2, 0.98, 0.5)])
        t = 1 - np.sqrt(1 - rng.random(count) * 0.999)
        across = np.where(rng.random(count) < 0.25, rng.choice([-1, 1], count), rng.uniform(-1, 1, count))
        s = t[:, None]
        ear = root * (1 - s) ** 2 + bend * 2 * s * (1 - s) + tip * s**2
        ear += (across * 0.36 * (1 - t**2.4))[:, None] * np.array([0.86, -0.5, 0]) * (1 - 0.35 * s)
        ear[:, 2] += 0.14 * across**2 * (1 - t)
        ears.append(ear * [left, 1, 1])

    # The head, all the way around, but not under the eyes and the snout.
    eye_x, eye_y, eye = 0.37, 0.27, 0.185
    lon, lat = spread(plain * 2)
    head = on_globe(lon, lat)
    ahead = head[:, 2] > 0
    free = ~(ahead & (((head[:, 0] / wide) ** 2 + ((head[:, 1] - low) / high) ** 2) < 1.1))
    for left in (-1, 1):
        free &= ~(ahead & (np.hypot(head[:, 0] - left * eye_x, head[:, 1] - eye_y) < eye * 1.12))
    head = head[rng.choice(np.flatnonzero(free), plain - len(side) - sum(map(len, ears)), replace=False)]

    # The eyes, half closed, and the mouth.
    marks = []
    each = round(chalk * 0.42)
    for left in (-1, 1):
        white = disc(each * 4, eye, eye, [(-0.05, -0.05, 0.075, 0.075)])
        white = white[white[:, 1] < 0.02][: each - each // 4]
        lid = np.stack([rng.uniform(-1.12, 1.12, each - len(white)) * eye, rng.uniform(0.02, 0.05, each - len(white))], axis=1)
        x, y = np.concatenate([white, lid]).T
        marks.append(on_face(x + left * eye_x, y + eye_y))
    smile = rng.uniform(-1, 1, chalk - 2 * each)
    marks.append(on_face(smile * 0.24, -0.68 + 0.07 * smile**2 + rng.uniform(-0.012, 0.012, len(smile))))

    return cloud(
        "sloppies",
        np.concatenate([nose, side, *ears, head, *marks]),
        np.concatenate([rng.permutation(lit), np.zeros(plain, dtype=int), np.full(chalk, 3)]),
        [[214, 84, 140, 0.95], [255, 120, 178, 1.3], [255, 172, 205, 1.3], [255, 236, 244, 1]],
        projects=projects,
        with_agents=built + heavy,
        projects_per_dot=per,
        through=max(months["read_on"]),
        labels=[],
    )


def main() -> None:
    with ThreadPoolExecutor(5) as pool:
        sky, warm, ball, cab, pig = pool.map(App, ["satellites", "climate-warming", "world-soccer", "nyc-taxi", "slopdex"])
    countries = warm.query("ST_AsGeoJSON")["geom"]
    land = shapely.union_all([shapely.make_valid(shapely.from_geojson(g)) for g in countries if g])
    shapely.prepare(land)
    clouds = {"satellites": satellites(sky, land), "climate": climate(warm, land), "soccer": soccer(ball), "taxi": taxi(cab), "sloppies": sloppies(pig)}
    lines = ",\n".join(f"{json.dumps(name)}: {json.dumps(facts, separators=(',', ':'))}" for name, facts in clouds.items())
    FILES["clouds.json"] = f"{{\n{lines}\n}}\n".encode()
    # All of them or none: an app that has changed shape stops this before anything is written.
    OUT.mkdir(parents=True, exist_ok=True)
    for name, data in FILES.items():
        (OUT / name).write_bytes(data)


main()
