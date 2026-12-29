"""Copying a project to another hub: an export archive, a link to download
it, and making a project from one (``Hub.import_archive``).

An export is a .zip whose one top folder holds the project's files and
``exuvia-export.json``, the manifest. It comes in two tiers:

* ``code``: what the code download holds (``exports.code_files``): nodes,
  ``lib/`` helpers, views, docs, ``exuvia.json`` (stages, parameters,
  settings), ``pyproject.toml`` and ``uv.lock``. Anyone who can edit the
  project makes one. The workbench's code download is the same archive.
* ``full``: the code, plus the project's records (code revisions and tags,
  run history, the timeline, what nodes keep between runs, partitioned
  outputs' manifests) in ``exuvia-records.db``, every output a successful run
  recorded, and who the project is shared with, by email. Only a hub admin
  makes one, and only an admin imports one: outputs can hold data a node
  fetched with a secret.

Neither carries a variable's value. The manifest names each variable (and
whether it is a secret, a plain value, or came from the project's group or
the hub), and the project made from it asks for each again in its
Environment, as a fork does. Nor run logs' secrets: there are none to carry,
as runs never see a value in their log (envvars.Redactor). Agent
conversations, the failure webhook, the group, share links and the
destinations' publish records stay behind.

A download link (``link_token``) is a Fernet token made with a key derived
from the hub's secrets key, so every replica of the hub accepts it and
nothing is stored: it names the project, the tier, who made it and the code
revision it was made at, and lasts ``LINK_TTL_S``. It can be used more than
once in that time (a retry works), and refuses once the project's code has
changed since (make a new link). The archive is built when the link is used.

A hub that fetches a link (``create_project`` with ``from_export``) checks
every address it is sent to, redirects included, as it checks an outside MCP
server's (agent_mcp.check_reachable): no private, loopback or link-local
address unless the hub has no sign-in or ``EXUVIA_IMPORT_PRIVATE=1``. What it
reads, or is sent, is capped at ``EXUVIA_IMPORT_MAX_MB`` for a code export
and ``EXUVIA_IMPORT_FULL_MAX_MB`` for a full one, counted as it streams.

Reading an archive (``read_archive``) refuses anything but what an export
holds: entries outside its one top folder, absolute paths, ``..``, links,
and, for each tier, files an export of that tier would not have.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import sqlite3
import stat
import tempfile
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Callable
from urllib.parse import urljoin, urlsplit

MANIFEST = "exuvia-export.json"
RECORDS = "exuvia-records.db"
FORMAT = 1
TIERS = ("code", "full")
LINK_TTL_S = 600
LINK_PREFIX = "/api/exports/"
ARTIFACTS_DIR = ".exuvia/artifacts/"
# The records a full export carries, with the project column left empty.
# Left out: env_vars (names only), agent_sessions (conversations), schedules
# and schedule_state (every schedule starts paused, from now),
# stored_artifacts (the remote store's bookkeeping: the outputs travel in
# the archive), published and publish_status (what the original wrote to
# its destinations).
RECORD_TABLES = (
    "runs", "code_blobs", "code_revisions", "code_tags", "output_partitions", "output_files", "node_state", "posts",
    "retention_audits", "source_files", "table_rows", "table_saves", "table_changes",
)
MAX_ENTRIES = 100_000
CODE_MAX_MB_ENV = "EXUVIA_IMPORT_MAX_MB"
FULL_MAX_MB_ENV = "EXUVIA_IMPORT_FULL_MAX_MB"
PRIVATE_ENV = "EXUVIA_IMPORT_PRIVATE"
FETCH_TIMEOUT_S = 60.0
# What from_export may name, and every redirect on the way: an export link
# (``<hub>[/<prefix>]/api/exports/<token>``), never any other page.
_TOKEN = re.compile(r"[A-Za-z0-9_=-]+")
_SEGMENT = re.compile(r"[A-Za-z0-9._~-]+")


def is_link_path(path: str) -> bool:
    """Whether ``path`` is an export link's: ``[/<prefix>...]/api/exports/<token>``."""
    if len(path) > 4096 or not path.startswith("/"):
        return False
    parts = path[1:].split("/")
    if len(parts) < 3 or parts[-3:-1] != ["api", "exports"] or not _TOKEN.fullmatch(parts[-1]):
        return False
    return all(_SEGMENT.fullmatch(seg) and seg not in (".", "..") for seg in parts[:-3])
