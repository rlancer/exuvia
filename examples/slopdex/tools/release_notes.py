"""Write what the `slopdex-data` release holds: release/slopdex.parquet, release/star_history.parquet, release/awards.csv and release/notes.md.

    uvx --from exuvia python tools/release_notes.py

Run it in the project's folder after `exuvia run . catalogue_summary platform_coverage awards`.
"""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path

import pyarrow as pa
import pyarrow.csv
import pyarrow.parquet as pq
from report import cell

from exuvia.workspace import Workspace

PROJECT = Path(__file__).resolve().parent.parent
NOTES = """The Slopdex covers public non-fork repositories created since January 2025 with at least 50 stars at collection. Collection through {day}. See the manifest for dates and skipped rows.

**{ours:,} of {all:,} projects are AI-built or AI-heavy.**

{table}

{bait}- `slopdex.parquet` has one row per project. Open it with DuckDB, pandas or anything that reads Parquet:
  `select * from 'https://github.com/rlancer/exuvia/releases/download/slopdex-data/slopdex.parquet' where label = 'AI-built' order by stars desc`
- `star_history.parquet` has the stars a day of the AI-built and AI-heavy projects with 1,000 stars or more, of the stars they still have.
- `platforms.csv` counts overlapping repository and commit signals. PR links and bot authors, branch names and configuration files do not affect commit labels; model-only trailers count toward a project's marked share without guessing a platform. Blank fields mean unavailable.
- `manifest.json` records the source revision, coverage and file checksums.
- `awards.csv` has candidates for the awards of *This Year in Slop*. They are not winners: nobody has looked at them yet.

**What the labels mean.** We exclude merges and recognized routine bots from up to 100 recent default-branch commits and require at least ten eligible commits. AI-built means at least 80% marked, AI-heavy means 50% to under 80%. These labels describe recent credits. They cannot establish original authorship or market share. Early counts use a separate window of up to 100 commits in the first 30 days. Check the observation date for incomplete windows.

**Suspected malware** indicates an automated page flag. Only repositories with at most two forks were screened. Direct domain references are listed without links. Related-domain and shared-filename heuristics have names withheld. We ran no project code. The flags do not establish malware prevalence. Do not install flagged projects.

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
        platforms = table("select * from platform_coverage order by agent")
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
    pa.csv.write_csv(platforms, out / "platforms.csv")
    snapshot = PROJECT / "catalogue/snapshot.json"
    info = json.loads(snapshot.read_text()) if snapshot.exists() else {}
    info["source"] = os.getenv("GITHUB_SHA")
    info["repositories"] = projects.num_rows
    info["sha256"] = {name: hashlib.sha256((out / name).read_bytes()).hexdigest()
                      for name in ("slopdex.parquet", "star_history.parquet", "awards.csv", "platforms.csv")}
    (out / "manifest.json").write_text(json.dumps(info, indent=2) + "\n")
    lines = [f"| {' | '.join(years.column_names)} |", "|" + "---|" * years.num_columns]
    lines += [f"| {' | '.join(f'{v:,}' if isinstance(v, int) else cell(v) for v in row.values())} |" for row in years.to_pylist()]
    labels = projects["label"].to_pylist()
    ours = sum(label in ("AI-built", "AI-heavy") for label in labels)
    suspects = labels.count("Suspected malware")
    bait = f"**{suspects:,} are suspected malware** under a limited screening rule.\n\n" if suspects else ""
    (out / "notes.md").write_text(NOTES.format(bait=bait, day=day, ours=ours, all=len(labels), table="\n".join(lines)), encoding="utf-8")
    print(f"{len(labels)} projects, {(out / 'slopdex.parquet').stat().st_size / 1e6:.1f} MB")


if __name__ == "__main__":
    main()
