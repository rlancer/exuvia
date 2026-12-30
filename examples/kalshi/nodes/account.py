"""Your balance, read with your own key. With no key yet, one row that says so."""

import exuvia


@exuvia.node(params=["kalshi_env"])
def account():
    import pandas as pd

    from lib import kalshi

    env = exuvia.param("kalshi_env").strip().lower()
    row = {"connected": False, "environment": env, "cash": None, "in_positions": None}
    if kalshi.has_key():
        b = kalshi.get("/portfolio/balance", account=env)
        row |= {"connected": True, "cash": float(b["balance_dollars"]), "in_positions": float(b["portfolio_value_dollars"])}
    return pd.DataFrame([row]).astype({"cash": "float64", "in_positions": "float64"})
