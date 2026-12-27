"""examples/slopdex: a mark is an agent's and not a person's, and the labels follow from the marks."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import shutil
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from exuvia.server import create_app
from exuvia.workspace import Workspace

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "slopdex"

# GitHub in place of the network: two repositories in every window of time,
# with commits the way the repository's id says.
GITHUB = '''
import re
from datetime import datetime
class GitHub:
    usage = {"calls": 1, "points": 1, "points_left": 1}
    def counts(self, searches):
        return {name: 310 for name in searches}
    def search(self, what, q, results=1):
        if "author:" in q:
            return {"total_count": 0 if "author:new" in q else 3, "incomplete_results": False, "items": []}
        people = [("new", "User"), ("old", "User"), ("robot", "Bot")]
        return {"total_count": 50 if "Co-" in q else 1000, "incomplete_results": False, "items": [{"author": {"login": n, "type": t}} for n, t in people] + [{"author": None}]}
    def query(self, query, **v):
        if "u0: user" in query:
            year = datetime.now().year
            return {alias: {"createdAt": f"{year if login == 'new' else 2015}-01-05T00:00:00Z"} for alias, login in re.findall(r'(u\\d+): user\\(login: "(\\w+)"', query)}
        if "r0: node" in query:
            created = re.findall(r'(r\\d+): node.*?since: "(.*?)"', query)
            return {alias: {"releases": {"nodes": [{"publishedAt": at}]}, "defaultBranchRef": {"target": {"history": {"totalCount": 120}}}} for alias, at in created}
        if "q" in v:
            opens = re.search(r"created:(\\S+?)\\.\\.", v["q"])[1]
            stars = 20 if "10..49" in v["q"] else 100 if "50..499" in v["q"] else 900
            nodes = [{"id": f"{how}-{stars}-{opens}", "nameWithOwner": f"{how}/{stars}-{opens}", "stargazerCount": stars, "createdAt": opens, "description": "A rewrite of it in Rust"} for how in ("built", "heavy", "none", "few", "old")]
            return {"search": {"repositoryCount": 1000, "pageInfo": {"hasNextPage": False, "endCursor": None}, "nodes": nodes}}
        return {"nodes": [self.repo(i) for i in v["ids"]]}
    def repo(self, id):
        how = id.split("-")[0]
        agent, other = {"built": (9, 1), "heavy": (6, 4), "none": (0, 10), "few": (3, 0), "old": (9, 1)}[how]
        def commit(i, message, name="Ada", email="ada@example.com"):
            return {"oid": f"{id}-{i}", "committedDate": f"2026-02-{i + 1:02d}T10:00:00Z", "message": message, "author": {"name": name, "email": email, "user": None}}
        log = [commit(i, "Add it\\n\\nCo-Authored-By: Claude Opus <noreply@anthropic.com>") for i in range(agent)]
        log += [commit(agent + i, "Fix | it") for i in range(other)]
        log += [commit(20, "Merge pull request #1 from a/b"), commit(21, "Bump x", "dependabot[bot]", "dependabot[bot]@users.noreply.github.com")]
        files = {k: None for k in ("claude_md", "agents_md", "claude_dir", "cursor_dir", "cursorrules", "copilot_md", "gemini_md")}
        if how == "none":
            files["claude_md"] = {"oid": "1"}
        return {"id": id, "description": "A <b>thing</b>", "homepageUrl": "", "isArchived": False, "pushedAt": "2026-03-01T00:00:00Z", "forkCount": 1,
                "primaryLanguage": {"name": "Rust"}, "licenseInfo": None, "repositoryTopics": {"nodes": []},
                "releases": {"totalCount": 0, "nodes": []}, **files,
                "started": {"target": {"history": {"totalCount": 5 if how == "old" else 0}}},
                "defaultBranchRef": {"target": {"history": {"totalCount": len(log), "nodes": log}}}}
'''


@pytest.fixture(scope="module")
def marks():
    spec = importlib.util.spec_from_file_location("slopdex_marks", EXAMPLE / "lib" / "marks.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    ("commit", "found"),
    [
        (("x\n\nCo-Authored-By: Claude Opus 4.5 <noreply@anthropic.com>", "Ada", "ada@example.com", "ada"), {"Claude": "trailer"}),
        (("x\n\nCo-authored-by: Claude <noreply@anthropic.com>\r\n", "Ada", "ada@example.com", "ada"), {"Claude": "trailer"}),
        (("x\n\n🤖 Generated with [Claude Code](https://claude.com/claude-code)", "Ada", "a@example.com", None), {"Claude": "message"}),
        (("x\n\nCo-authored-by: Cursor <cursoragent@cursor.com>", "Ada", "a@example.com", None), {"Cursor": "trailer"}),
        (("x\n\nCo-authored-by: Copilot <223556219+Copilot@users.noreply.github.com>", "Ada", "a@example.com", None), {"Copilot": "trailer"}),
        (("Initial plan", "copilot-swe-agent[bot]", "198982749+Copilot@users.noreply.github.com", "Copilot"), {"Copilot": "author"}),
        (("x", "gpt-engineer-app[bot]", "159125892+gpt-engineer-app[bot]@users.noreply.github.com", None), {"Lovable": "author"}),
        (("x", "google-labs-jules[bot]", "161369871+google-labs-jules[bot]@users.noreply.github.com", None), {"Jules": "author"}),
        (("feat: x", "Ada (aider)", "ada@example.com", "ada"), {"Aider": "author"}),
        (("x\n\nAssisted-by: Claude:claude-opus-4 [tool]", "Ada", "ada@example.com", "ada"), {"Claude": "trailer"}),
        (("x\n\nCo-authored-by: Codex <noreply@openai.com>\nCo-authored-by: Cursor <cursoragent@cursor.com>", "A", "a@b.c", None), {"Codex": "trailer", "Cursor": "trailer"}),
        # People, and talk of agents, are not marks.
        (("x\n\nCo-authored-by: Claude Dupont <claude.dupont@example.com>", "Ada", "ada@example.com", "ada"), {}),
        (("x\n\nCo-authored-by: Claude <claude@example.com>", "Ada", "ada@example.com", "ada"), {}),
        (("x", "Claude Martin", "claude.martin@example.com", "claudemartin"), {}),
        (("x", "Devin Smith", "devin@example.com", "devins"), {}),
        (("x", "Ada", "ada@anthropic.com", "ada"), {}),
        (("x\n\nCo-authored-by: Ada <ada@cursor.com>", "Bo", "bo@factory.ai", "bo"), {}),
        (("Add support for Claude Code and Cursor", "Ada", "ada@example.com", "ada"), {}),
        (("Fix the cursor position", "Ada", "ada@example.com", None), {}),
        (("x", None, None, None), {}),
    ],
)
def test_marks(marks, commit, found):
    assert marks.marks(*commit) == found


def test_merges_and_routine_bots_are_not_work(marks):
    assert marks.kind("Merge branch 'main' into x", "Ada", "ada@example.com", "ada") == "merge"
    assert marks.kind("Merge main into fix/x\n\nmore", "Ada", "ada@example.com", "ada") == "merge"
    assert marks.kind("Fix it\n\nMerge branch 'x'", "Ada", "ada@example.com", "ada") == "unmarked"
    assert marks.kind("Bump x from 1 to 2", "dependabot[bot]", "x@users.noreply.github.com", "dependabot[bot]") == "bot"
    assert marks.kind("Merge sort in place", "Ada", "ada@example.com", "ada") == "unmarked"


def test_signatures_name_no_person(marks):
    assert marks.signatures("x\n\nCo-Authored-By: Claude Opus <noreply@anthropic.com>\nCo-authored-by: Bo <bo@example.com>", "Ada", "ada@example.com", "ada") == ["noreply@anthropic.com"]
    assert marks.signatures("x", "Ada (aider)", "ada@example.com", "ada") == ["(aider)"]
    assert marks.signatures("x", "Copilot", "198982749+Copilot@users.noreply.github.com", "Copilot") == ["198982749+Copilot@users.noreply.github.com"]


def test_a_report_made_in_january_is_about_the_year_before():
    spec = importlib.util.spec_from_file_location("slopdex_year", EXAMPLE / "lib" / "year.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert [module.report_year(date.fromisoformat(d)) for d in ("2026-12-15", "2026-12-16", "2027-01-10")] == [2025, 2026, 2026]


def test_project_structure():
    with TestClient(create_app(EXAMPLE)) as client:
        nodes = {n["name"]: n for n in client.get("/api/project").json()["nodes"]}
    assert set(nodes) == {
        "pool", "history", "projects", "pilot_results", "agents_seen", "hand_check",
        "highlights", "by_month", "commit_search", "pace", "rewrites", "rewrites_by_year",
    }


def test_labels_and_report(tmp_path):
    root = tmp_path / "slopdex"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns(".exuvia", "pilot", "__pycache__"))
    (root / "lib" / "github.py").write_text(GITHUB, encoding="utf-8")
    config = json.loads((root / "exuvia.json").read_text(encoding="utf-8"))
    config["params"]["sample_size"]["default"] = 100_000  # everything in the windows
    (root / "exuvia.json").write_text(json.dumps(config), encoding="utf-8")

    async def run():
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            await ws.run(sorted(p.stem for p in (root / "nodes").iterdir() if p.is_file()))
            labels = ws.query("select split_part(repo, '/', 1) as how, label, commits_read, handoffs, people, count(*) as n from projects group by all order by 1")
            results = ws.query("select sum(read), sum(ai_built), sum(no_marks_but_agent_files), min(ai_built_pct), min(ai_built_estimate) from pilot_results")
            year = [
                ws.query(sql)["rows"]
                for sql in (
                    "select distinct signed_pct from commit_search.days where year(day) >= 2025",
                    "select distinct median_commits, over_100_commits_pct, released_pct from pace",
                    "select commits, people, account_from_this_year, asked, first_signed_this_year from commit_search.builders order by year desc, commits limit 2",
                    "select distinct language, commits_read, commits_marked, older from rewrites.projects order by 2, 3, 4",
                    "select this_year, last_year, change from highlights where fact like 'New Rust%' or fact like '%first month' or fact like '%new to Claude%' order by fact",
                    "select count(*) from by_month where new_repos <> 310",
                )
            ]
        finally:
            ws.store.close()
        return labels, results, year

    labels, results, year = asyncio.run(run())
    assert year[0] == [[5.0]]
    assert year[1] == [[120.0, 100.0, 100.0]]
    assert year[2] == [["everybody", 2, 1, 0, 0], ["signed by Claude", 2, 1, 2, 1]]
    assert year[3] == [["Rust", 3, 3, False], ["Rust", 10, 0, False], ["Rust", 10, 6, False], ["Rust", 10, 9, False], ["Rust", 10, 9, True]]
    assert year[4] == [[100.0, 100.0, 1.0], [50.0, None, None], [310.0, 310.0, 1.0]]
    assert year[5] == [[0]]
    rows = labels["rows"]
    n = rows[0][-1]
    assert rows == [["built", "AI-built", 10, 1, 1, n], ["few", "Too few commits", 3, 0, 1, n], ["heavy", "AI-heavy", 10, 1, 1, n], ["none", "No marks", 10, 0, 1, n], ["old", "Older project", 10, 1, 1, n]]
    assert results["rows"] == [[5 * n, n, n, 20.0, 200]]

    report = subprocess.run([sys.executable, str(root / "tools" / "report.py")], capture_output=True, text=True, encoding="utf-8")
    assert report.returncode == 0, report.stderr
    assert "## Who qualifies" in report.stdout and "Fix \\| it" in report.stdout and "<b>" not in report.stdout
