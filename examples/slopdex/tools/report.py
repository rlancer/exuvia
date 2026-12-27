"""Print the results as Markdown, for the log and the summary of the workflows.

    uvx --from exuvia python tools/report.py [sample_size] [seed]    # the pilot
    uvx --from exuvia python tools/report.py --catalogue             # the full catalogue

Run it in the project's folder after `exuvia run`, with the same parameters.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pyarrow as pa

from exuvia.outputs import NoOutput
from exuvia.workspace import Workspace

PROJECT = Path(__file__).resolve().parent.parent
TABLES = {
    "Highlights": "select * from highlights",
    "GitHub by month": "select * from by_month order by month",
    "One Tuesday a month": "select * from commit_search.days order by day",
    "What commits say, 1-14 December": "select * from commit_search.sayings order by saying, year",
    "A project's first 30 days": "select * from pace order by year",
    "New builders": "select * from commit_search.builders order by year, commits",
    "Rewrites": "select * from rewrites_by_year order by language",
    "How the rewrites were made": """select language, count(*) as projects, count(*) filter (commits_read >= 10) as with_10_commits,
        count(*) filter (commits_read >= 10 and commits_marked / commits_read >= 0.5) as half_marked,
        count(*) filter (commits_read >= 10 and commits_marked > 0) as any_marked
        from rewrites.projects where not older group by language order by projects desc, language""",
    "Rewrites with the most stars": "select * from rewrites.projects where not older order by stars desc limit 30",
    "Who qualifies": "select * from pilot_results order by year, stars_band",
    "By label": """select label, count(*) as projects, median(commits_total)::int as commits, round(median(commits_per_active_day), 1) as commits_a_day,
        round(median(handoffs / nullif(commits_read - 1, 0)), 2) as handoff_rate, round(avg((len(agents) > 1)::int), 2) as several_agents,
        round(median(days_to_release), 1) as days_to_release, count(days_to_release) as released, round(avg((people <= 1)::int), 2) as solo
        from projects group by label order by projects desc""",
    "How the share of marked commits is spread": """select floor(least(marked_share, 0.99) * 10) * 10 as from_pct, count(*) as projects
        from projects where commits_read >= 10 and label <> 'Older project' group by 1 order by 1""",
    "Agents seen": "select * from agents_seen order by projects desc, agent",
    "What the marks are signed with": """select signature, marked_in, count(distinct repo_id) as projects, count(*) as commits
        from (select repo_id, marked_in, unnest(signed_as) as signature from history.commits where kind = 'agent')
        group by all order by projects desc, commits desc, signature, marked_in limit 80""",
    "AI-built or AI-heavy on more than the commits read": """select label, count(*) as projects, count(*) filter (commits_total > 100) as over_100_commits
        from projects where label in ('AI-built', 'AI-heavy') group by label order by label""",
    "GitHub API used": """select 'pool' as node, * from pool.usage union all select 'history', * from history.usage
        union all select 'commit_search', * from commit_search.usage""",
    "To check by hand": "select * from hand_check order by label, repo",
}

CATALOGUE = {
    "Platform signals (overlapping repositories)": "select * from platform_coverage order by agent",
    "The catalogue": "select * from catalogue_summary order by year, how_many desc",
    "Candidates for the awards": "select award, rank, repo, score, unit, stars, forks, best_day_pct, label, agents, language, created, description from awards where rank <= 6 order by place, rank",
    "Agents, in projects made this year": """select agent, count(*) as projects from (select unnest(agents) as agent from catalogue where year(created_at) = (select max(year(created_at)) from catalogue))
        group by agent order by projects desc, agent""",
    "By month of creation": """select strftime(created_at, '%Y-%m') as month, count(*) as projects, round(100 * avg((label in ('AI-built', 'AI-heavy'))::int), 1) as built_or_heavy_pct,
        round(100 * avg((commits_marked > 0)::int), 1) as any_mark_pct, round(100 * avg((commits_first_30_days >= 100)::int), 1) as over_100_in_30_days_pct
        from catalogue where label <> 'Older project' and suspected is null and read_at >= created_at + interval 30 day group by month order by month""",
    "Languages of the AI-built": "select language, count(*) as projects from catalogue where label = 'AI-built' group by language order by projects desc, language limit 15",
    "Rewrites": """select into_language, count(*) as projects, count(*) filter (label in ('AI-built', 'AI-heavy')) as built_or_heavy, count(*) filter (marked_share > 0) as any_mark
        from rewrites_found group by into_language order by projects desc, into_language""",
    "Rewrites with the most stars": "select repo, into_language, label, stars, marked_share, created_at::date as created, description from rewrites_found order by stars desc, repo limit 30",
}


def cell(value) -> str:
    text = ", ".join(map(str, value)) if isinstance(value, list) else "" if value is None else str(value)
    # A description or a commit is somebody else's text: show it, don't render it.
    for mark, instead in {"&": "&amp;", "<": "&lt;", "|": "\\|", "[": "\\[", "`": "'", "@": "@&#8203;", "\r": " ", "\n": " "}.items():
        text = text.replace(mark, instead)
    return text


def main() -> None:
    tables = CATALOGUE if "--catalogue" in sys.argv else TABLES
    given = [a for a in sys.argv[1:] if not a.startswith("--")]
    params = {name: float(value) for name, value in zip(("sample_size", "seed"), given, strict=False)}
    ws = Workspace(PROJECT)
    try:
        for title, sql in tables.items():
            print(f"\n## {title}\n")
            try:
                table = pa.ipc.open_stream(b"".join(ws.query_arrow(sql, params=params))).read_all()
            except NoOutput as e:  # its node failed; the others still have something to say
                print(cell(e))
                continue
            print(f"| {' | '.join(table.column_names)} |\n|{'---|' * table.num_columns}")
            for row in table.to_pylist():
                print(f"| {' | '.join(cell(v) for v in row.values())} |")
    finally:
        ws.store.close()


if __name__ == "__main__":
    main()
