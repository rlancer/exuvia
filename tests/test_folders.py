"""Folders of files (exuvia/folders.py): uploading, versions, one copy of the same bytes, spreadsheets as tables, reading only what is new."""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import textwrap
import time
from pathlib import Path

import openpyxl
import pandas as pd
import pytest
from fastapi.testclient import TestClient

from exuvia import filetext, folders
from exuvia.artifacts import artifact_store
from exuvia.project import Project
from exuvia.server import create_app
from test_remote_executor import TOKEN, executor_url  # noqa: F401 - a fixture
from test_s3_direct_read import live_s3  # noqa: F401 - a fixture
from test_source_files import _make_docx, _make_eml, _make_pdf, _make_pptx

THIRTY = _make_pdf(["Payment is due thirty days from the date of the invoice.", "Signed by both of the parties named above."])
SIXTY = _make_pdf(["Payment is due sixty days from the date of the invoice.", "Signed by both of the parties named above."])
SCAN = _make_pdf(["", ""])


def write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


def xlsx(**sheets) -> bytes:
    book = openpyxl.Workbook()
    book.remove(book.active)
    for name, rows in sheets.items():
        ws = book.create_sheet(name)
        for r in rows:
            ws.append(r)
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def ok(r):
    assert r.status_code < 300, (r.status_code, r.text)
    return r.json()


class Hand:
    """A person at the workbench, by its API."""

    def __init__(self, client: TestClient, root: Path):
        self.c, self.root = client, root

    def make(self, name="contracts", description=""):
        return ok(self.c.post("/api/folders", json={"name": name, "description": description}))

    def stage(self, filename, raw, folder="contracts"):
        return ok(self.c.post(f"/api/folders/{folder}/files", params={"filename": filename}, content=raw))

    def change(self, folder="contracts", **body):
        return ok(self.c.post(f"/api/folders/{folder}/change", json=body))

    def add(self, *files, folder="contracts", cascade=False, **each):
        return self.change(folder, add=[{"id": self.stage(n, b, folder)["id"], **each} for n, b in files], cascade=cascade)

    def folder(self, name="contracts"):
        return ok(self.c.get(f"/api/folders/{name}"))

    def names(self, name="contracts"):
        return [f["name"] for f in self.folder(name)["files"]]

    def stored(self):
        d = self.root / folders.FILES_DIR
        return sorted(p.name for p in d.iterdir()) if d.is_dir() else []

    def run(self, node, **body):
        return ok(self.c.post(f"/api/nodes/{node}/run", json={"wait": 60, **body}))

    def sql(self, sql):
        return ok(self.c.post("/api/query", json={"sql": sql}))["rows"]


@pytest.fixture
def hand(tmp_path):
    write(tmp_path, "exuvia.json", '{"name": "t"}')
    (tmp_path / "nodes").mkdir()
    with TestClient(create_app(tmp_path)) as c:
        yield Hand(c, tmp_path)


# -- the node -------------------------------------------------------------------

def test_a_folder_is_a_push_node_and_takes_nothing_else(tmp_path):
    write(tmp_path, "nodes/a.py", "import exuvia\n@exuvia.node(files=True)\ndef a():\n    '''Things'''\n")
    write(tmp_path, "nodes/b.py", "import exuvia\n@exuvia.node(files=True, partition_by='name')\ndef b(): ...\n")
    write(tmp_path, "nodes/c.py", "import exuvia\n@exuvia.node(files=True)\ndef c(a): ...\n")
    nodes = Project(tmp_path).load().nodes
    assert nodes["a"].files and nodes["a"].push and nodes["a"].parse_error is None
    assert "partition_by" in nodes["b"].parse_error
    assert "no upstream nodes" in nodes["c"].parse_error


@pytest.mark.parametrize("said", ['He said "no"', 'ends with a "quote"', 'three """ of them', "a back\\slash", "ends in one\\"])
def test_a_folder_keeps_whatever_it_is_described_as(hand, said):
    got = hand.make(description=said)
    assert got["description"] == said.replace('"""', "'''")


def test_a_folder_needs_a_name_nothing_has(hand):
    hand.make()
    assert hand.c.post("/api/folders", json={"name": "contracts"}).status_code == 409
    assert hand.c.post("/api/folders", json={"name": "My files"}).status_code == 400
    assert hand.c.get("/api/folders/nothing").status_code == 404
    write(hand.root, "nodes/plain.py", "import exuvia\n@exuvia.node()\ndef plain(): return 1\n")
    assert hand.c.get("/api/folders/plain").status_code == 400


def test_nothing_else_writes_a_folders_table(hand):
    hand.make()
    r = hand.c.post("/api/nodes/contracts/push", content=b"[]", headers={"content-type": "application/json"})
    assert r.status_code == 400 and "folder of files" in r.json()["detail"]
    r = hand.c.post("/api/push-batches", json={"nodes": ["contracts"]})
    assert r.status_code == 400 and "folder of files" in r.json()["detail"]


# -- adding ---------------------------------------------------------------------

