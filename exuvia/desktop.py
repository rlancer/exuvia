"""``exuvia runner``: run ``runs_on`` nodes on this machine (the runner's half).

    exuvia runner --url https://hub.example.com --label desk

signs in with ``EXUVIA_API_TOKEN`` (your own agent token from the
workbench's account menu), long-polls the hub for runs of nodes marked
``runs_on="desk"`` in projects you can edit, runs each one here with
the usual subprocess runner, streams its log back and uploads its output,
which the hub checks by hash. Only outbound HTTPS: nothing has to reach
this machine. See runners.py for the hub's half.

Code approval. Anyone who can edit a project (its agent included) could
otherwise run code on this machine. So the runner runs only code you have
approved here: a node's file, the ``lib/`` files it imports and the
project's ``pyproject.toml``, ``uv.lock`` and ``exuvia.json``, by their
hash. New or changed code shows its diff from the last version you
approved and waits for a yes when the runner runs in a terminal; run in the
background, it fails the run, keeps the code under ``pending/`` and
``exuvia runner approve`` shows and approves it. Approvals live on this
machine only (``EXUVIA_RUNNER_HOME``, default ``~/.exuvia/runner``): the hub
can't grant one.

Inputs. A node may read small JSON outputs of other nodes, which come with
its run and are checked by hash. Approval covers the code and not what the
inputs hold, so asking for it names them.

Packages: the project's ``pyproject.toml`` is installed here (``uv``) into
the runner's own store, as the hub's installer does.
"""

from __future__ import annotations

import difflib
import hashlib
import json
import os
import re
import shutil
import socket
import sys
import threading
import time
from pathlib import Path, PurePosixPath
from typing import Any, Callable
from urllib.parse import urlsplit, urlunsplit

from . import saved_rows
from .runners import InputError, files_hash, unpack_inputs
from .terminal import is_terminal

LOG_EVERY_S = 1.0  # how often buffered log text goes to the hub
HEARTBEAT_S = 10.0  # at most this long between two calls while a run is held


class RunnerStop(Exception):
    """The runner can't go on (bad address, refused token): the message says why."""


def home() -> Path:
    return Path(os.environ.get("EXUVIA_RUNNER_HOME") or Path.home() / ".exuvia" / "runner")


def hub_url(url: str) -> str:
    """The hub's address from a project's (``<hub>/p/<project>``) or the hub's own."""
    parts = urlsplit(url.strip())
    path = re.sub(r"/p/[^/]+(/.*)?$", "", parts.path).rstrip("/")
    return urlunsplit((parts.scheme, parts.netloc, path, "", ""))


# -- approvals ----------------------------------------------------------------------
class Approvals:
    """The code this machine's owner has approved for runners here, by
    (hub, project, node): the hashes approved and the last approved files
    (to show what changed). ``pending/`` holds code a run brought that
    nobody has approved yet."""

    def __init__(self, folder: Path):
        self.folder = folder
        self.file = folder / "approved.json"
        self.pending_dir = folder / "pending"

    @staticmethod
    def key(where: str, project: str, node: str) -> str:
        return f"{where}|{project}|{node}"

    def _read(self) -> dict[str, Any]:
        try:
            return json.loads(self.file.read_text(encoding="utf-8"))
        except (FileNotFoundError, ValueError):
            return {}

    def is_approved(self, key: str, code: str) -> bool:
        return code in self._read().get(key, {}).get("hashes", [])

    def last(self, key: str) -> dict[str, str] | None:
        return self._read().get(key, {}).get("files")

    def approve(self, key: str, files: dict[str, str]) -> None:
        data = self._read()
        entry = data.setdefault(key, {"hashes": []})
        code = files_hash(files)
        if code not in entry["hashes"]:
            entry["hashes"].append(code)
        entry["files"] = files
        self.folder.mkdir(parents=True, exist_ok=True)
        tmp = self.file.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, indent=1), encoding="utf-8")
        os.replace(tmp, self.file)
        self._pending_file(key, code).unlink(missing_ok=True)

    def _pending_file(self, key: str, code: str) -> Path:
        return self.pending_dir / f"{hashlib.sha256(key.encode()).hexdigest()[:12]}-{code[:12]}.json"

    def add_pending(self, key: str, files: dict[str, str], inputs: list[str] | None = None) -> Path:
        path = self._pending_file(key, files_hash(files))
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps({"key": key, "files": files, "inputs": inputs or [], "at": time.time()}), encoding="utf-8")
        return path

    def pending(self) -> list[tuple[Path, dict[str, Any]]]:
        out = []
        for p in sorted(self.pending_dir.glob("*.json")) if self.pending_dir.is_dir() else []:
            try:
                out.append((p, json.loads(p.read_text(encoding="utf-8"))))
            except ValueError:
                continue
        return out


