"""Write what the `slopdex-data` release holds: release/slopdex.parquet, release/star_history.parquet, release/awards.csv and release/notes.md.

    uvx --from exuvia python tools/release_notes.py

Run it in the project's folder after `exuvia run . catalogue_summary awards`.
"""

from __future__ import annotations

from pathlib import Path

import pyarrow as pa
import pyarrow.csv
import pyarrow.parquet as pq
from report import cell

from exuvia.workspace import Workspace

PROJECT = Path(__file__).resolve().parent.parent
NOTES = """The Slopdex: every public GitHub repository created since 1 January 2025 with 50 stars or more, and which of them AI agents built. Collected {day}.

**{ours:,} of {all:,} projects are AI-built or AI-heavy.**

{table}

{bait}- `slopdex.parquet` has one row per project. Open it with DuckDB, pandas or anything that reads Parquet:
  `select * from 'https://github.com/rlancer/exuvia/releases/download/slopdex-data/slopdex.parquet' where label = 'AI-built' order by stars desc`
- `star_history.parquet` has the stars a day of the AI-built and AI-heavy projects with 1,000 stars or more, of the stars they still have.
- `awards.csv` has candidates for the awards of *This Year in Slop*. They are not winners: nobody has looked at them yet.

**What the labels mean.** AI-built: agents marked 80% or more of the newest 100 commits. AI-heavy: 50% to 79%. Some AI: fewer. A mark says an agent took part, not that no person did, and no mark says nothing, because many agents never sign. A project with fewer than 10 commits, or with commits from before 2025, gets no such label. The name is a joke about the word and not a verdict: nothing here scores anybody's project.

**Suspected malware** is about a project's install page and not about its stars: the page hides an address that researchers reported for malware, or is one of a kit that many accounts have. The column `suspected` says which. We ran none of it, so it is a suspicion and not proof. These projects are named and not linked to. Do not install them. If yours is wrongly there, open an issue.

**Leave my project out.** Open an issue that names it, and it goes from the next release. No person's name or email address is in the data, apart from what is in a repository's own name and description.

How it is made: [examples/slopdex](https://github.com/rlancer/exuvia/tree/main/examples/slopdex). This is data, not a version of exuvia.
"""


def main() -> None:
    out = PROJECT / "release"
    out.mkdir(exist_ok=True)
    ws = Workspace(PROJECT)
    try:

        def table(sql: str) -> pa.Table:
            return pa.ipc.open_stream(b"".join(ws.query_arrow(sql))).read_all()

        projects = table("select * from catalogue order by stars desc, repo")
        stars = table("select * from star_history order by repo, day")
        awards = table("select * exclude (agents), array_to_string(agents, ', ') as agents from awards order by place, rank")
        years = table("""select label, count(*) filter (year(created_at) = 2025) as "Created 2025", count(*) filter (year(created_at) = 2026) as "Created 2026"
            from catalogue group by label order by count(*) desc""")
        day = table("select strftime(max(read_at), '%-d %B %Y') as day from catalogue")["day"][0].as_py()
    finally:
        ws.store.close()
    pq.write_table(projects, out / "slopdex.parquet", compression="zstd", compression_level=15)
    pq.write_table(stars, out / "star_history.parquet", compression="zstd")
    pa.csv.write_csv(awards, out / "awards.csv")
    lines = [f"| {' | '.join(years.column_names)} |", "|" + "---|" * years.num_columns]
    lines += [f"| {' | '.join(f'{v:,}' if isinstance(v, int) else cell(v) for v in row.values())} |" for row in years.to_pylist()]
    labels = projects["label"].to_pylist()
    ours = sum(label in ("AI-built", "AI-heavy") for label in labels)
    suspects = labels.count("Suspected malware")
    bait = f"**{suspects:,} are suspected malware**: bait that poses as a popular project. More on that below.\n\n" if suspects else ""
    (out / "notes.md").write_text(NOTES.format(bait=bait, day=day, ours=ours, all=len(labels), table="\n".join(lines)), encoding="utf-8")
    print(f"{len(labels)} projects, {(out / 'slopdex.parquet').stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
