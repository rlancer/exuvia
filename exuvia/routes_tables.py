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
from .table_grants import Given, agent_refusal, is_person, refusal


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
    except tables.NotForAgents as e:
        raise HTTPException(403, str(e)) from e
    except ValueError as e:  # TableError among them
        raise HTTPException(400, str(e)) from e


def _agent(ctx: Ctx, name: str) -> str | None:
    """Who changes rows: None for a person (or the operator), ``"api"`` for an
    agent with a person's token, which tables.py lets in only where the
    table's code does. 403 for anyone else, such as a run acting for somebody."""
    ident = auth.current()
    if ident is None or is_person(ident):
        return None
    if reason := agent_refusal(ctx.ws, name):
        raise HTTPException(403, reason)
    return "api"


CODE_ERROR = "this table can't be filled in at the moment: its code has an error. Ask whoever gave it to you"
NOT_APPLIED = "Something went wrong as the rows were applied. They are kept, and this is tried again: if it stays, tell whoever gave you the table."
SOURCE_CHANGED = "The rows this table is about changed to others, which its project's owner has to share with you: until then only what was entered is shown."


def _given(request: Request, ctx: Ctx, name: str) -> Given | None:
    """The grant that lets the request at this table (table_grants.py), or
    None for a role on the project. 403 when it isn't this table's, or the
    table can't be given (any more)."""
    given: Given | None = getattr(request.state, "table_given", None)
    if given is None:
        return None
    if given.table != name:
        raise HTTPException(403, f"you were given {given.table} to fill in, and no other table")
    with _asked():
        try:
            tables.table(ctx.ws, name)
        except tables.TableError as e:  # it quotes the code, which they may not read
            raise HTTPException(400, str(e) if given.reads_project else CODE_ERROR) from e
    hub = getattr(request.app.state, "hub", None)
    if reason := refusal(getattr(hub, "app_access", None), _project(ctx), ctx.ws.graph, name):
        raise HTTPException(403, reason)
    return given


def _project(ctx: Ctx) -> str:
    return ctx.ws.project_id or ctx.ws.project.root.name


def _told(state: dict[str, Any], given: Given | None) -> dict[str, Any]:
    """A table's state for whoever asks: what went wrong with the rows is
    theirs to put right; what went wrong with the server or its storage
    names things of the project's."""
    if given is None or given.reads_project or not state["error"] or state["refused"]:
        return state
    return {**state, "error": NOT_APPLIED}


@contextmanager
def _told_rows(ctx: Ctx, name: str, given: Given | None) -> Iterator[Callable[[dict[str, Any]], dict[str, Any]]]:
    """What a save answers, or the conflict it met, for whoever asks: without
    what is kept of columns the table no longer has, unless they read the project."""
    def told(rows: list[dict[str, Any]], at: str) -> None:
        if given is not None and not given.reads_project:
            spec = ctx.ws.graph.nodes[name].editable  # as the save read it: it is saved, whatever the code is now
            for r in rows:
                if r[at] is not None:
                    r[at] = {**r[at], "values": tables.declared(spec, r[at]["values"])}

    def saved(out: dict[str, Any]) -> dict[str, Any]:
        told(out["rows"], "row")
        return out

    try:
        yield saved
    except tables.Conflict as e:
        told(e.rows, "now")
        raise


def _used(request: Request, ctx: Ctx, given: Given | None) -> None:
    if given is not None:
        request.app.state.hub.table_grants.used(_project(ctx), auth.current())


