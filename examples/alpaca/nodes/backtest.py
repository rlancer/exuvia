"""Hold when the previous close exceeded its 50-session average. Trade at the next open."""

import exuvia


@exuvia.node(params=["fee_bps", "slippage_bps"])
def backtest(prices):
    import pandas as pd

    fee = exuvia.param("fee_bps")
    slippage = exuvia.param("slippage_bps")
    cost = (fee + slippage) / 10_000
    if min(fee, slippage) < 0 or not 0 <= cost < 1:
        raise ValueError("Costs must be nonnegative and total less than 10,000 bps per fill.")

    bars = prices.sort_values("timestamp").reset_index(drop=True)
    if len(bars) <= 50 or bars["symbol"].nunique() != 1:
        raise ValueError("Use one symbol with at least 51 daily bars.")
    if not (bars[["open", "close"]] > 0).all().all():
        raise ValueError("Missing or nonpositive prices.")
    # Warm up on 50 closes. Both portfolios start with cash at the next open.
    close = bars["close"]
    signal = (close > close.rolling(50).mean()).shift(1).iloc[50:].astype(int)
    sample = bars.iloc[50:]
    intraday = sample["close"] / sample["open"]
    overnight = sample["open"] / close.shift(1).iloc[50:]
    results = []
    for name, position in (("Trend", signal), ("Buy and hold", signal * 0 + 1)):
        prior = position.shift(1, fill_value=0)
        fills = (position - prior).abs()
        # The old position earns the overnight gap. Apply costs only on changes.
        growth = (1 + prior * (overnight - 1)) * (1 - cost * fills) * (1 + position * (intraday - 1))
        equity = growth.cumprod()
        results.append(
            sample[["symbol", "timestamp"]].assign(
                strategy=name,
                position=position,
                fills=fills,
                daily_return=growth - 1,
                equity=equity,
                drawdown=equity / equity.cummax().clip(lower=1) - 1,
                cost_bps=fee + slippage,
            )
        )
    return pd.concat(results, ignore_index=True)
