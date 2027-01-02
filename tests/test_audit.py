"""The hub's audit log (audit.py): what is recorded, what never is, and who
can read it."""

import csv
import io
import json
import os
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from exuvia import audit, server
from exuvia.server import create_hub_app

ROOT = {"X-Forwarded-User": "root"}
ALICE = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
BOB = {"X-Forwarded-User": "bob", "X-Forwarded-Email": "bob@example.com"}

# Routes that change something and are not in the log, with why.
CODE = "a code save: revisions name who made it"
RUN = "a run or its data: the run names who started it"
READ = "reads, or changes nothing worth keeping"
OWN = "a person's own setting, which gives nobody else anything"
NOT_AUDITED = {
    "POST /api/identity/verify": READ,
    "POST /api/identity/handoff/redeem": "the other service's half of project.handoff",
    "POST /auth/logout": "ends one's own session",
    "POST /api/me/mcp/presets/{name}/connect": OWN,
    "PUT /api/me/mcp/{name}": OWN,
    "DELETE /api/me/mcp/{name}": OWN,
    "POST /api/me/mcp/{name}/test": OWN,
    "POST /api/me/mcp/{name}/oauth": OWN,
    "DELETE /api/me/mcp/{name}/oauth": OWN,
    "POST /api/data/query": READ,
    "POST /api/runners/claim": RUN,
    "POST /api/runners/jobs/{job_id}/log": RUN,
    "PUT /api/runners/jobs/{job_id}/files/{name}": RUN,
    "PUT /api/runners/jobs/{job_id}/saved/{name}": RUN,
    "PUT /api/runners/jobs/{job_id}/output": RUN,
    "POST /api/runners/jobs/{job_id}/result": RUN,
    "POST /api/schedule/tick": RUN,
    "POST /api/admin/integrations/preview": READ,
    "POST /api/admin/backup/run": "pushes what backup.update set up",
    "POST /api/admin/s3-backup/run": "exports the hub to the bucket its server is set up with",
    "POST /api/mirror/run": "pushes what mirror.update set up",
    "POST /p/{project}/api/tools/{name}": "an agent's tool: code, runs and requests a person approves",
    "PATCH /p/{project}/api/project": CODE,
    "PUT /p/{project}/api/params/{name}": CODE,
    "DELETE /p/{project}/api/params/{name}": CODE,
    "PUT /p/{project}/api/stages/{name}": CODE,
    "DELETE /p/{project}/api/stages/{name}": CODE,
    "DELETE /p/{project}/api/env/requests/{name}": "turns an agent's request down",
    "DELETE /p/{project}/api/env/changes/{name}": "turns an agent's proposal down",
    "POST /p/{project}/api/packages": CODE,
    "PUT /p/{project}/api/packages/manifest": CODE,
    "POST /p/{project}/api/packages/retry": RUN,
    "DELETE /p/{project}/api/packages/requests/{request_id}": "turns an agent's request down",
    "POST /p/{project}/api/npm": CODE,
    "POST /p/{project}/api/catalogs/install": CODE,
    "DELETE /p/{project}/api/catalogs/{cid}": CODE,
    "PUT /p/{project}/api/nodes/{name}": CODE,
    "POST /p/{project}/api/nodes": CODE,
    "POST /p/{project}/api/folders": CODE,
    "DELETE /p/{project}/api/folders/{name}": CODE,
    "POST /p/{project}/api/folders/{name}/table": CODE,
    "POST /p/{project}/api/folders/{name}/text": CODE,
    "POST /p/{project}/api/folders/{name}/check": "reads what the folder has",
    "POST /p/{project}/api/folders/{name}/files": "uploads what `change` adds",
    "POST /p/{project}/api/folders/{name}/discard": "gives up what was uploaded and not added",
    "POST /p/{project}/api/folders/{name}/change": RUN,
    "POST /p/{project}/api/tables/{name}/rows": "kept in the table's own history, with who did it",
    "POST /p/{project}/api/tables/{name}/revert": "kept in the table's own history, with who did it",
    "POST /p/{project}/api/tables/{name}/check": "reads what is pasted",
    "POST /p/{project}/api/tables/{name}/publish": RUN,
    "POST /p/{project}/api/views/{view}/tables/{name}/rows": "kept in the table's own history, with who did it",
    "POST /p/{project}/api/views/{view}/tables/{name}/revert": "kept in the table's own history, with who did it",
    "POST /p/{project}/api/views/{view}/tables/{name}/publish": RUN,
    "DELETE /p/{project}/api/nodes/{name}": CODE,
    "PUT /p/{project}/api/files/{path:path}": CODE,
    "DELETE /p/{project}/api/files/{path:path}": CODE,
    "PUT /p/{project}/api/docs/{path:path}": CODE,
    "DELETE /p/{project}/api/docs/{path:path}": CODE,
    "POST /p/{project}/api/docs-restore/{path:path}": CODE,
    "PUT /p/{project}/api/views/{name}": CODE,
    "DELETE /p/{project}/api/views/{name}": CODE,
    "PUT /p/{project}/api/views/{name}/files/{path:path}": CODE,
    "DELETE /p/{project}/api/views/{name}/files/{path:path}": CODE,
    "POST /p/{project}/api/views/{name}/restore": CODE,
    "POST /p/{project}/api/nodes/{name}/restore": CODE,
    "POST /p/{project}/api/code/tags": CODE,
    "DELETE /p/{project}/api/code/tags/{name}": CODE,
    "POST /p/{project}/api/schedule/tick": RUN,
    "POST /p/{project}/api/nodes/{name}/schedule": "pauses or resumes a schedule",
    "POST /p/{project}/api/nodes/{name}/run": RUN,
    "POST /p/{project}/api/nodes/{name}/publish": RUN,
    "PUT /p/{project}/api/nodes/{name}/state": RUN,
    "POST /p/{project}/api/nodes/{name}/push": RUN,
    "POST /p/{project}/api/nodes/{name}/files": RUN,
    "POST /p/{project}/api/nodes/{name}/retract": RUN,
    "POST /p/{project}/api/push-batches": RUN,
    "POST /p/{project}/api/push-batches/{batch_id}/nodes/{name}": RUN,
    "POST /p/{project}/api/push-batches/{batch_id}/commit": RUN,
    "DELETE /p/{project}/api/push-batches/{batch_id}": RUN,
    "POST /p/{project}/api/cascade": RUN,
    "POST /p/{project}/api/run": RUN,
    "POST /p/{project}/api/run-stale": RUN,
    "POST /p/{project}/api/backfill": RUN,
    "DELETE /p/{project}/api/backfill": RUN,
    "POST /p/{project}/api/runs/{run_id}/cancel": RUN,
    "POST /p/{project}/api/storage/verify": READ,
    "POST /p/{project}/api/storage/retention/preview": READ,
    "POST /p/{project}/api/views/{name}/report": READ,
    "POST /p/{project}/api/views/{name}/log": READ,
    "POST /p/{project}/api/views/{name}/tasks/{task_id}/claim": READ,
    "POST /p/{project}/api/views/{name}/tasks/{task_id}/result": READ,
    "POST /p/{project}/api/nodes/{name}/search": READ,
    "POST /p/{project}/api/views/{name}/query": READ,
    "POST /p/{project}/api/views/{name}/search/{node}": READ,
    "POST /p/{project}/api/views/{name}/refresh": RUN,
    "POST /p/{project}/api/views/{name}/run": RUN,
    "POST /p/{project}/api/views/{name}/query/export": READ,
    "POST /p/{project}/api/views/{name}/external-link": READ,
    "POST /p/{project}/api/timeline/{post_id}/query": READ,
    "POST /p/{project}/api/agent/{session_id}/shown/{block_id}/query": READ,
    "POST /p/{project}/api/query": READ,
    "POST /p/{project}/api/query/export": READ,
    "POST /p/{project}/api/nodes/{name}/filter": READ,
    "POST /p/{project}/api/presence": READ,
    "POST /p/{project}/api/agent": "a chat: what the agent changes is recorded as a change",
    "POST /p/{project}/api/agent/{session_id}/cancel": READ,
    "DELETE /p/{project}/api/agent/{session_id}": "one's own chat",
    **{f"{m} {p}/mcp{s}": "MCP: its tools call the hub's API, which records them"
       for m in ("POST", "DELETE") for p in ("", "/p/{project}") for s in ("", "/")},
}


