"""The API of folders of files (folders.py): what the workbench's Files page calls."""

from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
from contextlib import contextmanager, suppress
from pathlib import Path
from typing import Any, Callable, Iterator

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field

from . import auth, folders
from .artifacts import ArtifactStoreError
from .filetext import UnreadableFile, read_table, sheets
from .routes_base import Ctx
from .source_files import SourceFileError, upload_max_bytes

PREVIEW_ROWS = 50
# A workbook is read whole into memory to show its first rows.
PREVIEW_MAX_BYTES = 50 * 1024 * 1024


class FolderReq(BaseModel):
    name: str
    description: str = Field("", max_length=2000)


class FileSaid(BaseModel):
    name: str = Field(max_length=1000)
    size: int
    sha256: str | None = None


class CheckReq(BaseModel):
    files: list[FileSaid] = Field(max_length=folders.MAX_FILES)


class Adding(BaseModel):
    id: str
    keep_both: bool = False


class ChangeReq(BaseModel):
    add: list[Adding] = Field(default=[], max_length=folders.MAX_FILES)
    remove: list[str] = Field(default=[], max_length=folders.MAX_FILES)
    cascade: bool = True


class DiscardReq(BaseModel):
    ids: list[str] = Field(max_length=folders.MAX_FILES)


class EraseReq(BaseModel):
    name: str
    cascade: bool = True


class TableReq(BaseModel):
    file: str
    sheet: str | None = None
    name: str


class TextReq(BaseModel):
    name: str


@contextmanager
def _asked() -> Iterator[None]:
    """What went wrong with what was asked, as the answer's status and words."""
    try:
        yield
    except FileExistsError as e:
        raise HTTPException(409, str(e)) from e
    except KeyError as e:
        raise HTTPException(404, str(e.args[0])) from e
    except ArtifactStoreError as e:
        raise HTTPException(502, str(e)) from e
    except (ValueError, SourceFileError) as e:  # FolderError and UnreadableFile among them
        raise HTTPException(400, str(e)) from e


