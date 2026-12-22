"""How a cab gets from one side of the water to the other, going by where other cabs have been.

A ride is two spots and two times, with nothing in between. In Manhattan the view
can guess the rest: along the avenue, then along the street. Over the river it needs
a way through Queens or Brooklyn. Here every 40 m of the city costs less to drive
over the more GPS fixes it has, which makes a road of the streets and expressways
the cabs used, and Dijkstra finds the cheapest way from everywhere to each bridge.

One row for each ride of the Friday that goes across, with the way it takes;
its points are in meters, from the end across the water to the one in Manhattan.
"""

from __future__ import annotations

import duckdb
import exuvia
import numpy as np
import pandas as pd
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import dijkstra

CELL = 40
WEST, SOUTH, WIDE, TALL = -6740, -19980, 758, 957
# Rides that start within this far of each other take the same way.
SHARE = 320
# Latitude and longitude of the Manhattan end, then of the other.
BRIDGES = {
    "Queensboro Bridge": (40.7607, -73.9640, 40.7505, -73.9405),
    "Midtown Tunnel": (40.7465, -73.9715, 40.7420, -73.9530),
    "Williamsburg Bridge": (40.7178, -73.9855, 40.7105, -73.9590),
    "Manhattan Bridge": (40.7157, -73.9948, 40.6965, -73.9843),
    "Brooklyn Bridge": (40.7125, -74.0040, 40.6975, -73.9880),
    "Battery Tunnel": (40.7055, -74.0155, 40.6800, -74.0040),
    "Triborough Bridge": (40.8025, -73.9310, 40.7720, -73.9215),
    "Willis Avenue Bridge": (40.8040, -73.9290, 40.8095, -73.9240),
    "Macombs Dam Bridge": (40.8275, -73.9365, 40.8290, -73.9290),
    "Washington Bridge": (40.8470, -73.9330, 40.8460, -73.9250),
    "Broadway Bridge": (40.8735, -73.9110, 40.8765, -73.9070),
}


def meters(lat: float, lon: float) -> tuple[float, float]:
    return (lon + 73.98) * 84333, (lat - 40.75) * 111050


def straighten(points: np.ndarray, off: float) -> np.ndarray:
    """Douglas and Peucker: only the points a line cannot do without."""
    keep = np.zeros(len(points), bool)
    keep[[0, -1]] = True
    todo = [(0, len(points) - 1)]
    while todo:
        a, b = todo.pop()
        if b - a < 2:
            continue
        line = points[b] - points[a]
        away = points[a + 1 : b] - points[a]
        far = np.abs(line[0] * away[:, 1] - line[1] * away[:, 0]) / max(1e-9, np.hypot(*line))
        k = int(far.argmax())
        if far[k] > off:
            keep[a + 1 + k] = True
            todo += [(a, a + 1 + k), (a + 1 + k, b)]
    return points[keep]


