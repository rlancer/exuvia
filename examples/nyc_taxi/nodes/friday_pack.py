"""Every ride of the Friday in one row, packed for the view.

Half a million rides as JSON are tens of megabytes. Here each fact is an array
with one number per ride in the order they began, base64 in a string column:
about five bytes a ride once compressed. Spots are in steps of 10 m,
about as fine as the GPS was. Within a minute the rides go in a zigzag up the
city, so each begins close to the one before it: small numbers compress well.
"""

from __future__ import annotations

import exuvia
import numpy as np
import pandas as pd
from lib.packing import halves, lasted, pack, steps, swings

STEP = 10
WEST, SOUTH = -6740, -19980


@exuvia.node(key=["friday"], params=["friday"])
def friday_pack(friday_rides: pd.DataFrame, crossings: pd.DataFrame) -> pd.DataFrame:
    r = friday_rides.copy()
    for name, low in (("from_x", WEST), ("from_y", SOUTH), ("to_x", WEST), ("to_y", SOUTH)):
        r[name] = ((r[name] - low) / STEP).round().astype(int)
    ways = sorted(crossings["way"].unique())
    number = {way: n for n, way in enumerate(ways)}
    r["way"] = r["ride_id"].map(crossings.set_index("ride_id")["way"]).map(number).fillna(-1).astype(int)
    band = r["from_y"] // 32
    r = r.assign(band=band, along=np.where(band % 2, -r["from_x"], r["from_x"]))
    r = r.sort_values(["minute", "band", "along", "from_y", "ride_id"], ignore_index=True)
    points = [[tuple(map(int, p.split(","))) for p in way.split(" ")] for way in ways]
    flat = np.array([p for way in points for p in way]).reshape(-1, 2)
    return pd.DataFrame(
        [
            {
                "friday": str(exuvia.param("friday")),
                "rides": len(r),
                "step": STEP,
                "west": WEST,
                "south": SOUTH,
                "since": pack(steps(r["minute"]), "u1"),
                "lasted": lasted(r["minutes"]),
                "from_x": swings(r["from_x"]),
                "from_y": swings(r["from_y"]),
                "to_x": halves(r["to_x"]),
                "to_y": halves(r["to_y"]),
                # The rides that go across the water, and which way each one takes.
                "crosses": halves(steps(np.flatnonzero(r["way"] >= 0))),
                "way": halves(r["way"][r["way"] >= 0]),
                "way_length": pack([len(w) for w in points], "u1"),
                "way_x": swings(np.rint((flat[:, 0] - WEST) / STEP).astype(int)),
                "way_y": swings(np.rint((flat[:, 1] - SOUTH) / STEP).astype(int)),
            }
        ]
    )