def test_files_become_rows_with_what_is_known_of_them(hand):
    hand.make()
    done = hand.add(("terms.pdf", THIRTY), ("scan.pdf", SCAN), ("notes.txt", b"hello"))
    assert [f["status"] for f in done["files"]] == ["new"] * 3 and done["run"]["rows"] == 3
    rows = hand.sql("select name, type, version, pages, has_text, sha256 from contracts order by name")
    assert rows == [
        ["notes.txt", "txt", 1, None, None, hashlib.sha256(b"hello").hexdigest()],
        ["scan.pdf", "pdf", 1, 2, False, hashlib.sha256(SCAN).hexdigest()],
        ["terms.pdf", "pdf", 1, 2, True, hashlib.sha256(THIRTY).hexdigest()],
    ]


def test_checking_says_what_adding_would_do(hand):
    hand.make()
    hand.add(("terms.pdf", THIRTY))
    sha = hashlib.sha256(THIRTY).hexdigest()
    asked = [
        {"name": "terms.pdf", "size": len(THIRTY), "sha256": sha},
        {"name": "other name.pdf", "size": len(THIRTY), "sha256": sha},
        {"name": "terms.pdf", "size": len(SIXTY), "sha256": hashlib.sha256(SIXTY).hexdigest()},
        {"name": "new.pdf", "size": 3, "sha256": "0" * 64},
        {"name": "terms.pdf", "size": len(THIRTY)},  # a browser without a way to hash (plain http)
        {"name": "terms.pdf", "size": 1},
    ]
    got = ok(hand.c.post("/api/folders/contracts/check", json={"files": asked}))["files"]
    assert [g["status"] for g in got] == ["same", "same", "changed", "new", "unknown", "changed"]
    assert got[1]["as"] == "terms.pdf" and got[2]["version"] == 2


def test_the_same_name_is_the_next_version_or_a_file_beside_it(hand):
    hand.make()
    first = hand.add(("terms.pdf", THIRTY))["files"][0]
    second = hand.add(("terms.pdf", SIXTY))["files"][0]
    assert (second["status"], second["version"]) == ("changed", 2)
    only = hand.folder()["files"]
    assert [v["version"] for v in only[0]["versions"]] == [2, 1]
    assert hand.c.get(f"/api/source-files/{first['file_id']}/download").content == THIRTY  # the earlier one still opens
    both = hand.add(("terms.pdf", SCAN), keep_both=True)["files"][0]
    assert both["name"] == "terms (2).pdf" and hand.names() == ["terms (2).pdf", "terms.pdf"]


def test_two_files_of_one_name_in_one_change_are_both_kept(hand):
    """Two folders dropped at once can each hold a README: neither is lost."""
    hand.make()
    done = hand.add(("README.md", b"north"), ("README.md", b"south"))["files"]
    assert [(f["name"], f["status"]) for f in done] == [("README.md", "new"), ("README (2).md", "new")]
    # One of them is a new version of the file that is there, the other one beside it.
    done = hand.add(("README.md", b"east"), ("README.md", b"west"))["files"]
    assert [(f["name"], f["status"], f["version"]) for f in done] == [("README.md", "changed", 2), ("README (3).md", "new", 1)]
    got = {f["name"]: hand.c.get(f"/api/source-files/{f['file_id']}/download").content for f in hand.folder()["files"]}
    assert got == {"README.md": b"east", "README (2).md": b"south", "README (3).md": b"west"}


def test_the_workbench_is_told_how_big_a_file_may_be(hand, monkeypatch):
    monkeypatch.setenv("EXUVIA_FILE_MAX_MB", "120")
    assert ok(hand.c.get("/api/config"))["file_max_bytes"] == 120 * 1024 * 1024


def test_contents_the_folder_has_are_passed_over_even_twice_in_one_go(hand):
    hand.make()
    done = hand.add(("a.pdf", THIRTY), ("b.pdf", THIRTY))
    assert [f["status"] for f in done["files"]] == ["new", "same"] and hand.names() == ["a.pdf"]
    runs = len(ok(hand.c.get("/api/nodes/contracts/runs")))
    again = hand.add(("renamed.pdf", THIRTY))
    assert again["run"] is None and again["files"][0]["as"] == "a.pdf"
    assert len(ok(hand.c.get("/api/nodes/contracts/runs"))) == runs


def test_the_same_bytes_are_kept_once_in_a_project(hand):
    hand.make()
    hand.make("archive")
    hand.add(("a.pdf", THIRTY))
    hand.add(("b.pdf", THIRTY), folder="archive")
    assert hand.stored() == [hashlib.sha256(THIRTY).hexdigest() + ".pdf"]


def test_an_upload_given_up_leaves_nothing(hand):
    hand.make()
    a = hand.stage("a.pdf", THIRTY)
    b = hand.stage("b.pdf", THIRTY)
    ok(hand.c.post("/api/folders/contracts/discard", json={"ids": [a["id"]]}))
    assert len(hand.stored()) == 1  # b still needs it
    ok(hand.c.post("/api/folders/contracts/discard", json={"ids": [b["id"]]}))
    assert hand.stored() == [] and hand.names() == []
    r = hand.c.post("/api/folders/contracts/change", json={"add": [{"id": a["id"]}]})
    assert r.status_code == 400 and "choose it again" in r.json()["detail"]


