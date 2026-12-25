"""Project documents: a README.md at the root and Markdown under docs/, for
people. Path-safe, versioned like code, written by the API and the agent,
linked to the graph with [[node:…]], and in the guide and the hub's list."""

import asyncio
import json
import textwrap
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from exuvia.agent import READ_TOOLS, TOOLS, Agent
from exuvia.exports import code_files
from exuvia.hub import Hub
from exuvia.mcp_server import hub_instructions
from exuvia.project import Project, doc_links, doc_path, doc_summary, doc_title
from exuvia.server import create_app
from exuvia.workspace import Workspace

from links import link_file, link_folder

PRICES = '''
import exuvia

@exuvia.node()
def prices():
    import pandas as pd
    return pd.DataFrame({"x": [1]})
'''


def node(root: Path, name: str, body: str) -> None:
    (root / "nodes").mkdir(parents=True, exist_ok=True)
    (root / "nodes" / f"{name}.py").write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


def call(agent, name, args):
    async def go():
        agent.ws.bus.bind(asyncio.get_running_loop())
        return await agent._call(name, args)

    return asyncio.run(go())


# -- paths ---------------------------------------------------------------------
@pytest.mark.parametrize(
    "ref, path",
    [
        ("README.md", "README.md"),
        ("readme", "README.md"),
        ("plan", "docs/plan.md"),
        ("plan.md", "docs/plan.md"),
        ("docs/plan", "docs/plan.md"),
        ("docs/plan.md", "docs/plan.md"),
        ("research/notes", "docs/research/notes.md"),
        ("decision-log", "docs/decision-log.md"),
    ],
)
def test_a_document_reference_names_one_path(ref, path):
    assert doc_path(ref) == path


@pytest.mark.parametrize(
    "ref", ["", "  ", "../x.md", "docs/../x.md", "/etc/passwd", "docs/.hidden.md", "notes.txt", "lib/stats.py", "a b", None]
)
def test_anything_else_is_not_a_document(ref):
    with pytest.raises(ValueError):
        doc_path(ref)


def test_a_symlink_out_of_docs_is_refused(tmp_path):
    p = Project(tmp_path)
    outside = tmp_path.parent / f"{tmp_path.name}-outside"
    outside.mkdir()
    (outside / "notes.md").write_text("# Not the project's\n", encoding="utf-8")
    link_folder(p.docs_dir / "out", outside)
    link_file(p.docs_dir / "notes.md", outside / "notes.md")
    with pytest.raises(ValueError, match="outside"):
        p.write_doc("docs/out/x.md", "hi")
    assert not (outside / "x.md").exists()
    with pytest.raises(ValueError, match="outside"):
        p.read_doc("docs/out/notes.md")
    assert p.doc_files() == []  # nor listed, and so not kept as a revision


def test_a_document_has_a_size_limit(tmp_path):
    with pytest.raises(ValueError):
        Project(tmp_path).write_doc("plan", "x" * (512 * 1024 + 1))


# -- title, summary, links -----------------------------------------------------
def test_title_and_summary():
    text = textwrap.dedent(
        """\
        ---
        owner: data team
        ---
        <!-- a comment
        over two lines -->
        [![ci](https://x/badge.svg)](https://x)

        # Risk signals

        ```python
        not = "this"
        ```

        Daily **risk signals** from the [vendor](https://example.com) feeds,
        built on [[node:risk_model|the risk model]] and `prices`.

        A second paragraph.
        """
    )
    assert doc_title(text, "README.md") == "Risk signals"
    assert doc_summary(text) == "Daily risk signals from the vendor feeds, built on the risk model and prices."
    assert doc_title("no heading", "docs/plan.md") == "plan"
    assert doc_summary("# Only a title\n") == ""
    long = doc_summary("word " * 200, limit=40)
    assert len(long) <= 40 and long.endswith("…")


def test_links_are_found_once_each():
    text = "See [[node:a]], [[view:board|the board]], [[doc:plan]] and [[node:a]] again; [[nope:x]] is not one."
    assert doc_links(text) == [
        {"kind": "node", "target": "a"},
        {"kind": "view", "target": "board"},
        {"kind": "doc", "target": "plan"},
    ]


