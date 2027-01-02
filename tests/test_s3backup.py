"""The hub's scheduled backups to a bucket (s3backup.py): what is kept, when
one is made, and that one of them brings a lost hub back."""

import io
import os
import tarfile
import tempfile
import time
from contextlib import contextmanager
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from exuvia import artifacts, s3backup
from exuvia.artifacts import S3Store
from exuvia.pool import node_environ
from exuvia.s3backup import DAY_S, expired, name_at, time_of
from exuvia.server import create_hub_app

from test_artifacts import FakeS3
from test_hub import template, wait_idle

NOW = 1_800_000_000.0
URL = "/api/admin/s3-backup"


def until(ok, *, seconds=30.0):
    deadline = time.time() + seconds
    while not ok():
        assert time.time() < deadline, "timed out"
        time.sleep(0.02)


@pytest.fixture
def bucket(monkeypatch, tmp_path):
    """A hub's backups go to this bucket, under hub/."""
    fake = FakeS3("backups")
    monkeypatch.setenv("EXUVIA_BACKUP_S3", "s3://backups/hub")
    monkeypatch.setattr(s3backup, "open_store", lambda url, setting: S3Store(
        *artifacts.parse_store_url(url, setting), endpoint="http://s3.test", access_key="key", secret_key="secret",
        transport=fake.transport()))
    monkeypatch.setattr(s3backup, "EMPTY_CHECK_S", 0.05)
    # Where exports are written, to see what is left behind.
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(scratch))
    return fake


def archives(tmp_path: Path) -> list[str]:
    return [p.name for p in (tmp_path / "scratch").iterdir() if p.name.startswith(("exuvia-hub-", "exuvia-s3-backup-"))]


@contextmanager
def hub_with_a_project(tmp_path: Path):
    with TestClient(create_hub_app(tmp_path / "hub", template(tmp_path))) as client:
        assert client.post("/api/projects", json={"id": "wf", "template": "dated"}).status_code == 200
        yield client


# -- what is kept ------------------------------------------------------------------
def test_a_backup_is_named_by_its_time():
    assert name_at(NOW) == "exuvia-hub-20270115T080000Z.tar.gz"
    assert time_of(name_at(NOW)) == NOW
    for other in ("notes.txt", "exuvia-hub-latest.tar.gz", "exuvia-hub-20271399T000000Z.tar.gz", "x/" + name_at(NOW)):
        assert time_of(other) is None


def test_every_backup_of_a_day_and_the_first_of_each_day_are_kept():
    hourly = [name_at(NOW - h * 3600) for h in range(24 * 10)]
    gone = set(expired([*hourly, "notes.txt", "exuvia-hub-mine.tar.gz"], NOW, 5))
    kept = [n for n in hourly if n not in gone]
    assert kept[:24] == hourly[:24]
    # NOW is 08:00 on the 1st of the five days: the first of each of the four before.
    assert [time_of(n) % DAY_S for n in kept[24:]] == [0] * 4
    assert "notes.txt" not in gone and "exuvia-hub-mine.tar.gz" not in gone
    assert expired(hourly, NOW, 0) == []


def test_days_without_a_backup_do_not_count():
    """A hub that was off for a year keeps what it had when it backs up again."""
    old = [name_at(NOW - (365 + d) * DAY_S) for d in range(4)]
    assert expired([name_at(NOW), *old], NOW, 5) == []
    assert set(expired([name_at(NOW), *old], NOW, 3)) == set(old[2:])


@pytest.mark.parametrize("env, value", [
    ("EXUVIA_BACKUP_S3_HOURS", "hourly"), ("EXUVIA_BACKUP_S3_HOURS", "0"), ("EXUVIA_BACKUP_S3_HOURS", "nan"),
    ("EXUVIA_BACKUP_S3_KEEP_DAYS", "-1"), ("EXUVIA_BACKUP_S3_CLASS", "cheap one"), ("EXUVIA_BACKUP_S3", "backups/hub"),
])
def test_a_setting_that_cannot_be_used_stops_the_hub_by_name(monkeypatch, tmp_path, env, value):
    monkeypatch.setenv("EXUVIA_BACKUP_S3", "s3://backups/hub")
    monkeypatch.setenv(env, value)
    with pytest.raises(ValueError, match=rf"^{env} must"):
        create_hub_app(tmp_path / "hub")


