"""Overlapping evidence per platform. Missing measurements remain null on older snapshots."""

from collections import Counter

import exuvia
import pandas as pd


@exuvia.node(key=["agent"])
def platform_coverage(catalogue):
    from lib.evidence import BOTS, BRANCHES, CONFIGS, LINKS
    from lib.marks import ADDRESSES

    # Each repository counts once per channel. PR-only means no direct mark
    # for that platform. Branches and files cannot promote a project.
    counts = {agent: Counter() for agent in ADDRESSES}
    measured_n = int(catalogue["prs_read"].notna().sum())
    pr_platforms = set(BOTS.values()) | LINKS.keys()
    branch_platforms = set(BRANCHES.values())
    direct_n = int(catalogue["agent_counts"].notna().sum())
    legacy = direct_n == 0
    if legacy:
        for agent in ("Cline", "Roo Code", "OpenHands"):
            del counts[agent]
    configs = {k: v for k, v in CONFIGS.items() if not legacy or k in ("Claude", "Cursor", "Copilot", "Gemini")}
    for row in catalogue.itertuples():
        agents = set(row.agents)
        for agent in agents:
            counts[agent]["repositories"] += 1
            if row.label in ("AI-built", "AI-heavy"):
                counts[agent]["high_mark"] += 1
        for agent, paths in configs.items():
            if not paths.isdisjoint(row.agent_files):
                counts[agent]["config_repos"] += 1
                counts[agent]["config_without_mark"] += int(agent not in agents)
        if direct_n == len(catalogue):
            for agent, n in zip(row.agents, row.agent_counts, strict=True):
                counts[agent]["marked_commits"] += int(n)
        if pd.notna(row.prs_read):
            for agent in row.pr_agents:
                counts[agent]["pr_repos"] += 1
                counts[agent]["pr_without_mark"] += int(agent not in agents)
            for agent in row.branch_agents:
                counts[agent]["branch_repos"] += 1
    rows = [
        {
            "agent": agent,
            "repositories": c["repositories"],
            "high_mark": c["high_mark"],
            "marked_commits": c["marked_commits"] if direct_n == len(catalogue) else None,
            "pr_checked": measured_n,
            "pr_repos": c["pr_repos"] if measured_n and agent in pr_platforms else None,
            "pr_without_mark": c["pr_without_mark"] if measured_n and agent in pr_platforms else None,
            "branch_repos": c["branch_repos"] if measured_n and agent in branch_platforms else None,
            "config_repos": c["config_repos"] if agent in configs else None,
            "config_without_mark": c["config_without_mark"] if agent in configs else None,
        }
        for agent, c in sorted(counts.items())
    ]
    return pd.DataFrame(rows).astype({key: "Int64" for key in rows[0] if key != "agent"})
