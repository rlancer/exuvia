"""NOAAGlobalTemp v6.1: every month since January 1850, for the whole planet.

NOAA NCEI merges weather stations with ship and buoy sea-surface readings into
one gridded record: 36 x 72 cells of 5 degrees, land and ocean, no gaps (cells
with few early observations are reconstructed). A new file lands each month
under a name that carries its date, so the node reads the directory listing and
takes the newest. Anomalies are as published, against 1991-2020;
``planet_monthly`` and ``planet_frames`` re-base them to 1850-1900.
"""

from __future__ import annotations

import io
import re
import urllib.request

import exuvia
import h5py
import numpy as np
import pandas as pd

GRID_URL = "https://www.ncei.noaa.gov/data/noaa-global-surface-temperature/v6.1/access/gridded/"
FIRST_YEAR = 1850


def _get(url: str) -> bytes:
    req = urllib.request.Request(url, headers={"User-Agent": "exuvia-climate-warming-example/1.0"})
    with urllib.request.urlopen(req, timeout=90) as resp:
        return resp.read()


@exuvia.node(key=["lat", "lon", "year", "month"], schedule="0 6 * * 1", retries=2)
def planet_grid() -> pd.DataFrame:
    listing = _get(GRID_URL).decode("utf-8", "replace")
    files = re.findall(r'href="(NOAAGlobalTemp_v[\d.]+_gridded_s185001_e(\d{6})_c\w+\.nc)"', listing)
    if not files:
        raise RuntimeError(f"No gridded NOAAGlobalTemp file listed at {GRID_URL}")
    name, _ = max(files, key=lambda f: (f[1], f[0]))

    with h5py.File(io.BytesIO(_get(GRID_URL + name)), "r") as nc:
        anom = nc["anom"][:].astype("float32")
        lat = nc["lat"][:].astype("float32")
        lon = nc["lon"][:].astype("float32")
    anom = anom.reshape(anom.shape[0], len(lat), len(lon))
    anom[anom < -900] = np.nan

    month_no, lat_i, lon_i = np.meshgrid(
        np.arange(anom.shape[0]), np.arange(len(lat)), np.arange(len(lon)), indexing="ij"
    )
    return pd.DataFrame(
        {
            "year": (FIRST_YEAR + month_no.ravel() // 12).astype("int16"),
            "month": (month_no.ravel() % 12 + 1).astype("int8"),
            "lat": lat[lat_i.ravel()],
            # 0..360 as published; the map wants -180..180.
            "lon": (lon[lon_i.ravel()] + 180) % 360 - 180,
            "anomaly_c": anom.ravel(),
        }
    ).dropna(subset=["anomaly_c"])
