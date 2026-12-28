"""Folders of files: what people upload from their own computer to work with.

A folder is a node, ``@exuvia.node(files=True)``: a push node whose output is
one row for each file it holds. So adding a file is a run like any other. What
reads the folder goes stale and re-runs, and earlier contents stay in the
folder's history.

How a file gets in, from the workbench (routes_folders.py):

1. ``check`` says, from names, sizes and hashes the browser computed, which
   files are new, changed or already there, before anything is sent.
2. ``stage`` stores the bytes of one file. It is not in the folder yet.
3. ``change`` makes a new version of the folder: staged files added, others
   taken out, as one run. ``discard`` gives staged files up.

The bytes are stored once a project, named by their SHA-256
(``.exuvia/artifacts/.files/<sha256><ext>``): the same file in two folders,
or under two names, takes its space once. They are deleted when nothing needs
them any more, which only ``erase`` ("delete for good") and retention bring
about: taking a file out of a folder keeps it for the folder's earlier runs.

A record (``source_files``) belongs to the latest run that lists its file, so
retention lets go of a file when the last run that had it expires.
"""

from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time
from contextlib import suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any

from . import auth
from .artifacts import ArtifactStoreError, artifact_key, artifact_store
from .project import NODE_NAME
from .source_files import (
    clean_filename, guess_media_type, new_file_id, public_meta, safe_storage_ext,
)

if TYPE_CHECKING:
    from .workspace import Workspace

FILES_DIR = ".exuvia/artifacts/.files"
STAGED_TTL_S = 24 * 3600  # an upload nobody finished adding
MAX_FILES = 5000  # in one folder

SOURCE = '''import exuvia


@exuvia.node(files=True)
def {name}():
    """{description}"""
'''

TABLE_SOURCE = '''import exuvia


@exuvia.node
def {name}({folder}):
    """{description}"""
    return exuvia.read_table({folder}, {file}{sheet})
'''

TEXT_SOURCE = '''import exuvia
import pandas as pd


@exuvia.node(partition_by="name", search={{"text": "text", "filters": ["name"]}})
def {name}({folder}):
    """The text of every file in {folder}, one row a page, ready to search."""
    rows = []
    for f in exuvia.changed_files({folder}):  # only the files added or changed since the last run
        try:
            pages = exuvia.read_pages(f.file_id)
        except ValueError as e:  # damaged or password-protected file: keep indexing the rest
            print(f"skipping {{f.name}}: {{e}}")
            continue
        for page in pages:
            rows.append({{"name": f.name, "page": page["page"], "text": page["text"], "file_id": f.file_id}})
    return pd.DataFrame(rows) if rows else None
'''


class FolderError(ValueError):
    """Something a person asked of a folder that can't be done, in words for them."""


def folder(ws: Workspace, name: str) -> Any:
    """The folder ``name`` (its node). KeyError, or FolderError when it is another kind of node."""
    ws.graph = ws.project.load()
    node = ws.graph.nodes.get(name)
    if node is None:
        raise KeyError(f"no folder named {name}")
    if node.parse_error:
        raise FolderError(f"{name} has an error: {node.parse_error}")
    if not node.files:
        raise FolderError(f"{name} is not a folder of files: add files=True to its @exuvia.node(...)")
    return node


def folder_names(ws: Workspace) -> list[str]:
    return sorted(n.name for n in ws.graph.nodes.values() if n.files)


def docstring(text: str) -> str:
    """``text`` as it can stand between a function's triple quotes."""
    text = " ".join(text.split()).replace("\\", "\\\\").replace('"""', "'''")
    return text[:-1] + '\\"' if text.endswith('"') else text


def _new_node(ws: Workspace, name: str, source: str) -> None:
    if not NODE_NAME.match(name):
        raise FolderError("Names are lower case letters, digits and _, starting with a letter.")
    with ws.editing():
        if ws.project.path_for(name):
            raise FileExistsError(f"{name} already exists")
        ws.project.write_node(name, source, "python")
        ws.reload()


def create(ws: Workspace, name: str, description: str = "") -> None:
    """A new, empty folder."""
    said = docstring(description) or "Files people uploaded"
    _new_node(ws, name, SOURCE.format(name=name, description=said))


