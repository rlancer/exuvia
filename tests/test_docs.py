"""The `docs` tool: exuvia's docs/*.md pages, by section, for the agent to read."""

import asyncio
import re
from pathlib import Path

from exuvia import docs
from exuvia.agent import SYSTEM, Agent
from exuvia.workspace import Workspace

DOCS_DIR = Path(__file__).resolve().parents[1] / "docs"


def doc_pages() -> list[Path]:
    return sorted(p for p in DOCS_DIR.iterdir() if p.is_file() and p.suffix == ".md")


def page_titles() -> list[str]:
    titles = []
    for p in doc_pages():
        first = p.read_text(encoding="utf-8").splitlines()[0]
        assert first.startswith("# "), f"{p.name} must start with '# Title'"
        titles.append(first[2:].strip())
    return titles


def test_every_doc_file_is_in_order():
    on_disk = {p.name for p in doc_pages()}
    assert set(docs.ORDER) == on_disk, (set(docs.ORDER) ^ on_disk)


def test_contents_lists_every_doc_page_and_not_contributor_notes():
    ok, text = docs.tool({})
    assert ok
    for title in page_titles():
        assert f"- {title} (" in text, title
    assert "  - Kerberos (" in text and "  - Releasing (" not in text  # Releasing is in CONTRIBUTING.md
    assert "- Contributing (" not in text
    assert re.search(r"- Deploying \(~[\d.]+k tokens\): \S", text)  # sizes and a summary


def test_a_topic_by_heading_anchor_or_path():
    for topic in ("Kerberos", "kerberos", "#kerberos", "Deploying > Kerberos", "deploying>KERBEROS"):
        ok, text = docs.tool({"topic": topic})
        assert ok and text.startswith("## Kerberos\n"), topic
    ok, text = docs.tool({"topic": "mcp-the-agents-tools-in-your-own-agent"})
    assert ok and text.startswith("# MCP: the agent's tools in your own agent")
    # A `#` page and its `##` subsections come back together when they fit.
    ok, text = docs.tool({"topic": "Views"})
    assert ok and text.startswith("# Views\n") and "## Rendering a view" in text


def test_a_long_section_lists_its_subsections():
    ok, text = docs.tool({"topic": "Deploying"})
    full = docs._full(docs.find("Deploying")[0])
    assert len(full) > docs.MAX_SECTION  # else this test checks nothing
    assert ok and text.startswith("# Deploying\n") and len(text) < docs.MAX_SECTION
    assert "## " not in text and "- Kerberos (" in text and "- Schedules, auth and settings (" in text


def test_every_section_is_sent_whole():
    # A `##` subsection longer than MAX_SECTION reaches the agent cut short, and
    # so does a `#` page's own intro: split it at a `###` instead.
    long = [f"{s.path}: {len(s.text):,}" for s in docs.sections() if len(s.text) > docs.MAX_SECTION]
    assert not long, f"sections longer than {docs.MAX_SECTION:,} characters: {long}"


def test_unknown_and_ambiguous_topics_say_what_to_do():
    ok, text = docs.tool({"topic": "nope"})
    assert not ok and "table of contents" in text
    ok, text = docs.tool({"topic": "Packages"})  # an exact heading wins over the ones that contain it
    assert ok and text.startswith("# Packages\n")
    ok, text = docs.tool({"topic": "pack"})
    assert not ok and "more than one section" in text and "Deploying > Packages your nodes import" in text


def test_a_query_returns_the_best_passages_first():
    ok, text = docs.tool({"query": "kerberos keytab"})
    assert ok
    first = re.findall(r"^## (.+)$", text, flags=re.MULTILINE)[0]
    assert first == "Deploying > Kerberos" and "keytab" in text
    ok, text = docs.tool({"query": "agent tokens"})
    assert ok and re.findall(r"^## (.+)$", text, flags=re.MULTILINE)[0] == "Deploying > Schedules, auth and settings"
    ok, text = docs.tool({"query": "postgres"})
    assert ok and re.findall(r"^## (.+)$", text, flags=re.MULTILINE)[0].startswith("Records")
    assert len(text) < 4 * docs.MAX_SECTION

    ok, text = docs.tool({"query": "zzzqqq"})
    assert ok and "Nothing in the documentation matches" in text


