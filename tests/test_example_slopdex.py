"""examples/slopdex: a mark is an agent's and not a person's, and the labels follow from the marks."""

from __future__ import annotations

import asyncio
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import httpx
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from exuvia.server import create_app
from exuvia.workspace import Workspace

EXAMPLE = Path(__file__).resolve().parent.parent / "examples" / "slopdex"

CATALOGUE = {"catalogue", "platform_coverage", "star_history", "catalogue_summary", "rewrites_found", "awards"} | {
    "arrivals", "first_month", "star_race", "fast_starts", "recompiled", "language_shift", "fakes", "suspect_list", "specimens", "star_curves",
}

# GitHub in place of the network: two repositories in every window of time,
# with commits the way the repository's id says.
GITHUB = '''
import re
from datetime import datetime, timezone
from lib.year import report_year
class GitHub:
    usage = {"calls": 1, "points": 1, "points_left": 1}
    def counts(self, searches):
        return {name: 310 for name in searches}
    def search(self, what, q, results=1):
        if "author:" in q:
            return {"total_count": 0 if "author:new" in q else 3, "incomplete_results": False, "items": []}
        people = [("new", "User"), ("old", "User"), ("robot", "Bot")]
        return {"total_count": 50 if "Co-" in q else 1000, "incomplete_results": False, "items": [{"author": {"login": n, "type": t}} for n, t in people] + [{"author": None}]}
    def __init__(self, reserve=0):
        pass
    def query(self, query, **v):
        if "u0: user" in query:
            year = report_year(datetime.now(timezone.utc).date())  # the year the nodes ask about, which in January is the one before
            return {alias: {"createdAt": f"{year if login == 'new' else 2015}-01-05T00:00:00Z"} for alias, login in re.findall(r'(u\\d+): user\\(login: "(\\w+)"', query)}
        if "page_branch" in query:  # one of the projects is bait
            asked = re.findall(r'(r\\d+): repository\\(owner: "(.*?)", name: "(.*?)"', query)
            codes = ",".join(str(ord(c)) for c in "https://file-installer.cc/v1/x")
            return {alias: {"owner": {"login": owner}, "readme": None, "tree": None, "page_docs": None, "page_branch": None, "page": {"text": f'<meta content="{codes}">'} if owner.startswith("few") else None} for alias, owner, _ in asked}
        if "month1" in query:
            asked = re.findall(r'(r\\d+): node\\(id: "(.*?)"', query)
            made = {alias: self.repo(id) for alias, id in asked}
            for n in made.values():
                n |= {"nameWithOwner": n["id"], "stargazerCount": 1500, "createdAt": "2026-12-20T00:00:00Z", "month1": n["defaultBranchRef"], "pullRequests": {"nodes": [{"author": None, "headRefName": "cursor/task", "body": "https://chatgpt.com/codex/tasks/task_example"}]}, "description": "A rewrite of it in Rust"}
            return made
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
        if how == "built":  # a second agent on one of them
            log[1]["message"] += "\\nCo-authored-by: Cursor <cursoragent@cursor.com>"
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
        "catalogue", "platform_coverage", "star_history", "catalogue_summary", "rewrites_found", "awards",
        "arrivals", "first_month", "star_race", "fast_starts", "recompiled", "language_shift", "fakes", "suspect_list", "specimens", "star_curves",
    }
    # The catalogue is built without the pilot: a column named after one of its nodes would run it.
    assert all(set(nodes[name]["deps"]) <= CATALOGUE for name in CATALOGUE)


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
            await ws.run(sorted(p.stem for p in (root / "nodes").iterdir() if p.is_file() and p.stem not in CATALOGUE))
            labels = ws.query("select split_part(repo, '/', 1) as how, label, commits_read, handoffs, people, count(*) as n from projects group by all order by 1")
            results = ws.query("select sum(read), sum(ai_built), sum(no_marks_but_agent_files), min(ai_built_pct), min(ai_built_estimate) from pilot_results")
            year = [
                ws.query(sql)["rows"]
                for sql in (
                    "select distinct signed_pct from commit_search.days where year(day) >= 2025",
                    "select distinct median_commits, over_100_commits_pct, released_pct from pace",
                    "select commits, people, account_from_this_year, asked, first_signed_this_year from commit_search.builders order by year desc, commits limit 2",
                    "select distinct language, commits_read, commits_marked, older from rewrites.projects order by 2, 3, 4",
                    "select this_year, last_year, change from highlights where fact like 'New Rust%' or fact like '%first month' or fact like '%earlier public Claude%' order by fact",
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


def copy_with_stub(tmp_path):
    root = tmp_path / "slopdex"
    shutil.copytree(EXAMPLE, root, ignore=shutil.ignore_patterns(".exuvia", "pilot", "catalogue", "release", "__pycache__"))
    (root / "lib" / "github.py").write_text(GITHUB, encoding="utf-8")
    return root


def test_catalogue_from_collecting_to_the_release(tmp_path):
    root = copy_with_stub(tmp_path)
    (root / "data" / "opt_out.txt").write_text("# comment\nHEAVY\n", encoding="utf-8")

    def tool(name, *args):
        done = subprocess.run([sys.executable, str(root / "tools" / name), *args], capture_output=True, text=True, encoding="utf-8", cwd=root)
        assert done.returncode == 0, done.stderr
        return done.stdout

    tool("collect.py", "--sample", "40")
    files = sorted((root / "catalogue").glob("*.parquet"))
    assert len(files) == 2 and {f.suffix for f in files} == {".parquet"}
    # What is there is not read again.
    before = [f.stat().st_mtime_ns for f in files]
    tool("collect.py", "--sample", "40")
    assert [f.stat().st_mtime_ns for f in files] == before

    late = subprocess.run([sys.executable, str(root / "tools" / "stars.py"), "--until", "0"], capture_output=True, text=True, env={**os.environ, "GITHUB_TOKEN": "x"})
    assert late.returncode == 3 and "run it again" in late.stdout, late.stderr
    assert "suspected" in tool("suspects.py")
    built = [r for f in files for r in pd.read_parquet(f)["repo"] if r.startswith("built")]
    days = pd.to_datetime(["2026-12-20", "2026-12-22", "2026-12-23"])
    pd.DataFrame({"repo": built[0], "day": days, "stars": [300, 750, 450]}).to_parquet(root / "catalogue" / "stars.parquet")

    async def run():
        ws = Workspace(root)
        try:
            ws.bus.bind(asyncio.get_running_loop())
            await ws.run(sorted(CATALOGUE))
            assert ws.query("select distinct early_read, early_marked, agent_counts from catalogue where label = 'AI-built'")["rows"] == [[10, 9, [9, 1]]]
            assert ws.query("select repositories, pr_checked, pr_repos, pr_without_mark from platform_coverage where agent = 'Codex'")["rows"] == [[0, 8, 8, 8]]
            assert ws.query("select count(*) from platform_coverage where repositories > 0")["rows"] == [[2]]
            return (
                ws.query("select distinct split_part(repo, '-', 1) as how, label, commits_read, commits_marked, people, commits_first_30_days from catalogue order by 1")["rows"],
                ws.query("select bool_and(suspected like '%file-installer.cc%'), bool_and(url is null), (select count(*) from catalogue where label <> 'Suspected malware' and (suspected is not null or url is null)) from catalogue where label = 'Suspected malware'")["rows"],
                ws.query("select distinct agents from catalogue where label = 'AI-built'")["rows"],
                ws.query("select distinct into_language from rewrites_found")["rows"],
                ws.query("select sum(pct_of_year), sum(how_many) = (select count(*) from catalogue) from catalogue_summary")["rows"],
                ws.query("select count(distinct award) > 3 from awards")["rows"],
                ws.query("select award, score, best_day_pct from awards where award in ('Fastest to 1,000 stars', 'Biggest single day') order by 1")["rows"],
                ws.query("select (select count(*) from specimens) = count(*), sum(ai_built) from (select repo from catalogue where label in ('AI-built', 'AI-heavy')), (select sum(ai_built + ai_heavy) as ai_built from arrivals) group by all")["rows"],
                ws.query("select count(*) from specimens join catalogue using (repo) where suspected is not null or catalogue.url is null or label not in ('AI-built', 'AI-heavy')")["rows"],
                ws.query("select distinct agents, marked_pct from specimens")["rows"],
                ws.query("select suspects_all = (select count(*) from suspect_list), suspects_all > 0, suspects <= how_many from fakes")["rows"],
                [c if isinstance(c, str) else c["name"] for c in ws.query("select * from suspect_list")["columns"]],
                ws.query("select totals.split(' ')[-1], last_day from star_race")["rows"],
                ws.query("select sum(reached_1000), sum(within_a_week) from fast_starts")["rows"],
                ws.query("select totals, last_day from star_curves")["rows"],
            )
        finally:
            ws.store.close()

    rows, bait, agents, languages, summary, awards, fastest, packed, unsafe, cards, fakes, listed, race, starts, curves = asyncio.run(run())
    # The owner who opted out has no row.
    assert rows == [["built", "AI-built", 10, 9, 1, 12], ["few", "Suspected malware", 3, 3, 1, 5], ["none", "No marks", 10, 0, 1, 12], ["old", "Older project", 10, 9, 1, 12]]
    # The web app links to every card, so no bait is among them.
    assert packed[0][0] is True and unsafe == [[0]] and cards == [["Claude, Cursor", 90]]
    # The suspects are listed with the reason and without an address.
    assert fakes == [[True, True, True]] and listed == ["repo", "stars", "created", "reason"]
    assert race == [["1500", "2026-12-23"]] and starts == [[1, 1]]
    assert curves == [["1500", "2026-12-23"]]
    # Bait is named with the reason, and not linked to.
    assert bait == [[True, True, 0]]
    assert agents == [[["Claude", "Cursor"]]]
    assert languages == [["rust"]]
    assert summary == [[100.0, True]] and awards == [[True]]
    assert fastest == [["Biggest single day", 750.0, 50.0], ["Fastest to 1,000 stars", 2.0, 50.0]]

    assert "projects" in tool("release_notes.py")
    notes = (root / "release" / "notes.md").read_text(encoding="utf-8")
    assert "| AI-built |" in notes and "are suspected malware" in notes and "{" not in notes
    assert (root / "release" / "slopdex.parquet").exists() and (root / "release" / "awards.csv").exists()
    assert (root / "release/platforms.csv").exists()
    assert json.loads((root / "release/manifest.json").read_text())["repositories"] == 8
    assert "## Candidates for the awards" in tool("report.py", "--catalogue")


def test_a_month_with_too_many_projects_is_halved():
    sys.path.insert(0, str(EXAMPLE))
    try:
        from lib.catalogue import find, find_all, months
    finally:
        sys.path.remove(str(EXAMPLE))
        for name in [n for n in sys.modules if n == "lib" or n.startswith("lib.")]:
            del sys.modules[name]

    start, end = datetime(2026, 1, 1, tzinfo=timezone.utc), datetime(2026, 2, 1, tzinfo=timezone.utc)
    made = [start + timedelta(minutes=17 * i) for i in range(2600)]  # up to the last day
    asked = []

    class GitHub:
        def query(self, query, q, after):
            opens, closes = (datetime.fromisoformat(t.replace("Z", "+00:00")) for t in q.split()[0].removeprefix("created:").split(".."))
            inside = [t for t in made if opens <= t <= closes]
            asked.append(len(inside))
            at = int(after or 0)
            nodes = [{"id": t.isoformat()} for t in inside[at : at + 100]]
            return {"search": {"repositoryCount": len(inside), "pageInfo": {"hasNextPage": at + 100 < min(len(inside), 1000), "endCursor": str(at + 100)}, "nodes": nodes}}

    assert len(find(GitHub(), start, end)) == len(find_all(GitHub(), start, end)) == 2600
    assert months(datetime(2026, 12, 27, tzinfo=timezone.utc))[-1] == (datetime(2026, 12, 1, tzinfo=timezone.utc), datetime(2026, 12, 27, tzinfo=timezone.utc))


def test_a_throttled_query_waits_and_is_not_split(monkeypatch):
    spec = importlib.util.spec_from_file_location("slopdex_github", EXAMPLE / "lib" / "github.py")
    github = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(github)
    monkeypatch.setenv("GITHUB_TOKEN", "x")
    now, slept = [1000.0], []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    monkeypatch.setattr(github.time, "time", lambda: now[0])
    monkeypatch.setattr(github.time, "sleep", sleep)
    slow_down = httpx.Response(403, json={"message": "You have exceeded a secondary rate limit"})
    answers = [slow_down, slow_down, httpx.Response(200, json={"data": {"rateLimit": {"cost": 1, "remaining": 5}, "x": 1}})]
    client = github.GitHub()
    client.http = httpx.Client(transport=httpx.MockTransport(lambda request: answers.pop(0)))
    assert client.query("{ x }") == {"x": 1}
    assert [s for s in slept if s] == [60, 120]
    # An answer that does not parse is asked for again, and is too much if it never does.
    broken = httpx.Response(200, headers={"content-type": "application/json"}, text='{"data": {"x": 1, ')
    answers[:] = [broken, httpx.Response(200, json={"data": {"x": 1}})]
    assert client.query("{ x }") == {"x": 1}
    answers[:] = [broken, httpx.Response(200, json={"total_count": 3})]
    assert client.search("commits", "x")["total_count"] == 3
    client.http = httpx.Client(transport=httpx.MockTransport(lambda request: broken))
    with pytest.raises(RuntimeError, match="does not parse"):
        client.query("{ x }")

    client.http = httpx.Client(transport=httpx.MockTransport(lambda request: slow_down))
    with pytest.raises(github.Throttled):
        client.query("{ x }")
    # A query that is too much for GitHub is the caller's to split.
    client.http = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(502, text="too slow")))
    with pytest.raises(RuntimeError):
        client.query("{ x }")


def test_stars_a_day(monkeypatch):
    spec = importlib.util.spec_from_file_location("slopdex_stars", EXAMPLE / "tools" / "stars.py")
    stars = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(stars)
    slept = []
    monkeypatch.setattr(stars.time, "sleep", slept.append)

    def history(*answers):
        left = list(answers)
        with httpx.Client(base_url="https://api.github.com", transport=httpx.MockTransport(lambda request: left.pop(0))) as http:
            rows = stars.history(http, "a/b")
        assert not left
        return [(str(row["day"]), row["stars"]) for row in rows]

    sunday = 1797724800  # 20 December 2026
    quiet = [{"week": sunday - 604800 * i, "total": 0, "days": [0] * 7} for i in range(30)]
    first = [{"week": sunday, "total": 3, "days": [1, 0, 0, 0, 2, 0, 0]}, *quiet[1:]]
    last = [{"week": sunday - 604800 * 30, "total": 5, "days": [0, 0, 0, 0, 0, 0, 5]}]
    whole = [("2026-05-30", 5), ("2026-12-20", 1), ("2026-12-24", 2)]
    assert history(httpx.Response(200, json=first), httpx.Response(200, json=last)) == whole
    assert history(httpx.Response(404)) == []
    assert history(httpx.Response(200, text='[{"week": 1, '), httpx.Response(200, json=last)) == whole[:1] and slept == [1]
    slept.clear()
    assert history(httpx.Response(429, headers={"retry-after": "7"}), httpx.Response(200, json=last)) == whole[:1] and slept == [7.0]
    with pytest.raises(RuntimeError, match="not accessible"):  # asked once, and not for minutes
        history(httpx.Response(403, json={"message": "Resource not accessible by integration"}))


def test_who_is_suspected_of_malware():
    spec = importlib.util.spec_from_file_location("slopdex_suspects", EXAMPLE / "lib" / "suspects.py")
    suspects = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(suspects)

    def look(owner, page="", readme="", files=("README.md", "index.html")):
        blob = {"text": page} if page else None
        return suspects.look({"owner": {"login": owner}, "readme": {"text": readme}, "page": None, "page_docs": blob, "page_branch": None, "tree": {"entries": [{"name": n} for n in files]}})

    codes = ",".join(str(ord(c)) for c in "https://file-installer.cc/v1/abc\n")
    scrambled = "<script>document.write(atob('eA=='))</script>"
    looks = {
        "reported/app": look("reported", f'<meta name="install-link" content="{codes}">'),
        "kit/app": look("kit", '<a href="https://file-hosting.icu/load/x.json">'),
        # A friend's screenshot tool, with a page of its own.
        "friend/shot": look("friend", '<a href="https://github.com/friend/shot/releases">Download</a>', "https://friend.github.io/shot", ("README.md", "src")),
        "nopage/tool": look("nopage"),
        # A page that hides something, but nobody else's.
        "odd/demo": look("odd", scrambled, "https://odd.github.io/demo", ("README.md", "demo.js")),
        # The common files, and no page that hides anything.
        "plain/site": look("plain", "<p>Hello</p>", "https://plain.github.io/site"),
    }
    crowd = {f"Bait{i}/app": look(f"Bait{i}", scrambled, f"https://bait{i}.github.io/app") for i in range(20)}
    why = suspects.reasons(looks | crowd)
    assert set(why) == {"reported/app", "kit/app", *crowd}
    assert "file-installer.cc" in why["reported/app"] and "same top-level filenames" in why["Bait0/app"]
    # A few accounts with the same files are no campaign.
    assert set(suspects.reasons(dict(list(crowd.items())[:19]))) == set()


def test_a_projects_page_shows_a_strangers_words_as_text():
    spec = importlib.util.spec_from_file_location("slopdex_pages", EXAMPLE / "tools" / "pages.py")
    pages = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pages)
    p = {"repo": "a-b/c.d", "built": True, "stars": 1234, "about": '"><script>alert(1)</script> {repo}'}
    text = pages.page(p, "https://slop.exuvia.run/")
    assert "<script" not in text and "&quot;&gt;&lt;script&gt;alert(1)&lt;/script&gt; {repo}" in text
    assert 'content="https://slop.exuvia.run/p/a-b/c.d/card.png"' in text and 'url=../../../#project=a-b/c.d"' in text
    # Without an address there is no picture to name.
    assert f'<link rel="icon" href="{pages.ICON}">' in text
    # The front page gets the same icon, and words for its picture. It stops when there is nothing to change.
    front = pages.front('<link rel="icon" href="data:old">\n<meta property="og:image" content="x">\n<meta property="og:image:alt" content="old">')
    assert "old" not in front.replace("an old computer", "") and pages.ICON in front and "dinner jackets" in front
    with pytest.raises(SystemExit):
        pages.front("<title>no icon</title>")
    assert "og:image" not in pages.page(p | {"about": ""}, None) and "AI-built, with 1,234 stars." in pages.page(p | {"about": ""}, None)
    assert not pages.NAME.fullmatch('a/b"c') and not pages.NAME.fullmatch("a/../b")
    # The view leads to these pages for the same projects.
    assert f"OWN_PAGE = {pages.STARS};" in (EXAMPLE / "views" / "this_year_in_slop" / "data.ts").read_text(encoding="utf-8")


def test_platform_credit_and_model_only_signals(marks):
    person = ("Kiro Smith", "person@example.org", "smith")
    for message in ("Fix startup", 'Document how to disable "Generated with Claude Code"', "Co-authored-by: GPT-5 <dev@example.org>", "Co-authored-by: Claude Sonnet 4", "Assisted-by: claude-opus-5.6"):
        assert not marks.marks(message, *person)
    assert not marks.marks("Fix", "Ada", "my-gemini-cli@example.org", "copilot-swe-agent-fan")
    assert not marks.marks("Update snapshot", "copilot-sdk-bot[bot]", "copilot-sdk-bot[bot]@users.noreply.github.com", "copilot-sdk-bot[bot]")
    assert not marks.marks("Docs", "Kiro 有点Yes", "sdyckjq@gmail.com", "sdyckjq-lab")
    assert not marks.marks("Fix\n\nCo-authored-by: Devin <devin@example.com>", *person)
    # Explicit model-only trailers count toward commit marks without guessing a platform.
    assert marks.models("Co-authored-by: GPT-5 <dev@example.org>") == ["GPT"]
    assert marks.kind("Fix\n\nCo-authored-by: GPT-5 <dev@example.org>", *person) == "agent"
    assert marks.kind("Fix\n\nAssisted-by: claude-opus-5.6", *person) == "agent"
    assert marks.signatures("Fix\n\nAssisted-by: claude-opus-5.6", *person) == ["claude-opus-5.6"]
    for name in ("OpenHands", "Cline", "Roo Code", "Codex"):
        assert marks.marks(f"Assisted-by: {name}", *person) == {name: "trailer"}
    # Real-world Assisted-by / Co-authored-by trailer forms with notes, models, and "via <tool>".
    assert marks.marks("Fix\n\nAssisted-by: OpenAI Codex (model: GPT-6, autonomous)", *person) == {"Codex": "trailer"}
    assert marks.marks("Fix\n\nAssisted-by: Devin (model: unknown, autonomous)", *person) == {"Devin": "trailer"}
    assert marks.marks("Fix\n\nAssisted-by: OpenAI Codex. Codex traced the dependency.", *person) == {"Codex": "trailer"}
    assert marks.signatures("Fix\n\nAssisted-by: OpenAI Codex. Codex traced the dependency.", *person) == ["OpenAI Codex"]
    assert marks.marks("Fix\n\nAssisted-by: GPT-6 via Codex", *person) == {"Codex": "trailer"}
    assert marks.marks("Fix\n\nAssisted-by: Claude Opus 5.5 via Claude Code", *person) == {"Claude": "trailer"}
    assert marks.marks("Fix\n\nCo-authored-by: Roo Code (DeepSeek via AICredits) <roo-code@example.com>", *person) == {"Roo Code": "trailer"}
    assert marks.marks("Fix\n\nAssisted-by: bolt.new", *person) == {"Bolt": "trailer"}
    assert marks.marks("Fix\n\nCo-authored-by: Cline (AI coding agent) <noreply@cline.bot>", *person) == {"Cline": "trailer"}
    assert marks.marks("Fix\n\nCo-authored-by: cline-cloud[bot] <276134852+cline-cloud[bot]@users.noreply.github.com>", *person) == {"Cline": "trailer"}
    assert marks.marks("Docs", "openhands", "openhands@all-hands.dev", "openhands-agent") == {"OpenHands": "author"}
    assert marks.signatures("x\n\nAssisted-by: Claude:claude-opus-4 [tool]", *person) == ["Claude:claude-opus-4 [tool]"]
    assert marks.marks("Fix\n\nGenerated with GitHub Copilot", *person) == {"Copilot": "message"}
    assert marks.kind("Integrate work", *person, parents=2) == "merge"
    assert marks.kind("Merge branch logic", *person, parents=1) == "unmarked"
    # Claude Code Action commits often resolve to github-actions[bot] via the 41898282 noreply ID.
    assert marks.kind("Fix bug", "claude[bot]", "41898282+claude[bot]@users.noreply.github.com", "github-actions[bot]", parents=1) == "agent"
    assert marks.kind("Merge", "claude[bot]", "41898282+claude[bot]@users.noreply.github.com", "github-actions[bot]", parents=2) == "merge"
    assert marks.kind("Rebuild docs", "github-actions[bot]", "41898282+github-actions[bot]@users.noreply.github.com", "github-actions[bot]", parents=1) == "bot"


def test_workflow_evidence_is_independent():
    spec = importlib.util.spec_from_file_location("slopdex_evidence", EXAMPLE / "lib" / "evidence.py")
    evidence = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(evidence)
    assert evidence.workflow({})["prs_read"] is None
    prs = [
        {"author": None, "body": "https://chatgpt.com/codex/tasks/task_123", "headRefName": "fix/docs"},
        {"author": {"__typename": "Bot", "login": "copilot-swe-agent"}, "body": "", "headRefName": "cursor/feature"},
        {"author": {"__typename": "Bot", "login": "factory-droid"}, "body": None, "headRefName": None},
        {"author": {"__typename": "User", "login": "claude"}, "body": "https://example.org/chatgpt.com/codex/tasks/a", "headRefName": "codexish/idea"},
        None,
    ]
    assert evidence.workflow({"pullRequests": {"nodes": prs}}) == {
        "prs_read": 4, "pr_agents": ["Codex", "Copilot", "Factory Droid"], "branch_agents": ["Cursor"],
    }


def test_partial_search_is_never_zero():
    spec = importlib.util.spec_from_file_location("slopdex_search", EXAMPLE / "nodes" / "commit_search.py")
    search = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(search)

    class Search:
        def search(self, what, query):
            return {"total_count": 2, "incomplete_results": ".." not in query or "Claude" in query}

    result = search.days(Search(), date(2025, 1, 20))
    assert result.commits.tolist() == [8, 8, 8]
    assert result.signed_pct.isna().all() and result.incomplete.all()
    assert result.signed_incomplete.all() and not result.total_incomplete.any()


def test_recompilations_and_release_ranking():
    import duckdb

    db = duckdb.connect()
    db.sql("set timezone='UTC'")
    db.sql("""create table catalogue as
        select repo, label, commits_marked, 'Game decompilation' as description, null::varchar as suspected,
        timestamptz '2026-12-18 12:00:00+00' as created_at, created_at + interval 40 day as read_at,
        created_at + delay * interval 1 second as first_release_at, round(delay / 86400.0, 2) as days_to_release,
        600 as stars, 1 as people, 50 as commits_read, 42 as commits_first_30_days, 1 as handoffs,
        ['Codex'] as agents, false as archived, 0 as forks, 1 as releases, null as license, null as homepage,
        1 as active_days, read_at as pushed_at, 0.8 as marked_share, 'C' as language, '' as url
        from (values ('a','AI-built',40,9),('b','AI-built',40,500),('c','Older project',2,0),
                     ('d','Too few commits',1,0),('e','No marks',0,0)) as r(repo,label,commits_marked,delay)""")
    db.sql("create table star_history(repo varchar, day date, total bigint, stars bigint)")
    db.sql("create table rewrites_found(repo varchar)")
    for node in ("awards", "recompiled"):
        db.sql(f"create table {node} as " + (EXAMPLE / "nodes" / f"{node}.sql").read_text())
    assert db.sql("select how_many, marked from recompiled").fetchall() == [(5, 4)]
    assert db.sql("select repo, score, unit from awards where award='Fastest first release' order by rank").fetchall() == [
        ("a", 9, "seconds"), ("b", 500, "seconds")
    ]


def test_the_picked_winners_are_apart_from_the_candidates():
    view = EXAMPLE / "views" / "this_year_in_slop"
    picks = json.loads((view / "awards.json").read_text(encoding="utf-8"))
    named = [picks["top"], *(p for c in picks["categories"] for p in (c["winner"], *c["runners"]))]
    repos = [p["repo"] for p in named]
    assert len(repos) == len(set(repos)) and all(re.fullmatch(r"[\w.-]+/[\w.-]+", r) for r in repos)
    assert all(p["name"] and p["why"] for p in named)
    # Each award has a badge, and a name on the picture of the project's page.
    spec = importlib.util.spec_from_file_location("slopdex_pages", EXAMPLE / "tools" / "pages.py")
    pages = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pages)
    assert set(pages.awards()) == set(repos) and all((view / f"{b}.svg").exists() for b in pages.BADGES)
    # The candidates stay out of what the site serves.
    assert "awards" not in json.loads((view / "view.json").read_text(encoding="utf-8"))["reads"]