def test_nodes_do_not_get_the_credentials_of_the_backup_bucket():
    env = {"AWS_ACCESS_KEY_ID": "a", "AWS_SECRET_ACCESS_KEY": "b", "AWS_PROFILE": "p", "AWS_REGION": "eu-west-1", "PATH": "/bin"}
    assert node_environ(env) == env
    assert node_environ({**env, "EXUVIA_BACKUP_S3": "s3://backups/hub"}) == {"AWS_REGION": "eu-west-1", "PATH": "/bin"}


# -- a hub that backs itself up ------------------------------------------------------
def test_a_lost_hub_comes_back_from_its_backup(tmp_path, bucket):
    with hub_with_a_project(tmp_path) as hub:
        # The first is due as soon as there is a project.
        until(lambda: hub.get(URL).json()["backups"])
        hub.post("/p/wf/api/run", json={"params": {"as_of": "2026-03-02"}})
        wait_idle(hub)
        time.sleep(1.1)  # a name is to the second
        assert hub.post(f"{URL}/run", json={"wait": True}).json() == {"ok": True, "error": None}
        st = hub.get(URL).json()
        assert st["configured"] and st["where"] == "s3://backups/hub/" and not st["running"] and st["last_error"] is None
        newest, older = st["backups"]
        assert newest["at"] > older["at"] and newest["bytes"] == len(bucket.objects[f"hub/{newest['name']}"])
        assert time.time() < st["next_at"] <= time.time() + 3600
    assert archives(tmp_path) == []

    with TestClient(create_hub_app(tmp_path / "fresh")) as fresh:
        # An empty hub in its place adds nothing to the bucket, and says why when asked to.
        r = fresh.post(f"{URL}/run", json={"wait": True}).json()
        assert not r["ok"] and "no projects" in r["error"]
        listed = fresh.get(URL).json()["backups"]
        assert [b["name"] for b in listed] == [newest["name"], older["name"]]
        blob = fresh.get(f"{URL}/{newest['name']}")
        assert blob.status_code == 200 and blob.content == bucket.objects[f"hub/{newest['name']}"]
        assert fresh.post("/api/hub/import", content=blob.content).json() == {"ok": True, "projects": ["wf"]}
        as_of = {"params": '{"as_of": "2026-03-02"}'}
        assert fresh.get("/p/wf/api/nodes/prices/data", params=as_of).json()["rows"] == [["2026-03-02", 2]]
        assert len(fresh.get("/p/wf/api/nodes/prices/runs").json()) == 1
        assert fresh.get(f"{URL}/{name_at(0)}").status_code == 404
        assert fresh.get(f"{URL}/notes.txt").status_code == 404
    assert archives(tmp_path) == []


def test_the_newest_backup_in_the_bucket_says_when_the_next_is_due(tmp_path, bucket, monkeypatch):
    monkeypatch.setenv("EXUVIA_BACKUP_S3_HOURS", "2")
    recent = f"hub/{name_at(time.time() - 3600)}"
    bucket.objects[recent] = b"made before the restart"
    with hub_with_a_project(tmp_path) as hub:
        until(lambda: hub.get(URL).json()["next_at"] is not None)
        assert hub.get(URL).json()["next_at"] == pytest.approx(time.time() + 3600, abs=30)
    assert list(bucket.objects) == [recent]
    # Older than the interval: made at once.
    bucket.objects = {f"hub/{name_at(time.time() - 3 * 3600)}": b"old"}
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        until(lambda: len(bucket.objects) == 2)


def test_back_up_now_puts_the_next_one_off(tmp_path, bucket):
    bucket.objects[f"hub/{name_at(time.time() - 3000)}"] = b"x"  # the next is due in 10 minutes
    with hub_with_a_project(tmp_path) as hub:
        until(lambda: (hub.get(URL).json()["next_at"] or 0) > time.time() + 300)
        assert hub.get(URL).json()["next_at"] == pytest.approx(time.time() + 600, abs=30)
        assert hub.post(f"{URL}/run", json={"wait": True}).json()["ok"]
        assert hub.get(URL).json()["next_at"] == pytest.approx(time.time() + 3600, abs=30)