# -- the API -------------------------------------------------------------------
def test_api_reads_writes_and_versions_documents(tmp_path):
    node(tmp_path, "prices", PRICES)
    client = TestClient(create_app(tmp_path))
    with client:
        assert client.get("/api/docs").json() == {"docs": []}
        r = client.put("/api/docs/README.md", json={"source": "# Desk\n\nWhat this is. See [[doc:plan]].\n"})
        assert r.status_code == 200 and r.json()["broken_links"] == ["[[doc:plan]]"]
        r = client.put("/api/docs/docs/plan.md", json={"source": "# The plan\n\n- [ ] [[node:prices]]\n- [ ] [[node:risk]]\n"})
        assert r.json() == {
            "path": "docs/plan.md", "name": "plan", "bytes": 54, "broken_links": ["[[node:risk]]"],
            "source_hash": client.get("/api/docs/plan").json()["source_hash"],
        }
        assert (tmp_path / "docs" / "plan.md").read_text(encoding="utf-8").startswith("# The plan")

        listed = client.get("/api/docs").json()["docs"]
        assert [(d["path"], d["name"], d["title"]) for d in listed] == [
            ("README.md", "README", "Desk"),
            ("docs/plan.md", "plan", "The plan"),
        ]
        assert client.get("/api/docs/plan").json()["source"].startswith("# The plan")
        assert client.get("/api/docs/docs/nope.md").status_code == 404
        assert client.put("/api/docs/docs/..%2F..%2Fx.md", json={"source": "x"}).status_code == 400
        assert not (tmp_path / "x.md").exists() and not (tmp_path.parent / "x.md").exists()
        assert client.put("/api/docs/lib/x.py", json={"source": "x"}).status_code == 400

        # Every save is a revision, and a restore brings an old one back.
        client.put("/api/docs/docs/plan.md", json={"source": "# The plan, v2\n"})
        revs = client.get("/api/code/revisions", params={"path": "docs/plan.md"}).json()
        revs = revs["revisions"] if isinstance(revs, dict) else revs
        plan = [r for r in revs if r["path"] == "docs/plan.md"]
        assert len(plan) >= 2
        first = plan[-1]["hash"]
        r = client.post("/api/docs-restore/docs/plan.md", json={"hash": first})
        assert r.status_code == 200 and r.json()["title"] == "The plan"
        assert client.post("/api/docs-restore/docs/plan.md", json={"hash": "nope"}).status_code == 404

        assert client.delete("/api/docs/docs/plan.md").json() == {"deleted": "docs/plan.md"}
        assert client.delete("/api/docs/docs/plan.md").status_code == 404
        assert [d["path"] for d in client.get("/api/docs").json()["docs"]] == ["README.md"]


def test_documents_are_in_the_code_archive(tmp_path):
    node(tmp_path, "prices", PRICES)
    p = Project(tmp_path)
    p.write_doc("README.md", "# x\n")
    p.write_doc("research/notes", "# notes\n")
    files = code_files(p, p.load())
    assert files.count("README.md") == 1 and "docs/research/notes.md" in files


# -- the agent -----------------------------------------------------------------
def test_agent_document_tools(tmp_path):
    node(tmp_path, "prices", PRICES)
    agent = Agent(Workspace(tmp_path))
    names = {t["name"] for t in TOOLS}
    assert {"list_docs", "read_doc", "write_doc", "edit_doc", "delete_doc", "restore_doc"} <= names
    assert {"list_docs", "read_doc"} <= READ_TOOLS and not {"write_doc", "edit_doc", "delete_doc", "restore_doc"} & READ_TOOLS

    ok, text, extra = call(agent, "write_doc", {"path": "plan", "source": "# Plan\n\n- [ ] build [[node:prices]]\n"})
    assert ok and json.loads(text)["broken_links"] == [] and extra == {"doc": "docs/plan.md"}
    ok, text, _ = call(agent, "edit_doc", {"path": "docs/plan.md", "old_string": "- [ ]", "new_string": "- [x]"})
    assert ok and "+- [x] build" in json.loads(text)["diff"]
    ok, text, _ = call(agent, "read_doc", {"path": "plan"})
    assert ok and text == "# Plan\n\n- [x] build [[node:prices]]\n"
    ok, text, _ = call(agent, "edit_doc", {"path": "plan", "old_string": "nope", "new_string": "x"})
    assert not ok and "not changed" in text
    ok, text, _ = call(agent, "read_doc", {"path": "missing"})
    assert not ok and "docs/missing.md" in text
    ok, text, _ = call(agent, "write_doc", {"path": "lib/x.py", "source": "x"})
    assert not ok and "docs/" in text
    ok, text, _ = call(agent, "list_docs", {})
    assert ok and [d["path"] for d in json.loads(text)] == ["docs/plan.md"]

    ok, text, extra = call(agent, "list_revisions", {"path": "plan"})
    assert ok and extra == {"file": "docs/plan.md"}
    revs = json.loads(text)
    ok, text, _ = call(agent, "restore_doc", {"path": "plan", "hash": revs[-1]["hash"]})
    assert ok and "restored docs/plan.md" in text
    assert "- [ ] build" in (tmp_path / "docs" / "plan.md").read_text(encoding="utf-8")

    ok, text, _ = call(agent, "delete_doc", {"path": "plan"})
    assert ok and not (tmp_path / "docs" / "plan.md").exists()


