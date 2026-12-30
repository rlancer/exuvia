"""Filling in an editable table without editing its project (exuvia/table_grants.py): what a grant lets its person do, and all it doesn't."""

from __future__ import annotations

import json
import os
import re
import uuid

import pytest
from fastapi.testclient import TestClient

from exuvia import auth, delegation, mail, tables
from exuvia.db import PostgresDatabase, SQLiteDatabase
from exuvia.server import create_hub_app
from exuvia.table_grants import TableGrantStore
from tests.test_tables import JOINED, NOTES, THEMES, ok, until, write

PG_URL = os.environ.get("EXUVIA_TEST_POSTGRES_URL", "")


def as_(who):
    return {"X-Forwarded-User": who, "X-Forwarded-Email": f"{who}@example.com"}


ADA, BOB, CAT = as_("ada"), as_("bob"), as_("cat")  # the owner, whoever is given a table, somebody else
PLAIN = '''
    import exuvia

    @exuvia.node(key="id", editable={"id": "text", "note": "text"})
    def other():
        """Another table."""
'''


class Lab:
    def __init__(self, client, root):
        self.c, self.root = client, root

    def give(self, *names, who="bob", project="lab"):
        return self.c.post(f"/api/projects/{project}/table-editors", json={"email": f"{who}@example.com", "tables": list(names)}, headers=ADA)

    def save(self, theme="ai", who=BOB, name="notes", project="lab", headers=None, base=0, **values):
        body = {"request_id": uuid.uuid4().hex, "edits": [{"key": {"theme_id": theme}, "base": base, "set": values or {"note": "hi"}}]}
        return self.c.post(f"/p/{project}/api/tables/{name}/rows", json=body, headers=who if headers is None else headers)

    def page(self, who=BOB, name="notes", project="lab", **q):
        return self.c.get(f"/p/{project}/api/tables/{name}", params=q, headers=who)

    def api(self, method, path, who=BOB, **kw):
        return self.c.request(method, f"/p/lab/api{path}", headers=who, **kw)

    def grants(self):
        return ok(self.c.get("/api/projects/lab/table-editors", headers=ADA))


