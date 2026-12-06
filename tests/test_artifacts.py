"""Remote artifact store: SigV4 signing, the S3 client, and a hub whose
outputs live in a bucket instead of its export."""

import datetime as dt
import hashlib
import io
import json
import os
import shutil
import tarfile
import time
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

import httpx
import pytest
from fastapi.testclient import TestClient

from exuvia import artifacts
from exuvia.artifacts import S3Store, artifact_key, parse_store_url, set_artifact_store, sigv4_headers
from exuvia.server import create_hub_app

from test_hub import template, wait_idle

AS_OF = {"params": json.dumps({"as_of": "2026-03-02"})}


class FakeS3:
    """An in-memory, path-style S3 bucket behind an httpx transport."""

    def __init__(self, bucket: str = "outputs"):
        self.bucket = bucket
        self.objects: dict[str, bytes] = {}
        self.calls: list[str] = []
        self.fail_puts = False
        # Misbehaviours a download must catch: answer every range from this
        # offset on, or flip a byte of every answer.
        self.shift_ranges = 0
        self.corrupt = False

    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handle)

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.headers["authorization"].startswith("AWS4-HMAC-SHA256 Credential=key/")
        assert "x-amz-content-sha256" in request.headers and "x-amz-date" in request.headers
        url = urlsplit(str(request.url))
        bucket, _, key = url.path.lstrip("/").partition("/")
        assert bucket == self.bucket
        key = unquote(key)
        self.calls.append(f"{request.method} {key}")
        if request.method == "GET" and not key:
            query = parse_qs(url.query)
            prefix = query.get("prefix", [""])[0]
            items = "".join(f"<Contents><Key>{k}</Key></Contents>" for k in sorted(self.objects) if k.startswith(prefix))
            body = (
                '<?xml version="1.0" encoding="UTF-8"?>'
                '<ListBucketResult xmlns="http://s3.amazonaws.com/doc/2006-03-01/">'
                f"{items}<IsTruncated>false</IsTruncated></ListBucketResult>"
            )
            return httpx.Response(200, content=body.encode())
        if request.method == "PUT":
            if self.fail_puts:
                return httpx.Response(503, content=b"slow down")
            self.objects[key] = request.read()
            return httpx.Response(200)
        if request.method in ("GET", "HEAD"):
            if key not in self.objects:
                return httpx.Response(404)
            obj = self.objects[key]
            if request.method == "HEAD":
                return httpx.Response(200, headers={"Content-Length": str(len(obj))})
            asked = request.headers.get("range")
            if asked is None:
                return httpx.Response(200, content=self._mangle(obj))
            assert "range" in request.headers["authorization"]  # the Range header is signed
            first, last = (int(x) for x in asked.removeprefix("bytes=").split("-"))
            first += self.shift_ranges
            last = min(last + self.shift_ranges, len(obj) - 1)
            return httpx.Response(
                206,
                content=self._mangle(obj[first:last + 1]),
                headers={"Content-Range": f"bytes {first}-{last}/{len(obj)}"},
            )
        if request.method == "DELETE":
            self.objects.pop(key, None)
            return httpx.Response(204)
        return httpx.Response(405)

    def _mangle(self, body: bytes) -> bytes:
        return bytes([body[0] ^ 1]) + body[1:] if self.corrupt and body else body


@pytest.fixture
def s3(monkeypatch):
    fake = FakeS3()
    # Any non-empty setting turns the remote store on; the pinned client is the fake.
    monkeypatch.setenv("EXUVIA_ARTIFACT_STORE", "s3://outputs/wf-tests")
    set_artifact_store(S3Store("outputs", "wf-tests", endpoint="http://s3.test", access_key="key", secret_key="secret", transport=fake.transport()))
    yield fake
    set_artifact_store(None)
    artifacts._configured = None