def remove_unused(ws: Workspace, name: str) -> None:
    """Take back a folder nothing was ever added to, such as one made for an
    upload that was then stopped. FolderError when it has or had a file, or
    anything uses it."""
    with ws.editing():
        folder(ws, name)
        if ws.store.last_success(name, "", include_log=False) or ws.store.folder_files(name):
            raise FolderError(f"{name} has files")
        if used := readers(ws, name):
            raise FolderError(f"{name} is read by {', '.join(used)}")
        ws.project.delete_node(name)
        ws.reload()


def make_table(ws: Workspace, name: str, file: str, sheet: str | None, new: str) -> None:
    """A node ``new`` that is the table in one spreadsheet of the folder."""
    folder(ws, name)
    if file not in {r["name"] for r in listing(ws, name)}:
        raise KeyError(f"{name} has no file named {file}")
    said = docstring(f"{f'The sheet {sheet} of' if sheet else 'The table in'} {file}, from the folder {name}.")
    _new_node(ws, new, TABLE_SOURCE.format(
        name=new, folder=name, file=json.dumps(file, ensure_ascii=False), description=said,
        sheet=f", sheet={json.dumps(sheet, ensure_ascii=False)}" if sheet else "",
    ))


def make_text(ws: Workspace, name: str, new: str) -> None:
    """A node ``new`` holding the text of the folder's files, indexed for search."""
    folder(ws, name)
    _new_node(ws, new, TEXT_SOURCE.format(name=new, folder=name))


# -- what is in a folder --------------------------------------------------------

def _schema() -> Any:
    import pyarrow as pa

    return pa.schema([
        ("name", pa.string()), ("type", pa.string()), ("media_type", pa.string()), ("size", pa.int64()),
        ("version", pa.int64()), ("pages", pa.int64()), ("has_text", pa.bool_()), ("sha256", pa.string()),
        ("file_id", pa.string()), ("added_at", pa.timestamp("ms")),
    ])


def _stamp(at: float) -> datetime:
    """``added_at`` in the table: UTC, without a zone, as the rest of a project's times are read."""
    return datetime.fromtimestamp(at, UTC).replace(tzinfo=None, microsecond=0)


def _row(rec: dict[str, Any]) -> dict[str, Any]:
    details = rec.get("details")
    if isinstance(details, str):
        details = json.loads(details)
    details = details or {}
    name = rec.get("source_key") or rec["filename"]
    return {
        "name": name, "type": Path(name).suffix.lower().lstrip(".") or "file", "media_type": rec["media_type"],
        "size": int(rec["size"]), "version": int(details.get("version") or 1), "pages": details.get("pages"),
        "has_text": details.get("has_text"), "sha256": rec["sha256"], "file_id": rec["id"],
        "added_at": _stamp(float(rec["created_at"])),
    }


def listing(ws: Workspace, name: str) -> list[dict[str, Any]]:
    """The folder's current rows, by name. Blocking."""
    return rows_of(ws, ws.store.last_success(name, "", include_log=False))


def rows_of(ws: Workspace, run: dict[str, Any] | None) -> list[dict[str, Any]]:
    """The files a run of a folder lists. Blocking."""
    import pyarrow.parquet as pq

    if run is None or run.get("kind") != "table":
        return []
    path = ws.artifact_path(run)
    if not path or not Path(path).is_file():
        raise FolderError(f"the list of files in {run['node']} could not be read")
    return pq.read_table(path).to_pylist()


def _staged(rec: dict[str, Any]) -> bool:
    return str(rec["run_id"]).startswith("staged-")


