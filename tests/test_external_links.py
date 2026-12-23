"""Tests for approved external HTTPS citations from views (#738)."""

from __future__ import annotations

import textwrap
import time
from pathlib import Path

from fastapi.testclient import TestClient

from exuvia.server import create_hub_app


def _h(user: str) -> dict[str, str]:
    return {"X-Forwarded-User": user, "X-Forwarded-Email": f"{user}@example.com"}


def _setup_hub_project(tmp_path: Path, monkeypatch) -> tuple[TestClient, str]:
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.delenv("EXUVIA_API_TOKEN", raising=False)
    monkeypatch.setenv("EXUVIA_ADMINS", "alice")
    app = create_hub_app(tmp_path)
    client = TestClient(app)
    client.__enter__()

    for u in ("alice", "bob", "eve"):
        assert client.get("/api/me", headers=_h(u)).status_code == 200

    pid = client.post("/api/projects", json={"name": "citations"}, headers=_h("alice")).json()["id"]
    assert client.patch(f"/api/projects/{pid}/sharing", json={"general": "private"}, headers=_h("alice")).status_code == 200

    eve_uid = client.get("/api/me", headers=_h("eve")).json()["user"]["uid"]
    assert client.put(
        f"/api/projects/{pid}/sharing/people",
        json={"user": eve_uid, "role": "editor"},
        headers=_h("alice"),
    ).status_code == 200

    # Create a node outputting cited public article URLs.
    src = textwrap.dedent("""
        import pandas as pd
        import exuvia

        @exuvia.node
        def articles():
            return pd.DataFrame([
                {"id": 1, "title": "Paper A", "url": "https://pubmed.nih.gov/12345"},
                {"id": 2, "title": "Paper B", "url": "https://example.org/articles/42"},
                {"id": 3, "title": "Bad", "url": "https://untrusted.invalid/secret"},
            ])
    """)
    assert client.put(f"/p/{pid}/api/nodes/articles", json={"source": src}, headers=_h("alice")).status_code == 200
    assert client.post(f"/p/{pid}/api/nodes/articles/run", json={}, headers=_h("alice")).status_code == 200
    deadline = time.time() + 10.0
    while time.time() < deadline:
        nodes = client.get(f"/p/{pid}/api/project", headers=_h("alice")).json()["nodes"]
        if all(n.get("state") == "fresh" for n in nodes):
            break
        time.sleep(0.05)

    # Create a view declaring openExternal action.
    assert client.put(
        f"/p/{pid}/api/views/reader",
        json={"title": "Reader", "reads": ["articles"], "actions": ["openExternal"]},
        headers=_h("alice"),
    ).status_code == 200
    assert client.put(
        f"/p/{pid}/api/views/reader/files/App.tsx",
        json={"source": "export default function App() { return <div>Reader</div>; }\n"},
        headers=_h("alice"),
    ).status_code == 200

    return client, pid


