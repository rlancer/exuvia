"""What is asked about each state, and the models that answer.

The wording matters more than the models: "the threshold" has two answers when
a law was amended, "a right to cure" has two when it became optional. Say
which one is meant, here, and every state is read again (see `findings`)."""

import re

FINDER = "anthropic/claude-haiku-5.5"  # reads the web, one agent per state
JUDGE = "deepseek/deepseek-v4-pro"  # another model than the one it checks
SEARCHER = "deepseek/deepseek-v4.1-flash"  # carries the searches of JUDGE: it only passes the results on

FIELDS = {
    "effective_date": (
        "the date the state's comprehensive consumer data privacy act took effect, or will if it is enacted and not yet in "
        "force (YYYY-MM-DD). Where the act was later amended or replaced, the date the first version took effect"
    ),
    "threshold": (
        "how many consumers' personal data a business has to control or process in a year to be covered, under the main "
        "volume test in force today, or on the day the act takes effect if that is still to come (a whole number, no "
        "commas; none if the act has no such number)"
    ),
    "cure_days": (
        "how many days the attorney general HAS to give a business to fix a violation before enforcing, as the act stands "
        "today, or on the day it takes effect if that is still to come (a whole number; none if there is no such duty: "
        "it never existed, has expired, or is now at the attorney general's discretion)"
    ),
}
LABELS = {"effective_date": "In force", "threshold": "Consumers", "cure_days": "Days to cure"}

NO_LAW = "no law"
RULES = """Today is {today}. The questions are about COMPREHENSIVE consumer data privacy acts: not laws on health data, children,
biometrics, data brokers or breaches, and not acts limited to very large platforms.
Laws are amended. Report what holds today, not what was first enacted, and look for amendments and for dates on which a
provision ends. Prefer the statute or the bill on an official state site; a law firm's summary is second best.
If the state has enacted no such act, every value is "no law", with the best page that says so."""


def problem(field: str, value: str) -> str | None:
    """Why ``value`` is not an answer to ``field``, or None."""
    if value == NO_LAW:
        return None
    if field == "effective_date":
        return None if re.fullmatch(r"20\d\d-[01]\d-[0-3]\d", value) else f"effective_date is YYYY-MM-DD or no law, not {value!r}"
    return None if value == "none" or re.fullmatch(r"\d+", value) else f"{field} is a whole number, none or no law, not {value!r}"


def official(url: str) -> bool:
    """Whether a page is on a government's own site."""
    host = re.sub(r"^https?://", "", url).split("/")[0].split(":")[0].lower()
    return host.endswith((".gov", ".us")) or host.removeprefix("www.") in {"oregonlegislature.gov", "legis.la.gov"}