def test_sigv4_matches_the_aws_documented_example():
    # "GET Object" example from the AWS Signature Version 4 docs for S3.
    headers = sigv4_headers(
        "GET",
        "https://examplebucket.s3.amazonaws.com/test.txt",
        {"Range": "bytes=0-9"},
        access_key="AKIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region="us-east-1",
        payload_hash=artifacts.EMPTY_SHA256,
        now=dt.datetime(2013, 5, 24, tzinfo=dt.timezone.utc),
    )
    assert headers["Authorization"] == (
        "AWS4-HMAC-SHA256 Credential=AKIAIOSFODNN7EXAMPLE/20130524/us-east-1/s3/aws4_request, "
        "SignedHeaders=host;range;x-amz-content-sha256;x-amz-date, "
        "Signature=f0e8bdb87c964420e857bd35b5d6ed310bd44f0170aba48dd91039c6036bdb41"
    )
    # "PUT Object" from the same page: a body, signed by its SHA-256.
    body = hashlib.sha256(b"Welcome to Amazon S3.").hexdigest()
    headers = sigv4_headers(
        "PUT",
        "https://examplebucket.s3.amazonaws.com/test%24file.text",
        {"Date": "Fri, 24 May 2013 00:00:00 GMT", "x-amz-storage-class": "REDUCED_REDUNDANCY"},
        access_key="AKIAIOSFODNN7EXAMPLE",
        secret_key="wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
        region="us-east-1",
        payload_hash=body,
        now=dt.datetime(2013, 5, 24, tzinfo=dt.timezone.utc),
    )
    assert body == "44ce7dd67c959e0d3524ffac1771dfbba87d2b6b4b4e99e42034a8b803f8b072"
    assert headers["Authorization"].endswith(
        "Signature=98ad721746da40c64f1a55b78f14c238d841ea1380cd77a1b5971af0ece108bd"
    )


def test_an_upload_is_streamed_from_disk_and_signed_by_its_hash(tmp_path):
    """put() never holds the file (#381): one PutObject with a
    Content-Length, not chunked, its body read as it is sent, and a
    signature over that body's SHA-256."""
    import gc
    import tracemalloc

    seen: dict[str, object] = {}

    class Sink(httpx.BaseTransport):
        """Reads the request body as a socket would: chunk by chunk."""

        def handle_request(self, request: httpx.Request) -> httpx.Response:
            digest, size, most = hashlib.sha256(), 0, 0
            for chunk in request.stream:
                digest.update(chunk)
                size += len(chunk)
                most = max(most, len(chunk))
            seen.update(headers=dict(request.headers), sha=digest.hexdigest(), size=size, most=most,
                        url=str(request.url))
            return httpx.Response(200)

    store = S3Store("outputs", "pre", endpoint="http://s3.test", access_key="key", secret_key="secret",
                    transport=Sink())
    src = tmp_path / "big.bin"
    data = os.urandom(16 * 1024 * 1024)
    src.write_bytes(data)
    del data
    gc.collect()
    tracemalloc.start()
    try:
        store.put("wf/n/big.bin", src)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert peak < 4 * 1024 * 1024, peak
    headers = seen["headers"]
    assert seen["size"] == 16 * 1024 * 1024 and seen["most"] <= 1024 * 1024
    assert headers["content-length"] == str(seen["size"]) and "transfer-encoding" not in headers
    assert headers["x-amz-content-sha256"] == seen["sha"]
    when = dt.datetime.strptime(headers["x-amz-date"], "%Y%m%dT%H%M%SZ").replace(tzinfo=dt.timezone.utc)
    again = sigv4_headers("PUT", seen["url"], {}, access_key="key", secret_key="secret", region="us-east-1",
                          payload_hash=seen["sha"], now=when)
    assert headers["authorization"] == again["Authorization"]
    # An empty file is an empty object.
    (tmp_path / "empty.json").write_bytes(b"")
    store.put("wf/n/empty.json", tmp_path / "empty.json")
    assert seen["size"] == 0 and seen["headers"]["content-length"] == "0"
    assert seen["headers"]["x-amz-content-sha256"] == artifacts.EMPTY_SHA256