MAX_REDIRECTS = 5


class TransferError(ValueError):
    """An archive or link that cannot be used; ``status`` is the HTTP status to answer with."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def _mb(env: str, default: int) -> int:
    raw = os.environ.get(env, "").strip()
    if not raw:
        return default * 1024 * 1024
    try:
        value = float(raw)
    except ValueError:
        raise ValueError(f"{env} must be a number of megabytes, not {raw!r}") from None
    return max(1, int(value * 1024 * 1024))


def max_bytes(tier: str) -> int:
    """The largest archive of ``tier`` a hub takes in."""
    return _mb(FULL_MAX_MB_ENV, 4096) if tier == "full" else _mb(CODE_MAX_MB_ENV, 100)


def private_allowed(auth_method: str) -> bool:
    """Whether ``from_export`` may name a private address: on a hub with no
    sign-in, or with ``EXUVIA_IMPORT_PRIVATE=1``."""
    flag = os.environ.get(PRIVATE_ENV, "").strip().lower() in ("1", "true", "yes", "on")
    return flag or auth_method == "none"


# -- the manifest -------------------------------------------------------------------
def env_entries(ws: Any) -> list[dict[str, str]]:
    """Every variable the project's runs get, by name and kind (secret,
    plain, group or hub): what the manifest says a copy needs. Never a value."""
    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for r in ws.store.env_vars():
        out.append({"name": r["name"], "kind": "secret" if r["secret"] else "plain"})
        seen.add(r["name"])
    _, inherited = ws.inherited_vars()
    for v in inherited:
        if not v["overridden"] and v["name"] not in seen:
            out.append({"name": v["name"], "kind": v["source"]})
            seen.add(v["name"])
    return out


def manifest(ws: Any, tier: str, *, project_id: str, hub_url: str | None, revision: str | None) -> dict[str, Any]:
    from . import __version__

    graph = ws.graph
    return {
        "format": FORMAT,
        "tier": tier,
        "exuvia": __version__,
        "created_at": time.time(),
        "source": {"hub": hub_url, "project": project_id, "name": ws.project.name, "revision": revision},
        "env": env_entries(ws),
        "scheduled": sorted(n.name for n in graph.nodes.values() if n.schedule and not n.parse_error),
    }


def latest_revision(ws: Any) -> str | None:
    latest = ws.store.code_revisions(limit=1)
    return latest[0]["id"] if latest else None


# -- building an archive ------------------------------------------------------------
def build(
    ws: Any, tier: str, *, project_id: str, hub_url: str | None = None,
    sharing: dict[str, Any] | None = None, fetch_output: Callable[[str, Path], bool] | None = None,
) -> tuple[Path, str, dict[str, Any]]:
    """Write the project's export of ``tier`` to a temporary .zip; return its
    path (the caller deletes it), the file name to save it as and its
    manifest. ``sharing`` (full only) is who it is shared with, by email;
    ``fetch_output(rel, dest)`` copies an output that is not on this disk
    (in the remote artifact store) to ``dest``, False when it can't."""
    from .exports import code_files, slug

    if tier not in TIERS:
        raise TransferError(f"tier must be one of {', '.join(TIERS)}")
    project = ws.project
    root = project.root.resolve()
    folder = slug(project.name, "project")
    fd, name = tempfile.mkstemp(prefix="exuvia-project-", suffix=".zip")
    os.close(fd)
    out = Path(name)
    try:
        with ws.editing(), zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, allowZip64=True) as zf, \
                tempfile.TemporaryDirectory(prefix="exuvia-export-") as scratch:
            revision = latest_revision(ws)
            info = manifest(ws, tier, project_id=project_id, hub_url=hub_url, revision=revision)
            for rel in dict.fromkeys(code_files(project, ws.graph)):
                path = (project.root / rel).resolve()
                # A symlink in the project must not carry a file from elsewhere into the archive.
                if path.is_file() and path.is_relative_to(root):
                    zf.write(path, f"{folder}/{rel}")
            if tier == "full":
                records = Path(scratch) / RECORDS
                outputs = dump_records(ws.store, records)
                zf.write(records, f"{folder}/{RECORDS}")
                missing: list[str] = []
                written_rels: set[str] = set()

                def add_output(rel: str) -> bytes | None:
                    if rel in written_rels:
                        return None
                    path = (project.root / rel).resolve()
                    if path.is_file() and path.is_relative_to(root):
                        zf.write(path, f"{folder}/{rel}")
                        written_rels.add(rel)
                        return path.read_bytes() if rel.endswith(".manifest.json") else None
                    got = Path(scratch) / "output"
                    if fetch_output is not None and fetch_output(rel, got):
                        zf.write(got, f"{folder}/{rel}")
                        written_rels.add(rel)
                        data = got.read_bytes() if rel.endswith(".manifest.json") else None
                        got.unlink(missing_ok=True)
                        return data
                    missing.append(rel)
                    return None

                from .runner import manifest_part_rels

                for rel in outputs:
                    raw = add_output(rel)
                    if raw is not None:
                        try:
                            m = json.loads(raw)
                        except ValueError:
                            m = None
                        for prel in manifest_part_rels(rel, m):
                            add_output(prel)
                info["outputs"] = len(outputs) - sum(1 for r in outputs if r in missing)
                info["missing_outputs"] = missing
                info["sharing"] = sharing
            zf.writestr(f"{folder}/{MANIFEST}", json.dumps(info, indent=1))
    except BaseException:
        out.unlink(missing_ok=True)
        raise
    suffix = "" if tier == "code" else "-full"
    return out, f"{folder}{suffix}.zip", info


