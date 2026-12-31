# State privacy laws: research you can rerun and check

> **Live demo:** **[exuvia.run/demos/privacy-laws/](https://exuvia.run/demos/privacy-laws/)**, built on GitHub Actions with `exuvia publish-view` and served as static files with no backend ([how it works](https://exuvia.run/docs/deploy-free/)).

Which US states have a comprehensive consumer privacy law, when each took
effect, how many consumers' data brings a business under it, and whether a
business must be given time to fix a violation. Models read the web and fill
in 150 answers. Every answer comes with a sentence from the page it is from,
and code checks that the sentence is there.

This is **deep research as a graph**: worth it when the same questions come back
every month and somebody has to stand behind the answers. For a question asked
once, a single research agent is cheaper and was as accurate here. The
[comparison](#a-graph-or-one-agent) is below, and
[Deep research](../../docs/deep-research.md) says when to use which.

It is not legal advice: read the statute before you rely on an answer.

## Run it

```bash
uvx exuvia run examples/privacy_laws
uvx exuvia serve examples/privacy_laws
```

Open [http://127.0.0.1:7420](http://127.0.0.1:7420) and **Views → State
privacy laws**. This needs no key: the example comes with the answers read on
December 31, 2026.

**To ask again**, add a key from [OpenRouter](https://openrouter.ai) and run the
research:

```bash
uvx exuvia env set OPENROUTER_API_KEY examples/privacy_laws    # asks for the key
uvx exuvia run examples/privacy_laws findings --force
uvx exuvia run examples/privacy_laws
```

Only states last read more than 25 days ago are asked about. **Expect about $4
for all 50**, about $1 to read and $3 to review, most of it for web searches. Each of
the two steps stops calling models at $6 (`SPEND`), and starts once more by itself if it
fails, so set `SPEND` to half of what you would mind losing. For a monthly refresh, add
`schedule="0 6 1 * *"` to the decorator of `findings`: that spends money every
month, so it is not on by default.

## What is in it

| Node | What it does |
|---|---|
| `states` | the 50 states. Everything starts from this list, so a state nobody found anything on shows as missing |
| `findings` | one small agent per state, with its own search, page reader and context. A quote that is not on the page goes back to the model, twice, before it is kept and marked |
| `judged` | another model tries to refute each answer, and gives its reason before its verdict. It judges a state again only when its answers or quotes changed |
| `corrections` | what a person found to be otherwise. It stands over what the models find, in every later run |
| `matrix` | every state and question, with how far to trust the answer |
| `changes` | what is no longer what it was, with a post on the timeline. Only answers that were checked or corrected count, so a model's change of mind is not news |

The questions are in `lib/questions.py`. **Their wording did more for accuracy than
the choice of model.** "How many days to cure" was answered 60 for Maryland until
the question said whether a period the attorney general *may* give counts.

`status` in `matrix`:

| Status | |
|---|---|
| `corrected` | entered by a person |
| `checked` | the quote is on the page, and the second model did not refute the answer |
| `not judged`, `not confirmed` | the quote is on the page, but the second model has not looked, or could not settle it |
| `disputed` | the second model disagrees |
| `quote not found`, `page did not open` | the quote could not be checked |
| `missing` | nothing was found |

`checked` does not mean true: a page can be out of date and quoted correctly.

## If a run is stopped

`findings` and `judged` save each state as it is done
([`exuvia.save`](../../docs/partitioned-nodes.md)). We killed a run with 26
states done. The next one asked only about the other 24, and took a minute.

## A graph or one agent

The same questions put to one agent with the same tools and the cheap model, twice, against
this graph. *Right* counts the dates and thresholds of 49 states that agree with
three published trackers. Florida is left out, since they disagree on whether
its law counts.

| | One agent, first time | One agent, second time | This graph |
|---|---|---|---|
| Right | 98 of 98 | 97 of 98 | 98 of 98 |
| Cost | $0.29 | $0.39 | about $5 |
| Time | 4.6 minutes | 5.7 minutes | about 4 minutes |
| Quote checked by code | none | none | 150 of 150 |
| Stopped halfway | starts again | starts again | goes on |

- **It was not more accurate.** One agent did as well for less than a tenth of
  the cost. What the graph adds is the quote behind each answer, a refresh that
  says what changed, and corrections that last.
- **The days to cure are not scored**: the trackers don't agree on them. The two
  single agents disagreed with each other on Maryland and Montana.
- **The reviewer refuted nothing** in the answers kept here, and is most of the cost.
  It can: given an expired cure period for Oregon, it said so and gave the right
  value. Given an old threshold for Montana, it ran out of turns, and the state
  showed as `not judged`. Delete `judged`, and its lines in `matrix.sql` and
  `corrections.py`, if you would rather check by hand.
- **Two models did the reviewing.** The first one's web search ran out of credit
  partway, and it still called answers supported. Those 28 states were reviewed again
  by the model in `lib/questions.py`. Now a state whose search failed is `not judged`.
- **The graph's figures come from several runs**, December 31, 2026. The run whose
  answers are kept here was killed partway, so its cost is estimated from the 24
  states read after that ($0.54). It reviewed 47 states for $5.34. Exuvia now
  reads a conversation's earlier turns from the provider's cache, and in a later
  run 23 states cost $1.85. That run ran out of credit before it finished, so no
  full run has been measured with the cache on.
- One question, one day and one pair of models: it is a test, not a benchmark.

## Use it for your own question

Change `lib/questions.py` (what is asked, and `problem()`, which says what an
answer looks like) and `nodes/states.py` (what it is asked about). Then empty
`data/findings.parquet`, `data/judged.parquet` and `data/changes.parquet` of
their rows, since they answer these questions. To pass your answers on with the project, run
`uv run python examples/privacy_laws/tools/keep_answers.py`.
