"""Read Hugging Face Hub datasets (``hf://``) from Exuvia SQL and Python nodes.

In a SQL node::

    -- attach: hf = huggingface
    select label, count(*) as rows
    from hf.parquet('stanfordnlp/imdb', 'plain_text/train-00000-of-00001.parquet')
    group by 1

Public datasets need no credentials. Set ``HF_TOKEN`` in Settings → Environment
to read gated or private Hugging Face repositories.
"""

from __future__ import annotations

import os
import re
from typing import Any, Mapping

from exuvia.attach import Connector
from exuvia.catalogs import ensure_extension

_SAMPLE_DATASETS = [
    (
        "stanfordnlp/imdb",
        "plain_text/train-00000-of-00001.parquet",
        "parquet",
        "IMDB movie review sentiment dataset (25,000 labeled reviews).",
    ),
    (
        "wikimedia/wikipedia",
        "20231101.simple/*.parquet",
        "parquet",
        "Simple English Wikipedia articles snapshot.",
    ),
    (
        "fka/awesome-chatgpt-prompts",
        "prompts.csv",
        "csv",
        "Curated prompt examples (CSV).",
    ),
]


def _attach(con: Any, alias: str, *, env: Mapping[str, str] | None = None) -> None:
    src = os.environ if env is None else env
    ensure_extension(con, "httpfs")
    token = src.get("HF_TOKEN", "").strip()
    if token:
        safe_alias = re.sub(r"[^A-Za-z0-9_]", "_", alias)
        con.execute(
            f"CREATE OR REPLACE SECRET _exuvia_hf_{safe_alias} (TYPE HUGGINGFACE, TOKEN $token)",
            {"token": token},
        )
    alias_q = f'"{alias}"'
    con.execute(f"ATTACH ':memory:' AS {alias_q}")
    con.execute(
        f"CREATE TABLE {alias_q}.main._tables ("
        "repo VARCHAR, path VARCHAR, format VARCHAR, description VARCHAR, example_sql VARCHAR)"
    )
    rows = [
        (repo, path, fmt, desc, f"select * from {alias}.{fmt}('{repo}', '{path}') limit 20")
        for repo, path, fmt, desc in _SAMPLE_DATASETS
    ]
    con.executemany(f"INSERT INTO {alias_q}.main._tables VALUES (?, ?, ?, ?, ?)", rows)
    con.execute(
        f"CREATE MACRO {alias_q}.main.parquet(repo := 'stanfordnlp/imdb', path := '**/*.parquet') AS TABLE "
        "SELECT * FROM read_parquet('hf://datasets/' || CAST(repo AS VARCHAR) || '/' || CAST(path AS VARCHAR))"
    )
    con.execute(
        f"CREATE MACRO {alias_q}.main.csv(repo := 'fka/awesome-chatgpt-prompts', path := '**/*.csv') AS TABLE "
        "SELECT * FROM read_csv_auto('hf://datasets/' || CAST(repo AS VARCHAR) || '/' || CAST(path AS VARCHAR))"
    )
    con.execute(
        f"CREATE MACRO {alias_q}.main.json(repo := 'stanfordnlp/imdb', path := '**/*.jsonl') AS TABLE "
        "SELECT * FROM read_json_auto('hf://datasets/' || CAST(repo AS VARCHAR) || '/' || CAST(path AS VARCHAR))"
    )


class _HuggingFaceConnector(Connector):
    """Attach Hugging Face Hub dataset macros to a SQL node (``-- attach: hf = huggingface``)."""

    def attach(self, con: Any, alias: str) -> None:
        _attach(con, alias)


CONNECTOR = _HuggingFaceConnector()