def dump_records(store: Any, target: Path) -> list[str]:
    """The project's RECORD_TABLES rows (its scope's, from its own database
    or a shared one) as tables in a new SQLite file; returns the outputs
    they name, project-relative, each once."""
    from .store import TABLES

    con = sqlite3.connect(target)
    try:
        for table in RECORD_TABLES:
            con.execute(TABLES[table])
            for r in store.db.query(f"select * from {table} where project=?", (store.scope,)):
                r = {**r, "project": ""}
                con.execute(f"insert into {table} ({', '.join(r)}) values ({', '.join('?' * len(r))})", tuple(r.values()))
        con.commit()
        paths = [r[0] for r in con.execute(
            "select artifact_path from runs where status='success' and expired_at is null and artifact_path is not null "
            "union select file from output_files "
            "union select rel_path from source_files where expired_at is null order by 1"
        )]
        seen = set(paths)
        for (raw_si,) in con.execute(
            "select search_index from runs where status='success' and expired_at is null and search_index is not null"
        ):
            try:
                si = json.loads(raw_si) if isinstance(raw_si, str) else raw_si
            except ValueError:
                continue
            rel = si.get("rel_path") if isinstance(si, dict) else None
            if isinstance(rel, str) and rel and rel not in seen:
                seen.add(rel)
                paths.append(rel)
    finally:
        con.close()
    return sorted(p for p in paths if _output_path(p))


def _output_path(rel: str) -> bool:
    p = PurePosixPath(rel)
    return rel.startswith(ARTIFACTS_DIR) and not p.is_absolute() and ".." not in p.parts


