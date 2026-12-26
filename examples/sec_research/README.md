# Research desk: themes and search over 10-Ks

> **Live demo:** **[exuvia.run/demos/sec-research/](https://exuvia.run/demos/sec-research/)**, built and refreshed every Monday on GitHub Actions with `exuvia publish-view` and served as static files with no backend ([how it works](https://exuvia.run/docs/deploy-free/)).

A pilot for a team that takes in more research than it can read. It keeps an
index of documents that grows by the day, tracks which themes they raise
more or less over time, and searches them by meaning and by words. Here the
documents are the annual reports (10-K) of 24 large U.S. companies since
2021: 144 filings, about 19,000 passages.

Every theme comes with a sentence that is in the filing word for word, and
every search result with the filing it is from.

## Run it

The SEC asks a program that downloads filings for an address to write to, so
give it yours:

```bash
uvx exuvia env set SEC_CONTACT --plain examples/sec_research   # your email address
uvx exuvia run examples/sec_research newest_reports reports_read theme_trends new_topics
uvx exuvia serve examples/sec_research
```

Open [http://127.0.0.1:7420](http://127.0.0.1:7420) and **Views → What could
go wrong**. This much needs no model: the example comes with its readings of
the filings, in `data/readings.parquet`.

**For the search index**, and to read new filings or other themes, add a key
from [OpenRouter](https://openrouter.ai) and click **Run** in the workbench:

```bash
uvx exuvia env set OPENROUTER_API_KEY examples/sec_research    # asks for the key
```

Then open **Views → Research desk**. The first run takes a few minutes. After
that a run fetches, embeds and reads only the days whose filings changed.

To use a gateway of your own instead, start the server with
`EXUVIA_NODE_LLM_BASE_URL` (see [The agent](../../docs/agent.md)); the two
models are named in `lib/models.py`.

## What is in it

| Stage | Node | What it does |
|---|---|---|
| Documents | `filing_list` | the 10-Ks each company in `data/companies.csv` has filed since 2021, from the SEC |
| Documents | `filings` | fetches each 10-K and keeps its risk factors and management's discussion, a partition per filing day |
| Documents | `passages` | cuts them into passages of about 1,400 characters |
| Documents | `newest_reports` | the risk factors of each company's latest 10-K, which the public page searches in the browser |
| Search index | `passage_vectors` | an embedding per passage, made once |
| Search index | `centroids`, `vector_index`, `cluster_contents` | the passages sorted by cluster of similar ones |
| Search index | `keyword_index` | the passages of each word, with their BM25 weights, sorted by word |
| Search index | `search` | turns the `question` parameter into one SQL query over the index |
| Themes | `themes` | the themes and what counts as each, from `data/themes.csv` |
| Themes | `readings` | what a model finds in each filing: themes, how much they matter, the quote, and topics no theme covers |
| Themes | `reports_read`, `theme_mentions`, `theme_trends`, `new_topics` | the filings that were read, and what was found, by company and year |

**Change the themes** in `data/themes.csv` and every filing is read again,
about 4 million tokens, because an old reading can't say anything about a new
theme. **Add a company** in `data/companies.csv`, with its CIK, and only its
own filings are fetched and read. An edited file in `data/` does not make a
node stale by itself, so run `themes` or `filing_list` by hand
(`exuvia run examples/sec_research filing_list --force`, then the rest). To
pass the new readings on with the project, run
`uv run python examples/sec_research/tools/keep_readings.py`.

## How the search works

The index borrows its layout from [turbopuffer](https://turbopuffer.com/docs/architecture),
a search service that keeps everything in object storage. Vectors are
grouped into clusters. A search compares the question with the center of
each cluster, then reads only the nearest 12, which takes a few reads of the
bucket instead of the whole index.

Here both indexes are ordinary node outputs, Parquet files with one row
group per cluster, and the search is ordinary SQL. So there is no service to
run, the index is versioned with the run that made it, and the query runs
with the reader's own access, in the view, the agent's `query_data` or
`POST /api/query`. Filters apply before ranking: a search kept to one
company looks in the nearest clusters that hold any of that company.

Reading a few clusters can miss a passage that sits in another. This is how
many of the ten passages closest in meaning are in the clusters it reads,
measured on this project's 18,922 passages in 138 clusters:

| Searches | 12 clusters | 24 clusters |
|---|---|---|
| 120 full questions | 85% | 93% |
| 400 sentences | 91% | 98% |
| 405 short phrases | 81% | 89% |

A second set of 80 questions gave 93% with 12, so expect 8 or 9 of the ten.
The search by words makes up for some of the rest, and is not counted here. To
miss less, raise `PROBES` in `lib/index.py`: it reads more for each search. With
12, the whole query, meaning and words, takes about 40 ms on a local disk.

On a synthetic index of a million vectors, read over HTTP from the same
machine, a search of 12 clusters fetched 11 MB of 482 MB. At today's size it
saves much less (about 9 MB of 25 MB), because DuckDB reads at least half a
megabyte at a time and a cluster here is 60 KB.

What turbopuffer has that this does not: it takes writes at any moment and
searches them at once, while here a new document is found after the index is
rebuilt (about 10 seconds at this size, and it rewrites the whole index each
time). It also keeps its clusters balanced as documents arrive, caches them
on fast disks and serves many searches at once. If you outgrow this, only
the index stage and `search` need replacing.

## Read the results with care

- **A 10-K lists a risk every year, news or not.** `theme_trends` counts the
  share of companies that discuss a theme as a real exposure, never the
  number of mentions. Nearly every company discusses cybersecurity every
  year, so that line says nothing.
- **The quote is checked; the judgment is not.** Code drops a quote that is
  not in the filing, but which theme it shows and how much it matters is the
  model's reading. Have someone check a sample before relying on it.
- **A small move in a cell can be noise.** Two readings of the same 143
  filings agreed on 96% of the filing and theme pairs. A cell of the table
  moved by 2 points on average and by 17 at most, which is four companies.
- **`year` is the year of filing.** For anything point in time use
  `filed_date`: nobody could read the report before it.
- **`new_topics` words each topic freely**, so one topic can stand in several rows.
- **Some reports have no management's discussion here**: JPMorgan, Chevron,
  Exxon Mobil and Deere print it in another part of the report, which this
  does not read. Their risk factors are there.
- **24 companies is a pilot**, not a sample of the market.

## Use your own documents

Replace `filing_list` and `filings`. The rest needs one row per part of a
document with `accession` (any id), `ticker`, `company`, `sector`,
`filed_date`, `year`, `part` and `text`. A project's readers can all search
everything in its index. If some people may not see some documents, set a
[data policy](../../docs/hub.md) for the published view on `vector_index` and
`keyword_index`, or keep those documents in a project of their own, and
remember that `theme_mentions` quotes them too. Check that your research
licenses allow sending the text to the model you use.

The filings come from [EDGAR](https://www.sec.gov/search-filings), the SEC's
public archive. `lib/feed.py` keeps under its limit of ten requests a second.
