"""Taxi rides over one month: made up, from a fixed seed, so every take has the same rows."""
import exuvia


@exuvia.node(
    key=["ride_id"],
    chart={
        "mark": {"type": "point", "opacity": 0.5},
        "encoding": {
            "x": {"field": "distance_km", "type": "quantitative"},
            "y": {"field": "fare", "type": "quantitative"},
            "color": {"field": "payment"},
        },
    },
)
def rides():
    import numpy as np
    import pandas as pd

    rng = np.random.default_rng(7)
    n = 6000
    zones = np.array(["Downtown", "Airport", "Harbor", "Old Town", "University", "Riverside"])
    zone = rng.choice(zones, n, p=[0.32, 0.12, 0.14, 0.18, 0.12, 0.12])
    distance = np.round(0.5 + rng.gamma(2.0, 2.2, n) + np.where(zone == "Airport", 14, 0), 1)
    minutes = np.round(distance * rng.uniform(2.2, 4.0, n) + rng.uniform(2, 8, n)).astype(int)
    start = pd.Timestamp("2026-10-01")
    pickup = start + pd.to_timedelta(np.sort(rng.uniform(0, 31 * 24 * 60, n)), unit="min")
    # Surge pricing: late at night, one ride in three costs up to twice as much.
    late = (pickup.hour >= 22) | (pickup.hour < 3)
    surge = np.where(late & (rng.uniform(size=n) < 0.35), np.round(rng.uniform(1.3, 2.0, n), 1), 1.0)
    fare = np.round((3.5 + distance * 1.9 + minutes * 0.35) * surge, 2)
    payment = rng.choice(np.array(["card", "cash", "app"]), n, p=[0.55, 0.15, 0.30])
    tip = np.where(payment == "cash", 0.0, np.round(fare * rng.choice([0, 0.1, 0.15, 0.2, 0.25], n), 2))
    passengers = rng.choice([1, 1, 1, 1, 2, 2, 3, 4], n)
    rating = np.where(rng.uniform(size=n) < 0.2, np.nan, rng.choice([3, 4, 5, 5, 5], n))
    return pd.DataFrame(
        {
            "ride_id": np.arange(1, n + 1),
            "pickup": pickup.floor("min"),
            "zone": zone,
            "distance_km": distance,
            "fare": fare,
            "tip": tip,
            "payment": payment,
            "rating": rating,
            "surge": surge,
            "minutes": minutes,
            "passengers": passengers,
        }
    )