def load_records(source: Path, store: Any) -> int:
    """Put a full export's records into a new project's (empty) store, under
    its scope. Columns the archive has that this exuvia doesn't know are
    left out; returns how many rows went in."""
    con = sqlite3.connect(source)
    con.row_factory = sqlite3.Row
    count = 0
    try:
        present = {r[0] for r in con.execute("select name from sqlite_master where type='table'")}
        with store.db.transaction():
            for table in RECORD_TABLES:
                if table not in present:
                    continue
                known = set(store.db.columns(table))
                for row in con.execute(f"select * from {table}"):
                    r = {k: row[k] for k in row.keys() if k in known}
                    if table == "runs" and r.get("search_index"):
                        try:
                            si = json.loads(r["search_index"]) if isinstance(r["search_index"], str) else r["search_index"]
                        except ValueError:
                            si = None
                        if isinstance(si, dict):
                            rel = si.get("rel_path")
                            if rel is not None and (not isinstance(rel, str) or not _output_path(rel)):
                                raise TransferError(f"the archive has an invalid search index path: {rel!r}")
                    r["project"] = store.scope
                    store.db.query(
                        f"insert into {table} ({', '.join(r)}) values ({', '.join('?' * len(r))})", tuple(r.values())
                    )
                    count += 1
    except sqlite3.DatabaseError as e:
        raise TransferError(f"the archive's records are unreadable: {e}") from e
    finally:
        con.close()
    return count


# -- reading an archive -------------------------------------------------------------
@dataclass
class Archive:
    """A checked export: its manifest, and its files by project-relative path."""

    path: Path
    manifest: dict[str, Any]
    files: dict[str, zipfile.ZipInfo]
    size: int  # uncompressed

    @property
    def tier(self) -> str:
        return str(self.manifest["tier"])

    def extract_to(self, target: Path, *, code_only: bool = False) -> None:
        """Write the project's files (not the manifest, nor the records) under
        ``target``. ``code_only``: leave the outputs out too."""
        written = 0
        with zipfile.ZipFile(self.path) as zf:
            for rel, info in self.files.items():
                if rel == RECORDS or (code_only and rel.startswith(ARTIFACTS_DIR)):
                    continue
                dest = target / rel
                dest.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(dest, "wb") as out:
                    while chunk := src.read(1 << 20):
                        written += len(chunk)
                        if written > self.size:  # the sizes in the zip's directory are not to be trusted
                            raise TransferError("the archive holds more than its directory says", 413)
                        out.write(chunk)

    def extract_records(self, dest: Path) -> bool:
        info = self.files.get(RECORDS)
        if info is None:
            return False
        written = 0
        with zipfile.ZipFile(self.path) as zf, zf.open(info) as src, open(dest, "wb") as out:
            while chunk := src.read(1 << 20):
                written += len(chunk)
                if written > self.size:
                    raise TransferError("the archive holds more than its directory says", 413)
                out.write(chunk)
        return True


def _allowed(rel: str, tier: str) -> bool:
    """Whether an export of ``tier`` would hold ``rel``: what code_files
    lists (the root files, nodes, ``lib/``, views and docs), and, in a full
    one, its records and outputs."""
    from .exports import ROOT_FILES
    from .project import ACTION_DIR, NODE_SUFFIXES, VIEW_DIR, VIEW_SUFFIXES

    p = PurePosixPath(rel)
    if rel in ROOT_FILES:
        return True
    top = p.parts[0]
    if top == "nodes":
        return len(p.parts) == 2 and p.suffix in NODE_SUFFIXES
    if top == ACTION_DIR:
        return len(p.parts) == 2 and p.suffix == ".py"
    if top == "lib":
        return p.suffix == ".py"
    if top == "docs":
        return p.suffix == ".md"
    if top == VIEW_DIR:
        return len(p.parts) >= 3 and p.suffix in VIEW_SUFFIXES
    if tier == "full":
        return rel == RECORDS or _output_path(rel)
    return False