def test_a_folder_nothing_was_added_to_can_be_taken_back_and_no_other(hand):
    hand.make("stopped")
    ok(hand.c.delete("/api/folders/stopped"))
    assert hand.c.get("/api/folders/stopped").status_code == 404
    hand.make("stopped")  # its name is free again

    waiting = hand.stage("a.pdf", THIRTY, "stopped")
    assert hand.c.delete("/api/folders/stopped").status_code == 400  # someone is adding to it
    ok(hand.c.post("/api/folders/stopped/discard", json={"ids": [waiting["id"]]}))
    write(hand.root, "nodes/reader.py", """
        import exuvia

        @exuvia.node
        def reader(stopped):
            return stopped
    """)
    r = hand.c.delete("/api/folders/stopped")
    assert r.status_code == 400 and "reader" in r.text

    hand.make("kept")
    hand.add(("a.pdf", THIRTY), folder="kept")
    hand.change("kept", remove=["a.pdf"])
    assert hand.c.delete("/api/folders/kept").status_code == 400  # its earlier run has the file


def test_discard_never_takes_a_file_that_was_added(hand):
    hand.make()
    fid = hand.add(("a.pdf", THIRTY))["files"][0]["file_id"]
    ok(hand.c.post("/api/folders/contracts/discard", json={"ids": [fid]}))
    assert hand.c.get(f"/api/source-files/{fid}/download").content == THIRTY


def test_an_upload_left_waiting_a_day_is_dropped_by_the_next(hand):
    hand.make()
    hand.stage("a.pdf", THIRTY)
    ws = hand.c.app.state.ws
    folders.drop_old(ws, "contracts", time.time() + folders.STAGED_TTL_S - 60)
    assert len(hand.stored()) == 1
    folders.drop_old(ws, "contracts", time.time() + folders.STAGED_TTL_S + 60)
    assert hand.stored() == []


def test_a_file_too_big_is_refused(hand, monkeypatch):
    hand.make()
    monkeypatch.setattr("exuvia.routes_folders.upload_max_bytes", lambda: 10)
    r = hand.c.post("/api/folders/contracts/files", params={"filename": "a.bin"}, content=b"x" * 11)
    assert r.status_code == 413 and "a.bin" in r.json()["detail"]
    assert not list((hand.root / ".exuvia").glob("upload-*"))


def test_a_folder_in_a_name_is_left_out_of_it(hand):
    hand.make()
    hand.add(("../../nodes/evil.py", b"x"), (".hidden", b"z"))
    assert hand.names() == ["evil.py", "hidden"]
    assert not (hand.root / "nodes/evil.py").exists()


def test_push_file_adds_to_a_folder(hand):
    hand.make()
    r = ok(hand.c.post("/api/nodes/contracts/files", params={"filename": "a.pdf"}, content=THIRTY))
    assert r["file"]["filename"] == "a.pdf" and hand.names() == ["a.pdf"]
    again = ok(hand.c.post("/api/nodes/contracts/files", params={"filename": "b.pdf"}, content=THIRTY))
    assert again["run"] is None and again["file"]["id"] == r["file"]["id"]


# -- taking out, and deleting for good ------------------------------------------

def test_a_file_taken_out_is_still_in_the_earlier_runs(hand):
    hand.make()
    done = hand.add(("a.pdf", THIRTY), ("b.pdf", SCAN))
    fid = done["files"][0]["file_id"]
    hand.change(remove=["a.pdf"])
    got = hand.folder()
    assert [f["name"] for f in got["files"]] == ["b.pdf"] and [f["name"] for f in got["removed"]] == ["a.pdf"]
    assert hand.c.get(f"/api/source-files/{fid}/download").content == THIRTY
    assert hand.add(("a.pdf", SIXTY))["files"][0]["version"] == 2  # it goes on counting
    assert hand.c.post("/api/folders/contracts/change", json={"remove": ["zzz"]}).status_code == 404


def test_deleting_for_good_deletes_every_version_and_says_who_has_it_still(hand):
    hand.make()
    hand.make("archive")
    write(hand.root, "nodes/reads.py", "import exuvia\n@exuvia.node()\ndef reads(contracts): return contracts\n")
    ids = [hand.add(("pay.pdf", b))["files"][0]["file_id"] for b in (THIRTY, SIXTY)]
    hand.add(("mine.pdf", SIXTY), folder="archive")
    got = ok(hand.c.post("/api/folders/contracts/erase", json={"name": "pay.pdf"}))
    assert got["versions"] == 2 and got["also_in"] == [{"folder": "archive", "name": "mine.pdf"}] and got["read_by"] == ["reads"]
    assert hand.names() == [] and hand.folder()["removed"] == []
    assert hand.stored() == [hashlib.sha256(SIXTY).hexdigest() + ".pdf"]
    for fid in ids:
        r = hand.c.get(f"/api/source-files/{fid}/download")
        assert r.status_code == 410 and "deleted for good" in r.json()["detail"]
    assert hand.c.post("/api/folders/contracts/erase", json={"name": "pay.pdf"}).status_code == 404
    ok(hand.c.post("/api/folders/archive/erase", json={"name": "mine.pdf"}))
    assert hand.stored() == []


