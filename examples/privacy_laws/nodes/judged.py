"""A second model tries to refute what the first one found."""

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass
from typing import Literal

import exuvia
import pandas as pd
from exuvia import llm, web

AT_ONCE = 12
SPEND = 6.00  # dollars, at most, for one run


@dataclass
class Verdict:
    field: str
    verdict: Literal["supported", "wrong", "cannot tell"]
    why: str
    better_value: str = ""


@exuvia.node(partition_by="state", key=["state", "field"], timeout=1800, retries=1)
def judged(findings):
    """Whether each value holds: a second model looks for the amendment, or the reading, that makes it wrong. Judges a state again only when its values changed."""
    from lib.questions import FIELDS, RULES

    done = exuvia.state()  # {state: a digest of the values it judged}
    have = set(exuvia.partitions())
    kept = pd.read_parquet("data/judged.parquet")
    now = {s: digest(rows) for s, rows in findings.groupby("state")}
    seeded = {s: rows for s, rows in kept.groupby("state") if s not in have and digest(rows) == now.get(s)}
    if seeded:
        done.update({s: now[s] for s in seeded})
        exuvia.save(pd.concat(seeded.values()))
    due = [s for s in now if done.get(s) != now[s]]
    can = os.environ.get("OPENROUTER_API_KEY") or os.environ.get("EXUVIA_NODE_LLM_BASE_URL")
    if due and not can:
        print(f"No OPENROUTER_API_KEY: {len(due)} states are not judged.")
        due = []

    llm.limit(cost=SPEND)
    rules = RULES.format(today=pd.Timestamp.today().date())
    by_state = dict(tuple(findings.groupby("state")))

    def judge(state):
        try:
            return state, ask(state, by_state[state], rules, FIELDS)
        except llm.LLMError as e:
            print(f"{state}: not judged ({e})")
            return state, None

    with ThreadPoolExecutor(AT_ONCE) as pool:
        for n, answer in enumerate(as_completed([pool.submit(judge, s) for s in due]), 1):
            state, rows = answer.result()
            exuvia.progress(n, len(due), unit="states")
            if rows is not None:
                done[state] = now[state]
                exuvia.save(rows)
    if gone := [s for s in have if s not in now]:
        exuvia.drop_partitions(gone)
    print("spent", llm.spent())


def digest(rows):
    said = sorted(zip(rows["field"], rows["value"], rows["quote"], strict=True))
    return hashlib.sha256(repr(said).encode()).hexdigest()[:16]


def ask(state, rows, rules, fields):
    from lib.questions import FINDER, JUDGE

    reader = web.Reader(model=FINDER)  # the cheap model carries the searches

    def verdicts(verdicts: list[Verdict]) -> None:
        """Give one verdict for each field. better_value: the right value, in the same form, when the verdict is wrong."""
        if missing := set(rows["field"]) - {v.field for v in verdicts}:
            raise ValueError(f"no verdict for {', '.join(sorted(missing))}")

    claims = "\n\n".join(
        f"{r.field}: {r.value}\n  meaning: {fields[r.field]}\n  quote ({r.quote_check}): {r.quote}\n  source: {r.url}\n  around it: {r.passage}"
        for r in rows.itertuples()
    )
    run = llm.run_tools(
        f"State: {state}. Another researcher claims this:\n\n{claims}\n\nTry to refute each value. Does the text support it, by the "
        "meaning given? Has a later amendment, or a date in the act itself, changed it by today? Search for one before you "
        "decide. Say supported only if you looked and it holds.",
        tools={**reader.tools(), "verdicts": verdicts}, finish="verdicts", parallel=4, model=JUDGE, system=rules,
        max_turns=8, max_tool_errors=8, max_tokens=5000, max_result_chars=6000, timeout=180,
    )
    if run.answer is None:
        raise llm.LLMError(run.stopped)
    said = {v["field"]: v for v in run.answer["verdicts"]}
    out = rows.drop(columns=["calls", "pages_read"])
    out["verdict"] = [said[f]["verdict"] for f in out["field"]]
    out["better_value"] = [(said[f].get("better_value") or "").strip().lower() for f in out["field"]]
    out["why"] = [said[f]["why"] for f in out["field"]]
    print(f"{state}: {run.turns} turns, {len(reader.pages)} pages, {run.usage}")
    return out