@pytest.fixture(autouse=True)
def env(monkeypatch):
    for name in ("EXUVIA_API_TOKEN", "EXUVIA_DB", "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_AUDIT_DAYS",
                 "EXUVIA_AUDIT_STDOUT", "EXUVIA_DEFAULT_ACCESS", "EXUVIA_SHARING"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "root")


@pytest.fixture
def hub(tmp_path, monkeypatch):
    static = tmp_path / "static"  # the UI's page, built or not
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><title>workbench</title>", encoding="utf-8")
    monkeypatch.setattr(server, "STATIC", static)
    with TestClient(create_hub_app(tmp_path / "hub")) as client:
        for who in (ROOT, ALICE, BOB):
            assert client.get("/api/me", headers=who).status_code == 200
        yield client


def uid(hub, name):
    return next(u["id"] for u in hub.app.state.hub.users.list() if u["name"] == name)


def log(hub, **params):
    """The entries, oldest first."""
    r = hub.get("/api/admin/audit", params=params, headers=ROOT)
    assert r.status_code == 200, r.text
    return r.json()["entries"][::-1]


def templates(app):
    return {(m, r.path) for r in app.router.routes for m in (getattr(r, "methods", None) or ())}


def test_every_route_that_changes_something_is_in_the_log_or_says_why_not(hub, monkeypatch, tmp_path):
    """A new route has to be put in audit.RULES or in NOT_AUDITED above."""
    monkeypatch.setenv("EXUVIA_AUTH", "oidc")
    monkeypatch.setenv("EXUVIA_OIDC_ISSUER", "https://sso.example.com")
    monkeypatch.setenv("EXUVIA_OIDC_CLIENT_ID", "exuvia")
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://hub.example.com")
    routes = templates(create_hub_app(tmp_path / "every"))
    changes = {(m, p) for m, p in routes if m not in ("GET", "HEAD", "OPTIONS")}
    audited = set()
    for m, p in changes:
        # A path with something in each {}: what a request for the route looks like.
        found = audit.rule_for(m, re.sub(r"\{\w+(:path)?\}", "x1", p))
        if found:
            audited.add((m, p))
    missing = {f"{m} {p}" for m, p in changes - audited} - set(NOT_AUDITED)
    assert not missing, f"put these in audit.RULES, or in NOT_AUDITED with why: {sorted(missing)}"
    assert not {f"{m} {p}" for m, p in audited} & set(NOT_AUDITED), "in both"
    assert not set(NOT_AUDITED) - {f"{m} {p}" for m, p in changes}, "routes that are gone"
    shapes = {(m, re.sub(r"\{\w+(:path)?\}", "{}", p)) for m, p in routes}
    gone = [r.path for r in audit.RULES
            if (r.method, re.sub(r"\{\w+\}", "{}", r.path)) not in shapes and r.action != "admin_access.open"]
    assert not gone, "rules for routes that are gone"