def test_a_file_already_taken_out_can_be_deleted_for_good(hand):
    hand.make()
    hand.add(("a.pdf", THIRTY))
    hand.change(remove=["a.pdf"])
    ok(hand.c.post("/api/folders/contracts/erase", json={"name": "a.pdf"}))
    assert hand.stored() == [] and hand.folder()["removed"] == []


def test_retention_lets_go_of_a_file_with_the_last_run_that_lists_it(hand):
    hand.make()
    old = hand.add(("a.pdf", THIRTY))["files"][0]["file_id"]
    kept = hand.add(("b.pdf", SCAN))["files"][0]["file_id"]
    hand.add(("a.pdf", SIXTY))
    waiting = hand.stage("c.pdf", THIRTY)  # the same bytes as what is about to expire
    policy = {"default": {"keep_versions": 1}}
    ok(hand.c.post("/api/storage/retention/apply", json={"policy": policy}))
    assert hand.c.get(f"/api/source-files/{old}/download").status_code == 410
    assert hand.c.get(f"/api/source-files/{kept}/download").content == SCAN
    assert hand.change(add=[{"id": waiting["id"]}])["files"][0]["status"] == "new"
    assert hand.names() == ["a.pdf", "b.pdf", "c.pdf"]
    assert hand.c.get(f"/api/source-files/{waiting['id']}/download").content == THIRTY


# -- what reads a folder --------------------------------------------------------

def test_a_sheet_is_made_a_table_and_follows_the_file(hand):
    hand.make("uploads", "What finance sends")
    hand.add(("rates.xlsx", xlsx(Notes=[["hi"]], Rates=[["Day", "Rate"], [dt.date(2027, 1, 2), 1.5]])), folder="uploads")
    seen = ok(hand.c.get("/api/folders/uploads/table", params={"file": "rates.xlsx", "sheet": "Rates"}))
    assert seen["sheets"] == ["Notes", "Rates"] and seen["rows"] == [["2027-01-02", 1.5]]
    assert seen["columns"] == [{"name": "Day", "type": "date"}, {"name": "Rate", "type": "number"}]
    ok(hand.c.post("/api/folders/uploads/table", json={"file": "rates.xlsx", "sheet": "Rates", "name": "rates"}))
    assert hand.run("rates")["ok"] and hand.sql('select sum("Rate") from rates') == [[1.5]]
    hand.add(("rates.xlsx", xlsx(Rates=[["Day", "Rate"], [dt.date(2027, 1, 2), 1.5], [dt.date(2027, 1, 3), 2]])), folder="uploads")
    assert hand.run("rates")["ok"] and hand.sql('select sum("Rate") from rates') == [[3.5]]
    assert hand.c.post("/api/folders/uploads/table", json={"file": "rates.xlsx", "name": "rates"}).status_code == 409
    assert hand.c.post("/api/folders/uploads/table", json={"file": "none.xlsx", "name": "x"}).status_code == 404
    assert hand.c.get("/api/folders/uploads/table", params={"file": "rates.xlsx", "sheet": "Gone"}).status_code == 400


CLAUSES = """
    import exuvia
    import pandas as pd

    @exuvia.node(partition_by="name")
    def clauses(contracts):
        rows = []
        for f in exuvia.changed_files(contracts):
            print("reading", f.name, f.version)
            for p in exuvia.read_pages(f):
                if p["text"]:
                    rows.append({"name": f.name, "page": p["page"], "text": p["text"]})
        return pd.DataFrame(rows) if rows else None
"""


def _read(hand, node="clauses", **body):
    run = hand.run(node, **body)
    assert run["ok"], run
    log = ok(hand.c.get(f"/api/runs/{run['run_id']}"))["log"]
    return [line.removeprefix("reading ") for line in log.splitlines() if line.startswith("reading ")]