def test_store_url_and_keys():
    assert parse_store_url("s3://bucket/some/prefix/") == ("bucket", "some/prefix")
    assert parse_store_url("s3://bucket") == ("bucket", "")
    with pytest.raises(ValueError):
        parse_store_url("https://bucket/x")
    assert artifact_key("wf", ".exuvia/artifacts/prices/abc.parquet") == "wf/prices/abc.parquet"
    assert artifact_key("wf", "nodes/prices.py") is None
    assert artifact_key("wf", ".exuvia/artifacts/../exuvia.db") is None


def test_client_round_trip(tmp_path):
    fake = FakeS3()
    store = S3Store("outputs", "pre", endpoint="http://s3.test", access_key="key", secret_key="s", transport=fake.transport())
    src = tmp_path / "a.json"
    src.write_text("[1]", encoding="utf-8")
    store.put("wf/n/a b.json", src)
    assert fake.objects == {"pre/wf/n/a b.json": b"[1]"}
    assert store.exists("wf/n/a b.json") and not store.exists("wf/n/missing.json")
    assert store.fetch("wf/n/a b.json", tmp_path / "out" / "a.json")
    assert (tmp_path / "out" / "a.json").read_text(encoding="utf-8") == "[1]"
    assert not store.fetch("wf/n/missing.json", tmp_path / "out" / "m.json")
    assert not (tmp_path / "out" / "m.json").exists()
    assert list(store.keys("wf/")) == ["wf/n/a b.json"]
    assert store.delete_under("wf/") == 1 and fake.objects == {}


def content_named(tmp_path, data: bytes, ext: str = "parquet") -> tuple[str, Path]:
    """A file named like an output: by the first 16 hex digits of its SHA-256."""
    name = f"{hashlib.sha256(data).hexdigest()[:16]}.{ext}"
    path = tmp_path / name
    path.write_bytes(data)
    return name, path


def test_downloads_come_in_checked_parts(tmp_path):
    fake = FakeS3()
    store = S3Store("outputs", "", endpoint="http://s3.test", access_key="key", secret_key="s", transport=fake.transport(), part_bytes=1000)
    data = os.urandom(2500)
    name, src = content_named(tmp_path, data)
    store.put(f"wf/n/{name}", src)
    fake.calls.clear()
    assert store.fetch(f"wf/n/{name}", tmp_path / "out" / name)
    assert (tmp_path / "out" / name).read_bytes() == data
    assert fake.calls == [f"HEAD wf/n/{name}"] + [f"GET wf/n/{name}"] * 3
    # An empty object needs no GET.
    empty, src = content_named(tmp_path, b"", "json")
    store.put(f"wf/n/{empty}", src)
    assert store.fetch(f"wf/n/{empty}", tmp_path / "out" / empty)
    assert (tmp_path / "out" / empty).read_bytes() == b""


def test_a_download_with_wrong_bytes_leaves_no_file(tmp_path):
    fake = FakeS3()
    store = S3Store("outputs", "", endpoint="http://s3.test", access_key="key", secret_key="s", transport=fake.transport(), part_bytes=1000)
    name, src = content_named(tmp_path, os.urandom(2500))
    store.put(f"wf/n/{name}", src)
    out = tmp_path / "out"
    # A part that answers another range than the one asked for.
    fake.shift_ranges = 7
    with pytest.raises(artifacts.ArtifactStoreError, match="asked for bytes 0-999"):
        store.fetch(f"wf/n/{name}", out / name)
    fake.shift_ranges = 0
    # Right ranges, wrong bytes: the content no longer hashes to the name.
    fake.corrupt = True
    with pytest.raises(artifacts.ArtifactStoreError, match="does not hash to its name"):
        store.fetch(f"wf/n/{name}", out / name)
    assert list(out.iterdir()) == []
    # A name that is not a content digest is fetched without the hash check.
    fake.corrupt = False
    other = tmp_path / "notes.txt"
    other.write_bytes(b"hello")
    store.put("wf/n/notes.txt", other)
    fake.corrupt = True
    assert store.fetch("wf/n/notes.txt", out / "notes.txt")