def folder_routes(r: APIRouter, get_ctx: Callable[..., Any]) -> None:
    """Add the folder routes to ``r``."""

    @r.post("/folders", status_code=201)
    def create_folder(body: FolderReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Make an empty folder of files: a node with ``files=True``."""
        with _asked():
            folders.create(ctx.ws, body.name, body.description)
        return folders.detail(ctx.ws, body.name)

    @r.get("/folders/{name}")
    def folder(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The files in a folder, each with its versions, and those taken out
        that its earlier runs still have."""
        with _asked():
            return {**folders.detail(ctx.ws, name), "max_bytes": upload_max_bytes()}

    @r.delete("/folders/{name}")
    def remove_unused(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Take back a folder nothing was ever added to; 400 for any other."""
        with _asked():
            folders.remove_unused(ctx.ws, name)
        return {"ok": True}

    @r.post("/folders/{name}/check")
    def check(name: str, body: CheckReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """What adding these files would do, before any is sent: for each a
        ``status`` of ``new``, ``changed`` (another file has its name),
        ``same`` (the folder has its contents, ``as`` a name) or ``unknown``."""
        from .source_files import clean_filename

        with _asked():
            folders.folder(ctx.ws, name)
            rows = folders.listing(ctx.ws, name)
        return {
            "files": [folders.compare(rows, clean_filename(f.name), f.sha256, f.size) for f in body.files],
            "read_by": folders.readers(ctx.ws, name), "max_bytes": upload_max_bytes(),
        }

    @r.post("/folders/{name}/files", status_code=201)
    async def stage_file(
        name: str, request: Request, filename: str = Query(..., min_length=1, max_length=1000),
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Upload one file, the request's body, to be added to the folder by
        ``change``. It is written to disk as it arrives."""
        ws = ctx.ws
        with _asked():
            folders.folder(ws, name)
        limit = upload_max_bytes()
        fd, tmp = tempfile.mkstemp(dir=ws.project.state_dir, prefix="upload-")
        digest, size = hashlib.sha256(), 0
        try:
            with os.fdopen(fd, "wb") as f:
                async for chunk in request.stream():
                    size += len(chunk)
                    if size > limit:
                        raise HTTPException(413, f"{filename} is over {limit // (1 << 20)} MB (EXUVIA_FILE_MAX_MB)")
                    digest.update(chunk)
                    f.write(chunk)
            if await request.is_disconnected():
                raise HTTPException(499, "upload stopped")
            media = (request.headers.get("content-type") or "").split(";")[0].strip() or None
            with _asked():
                rec = await asyncio.to_thread(
                    folders.stage, ws, name, Path(tmp), filename=filename, media_type=media, size=size,
                    sha256=digest.hexdigest(),
                )
            if await request.is_disconnected():
                await asyncio.to_thread(folders.discard, ws, name, [rec["id"]])
                raise HTTPException(499, "upload stopped")
            return rec
        finally:
            with suppress(OSError):
                os.unlink(tmp)

    @r.post("/folders/{name}/change")
    async def change(name: str, body: ChangeReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Add uploaded files and take others out, as one new version of the
        folder. ``cascade`` runs what reads it."""
        with _asked():
            return await folders.change(
                ctx.ws, name, add=[a.model_dump() for a in body.add], remove=body.remove, cascade=body.cascade
            )

    @r.post("/folders/{name}/discard")
    def discard(name: str, body: DiscardReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Give up uploaded files that were not added."""
        with _asked():
            folders.folder(ctx.ws, name)
            folders.discard(ctx.ws, name, body.ids)
        return {"ok": True}

    @r.post("/folders/{name}/erase")
    async def erase(name: str, body: EraseReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Delete a file for good: all its versions, for earlier runs too."""
        ident = auth.current()
        if ident is not None and ident.method == "token":
            raise HTTPException(403, "only a signed-in person can delete a file for good, not an agent token")
        with _asked():
            return await folders.erase(ctx.ws, name, body.name, cascade=body.cascade)

    @r.get("/folders/{name}/table")
    def table_preview(name: str, file: str, sheet: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """A spreadsheet of the folder as the table ``exuvia.read_table`` makes
        of it: its sheets, its columns with their types and its first rows."""
        from .source_files import SourceFileExpiredError, SourceFileNotFoundError, resolve_authorized_file

        with _asked():
            folders.folder(ctx.ws, name)
            row = next((f for f in folders.listing(ctx.ws, name) if f["name"] == file), None)
            if row is None:
                raise KeyError(f"{name} has no file named {file}")
            try:
                _, path = resolve_authorized_file(ctx.ws, row["file_id"])
            except (SourceFileExpiredError, SourceFileNotFoundError) as e:
                raise HTTPException(410, str(e)) from e
            if row["size"] > PREVIEW_MAX_BYTES and Path(file).suffix.lower() not in (".csv", ".tsv"):
                raise UnreadableFile(f"{file} is too big to look into here: make it a table to read it all")
            names = sheets(path, file)
            df = read_table(path, file, sheet, limit=PREVIEW_ROWS)
        return {
            "sheets": names, "sheet": sheet or (names[0] if names else None),
            "columns": [{"name": str(c), "type": _kind(df[c])} for c in df.columns],
            "rows": [[_cell(v) for v in r] for r in df.itertuples(index=False, name=None)],
            "more": len(df) >= PREVIEW_ROWS,
        }

    @r.post("/folders/{name}/table", status_code=201)
    def make_table(name: str, body: TableReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Make a node of one spreadsheet: a table any SQL can read, read again when the file changes."""
        with _asked():
            folders.make_table(ctx.ws, name, body.file, body.sheet, body.name)
        return {"node": body.name}

    @r.post("/folders/{name}/text", status_code=201)
    def make_text(name: str, body: TextReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Make a node of the text of every file in the folder, a row a page, indexed for search."""
        with _asked():
            folders.make_text(ctx.ws, name, body.name)
        return {"node": body.name}


def _kind(column: Any) -> str:
    """A column's type in a word a person knows."""
    from pandas.api import types

    if types.is_bool_dtype(column):
        return "yes or no"
    if types.is_numeric_dtype(column):
        return "number"
    return "date" if types.is_datetime64_any_dtype(column) else "text"


def _cell(v: Any) -> Any:
    import pandas as pd

    if v is None or (not isinstance(v, (list, dict)) and pd.isna(v)):
        return None
    if isinstance(v, pd.Timestamp):
        return v.date().isoformat() if v == v.normalize() else v.isoformat(sep=" ")
    if hasattr(v, "item"):
        v = v.item()
    return v if isinstance(v, (bool, int, float, str)) else str(v)