@pytest.fixture
def lab(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_LOCKED_PROJECTS", json.dumps({"locked": {"source": "git: acme/pipelines", "run_confirm": "Runs cost money."}}))
    monkeypatch.setattr(tables, "QUIET_S", 0.05)
    root = tmp_path / "hub"
    for pid in ("lab", "locked"):
        write(root / pid, "exuvia.json", '{"name": "Lab", "params": {"desk": {"type": "string", "default": "a"}}}')
        for rel, body in {"nodes/themes.py": THEMES, "nodes/notes.py": NOTES, "nodes/other.py": PLAIN, "nodes/joined.sql": JOINED}.items():
            write(root / pid, rel, body)
    with TestClient(create_hub_app(root)) as c:
        for who in (ADA, BOB, CAT):
            ok(c.get("/api/me", headers=who))
        for pid in ("lab", "locked"):
            c.app.state.hub.sharing.set_owner(pid, ok(c.get("/api/me", headers=ADA))["user"]["uid"])
            ok(c.patch(f"/api/projects/{pid}/sharing", json={"general": "private"}, headers=ADA))
            ok(c.post(f"/p/{pid}/api/nodes/themes/run", json={"wait": 60}, headers=ADA))
        yield Lab(c, root)


# -- what it lets them do ---------------------------------------------------------------

def test_a_table_given_can_be_filled_in_and_what_reads_it_follows(lab):
    assert lab.page().status_code == 403 and lab.save().status_code == 403
    got = ok(lab.give("notes"))
    assert [(e["user"]["name"], [t["name"] for t in e["tables"]]) for e in got["editors"]] == [("bob", ["notes"])]
    assert next(t for t in got["tables"] if t["name"] == "notes") == {"name": "notes", "source": "themes", "shows": ["exposure", "name"], "refused": None}

    page = ok(lab.page())
    assert [(r["key"]["theme_id"], r["source"]["name"], r["row"]) for r in page["rows"]] == [("ai", "AI", None), ("gold", "Gold", None), ("rates", "Rates", None)]
    assert page["read_by"] == [], "the names of other nodes are the project's"
    saved = ok(lab.save(exposure=1.5))
    assert saved["rows"][0]["row"]["updated_by"] == "bob"
    # Bob can't run anything, and the runs that follow from the edit start all the same.
    until(lambda: ok(lab.api("GET", "/nodes/joined/data", ADA)).get("rows", [[None] * 4])[0][3] == 1.5)
    assert ok(lab.api("GET", "/nodes/joined/runs", ADA))[0]["started_by"] == "bob"

    ok(lab.save("gold", ADA, note="from ada"))
    history = ok(lab.api("GET", "/tables/notes/changes"))["saves"]
    assert [s["saved_by"] for s in history] == ["ada", "bob"]
    ok(lab.api("POST", "/tables/notes/revert", json={"request_id": uuid.uuid4().hex, "revision": history[0]["revision"]}))
    assert ok(lab.api("POST", "/tables/notes/check", json={"rows": [{"theme_id": "ai", "note": "x"}]}))["rows"][0]["status"] == "changed"
    assert ok(lab.api("POST", "/tables/notes/publish"))["status"] == "applied"
    assert lab.save(note="late").status_code == 409, "somebody's change is not written over"
    assert lab.grants()["editors"][0]["last_used"]


def test_the_person_finds_it_on_their_home_page(lab):
    home = lambda who: ok(lab.c.get("/api/projects", headers=who))  # noqa: E731
    assert "tables" not in home(BOB)
    ok(lab.give("notes", "other"))
    assert home(BOB)["tables"] == [{"project": "lab", "project_name": "Lab", "table": t} for t in ("notes", "other")]
    assert home(BOB)["projects"] == [], "the project itself is not theirs to open"
    assert "tables" not in home(CAT) and "tables" not in home(ADA)
    seen = ok(lab.api("GET", "/access"))
    assert seen["role"] is None and seen["tables"] == ["notes", "other"]
    ok(lab.c.put("/api/projects/lab/sharing/people", json={"email": "bob@example.com", "role": "editor"}, headers=ADA))
    assert "tables" not in home(BOB), "an editor has the project"


def test_a_viewer_given_a_table_can_change_it_too(lab):
    ok(lab.c.put("/api/projects/lab/sharing/people", json={"email": "bob@example.com", "role": "viewer"}, headers=ADA))
    assert ok(lab.page())["read_by"] == ["joined"] and lab.save().status_code == 403
    ok(lab.give("notes"))
    ok(lab.save())
    assert ok(lab.page())["read_by"] == ["joined"]
    assert lab.save("x", name="other").status_code == 403


def board(lab, edits, name="board"):
    write(lab.root / "lab", f"views/{name}/view.json", json.dumps({"reads": ["joined"], "edits": edits}))
    write(lab.root / "lab", f"views/{name}/App.tsx", "export default () => null;")
    until(lambda: next((v for v in ok(lab.api("GET", "/project", ADA))["views"] if v["name"] == name and v["edits"] == edits), None))


def test_in_a_view(lab):
    """The same table, asked for by a view: only one its view.json names, and only by who may open the table."""
    board(lab, ["notes"])
    at = "/views/board/tables/notes"
    body = lambda rev=0, **v: {"request_id": uuid.uuid4().hex, "edits": [{"key": {"theme_id": "ai"}, "base": rev, "set": v}]}  # noqa: E731
    assert lab.api("GET", at).status_code == 403 and lab.api("POST", f"{at}/rows", json=body(note="x")).status_code == 403
    ok(lab.give("notes", "other"))
    page = ok(lab.api("GET", at))
    assert page["rows"][0]["source"]["name"] == "AI" and page["read_by"] == []
    first = ok(lab.api("POST", f"{at}/rows", json=body(note="in the app")))
    assert first["rows"][0]["row"]["updated_by"] == "bob"
    assert lab.api("POST", f"{at}/rows", json=body(note="late")).status_code == 409
    assert ok(lab.api("GET", f"{at}/changes"))["saves"][0]["saved_by"] == "bob"
    ok(lab.api("POST", f"{at}/revert", json={"request_id": uuid.uuid4().hex, "revision": first["revision"]}))
    assert ok(lab.api("POST", f"{at}/publish"))["status"] == "applied"
    for who in (ADA, BOB):  # theirs to change, but not in this view
        r = lab.api("GET", "/views/board/tables/other", who)
        assert r.status_code == 403 and "does not edit other" in r.text
    assert lab.api("GET", "/views/gone/tables/notes").status_code == 404
    assert lab.api("GET", at, CAT).status_code == 403
    token = {"Authorization": f"Bearer {ok(lab.c.post('/api/me/tokens', json={'name': 'agent'}, headers=ADA))['token']}"}
    r = lab.api("POST", f"{at}/rows", token, json=body(note="agent"))
    assert r.status_code == 403 and "only people can change the rows" in r.text


def test_someone_given_the_app_and_its_table(lab):
    """The app alone shows it; with the table they fill it in there, and still open nothing else."""
    board(lab, ["notes"])
    ok(lab.c.post("/api/projects/lab/apps/board/access/grants", json={"email": "bob@example.com", "reads": ["joined"]}, headers=ADA))
    at = "/views/board/tables/notes"
    assert lab.api("GET", at).status_code == 403
    ok(lab.give("notes"))
    seen = ok(lab.api("GET", "/access"))
    assert seen["role"] == "app_reader" and seen["tables"] == ["notes"]
    assert ok(lab.api("GET", "/project", params={"app": "board"}))["views"][0]["edits"] == ["notes"]
    ok(lab.api("POST", f"{at}/rows", json={"request_id": uuid.uuid4().hex, "edits": [{"key": {"theme_id": "ai"}, "base": 0, "set": {"note": "hi"}}]}))
    assert lab.api("GET", "/nodes/notes/data").status_code == 403


def test_a_view_edits_only_editable_tables(lab):
    board(lab, ["themes", "nope"], "wrong")
    v = next(v for v in ok(lab.api("GET", "/project", ADA))["views"] if v["name"] == "wrong")
    assert "not an editable table: themes, nope" in v["parse_error"]


def test_giving_adds_and_changing_leaves_some(lab):
    gid = ok(lab.give("notes"))["id"]
    again = ok(lab.give("other"))
    assert again["id"] == gid and [t["name"] for t in again["editors"][0]["tables"]] == ["notes", "other"]
    one = ok(lab.c.patch(f"/api/projects/lab/table-editors/{gid}", json={"tables": ["other"]}, headers=ADA))
    assert [t["name"] for t in one["editors"][0]["tables"]] == ["other"]
    assert lab.page().status_code == 403 and lab.page(name="other").status_code == 200
    # A Share dialog opened before that still lists both: taking the second back there doesn't give the first again.
    late = lab.c.patch(f"/api/projects/lab/table-editors/{gid}", json={"tables": ["notes"]}, headers=ADA)
    assert late.status_code == 409 and "don't have notes" in late.text
    assert lab.page().status_code == 403 and lab.page(name="other").status_code == 200


def test_who_is_told(lab, monkeypatch):
    sent = []
    monkeypatch.setattr(mail, "enabled", lambda: True)
    monkeypatch.setattr(mail, "send", lambda to, subject, body, what="": sent.append((to, subject, body)) or True)
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://hub.example.com")
    ok(lab.give("notes"))
    ok(lab.give("notes"))  # they have it: nothing new to say
    ok(lab.give("notes", "other"))
    assert [(to, subject) for to, subject, _ in sent] == [
        ("bob@example.com", "ada gave you notes to fill in"), ("bob@example.com", "ada gave you other to fill in")]
    assert "https://hub.example.com/p/lab/?table=notes" in sent[0][2]


# -- all it doesn't ----------------------------------------------------------------------

def test_nothing_else_of_the_project_opens(lab):
    """Every route of a project's API, asked by somebody who was given one of its tables."""
    ok(lab.give("notes"))
    routes = {(m, r.path) for r in lab.c.app.router.routes for m in (getattr(r, "methods", None) or ()) if r.path.startswith("/p/{project}/api/")}
    theirs = {("GET", "/p/{project}/api/tables/{name}"), ("GET", "/p/{project}/api/tables/{name}/changes"), ("GET", "/p/{project}/api/access"),
              *(("POST", f"/p/{{project}}/api/tables/{{name}}/{x}") for x in ("rows", "check", "revert", "publish")),
              # In a view that names the table in its `edits` (test_in_a_view).
              ("GET", "/p/{project}/api/views/{view}/tables/{name}"), ("GET", "/p/{project}/api/views/{view}/tables/{name}/changes"),
              *(("POST", f"/p/{{project}}/api/views/{{view}}/tables/{{name}}/{x}") for x in ("rows", "revert", "publish"))}
    assert theirs <= routes and len(routes) > 100
    opened = {}
    for m, path in sorted(routes - theirs):
        if m in ("HEAD", "OPTIONS"):
            continue
        url = re.sub(r"\{[^}]+\}", "notes", path.replace("{project}", "lab"))
        r = lab.c.request(m, url, headers=BOB, json={} if m != "GET" else None)
        if r.status_code != 403:
            opened[f"{m} {path}"] = r.status_code
    assert not opened
    for name in ("other", "themes", "joined", "nothing"):  # the same answer whether it is there or not
        for r in (lab.page(name=name), lab.save(name=name), lab.api("GET", f"/tables/{name}/changes")):
            assert r.status_code == 403 and "you don't have access to project lab" in r.text
    assert lab.c.post("/p/lab/mcp", json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"}, headers=BOB).status_code == 403


def test_another_project_and_other_people(lab):
    ok(lab.give("notes"))
    assert lab.page(project="locked").status_code == 403 and lab.save(project="locked").status_code == 403
    assert lab.page(CAT).status_code == 403 and lab.save(who=CAT).status_code == 403


def test_taken_back_it_is_gone_at_once(lab):
    gid = ok(lab.give("notes"))["id"]
    ok(lab.save(note="kept"))
    assert ok(lab.c.delete(f"/api/projects/lab/table-editors/{gid}", headers=ADA))["editors"] == []
    for r in (lab.page(), lab.save("gold"), lab.api("GET", "/tables/notes/changes"), lab.api("POST", "/tables/notes/publish")):
        assert r.status_code == 403
    assert "tables" not in ok(lab.api("GET", "/access"))
    assert ok(lab.page(ADA))["rows"][0]["row"]["values"]["note"] == "kept"
    assert lab.c.delete(f"/api/projects/lab/table-editors/{gid}", headers=ADA).status_code == 404
    assert ok(lab.give("notes"))["id"] != gid and ok(lab.page())


def test_only_the_person_themselves(lab):
    """Their agent's token, a share link, and a request that acts for them are not them."""
    ok(lab.give("notes"))
    token = {"Authorization": f"Bearer {ok(lab.c.post('/api/me/tokens', json={'name': 'agent'}, headers=BOB))['token']}"}
    link = {"X-Exuvia-Link": ok(lab.c.post("/api/projects/lab/sharing/links", json={}, headers=ADA))["token"]}
    publisher = lab.c.app.state.hub.publishers
    write(lab.root / "lab", "nodes/feed.py", "import exuvia\n\n@exuvia.node(push=True)\ndef feed():\n    ...\n")
    _, secret = publisher.create_token("lab", "etl", ["feed"])
    for headers in (token, {"Authorization": f"Bearer {secret}"}, {}):
        assert lab.page(headers).status_code in (401, 403) and lab.save(headers=headers).status_code in (401, 403)
    assert lab.save(headers=link).status_code == 403  # it opens the project to read, and no more
    uid = ok(lab.c.get("/api/me", headers=BOB))["user"]["uid"]
    grants = lab.c.app.state.hub.table_grants
    for method, has in {"headers": True, "oidc": True, "token": False, "link": False, "render": False, "publisher": False, "run": False}.items():
        ident = auth.Identity(user="bob", email=None, method=method, uid=uid)
        assert bool(grants.given("lab", ident)) is has and bool(grants.all_given(ident)) is has, method
    headers, revoke = lab.c.app.state.hub.render_passes.issue(project="lab", view="v", uid=uid)
    assert lab.page(headers).status_code == 403 and lab.save(headers=headers).status_code == 403
    revoke()


def test_a_disabled_person(lab):
    ok(lab.give("notes"))
    lab.c.app.state.hub.users.update(ok(lab.c.get("/api/me", headers=BOB))["user"]["uid"], disabled=True)
    assert lab.page().status_code == 403 and lab.save().status_code == 403


def test_only_the_owner_gives_one(lab):
    gid = ok(lab.give("notes"))["id"]
    ok(lab.c.put("/api/projects/lab/sharing/people", json={"email": "cat@example.com", "role": "editor"}, headers=ADA))
    for who in (BOB, CAT):
        for m, path, body in (("GET", "", None), ("POST", "", {"email": "cat@example.com", "tables": ["notes"]}),
                              ("PATCH", f"/{gid}", {"tables": ["notes", "other"]}), ("DELETE", f"/{gid}", None)):
            assert lab.c.request(m, f"/api/projects/lab/table-editors{path}", json=body, headers=who).status_code == 403
    for body, said in (({"email": "bob@example.com", "tables": ["themes"]}, "not an editable table"), ({"email": "bob@example.com", "tables": ["nope"]}, "no table named"),
                       ({"tables": ["notes"]}, "give user")):
        r = lab.c.post("/api/projects/lab/table-editors", json=body, headers=ADA)
        assert r.status_code == 400 and said in r.text
    assert lab.give("notes", who="nobody").status_code == 404
    assert lab.c.post("/api/projects/lab/table-editors", json={"email": "bob@example.com", "tables": []}, headers=ADA).status_code == 422
    assert lab.c.patch(f"/api/projects/locked/table-editors/{gid}", json={"tables": ["notes"]}, headers=ADA).status_code == 404


def test_a_project_whose_code_is_locked_takes_rows_and_nothing_more(lab):
    ok(lab.give("notes", project="locked"))
    ok(lab.save(project="locked"))
    seen = ok(lab.c.get("/p/locked/api/access", headers=BOB))
    assert seen["run_confirm"] == "Runs cost money." and seen["locked"] is None, "where its code comes from is not theirs to know"
    assert lab.c.put("/p/locked/api/nodes/notes", json={"source": "x"}, headers=BOB).status_code == 403
    assert lab.c.post("/p/locked/api/nodes/themes/run", json={}, headers=BOB).status_code == 403




@pytest.mark.parametrize("node", ["notes", "themes"])
def test_a_table_whose_rows_depend_on_the_reader(lab, node):
    """Its own rows, or those shown beside them: not given, and no longer open when the policy comes after."""
    ok(lab.give("notes"))
    lab.c.app.state.hub.app_access.set_policy("lab", "app", {"roles": {"reader": {"outputs": {node: {"mode": "row_filter"}}}}})
    for r in (lab.page(), lab.save(), lab.api("GET", "/tables/notes/changes"), lab.api("POST", "/tables/notes/publish"), lab.api("POST", "/tables/notes/check", json={"rows": []})):
        assert r.status_code == 403 and "data policy" in r.text
    r = lab.give("notes")
    assert r.status_code == 400 and "data policy" in r.text
    assert "data policy" in next(t for t in lab.grants()["tables"] if t["name"] == "notes")["refused"]
    ok(lab.save(who=ADA))  # an editor of the project still can


def test_a_table_that_decides_what_a_policy_shows(lab):
    """Its rows say who reads what: whoever fills it in could let themselves in."""
    write(lab.root / "lab", "nodes/who.sql", "select id as uid, note as role from other")
    lab.c.app.state.hub.app_access.set_policy("lab", "app", {"role_source": {"node": "who"}, "roles": {}})
    r = lab.give("other")
    assert r.status_code == 400 and "decides what an app's data policy" in r.text
    assert lab.give("notes").status_code == 201


def test_other_rows_beside_it_wait_for_the_owner(lab):
    ok(lab.give("notes"))
    write(lab.root / "lab", "nodes/salaries.py", THEMES.replace("def themes", "def salaries").replace("name", "secret"))
    write(lab.root / "lab", "nodes/notes.py", NOTES.replace('rows_from="themes"', 'rows_from="salaries"'))
    ok(lab.api("POST", "/nodes/salaries/run", ADA, json={"wait": 60}))
    assert "secret" in ok(lab.page(ADA))["rows"][0]["source"]
    ok(lab.save(note="mine"))
    page = ok(lab.page())
    assert page["source"] is None and "salaries" not in json.dumps(page) and "owner" in page["notice"]
    assert [r["key"]["theme_id"] for r in page["rows"]] == ["ai"]
    assert lab.grants()["editors"][0]["tables"] == [{"name": "notes", "problem": "source"}]
    ok(lab.give("notes"))  # given again, with the rows it has now
    page = ok(lab.page())
    assert page["notice"] is None and "secret" in page["rows"][0]["source"]


def test_errors_say_nothing_of_the_code_or_the_server(lab, monkeypatch):
    ok(lab.give("notes"))

    async def broken(*a, **kw):
        raise OSError("s3://private-bucket/key: denied")

    ws = lab.c.app.state.hub._ctxs["lab"].ws
    push, ws.push = ws.push, broken
    monkeypatch.setattr(tables, "_settled", lambda *a: {"revision": 1, "published": 0, "published_at": None, "status": "failed", "error": "s3://private-bucket/key: denied", "refused": False})
    assert "private-bucket" in ok(lab.page(ADA))["state"]["error"]
    for got in (ok(lab.page())["state"], ok(lab.api("POST", "/tables/notes/publish"))):
        assert got["status"] == "failed" and "private-bucket" not in got["error"] and "kept" in got["error"]
    monkeypatch.undo()
    ws.push = push


def test_a_broken_declaration_is_not_quoted(lab):
    ok(lab.give("notes"))
    write(lab.root / "lab", "nodes/notes.py", NOTES.replace('"note": "text"', '"note": "s3cret"'))
    assert "s3cret" in lab.page(ADA).text
    for r in (lab.page(), lab.save(), lab.api("GET", "/tables/notes/changes")):
        assert r.status_code == 400 and "s3cret" not in r.text and "its code has an error" in r.text
    (lab.root / "lab" / "nodes" / "notes.py").unlink()
    assert lab.page().status_code == 404
    assert lab.grants()["editors"][0]["tables"] == [{"name": "notes", "problem": "gone"}]


def test_only_the_parameters_the_owner_approved(lab):
    """A run parameter would show the source as it was made for somebody else."""
    write(lab.root / "lab", "nodes/themes.py", '''
        import exuvia
        import pandas as pd

        @exuvia.node(params=["desk"])
        def themes():
            return pd.DataFrame({"theme_id": ["ai"], "name": [f"desk {exuvia.param('desk')}"], "exposure": [1.0]})
    ''')
    for desk in ("a", "b"):
        ok(lab.api("POST", "/nodes/themes/run", ADA, json={"wait": 60, "params": {"desk": desk}}))
    ok(lab.give("notes"))
    asked = {"params": json.dumps({"desk": "b"})}
    assert ok(lab.page(ADA, **asked))["rows"][0]["source"]["name"] == "desk b"
    assert ok(lab.page(**asked))["rows"][0]["source"]["name"] == "desk a"


# -- around it ------------------------------------------------------------------------------

def test_it_is_in_the_audit_log(lab):
    gid = ok(lab.give("notes"))["id"]
    lab.c.post("/api/projects/lab/table-editors", json={"email": "bob@example.com", "tables": ["other"]}, headers=BOB)
    ok(lab.c.delete(f"/api/projects/lab/table-editors/{gid}", headers=ADA))
    entries = [e for e in lab.c.app.state.audit.page() if e["action"].startswith("table_editor.")][::-1]
    assert [(e["action"], e["actor"], e["outcome"]) for e in entries] == [
        ("table_editor.add", "ada", "ok"), ("table_editor.add", "bob", "denied"), ("table_editor.remove", "ada", "ok")]
    assert entries[0]["target"] == gid and entries[0]["detail"] == {"email": "bob@example.com", "tables": ["notes"]}


def test_private_results_are_not_shown_past_their_person(lab, monkeypatch):
    """EXUVIA_DELEGATED_OUTPUT_POLICY=private counts whoever was given a table among those who can see saved outputs."""
    monkeypatch.setenv("EXUVIA_DELEGATED_OUTPUT_POLICY", "private")
    hub, ada = lab.c.app.state.hub, ok(lab.c.get("/api/me", headers=ADA))["user"]["uid"]
    assert not delegation.hub_visibility(hub, "lab", ada)["shared"]
    gid = ok(lab.give("notes"))["id"]
    seen = delegation.hub_visibility(hub, "lab", ada)
    assert seen["shared"] and "bob" in seen["summary"] and "take back the tables" in seen["policy_error"]
    ok(lab.c.delete(f"/api/projects/lab/table-editors/{gid}", headers=ADA))
    monkeypatch.setattr(hub, "restricted_summary", lambda pid: {"has_data": True, "owners": [ada], "in_flight": 0, "runs": 1, "state_nodes": [], "posts": 0})
    r = lab.give("notes")
    assert r.status_code == 409 and "Cannot broaden access" in r.text


def test_columns_taken_out_are_not_shown(lab):
    """Their values are kept for the project, not for somebody given the table since."""
    ok(lab.save(who=ADA, note="s3cret", status="reviewed"))
    write(lab.root / "lab", "nodes/notes.py", NOTES.replace('"note": "text",', ""))
    ok(lab.give("notes"))
    ada, bob = (lab.api("GET", "/tables/notes/changes", who) for who in (ADA, BOB))
    assert "s3cret" in ada.text and "s3cret" not in bob.text
    assert ok(bob)["saves"][0]["rows"][0]["after"] == {"theme_id": "ai", "status": "reviewed"}
    late, saved = lab.save(status="pending"), lab.save(status="pending", base=1)
    assert late.status_code == 409 and saved.status_code == 200
    for r in (lab.page(), late, saved):
        assert "s3cret" not in r.text
    assert ok(lab.page(find="s3cret"))["total"] == 0, "nor can they be found by guessing"
    write(lab.root / "lab", "nodes/notes.py", NOTES)
    assert ok(lab.page(ADA))["rows"][0]["row"]["values"]["note"] == "s3cret", "and none is lost"


def test_the_source_is_checked_as_it_is_read(lab, monkeypatch):
    """The code can change between letting a request in and reading the rows."""
    ok(lab.give("notes"))
    write(lab.root / "lab", "nodes/salaries.py", THEMES.replace("def themes", "def salaries").replace("name", "secret"))
    ok(lab.api("POST", "/nodes/salaries/run", ADA, json={"wait": 60}))
    page = tables.page

    def changed_first(*a, **kw):
        write(lab.root / "lab", "nodes/notes.py", NOTES.replace('rows_from="themes"', 'rows_from="salaries"'))
        return page(*a, **kw)

    monkeypatch.setattr(tables, "page", changed_first)
    got = ok(lab.page())
    assert got["source"] is None and "salaries" not in json.dumps(got) and got["notice"]


def test_a_deleted_project_leaves_none(lab):
    ok(lab.give("notes"))
    ok(lab.c.delete("/api/projects/lab", headers=ADA))
    assert lab.c.app.state.hub.table_grants.list_for_project("lab") == []


@pytest.mark.parametrize("backend", ["sqlite", *(["postgres"] if PG_URL else [])])
def test_the_store_and_its_archive(tmp_path, backend):
    db = SQLiteDatabase(tmp_path / "a.db") if backend == "sqlite" else PostgresDatabase(PG_URL)
    scope = f"t{uuid.uuid4().hex[:8]}/"
    s = TableGrantStore(db, scope=scope)
    row, new = s.give("p", "u1", {"b": "src", "a": None}, created_by="ada")
    assert new == ["a", "b"] and row["tables"] == {"a": None, "b": "src"}
    assert s.give("p", "u1", {"b": "src2"})[1] == [] and s.get("p", row["id"])["tables"]["b"] == "src2"
    assert s.keep("p", row["id"], ["a"])["tables"] == {"a": None}
    with pytest.raises(ValueError):
        s.keep("p", row["id"], ["a", "b"])
    s.dump_to(tmp_path / "hub.db")
    other = TableGrantStore(SQLiteDatabase(tmp_path / "b.db"), scope="x/")
    other.replace_from(tmp_path / "hub.db")
    assert [g["tables"] for g in other.list_for_project("p")] == [{"a": None}]
    assert s.revoke("p", row["id"]) and not s.revoke("p", row["id"]) and s.keep("p", row["id"], ["a"]) is None
    with pytest.raises(ValueError):
        s.give("p", "u1", {f"t{i}": None for i in range(201)})
    s.forget_project("p")
    other.db.close()
    db.close()
