"""One in four rides of the latest Friday, packed for the view, and the city's zones to put them in.

The same packing as `friday_pack`. A ride has the zones it began and ended in, by
their place in `zones`; the view puts it on one of that zone's `zone_spots`.
"""

from __future__ import annotations

import exuvia
import numpy as np
import pandas as pd
from lib.packing import halves, lasted, pack, steps, swings

ONE_IN = 4


@exuvia.node(key=["friday"])
def latest_pack(latest_rides: pd.DataFrame, zone_spots: pd.DataFrame, zone_squares: pd.DataFrame, taxi_zones: pd.DataFrame) -> pd.DataFrame:
    zones = taxi_zones.sort_values("location_id", ignore_index=True)
    number = {z: i for i, z in enumerate(zones["location_id"])}
    r = latest_rides.assign(a=latest_rides["from_zone"].map(number), b=latest_rides["to_zone"].map(number))
    total = r["kind"].value_counts()
    # Rides out of town, or to nowhere the meter knew, have no place on the map.
    r = r.dropna(subset=["a", "b"]).astype({"a": int, "b": int})
    r = r.sample(frac=1 / ONE_IN, random_state=12).assign(
        minutes=lambda d: (d["dropped_off"] - d["picked_up"]).dt.total_seconds() / 60
    )
    r = r.sort_values(["kind", "minute", "a", "b", "minutes"], ascending=[False, True, True, True, True], ignore_index=True)
    grid = np.zeros((400, 396), int)
    grid[zone_squares["up"], zone_squares["across"]] = zone_squares["zone_id"].map(number) + 1
    spots = zone_spots.sort_values(["zone_id", "pick"])
    per_zone = spots["zone_id"].map(number).value_counts().reindex(range(len(zones)), fill_value=0)
    if (per_zone == 0).any():
        raise ValueError("A zone has no spot")
    kinds = r["kind"].value_counts()
    return pd.DataFrame(
        [
            {
                "friday": str(pd.Timestamp(latest_rides["picked_up"].min()).date()),
                "one_in": ONE_IN,
                "cab_rides": int(total["cab"]),
                "app_rides": int(total["app"]),
                "cabs": int(kinds["cab"]),
                "apps": int(kinds["app"]),
                # Minute of the day, as steps: the cabs' first, then the apps'.
                "since": pack(np.concatenate([steps(k["minute"]) for _, k in r.groupby("kind", sort=False)]), "u1"),
                "lasted": lasted(r["minutes"]),
                "from_zone": halves(r["a"]),
                "to_zone": halves(r["b"]),
                "zones": "|".join(zones["zone"]),
                "boroughs": "|".join(zones["borough"]),
                "squares": swings(grid.ravel()),
                "spots": pack(per_zone, "u1"),
                "spot_x": halves(spots["x"]),
                "spot_y": halves(spots["y"]),
            }
        ]
    )
