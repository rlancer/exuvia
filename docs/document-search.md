# Document search and RAG

Search a folder of documents by meaning, and answer questions from them with
the page each answer came from (retrieval-augmented generation, or RAG). It
takes no search server: the text, its embeddings and the index are node
outputs, stored as Parquet like any other table.

This page builds a small one over PDFs. For your project's own README and
plan, see [Documents](documents.md). To see one finished, the
[SEC filings example](https://github.com/rlancer/exuvia/tree/main/examples/sec_research)
searches 144 annual reports and follows what they worry about by year
([live demo](https://exuvia.run/demos/sec-research/)).

```text
documents ─▶ passages ─┐
                       ├─▶ hits ─▶ answer ─▶ a view
question ──▶ asked ────┘
```

## Before you start

- Put some PDFs in `data/documents/`. (To search documents you drop on the
  workbench, by their words and with no code, see [Files](files.md).) Both
  `pypdf` and `openai` already ship with exuvia, so no extra packages are
  needed for this example.
- Save a key: `exuvia env set OPENROUTER_API_KEY`. It pays for the embeddings
  and the answers, and the text of your documents is sent to the model
  provider. To keep the text in-house, use a model you host (see
  "Which models").
- Declare the question as a [run parameter](run-parameters.md) in
  `exuvia.json`:

```json
{"params": {"question": {"type": "string", "default": "How long do we keep customer data?"}}}
```

## Read the documents

One row a page. `exuvia.attach_file` keeps the original with the run, so the
app can show the page an answer came from
([versioned source files](nodes.md)).

```python
# nodes/documents.py
"""Every page of the PDFs in data/documents, as text, with the file it is from."""
from pathlib import Path

import exuvia
import pandas as pd


@exuvia.node(key=["doc", "page"])
def documents():
    from pypdf import PdfReader

    rows = []
    for path in sorted(Path("data/documents").glob("*.pdf")):
        ref = exuvia.attach_file(path, filename=path.name, media_type="application/pdf")
        for n, page in enumerate(PdfReader(path).pages, 1):
            rows.append({"doc": path.name, "page": n, "file_id": ref.id, "text": page.extract_text()})
    return pd.DataFrame(rows)
```

Documents can come from anywhere a node can reach: a bucket, an API, a mailbox,
or a machine that sends them with a [push node](push-nodes.md) (downstream
Python nodes can open pushed or upstream attached files with
`exuvia.open_file(file_id)` or `exuvia.read_file(file_id)`). For Word,
Excel or HTML, change the reader and keep the columns.

## Cut and embed them

An embedding is a list of numbers that stands for what a passage means. This
node makes one for each passage, and remembers in its [state](state.md) which
documents it has done. Only new and changed ones are paid for again.
[Partitioned](partitioned-nodes.md) by document, each run replaces the
documents it returns and leaves the rest.

```python
# nodes/passages.py
"""Pages cut into passages, each with its embedding. Only documents whose text changed are sent to the model."""
import hashlib

import exuvia
import pandas as pd


@exuvia.node(partition_by="doc", key=["doc", "page", "n"])
def passages(documents):
    from lib.embeddings import MODEL, embed

    done, rows = exuvia.state().get("done", {}), []
    for doc, pages in documents.groupby("doc"):
        digest = hashlib.sha256("\f".join([MODEL, *pages["text"]]).encode()).hexdigest()
        if done.get(doc) == digest:
            continue
        for page in pages.itertuples():
            for n, start in enumerate(range(0, len(page.text), 1200)):
                rows.append({"doc": doc, "page": page.page, "n": n, "text": page.text[start : start + 1400]})
        done = {**done, doc: digest}
    if not rows:
        return None  # nothing new: every partition stays as it is
    for row, vector in zip(rows, embed([r["text"] for r in rows]), strict=True):
        row["embedding"] = vector
    exuvia.state()["done"] = done
    return pd.DataFrame(rows)
```

```python
# lib/embeddings.py
import os

import numpy as np

MODEL = "openai/text-embedding-3-small"


def embed(texts: list[str]) -> list[np.ndarray]:
    import openai

    client = openai.OpenAI(api_key=os.environ["OPENROUTER_API_KEY"], base_url="https://openrouter.ai/api/v1")
    vectors = []
    for n in range(0, len(texts), 128):
        answer = client.embeddings.create(model=MODEL, input=texts[n : n + 128])
        # float32 keeps Parquet files and DuckDB scans half the size of Python's 64-bit float.
        vectors += [np.asarray(item.embedding, dtype=np.float32) for item in answer.data]
    return vectors
```

## Find the closest passages

The question gets an embedding from the same model, and DuckDB compares it
with every passage.

```python
# nodes/asked.py
"""The question, as a vector to compare the passages with."""
import exuvia
import pandas as pd


@exuvia.node(params=["question"], live=3600)
def asked():
    from lib.embeddings import embed

    question = exuvia.param("question")
    return pd.DataFrame([{"question": question, "embedding": embed([question])[0]}])
```

```sql
-- nodes/hits.sql
-- The six passages closest in meaning to the question.
-- The join leaves out documents that are gone, and gives the file as it is now.
-- live: 3600
select p.doc, p.page, d.file_id, p.text,
    list_cosine_similarity(p.embedding, a.embedding) as score
from passages p
join documents d using (doc, page)
cross join asked a
order by score desc
limit 6
```

## Answer from them

`exuvia.llm` calls the [configured model](agent.md). The numbers in the answer
point at rows of `hits`. `retries` covers the odd call that comes back empty.

```python
# nodes/answer.py
"""An answer from the passages found, with the number of each one it uses."""
import exuvia
from exuvia import llm


@exuvia.node(params=["question"], live=3600, retries=2)
def answer(hits):
    found = "\n\n".join(f"[{n}] {h.doc}, page {h.page}\n{h.text}" for n, h in enumerate(hits.itertuples(), 1))
    text = llm.complete(
        f"{found}\n\nQuestion: {exuvia.param('question')}",
        system="Answer in at most three sentences, from the numbered passages only, and cite them like [1]. "
        "If they do not say, answer that the documents do not say.",
    )
    return {"question": exuvia.param("question"), "answer": text}
```

A model can still get it wrong or cite the wrong passage, so show the source
beside the answer. If it must quote, check in code that the quote is in the
passage, and drop it if not: the SEC example does this for every sentence it
shows.

## Ask from an app

`asked`, `hits` and `answer` are [live nodes](live-nodes.md), so a question
typed in the app runs them. The same question within the hour is answered from
the stored output. `documents` is in `reads` because the file belongs to that
node.

```json
{"title": "Ask the documents", "runtime": "react", "entry": "App.tsx", "reads": ["documents", "hits", "answer"]}
```

```tsx
// views/ask/App.tsx
import { useState } from "react";
import { DocumentViewer, rows, useJson, useParams, useRefreshing, useTable } from "exuvia";

interface Hit { doc: string; page: number; file_id: string; text: string }

export default function App() {
  const [params, setParams] = useParams();
  const [draft, setDraft] = useState(String(params.question ?? ""));
  const [picked, setPicked] = useState(0);
  const hits = rows<Hit>(useTable("hits").data);
  const answer = useJson<{ answer: string }>("answer");
  const busy = useRefreshing("answer");
  const ask = () => { setPicked(0); void setParams({ ...params, question: draft }); };
  const hit = hits[picked];
  return (
    <main style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: 24, padding: 20 }}>
      <section>
        <input value={draft} onChange={(e) => setDraft(e.target.value)} onKeyDown={(e) => e.key === "Enter" && ask()} aria-label="Question" />
        <button onClick={ask}>Ask</button>
        <p>{busy ? "Reading…" : answer.data?.answer}</p>
        <ol>
          {hits.map((h, n) => (
            <li key={n}><button onClick={() => setPicked(n)}>{h.doc}, page {h.page}</button></li>
          ))}
        </ol>
      </section>
      {hit && <DocumentViewer file={hit.file_id} location={{ page: hit.page }} />}
    </main>
  );
}
```

Everyone who can open the app can ask, and each new question is paid for.

## Better results

- **Search by words too.** Embeddings miss names, codes and exact phrases. Add
  `search=["text"]` on `@exuvia.node` (or `-- search: text` in SQL) to build a
  declarative BM25/phrase index automatically, queryable from views with
  `useSearch` / `search`, from the HTTP API (`POST /api/nodes/{name}/search`),
  and by the agent with `search_data`. The SEC example also shows a manual
  keyword index merged with vectors for static bundles.
- **Cut at headings.** A passage about one thing is found more often than one
  that runs across two. Put the title or heading in the text you embed.
- **Filter first.** Keep the date, author or type as a column of `passages`,
  and put it in the `where` of `hits`.
- **Test it.** Write twenty questions whose answers you know, and count how
  often the right page is in `hits`. Run it again after every change.

## Themes over time

Search finds passages. To see what is talked about more each year, have a model
label each document once against a list of themes, and count the labels in SQL.
The SEC example does this: `readings` holds the labels with a quote for each,
and `theme_trends` counts them.

## As it grows

| Passages | How to search |
|---|---|
| up to about 50,000 | compare with all of them, as above |
| more | group them by likeness and read only the nearest groups: `centroids`, `vector_index` and `search` in the SEC example |
| many millions, or many searches a second | a search service, called from a node |

The middle one is still plain Parquet. It trades a few misses for reading less:
in the SEC example a search reads the 12 nearest of 138 groups and finds 8 or 9 of
the ten passages an exact search would. Reading 24 finds more, and short phrases
do worse than full questions.

Comparing with all of 20,000 passages took 0.3 seconds, and 100,000 took 0.9,
on four cores with float32 embeddings of 1,536 numbers.

## Which models

- **Embeddings** are an ordinary HTTP call in `lib/embeddings.py`. Use any
  provider, or a server of your own that speaks the OpenAI API: change
  `base_url`, `api_key` and `MODEL`. The next run then embeds every document
  again, because vectors from two models cannot be compared.
- **Answers** use the model set for `exuvia.llm`, or pass `model=`.

## What to know first

- **Scans have no text.** Run OCR in `documents` before you cut them.
- **When you remove a document**, call
  [`exuvia.drop_partitions()`](partitioned-nodes.md)
  inside `passages` to remove its old partition (or use
  [`exuvia.changed_files()`](files.md) with a folder node). Even without
  dropping it, the join in `hits` keeps removed documents out of results.
- **The viewer shows a page's text**, not its layout, and the text of some PDFs
  reads badly there
  ([#850](https://github.com/rlancer/exuvia/issues/850)). **Download
  original** always gives the file itself.
- **One project is one audience.** Everyone who can open the app searches every
  document in it. Give a set that fewer people may read a project of its own.