def test_only_new_and_changed_files_are_read_again(hand):
    hand.make()
    hand.add(("a.pdf", THIRTY), ("b.pdf", SIXTY), ("c.docx", _make_docx()))
    write(hand.root, "nodes/clauses.py", CLAUSES)
    assert _read(hand) == ["a.pdf 1", "b.pdf 1", "c.docx 1"]
    hand.add(("d.pptx", _make_pptx()))
    assert _read(hand) == ["d.pptx 1"]
    names = "select distinct name from clauses order by 1"
    assert hand.sql(names) == [["a.pdf"], ["b.pdf"], ["c.docx"], ["d.pptx"]]
    # A changed file that now has no text, and one that is gone, take their old rows with them.
    hand.add(("a.pdf", SCAN))
    hand.change(remove=["b.pdf"], cascade=False)
    assert _read(hand) == ["a.pdf 2"]
    assert hand.sql(names) == [["c.docx"], ["d.pptx"]]
    # A description is not code; code is.
    write(hand.root, "nodes/clauses.py", CLAUSES.replace("def clauses(contracts):", 'def clauses(contracts):\n        """Clauses."""'))
    assert _read(hand, force=True) == []
    write(hand.root, "nodes/clauses.py", CLAUSES.replace('"text": p["text"]', '"text": p["text"].upper()'))
    assert _read(hand) == ["a.pdf 2", "c.docx 1", "d.pptx 1"]
    assert all(t == t.upper() for (t,) in hand.sql("select text from clauses"))
    assert len(_read(hand, full_refresh=True)) == 3


def test_a_run_that_fails_reads_its_files_again(hand):
    hand.make()
    hand.add(("a.pdf", THIRTY))
    write(hand.root, "nodes/clauses.py", textwrap.dedent(CLAUSES).replace("    return", "    raise ValueError('no')\n    return"))
    assert not hand.run("clauses")["ok"]
    write(hand.root, "nodes/clauses.py", CLAUSES)
    assert _read(hand) == ["a.pdf 1"]


def test_changed_files_needs_a_partitioned_node(hand):
    hand.make()
    hand.add(("a.pdf", THIRTY))
    write(hand.root, "nodes/clauses.py", CLAUSES.replace('(partition_by="name")', "()"))
    run = hand.run("clauses")
    assert not run["ok"] and "partition_by" in ok(hand.c.get(f"/api/runs/{run['run_id']}"))["error"]


def test_the_text_of_a_folder_can_be_searched(hand):
    hand.make()
    hand.add(("a.pdf", THIRTY), ("b.pdf", SCAN))
    ok(hand.c.post("/api/folders/contracts/text", json={"name": "contracts_text"}))
    assert hand.run("contracts_text")["ok"]
    hits = ok(hand.c.post("/api/nodes/contracts_text/search", json={"q": "invoice"}))["hits"]
    assert len(hits) == 1 and "a.pdf" in str(hits[0])
    assert hand.folder()["read_by"] == ["contracts_text"]


# -- a bucket, and an executor elsewhere ----------------------------------------

LOOK = """
    import exuvia

    @exuvia.node()
    def look(contracts):
        f = next(r for r in contracts.itertuples() if r.name == "a.pdf")
        return {"bytes": len(exuvia.read_file(f.file_id)), "again": len(exuvia.read_file(f.file_id))}
"""


def test_only_the_file_a_node_opens_comes_from_the_bucket(live_s3, hand):  # noqa: F811
    hand.make()
    hand.add(("a.pdf", THIRTY), ("b.pdf", SIXTY))
    keys = [k for k in live_s3.objects if "/.files/" in k]
    assert len(keys) == 2
    for name in hand.stored():
        (hand.root / folders.FILES_DIR / name).unlink()  # as the cache sweep does
    write(hand.root, "nodes/look.py", LOOK)
    assert hand.run("look")["ok"]
    assert hand.stored() == [hashlib.sha256(THIRTY).hexdigest() + ".pdf"]
    ok(hand.c.post("/api/folders/contracts/erase", json={"name": "a.pdf"}))
    assert [k for k in live_s3.objects if "/.files/" in k] == [k for k in keys if hashlib.sha256(SIXTY).hexdigest() in k]


def test_deleting_for_good_says_so_when_the_bucket_refuses(live_s3, hand, monkeypatch):  # noqa: F811
    from exuvia.artifacts import ArtifactStoreError

    hand.make()
    hand.add(("a.pdf", THIRTY))

    def refuse(key):
        raise ArtifactStoreError("DELETE -> 403")

    monkeypatch.setattr(artifact_store(), "delete", refuse)
    r = hand.c.post("/api/folders/contracts/erase", json={"name": "a.pdf"})
    assert r.status_code == 400 and "could not be deleted" in r.json()["detail"]
    monkeypatch.undo()


def test_an_executor_elsewhere_is_sent_a_file_when_it_is_opened(hand, executor_url, monkeypatch):  # noqa: F811
    from exuvia.executor import RemoteExecutor

    hand.make()
    hand.add(("a.pdf", THIRTY), ("b.pdf", SIXTY))
    write(hand.root, "nodes/look.py", LOOK)
    remote = RemoteExecutor(executor_url, TOKEN)
    sent: list[str] = []
    send = RemoteExecutor._send_file
    monkeypatch.setattr(RemoteExecutor, "_send_file", lambda self, req, fid: (sent.append(req.input_files[fid]["filename"]), send(self, req, fid)))
    monkeypatch.setattr(hand.c.app.state.ws, "executor", remote)
    try:
        run = hand.run("look")
        assert run["ok"], run
        assert sent == ["a.pdf"]
        # An older executor doesn't ask: it has every file before the node starts.
        sent.clear()
        remote._on_ask = False
        assert hand.run("look", force=True)["ok"] and sorted(sent) == ["a.pdf", "b.pdf"]
        # A file that is gone is an error in the node, not a hang.
        remote._on_ask = True
        monkeypatch.setattr(RemoteExecutor, "_send_file", lambda self, req, fid: (_ for _ in ()).throw(FileNotFoundError("it is gone")))
        failed = hand.run("look", force=True)
        assert not failed["ok"] and "it is gone" in ok(hand.c.get(f"/api/runs/{failed['run_id']}"))["error"]
    finally:
        remote.close()