def read_archive(path: Path, limit: int | None = None) -> Archive:
    """Check an export archive at ``path`` and read its manifest.
    TransferError says what is wrong with it."""
    try:
        zf = zipfile.ZipFile(path)
    except (zipfile.BadZipFile, OSError) as e:
        raise TransferError(f"not an exuvia export: {e}") from e
    with zf:
        infos = zf.infolist()
        if len(infos) > MAX_ENTRIES:
            raise TransferError(f"the archive has more than {MAX_ENTRIES} entries", 413)
        top: str | None = None
        entries: list[tuple[str, zipfile.ZipInfo]] = []
        for info in infos:
            name = info.filename
            p = PurePosixPath(name)
            if "\\" in name or name.startswith("/") or p.is_absolute() or ".." in p.parts or (p.parts and ":" in p.parts[0]):
                raise TransferError(f"the archive has an entry outside it: {name}")
            if stat.S_ISLNK(info.external_attr >> 16):
                raise TransferError(f"the archive has a link: {name}")
            if info.flag_bits & 0x1:
                raise TransferError(f"the archive has an encrypted entry: {name}")
            if not p.parts:
                continue
            if top is None:
                top = p.parts[0]
            elif p.parts[0] != top:
                raise TransferError("an export holds one folder, the project's: this archive has more")
            if info.is_dir() or len(p.parts) < 2:
                if not info.is_dir():
                    raise TransferError("an export holds one folder, the project's: this archive has files beside it")
                continue
            entries.append(("/".join(p.parts[1:]), info))
        found = dict(entries)
        if len(found) != len(entries):
            raise TransferError("the archive has the same file twice")
        info = found.pop(MANIFEST, None)
        if info is None:
            raise TransferError(f"not an exuvia export: it has no {MANIFEST} (the project's code download, or an export, has one)")
        if info.file_size > (1 << 20):
            raise TransferError(f"the archive's {MANIFEST} is too large", 413)
        with zf.open(info) as mf:
            raw_meta = mf.read((1 << 20) + 1)
        if len(raw_meta) > (1 << 20):
            raise TransferError(f"the archive's {MANIFEST} is too large", 413)
        try:
            meta = json.loads(raw_meta)
        except ValueError as e:
            raise TransferError(f"the archive's {MANIFEST} is not JSON: {e}") from e
    if not isinstance(meta, dict):
        raise TransferError(f"the archive's {MANIFEST} is not an object")
    fmt = meta.get("format")
    if not isinstance(fmt, int) or fmt > FORMAT or fmt < 1:
        raise TransferError(f"this export is format {fmt!r}, which this exuvia does not read (it reads {FORMAT}): update exuvia")
    tier = meta.get("tier")
    if tier not in TIERS:
        raise TransferError(f"this export's tier is {tier!r}, which this exuvia does not know")
    for rel in found:
        if not _allowed(rel, tier):
            raise TransferError(f"a {tier} export does not hold {rel}")
    if "exuvia.json" not in found:
        raise TransferError("the archive has no exuvia.json: not a project")
    size = sum(i.file_size for i in found.values())
    cap = max_bytes(tier) if limit is None else min(limit, max_bytes(tier))
    if size > cap:
        raise TransferError(f"the archive holds {size // (1 << 20)} MB, more than this hub takes for a {tier} export "
                            f"({cap // (1 << 20)} MB; {FULL_MAX_MB_ENV if tier == 'full' else CODE_MAX_MB_ENV})", 413)
    if not isinstance(meta.get("env", []), list) or not isinstance(meta.get("source", {}), dict):
        raise TransferError(f"the archive's {MANIFEST} is malformed")
    return Archive(path=path, manifest=meta, files=found, size=size)


def env_needed(meta: dict[str, Any]) -> list[dict[str, str]]:
    """The manifest's variables, each a valid name once."""
    from .envvars import EnvError, check_name

    out: list[dict[str, str]] = []
    seen: set[str] = set()
    for e in meta.get("env") or []:
        if not isinstance(e, dict) or not isinstance(e.get("name"), str):
            continue
        try:
            check_name(e["name"])
        except EnvError:
            continue
        if e["name"] not in seen:
            seen.add(e["name"])
            out.append({"name": e["name"], "kind": str(e.get("kind") or "secret")})
    return out


# -- links --------------------------------------------------------------------------
def _fernet(secret: bytes) -> Any:
    from cryptography.fernet import Fernet

    # A key of its own, so a link can never be read as a sealed secret, nor one as a link.
    derived = hmac.new(secret, b"exuvia-export-link", hashlib.sha256).digest()
    return Fernet(base64.urlsafe_b64encode(derived))