def detail(ws: Workspace, name: str) -> dict[str, Any]:
    """The folder for its page: every file with its versions, and those taken
    out that are still kept for earlier runs. Blocking."""
    node = folder(ws, name)
    rows = listing(ws, name)
    run = ws.store.last_success(name, "", include_log=False)
    versions: dict[str, list[dict[str, Any]]] = {}
    who: dict[str, str | None] = {}
    for rec in ws.store.folder_files(name):
        if _staged(rec) or rec.get("erased_at") is not None:
            continue
        r = _row(rec)
        who[rec["id"]] = rec.get("added_by")
        versions.setdefault(r["name"], []).append({
            "file_id": rec["id"], "version": r["version"], "size": r["size"], "added_at": rec["created_at"],
            "added_by": rec.get("added_by"), "available": rec.get("expired_at") is None,
        })
    files = []
    for r in rows:
        mine = sorted(versions.pop(r["name"], []), key=lambda v: -v["version"])
        now = next((v for v in mine if v["file_id"] == r["file_id"]), None)
        files.append({
            **r, "added_at": now["added_at"] if now else r["added_at"].replace(tzinfo=UTC).timestamp(),
            "added_by": who.get(r["file_id"]), "versions": mine,
        })
    removed = [
        {"name": n, "versions": sorted(v, key=lambda x: -x["version"])}
        for n, v in sorted(versions.items()) if any(x["available"] for x in v)
    ]
    return {
        "name": name, "description": node.description, "files": files, "removed": removed,
        "bytes": sum(f["size"] for f in files), "run_id": run["id"] if run else None,
        "updated_at": run.get("finished_at") if run else None,
        "read_by": readers(ws, name), "searched_by": _searched_by(ws, name),
    }


def _searched_by(ws: Workspace, name: str) -> str | None:
    """The node to search the folder's files in: one like ``make_text`` makes, that has run."""
    for reader in readers(ws, name):
        node = ws.graph.nodes[reader]
        if node.search and node.partition_by == "name" and ws.store.last_success(reader, "", include_log=False):
            return reader
    return None


def readers(ws: Workspace, name: str) -> list[str]:
    """The nodes that take the folder as an input."""
    return sorted(n.name for n in ws.graph.nodes.values() if name in n.deps)


def compare(rows: list[dict[str, Any]], name: str, sha256: str | None, size: int) -> dict[str, Any]:
    """What adding a file called ``name`` would do to a folder holding ``rows``:
    ``status`` is ``same`` (its contents are there, as ``as``), ``changed``
    (another file has the name; ``version`` is what this one would be),
    ``new``, or ``unknown`` (same name and size, and the browser gave no hash)."""
    if sha256:
        there = next((r for r in rows if r["sha256"] == sha256), None)
        if there is not None:
            return {"status": "same", "as": there["name"]}
    named = next((r for r in rows if r["name"] == name), None)
    if named is None:
        return {"status": "new"}
    if not sha256 and named["size"] == size:
        return {"status": "unknown", "version": named["version"] + 1}
    return {"status": "changed", "version": named["version"] + 1, "added_at": named["added_at"].replace(tzinfo=UTC).timestamp()}


READ_CHARS = 12_000  # of a document's text, in one answer to the agent


def read_for_agent(
    ws: Workspace, name: str, file: str | None, *, sheet: str | None = None, from_page: int = 1
) -> dict[str, Any]:
    """The agent's look into a folder, or into one of its files. Blocking."""
    from .filetext import is_spreadsheet, pages, read_table, sheets
    from .source_files import resolve_authorized_file

    node = folder(ws, name)
    rows = listing(ws, name)
    if not file:
        keep = ("name", "size", "version", "pages", "has_text", "file_id")
        shown = [{k: r[k] for k in keep if r[k] is not None} for r in rows[:200]]
        return {"folder": name, "description": node.description, "total": len(rows), "files": shown, "read_by": readers(ws, name)}
    row = next((r for r in rows if r["name"] == file), None)
    if row is None:
        raise KeyError(f"{name} has no file named {file}")
    rec, path = resolve_authorized_file(ws, row["file_id"])
    out: dict[str, Any] = {"name": file, "size": row["size"], "version": row["version"]}
    if is_spreadsheet(file):
        df = read_table(path, file, sheet, limit=200)
        return {
            **out, "sheets": sheets(path, file), "columns": {str(c): str(t) for c, t in df.dtypes.items()},
            "first_rows": json.loads(df.head(8).to_json(orient="records", date_format="iso")),
            "read_with": f"exuvia.read_table({name}, {file!r}{f', sheet={sheet!r}' if sheet else ''})",
        }
    text = pages(path, file, rec["media_type"])
    left, got = READ_CHARS, []
    for p in text[max(0, from_page - 1):]:
        if left <= 0:
            break
        got.append({**p, "text": p["text"][:left]})
        left -= len(p["text"])
    out |= {"pages": len(text), "text": got, "read_with": "exuvia.read_pages(f.file_id)"}
    last = got[-1]["page"] if got else from_page
    if last < len(text):
        out["next_page"] = last + 1
    if text and not any(p["text"].strip() for p in text):
        out["note"] = "No text can be read in this file: it is probably a scan."
    return out