def test_the_guide_holds_the_readme_and_lists_the_documents(tmp_path):
    node(tmp_path, "prices", PRICES)
    ws = Workspace(tmp_path)
    agent = Agent(ws)
    assert "## Project documents" not in agent.instructions()
    assert "## Documents" in agent.instructions()

    ws.write_doc("README.md", "# Desk\n\nRisk signals for the desk.\n")
    ws.write_doc("plan", "# The plan\n\nPhase 1.\n")
    guide = agent.instructions()
    assert "<readme>\n# Desk\n\nRisk signals for the desk.\n</readme>" in guide
    assert "- `docs/plan.md`: The plan (1 KB)" in guide

    ws.write_doc("README.md", "# Desk\n\nThe opening paragraph.\n\n" + "More. " * 2000)
    guide = agent.instructions()
    assert "<readme>" not in guide and "begins: The opening paragraph." in guide


# -- the hub -------------------------------------------------------------------
def test_the_hub_lists_a_project_with_its_readme_summary(tmp_path):
    (tmp_path / "desk" / "nodes").mkdir(parents=True)
    (tmp_path / "desk" / "README.md").write_text("# Desk\n\nRisk signals for the desk.\n", encoding="utf-8")
    (tmp_path / "bare" / "nodes").mkdir(parents=True)
    listed = {p["id"]: p for p in Hub(tmp_path).list()}
    assert listed["desk"]["description"] == "Risk signals for the desk."
    assert listed["bare"]["description"] == ""
    text = hub_instructions("http://hub", list(listed.values()))
    assert "- desk: desk (0 nodes): Risk signals for the desk." in text

    # What its settings say comes first; what a hand edit left that is no tag is passed over.
    (tmp_path / "desk" / "exuvia.json").write_text('{"description": "Limits.", "tags": ["Risk", 3, "a,b"]}', encoding="utf-8")
    (tmp_path / "bare" / "exuvia.json").write_text('{"description": 7, "tags": "risk"}', encoding="utf-8")
    listed = {p["id"]: p for p in Hub(tmp_path).list()}
    assert (listed["desk"]["description"], listed["desk"]["tags"]) == ("Limits.", ["risk"])
    assert (listed["bare"]["description"], listed["bare"]["tags"]) == ("", [])
    text = hub_instructions("http://hub", list(listed.values()))
    assert "- desk: desk (0 nodes; tags: risk): Limits." in text


# -- the file watcher ----------------------------------------------------------
def test_hand_edits_to_root_files_and_docs_are_seen_as_made(tmp_path):
    """The README, AGENTS.md and exuvia.json at the root are watched (not
    recursively, so .exuvia/ is not), and docs/ like the code folders: a
    hand edit is recorded at once, as one made on disk."""
    import time

    node(tmp_path, "prices", PRICES)
    ws = Workspace(tmp_path)

    async def until(paths):
        deadline = time.monotonic() + 15
        while time.monotonic() < deadline:
            seen = {r["path"]: r["origin"] for r in ws.code_revisions()}
            if paths <= set(seen):
                break
            await asyncio.sleep(0.1)
        return {r["path"]: r["origin"] for r in ws.code_revisions()}

    async def go():
        await ws.start()
        try:
            await asyncio.sleep(0.5)  # let the watchers start
            # The root files alone first: no other change would reload the project for them.
            (tmp_path / "README.md").write_text("# Desk\n\nEdited by hand.\n", encoding="utf-8")
            (tmp_path / "AGENTS.md").write_text("Use the vendor's calendar.\n", encoding="utf-8")
            first = await until({"README.md", "AGENTS.md"})
            (tmp_path / "docs" / "plan.md").write_text("# Plan\n", encoding="utf-8")
            return first, await until({"docs/plan.md"})
        finally:
            await ws.stop()

    first, then = asyncio.run(go())
    assert (first.get("README.md"), first.get("AGENTS.md")) == ("file", "file")
    assert then.get("docs/plan.md") == "file"
    assert "Use the vendor's calendar." in Agent(ws).instructions()
