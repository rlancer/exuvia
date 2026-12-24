"""Annualized daily Sharpe assumes zero interest on cash and a zero risk-free rate."""

import exuvia


@exuvia.node
def performance_summary(backtest):
    import math
    import pandas as pd

    rows = []
    for name, group in backtest.sort_values("timestamp").groupby("strategy"):
        returns = group["daily_return"]
        vol = returns.std()
        annual = 365 if "/" in group["symbol"].iloc[0] else 252
        rows.append(
            {
                "strategy": name,
                "total_return": group["equity"].iloc[-1] - 1,
                "max_drawdown": group["drawdown"].min(),
                "sharpe": returns.mean() * math.sqrt(annual) / vol if vol > 0 else None,
                "fills": group["fills"].sum(),
            }
        )
    return pd.DataFrame(rows)