# -- the bytes ------------------------------------------------------------------

def stage(
    ws: Workspace, name: str, tmp: Path, *, filename: str, media_type: str | None, size: int, sha256: str,
) -> dict[str, Any]:
    """Store the uploaded file at ``tmp`` (moved from there) and record it as
    waiting to be added to the folder ``name``. Blocking."""
    from .filetext import inspect

    fname = clean_filename(filename)
    media = guess_media_type(fname, media_type)
    rel = f"{FILES_DIR}/{sha256}{safe_storage_ext(fname)}"
    dest = ws.project.root / rel
    fid = new_file_id()
    now = time.time()
    drop_old(ws, name, now)
    details = inspect(tmp, fname, media)
    rec = {
        "id": fid, "run_id": f"staged-{fid}", "node": name, "params_key": "", "source_key": fname, "filename": fname,
        "media_type": media, "size": size, "sha256": sha256, "rel_path": rel, "created_at": now, "details": details,
        "added_by": auth.current_id(), "added_by_user": auth.current_uid(),
    }
    with ws.files_lock:
        dest.parent.mkdir(parents=True, exist_ok=True)
        wrote_local = False
        if not dest.is_file():
            os.replace(tmp, dest)
            wrote_local = True
        if artifact_store() is not None and rel not in ws.store.stored_paths():
            if not ws._upload(rel):
                if wrote_local and not ws.store.bytes_in_use(rel):
                    with suppress(OSError):
                        dest.unlink()
                err = (ws.store.upload_failures().get(rel) or {}).get("error") or "the artifact store refused the upload"
                ws.store.forget_stored(rel)
                raise ArtifactStoreError(f"could not store {fname} in the artifact store: {err}")
        ws.store.add_source_files([rec])
    return {**public_meta(rec), **details, **compare(listing(ws, name), fname, sha256, size)}


def sweep_temps(ws: Workspace, *, max_age_s: float = 0.0, now: float | None = None) -> tuple[int, int]:
    """Remove orphaned ``upload-*`` and ``folder-*.parquet`` temp files under
    ``.exuvia/`` (e.g. left by a hub killed mid-upload). ``max_age_s=0`` sweeps
    all of them (safe on startup before any upload runs); a positive value keeps
    files modified more recently than ``max_age_s``. Returns (files, bytes)."""
    state_dir = ws.project.state_dir
    if not state_dir.is_dir():
        return 0, 0
    cutoff = (time.time() if now is None else now) - max_age_s
    files = freed = 0
    for pattern in ("upload-*", "folder-*.parquet"):
        for p in state_dir.glob(pattern):
            try:
                st = p.stat()
            except OSError:
                continue
            if not p.is_file():
                continue
            if max_age_s > 0 and st.st_mtime >= cutoff:
                continue
            try:
                p.unlink()
            except OSError:
                continue
            files += 1
            freed += st.st_size
    return files, freed


def _release(ws: Workspace, rel: str, besides: list[str]) -> bool:
    """Delete the bytes at ``rel`` unless a record other than ``besides``
    needs them. True when they are gone. ArtifactStoreError when the bucket
    did not delete them. Blocking."""
    with ws.files_lock:
        if ws.store.bytes_in_use(rel, besides):
            return False
        remote = artifact_store()
        key = artifact_key(ws.project.root.name, rel)
        if remote is not None and key is not None:
            remote.delete(key)
        with suppress(FileNotFoundError):
            (ws.project.root / rel).unlink()
        ws.store.forget_stored(rel)
        return True