@exuvia.node(key=["ride_id"])
def crossings(gps_rides: duckdb.DuckDBPyRelation, friday_rides: pd.DataFrame, zone_squares: pd.DataFrame, taxi_zones: pd.DataFrame) -> pd.DataFrame:
    fixes = duckdb.sql(
        f"""
        select cast(floor((x - {WEST}) / {CELL}) as integer) as i, cast(floor((y - {SOUTH}) / {CELL}) as integer) as j, count(*) as n
        from (
            select (pickup_lon + 73.98) * 84333 as x, (pickup_lat - 40.75) * 111050 as y from gps_rides
            union all
            select (dropoff_lon + 73.98) * 84333, (dropoff_lat - 40.75) * 111050 from gps_rides
        )
        where x >= {WEST} and x < {WEST + WIDE * CELL} and y >= {SOUTH} and y < {SOUTH + TALL * CELL}
        group by all
        """
    ).fetchnumpy()
    traffic = np.zeros((TALL, WIDE))
    traffic[fixes["j"], fixes["i"]] = fixes["n"]

    # The zone of every square of 120 m, and whether it is Manhattan.
    borough = taxi_zones.set_index("location_id")["borough"]
    manhattan = np.zeros((400, 396), bool)
    manhattan[zone_squares["up"], zone_squares["across"]] = (zone_squares["zone_id"].map(borough) == "Manhattan").to_numpy()

    def on_island(x: np.ndarray, y: np.ndarray) -> np.ndarray:
        i, j = ((x + 23700) // 120).astype(int), ((y + 28800) // 120).astype(int)
        inside = (i >= 0) & (i < 396) & (j >= 0) & (j < 400)
        return inside & manhattan[np.where(inside, j, 0), np.where(inside, i, 0)]

    jj, ii = np.mgrid[0:TALL, 0:WIDE]
    island = on_island(WEST + (ii + 0.5) * CELL, SOUTH + (jj + 0.5) * CELL)
    # From 1 on a road everyone takes to 25 where nobody has been.
    slow = 1 / np.clip(np.log1p(traffic) / np.log1p(60), 0.04, 1)
    slow[island] = np.inf
    at = np.arange(TALL * WIDE).reshape(TALL, WIDE)
    links = []
    for dj, di in ((0, 1), (1, 0), (1, 1), (1, -1)):
        a = at[: TALL - dj, max(0, -di) : WIDE - max(0, di)].ravel()
        b = at[dj:, max(0, di) : WIDE - max(0, -di)].ravel()
        cost = (slow.ravel()[a] + slow.ravel()[b]) / 2 * CELL * np.hypot(dj, di)
        fine = np.isfinite(cost)
        links.append((a[fine], b[fine], cost[fine]))
    a, b, cost = (np.concatenate(part) for part in zip(*links, strict=False))
    roads = coo_matrix((cost, (a, b)), shape=(at.size, at.size)).tocsr()

    ends = np.array([(*meters(m_lat, m_lon), *meters(lat, lon)) for m_lat, m_lon, lat, lon in BRIDGES.values()])

    def cell(x, y):
        return (np.clip((np.asarray(y) - SOUTH) // CELL, 0, TALL - 1) * WIDE + np.clip((np.asarray(x) - WEST) // CELL, 0, WIDE - 1)).astype(int)

    far, back = dijkstra(roads, directed=False, indices=cell(ends[:, 2], ends[:, 3]), return_predecessors=True)

    r = friday_rides[["ride_id", "from_x", "from_y", "to_x", "to_y"]]
    began, ended = on_island(r["from_x"].to_numpy(), r["from_y"].to_numpy()), on_island(r["to_x"].to_numpy(), r["to_y"].to_numpy())
    r = r[began != ended].copy()
    out = began[began != ended]
    r["outbound"] = out
    # The end across the water, moved to the middle of the square it shares, and the end in Manhattan.
    ox = np.where(out, r["to_x"], r["from_x"])
    oy = np.where(out, r["to_y"], r["from_y"])
    mx, my = np.where(out, r["from_x"], r["to_x"]), np.where(out, r["from_y"], r["to_y"])
    group = (np.floor((oy - SOUTH) / SHARE) * 10_000 + np.floor((ox - WEST) / SHARE)).astype(int)
    start = pd.Series(cell(ox, oy)).groupby(group).agg(lambda c: c.value_counts().index[0])
    start = start.reindex(group).to_numpy()
    # On the island a block east is as long as a block north: turned with the streets, |across| + |along|.
    s, c = np.sin(np.radians(29)), np.cos(np.radians(29))
    dx, dy = mx[:, None] - ends[None, :, 0], my[:, None] - ends[None, :, 1]
    in_town = np.abs(dx * c - dy * s) + np.abs(dx * s + dy * c)
    # In town it is slow; the bridge itself costs its length.
    over = np.hypot(ends[:, 0] - ends[:, 2], ends[:, 1] - ends[:, 3])
    whole = far[:, start].T + in_town * 1.6 + over
    bridge = whole.argmin(axis=1)
    r["bridge"] = np.array(list(BRIDGES))[bridge]

    ways: dict[tuple[int, int], str] = {}
    for b, first in set(zip(bridge.tolist(), start.tolist(), strict=False)):
        if not np.isfinite(far[b, first]):
            continue
        chain, node = [], first
        while node >= 0:
            chain.append((WEST + (node % WIDE + 0.5) * CELL, SOUTH + (node // WIDE + 0.5) * CELL))
            node = back[b, node]
        line = straighten(np.array(chain), 45)
        line = np.vstack([line[:-1], ends[b, 2:4], ends[b, 0:2]])
        ways[b, first] = " ".join(f"{x:.0f},{y:.0f}" for x, y in line)
    r["way"] = [ways.get(k) for k in zip(bridge.tolist(), start.tolist(), strict=False)]
    return r.dropna(subset=["way"])[["ride_id", "outbound", "bridge", "way"]].sort_values("ride_id", ignore_index=True)