def test_who_shared_what_with_whom(hub):
    assert hub.post("/api/projects", json={"id": "sales", "access": "private"}, headers=ALICE).status_code == 200
    bob = uid(hub, "bob")
    people = "/api/projects/sales/sharing/people"
    assert hub.put(people, json={"user": bob, "role": "editor"}, headers=ALICE).status_code == 200
    assert hub.put(people, json={"email": "new@example.com", "role": "viewer"}, headers=ALICE).status_code == 200
    assert hub.delete(f"{people}/user:{bob}", headers=ALICE).status_code == 200
    assert hub.patch("/api/projects/sales/sharing", json={"general": "view"}, headers=ALICE).status_code == 200
    made = hub.post("/api/projects/sales/sharing/links", json={"name": "board", "expires_in_days": 7}, headers=ALICE)
    assert made.status_code == 201
    rows = log(hub)
    assert [(r["action"], r["project"], r["target"]) for r in rows] == [
        ("project.create", "sales", None), ("share.add", "sales", None), ("share.add", "sales", None),
        ("share.remove", "sales", f"user:{bob}"), ("share.update", "sales", None),
        ("share_link.create", "sales", made.json()["id"]),
    ]
    assert {(r["actor"], r["actor_id"], r["via"], r["outcome"], r["admin"]) for r in rows} == {
        ("alice", uid(hub, "alice"), "headers", "ok", False)}
    assert rows[1]["detail"] == {"user": bob, "user_name": "bob", "role": "editor"}
    assert rows[2]["detail"] == {"email": "new@example.com", "role": "viewer"}
    assert rows[3]["target_name"] == "bob"
    assert rows[5]["detail"] == {"name": "board", "expires_in_days": 7}
    token = made.json()["url"].rsplit("/", 1)[-1]
    assert token not in json.dumps(rows)


