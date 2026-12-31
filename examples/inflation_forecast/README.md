# Wall Street or Kalshi?

> **Live demo:** **[exuvia.run/demos/inflation-forecast/](https://exuvia.run/demos/inflation-forecast/)**, built on GitHub Actions with `exuvia publish-view` and served as static files with no backend ([how it works](https://exuvia.run/docs/deploy-free/)).

Who forecasts US inflation best: the banks, or the prediction market Kalshi? This
project scores both on 20 inflation reports, from August 2024 to September 2026. It is
the project behind the film [Who's best at forecasting inflation](https://exuvia.run/docs/videos/).

```sh
exuvia run examples/inflation_forecast
exuvia serve examples/inflation_forecast
```

It needs no key. Kalshi limits requests without one by IP address, so the first run
takes a few minutes, and longer on a cloud machine, which shares its address. Then
open the **scoreboard** view.

## How it is scored

- Every number is the seasonally adjusted change in prices over one month, against the
  figure as first released, never a later revision.
- `kalshi_prices` takes each market's price at 8pm New York time the evening before the
  report. `kalshi_number` turns "above 0.2%", "above 0.3%" and so on into one number: the
  average of the tenths, each weighed by its chance.
- A bank is compared with Kalshi only on the reports it forecast. Some are missing one to
  three of the 20.
- `draws` draws 20 reports again at random, 6,000 times, and counts how often each bank
  comes first. No bank's lead over Kalshi is larger than chance could explain.
- October and November 2025 are left out: the shutdown cancelled a report.
- In September 2025 Kalshi's markets closed on the report's first date, nine days before
  the delayed release.

## Where the numbers come from

- `data/forecasts.csv`: the banks' forecasts as printed in MNI's CPI previews, with a link
  for each. Wells Fargo's for May 2026 is from its own note, and Morgan Stanley's for July
  2025 from FinancialJuice. Many are given to one decimal only.
- `data/consensus.csv`: Bloomberg's consensus as MNI prints it.
- First-released figures: the Cleveland Fed's nowcasting data.
- Prices: Kalshi's public market data. Its
  [Developer Agreement](https://kalshi.com/developer-agreement) limits sharing its API
  data, so ask before you publish this project's outputs. The live demo's workbench leaves out
  the two tables of market prices (`WITHHELD` in `scripts/publish_demo.py`).

To score a new report, add the banks' forecasts to the two files and run the project.
Nothing here is investment advice.
