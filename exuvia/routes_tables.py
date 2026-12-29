"""The API of editable tables (tables.py): what the workbench's table editor calls."""

from __future__ import annotations

import asyncio
import json
from contextlib import contextmanager
from typing import Any, Callable, Iterator

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel, Field

from . import auth, tables
from .http_util import query_params
from .routes_base import Ctx
from .routes_data import _deny_link_if_policy_protected


class Edit(BaseModel):
    key: dict[str, Any]
    base: int = Field(ge=0)  # the row's revision as it was read; 0: there was none
    set: dict[str, Any] = {}
    unset: list[str] = Field(default=[], max_length=tables.tablespec.MAX_COLUMNS)
    delete: bool = False


class SaveReq(BaseModel):
    request_id: str = Field(min_length=8, max_length=100)
    edits: list[Edit] = Field(min_length=1, max_length=tables.MAX_EDITS)


class CheckReq(BaseModel):
    rows: list[dict[str, str]] = Field(max_length=tables.MAX_EDITS)


class RevertReq(BaseModel):
    request_id: str = Field(min_length=8, max_length=100)
    revision: int


@contextmanager
def _asked() -> Iterator[None]:
    """What went wrong with what was asked, as the answer's status and words."""
    try:
        yield
    except KeyError as e:
        raise HTTPException(404, str(e.args[0])) from e
    except tables.Conflict as e:
        raise HTTPException(409, {"message": str(e), "conflicts": e.rows}) from e
    except tables.InvalidRows as e:
        raise HTTPException(422, {"message": str(e), "errors": e.errors}) from e
    except ValueError as e:  # TableError among them
        raise HTTPException(400, str(e)) from e


def _by_hand() -> None:
    """Rows are entered by people: an agent's token, or a run's leave to act
    for somebody, is not leave to do it for them."""
    ident = auth.current()
    if ident is not None and ident.method not in ("oidc", "headers"):
        raise HTTPException(403, "only a signed-in person can change an editable table's rows, not an agent token")


def table_routes(r: APIRouter, get_ctx: Callable[..., Any]) -> None:
    """Add the routes of editable tables to ``r``."""

    @r.get("/tables/{name}")
    def table(
        name: str, request: Request, params: str | None = None, offset: int = 0, limit: int = 100, find: str = "",
        show: str = "all", ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """An editable table for its editor: its columns, whether the last
        save is published, and a page of rows beside those of the node it is
        about (tables.page)."""
        with _asked():
            node = tables.table(ctx.ws, name)
            for n in (name, node.editable["rows_from"]):
                if n:
                    _deny_link_if_policy_protected(request, ctx, n)
            return tables.page(ctx.ws, name, params=query_params(params), offset=offset, limit=limit, find=find, show=show)

    @r.get("/tables/{name}/changes")
    def changes(
        name: str, request: Request, before: int | None = None, key: str | None = None, limit: int = 30,
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Every save, newest first, with who made it and each row before and
        after; ``key`` (JSON) for one row's."""
        _deny_link_if_policy_protected(request, ctx, name)
        with _asked():
            return tables.changes(ctx.ws, name, before=before, key=json.loads(key) if key else None, limit=limit)

    @r.post("/tables/{name}/rows")
    async def save(name: str, body: SaveReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Save edits as one revision, all or none. 409 with ``conflicts``
        when a row was changed since it was read, 422 with ``errors`` when the
        table doesn't take a value; the same ``request_id`` again saves nothing twice."""
        _by_hand()
        with _asked():
            out = await asyncio.to_thread(
                tables.save, ctx.ws, name, [e.model_dump() for e in body.edits], request_id=body.request_id
            )
            ctx.ws.tables.saved(name)
        return out

    @r.post("/tables/{name}/check")
    def check(name: str, body: CheckReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """What pasted rows (text for each column) would do, before any is saved."""
        with _asked():
            return tables.check(ctx.ws, name, body.rows)

    @r.post("/tables/{name}/revert")
    async def revert(name: str, body: RevertReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Undo one save, as a new one. 409 when a row it changed was changed again since."""
        _by_hand()
        with _asked():
            out = await asyncio.to_thread(tables.revert, ctx.ws, name, body.revision, request_id=body.request_id)
            ctx.ws.tables.saved(name)
        return out

    @r.post("/tables/{name}/publish")
    async def publish(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Publish what was saved now, instead of a little later or when asked
        (``apply="manual"``). The answer's ``status`` says how it went."""
        _by_hand()
        with _asked():
            node = tables.table(ctx.ws, name)
            await ctx.ws.tables.now(name)
            return await asyncio.to_thread(tables.state, ctx.ws, name, node.editable)
