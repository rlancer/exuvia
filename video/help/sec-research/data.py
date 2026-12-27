"""The film's data, from a copy of the project that has run: shots/data/film.json (not in git).

    uv run --with umap-learn python video/help/sec-research/data.py /tmp/secrun     # in the repo root

- the 144 reports in filing order, with the start of their risk factors, to draw as sheets of paper
- one report's risk factors with where each theme's quote stands in it
- each theme's squares
- every passage of the search index as a point: UMAP puts passages with similar vectors near each other. The
  groups, and the twelve a search of the question opens, are the project's own index.

- how many of an exact search's top ten the twelve groups hold: for the full questions in questions.txt (80 written
  by hand, then 120 a model wrote for topics of `new_topics` drawn at random), and for the short phrases of `new_topics`
"""

import glob
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd

project = Path(sys.argv[1])
out = Path(__file__).parent / "shots" / "data"
out.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(project))
from lib.index import PROBES, unit  # noqa: E402
from lib.models import embed  # noqa: E402
from lib.reader import plain  # noqa: E402

QUESTION = "Which companies depend on a few suppliers for advanced chips?"
READ = ("Walmart", 2026)


def table(node):
    return pd.concat([pd.read_parquet(f) for f in glob.glob(str(project / ".exuvia/artifacts" / node / "*.parquet"))], ignore_index=True)


listed = table("filing_list").sort_values(["filed_date", "ticker"], ignore_index=True)
filings = table("filings")
risks = filings[(filings["part"] == "Risk factors") & filings["accession"].isin(listed["accession"])].set_index("accession")
mentions, trends = table("theme_mentions"), table("theme_trends")
film = {
    "words": int(risks["text"].str.split().str.len().sum()),
    "days": int(listed["filed_date"].nunique()),
    "reports": [
        {"company": r.company, "ticker": r.ticker, "sector": r.sector, "year": int(r.year), "filed": str(r.filed_date)[:10], "text": risks.loc[r.accession, "text"][:2600]}
        for r in listed.itertuples()
    ],
    "trends": [{"theme": t.theme, "year": int(t.year), "companies": int(t.companies), "filed": int(t.companies_filed)} for t in trends.itertuples()],
    "squares": [{"theme": m.theme, "ticker": m.ticker, "year": int(m.year), "weight": int(m.weight)} for m in mentions.itertuples()],
}

one = listed[(listed["company"] == READ[0]) & (listed["year"] == READ[1])].iloc[0]
text = risks.loc[one["accession"], "text"]
# The report as `plain` compares it, and where each of its characters stands in the report.
flat, places = "", []
for n, c in enumerate(text):
    c = plain(c) or " "
    if c != " " or not flat.endswith(" "):
        flat += c
        places.append(n)
quotes = []
for m in mentions[mentions["accession"] == one["accession"]].itertuples():
    k = flat.find(plain(m.quote))
    if k < 0:
        sys.exit(f"not in the report: {m.quote}")
    quotes.append({"theme": m.theme, "quote": m.quote, "from": places[k], "to": places[k + len(plain(m.quote)) - 1] + 1})
film["read"] = {"company": one["company"], "filed": str(one["filed_date"])[:10], "words": len(text.split()), "text": text, "quotes": sorted(quotes, key=lambda q: q["from"])}

index = table("vector_index").sort_values("passage_id", ignore_index=True)
centres = table("centroids").sort_values("cluster", ignore_index=True)
vectors, middle = unit(np.stack(index["vector"])), unit(np.stack(centres["centre"]))


def search(asked):
    """The twelve nearest groups, and how many of an exact search's top ten are in them."""
    near = np.argsort(-(middle @ asked))[:PROBES]
    top = np.argsort(-(vectors @ asked), kind="stable")[:10]
    return near, top, float(np.isin(index["cluster"].to_numpy()[top], near).mean())


full = (Path(__file__).parent / "questions.txt").read_text().splitlines()
short = table("new_topics")["topic"].drop_duplicates().tolist()
asked = unit(embed([QUESTION, *full, *short]))
held = [search(q)[2] for q in asked[1:]]
film["held"] = {"full": float(np.mean(held[: len(full)])), "questions": len(full), "short": float(np.mean(held[len(full) :])), "phrases": len(short)}
print(f"of an exact search's top ten, the {PROBES} nearest of {len(centres)} groups hold: {film['held']}")

near, top, _ = search(asked[0])
import umap  # noqa: E402

flat2 = umap.UMAP(n_neighbors=20, min_dist=0.12, metric="cosine", random_state=1).fit_transform(np.vstack([vectors, middle]))
low, high = np.percentile(flat2, 0.5, axis=0), np.percentile(flat2, 99.5, axis=0)
flat2 = np.clip((flat2 - low) / (high - low), -0.04, 1.04)
order = {a: n for n, a in enumerate(listed["accession"])}
film["index"] = {
    "question": QUESTION,
    "groups": len(centres),
    "x": [round(float(v), 4) for v in flat2[: len(index), 0]],
    "y": [round(float(v), 4) for v in flat2[: len(index), 1]],
    "cluster": index["cluster"].astype(int).tolist(),
    "report": [order[a] for a in index["accession"]],
    "middle": [[round(float(x), 4), round(float(y), 4)] for x, y in flat2[len(index) :]],
    "near": near.tolist(),
    "opened": int(index["cluster"].isin(near).sum()),
    "best": [{"company": index["company"][i], "filed": str(index["filed_date"][i])[:10], "text": index["text"][i], "point": int(i)} for i in top],
}
(out / "film.json").write_text(json.dumps(film))
print({k: film[k] for k in ("words", "days")}, len(film["reports"]), "reports,", len(index), "passages,", film["index"]["opened"], "of them opened")
