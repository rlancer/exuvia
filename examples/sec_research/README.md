# Research desk: themes and search over 10-Ks

A pilot for a team that takes in more research than it can read. It keeps an
index of documents that grows by the day, tracks which themes they raise
more or less over time, and searches them by meaning and by words. Here the
documents are the annual reports (10-K) of 24 large U.S. companies since
2021: 143 filings, about 19,000 passages.

Every theme comes with a sentence that is in the filing word for word, and
every search result with the filing it is from.

## Run it

It needs one key, from [OpenRouter](https://openrouter.ai), for a small
model that reads the filings and one that makes embeddings:

```bash
uvx exuvia env set OPENROUTER_API_KEY examples/sec_research   # asks for the key
uvx exuvia serve examples/sec_research
```

Open [http://127.0.0.1:7420](http://127.0.0.1:7420) and click **Run**.
The first run downloads the filings and reads them with the model, about 4
million tokens, in about 5 minutes. After that a run does only the days
whose filings changed. Then open **Views → Research desk**.

To use a gateway of your own instead, start the server with
`EXUVIA_NODE_LLM_BASE_URL` (see [The agent](../../docs/agent.md)); the two
models are named in `lib/models.py`.

## What is in it

| Stage | Node | What it does |
|---|---|---|
| Documents | `filing_list` | the filings to read, from `data/filings.csv` and `data/companies.csv` |
| Documents | `filings` | fetches each 10-K and keeps its risk factors and management's discussion, a partition per filing day |
| Documents | `passages` | cuts them into passages of about 1,400 characters |
| Search index | `passage_vectors` | an embedding per passage, made once |
| Search index | `centroids`, `vector_index`, `cluster_contents` | the passages sorted by cluster of similar ones |
| Search index | `keyword_index` | the passages of each word, with their BM25 weights, sorted by word |
| Search index | `search` | turns the `question` parameter into one SQL query over the index |
| Themes | `themes` | the themes and what counts as each, from `data/themes.csv` |
| Themes | `readings` | what a model finds in each filing: themes, how much they matter, the quote, and topics no theme covers |
| Themes | `theme_mentions`, `theme_trends`, `new_topics` | the readings of the filings in the list, counted by company and year |

**Change the themes** in `data/themes.csv`, then run `themes` again and what
follows from it. All filings are read again, because an old reading can't
say anything about a new theme. **Add a company** in `data/companies.csv`,
then find its filings with `tools/find_filings.py 2021-01-01` (a scan of six
years of daily files, about 6 minutes); without a date the tool looks only
for new filings of the companies already there. An edited file in `data/`
does not make a node stale by itself, so run `filing_list` or `themes` by
hand (`exuvia run examples/sec_research filing_list --force`, then
`exuvia run examples/sec_research`).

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

Measured on this project's 18,857 passages and 12 questions: the 12 clusters
it reads hold 96% of the ten passages an exact search ranks first (98% when
kept to one company), and the whole query, meaning and words, takes about 40
ms on a local disk.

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

The filings come from [a public dataset](https://huggingface.co/datasets/lfqian/sec-edgar-feed)
of EDGAR's daily feed, kept by a third party. The SEC serves the same files
at sec.gov to programs that say who they are.
