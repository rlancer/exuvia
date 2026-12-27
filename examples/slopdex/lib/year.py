"""The year This Year in Slop is about."""

from __future__ import annotations

from datetime import date


def report_year(today: date) -> int:
    """This year from 16 December, and until then last year: a report made in January is about the year before."""
    return today.year if (today.month, today.day) > (12, 15) else today.year - 1