def link_token(secret: bytes, *, project: str, tier: str, revision: str | None, by: str | None) -> str:
    body = json.dumps({"p": project, "t": tier, "r": revision, "u": by}, separators=(",", ":"))
    return _fernet(secret).encrypt(body.encode()).decode()


def open_link(secrets: list[bytes], token: str, now: float | None = None) -> dict[str, Any]:
    """What a link names: project, tier, revision, by. TransferError (410)
    once it has expired, (404) when it is not one of this hub's."""
    from cryptography.fernet import InvalidToken

    for secret in secrets:
        f = _fernet(secret)
        try:
            body = f.decrypt_at_time(token.encode(), LINK_TTL_S, int(now if now is not None else time.time()))
        except InvalidToken:
            try:
                f.extract_timestamp(token.encode())
            except InvalidToken:
                continue  # not made with this key
            raise TransferError("this export link has expired: links last 10 minutes; make a new one", 410) from None
        data = json.loads(body)
        return {"project": data["p"], "tier": data["t"], "revision": data.get("r"), "by": data.get("u")}
    raise TransferError("no such export link on this hub", 404)


# -- fetching a link ----------------------------------------------------------------
# For tests: an httpx transport to fetch through instead of the network.
_transport: Any = None


async def fetch(url: str, *, allow_private: bool, limit: int) -> Path:
    """Download an export from ``url`` into a temporary file (the caller
    deletes it), checking each address on the way and stopping past ``limit``
    bytes. TransferError says why it could not."""
    import httpx

    from .agent_mcp import check_reachable, connect_checked

    def check(target: str) -> None:
        parts = urlsplit(target)
        if parts.scheme not in ("https", "http") or not parts.hostname:
            raise TransferError("from_export is an http(s) link: export_project makes one")
        if not is_link_path(parts.path) or parts.query:
            raise TransferError("from_export is an export link (…/api/exports/<token>), which export_project makes")

    check(url)
    fd, name = tempfile.mkstemp(prefix="exuvia-fetch-", suffix=".zip")
    os.close(fd)
    out = Path(name)
    try:
        async with httpx.AsyncClient(timeout=FETCH_TIMEOUT_S, follow_redirects=False, transport=_transport) as client:
            connect_checked(client, allow_private)  # the address checked is the one connected to
            for _ in range(MAX_REDIRECTS + 1):
                try:
                    await check_reachable(url, allow_private)
                except ValueError as e:
                    msg = str(e).replace("EXUVIA_AGENT_MCP_PRIVATE", PRIVATE_ENV)
                    raise TransferError(f"from_export: {msg}", 403) from e
                async with client.stream("GET", url) as res:
                    if res.status_code in (301, 302, 303, 307, 308) and res.headers.get("location"):
                        url = urljoin(url, res.headers["location"])
                        check(url)
                        continue
                    if res.status_code != 200:
                        # Only an exuvia hub's own reason ({"detail": "..."}), never a page's body.
                        detail = ""
                        try:
                            got = json.loads((await res.aread())[:2000])
                            if isinstance(got, dict) and isinstance(got.get("detail"), str):
                                detail = ": " + got["detail"][:300]
                        except ValueError:
                            pass
                        raise TransferError(f"from_export: the link answered {res.status_code}{detail}", 400)
                    got = 0
                    with open(out, "wb") as f:
                        async for chunk in res.aiter_bytes():
                            got += len(chunk)
                            if got > limit:
                                raise TransferError(f"from_export: the export is larger than this hub takes ({limit // (1 << 20)} MB)", 413)
                            f.write(chunk)
                    return out
            raise TransferError("from_export: too many redirects")
    except httpx.HTTPError as e:
        out.unlink(missing_ok=True)
        raise TransferError(f"from_export: could not download it: {type(e).__name__}: {e}") from e
    except TransferError:
        out.unlink(missing_ok=True)
        raise
    except ValueError as e:  # an address connect_checked refused
        out.unlink(missing_ok=True)
        raise TransferError(f"from_export: {str(e).replace('EXUVIA_AGENT_MCP_PRIVATE', PRIVATE_ENV)}", 403) from e
    except BaseException:
        out.unlink(missing_ok=True)
        raise
