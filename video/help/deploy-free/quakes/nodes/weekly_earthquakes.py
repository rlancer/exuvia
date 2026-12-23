import httpx
import pandas as pd
import exuvia

FEED_URL = "https://earthquake.usgs.gov/earthquakes/feed/v1.0/summary/all_week.geojson"


@exuvia.node(
    schedule="0 7 * * *",
    chart={
        "title": "Earthquakes — Past 7 Days (USGS)",
        "mark": {"type": "circle", "tooltip": True},
        "projection": {"type": "equalEarth"},
        "encoding": {
            "longitude": {"field": "longitude", "type": "quantitative"},
            "latitude": {"field": "latitude", "type": "quantitative"},
            "size": {
                "field": "mag",
                "type": "quantitative",
                "scale": {"rangeMax": 400},
                "legend": {"title": "Magnitude"},
            },
            "color": {
                "field": "depth_km",
                "type": "quantitative",
                "scale": {"scheme": "viridis", "reverse": True},
                "legend": {"title": "Depth (km)"},
            },
        },
    },
)
def weekly_earthquakes():
    """Worldwide earthquakes of the past 7 days from the USGS, refreshed every morning.

    Each point is one seismic event — circle size shows magnitude, colour shows depth.
    Hover for place name and time.
    """
    r = httpx.get(FEED_URL, timeout=30)
    r.raise_for_status()
    features = r.json()["features"]

    rows = []
    for f in features:
        props = f["properties"]
        lon, lat, depth = f["geometry"]["coordinates"]
        rows.append(
            {
                "place": props["place"],
                "time": pd.Timestamp(props["time"], unit="ms"),
                "mag": round(props["mag"], 1) if props["mag"] is not None else None,
                "depth_km": round(depth, 1),
                "longitude": round(lon, 4),
                "latitude": round(lat, 4),
                "url": props["url"],
                "type": props["type"],
            }
        )

    df = pd.DataFrame(rows)
    return df.sort_values("time", ascending=False).reset_index(drop=True)