def discard(ws: Workspace, name: str, ids: list[str]) -> None:
    """Give up files staged for ``name``. Ids that are not are passed over. Blocking."""
    recs = [r for r in ws.store.source_files_by_id(ids) if r["node"] == name and _staged(r)]
    ws.store.drop_source_files([r["id"] for r in recs])
    for rel in {r["rel_path"] for r in recs}:
        with suppress(ArtifactStoreError, OSError):  # left over bytes, no longer a file of anyone's
            _release(ws, rel, [])


def drop_old(ws: Workspace, name: str, now: float) -> None:
    """Give up what was staged for ``name`` long ago and never added."""
    old = [
        r["id"] for r in ws.store.folder_files(name)
        if _staged(r) and r.get("expired_at") is None and float(r["created_at"]) < now - STAGED_TTL_S
    ]
    if old:
        discard(ws, name, old)


# -- changing a folder ----------------------------------------------------------

def _free_name(name: str, taken: set[str]) -> str:
    """``name``, or ``name (2)`` and so on until nothing has it."""
    p = Path(name)
    n = 2
    while (out := f"{p.stem} ({n}){p.suffix}") in taken:
        n += 1
    return out


def _said(added: list[str], removed: list[str]) -> str:
    def some(names: list[str]) -> str:
        return ", ".join(names[:5]) + (f" and {len(names) - 5} more" if len(names) > 5 else "")

    return "; ".join([*([f"added {some(added)}"] if added else []), *([f"removed {some(removed)}"] if removed else [])])


async def change(
    ws: Workspace, name: str, *, add: list[dict[str, Any]] | None = None, remove: list[str] | None = None,
    cascade: bool = True,
) -> dict[str, Any]:
    """Make the folder's next version: ``add`` staged files (``{"id",
    "keep_both"}``), ``remove`` files by name. A file whose name is taken
    becomes that file's next version, or with ``keep_both`` a file of its own
    beside it, and so does the second of one name in one change (two folders
    dropped at once can each hold a README); one whose contents the folder
    already has is passed over.
    Returns what became of each, and the run (None when nothing changed)."""
    folder(ws, name)
    async with ws.folder_locks.setdefault(name, asyncio.Lock()):
        return await _change_locked(ws, name, add=add, remove=remove, cascade=cascade)


async def _change_locked(
    ws: Workspace, name: str, *, add: list[dict[str, Any]] | None = None, remove: list[str] | None = None,
    cascade: bool = True,
) -> dict[str, Any]:
    add, remove = add or [], remove or []
    rows = {r["name"]: r for r in await asyncio.to_thread(listing, ws, name)}
    have = {r["sha256"]: r["name"] for r in rows.values()}
    gone: list[str] = []
    for n in dict.fromkeys(remove):
        if n not in rows:
            raise KeyError(f"{name} has no file named {n}")
        have.pop(rows.pop(n)["sha256"], None)
        gone.append(n)
    records = {r["id"]: r for r in await asyncio.to_thread(ws.store.source_files_by_id, [a["id"] for a in add])}
    past: dict[str, int] = {}
    for r in await asyncio.to_thread(ws.store.folder_files, name):
        if not _staged(r) and r.get("erased_at") is None:
            old = _row(r)
            past[old["name"]] = max(past.get(old["name"], 0), old["version"])
    done: list[dict[str, Any]] = []
    same: list[str] = []
    put: list[dict[str, Any]] = []
    named: set[str] = set()  # by this change
    for a in add:
        rec = records.get(a["id"])
        if rec is None or rec["node"] != name or not _staged(rec):
            raise FolderError("an uploaded file is no longer waiting to be added: choose it again")
        if rec["sha256"] in have:
            same.append(rec["id"])
            done.append({"file_id": None, "name": rec["filename"], "status": "same", "as": have[rec["sha256"]]})
            continue
        as_name = rec["filename"]
        if as_name in rows and (a.get("keep_both") or as_name in named):
            as_name = _free_name(as_name, set(rows))
        taken = as_name in rows
        details = json.loads(rec["details"]) if rec.get("details") else {}
        details["version"] = past.get(as_name, 0) + 1
        rec = {**rec, "source_key": as_name, "details": details}
        if taken:
            have.pop(rows[as_name]["sha256"], None)
        rows[as_name] = _row(rec)
        have[rec["sha256"]] = as_name
        named.add(as_name)
        past[as_name] = details["version"]
        put.append(rec)
        done.append({
            "file_id": rec["id"], "name": as_name, "status": "changed" if taken else "new", "version": details["version"],
        })
    if len(rows) > MAX_FILES:
        raise FolderError(f"a folder holds at most {MAX_FILES:,} files: put some in another folder")
    out: dict[str, Any] = {"files": done, "removed": gone, "run": None, "cascade": []}
    if put or gone:
        await asyncio.to_thread(ws.store.name_source_files, put)
        run = await _push(ws, name, list(rows.values()), _said([p["source_key"] for p in put], gone), cascade,
                          [p["id"] for p in put])
        out |= {"run": {k: run.get(k) for k in ("id", "status", "rows", "finished_at")}, "cascade": run.get("cascade", [])}
    if same:
        await asyncio.to_thread(discard, ws, name, same)
    return out


