# /// script
# requires-python = ">=3.12"
# dependencies = ["numpy==2.3.5", "shapely==2.1.2"]
# ///
"""The dots of the home page's hero, from the data the live apps publish.

    uv run site/tools/clouds.py [https://exuvia.run]

Reads each app under /demos/ the way its own page does (manifest.json and the
files it names) and writes one cloud of DOTS dots per app to
src/assets/clouds/, with what the page needs to draw them in clouds.json.
src/lib/clouds.ts reads both. The same data gives the same files.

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
import json
import sys
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import numpy as np
import shapely

SITE = sys.argv[1].rstrip("/") if len(sys.argv) > 1 else "https://exuvia.run"
OUT = Path(__file__).resolve().parent.parent / "src" / "assets" / "clouds"
DOTS = 30_000
TAU = 2 * np.pi
rng = np.random.default_rng(1957)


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


def write(name: str, points: np.ndarray, tones: np.ndarray, palette: list, axes: np.ndarray | None = None, **facts) -> dict:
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
    (OUT / f"{name}.bin").write_bytes(packed)
    print(f"{name}: {len(packed) / 1024:.0f} KiB, reach {reach}, {facts}")
    return {"reach": reach, "orbits": axes is not None, "palette": palette, **facts}


def anchor(text: str, x: float, y: float, z: float) -> dict:
    return {"text": text, "at": [round(float(v), 3) for v in (x, y, z)]}


# -- the four clouds --------------------------------------------------------------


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
    return write(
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
    return write(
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
    return write(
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


TRIPS = 120  # trips to a dot
# The ramp of the app (views/taxi_map/Choropleth.tsx).
TAXI = [(0, (29, 43, 68)), (0.25, (30, 107, 138)), (0.55, (45, 175, 152)), (0.8, (238, 178, 72)), (1, (235, 91, 69))]


def taxi(app: App) -> dict:
    zones = app.query("geom") if "zone_stats" not in app.sets["tables"] else app.table("zone_stats")
    shapes = [shapely.make_valid(shapely.from_geojson(g if isinstance(g, str) else json.dumps(g))) for g in zones["geom"]]
    pickups = np.array(zones["pickups"], dtype=float)
    west, south, east, north = shapely.total_bounds(shapes)
    squeeze = np.cos(np.radians(40.7))
    scale = 4.3 / ((east - west) * squeeze)
    mid = ((west + east) / 2, (south + north) / 2)
    flat = lambda p: np.stack([(p[:, 0] - mid[0]) * squeeze, -(p[:, 1] - mid[1])], axis=1) * scale  # noqa: E731

    # A zone is as tall as it is busy for its size, less steeply than in proportion: Midtown would be off the screen.
    area = shapely.area(shapes) * squeeze * scale**2
    tall = (pickups / area) ** 0.55
    tall = tall / tall.max() * 1.5
    ramp = (np.log1p(pickups) / np.log1p(pickups.max())) ** 2.2
    counts = np.rint(pickups / TRIPS).astype(int)
    points, tones = [], []
    for shape, count, top, hot in zip(shapes, counts, tall, ramp, strict=True):
        x0, y0, x1, y1 = shape.bounds
        inside = np.empty((0, 2))
        while len(inside) < count:
            tries = rng.uniform((x0, y0), (x1, y1), (count * 4 + 16, 2))
            inside = np.concatenate([inside, tries[shapely.contains_xy(shape, tries[:, 0], tries[:, 1])]])
        spot = flat(inside[:count]) if count else np.empty((0, 2))
        points.append(np.stack([spot[:, 0], rng.uniform(0, 1, count) * top, spot[:, 1]], axis=1))
        # Dots add up, so the more crowded a zone is, the dimmer each of its dots.
        tones.append(np.full(count, round(hot * 23) * 10 + round(top / 1.5 * 9)))
    trips = int(counts.sum())
    # The shore, without the slivers between neighboring zones and the smallest islands.
    city = shapely.buffer(shapely.union_all(shapely.buffer(shapes, 8e-4)), -8e-4)
    rings = [ring for part in shapely.get_parts(city) for ring in (part.exterior, *part.interiors)]
    shore = along([flat(shapely.get_coordinates(ring)) for ring in rings if ring.length > 0.06], DOTS - trips)
    points.append(np.stack([shore[:, 0], np.zeros(len(shore)), shore[:, 1]], axis=1))
    tones.append(np.full(len(shore), 240))

    def tower(zone: str, text: str) -> dict:
        i = zones["zone"].index(zone)
        x, z = flat(np.array([[zones["lon"][i], zones["lat"][i]]]))[0]
        return anchor(text, x, tall[i] + 0.06, z)

    at = [s[0] for s in TAXI]
    hues = [[np.interp(k / 23, at, [stop[1][c] for stop in TAXI]) for c in range(3)] for k in range(24)]
    palette = [[*(round(float(c) * (1 - 0.87 * (k / 9) ** 0.6)) for c in hue), 1.1] for hue in hues for k in range(10)]
    return write(
        "taxi",
        np.concatenate(points),
        np.concatenate(tones),
        [*palette, [66, 88, 140, 0.9]],
        trips=int(pickups.sum()),
        trips_per_dot=TRIPS,
        labels=[tower("Midtown Center", "Midtown"), tower("JFK Airport", "JFK"), tower("LaGuardia Airport", "LaGuardia")],
    )


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    with ThreadPoolExecutor(4) as pool:
        sky, warm, ball, cab = pool.map(App, ["satellites", "climate-warming", "world-soccer", "nyc-taxi"])
    countries = warm.query("ST_AsGeoJSON")["geom"]
    land = shapely.union_all([shapely.make_valid(shapely.from_geojson(g)) for g in countries if g])
    shapely.prepare(land)
    clouds = {"satellites": satellites(sky, land), "climate": climate(warm, land), "soccer": soccer(ball), "taxi": taxi(cab)}
    lines = ",\n".join(f"{json.dumps(name)}: {json.dumps(cloud, separators=(',', ':'))}" for name, cloud in clouds.items())
    (OUT / "clouds.json").write_text(f"{{\n{lines}\n}}\n", encoding="utf-8", newline="\n")


main()