def test_a_change_that_was_refused_is_kept_as_denied_and_one_that_failed_is_not(hub):
    hub.post("/api/projects", json={"id": "sales"}, headers=ALICE)
    assert hub.delete("/api/projects/sales", headers=BOB).status_code == 403
    assert hub.delete("/api/projects/nope", headers=BOB).status_code == 404
    assert hub.put("/api/hub/env/K", json={"value": "v"}, headers=BOB).status_code == 403
    assert [(r["actor"], r["action"], r["project"], r["target"]) for r in log(hub, outcome="denied")] == [
        ("bob", "project.delete", "sales", None), ("bob", "hub_variable.set", None, "K")]
    assert [r["action"] for r in log(hub, outcome="ok")] == ["project.create"]


def test_secrets_never_reach_the_log(hub, capsys):
    hub.app.state.audit.stdout = True
    hub.post("/api/projects", json={"id": "sales"}, headers=ALICE)
    group = hub.post("/api/groups", json={"name": "Desk"}, headers=ALICE).json()["id"]
    put = [
        ("/api/hub/env/A", {"value": "hush-1", "secret": True}, ROOT),
        (f"/api/groups/{group}/env/B", {"value": "hush-2", "secret": True}, ALICE),
        ("/p/sales/api/env/C", {"value": "hush-3", "secret": False}, ALICE),
        ("/api/admin/backup", {"remote": "https://git.example.com/x.git", "token": "hush-5", "branch": "main"}, ROOT),
    ]
    for path, body, who in put:
        assert hub.put(path, json=body, headers=who).status_code == 200, path
    made = {"name": "warehouse", "kind": "postgres", "value": "postgresql://u:hush-6@db/x"}
    assert hub.post("/api/admin/resources", json=made, headers=ROOT).status_code < 300
    token = hub.post("/api/me/tokens", json={"name": "laptop"}, headers=ALICE).json()["token"]
    key = hub.post("/api/data-keys", json={"name": "bi", "projects": ["sales"]}, headers=ALICE).json()["key"]
    rows = log(hub)
    text = json.dumps(rows) + capsys.readouterr().out
    assert "hush" not in text and token not in text and key not in text
    by = {r["action"]: r for r in rows}
    assert by["group_variable.set"]["target_name"] == "Desk"
    assert by["group_variable.set"]["detail"] == {"variable": "B", "secret": True}
    assert by["variable.set"]["target"] == "C" and by["variable.set"]["project"] == "sales"
    assert by["resource.create"]["detail"] == {"name": "warehouse", "kind": "postgres"}
    assert by["data_key.create"]["detail"] == {"name": "bi", "projects": ["sales"]}
    assert by["agent_token.create"]["target"]


def test_grants_and_roles_name_what_they_were_about(hub):
    hub.post("/api/projects", json={"id": "sales"}, headers=ALICE)
    hub.post("/api/admin/resources", json={"name": "KEY", "kind": "secret", "value": "v"}, headers=ROOT)
    rid = hub.app.state.hub.resources.catalog()[0]["id"]
    assert hub.put(f"/api/admin/resources/{rid}/grants/sales", headers=ROOT).status_code < 300
    assert hub.delete(f"/api/admin/resources/{rid}", headers=ROOT).status_code < 300
    bob = uid(hub, "bob")
    assert hub.patch(f"/api/users/{bob}", json={"role": "admin"}, headers=ROOT).status_code == 200
    grant, gone, role = log(hub)[-3:]
    assert (grant["action"], grant["project"], grant["target_name"]) == ("resource.grant", "sales", "KEY")
    assert (gone["action"], gone["target_name"]) == ("resource.delete", "KEY")  # its name is asked for before it goes
    assert (role["action"], role["target_name"], role["detail"]) == ("user.update", "bob", {"role": "admin"})