# -- reading files --------------------------------------------------------------

def _file(tmp_path, name, raw):
    p = tmp_path / "f"
    p.write_bytes(raw)
    return p, name


def test_a_messy_sheet_reads_as_a_table(tmp_path):
    raw = xlsx(S=[
        [None, None, None, None, None],
        ["Date", "Amount", "Amount", None, "Code", None],
        [dt.datetime(2027, 1, 2), 1, 2.5, None, 7, "note"],
        [None, None, None, None, None, None],
        [dt.datetime(2027, 1, 3), 2, None, None, "A7", None],
    ])
    df = filetext.read_table(*_file(tmp_path, "x.xlsx", raw))
    assert list(df.columns) == ["Date", "Amount", "Amount_2", "Code", "column_6"] and len(df) == 2
    assert list(df["Code"]) == ["7", "A7"] and df["Amount"].sum() == 3 and pd.isna(df["Amount_2"][1])
    assert str(df["Date"].dtype).startswith("datetime64")
    df.to_parquet(tmp_path / "x.parquet")


@pytest.mark.parametrize("text, encoding", [("name;amount\nJosé;1\nAna;2\n", "cp1252"), ("name,amount\nJosé,1\nAna,2\n", "utf-8")])
def test_a_csv_reads_whatever_its_separator_and_encoding(tmp_path, text, encoding):
    df = filetext.read_table(*_file(tmp_path, "x.csv", text.encode(encoding)))
    assert list(df["name"]) == ["José", "Ana"] and df["amount"].sum() == 3


def test_a_late_word_makes_a_csv_column_text(tmp_path):
    body = "a\n" + "\n".join(str(i) for i in range(50_000)) + "\nn/a\n"
    df = filetext.read_table(*_file(tmp_path, "x.csv", body.encode()))
    assert len(df) == 50_001 and df["a"].iloc[-1] == "n/a"


def test_what_is_not_a_table_says_so(tmp_path):
    for name, raw, why in (("x.xls", b"\xd0\xcf", "save it as .xlsx"), ("x.xlsx", b"nope", "not an Excel workbook"), ("x.pdf", THIRTY, "not a spreadsheet")):
        with pytest.raises(filetext.UnreadableFile, match=why):
            filetext.read_table(*_file(tmp_path, name, raw))


def test_every_kind_of_document_gives_its_text(tmp_path):
    def text(name, raw):
        return [p["text"] for p in filetext.pages(*_file(tmp_path, name, raw))]

    assert text("a.pdf", THIRTY)[0].startswith("Payment is due thirty") and len(text("a.pdf", THIRTY)) == 2
    assert "Finding 42" in text("a.docx", _make_docx())[0]
    assert len(text("a.pptx", _make_pptx())) == 3
    assert "Quarterly Evidence" in text("a.eml", _make_eml(b"x"))[0]
    assert text("a.html", b"<script>no()</script><p>yes</p>") == ["yes"]
    assert "7" in text("a.xlsx", xlsx(One=[["a"], [7]]))[0]
    assert text("a.png", b"\x89PNG") == []
    with pytest.raises(filetext.UnreadableFile):
        text("a.pdf", b"not one")


def test_a_damaged_pdf_can_still_be_uploaded(hand):
    hand.make()
    got = hand.stage("broken.pdf", b"%PDF-1.4 and then nothing")
    assert got["pages"] is None and got["has_text"] is None


# -- the agent ------------------------------------------------------------------

def test_the_agent_reads_a_folder_and_its_files(hand):
    hand.make()
    hand.add(("a.pdf", THIRTY), ("scan.pdf", SCAN), ("r.csv", b"x,y\n1,2\n"))

    def tool(**args):
        return ok(hand.c.post("/api/tools/read_source_file", json=args))["text"]

    assert '"total": 3' in tool(folder="contracts")
    assert "thirty days" in tool(folder="contracts", name="a.pdf")
    assert "probably a scan" in tool(folder="contracts", name="scan.pdf")
    assert "exuvia.read_table(contracts, 'r.csv')" in tool(folder="contracts", name="r.csv")
    assert "contracts" in tool(folder="nothing")


# -- reliability and edge-case regressions --------------------------------------