def test_old_backups_go_once_a_new_one_is_there_and_nothing_else_does(tmp_path, bucket, monkeypatch):
    monkeypatch.setenv("EXUVIA_BACKUP_S3_KEEP_DAYS", "2")
    days = [f"hub/{name_at(time.time() - d * DAY_S)}" for d in (3, 4, 5)]
    others = ["hub/notes.txt", "hub/exuvia-hub-mine.tar.gz", f"elsewhere/{name_at(0)}"]
    bucket.objects = {k: b"x" for k in (*days, *others)}
    bucket.fail_puts = True
    with hub_with_a_project(tmp_path) as hub:
        until(lambda: hub.get(URL).json()["last_error"])
        assert set(bucket.objects) == {*days, *others}, "a failed backup deletes nothing"
        bucket.fail_puts = False
        assert hub.post(f"{URL}/run", json={"wait": True}).json()["ok"]
        [new] = set(bucket.objects) - {*days, *others}
        assert set(bucket.objects) == {new, days[0], *others}


def test_a_failed_backup_says_why_leaves_no_file_and_is_tried_again(tmp_path, bucket, monkeypatch, capsys):
    monkeypatch.setattr(s3backup, "BACKOFF_S", (0.05,))
    bucket.fail_puts = True
    with hub_with_a_project(tmp_path) as hub:
        until(lambda: hub.get(URL).json()["failures"] >= 2)
        st = hub.get(URL).json()
        assert "503" in st["last_error"] and st["backups"] == []
        bucket.fail_puts = False
        until(lambda: hub.get(URL).json()["backups"])
        until(lambda: hub.get(URL).json()["last_error"] is None)
        assert hub.get(URL).json()["failures"] == 0
    assert archives(tmp_path) == []
    assert "the backup to s3://backups/hub/ failed" in capsys.readouterr().err


def test_a_bucket_the_hub_may_not_delete_from_still_gets_its_backups(tmp_path, bucket, monkeypatch):
    monkeypatch.setenv("EXUVIA_BACKUP_S3_KEEP_DAYS", "1")
    bucket.objects[f"hub/{name_at(time.time() - 9 * DAY_S)}"] = b"x"

    def refuse(self, key):
        raise artifacts.ArtifactStoreError(f"DELETE {key} -> 403")

    monkeypatch.setattr(S3Store, "delete", refuse)
    with hub_with_a_project(tmp_path) as hub:
        until(lambda: len(bucket.objects) == 2)
        until(lambda: not hub.get(URL).json()["running"])
        st = hub.get(URL).json()
        assert st["failures"] == 0 and st["last_error"] is None and "403" in st["prune_error"]


def test_only_the_backup_kept_for_days_gets_the_storage_class(tmp_path, bucket, monkeypatch):
    """The others go after a day, and Glacier bills 90 however soon that is."""
    monkeypatch.setenv("EXUVIA_BACKUP_S3_CLASS", "glacier")
    clock = {"now": NOW}
    monkeypatch.setattr(s3backup.time, "time", lambda: clock["now"])
    with hub_with_a_project(tmp_path) as client:
        backup = client.app.state.hub.s3_backup
        client.portal.call(backup.close)  # this test's clock makes them, not the loop
        backup._closing = False
        bucket.objects.clear()
        bucket.classes.clear()
        for hour in range(0, 24 * 4, 6):
            clock["now"] = NOW + hour * 3600
            backup._run_sync()
        listed = backup.backups()
        days = [b["at"] for b in listed if b["class"] == "GLACIER"]
        assert len({s3backup.day_of(at) for at in days}) == len(days) == 5
        assert {b["class"] for b in listed if b["at"] not in days} == {"STANDARD"}
        clock["now"] += 30 * 3600
        gone = expired([b["name"] for b in listed], clock["now"], 30)
        assert {b["name"] for b in listed if b["class"] == "STANDARD"} == set(gone), "what is deleted was never in Glacier"
        # One that is archived says how to get it back.
        r = client.get(f"{URL}/{name_at(days[0])}")
        assert r.status_code == 409 and f"--key hub/{name_at(days[0])} " in r.json()["detail"]
    assert archives(tmp_path) == []


