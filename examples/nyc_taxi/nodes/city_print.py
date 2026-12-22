"""New York as its cabs draw it: every spot where a ride began or ended, as ink.

There is no map underneath. A month of GPS fixes is counted into small squares,
and the count, on a logarithmic scale, is how dark the square is. Two prints
come out: the whole city at 12 m a pixel and the middle of it at 6 m, both
grayscale WebP in base64, the darkest pixel white.
"""

from __future__ import annotations

import base64
import io

import duckdb
import exuvia
import numpy as np
import pandas as pd
from PIL import Image

# West, south, east, north, in meters from 40.75 N, 73.98 W; and meters to a pixel.
PRINTS = {
    "city": (-6740, -19980, 23610, 18320, 12),
    "core": (-4002, -7602, 6996, 9000, 6),
}


@exuvia.node(key=["print"])
def city_print(gps_rides: duckdb.DuckDBPyRelation) -> pd.DataFrame:
    rows = []
    for name, (west, south, east, north, meters) in PRINTS.items():
        wide, tall = (east - west) // meters, (north - south) // meters
        counted = duckdb.sql(
            f"""
            with spots as (
                select (pickup_lon + 73.98) * 84333 as x, (pickup_lat - 40.75) * 111050 as y from gps_rides
                union all
                select (dropoff_lon + 73.98) * 84333, (dropoff_lat - 40.75) * 111050 from gps_rides
            )
            select cast(floor((x - {west}) / {meters}) as integer) as i,
                   cast(floor(({north} - y) / {meters}) as integer) as j,
                   count(*) as n
            from spots
            where x >= {west} and x < {west + wide * meters} and y <= {north} and y > {north - tall * meters}
            group by all
            """
        ).fetchnumpy()
        ink = np.zeros((tall, wide))
        ink[counted["j"], counted["i"]] = counted["n"]
        spots = int(ink.sum())
        # Twice as dark means many times as many. A lone fix far from the others is noise.
        shade = np.where(ink * (12 / meters) ** 2 <= 1.5, 0, np.log2(1 + ink * (12 / meters) ** 2) * 17)
        picture = io.BytesIO()
        Image.fromarray(np.clip(shade, 0, 255).astype("uint8")).save(picture, "WEBP", quality=45, method=6)
        rows.append(
            {
                "print": name,
                "spots": spots,
                "west": west,
                "north": north,
                "wide_m": int(wide * meters),
                "tall_m": int(tall * meters),
                "webp": base64.b64encode(picture.getvalue()).decode("ascii"),
            }
        )
    return pd.DataFrame(rows)