def test_staging_fails_when_bucket_refuses_put(live_s3, hand, monkeypatch):  # noqa: F811
    from exuvia.artifacts import ArtifactStoreError

    hand.make()

    def refuse_put(key, local_path):
        raise ArtifactStoreError("PutObject -> 403")

    with monkeypatch.context() as mp:
        mp.setattr(artifact_store(), "put", refuse_put)
        r = hand.c.post("/api/folders/contracts/files", params={"filename": "a.pdf"}, content=THIRTY)
        assert r.status_code == 502 and "artifact store" in r.json()["detail"]
        assert hand.stored() == []
        assert hand.c.app.state.ws.store.folder_files("contracts") == []
    got = hand.stage("a.pdf", THIRTY)
    assert got["filename"] == "a.pdf"
    assert any("/.files/" in k for k in live_s3.objects)


def test_bucket_fetch_checks_sha256_of_folder_files(live_s3, hand):  # noqa: F811
    from exuvia.artifacts import ArtifactStoreError, artifact_key

    hand.make()
    hand.add(("a.pdf", THIRTY))
    fid = hand.folder()["files"][0]["file_id"]
    rel = f"{folders.FILES_DIR}/{hashlib.sha256(THIRTY).hexdigest()}.pdf"
    key = next(k for k in live_s3.objects if "/.files/" in k)
    live_s3.objects[key] = b"corrupted-bytes"
    for name in hand.stored():
        (hand.root / folders.FILES_DIR / name).unlink()
    with pytest.raises(ArtifactStoreError, match="does not hash to its name"):
        artifact_store().fetch(artifact_key(hand.root.name, rel), hand.root / rel)
    r = hand.c.get(f"/api/source-files/{fid}/download")
    assert r.status_code >= 400


def test_retention_does_not_delete_bytes_being_staged_concurrently(live_s3, hand):  # noqa: F811
    from exuvia import retention

    ws = hand.c.app.state.ws
    hand.make("contracts")
    hand.make("other")
    hand.add(("a.pdf", THIRTY), folder="contracts")
    hand.change("contracts", remove=["a.pdf"], cascade=False)
    # Retention would expire the first run of contracts; staging the same bytes into another
    # folder holds ws.files_lock so retention's post-expiration bytes_in_use check sees it.
    hand.stage("copy.pdf", THIRTY, folder="other")
    res = retention.apply_retention(ws, policy={"keep_versions": 1})
    assert res["expired_runs"] >= 1
    digest = hashlib.sha256(THIRTY).hexdigest()
    assert f"{digest}.pdf" in hand.stored()
    assert any(digest in k for k in live_s3.objects)


def test_partial_erase_failure_marks_deleted_versions_erased(live_s3, hand, monkeypatch):  # noqa: F811
    from exuvia.artifacts import ArtifactStoreError

    hand.make()
    hand.add(("a.pdf", THIRTY))
    v1_id = hand.folder()["files"][0]["file_id"]
    hand.add(("a.pdf", SIXTY))
    v2_id = hand.folder()["files"][0]["file_id"]

    real_delete = artifact_store().delete
    seen: list[str] = []

    def fail_second(key):
        seen.append(key)
        if len(seen) == 2:
            raise ArtifactStoreError("DELETE -> 403")
        return real_delete(key)

    with monkeypatch.context() as mp:
        mp.setattr(artifact_store(), "delete", fail_second)
        r = hand.c.post("/api/folders/contracts/erase", json={"name": "a.pdf"})
        assert r.status_code == 400 and "could not be deleted" in r.json()["detail"]

    # The version whose bytes were deleted is already marked erased (410), while the other is still retryable.
    statuses = {
        v1_id: hand.c.get(f"/api/source-files/{v1_id}/download").status_code,
        v2_id: hand.c.get(f"/api/source-files/{v2_id}/download").status_code,
    }
    assert sorted(statuses.values()) == [200, 410]

    # Retrying erase finishes the remaining version cleanly.
    ok(hand.c.post("/api/folders/contracts/erase", json={"name": "a.pdf"}))
    assert hand.c.get(f"/api/source-files/{v1_id}/download").status_code == 410
    assert hand.c.get(f"/api/source-files/{v2_id}/download").status_code == 410
    assert [k for k in live_s3.objects if "/.files/" in k] == []


def test_make_text_skips_damaged_pdf_and_indexes_valid_ones(hand):
    hand.make()
    hand.add(("a.pdf", THIRTY), ("broken.pdf", b"%PDF-1.4 and then nothing"))
    ok(hand.c.post("/api/folders/contracts/text", json={"name": "contracts_text"}))
    run = hand.run("contracts_text")
    assert run["ok"], run
    hits = ok(hand.c.post("/api/nodes/contracts_text/search", json={"q": "invoice"}))["hits"]
    assert len(hits) == 1 and "a.pdf" in str(hits[0])


