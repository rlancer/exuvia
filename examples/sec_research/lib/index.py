"""A search index in plain Parquet, laid out the way turbopuffer lays out its own on object storage.

Vectors close to each other share a cluster. A search compares the question
with the centre of every cluster (a small table), then reads only the nearest
clusters. Written with one row group per cluster, those are a few byte ranges
of the file, on a disk or in a bucket, and never the whole of it. Keywords work
the same way: postings sorted by term, so a word is one range.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from typing import Any

import numpy as np
import pandas as pd
import pyarrow as pa

PROBES = 12  # clusters a search reads
K1, B = 1.2, 0.75  # BM25's usual constants
STOPWORDS = frozenset(
    "a about all also an and any are as at be been but by can could do does for from had has have how if in into is it "
    "its may might more most not of on or our other should such than that the their them these they this those to "
    "was we were what when where which who why will with would you your".split()
)


def unit(vectors: np.ndarray) -> np.ndarray:
    vectors = vectors.astype(np.float32)
    norms = np.linalg.norm(vectors, axis=1, keepdims=True)
    return vectors / np.where(norms == 0, 1.0, norms)


def _order_centres(centres: np.ndarray) -> np.ndarray:
    """Order centroids by nearest neighbour so similar clusters sit in adjacent Parquet row groups."""
    if len(centres) <= 2:
        return centres
    sims = centres @ centres.T
    np.fill_diagonal(sims, -2.0)
    seen = np.zeros(len(centres), dtype=bool)
    order = np.empty(len(centres), dtype=np.intp)
    cur = 0
    for step in range(len(centres)):
        order[step] = cur
        seen[cur] = True
        if step + 1 < len(centres):
            row = sims[cur].copy()
            row[seen] = -2.0
            cur = int(np.argmax(row))
    return centres[order]


def cluster(vectors: np.ndarray, count: int, rounds: int = 12, sample: int = 100_000) -> np.ndarray:
    """``count`` cluster centres (k-means on the sphere), the same ones for the same vectors."""
    rng = np.random.default_rng(0)
    points = unit(vectors[np.sort(rng.choice(len(vectors), min(sample, len(vectors)), replace=False))])
    centres = points[rng.choice(len(points), count, replace=False)]
    for _ in range(rounds):
        nearest = assign(points, centres)
        order = np.argsort(nearest, kind="stable")
        used, starts = np.unique(nearest[order], return_index=True)
        centres[used] = unit(np.add.reduceat(points[order], starts))
        if len(used) < count:
            missing = np.setdiff1d(np.arange(count), used)
            fit = np.einsum("ij,ij->i", points, centres[nearest])
            centres[missing] = points[np.argsort(fit)[: len(missing)]]
    return _order_centres(centres)


def assign(vectors: np.ndarray, centres: np.ndarray) -> np.ndarray:
    """The nearest centre of each vector."""
    return np.concatenate([np.argmax(unit(part) @ centres.T, axis=1) for part in np.array_split(vectors, len(vectors) // 50_000 + 1)])


def row_groups(table: pa.Table, starts: np.ndarray) -> pa.RecordBatchReader:
    """``table`` to be stored with a Parquet row group from each of ``starts`` to the next:
    exuvia writes a reader's batches as they come, one row group each."""

    def batches() -> Iterator[pa.RecordBatch]:
        for start, stop in zip(starts, [*starts[1:], len(table)], strict=True):
            yield table.slice(start, stop - start).combine_chunks().to_batches()[0]

    return pa.RecordBatchReader.from_batches(table.schema, batches())


def terms(text: str) -> list[str]:
    """The words a passage is found by: lower case, without the commonest."""
    words = re.findall(r"[a-z0-9]+(?:[-&.'][a-z0-9]+)*", text.lower().replace("’", "'"))
    return [w.removesuffix("'s") for w in words if w not in STOPWORDS]


def postings(passages: pd.DataFrame) -> pd.DataFrame:
    """A row per word per passage, with what the word adds to the passage's BM25 score."""
    words = passages["text"].map(terms)
    found = pd.DataFrame({"row": np.repeat(np.arange(len(words)), words.map(len)), "term": np.concatenate(words.to_list())})
    counts = found.groupby(["term", "row"], sort=True).size().rename("n").reset_index()
    length = words.map(len).to_numpy()[counts["row"]] / words.map(len).mean()
    having = counts.groupby("term")["row"].transform("size")
    rarity = np.log1p((len(passages) - having + 0.5) / (having + 0.5))
    weight = rarity * counts["n"] * (K1 + 1) / (counts["n"] + K1 * (1 - B + B * length))
    return counts[["term", "row"]].assign(weight=weight.astype("float32"))


def search_sql(vector: Any, words: list[str], limit: int = 40) -> str:
    """The search itself, over the index's nodes, as one query for a view, ``query_data`` or the API.

    Filters go where it says ``/* filter */``: before anything is ranked, so
    a narrow one still finds the best matches it allows.
    """
    point = f"[{','.join(map(str, vector))}]::float[{len(vector)}]"
    wanted = ", ".join("'" + w.replace("'", "''") + "'" for w in words) or "null"
    return f"""with probe as (
    select c.cluster from centroids c
    where c.cluster in (select cluster from cluster_contents where true /* filter */)
    order by array_cosine_similarity(c.centre::float[{len(vector)}], {point}) desc limit {PROBES}
), by_meaning as (
    select passage_id, cluster, row_number() over (order by likeness desc) as place from (
        select passage_id, cluster, array_cosine_similarity(vector::float[{len(vector)}], {point}) as likeness
        from vector_index where cluster in (select cluster from probe) /* filter */
        order by likeness desc limit 100)
), by_word as (
    select passage_id, cluster, row_number() over (order by score desc, passage_id) as place from (
        select passage_id, any_value(cluster) as cluster, sum(weight) as score
        from keyword_index where term in ({wanted}) /* filter */
        group by passage_id order by score desc, passage_id limit 100)
), best as (
    select passage_id, any_value(cluster) as cluster, sum(1 / (60 + place)) as score,
        bool_or(way = 'meaning') as by_meaning, bool_or(way = 'words') as by_words
    from (select *, 'meaning' as way from by_meaning union all select *, 'words' as way from by_word)
    group by passage_id order by score desc, passage_id limit {limit}
)
select v.passage_id, v.ticker, v.company, v.sector, v.filed_date::date as filed_date, v.year, v.part, v.accession, v.url, v.text,
    b.score, b.by_meaning, b.by_words
from best b join vector_index v on v.cluster = b.cluster and v.passage_id = b.passage_id
order by b.score desc, v.passage_id"""
