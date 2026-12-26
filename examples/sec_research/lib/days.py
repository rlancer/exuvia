"""Work only on the filing days whose content changed since the node's last run."""

from __future__ import annotations

import hashlib

import exuvia
import pandas as pd


def changed(table: pd.DataFrame, columns: list[str], recipe: str = "") -> pd.DataFrame:
    """The rows of the days that are new or differ from what this node did last.

    ``recipe`` is what else the result depends on (a model, a list of themes):
    a different one makes every day new. Call ``done`` for each day finished.
    """
    kept = exuvia.state().get("days", {})
    digests = {
        day: hashlib.sha256((recipe + rows[columns].to_csv(index=False)).encode()).hexdigest()[:16]
        for day, rows in table.groupby("filed_date", sort=True)
    }
    new = [day for day, digest in digests.items() if kept.get(str(day)) != digest]
    print(f"{len(new)} of {len(digests)} filing days to do")
    rows = table[table["filed_date"].isin(new)].copy()
    rows.attrs["digests"] = {str(day): digests[day] for day in new}
    return rows


def done(rows: pd.DataFrame, days: list[str]) -> None:
    """Remember these days, once the run that did them has succeeded."""
    kept = exuvia.state().get("days", {})
    exuvia.state()["days"] = {**kept, **{day: rows.attrs["digests"][day] for day in days}}