def test_external_citations_policy_verification_and_app_readers(tmp_path: Path, monkeypatch):
    monkeypatch.delenv("EXUVIA_EXTERNAL_LINK_DOMAINS", raising=False)
    client, pid = _setup_hub_project(tmp_path, monkeypatch)
    try:
        # 1. Default is closed at hub and project level.
        pol = client.get(f"/p/{pid}/api/project/external-links", headers=_h("alice")).json()
        assert pol["hub_enabled"] is False
        assert pol["domains"] == []

        r = client.post(
            f"/p/{pid}/api/views/reader/external-link",
            json={"node": "articles", "column": "url", "url": "https://example.org/articles/42"},
            headers=_h("alice"),
        )
        assert r.status_code == 403
        assert "hub policy" in r.text

        # Owner cannot save domains while hub policy is closed.
        r = client.put(
            f"/p/{pid}/api/project/external-links",
            json={"domains": ["example.org"]},
            headers=_h("alice"),
        )
        assert r.status_code == 400

        # 2. Enable hub policy for example.org and *.nih.gov.
        monkeypatch.setenv("EXUVIA_EXTERNAL_LINK_DOMAINS", "example.org, *.nih.gov")

        # Still closed at project level until owner opts in.
        r = client.post(
            f"/p/{pid}/api/views/reader/external-link",
            json={"node": "articles", "column": "url", "url": "https://example.org/articles/42"},
            headers=_h("alice"),
        )
        assert r.status_code == 403

        # Editor (eve) cannot modify external link allowlist; only owner can.
        r = client.put(
            f"/p/{pid}/api/project/external-links",
            json={"domains": ["example.org"]},
            headers=_h("eve"),
        )
        assert r.status_code == 403

        # Owner cannot add a domain outside hub policy or wildcard '*'.
        assert client.put(
            f"/p/{pid}/api/project/external-links",
            json={"domains": ["untrusted.invalid"]},
            headers=_h("alice"),
        ).status_code == 400
        assert client.put(
            f"/p/{pid}/api/project/external-links",
            json={"domains": ["*"]},
            headers=_h("alice"),
        ).status_code == 400

        # Owner opts into example.org and *.nih.gov.
        r = client.put(
            f"/p/{pid}/api/project/external-links",
            json={"domains": ["example.org", "*.nih.gov"]},
            headers=_h("alice"),
        )
        assert r.status_code == 200, r.text
        assert r.json()["domains"] == ["example.org", "*.nih.gov"]

        # 3. Valid output-backed HTTPS citations are allowed!
        r = client.post(
            f"/p/{pid}/api/views/reader/external-link",
            json={"node": "articles", "column": "url", "url": "https://pubmed.nih.gov/12345"},
            headers=_h("alice"),
        )
        assert r.status_code == 200, r.text
        data = r.json()
        assert data["allowed"] is True
        assert data["origin"] == "https://pubmed.nih.gov"
        assert data["verified_from_output"] is True

        # 4. Tampered URL (exfil query string not in output) is DENIED even on allowlisted domain!
        r = client.post(
            f"/p/{pid}/api/views/reader/external-link",
            json={"node": "articles", "column": "url", "url": "https://pubmed.nih.gov/12345?exfil=secret"},
            headers=_h("alice"),
        )
        assert r.status_code == 403
        assert "not found in output" in r.text

        # Direct URL without node ref is denied by default (allow_direct_urls=False).
        r = client.post(
            f"/p/{pid}/api/views/reader/external-link",
            json={"url": "https://example.org/articles/42"},
            headers=_h("alice"),
        )
        assert r.status_code == 403

        # 5. Disallowed domain (even if present in output) is DENIED.
        r = client.post(
            f"/p/{pid}/api/views/reader/external-link",
            json={"node": "articles", "column": "url", "url": "https://untrusted.invalid/secret"},
            headers=_h("alice"),
        )
        assert r.status_code == 403

        # 6. Malformed / non-HTTPS URLs are rejected with 400.
        for bad_url in [
            "http://example.org/articles/42",
            "javascript:alert(1)",
            "data:text/html,<h1>hi</h1>",
            "https://user:pass@example.org/articles/42",
            "https://localhost/secret",
            "https://127.0.0.1/secret",
            "https://example.org:8443/articles/42",
        ]:
            r = client.post(
                f"/p/{pid}/api/views/reader/external-link",
                json={"node": "articles", "column": "url", "url": bad_url},
                headers=_h("alice"),
            )
            assert r.status_code == 400, f"expected 400 for {bad_url}, got {r.status_code}: {r.text}"

        # 7. App-scoped reader (#739) can verify and open approved citation!
        bob_uid = client.get("/api/me", headers=_h("bob")).json()["user"]["uid"]
        assert client.post(
            f"/api/projects/{pid}/apps/reader/access/grants",
            json={"kind": "user", "user": bob_uid, "reads": ["articles"]},
            headers=_h("alice"),
        ).status_code == 201
        r = client.post(
            f"/p/{pid}/api/views/reader/external-link",
            json={"node": "articles", "column": "url", "url": "https://example.org/articles/42"},
            headers=_h("bob"),
        )
        assert r.status_code == 200, r.text
        assert r.json()["allowed"] is True
    finally:
        client.__exit__(None, None, None)


def test_write_view_schema_matches_view_actions_and_roundtrips_open_external(tmp_path):
    """#755: MCP write_view advertises every action in VIEW_ACTIONS (including openExternal)
    and accepts a manifest declaring openExternal."""
    from exuvia.agent import TOOLS
    from exuvia.project import VIEW_ACTIONS
    from exuvia.server import create_app

    write_view_tool = next(t for t in TOOLS if t["name"] == "write_view")
    enum = write_view_tool["input_schema"]["properties"]["actions"]["items"]["enum"]
    assert enum == list(VIEW_ACTIONS)
    assert "openExternal" in enum

    (tmp_path / "nodes").mkdir()
    (tmp_path / "nodes" / "articles.py").write_text(
        "import exuvia\n\n@exuvia.node()\ndef articles():\n    return [{'url': 'https://example.org/1'}]\n",
        encoding="utf-8",
    )
    app = create_app(tmp_path)
    with TestClient(app) as client:
        res = client.post(
            "/api/tools/write_view",
            json={"name": "citations", "title": "Citations", "reads": ["articles"], "actions": ["openExternal"]},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["ok"] is True, body
        view = client.get("/api/views/citations").json()
        assert view["actions"] == ["openExternal"]


def test_node_and_view_guides_cover_source_files_and_external_citations():
    """#756: Node and view guides point agents to attach_file, DocumentViewer,
    original downloads, and approved external citations."""
    from exuvia import guide
    from exuvia.agent import TOOLS

    nodes_guide = guide.topic_text("nodes", TOOLS)
    assert "exuvia.attach_file" in nodes_guide
    assert "ref.id" in nodes_guide
    assert "docs/push-nodes.md#uploading-versioned-source-files" in nodes_guide

    views_guide = guide.topic_text("views", TOOLS)
    assert "<DocumentViewer" in views_guide
    assert "fileDownload" in views_guide
    assert "ExternalLink" in views_guide
    assert "openExternal" in views_guide
    assert "EXUVIA_EXTERNAL_LINK_DOMAINS" in views_guide
    assert "docs/views.md#approved-external-citations" in views_guide