def test_questions_about_recent_features_find_their_section():
    # A rare word outweighs a common one ("fork" over "project"), a plural or
    # -ing form finds its word ("renaming" for "rename"), and a whole API
    # table does not outrank the section about the thing.
    for query, best in (
        ("fork a project", "Copying a project"),
        ("rename project", "Renaming a project"),
        ("polars lazyframe output", "Nodes"),
        ("emails on a run status", "Email: reports"),
        ("how do I email a chart", "Email: reports"),
        ("attach postgres", "Attach:"),
        ("push several nodes", "Push nodes"),
        ("app hostname", "Apps at addresses of their own"),
        ("who gets the test email", "Email: reports"),
        ("bypass storage big data store view", "Bypassing storage for big data"),
        ("browse_catalog huggingface public_s3", "Data sources:"),
    ):
        ok, text = docs.tool({"query": query})
        first = re.findall(r"^## (.+)$", text, flags=re.MULTILINE)[0]
        assert ok and best in first, (query, first)


def test_oracle_search_includes_the_admin_request_body():
    ok, match = docs.tool({"query": "Oracle"})
    topic = "Project grants for secrets and databases"
    assert ok and topic in match and "POST /api/admin/resources" in match
    assert '"kind": "oracle"' in match and '"password": "<from secret manager>"' in match
    ok, section = docs.tool({"topic": topic})
    assert ok and "GET /api/projects/{project}/resources" in section
    assert "-- connection: warehouse\nSELECT 1 AS probe FROM dual" in section


def test_a_plural_in_ies_finds_its_word_in_y():
    # site/src/lib/search.ts stems and matches the same way, to rank the same.
    stems = {w: docs._stem(w) for w in ("copies", "copied", "copying", "copy", "entries", "series", "dies", "ties")}
    assert stems == {
        "copies": "copy", "copied": "copy", "copying": "copy", "copy": "copy", "entries": "entry",
        "series": "sery", "dies": "dies", "ties": "ties",  # too short to stem: a 4-letter word is kept as typed
    }
    copy = docs._pattern("copy")
    assert all(copy.search(w) for w in ("copy", "copies", "copied")) and not copy.search("scope")
    assert docs._pattern("sery").search("a time series") and docs._pattern("dies").search("it dies")
    ok, text = docs.tool({"query": "copies of a project"})
    assert ok and re.findall(r"^## (.+)$", text, flags=re.MULTILINE)[0].endswith("> Copying a project")


def test_bad_input_comes_back_to_the_model():
    assert docs.tool({"query": "the of"}) == (False, "INVALID_INPUT: `query` needs words to search for")
    ok, text = docs.tool({"topic": "Views", "query": "react"})
    assert not ok and "not both" in text
    ok, text = docs.tool({"topic": 3})
    assert not ok and "strings" in text
    ok, text = docs.tool({"page": "x"})
    assert not ok and "unexpected" in text


def test_headings_inside_code_blocks_are_not_sections():
    text = "# One\n\ntext\n\n```bash\n# not a heading\n## also not\n```\n\n## Two\n\nmore\n"
    secs = docs._split(text)
    assert [(s.title, s.level, s.parent) for s in secs] == [("One", 1, None), ("Two", 2, "One")]
    assert "# not a heading" in secs[0].text


def test_a_subheading_titles_the_paragraph_after_it():
    """`###` headings stay inside their `##` section, and search and the
    summary read each as the bold title of the paragraph it heads."""
    text = "## Settings\n\n### Email\n\nSMTP relay.\n\n### Auth.\n\nA token.\n\n### Table\n\n| a | b |\n"
    assert docs._paragraphs(text)[1:] == ["**Email.** SMTP relay.", "**Auth.** A token.", "| a | b |"]
    [section] = docs._split("# Top\n\n" + text)[1:]
    assert section.title == "Settings" and "### Email" in section.text
    assert docs.summary(section) == "Covers: Email; Auth."
    found = [s for s in docs.sections() if s.title == "Schedules, auth and settings"]
    assert docs.summary(found[0]).startswith("Covers: Hosts that sleep or scale to zero; Failure notifications; Email;")