def test_an_admin_using_their_admin_access_shows(hub):
    hub.post("/api/projects", json={"id": "sales", "access": "private"}, headers=ALICE)
    hub.get("/p/sales/", headers=ALICE)
    hub.get("/p/sales/?admin=1", headers=BOB, follow_redirects=False)  # not an admin: nothing opens
    assert hub.get("/p/sales/?admin=1", headers=ROOT, follow_redirects=False).status_code == 303
    r = hub.patch("/api/projects/sales/sharing", json={"general": "view"}, headers={**ROOT, "X-Exuvia-Admin": "sales"})
    assert r.status_code == 200
    assert [(r["actor"], r["action"], r["admin"]) for r in log(hub)[1:]] == [
        ("root", "admin_access.open", False), ("root", "share.update", True)]


def test_what_an_agent_does_over_mcp_is_recorded_as_its_persons(hub):
    token = hub.post("/api/me/tokens", json={"name": "laptop"}, headers=ALICE).json()["token"]
    r = hub.post("/mcp", headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"}, json={
        "jsonrpc": "2.0", "id": 1, "method": "tools/call",
        "params": {"name": "create_project", "arguments": {"name": "From an agent", "project": "agents"}}})
    assert r.status_code == 200, r.text
    row = log(hub)[-1]
    assert (row["action"], row["actor"], row["via"]) == ("project.create", "alice", "token"), r.text


def test_only_admins_read_it_and_an_export_is_recorded(hub):
    for path in ("/api/admin/audit", "/api/admin/audit/export"):
        assert hub.get(path, headers=ALICE).status_code == 403
    hub.post("/api/projects", json={"id": "sales", "name": "=1+1"}, headers=ALICE)
    r = hub.get("/api/admin/audit/export", headers=ROOT)
    assert r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(r.text)))
    assert [r["action"] for r in rows][-2:] == ["project.create", "audit.export"]
    lines = [json.loads(x) for x in hub.get("/api/admin/audit/export?format=jsonl", headers=ROOT).text.splitlines()]
    assert lines[0]["action"] == "audit.export" and lines[0]["detail"] == {"format": "jsonl"}
    assert lines[0]["time"].endswith("Z")
    cell = next(audit.as_csv(iter(()))), list(audit.as_csv(iter([{**lines[0], "actor": "=cmd()"}])))[1]
    assert ",'=cmd()," in cell[1]  # no spreadsheet runs a name as a formula