def diff(old: dict[str, str] | None, new: dict[str, str]) -> str:
    """What changed from the last approved files: a unified diff per file."""
    old = old or {}
    out: list[str] = []
    for path in sorted(set(old) | set(new)):
        a, b = old.get(path), new.get(path)
        if a == b:
            continue
        out += difflib.unified_diff(
            (a or "").splitlines(keepends=True), (b or "").splitlines(keepends=True),
            fromfile=f"a/{path}" if a is not None else "/dev/null", tofile=f"b/{path}" if b is not None else "/dev/null",
        )
        if out and not out[-1].endswith("\n"):
            out[-1] += "\n"
    return "".join(out)


def describe_key(key: str) -> str:
    where, project, node = key.split("|", 2)
    return f"node {node}" + (f" of project {project}" if project else "") + f" on {where}"


def input_note(inputs: list[str]) -> str:
    """What approving code that reads other nodes' outputs lets in."""
    return (
        f"It is sent the output of {', '.join(inputs)} each time it runs. Approving covers this code, not what those "
        "hold: whoever can change them decides what it works on here, without you being asked again.\n"
    )


def ask(prompt: str) -> bool:
    try:
        return input(prompt).strip().lower() in ("y", "yes")
    except EOFError:
        return False


def approve_pending(approvals: Approvals, out: Callable[[str], None] = print, confirm: Callable[[str], bool] = ask) -> int:
    """``exuvia runner approve``: show each piece of pending code with its
    diff and approve it on a yes (a no drops it). Returns how many were approved."""
    items = approvals.pending()
    if not items:
        out("nothing waits for approval")
        return 0
    done = 0
    for path, item in items:
        key, files = item["key"], item["files"]
        out(f"\n{describe_key(key)} wants to run this code here:\n")
        out(diff(approvals.last(key), files) or "(the same files as one approved before)")
        if item.get("inputs"):
            out(input_note(item["inputs"]))
        if confirm("Approve it, so runners on this machine run it? [y/N] "):
            approvals.approve(key, files)
            done += 1
        else:
            path.unlink(missing_ok=True)
    return done


# -- the runner ----------------------------------------------------------------------
def _safe(rel: str) -> bool:
    p = PurePosixPath(rel)
    return bool(rel) and not p.is_absolute() and ".." not in p.parts and "\\" not in rel and ":" not in rel