def test_an_installed_copy_reads_bundled_docs(monkeypatch, tmp_path):
    """A wheel bundles docs/*.md under exuvia/_docs/: outside a source
    checkout, the tool reads them via importlib.resources."""
    pkg = tmp_path / "pkg"
    bundled = pkg / "_docs"
    bundled.mkdir(parents=True)
    (bundled / "deploying.md").write_text((DOCS_DIR / "deploying.md").read_text(encoding="utf-8"), encoding="utf-8")

    monkeypatch.setattr(docs, "_checkout_docs", lambda: None)
    monkeypatch.setattr(docs.resources, "files", lambda name: pkg)
    docs.pages.cache_clear(), docs.sections.cache_clear()
    try:
        assert docs.find("Kerberos")[0] is not None
    finally:
        docs.pages.cache_clear(), docs.sections.cache_clear()


def test_the_agent_has_the_tool_and_is_told_to_use_it(tmp_path):
    agent = Agent(Workspace(tmp_path))
    ok, text, _ = asyncio.run(agent.call_tool("docs", {"topic": "Hub"}))
    assert ok and text.startswith("# Hub: many projects from one process")
    ok, text, _ = asyncio.run(agent.call_tool("docs", {"topic": 1}))
    assert not ok and text.startswith("INVALID_INPUT")
    assert "read `docs` before you answer" in SYSTEM


def test_the_agent_is_pointed_at_exuvia_mirror_and_finds_it(tmp_path):
    # Nothing in a project's tools makes a git copy of its history, so the
    # guide and the tools that touch history name the command, and the
    # words a user would use find its section.
    from exuvia.agent import TOOLS

    assert "`exuvia mirror`" in SYSTEM and "topic `The history in git`" in SYSTEM
    described = {t["name"]: t["description"] for t in TOOLS}
    assert "exuvia mirror" in described["docs"] and "exuvia mirror" in described["list_revisions"]
    section, _ = docs.find("The history in git")
    assert section is not None and "exuvia mirror" in section.text
    for words in ("back up code to github", "git history", "push code to a github repository"):
        best = re.search(r"^## (.+)$", docs.search(words) or "", re.M)
        assert best and "The history in git" in best.group(1), (words, best and best.group(1))


def test_every_tool_is_documented():
    # docs/ is the docs site and the `docs` tool, so a tool added to the agent
    # or to a hub's MCP server is named there too: under "The agent" for a
    # project tool, under "MCP" for a hub's own.
    from exuvia.agent import TOOLS
    from exuvia.mcp_server import HUB_TOOLS

    def section(title: str) -> str:
        found, _ = docs.find(title)
        assert found is not None, title
        return docs._full(found)

    agent, mcp = section("The agent"), section("MCP: the agent's tools in your own agent")
    missing = [t["name"] for t in TOOLS if f"`{t['name']}`" not in agent]
    assert not missing, f"tools not named under 'The agent': {missing}"
    missing = [t["name"] for t in HUB_TOOLS if f"`{t['name']}`" not in mcp]
    assert not missing, f"hub tools not named under 'MCP': {missing}"


def test_the_guide_covers_code_history_and_the_hub_its_organizing_tools():
    from exuvia.mcp_server import ORGANIZE_TOOLS, hub_instructions

    for tool in ("list_revisions", "restore_node", "list_tags", "read_tag"):
        assert tool in SYSTEM, tool
    text = hub_instructions("https://hub.example.com", [])
    assert "Data API" in text
    named = [t["name"] for t in ORGANIZE_TOOLS if t["name"] in text]
    assert len(named) >= 5 and "set_project_group" in named, named
