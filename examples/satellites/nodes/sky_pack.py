"""Every object in one small row, packed for the view.

Seventy thousand objects as JSON are many megabytes. Here each fact is a
little-endian array, one number per object in the order they went up, base64 in
a string column. The names are most of the bytes and the opening can do without
them, so they are a node of their own, `name_pack`, in the same order.
"""

from __future__ import annotations

import base64

import exuvia
import numpy as np
import pandas as pd

EPOCH = pd.Timestamp("1957-01-01")
KINDS = ["satellite", "rocket", "part", "debris"]
FATES = ["up", "down", "lost", "left"]
FAR = 65535  # the highest height that fits; a few objects go farther


def pack(values, dtype: str) -> str:
    values = np.asarray(values)
    out = values.astype(dtype)
    if not np.array_equal(out, values):
        raise ValueError(f"a value does not fit in {dtype}")
    return base64.b64encode(out.tobytes()).decode("ascii")


def in_order(objects: pd.DataFrame) -> pd.DataFrame:
    return objects.sort_values(["start_date", "object_id"], kind="stable").reset_index(drop=True)


def km(heights: pd.Series) -> np.ndarray:
    """Whole kilometers, and 0 for a height nobody recorded."""
    return np.rint(heights.fillna(0).clip(0, FAR)).astype(int).to_numpy()


@exuvia.node(key=["packed_through"])
def sky_pack(objects: pd.DataFrame, breakups: pd.DataFrame, countries: pd.DataFrame, fleets: pd.DataFrame) -> pd.DataFrame:
    o = in_order(objects)
    start = (pd.to_datetime(o["start_date"]) - EPOCH).dt.days.to_numpy()
    launch = (pd.to_datetime(o["launch_date"]) - EPOCH).dt.days.to_numpy()
    end = (pd.to_datetime(o["end_date"]) - EPOCH).dt.days
    # A day at least, and 0 for what has no end.
    lasted = (end - start).clip(lower=1).where(o["fate"] == "down").fillna(0).astype(int)
    country = {s: i for i, s in enumerate(countries.sort_values(["launched", "state"], ascending=[False, True])["state"])}
    fleet = {f: i + 1 for i, f in enumerate(fleets.sort_values(["launched", "fleet"], ascending=[False, True])["fleet"])}
    names = o["name"].str.extract(r"^([^\W\d_][^0-9]*?)[ -]*[0-9]", expand=False)
    # Pieces of the ranked breakups, by rank; 0 for everything else.
    broke = breakups.set_index("parent_id")
    event = o["parent_id"].map(broke["rank"]).where(o["kind"] == "debris").fillna(0).astype(int)
    return pd.DataFrame(
        [
            {
                "packed_through": pd.Timestamp(o["launch_date"].max()).date(),
                "objects": len(o),
                # Differences, because small numbers that repeat compress well.
                "start": pack(np.diff(start, prepend=0), "<u2"),
                "since_launch": pack(start - launch, "<u2"),
                "lasted": pack(lasted, "<u2"),
                "first_km": pack(km(o["first_km"]), "<u2"),
                "latest_km": pack(km(o["latest_km"]), "<u2"),
                "inclination": pack(np.rint(o["inclination"].fillna(60)).clip(0, 180).astype(int), "u1"),
                # 0 is a circle, 250 falls straight down.
                "eccentricity": pack(np.rint(o["eccentricity"].fillna(0).clip(0, 1) * 250).astype(int), "u1"),
                # bits 0-1: kind; bits 2-3: fate; bit 4: still working.
                "flags": pack(o["kind"].map(KINDS.index) + o["fate"].map(FATES.index) * 4 + o["working"].astype(int) * 16, "u1"),
                "country": pack(o["state"].map(country), "u1"),
                "fleet": pack(names.map(fleet).where(o["kind"] == "satellite").fillna(0).astype(int), "u1"),
                "event": pack(event, "u1"),
            }
        ]
    )