class DesktopRunner:
    """Takes runs from the hub at ``url`` for nodes with one of ``labels``
    and runs them here, one at a time."""

    def __init__(
        self,
        url: str,
        labels: list[str],
        *,
        name: str | None = None,
        folder: Path | None = None,
        allow_http: bool = False,
        token: Any = None,
        interactive: bool | None = None,
        log: Callable[[str], None] = print,
        confirm: Callable[[str], bool] = ask,
    ):
        import httpx

        from . import __version__
        from .executor import LocalExecutor
        from .remote import FROM_ENV, connect

        if not labels:
            raise RunnerStop("give at least one --label: the runs_on value of the nodes this runner runs")
        self.folder = folder or home()
        self.name = (name or socket.gethostname() or "runner").strip()[:100]
        self.labels = sorted(set(labels))
        self.version = __version__
        try:
            self.http = connect(
                hub_url(url), allow_http, origin="runner", token=FROM_ENV if token is None else token,
                timeout=httpx.Timeout(60.0, read=60.0),
            )
        except ValueError as e:
            raise RunnerStop(str(e)) from None
        self.http.headers["X-Exuvia-Runner"] = self.name
        self.where = self.http.where
        self.approvals = Approvals(self.folder)
        self.interactive = is_terminal(sys.stdin) and is_terminal(sys.stdout) if interactive is None else interactive
        self.out = log
        self.confirm = confirm
        (self.folder / "work").mkdir(parents=True, exist_ok=True)
        self.executor = LocalExecutor(self.folder / "work", workers=1, packages_dir=self.folder / "packages")
        self._started = False

    def close(self) -> None:
        if self._started:
            self.executor.close()
        self.http.close()

    def _call(self, method: str, path: str, **kw: Any) -> Any:
        from .remote import Unreachable, auth_error

        try:
            r = self.http.request(method, path, **kw)
        except Unreachable as e:
            raise ConnectionError(str(e)) from e
        if r.status_code == 401:
            raise RunnerStop(
                auth_error(
                    self.where,
                    r,
                    hint="set EXUVIA_API_TOKEN to your own agent token from the workbench's account menu",
                )
            )
        if r.status_code == 404 and path.endswith("/claim"):
            raise RunnerStop(f"{self.where} has no runners endpoint: is it an exuvia hub, and new enough?")
        return r

    def claim(self, wait: float = 25.0) -> dict[str, Any] | None:
        r = self._call(
            "POST", "/api/runners/claim",
            json={"labels": self.labels, "name": self.name, "version": self.version, "wait": wait, "inputs": True},
        )
        if r.status_code >= 400:
            raise RunnerStop(f"{self.where} refused the runner: {r.text[:500]}")
        return r.json().get("job")

    def run_once(self, wait: float = 25.0) -> dict[str, Any] | None:
        """Claim one run (waiting up to ``wait`` seconds for one) and run it.
        Returns the result sent back, or None when no run came."""
        job = self.claim(wait)
        if job is None:
            return None
        return self.handle(job)

    def run_forever(self) -> None:
        self.out(f"runner {self.name} on {self.where}, for nodes with runs_on {', '.join(self.labels)}; Ctrl-C stops it")
        backoff = 2.0
        while True:
            try:
                self.run_once()
                backoff = 2.0
            except ConnectionError as e:
                self.out(f"{e}; trying again in {backoff:g}s")
                time.sleep(backoff)
                backoff = min(backoff * 2, 60.0)

    # -- one run --------------------------------------------------------------------
    def handle(self, job: dict[str, Any]) -> dict[str, Any]:
        jid, token, node = job["id"], job["token"], job["node"]
        files: dict[str, str] = job.get("files") or {}
        what = f"{node}" + (f" ({job['project']})" if job.get("project") else "")
        self.out(f"run {jid}: {what}")
        beat = _Heartbeat(self, jid, token)
        beat.start()
        try:
            result = self._run(job, files, beat)
        except Exception as e:  # noqa: BLE001 - anything that went wrong here is the run's failure, said to the hub
            result = {"ok": False, "error": f"the runner {self.name} failed: {type(e).__name__}: {e}"}
        beat.stop()
        if beat.gone.is_set():
            self.out(f"run {jid}: cancelled on the hub")
            return {"ok": False, "error": "cancelled"}
        output = result.pop("_output", None)
        for name in result.get("saved") or []:  # sent also for a run that failed: its next one starts from them
            path = self._out_dir(job) / saved_rows.FOLDER / name
            with open(path, "rb") as f:
                digest = hashlib.file_digest(f, "sha256").hexdigest()
                f.seek(0)
                r = self._call("PUT", f"/api/runners/jobs/{jid}/saved/{name}", params={"token": token, "sha256": digest}, content=f)
            if r.status_code >= 400:
                why = "it is older than this runner" if r.status_code in (404, 405) else r.text[:300]
                self.out(f"run {jid}: the hub did not keep the rows the node saved: {why}")
                if result.get("ok"):
                    output, result = None, {"ok": False, "error": f"the hub did not keep the rows the node saved: {why}"}
                result["saved"] = []
                break
        for sf in result.get("source_files") or []:
            with open(self._out_dir(job) / "files" / sf["local_name"], "rb") as f:
                r = self._call("PUT", f"/api/runners/jobs/{jid}/files/{sf['local_name']}", params={"token": token}, content=f)
            if r.status_code >= 400:
                why = "it is older than this runner" if r.status_code in (404, 405) else r.text[:300]
                output, result = None, {"ok": False, "error": f"the hub did not keep the attached file {sf['filename']}: {why}"}
                break
        if output is not None:
            from .executor import pack_manifest_bundle
            from .runner import is_manifest

            upload_path = Path(output)
            headers: dict[str, str] = {}
            bundle_tmp: Path | None = None
            try:
                if result.get("kind") == "multi" and is_manifest(output):
                    bundle_tmp = upload_path.parent / f".runner-{jid}.bundle.zip"
                    upload_path = pack_manifest_bundle(upload_path, bundle_tmp)
                    headers["X-Exuvia-Format"] = "manifest-bundle"
                with open(upload_path, "rb") as f:
                    r = self._call(
                        "PUT", f"/api/runners/jobs/{jid}/output",
                        params={"token": token, "kind": result["kind"], "artifact_id": result["artifact_id"]},
                        headers=headers or None,
                        content=f,
                    )
            finally:
                if bundle_tmp is not None:
                    bundle_tmp.unlink(missing_ok=True)
            if r.status_code >= 400:
                result = {"ok": False, "error": f"the hub did not keep the output: {r.text[:300]}"}
        r = self._call("POST", f"/api/runners/jobs/{jid}/result", json={"token": token, "result": result})
        if r.status_code >= 400 and r.status_code != 410:
            self.out(f"run {jid}: the hub refused the result: {r.text[:300]}")
        self.out(f"run {jid}: " + ("done" if result.get("ok") else f"failed: {result.get('error')}"))
        return result

    def _out_dir(self, job: dict[str, Any]) -> Path:
        """Where a run of the job's project leaves its output here."""
        name = hashlib.sha256(f"{self.where}|{job.get('project')}".encode()).hexdigest()[:16]
        return self.folder / "projects" / name / "out"

    def _run(self, job: dict[str, Any], files: dict[str, str], beat: "_Heartbeat") -> dict[str, Any]:
        from .executor import ExecRequest

        bad = [p for p in files if not _safe(p)]
        if bad or job.get("path") not in files:
            return {"ok": False, "error": f"the run's files are not ones a project has: {bad[:3] or job.get('path')}"}
        packed: dict[str, dict[str, Any]] = job.get("inputs") or {}
        key = self.approvals.key(self.where, job.get("project") or "", job["node"])
        if not self.approvals.is_approved(key, files_hash(files)):  # the hash of what came, worked out here
            if not self._approve(key, files, list(packed)):
                return {"ok": False, "error": self._not_approved(key)}
        if beat.gone.is_set():
            return {"ok": False, "error": "cancelled"}
        out_dir = self._out_dir(job)
        root = out_dir.parent
        code = root / "code"
        shutil.rmtree(code, ignore_errors=True)
        for rel, text in files.items():
            p = code / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text, encoding="utf-8")
        (code / "nodes").mkdir(exist_ok=True)
        shutil.rmtree(out_dir, ignore_errors=True)
        in_dir = root / "in"
        shutil.rmtree(in_dir, ignore_errors=True)
        try:
            try:
                inputs = unpack_inputs(packed, in_dir)
            except InputError as e:
                return {"ok": False, "error": str(e)}
            raw_input_files = job.get("input_files") or {}
            input_files: dict[str, dict[str, Any]] = {}
            if raw_input_files:
                if not isinstance(raw_input_files, dict):
                    return {"ok": False, "error": "invalid input_files metadata from hub"}
                in_files_dir = in_dir / "files"
                in_files_dir.mkdir(parents=True, exist_ok=True)
                jid, token = job["id"], job["token"]
                for fid, meta in raw_input_files.items():
                    if not isinstance(fid, str) or not re.fullmatch(r"exf_[0-9a-f]{16}", fid) or not isinstance(meta, dict):
                        return {"ok": False, "error": f"invalid input file metadata from hub: {fid!r}"}
                    expected_sha = meta.get("sha256")
                    if not isinstance(expected_sha, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha):
                        return {"ok": False, "error": f"input file {fid} is missing a valid sha256"}
                    r = self._call("GET", f"/api/runners/jobs/{jid}/input-files/{fid}", params={"token": token})
                    if r.status_code >= 400:
                        return {"ok": False, "error": f"could not download input file {fid}: {r.text[:300]}"}
                    data = r.content
                    if hashlib.sha256(data).hexdigest() != expected_sha:
                        return {"ok": False, "error": f"the input file {fid} doesn't match its sha256: it was not used"}
                    dest = in_files_dir / fid
                    dest.write_bytes(data)
                    input_files[fid] = {
                        **{k: v for k, v in meta.items() if k != "path"},
                        "path": str(dest),
                    }
            if not self._started:
                self.executor.start()
                self._started = True
            req = ExecRequest(
                run_id=job["id"],
                node=job["node"],
                kind=job["kind"],
                path=job["path"],
                root=code,
                out_dir=out_dir,
                inputs=inputs,
                input_files=input_files,
                code=str(job.get("code") or "") or None,
                params=job.get("params") or {},
                env=job.get("env") or {},
                partition_by=job.get("partition_by"),
                merge=job.get("merge") is True,
                partitions=job.get("partitions") or [],
                state=job.get("state") if isinstance(job.get("state"), dict) else {},
                timeout=job.get("timeout"),
                memory_mb=job.get("memory_mb"),
                cpu_seconds=job.get("cpu_seconds"),
                cancelled=beat.gone.is_set,
                on_progress=beat.progress,
            )
            beat.cancel = lambda: self.executor.cancel(job["id"])
            res = self.executor.execute(req, beat.write)
        finally:  # what other nodes hold is not kept on this machine
            shutil.rmtree(in_dir, ignore_errors=True)
        result: dict[str, Any] = {
            "ok": res.ok, "error": res.error, "kind": res.kind, "artifact_id": res.artifact_id,
            "rows": res.rows, "schema": res.schema, "posts": res.posts,
            "emails": res.emails, "state": res.state, "saved": res.saved,
        }
        if res.ok and res.source_files:
            result["source_files"] = res.source_files
        if res.ok and res.drop_partitions:
            result["drop_partitions"] = res.drop_partitions
        if res.ok and res.kind not in (None, "none") and res.artifact_path:
            result["_output"] = res.artifact_path
        return result

    def _approve(self, key: str, files: dict[str, str], inputs: list[str]) -> bool:
        if not self.interactive:
            self.approvals.add_pending(key, files, inputs)
            return False
        self.out(f"\n{describe_key(key)} wants to run this code here:\n")
        self.out(diff(self.approvals.last(key), files) or "(the same files as one approved before)")
        if inputs:
            self.out(input_note(inputs))
        if not self.confirm("Run it on this machine, now and whenever it is this code again? [y/N] "):
            return False
        self.approvals.approve(key, files)
        return True

    def _not_approved(self, key: str) -> str:
        if self.interactive:
            return f"its code was not approved on the runner {self.name}"
        return (
            f"its code is new or changed since it was last approved on the runner {self.name}: "
            "its owner approves it there with `exuvia runner approve`, then runs it again"
        )