def table_routes(r: APIRouter, get_ctx: Callable[..., Any]) -> None:
    """Add the routes of editable tables to ``r``. A role on the project lets
    a request in, as at every route, or a grant for the one table. Each is
    there twice: ``/tables/{name}``, and ``/views/{view}/tables/{name}`` for a
    view that names the table in its ``edits``."""

    def table_ctx(request: Request, ctx: Ctx = Depends(get_ctx)) -> Ctx:
        """The project, or 403 when a view asks for a table its ``edits``
        doesn't name: what a view may do is read from its view.json, not its code."""
        view, name = request.path_params.get("view"), request.path_params["name"]
        if view is not None:
            v = ctx.ws.graph.views.get(view)
            if v is None:
                raise HTTPException(404, f"no view {view}")
            if name not in v.edits:
                raise HTTPException(403, f'view {view} does not edit {name}: add it to "edits" in view.json')
        return ctx

    @r.get("/views/{view}/tables/{name}")
    @r.get("/tables/{name}")
    def table(
        name: str, request: Request, params: str | None = None, offset: int = 0, limit: int = 100, find: str = "",
        show: str = "all", ctx: Ctx = Depends(table_ctx),
    ) -> dict[str, Any]:
        """An editable table for its editor: its columns, whether the last
        save is published, and a page of rows beside those of the node it is
        about (tables.page)."""
        given = _given(request, ctx, name)
        if given is not None and not given.reads_project:
            with _asked():
                # The source's rows as the owner approved them: at the project's own parameters.
                out = tables.page(ctx.ws, name, offset=offset, limit=limit, find=find, show=show, approved={given.source}, declared_only=True)
            return {**out, "state": _told(out["state"], given), "read_by": [], "notice": SOURCE_CHANGED if out["source_hidden"] else None}
        with _asked():
            node = tables.table(ctx.ws, name)
            for n in (name, node.editable["rows_from"]):
                if n:
                    _deny_link_if_policy_protected(request, ctx, n)
            return tables.page(ctx.ws, name, params=query_params(params), offset=offset, limit=limit, find=find, show=show)

    @r.get("/views/{view}/tables/{name}/changes")
    @r.get("/tables/{name}/changes")
    def changes(
        name: str, request: Request, before: int | None = None, key: str | None = None, limit: int = 30,
        ctx: Ctx = Depends(table_ctx),
    ) -> dict[str, Any]:
        """Every save, newest first, with who made it and each row before and
        after; ``key`` (JSON) for one row's."""
        given = _given(request, ctx, name)
        _deny_link_if_policy_protected(request, ctx, name)
        with _asked():
            return tables.changes(ctx.ws, name, before=before, key=json.loads(key) if key else None, limit=limit,
                                  declared_only=given is not None and not given.reads_project)

    @r.post("/views/{view}/tables/{name}/rows")
    @r.post("/tables/{name}/rows")
    async def save(name: str, body: SaveReq, request: Request, ctx: Ctx = Depends(table_ctx)) -> dict[str, Any]:
        """Save edits as one revision, all or none. 409 with ``conflicts``
        when a row was changed since it was read, 422 with ``errors`` when the
        table doesn't take a value; the same ``request_id`` again saves nothing twice."""
        given = await asyncio.to_thread(_given, request, ctx, name)
        agent = await asyncio.to_thread(_agent, ctx, name)
        with _asked(), _told_rows(ctx, name, given) as told:
            out = told(await asyncio.to_thread(
                tables.save, ctx.ws, name, [e.model_dump() for e in body.edits], request_id=body.request_id, agent=agent
            ))
            ctx.ws.tables.saved(name)
        await asyncio.to_thread(_used, request, ctx, given)
        return out

    @r.post("/tables/{name}/check")
    def check(name: str, body: CheckReq, request: Request, ctx: Ctx = Depends(table_ctx)) -> dict[str, Any]:
        """What pasted rows (text for each column) would do, before any is saved."""
        _given(request, ctx, name)
        with _asked():
            return tables.check(ctx.ws, name, body.rows)

    @r.post("/views/{view}/tables/{name}/revert")
    @r.post("/tables/{name}/revert")
    async def revert(name: str, body: RevertReq, request: Request, ctx: Ctx = Depends(table_ctx)) -> dict[str, Any]:
        """Undo one save, as a new one. 409 when a row it changed was changed again since."""
        given = await asyncio.to_thread(_given, request, ctx, name)
        agent = await asyncio.to_thread(_agent, ctx, name)
        with _asked(), _told_rows(ctx, name, given) as told:
            out = told(await asyncio.to_thread(tables.revert, ctx.ws, name, body.revision, request_id=body.request_id, agent=agent))
            ctx.ws.tables.saved(name)
        await asyncio.to_thread(_used, request, ctx, given)
        return out

    @r.post("/views/{view}/tables/{name}/publish")
    @r.post("/tables/{name}/publish")
    async def publish(name: str, request: Request, ctx: Ctx = Depends(table_ctx)) -> dict[str, Any]:
        """Publish what was saved now, instead of a little later or when asked
        (``apply="manual"``). The answer's ``status`` says how it went."""
        given = await asyncio.to_thread(_given, request, ctx, name)
        agent = await asyncio.to_thread(_agent, ctx, name)
        with _asked():
            node = tables.table(ctx.ws, name)
            if agent:
                tables.open_to_agents(name, node.editable)
            await ctx.ws.tables.now(name)
            return _told(await asyncio.to_thread(tables.state, ctx.ws, name, node.editable), given)
