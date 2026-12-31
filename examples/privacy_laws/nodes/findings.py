"""One small research agent per state, with its own context, tools and page memory."""

import datetime as dt
import json
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

import exuvia
import httpx  # noqa: F401 - here, once: two threads that load it at the same time can fail
import pandas as pd
from exuvia import llm, web

REREAD_AFTER = 25  # days: a run asks again about the states read longer ago than this
AT_ONCE = 12  # states
SPEND = 6.00  # dollars, at most, for one run


@dataclass
class Finding:
    field: str
    value: str
    quote: str
    url: str


@exuvia.node(partition_by="state", key=["state", "field"], timeout=1800, retries=1)
def findings(states):
    """What the act of each state says, with the sentence behind every value. Asks again about a state after 25 days."""
    from lib.questions import FIELDS, RULES

    today = dt.date.today()
    read_on = exuvia.state()  # {state: the day it was last read}
    have = set(exuvia.partitions())
    kept = pd.read_parquet("data/findings.parquet")  # the answers this example comes with
    for state, day in kept.groupby("state")["read_on"].max().items():
        if state not in have:
            read_on[state] = day
    due = [s for s in states["state"] if (today - dt.date.fromisoformat(read_on.get(s, "2000-01-01"))).days > REREAD_AFTER]
    if due and not (os.environ.get("OPENROUTER_API_KEY") or os.environ.get("EXUVIA_NODE_LLM_BASE_URL")):
        print(f"No OPENROUTER_API_KEY: {len(due)} states are due to be read again and keep the answers they have.")
        due = []
    first = kept[~kept["state"].isin(have | set(due))]
    if len(first):
        exuvia.save(first)

    llm.limit(cost=SPEND)
    rules = RULES.format(today=today)

    def research(state):
        try:
            return state, *ask(state, rules, FIELDS), None
        except Exception as e:  # noqa: BLE001 - one state's trouble is not the others', which are paid for
            return state, None, None, f"{type(e).__name__}: {e}"

    failed = {}
    with ThreadPoolExecutor(AT_ONCE) as pool:
        for n, done in enumerate(as_completed([pool.submit(research, s) for s in due]), 1):
            state, rows, run, error = done.result()
            exuvia.progress(n, len(due), unit="states")
            if error or not rows:
                failed[state] = error or run.stopped
                print(f"{state}: nothing kept ({failed[state]}); what it had before stays")
                continue
            read_on[state] = today.isoformat()
            # Kept from here on, whatever happens to the run: the next one starts after it.
            exuvia.save(pd.DataFrame([{"state": state, **r, "read_on": today.isoformat()} for r in rows]))
    print("spent", llm.spent())
    if due and len(failed) == len(due):  # not one: say so, rather than succeed with nothing new
        raise RuntimeError(f"none of the {len(due)} states could be read: {next(iter(failed.values()))}")


def ask(state, rules, fields):
    from lib.questions import FINDER, official, problem

    reader = web.Reader(model=FINDER)
    refused = 0

    def submit(findings: list[Finding]) -> None:
        """Submit one finding for each field. quote is one sentence or clause copied exactly from the page at url, a page you have opened, and it has to show the value."""
        nonlocal refused
        wrong = [f"no finding for {f}" for f in fields if f not in {x.field for x in findings}]
        for x in findings:
            if x.field in fields and (p := problem(x.field, x.value.strip().lower())):
                wrong.append(p)
        # The two first times, a quote that isn't there goes back to the model; after that it is kept, marked.
        if refused < 2:
            for x in findings:
                c = reader.check(x.url, x.quote)
                if not c.found:
                    wrong.append(f"{x.field}: the quote is {c.status} {x.url}. {c.error or 'Copy it exactly from open_page.'}")
        if wrong:
            refused += 1
            raise ValueError("; ".join(wrong))

    run = llm.run_tools(
        f"State: {state}\nFind:\n" + "\n".join(f"- {k}: {v}" for k, v in fields.items()),
        tools={**reader.tools(), "submit": submit}, finish="submit", parallel=4, model=FINDER, system=rules,
        max_turns=18, max_tool_errors=10, max_tokens=6000, max_result_chars=14000, timeout=180,
    )
    if run.answer is None:
        return [], run
    rows = {}
    for f in run.answer["findings"]:
        if f["field"] not in fields:
            continue
        c = reader.check(f["url"], f["quote"])
        rows[f["field"]] = {
            "field": f["field"], "value": f["value"].strip().lower(), "quote": f["quote"], "url": f["url"], "quote_check": c.status,
            "official": official(f["url"]), "passage": c.passage, "pages_read": len(reader.pages),
            "calls": json.dumps([[name, args, ok] for name, args, _, ok in run.calls], default=str)[:20000],
        }
    return list(rows.values()), run