PROGRESS_EVERY_S = 0.25  # how often buffered progress goes to the hub


class _Heartbeat:
    """Sends a held run's log text and latest progress to the hub, and a
    heartbeat at least every HEARTBEAT_S; sets ``gone`` (and calls ``cancel``)
    once the hub says the run is no longer this runner's."""

    def __init__(self, runner: DesktopRunner, jid: str, token: str):
        self.runner, self.jid, self.token = runner, jid, token
        self.gone = threading.Event()
        self.cancel: Callable[[], Any] = lambda: None
        self._buf: list[str] = []
        self._progress: dict[str, Any] | None = None
        self._progress_dirty = False
        self._lock = threading.Lock()
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._loop, daemon=True)

    def write(self, text: str) -> None:
        with self._lock:
            self._buf.append(text)

    def progress(self, payload: dict[str, Any]) -> None:
        with self._lock:
            self._progress = dict(payload)
            self._progress_dirty = True

    def start(self) -> None:
        self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        self._thread.join()
        self._send()

    def _loop(self) -> None:
        last = 0.0
        last_log = 0.0
        while not self._stop.wait(PROGRESS_EVERY_S):
            now = time.monotonic()
            with self._lock:
                has_log = bool(self._buf)
                has_progress = self._progress_dirty
            if has_progress or (has_log and now - last_log >= LOG_EVERY_S) or now - last >= HEARTBEAT_S:
                self._send()
                last = time.monotonic()
                if has_log:
                    last_log = last

    def _send(self) -> None:
        if self.gone.is_set():
            return
        with self._lock:
            text, self._buf = "".join(self._buf), []
            progress = self._progress if self._progress_dirty else None
            self._progress_dirty = False
        body: dict[str, Any] = {"token": self.token, "text": text}
        if progress is not None:
            body["progress"] = progress
        try:
            r = self.runner._call("POST", f"/api/runners/jobs/{self.jid}/log", json=body)
        except (ConnectionError, RunnerStop):
            with self._lock:  # keep it for the next try
                self._buf.insert(0, text)
                if progress is not None and not self._progress_dirty:
                    self._progress = progress
                    self._progress_dirty = True
            return
        if r.status_code in (403, 410):
            self.gone.set()
            self.cancel()