def test_a_backup_too_large_for_one_upload_says_what_to_do(tmp_path, bucket, monkeypatch):
    monkeypatch.setattr(s3backup, "MAX_BYTES", 10)
    with hub_with_a_project(tmp_path) as hub:
        until(lambda: hub.get(URL).json()["last_error"])
        assert "EXUVIA_ARTIFACT_STORE" in hub.get(URL).json()["last_error"]
    assert bucket.objects == {} and archives(tmp_path) == []


def test_a_backup_leaves_an_export_being_downloaded_alone(tmp_path, bucket):
    with hub_with_a_project(tmp_path) as hub:
        until(lambda: hub.get(URL).json()["backups"])
        exported = hub.app.state.hub.export()
        hub.post(f"{URL}/run", json={"wait": True})
        assert exported.is_file()


def test_an_export_that_fails_leaves_no_file(tmp_path, bucket, monkeypatch):
    with hub_with_a_project(tmp_path) as client:
        hub = client.app.state.hub
        # Its first backup is over: the next is a whole interval away. next_at alone is set while the hub is
        # still empty too, and the first backup's own file would then be counted below.
        until(lambda: not hub.s3_backup.running and (hub.s3_backup.next_at or 0) > time.time() + 60)

        def full(self, *a, **kw):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(tarfile.TarFile, "add", full)
        before = archives(tmp_path)
        with pytest.raises(OSError):
            hub.dump()
        assert archives(tmp_path) == before


def test_a_file_removed_while_the_export_is_written_is_left_out(tmp_path, monkeypatch):
    with hub_with_a_project(tmp_path) as client:
        gone = tmp_path / "hub" / "wf" / "gone.txt"
        gone.write_text("x")
        add = tarfile.TarFile.add

        def removed_first(self, name, *a, **kw):
            if os.fspath(name) == os.fspath(gone):
                gone.unlink()
            return add(self, name, *a, **kw)

        monkeypatch.setattr(tarfile.TarFile, "add", removed_first)
        out = client.app.state.hub.dump()
        try:
            with tarfile.open(out) as tar:
                names = tar.getnames()
        finally:
            out.unlink()
        assert "wf/gone.txt" not in names and "wf/nodes/prices.py" in names


def test_the_state_a_host_reads_says_a_backup_is_being_made(tmp_path, bucket):
    with hub_with_a_project(tmp_path) as client:
        until(lambda: client.get(URL).json()["backups"])
        until(lambda: client.get("/api/hub/state").json()["backing_up"] is False)
        client.app.state.hub.s3_backup.running = True
        assert client.get("/api/hub/state").json()["backing_up"] is True
        assert client.post(f"{URL}/run", json={}).status_code == 409
        client.app.state.hub.s3_backup.running = False


def test_without_a_bucket_there_is_nothing_to_run(tmp_path):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        assert hub.get(URL).json() == {"configured": False}
        assert hub.post(f"{URL}/run", json={}).status_code == 409


def test_only_an_admin_sees_or_downloads_them(tmp_path, bucket, monkeypatch):
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "root")
    ALICE, ROOT = {"X-Forwarded-User": "alice"}, {"X-Forwarded-User": "root"}
    with TestClient(create_hub_app(tmp_path / "hub", template(tmp_path))) as hub:
        assert hub.post("/api/projects", json={"id": "wf", "template": "dated"}, headers=ROOT).status_code == 200
        until(lambda: hub.get(URL, headers=ROOT).json()["backups"])
        b = hub.get(URL, headers=ROOT).json()["backups"][0]
        for r in (hub.get(URL, headers=ALICE), hub.get(f"{URL}/{b['name']}", headers=ALICE),
                  hub.post(f"{URL}/run", json={}, headers=ALICE)):
            assert r.status_code == 403
        blob = hub.get(f"{URL}/{b['name']}", headers=ROOT).content
        assert "wf/nodes" in tarfile.open(fileobj=io.BytesIO(blob)).getnames()
        actions = [(e["action"], e["target"], e["outcome"]) for e in hub.get("/api/admin/audit", headers=ROOT).json()["entries"]]
        assert ("s3_backup.download", b["name"], "ok") in actions and ("s3_backup.download", b["name"], "denied") in actions
