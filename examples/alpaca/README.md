# Alpaca trend backtest

Compare a long-or-cash strategy with buying and holding the same instrument.
The **Trend vs. buy and hold** view switches between growth of $1 and drawdown
from the running peak. Both strategies pay the same costs per fill.

## Try it without credentials

From the repository root, with Exuvia installed, run the public crypto example.

```sh
exuvia run examples/alpaca --param symbol=BTC/USD
exuvia serve examples/alpaca
```

In **Parameters**, set `symbol` to `BTC/USD` and open the **performance** view.
To compare costs, change `fee_bps` or `slippage_bps` and run stale nodes.
Exuvia reuses the saved prices. Set the symbol default in `exuvia.json` to
`BTC/USD` if you want the daily schedule to refresh this series.

## Run SPY or another US stock or ETF

On a hub, [connect Alpaca Market Data](../../docs/data-sources.md#alpaca-market-data)
to the project. Locally, supply an Alpaca OAuth access token in
`ALPACA_ACCESS_TOKEN` through your environment. Run `exuvia run examples/alpaca`
for SPY or add `--param symbol=QQQ`. The source requests adjusted SIP prices
from 2016 for equities and public bars from 2023 for US crypto pairs.
Only completed days through yesterday are requested. The scheduled run at
06:00 New York time uses the default symbol. To fetch again on demand, run
`exuvia run examples/alpaca prices --force` and then run stale nodes.

## How the simulation works

- The first 50 closes warm up the moving average. The next open is the first
  opportunity to invest for both strategies. Trend buys when the prior close
  exceeded its trailing 50-session mean and exits otherwise. The old position
  earns the overnight move. A fill at the open changes the intraday exposure.
- A fill costs 1 basis point in fees plus 4 in slippage by default. An open
  position is marked to the last close without a forced exit. Cash earns zero.
  Sharpe uses the sample standard deviation of daily returns and 252 sessions
  per year for equities or 365 for crypto. Drawdown includes the initial $1.
- Each price refresh replaces the full series so later corporate actions can
  revise past adjusted prices consistently. The simulation uses available bars
  and assumes fractional positions and immediate fills. It does not model
  missing sessions, liquidity, taxes or point-in-time index membership.

This is a historical simulation. It never submits orders.