@pytest.mark.subprocess_runner
def test_executors_fetch_from_bucket_when_local_copy_disappears_mid_run(live_s3, hand, executor_url, monkeypatch):  # noqa: F811
    from exuvia.executor import RemoteExecutor

    hand.make()
    hand.add(("a.pdf", THIRTY))
    rel = f"{folders.FILES_DIR}/{hashlib.sha256(THIRTY).hexdigest()}.pdf"
    local_copy = hand.root / rel

    # Local executor: delete local copy inside the node before calling read_file.
    write(
        hand.root,
        "nodes/local_evict.py",
        f"""
        import os, exuvia

        @exuvia.node()
        def local_evict(contracts):
            f = next(r for r in contracts.itertuples() if r.name == "a.pdf")
            if os.path.exists({str(local_copy)!r}):
                os.unlink({str(local_copy)!r})
            return {{"bytes": len(exuvia.read_file(f.file_id))}}
        """,
    )
    run = hand.run("local_evict")
    assert run["ok"], run

    # Remote executor: delete local copy right before _send_file serves it.
    write(hand.root, "nodes/look.py", LOOK)
    remote = RemoteExecutor(executor_url, TOKEN)
    real_send = RemoteExecutor._send_file

    def evict_then_send(self, req, fid):
        if local_copy.is_file():
            local_copy.unlink()
        return real_send(self, req, fid)

    monkeypatch.setattr(RemoteExecutor, "_send_file", evict_then_send)
    monkeypatch.setattr(hand.c.app.state.ws, "executor", remote)
    try:
        run = hand.run("look")
        assert run["ok"], run

        # If both local copy and bucket object are gone, remote error is clean and omits hub filesystem paths.
        monkeypatch.setattr(RemoteExecutor, "_send_file", real_send)
        if local_copy.is_file():
            local_copy.unlink()
        live_s3.objects.clear()
        failed = hand.run("look", force=True)
        assert not failed["ok"]
        err = ok(hand.c.get(f"/api/runs/{failed['run_id']}"))["error"]
        assert "no longer available" in err
        assert str(hand.root) not in err
    finally:
        remote.close()


def test_sweep_temps_removes_orphaned_upload_files(hand):
    ws = hand.c.app.state.ws
    state = ws.project.state_dir
    state.mkdir(parents=True, exist_ok=True)
    up = state / "upload-deadbeef"
    pq = state / "folder-deadbeef.parquet"
    keep = state / "keep-me.txt"
    for p in (up, pq, keep):
        p.write_bytes(b"12345")

    # Fresh temp files are spared by a 1-hour max_age_s sweep.
    files, freed = folders.sweep_temps(ws, max_age_s=3600.0)
    assert files == 0 and freed == 0 and up.is_file() and pq.is_file()

    # Startup sweep (max_age_s=0) removes orphaned upload and folder parquet temps, not unrelated files.
    files, freed = folders.sweep_temps(ws, max_age_s=0.0)
    assert files == 2 and freed == 10
    assert not up.exists() and not pq.exists() and keep.is_file()


def test_clean_filename_preserves_extension_on_long_names():
    from exuvia.source_files import clean_filename

    for ext in (".pdf", ".xlsx", ".csv"):
        got = clean_filename("a" * 300 + ext)
        assert len(got) <= 240
        assert got.endswith(ext)


def test_spreadsheet_preview_reports_total_row_count_when_truncated():
    from exuvia.source_files import extract_preview

    csv_raw = ("col\n" + "\n".join(str(i) for i in range(599)) + "\n").encode()
    csv_prev = extract_preview(csv_raw, "big.csv", "text/csv")
    csv_sheet = csv_prev["sheets"][0]
    assert csv_sheet["truncated"] is True
    assert len(csv_sheet["rows"]) == 500
    assert csv_sheet["row_count"] == 600

    xlsx_raw = xlsx(Data=[["col"]] + [[i] for i in range(599)])
    xlsx_prev = extract_preview(xlsx_raw, "big.xlsx", "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    xlsx_sheet = xlsx_prev["sheets"][0]
    assert xlsx_sheet["truncated"] is True
    assert len(xlsx_sheet["rows"]) == 500
    assert xlsx_sheet["row_count"] == 600


def test_agent_token_cannot_erase_folder_file(tmp_path, monkeypatch):
    from exuvia.server import create_hub_app

    for var in ("EXUVIA_API_TOKEN", "EXUVIA_DB", "EXUVIA_AUTH_TRUSTED_PROXIES", "EXUVIA_OIDC_ISSUER"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    alice = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}

    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        ok(hub.post("/api/projects", json={"id": "p1"}, headers=alice))
        ok(hub.post("/p/p1/api/folders", json={"name": "contracts"}, headers=alice))
        staged = ok(hub.post("/p/p1/api/folders/contracts/files", params={"filename": "a.pdf"}, content=THIRTY, headers=alice))
        ok(hub.post("/p/p1/api/folders/contracts/change", json={"add": [{"id": staged["id"]}], "cascade": False}, headers=alice))

        token = ok(hub.post("/api/me/tokens", json={"name": "agent"}, headers=alice))["token"]
        r = hub.post(
            "/p/p1/api/folders/contracts/erase",
            json={"name": "a.pdf"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert r.status_code == 403 and "agent token" in r.json()["detail"]

        # The signed-in person can still erase the file.
        ok(hub.post("/p/p1/api/folders/contracts/erase", json={"name": "a.pdf"}, headers=alice))

