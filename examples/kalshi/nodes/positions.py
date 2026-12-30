"""Every market you have held, open or settled, with the profit and fees Kalshi reports. Empty without a key."""

import exuvia

COLUMNS = {
    "ticker": "str",
    "series": "str",
    "contracts": "float64",
    "cost": "float64",
    "profit": "float64",
    "fees": "float64",
}


@exuvia.node(params=["kalshi_env"], key="ticker")
def positions(account):
    import pandas as pd

    from lib import kalshi

    env = exuvia.param("kalshi_env").strip().lower()
    held = {}
    if account["connected"].iloc[0]:
        # Settled positions move from the first list to the second, so reading them in this order misses none.
        live = kalshi.pages("/portfolio/positions", "market_positions", account=env, settlement_status="all", limit=1000)
        old = kalshi.pages("/historical/positions", "market_positions", account=env, limit=200)
        held = {p["ticker"]: p for p in old + live}
    return pd.DataFrame(
        [
            {
                "ticker": p["ticker"],
                "series": p["ticker"].split("-")[0],
                "contracts": float(p["position_fp"]),
                "cost": float(p["market_exposure_dollars"]),
                "profit": float(p["realized_pnl_dollars"]),
                "fees": float(p["fees_paid_dollars"]),
            }
            for p in held.values()
        ],
        columns=list(COLUMNS),
    ).astype(COLUMNS)
