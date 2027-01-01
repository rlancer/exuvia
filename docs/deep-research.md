# Deep research

Deep research is a model that searches the web, reads what it finds, searches
again, and writes an answer with sources. Exuvia is not a better way to do that
once. It is a way to do it **again**: the same questions next month, with the
quote behind each answer checked by code, and a record of what changed.

The [state privacy laws example](https://github.com/rlancer/exuvia/tree/main/examples/privacy_laws)
is a finished one, with its answers, so it opens without a key
([see it live](https://exuvia.run/demos/privacy-laws/)).

## Which to use

| You have | Use |
|---|---|
| One question, once | A research product (ChatGPT, Claude, Gemini, Perplexity) or a single agent |
| A question whose next step depends on the last answer | A single agent, or one that directs others |
| A report to read, not a table to keep | A research product: writing is what it is good at |
| Pages behind a login, or built by JavaScript | An agent with a browser |
| The same fields for 50 states, 200 vendors or 1,000 papers | A graph, if you will refresh it or have to defend it. Otherwise try one agent first |
| Answers that somebody has to check, correct and keep current | A graph |
| Your own documents | [Document search](document-search.md) |

**A graph is not more accurate by itself.** In the example, one agent and the
graph both got 98 of 98 dates and thresholds right. A second try with one agent
got 97. One agent cost $0.29 to $0.39, and the graph about $5
([the comparison](https://github.com/rlancer/exuvia/tree/main/examples/privacy_laws#a-graph-or-one-agent)).
The money buys the checked quotes, the refresh and the corrections. If you need
none of those, don't build one.

## What exuvia does not do

- **It does not plan the research.** The graph is fixed before it runs: you
  decide what is asked, and of what. A node can't add another node because of what it
  read. Inside a node a model is free to search as it likes
  (`llm.run_tools`), so put the open-ended part there.
- **It does not find the list for you.** Every row starts from a table of what
  to cover. If finding that list is the hard part ("every startup that
  does X"), a graph only makes a wrong list look finished.
- **It reads plain pages and PDFs**, not ones that need a browser or a sign-in.
- **It does not write the report.** A view or a node can, from the table.
- **A checked quote is not a true answer.** The page may be old, or wrong.

## How to build one

```text
what to cover ─▶ findings ─▶ judged ─┐
                                     ├─▶ matrix ─▶ changes ─▶ a view
                       corrections ──┘
```

**1. Start from the list**, and join everything to it with a `left join`, so
what nobody found shows as missing rather than not at all.

**2. One small agent for each item**, with its own context, saved as it is done:

```python
# nodes/findings.py
import exuvia
import pandas as pd
from exuvia import llm, web


@exuvia.node(partition_by="state", key=["state", "field"], timeout=1800, retries=1)
def findings(states):
    """What the act of each state says, with the sentence behind it."""
    llm.limit(cost=5)                              # dollars, for this run
    done = set(exuvia.partitions())
    for state in states["state"]:
        if state in done:
            continue
        reader = web.Reader()

        def submit(value: str, quote: str, url: str) -> None:
            """Submit the answer. quote is copied exactly from the page at url."""
            check = reader.check(url, quote)
            if not check.found:
                raise ValueError(f"the quote is {check.status}: copy it exactly")   # the model tries again

        run = llm.run_tools(f"When did {state}'s consumer privacy act take effect? (YYYY-MM-DD, or: no law)",
                            tools={**reader.tools(), "submit": submit}, finish="submit", parallel=4)
        if run.answer:
            exuvia.save(pd.DataFrame([{"state": state, "field": "effective_date", **run.answer}]))
```

- [`exuvia.save()`](partitioned-nodes.md) keeps each state as it is done. A run
  that is stopped goes on where it was, rather than paying for everything twice.
- `llm.limit()` stops a run that costs more than you meant (use
  `llm.limit(tokens=...)` on providers such as Anthropic's API that do not
  report per-call cost; see [A model from a node](agent.md)).
- `web.Reader` keeps the text of each page the model opened, so the quote is
  checked against what it was shown ([Web research](agent.md)).
- The example runs a dozen states at once, on threads.

**3. Send a quote that isn't there back to the model**, as `submit` does. In an
earlier version that only marked them, 34 of 111 answers had a quote that code
could not find on the page. With this, all 150 were found.

**4. Say exactly what is asked.** "The threshold" has two answers when a law was
amended. Say which day it is, and what counts, before you look for a better model.

**5. Try to refute it.** Give the answers to another model than the one that found
them, and mark what it disputes. It can cost more than the research did, so
judge again only what changed. Three things we got wrong at first:

- Ask for the reason before the verdict. A model that decides first argues for what it said.
- Don't count a verdict whose web search failed: `run.calls` says which calls did.
- Plant a few wrong answers and see whether it finds them. One that agrees with
  everything looks just as good until you do.

**6. Let people correct it.** An [editable table](editable-tables.md) with an
`override` column stands over what the models find, in every later run.

**7. Say what changed.** Keep the last checked answers in
[`exuvia.state()`](state.md), compare, and [post](timeline.md) the difference.
Leave out answers in doubt, or the news is the model changing its mind.

## What the research on it says

- Anthropic's research system has one agent direct several, then another
  adds the citations. It used about 15 times the tokens of a chat
  ([Anthropic](https://www.anthropic.com/engineering/multi-agent-research-system)).
- LangChain found that parallel agents help to gather, and that the writing is best done in
  one go ([LangChain](https://www.langchain.com/blog/open-deep-research)).
- Citations are the weak part. One audit of research products found 40 to 80% of them
  accurate ([DeepTRACE](https://arxiv.org/abs/2509.04499)). Another found 3 to 13% of the
  addresses made up ([2604.03173](https://arxiv.org/abs/2604.03173)).
- Finding *everything* is harder than reading it. On broad collection tasks the
  best system finished 5% without a mistake
  ([WideSearch](https://arxiv.org/abs/2508.07999)).