def test_a_part_of_the_wrong_length_is_refused(tmp_path):
    def short(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(200, headers={"Content-Length": "10"})
        return httpx.Response(206, content=b"12345", headers={"Content-Range": "bytes 0-9/10"})

    store = S3Store("outputs", "", endpoint="http://s3.test", access_key="key", secret_key="s", transport=httpx.MockTransport(short))
    with pytest.raises(artifacts.ArtifactStoreError, match="came back as 5 bytes"):
        store.fetch("wf/n/x.bin", tmp_path / "x.bin")
    assert not (tmp_path / "x.bin").exists()


def test_a_whole_object_answer_is_only_right_for_the_whole_object(tmp_path):
    def whole(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(200, headers={"Content-Length": "4"})
        return httpx.Response(200, content=b"abcd")

    store = S3Store("outputs", "", endpoint="http://s3.test", access_key="key", secret_key="s", transport=httpx.MockTransport(whole))
    assert store.fetch("wf/n/x.bin", tmp_path / "x.bin")
    assert (tmp_path / "x.bin").read_bytes() == b"abcd"
    small = S3Store("outputs", "", endpoint="http://s3.test", access_key="key", secret_key="s", transport=httpx.MockTransport(whole), part_bytes=2)
    with pytest.raises(artifacts.ArtifactStoreError, match="got the whole object"):
        small.fetch("wf/n/y.bin", tmp_path / "y.bin")


def test_a_download_holds_one_chunk_not_the_object(tmp_path):
    """Parts are streamed to the file: a 4 MB download in 64 KB parts never
    holds much more than a part, even with the garbage collector off (each
    httpx response sits in a reference cycle until it runs)."""
    import gc
    import tracemalloc

    fake = FakeS3()

    def streamed(request: httpx.Request) -> httpx.Response:
        """The fake's answer as a socket gives it: read as it arrives, not held."""
        res = fake.handle(request)
        data = res.content

        def chunks():
            for i in range(0, len(data), 16 * 1024):
                yield data[i:i + 16 * 1024]
        return httpx.Response(res.status_code, headers=res.headers, content=chunks())

    store = S3Store("outputs", "", endpoint="http://s3.test", access_key="key", secret_key="s",
                    transport=httpx.MockTransport(streamed), part_bytes=64 * 1024)
    name, src = content_named(tmp_path, os.urandom(4 * 1024 * 1024))
    store.put(f"wf/n/{name}", src)
    gc.collect()
    gc.disable()
    tracemalloc.start()
    try:
        assert store.fetch(f"wf/n/{name}", tmp_path / "out" / name)
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
        gc.enable()
    assert peak < 1024 * 1024, peak


def test_an_answer_that_is_not_the_range_is_not_read(tmp_path):
    """A store that ignores Range (a 200 with the whole object), or sends a
    part that runs long, is refused without reading the rest of its body."""
    read = []

    def body():
        for i in range(1000):
            read.append(i)
            yield b"x" * 1000

    def handler(status: int, headers: dict[str, str]):
        def handle(request: httpx.Request) -> httpx.Response:
            if request.method == "HEAD":
                return httpx.Response(200, headers={"Content-Length": "1000000"})
            return httpx.Response(status, content=body(), headers=headers)
        return httpx.MockTransport(handle)

    ignores = S3Store("outputs", "", endpoint="http://s3.test", access_key="key", secret_key="s",
                      transport=handler(200, {}), part_bytes=10_000, parallel_parts=1)
    with pytest.raises(artifacts.ArtifactStoreError, match="got the whole object"):
        ignores.fetch("wf/n/x.bin", tmp_path / "x.bin")
    assert len(read) <= 1
    read.clear()
    long = S3Store("outputs", "", endpoint="http://s3.test", access_key="key", secret_key="s",
                   transport=handler(206, {"Content-Range": "bytes 0-9999/1000000"}), part_bytes=10_000,
                   parallel_parts=1)
    with pytest.raises(artifacts.ArtifactStoreError, match="came back as more than 10000 bytes"):
        long.fetch("wf/n/x.bin", tmp_path / "x.bin")
    assert len(read) <= 12
    assert list(tmp_path.iterdir()) == []


def test_parts_are_fetched_several_at_once(tmp_path):
    """A download does not wait for one answer per part in turn (#379): up
    to PARALLEL_PARTS are in flight, and the file still comes out whole and
    in order, even when later parts land first."""
    import threading

    fake = FakeS3()
    lock = threading.Lock()
    now = {"in": 0, "most": 0}

    def slow(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            return fake.handle(request)
        with lock:
            now["in"] += 1
            now["most"] = max(now["most"], now["in"])
        # Earlier parts answer later.
        first = int(request.headers["range"].removeprefix("bytes=").split("-")[0])
        time.sleep(0.05 - first / 1_000_000)
        try:
            return fake.handle(request)
        finally:
            with lock:
                now["in"] -= 1

    store = S3Store("outputs", "", endpoint="http://s3.test", access_key="key", secret_key="s",
                    transport=httpx.MockTransport(slow), part_bytes=1000)
    data = os.urandom(20_500)
    name, src = content_named(tmp_path, data)
    store.put(f"wf/n/{name}", src)
    assert store.fetch(f"wf/n/{name}", tmp_path / "out" / name)
    assert (tmp_path / "out" / name).read_bytes() == data
    assert now["most"] == artifacts.PARALLEL_PARTS
    # One at a time, when asked.
    now["most"] = 0
    single = S3Store("outputs", "", endpoint="http://s3.test", access_key="key", secret_key="s",
                     transport=httpx.MockTransport(slow), part_bytes=1000, parallel_parts=1)
    assert single.fetch(f"wf/n/{name}", tmp_path / "again" / name)
    assert now["most"] == 1 and (tmp_path / "again" / name).read_bytes() == data


def test_a_failed_part_stops_the_others_and_is_the_error(tmp_path):
    """When a later part fails while an earlier one is still coming, the
    earlier one stops, and the error is the part that failed."""
    def handle(request: httpx.Request) -> httpx.Response:
        if request.method == "HEAD":
            return httpx.Response(200, headers={"Content-Length": "4000"})
        first = int(request.headers["range"].removeprefix("bytes=").split("-")[0])
        if first == 3000:
            return httpx.Response(403, content=b"denied")

        def trickle():
            for _ in range(1000):
                time.sleep(0.01)
                yield b"x"
        return httpx.Response(206, content=trickle(), headers={"Content-Range": f"bytes {first}-{first + 999}/4000"})

    store = S3Store("outputs", "", endpoint="http://s3.test", access_key="key", secret_key="s",
                    transport=httpx.MockTransport(handle), part_bytes=1000)
    started = time.perf_counter()
    with pytest.raises(artifacts.ArtifactStoreError, match="bytes 3000-3999 -> 403"):
        store.fetch("wf/n/x.bin", tmp_path / "x.bin")
    assert time.perf_counter() - started < 5  # not the 10 s the slow parts would take
    assert list(tmp_path.iterdir()) == []


def test_a_part_whose_connection_drops_is_asked_for_again(tmp_path, monkeypatch):
    """A dropped connection or a 5xx costs one part another GET, not the
    whole download (#380); a part that keeps failing fails it, saying why,
    and leaves no file."""
    monkeypatch.setattr(artifacts, "PART_RETRY_DELAY", 0)
    fake = FakeS3()
    asked: dict[str, int] = {}
    fail = {"how": "drop", "times": 1}

    def flaky(request: httpx.Request) -> httpx.Response:
        if request.method != "GET":
            return fake.handle(request)
        rng = request.headers["range"]
        asked[rng] = asked.get(rng, 0) + 1
        if rng.startswith("bytes=1000-") and asked[rng] <= fail["times"]:
            if fail["how"] == "drop":
                raise httpx.RemoteProtocolError("peer closed connection without sending complete message body")
            return httpx.Response(int(fail["how"]), content=b"<Error>SlowDown</Error>")
        return fake.handle(request)

    store = S3Store("outputs", "", endpoint="http://s3.test", access_key="key", secret_key="s",
                    transport=httpx.MockTransport(flaky), part_bytes=1000)
    data = os.urandom(3500)
    name, src = content_named(tmp_path, data)
    store.put(f"wf/n/{name}", src)
    out = tmp_path / "out" / name
    for how in ("drop", "503"):
        asked.clear()
        fail.update(how=how, times=2)
        assert store.fetch(f"wf/n/{name}", out)
        assert out.read_bytes() == data
        assert asked["bytes=1000-1999"] == 3 and asked["bytes=0-999"] == 1
        out.unlink()
    # Still failing on the last ask: the download fails, naming the part.
    asked.clear()
    fail.update(how="drop", times=3)
    with pytest.raises(artifacts.ArtifactStoreError, match=r"bytes 1000-1999: RemoteProtocolError: .*asked 3 times"):
        store.fetch(f"wf/n/{name}", out)
    assert list(out.parent.iterdir()) == []
    # A 4xx is an answer, not a hiccup: not asked again.
    asked.clear()
    fail.update(how="403", times=1)
    with pytest.raises(artifacts.ArtifactStoreError, match="bytes 1000-1999 -> 403"):
        store.fetch(f"wf/n/{name}", out)
    assert asked["bytes=1000-1999"] == 1
    assert list(out.parent.iterdir()) == []


def exported_names(blob: bytes) -> list[str]:
    with tarfile.open(fileobj=io.BytesIO(blob), mode="r:gz") as tar:
        return tar.getnames()


def test_outputs_live_in_the_store_not_the_export(tmp_path, s3):
    with TestClient(create_hub_app(tmp_path / "hub", template(tmp_path))) as hub:
        hub.post("/api/projects", json={"id": "wf", "template": "dated"})
        hub.post("/p/wf/api/run", json={"params": {"as_of": "2026-03-02"}})
        wait_idle(hub)
        [key] = s3.objects
        assert key.startswith("wf-tests/wf/prices/") and key.endswith(".parquet")
        names = exported_names(hub.get("/api/hub/export").content)
        assert "wf/nodes/prices.py" in names and "wf/.exuvia/exuvia.db" in names
        assert not any("/artifacts/" in n for n in names)
        blob = hub.get("/api/hub/export").content

    # A fresh disk: the restored project reads its output back from the store.
    with TestClient(create_hub_app(tmp_path / "elsewhere")) as fresh:
        assert fresh.post("/api/hub/import", content=blob).json()["projects"] == ["wf"]
        assert not (tmp_path / "elsewhere" / "wf" / ".exuvia" / "artifacts").exists()
        assert fresh.get("/p/wf/api/project", params=AS_OF).json()["nodes"][0]["state"] == "fresh"
        assert fresh.get("/p/wf/api/nodes/prices/data", params=AS_OF).json()["rows"] == [["2026-03-02", 2]]
        assert any(p.suffix == ".parquet" for p in (tmp_path / "elsewhere" / "wf").rglob("*"))

        # Deleting the workflow deletes its objects too.
        assert fresh.delete("/api/projects/wf").json() == {"ok": True}
        assert s3.objects == {}


def test_outputs_made_before_the_store_are_uploaded_later(tmp_path, s3):
    s3.fail_puts = True  # as if the store were down (or not configured yet)
    with TestClient(create_hub_app(tmp_path / "hub", template(tmp_path))) as hub:
        hub.post("/api/projects", json={"id": "wf", "template": "dated"})
        hub.post("/p/wf/api/run", json={"params": {"as_of": "2026-03-02"}})
        wait_idle(hub)
        assert s3.objects == {}
        names = exported_names(hub.get("/api/hub/export").content)
        assert any("/artifacts/prices/" in n for n in names)  # still carried: nothing lost
        blob = hub.get("/api/hub/export").content

    s3.fail_puts = False
    with TestClient(create_hub_app(tmp_path / "elsewhere")) as fresh:
        fresh.post("/api/hub/import", content=blob)
        v0 = fresh.get("/api/hub/state").json()["version"]
        fresh.get("/p/wf/api/project")  # loading the project starts its sync
        # The sync runs in the background and bumps the version once it has
        # uploaded everything (the hub is not "busy" meanwhile): wait for that.
        deadline = time.time() + 30
        while fresh.get("/api/hub/state").json()["version"] == v0 and time.time() < deadline:
            time.sleep(0.05)
        assert fresh.get("/api/hub/state").json()["version"] > v0  # the host saves the slimmer export
        assert len(s3.objects) == 1
        assert not any("/artifacts/" in n for n in exported_names(fresh.get("/api/hub/export").content))


def test_missing_local_copy_is_downloaded_for_downstream_runs(tmp_path, s3):
    root = tmp_path / "hub"
    with TestClient(create_hub_app(root, template(tmp_path))) as hub:
        hub.post("/api/projects", json={"id": "wf", "template": "dated"})
        hub.put("/p/wf/api/nodes/doubled", json={"source": "select px * 2 as px2 from prices\n", "kind": "sql"})
        hub.post("/p/wf/api/run", json={"params": {"as_of": "2026-03-02"}})
        wait_idle(hub)
        assert len(s3.objects) == 2
        shutil.rmtree(root / "wf" / ".exuvia" / "artifacts")  # a cold cache
        r = hub.post("/p/wf/api/nodes/doubled/run", json={"params": {"as_of": "2026-03-02"}, "force": True})
        assert r.status_code == 200
        wait_idle(hub)
        assert hub.get("/p/wf/api/nodes/doubled/data", params=AS_OF).json()["rows"] == [[4]]
        assert any(Path(p).parts[-2] == "prices" for p in (root / "wf" / ".exuvia" / "artifacts").rglob("*.parquet"))


def test_partitioned_chunks_live_in_the_store(tmp_path, s3):
    """Each chunk of a partitioned output is uploaded under the same keys
    as any output, and a cold cache downloads what a read needs."""
    import asyncio

    from exuvia.workspace import Workspace

    root = tmp_path / "proj"
    (root / "nodes").mkdir(parents=True)
    (root / "nodes" / "daily.py").write_text(
        "import exuvia\n\n\n@exuvia.node(partition_by='d')\ndef daily():\n    import pandas as pd\n"
        "    n = len(exuvia.partitions())\n    return pd.DataFrame({'d': [f'2026-01-0{n + 1}'], 'v': [n]})\n",
        encoding="utf-8",
    )
    ws = Workspace(root)

    async def go():
        ws.bus.bind(asyncio.get_running_loop())
        for _ in range(3):
            finals = await ws.run(["daily"], force={"daily"})
            assert finals["daily"]["status"] == "success", finals["daily"]["error"]

    asyncio.run(go())
    files = ws.partitions_of("daily")["files"]
    assert len(files) == 3
    assert {f"proj/daily/{f['artifact_id']}.parquet" for f in files} <= {k.removeprefix("wf-tests/") for k in s3.objects}
    assert ws.store.unstored_outputs() == []
    shutil.rmtree(root / ".exuvia" / "artifacts")  # a cold cache
    assert ws.query("select sum(v) from daily")["rows"] == [[3]]


# -- EXUVIA_ARTIFACT_CACHE_MB: the local cache's size ----------------------------


def output(root, rel, size, age_s):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_bytes(b"x" * size)
    t = time.time() - age_s
    os.utime(p, (t, t))
    return rel


def test_the_cache_drops_what_the_store_has_and_was_read_longest_ago(tmp_path):
    old = output(tmp_path, ".exuvia/artifacts/a/old.parquet", 400, 3600 * 5)
    older = output(tmp_path, ".exuvia/artifacts/a/older.parquet", 400, 3600 * 9)
    recent = output(tmp_path, ".exuvia/artifacts/b/recent.parquet", 400, 3600)
    local_only = output(tmp_path, ".exuvia/artifacts/b/unstored.parquet", 400, 3600 * 24)
    just_read = output(tmp_path, ".exuvia/artifacts/c/just-read.parquet", 400, 60)
    stored = {old, older, recent, just_read}

    # 2000 bytes held, 1200 allowed: the two read longest ago go, oldest first.
    assert artifacts.trim_cache(tmp_path, stored, 1200) == (2, 800)
    assert not (tmp_path / older).exists() and not (tmp_path / old).exists()
    assert (tmp_path / recent).exists()

    # However small the limit, a file only on this disk stays (it is the only
    # copy), and so does one read moments ago (a run may be opening it).
    assert artifacts.trim_cache(tmp_path, stored, 0) == (1, 400)
    assert (tmp_path / local_only).exists() and (tmp_path / just_read).exists()
    assert not (tmp_path / recent).exists()

    # Within the limit, nothing goes.
    assert artifacts.trim_cache(tmp_path, stored | {local_only}, 10_000) == (0, 0)


def test_the_cache_limit_needs_a_remote_store(monkeypatch, s3):
    monkeypatch.setenv("EXUVIA_ARTIFACT_CACHE_MB", "1.5")
    assert artifacts.cache_limit() == 1572864
    monkeypatch.setenv("EXUVIA_ARTIFACT_CACHE_MB", "lots")
    with pytest.raises(ValueError, match="EXUVIA_ARTIFACT_CACHE_MB"):
        artifacts.cache_limit()
    # The local folder is the only copy without a store: nothing may go.
    monkeypatch.setenv("EXUVIA_ARTIFACT_CACHE_MB", "0")
    set_artifact_store(None)
    monkeypatch.delenv("EXUVIA_ARTIFACT_STORE")
    assert artifacts.cache_limit() is None


def test_a_trimmed_output_is_downloaded_again_when_read(tmp_path, s3, monkeypatch):
    root = tmp_path / "hub"
    with TestClient(create_hub_app(root, template(tmp_path))) as hub:
        hub.post("/api/projects", json={"id": "wf", "template": "dated"})
        hub.post("/p/wf/api/run", json={"params": {"as_of": "2026-03-02"}})
        wait_idle(hub)
        assert len(s3.objects) == 1
        project = root / "wf"
        files = list((project / ".exuvia" / "artifacts").rglob("*.parquet"))
        assert files
        for f in files:  # read long ago
            os.utime(f, (time.time() - 3600, time.time() - 3600))
        monkeypatch.setenv("EXUVIA_ARTIFACT_CACHE_MB", "0")
        removed, _ = hub.app.state.hub._ctxs["wf"].ws.trim_cache()
        assert removed == len(files)
        assert not any(f.exists() for f in files)
        # The next read fetches it from the bucket, as a fresh container does.
        assert hub.get("/p/wf/api/nodes/prices/data", params=AS_OF).json()["rows"]
        assert all(f.exists() for f in files)