def test_search_and_paging(hub):
    store = hub.app.state.audit
    for i in range(7):
        store.add("share.add", actor="alice", via="headers", project=f"p{i}", detail={"email": f"a_{i}@example.com"}, now=1e9 + i // 2)
    store.add("user.update", actor="root", via="headers", target_name="100% Bob", now=1e9 + 9)
    page = hub.get("/api/admin/audit?limit=3", headers=ROOT).json()
    seen = [r["id"] for r in page["entries"]]
    while page["next"]:
        page = hub.get("/api/admin/audit", params={"limit": 3, "before": page["next"]}, headers=ROOT).json()
        seen += [r["id"] for r in page["entries"]]
    assert len(seen) == len(set(seen)) == 8  # entries of the same moment are neither lost nor repeated
    assert [r["project"] for r in log(hub, q="SHARE a_3@")] == ["p3"]
    assert [r["action"] for r in log(hub, q="0%")] == ["user.update"]  # a % is a %
    assert log(hub, q="a%3") == []
    assert len(log(hub, since=1e9 + 3)) == 2 and len(log(hub, until=1e9 + 1)) == 2


PG_URL = os.environ.get("EXUVIA_TEST_POSTGRES_URL", "")


@pytest.mark.parametrize("db", ["sqlite-shared"] + (["postgres"] if PG_URL else []))
def test_replicas_on_a_shared_database_write_and_read_one_log(tmp_path, monkeypatch, db):
    from exuvia.db import close_shared

    monkeypatch.setenv("EXUVIA_DB", PG_URL if db == "postgres" else f"sqlite:///{(tmp_path / 'shared.db').as_posix()}")
    monkeypatch.setenv("EXUVIA_DB_SCOPE", f"t{uuid.uuid4().hex[:8]}/")
    monkeypatch.setenv("EXUVIA_AUDIT_DAYS", "30")
    close_shared()
    try:
        one, two = (create_hub_app(tmp_path / name).state.audit for name in ("one", "two"))
        now = 2e9
        one.add("share.add", actor="old", via="headers", now=now - 31 * 86_400)
        two.add("user.update", actor="root", via="headers", target_name="100% Bob", admin=True, detail={"disabled": True}, now=now)
        for i in range(5):
            (one, two)[i % 2].add("share.add", actor="alice", via="headers", project=f"p{i}", detail={"email": f"a_{i}@x.io"}, now=now + 1)
        assert [r["id"] for r in one.each()] == [r["id"] for r in two.each()]
        assert len(one.page()) == 6  # the old one is gone
        first = one.page(limit=4)
        assert len({r["id"] for r in first + two.page(before=first[-1]["id"])}) == 6
        assert [r["project"] for r in two.page(q="SHARE a_3@")] == ["p3"]
        (bob,) = one.page(q="0% bob", outcome="ok", since=now, until=now + 1)
        assert bob["admin"] is True and bob["detail"] == {"disabled": True}
        assert one.page(outcome="denied") == []
    finally:
        close_shared()


def test_old_entries_go_and_a_bad_setting_stops_the_hub(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUDIT_DAYS", "30")
    app = create_hub_app(tmp_path / "hub")
    store = app.state.audit
    now = 2e9
    store.add("share.add", actor="a", via="headers", now=now - 31 * 86_400)
    store.add("share.add", actor="b", via="headers", now=now)
    assert [r["actor"] for r in store.page()] == ["b"]
    monkeypatch.setenv("EXUVIA_AUDIT_DAYS", "0")
    kept = create_hub_app(tmp_path / "kept").state.audit
    kept.add("share.add", actor="a", via="headers", now=1.0)
    kept.add("share.add", actor="b", via="headers", now=now)
    assert len(kept.page()) == 2
    for name, value in (("EXUVIA_AUDIT_DAYS", "-1"), ("EXUVIA_AUDIT_DAYS", "a year"), ("EXUVIA_AUDIT_STDOUT", "maybe")):
        with monkeypatch.context() as m:
            m.setenv(name, value)
            with pytest.raises(SystemExit, match=name):
                create_hub_app(tmp_path / "bad")


def test_the_log_stays_when_a_hub_export_is_imported(hub):
    hub.post("/api/projects", json={"id": "sales"}, headers=ALICE)
    blob = hub.get("/api/hub/export", headers=ROOT).content
    assert hub.post("/api/hub/import", content=blob, headers=ROOT).status_code == 200
    assert [r["action"] for r in log(hub)] == ["project.create", "hub.export", "hub.import"]


def test_a_log_that_cannot_be_written_does_not_fail_the_change(hub, capsys):
    hub.app.state.audit.db.query("drop table audit_log")
    assert hub.post("/api/projects", json={"id": "sales"}, headers=ALICE).status_code == 200
    assert "could not write the audit log (project.create)" in capsys.readouterr().err


def test_the_operator_and_a_hub_nobody_signs_in_to(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "token")
    monkeypatch.setenv("EXUVIA_API_TOKEN", "t0k")
    with TestClient(create_hub_app(tmp_path / "hub"), headers={"Authorization": "Bearer t0k"}) as client:
        client.post("/api/projects", json={"id": "sales"})
        [row] = client.get("/api/admin/audit").json()["entries"]
        assert (row["actor"], row["actor_id"], row["via"], row["project"]) == ("the operator", None, "operator", "sales")