async def _push(
    ws: Workspace, name: str, rows: list[dict[str, Any]], note: str, cascade: bool, new: list[str]
) -> dict[str, Any]:
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows = sorted(rows, key=lambda r: r["name"].lower())
    fd, tmp = tempfile.mkstemp(dir=ws.project.state_dir, prefix="folder-", suffix=".parquet")
    os.close(fd)
    try:
        await asyncio.to_thread(pq.write_table, pa.Table.from_pylist(rows, schema=_schema()), tmp)
        run = await ws.push(
            name, Path(tmp), "parquet", note=note, cascade=cascade, attach_files=new, listed=[r["file_id"] for r in rows],
        )
    finally:
        with suppress(OSError):
            os.unlink(tmp)
    if run.get("status") != "success":
        raise FolderError(f"the folder could not be changed: {run.get('error')}")
    return run


async def erase(ws: Workspace, name: str, file: str, *, cascade: bool = True) -> dict[str, Any]:
    """Delete ``file`` of the folder for good: it leaves the folder, and the
    bytes of all its versions are deleted from the server and the bucket, for
    the folder's earlier runs too. What nodes downstream took from it stays
    until they run again, so they are returned (``read_by``), with the other
    places that hold the same contents (``also_in``), which keep them."""
    folder(ws, name)
    async with ws.folder_locks.setdefault(name, asyncio.Lock()):
        recs = [
            r for r in await asyncio.to_thread(ws.store.folder_files, name)
            if not _staged(r) and r.get("erased_at") is None and (r.get("source_key") or r["filename"]) == file
        ]
        if not recs:
            raise KeyError(f"{name} has no file named {file}")
        run = None
        if file in {r["name"] for r in await asyncio.to_thread(listing, ws, name)}:
            run = (await _change_locked(ws, name, remove=[file], cascade=cascade))["run"]
        ids = [r["id"] for r in recs]
        by_rel: dict[str, list[str]] = {}
        for r in recs:
            by_rel.setdefault(r["rel_path"], []).append(r["id"])
        also: set[tuple[str, str]] = set()
        erased_by = auth.current_id()
        for rel, rel_ids in by_rel.items():
            try:
                await asyncio.to_thread(_release, ws, rel, ids)
            except (ArtifactStoreError, OSError) as e:
                ws.bus.publish({"type": "graph"})
                raise FolderError(f"{file} was taken out of {name}, but its contents could not be deleted: {e}. Try again.") from e
            await asyncio.to_thread(ws.store.erase_source_files, rel_ids, by=erased_by)
            for r in await asyncio.to_thread(ws.store.bytes_in_use, rel, ids):
                also.add((r["node"], r.get("source_key") or r["filename"]))
        ws.bus.publish({"type": "graph"})
        return {
            "name": file, "versions": len(recs), "run": run,
            "also_in": [{"folder": f, "name": n} for f, n in sorted(also)],
            "read_by": sorted(ws.graph.descendants(name)),
        }
