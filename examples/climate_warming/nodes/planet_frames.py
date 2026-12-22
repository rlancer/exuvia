"""One map per year, packed for a GPU.

Each cell's yearly mean against its own 1850-1900 mean for the same calendar
months (so a year still in progress compares like with like), quantized to
0.1 °C in one signed byte per cell: 2,592 bytes a year, base64 in a string
column. A view decodes the column straight into a 3D texture, which makes the
graphics card interpolate between places and between years.

Rows run from 87.5°S to 87.5°N and, within a row, from 177.5°W to 177.5°E.
"""

from __future__ import annotations

import base64

import duckdb
import exuvia
import numpy as np
import pandas as pd

STEP_C = 0.1


@exuvia.node(key=["year"])
def planet_frames(planet_grid: duckdb.DuckDBPyRelation) -> pd.DataFrame:
    cells = duckdb.sql(
        """
        with base as (
            select lat, lon, month, avg(anomaly_c) as base_c
            from planet_grid
            where year between 1850 and 1900
            group by all
        )
        select
            g.year, g.lat, g.lon,
            avg(g.anomaly_c - b.base_c) as anomaly_c,
            count(*) as months
        from planet_grid g
        join base b using (lat, lon, month)
        group by all
        order by g.year, g.lat, g.lon
        """
    ).df()

    rows = []
    for year, frame in cells.groupby("year", sort=True):
        if len(frame) != 36 * 72:
            raise ValueError(f"{year} has {len(frame)} cells, expected {36 * 72}")
        packed = np.clip(np.rint(frame["anomaly_c"].to_numpy() / STEP_C), -127, 127).astype("int8")
        weight = np.cos(np.radians(frame["lat"].to_numpy()))
        rows.append(
            {
                "year": int(year),
                "months": int(frame["months"].max()),
                "anomaly_c": round(float(np.average(frame["anomaly_c"], weights=weight)), 3),
                "cells": base64.b64encode(packed.tobytes()).decode("ascii"),
            }
        )
    return pd.DataFrame(rows)
