"""Kalshi's odds as one number: the average of the tenths, each weighed by its chance."""

import exuvia


def falling(chances):
    """A higher bar can't be likelier than a lower one: neighbours out of order share their average."""
    blocks = []
    for p in chances:
        blocks.append([p, 1])
        while len(blocks) > 1 and blocks[-2][0] < blocks[-1][0]:
            q, n = blocks.pop()
            p0, n0 = blocks[-1]
            blocks[-1] = [(p0 * n0 + q * n) / (n0 + n), n0 + n]
    return [p for p, n in blocks for _ in range(n)]


@exuvia.node(key=["month", "measure"])
def kalshi_number(kalshi_prices):
    import pandas as pd

    rows = []
    for (month, measure), g in kalshi_prices.groupby(["month", "measure"]):
        g = g.sort_values("above")
        above, over = [round(a, 1) for a in g["above"]], falling(g["chance"].clip(0, 1))
        # "Above 0.2%" less "above 0.3%" is the chance of 0.3%. The ends hold whatever is beyond them.
        odds = {above[0]: 1 - over[0], round(above[-1] + 0.1, 1): over[-1]}
        for a, b, p, q in zip(above, above[1:], over, over[1:], strict=False):
            odds[round((a + 0.1 + b) / 2, 2)] = p - q
        rows.append((month, measure, sum(v * p for v, p in odds.items()), max(odds, key=odds.get), len(g)))
    return pd.DataFrame(rows, columns=["month", "measure", "kalshi", "likeliest", "markets"])
