"""The project routes for its settings and its code: configuration, the
agent's tools over HTTP, parameters, stages, environment variables, Python
and npm packages, nodes, helper files under ``lib/`` and documents. Added to
``project_router`` (server.py) by ``project_routes``."""

from __future__ import annotations

import asyncio
import hashlib
from typing import Any, Callable

from fastapi import APIRouter, Body, Depends, HTTPException, Request
from fastapi.responses import Response
from pydantic import BaseModel, Field

from . import __version__, auth, catalogs
from .agent import TOOLS
from .envvars import EnvError
from .guide import TOPICS, topic_problem
from .http_util import FastJSON, etag_matches, query_params, resolve_params, weak_etag
from .npm import NpmError
from .packages import PackagesError
from .project import NODE_NAME, PARAM_TYPES, _hash as project_hash, coerce_param
from .routes_base import Ctx, EnvChangeApprove, EnvVarReq, FileWrite, _need
from .source_files import upload_max_bytes
from .store import clean_origin
from .workspace import Workspace, scheduler_mode


class NodeWrite(BaseModel):
    source: str
    kind: str | None = None
    # The file's hash (``source_hash`` of GET /nodes/{name}) the edit started
    # from: when the file has changed since, the save is refused with a 409
    # instead of putting this over someone else's change. Leave it out to
    # write whatever is there (the agent, the API, "Keep mine").
    base: str | None = Field(None, max_length=64)


class FileSave(FileWrite):
    # A document's or helper's hash (``source_hash`` of its GET) the edit
    # started from, as for NodeWrite: a file changed since is a 409, and an
    # empty ``base`` (an edit of a file that was not there) conflicts with one
    # that is there now. Leave it out to write whatever is there.
    base: str | None = Field(None, max_length=64)


class DocRestore(BaseModel):
    hash: str


class NodeCreate(BaseModel):
    name: str
    kind: str = "python"
    deps: list[str] = []
    description: str = ""
    source: str | None = None


class StageReq(BaseModel):
    nodes: list[str] = []
    title: str | None = None
    description: str | None = None


class ParamReq(BaseModel):
    type: str = "string"
    default: Any = None
    description: str = ""


class SettingsReq(BaseModel):
    name: str | None = None
    timezone: str | None = None
    description: str | None = None
    tags: list[str] | None = None


class PackagesEdit(BaseModel):
    add: list[str] = []
    remove: list[str] = []


class ManifestWrite(BaseModel):
    text: str


class CatalogInstallReq(BaseModel):
    manifest: dict[str, Any]


def source_hash(source: str | None) -> str | None:
    """A node file's content hash (the code revisions' ``hash``), for a save to
    say what it started from; None for a file that is not there."""
    return None if source is None else project_hash(source)


def _check_base(ws: Workspace, name: str, base: str) -> None:
    """Refuse a save that started from ``base`` when the node's file is no
    longer that (someone else saved, the agent wrote it, it was edited on
    disk): a 409 with what it is now and who saved it, so the page can show
    both and let the person pick. An empty ``base`` is an edit that started
    from no file: it conflicts with one that is there now."""
    try:
        now = ws.project.source(name)
    except KeyError:
        now = None
    _refuse_stale(ws, name, now, base, node=name)


def _check_file_base(ws: Workspace, rel: str, now: str | None, base: str) -> None:
    """``_check_base`` for a document or a helper file: ``rel`` its
    project-relative path, ``now`` its text (None when it is not there)."""
    _refuse_stale(ws, rel, now, base, path=rel)


def _refuse_stale(ws: Workspace, label: str, now: str | None, base: str, **which: str) -> None:
    """The 409 both checks give: ``which`` is ``node=`` or ``path=``, where
    to look up the revision that saved what is there now."""
    current = source_hash(now)
    if (current or "") == base:
        return
    rev = ws.store.code_revision_of(current, **which) if current else None
    raise HTTPException(409, {
        "message": f"{label} was changed since you opened it" + (f" (by {rev['author']})" if rev and rev.get("author") else ""),
        "conflict": True,
        "source": now,
        "source_hash": current,
        "revision": rev,
    })


def project_routes(r: APIRouter, get_ctx: Callable[..., Any]) -> None:
    """Add the routes for the project's settings and code to ``r``."""
    @r.get("/config")
    def config(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return {
            "ai_enabled": ctx.agent.enabled,
            "model": ctx.agent.label,
            "project": ctx.ws.project.name,
            "executor": type(ctx.ws.executor).__name__,
            "scheduler": scheduler_mode(),
            "version": __version__,
            "file_max_bytes": upload_max_bytes(),
        }

    @r.get("/access")
    def access(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """What this request may do here. A single project (``exuvia serve``)
        has no sharing: everyone who gets in can do everything. A hub answers
        this route itself, with the project's sharing (sharing.py)."""
        ident = auth.current()
        return {"role": "owner", "sharing": False, "people": False, "user": ident.as_dict() if ident else None}

    @r.post("/schedule/tick")
    async def schedule_tick(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Evaluate schedules now. Safe to call at any cadence; see Workspace.tick.
        ``next`` is when the following tick has work (null: nothing scheduled)."""
        started = await ctx.ws.tick()
        return {"started": started, "next": ctx.ws.next_fire_at()}

    @r.get("/guide")
    def guide(topic: str | None = None, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """How to write this project's nodes: the built-in agent's own
        instructions (exuvia conventions, parameters, project notes) and its
        tool list, for an outside agent that edits the project over HTTP
        (each tool runs at ``POST /tools/{name}``). ``topic``: that part of
        the instructions alone (``topics`` lists them, guide.py)."""
        if topic is not None:
            problem = topic_problem(topic)
            if problem:
                raise HTTPException(400, problem)
            return {"topic": topic, "instructions": ctx.agent.topic(topic)}
        tools = [{"name": t["name"], "description": t["description"], "input_schema": t["input_schema"]} for t in TOOLS]
        return {
            "instructions": ctx.agent.instructions(), "brief": ctx.agent.brief(),
            "topics": {name: about for name, (about, _, _) in TOPICS.items()}, "tools": tools,
        }

    @r.post("/tools/{name}")
    async def tool_call(name: str, request: Request, args: Any = Body(default=None), ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Run one of the agent's tools (``/guide`` lists them) with ``args``
        as its input; ``exuvia mcp --url`` relays MCP tool calls here. A tool
        that fails, or an input it rejects, is still a 200 with ``ok: false``
        and ``text`` saying why, for the calling model to read. Changes and
        runs are recorded as ``X-Exuvia-Origin``'s (default ``api``)."""
        from .routes_data import _deny_link_if_policy_protected

        if name in ("query_data", "search_data", "read_run", "read_timeline"):
            node_arg = (
                args.get("node").strip()
                if name == "search_data" and isinstance(args, dict) and isinstance(args.get("node"), str) and args.get("node").strip()
                else None
            )
            _deny_link_if_policy_protected(request, ctx, node_arg)
        if not any(t["name"] == name for t in TOOLS):
            raise HTTPException(404, f"no tool {name}")
        origin = clean_origin(request.headers.get("x-exuvia-origin"), "api")
        ok, text, extra = await ctx.agent.call_tool(name, {} if args is None else args, origin)
        return {"ok": ok, "text": text, **extra}

    def _with_project_instance(ws: Workspace, snap: dict[str, Any]) -> dict[str, Any]:
        ident = auth.current()
        if ident is not None and ident.method == "link":
            return snap
        return {**snap, "project_instance": ws.project_instance()}

    @r.get("/project", response_model=None)
    def project(request: Request, params: str | None = None, app: str | None = None, ctx: Ctx = Depends(get_ctx)) -> Any:
        from .app_policy import PolicyDeniedError, evaluate_policy
        from .routes_apps import APP_SCOPE

        resolved = resolve_params(ctx.ws, query_params(params))
        app_scope = getattr(request.state, "app_reader_scope", None)
        pid = ctx.ws.project_id or ctx.ws.project.root.name
        if app_scope is not None:
            host_app = request.scope.get(APP_SCOPE)
            target = app or (host_app.get("view") if isinstance(host_app, dict) else None)
            if not target or target not in app_scope:
                raise HTTPException(403, "this access is limited to an approved published app; open its app URL")
            try:
                info = dict(ctx.ws.view_info(target, resolved))
            except KeyError as e:
                raise HTTPException(404, f"no view {target}") from e
            entry = app_scope[target]
            allowed_reads = entry["approved_reads"]
            allowed_docs = entry["approved_docs"]
            policy_rec = entry.get("policy")
            if policy_rec is not None:
                try:
                    rp = evaluate_policy(
                        ctx.ws,
                        pid,
                        target,
                        policy_rec,
                        allowed_reads,
                        allowed_docs,
                        auth.current(),
                        entry.get("grant_roles") or frozenset(),
                        resolved,
                    )
                except PolicyDeniedError as e:
                    raise HTTPException(403, str(e)) from e
                eff_nodes = rp.allowed_nodes()
                info["reads"] = [n for n in info.get("reads", []) if n in eff_nodes]
                filtered_outputs = []
                for raw_o in info.get("outputs") or []:
                    onode = raw_o.get("node")
                    if onode not in eff_nodes:
                        continue
                    o = dict(raw_o)
                    o["artifact_id"] = rp.output_artifact_token(o.get("artifact_id"))
                    if o.get("kind") == "multi" and isinstance(o.get("parts"), list):
                        parts_out = []
                        for p in o["parts"]:
                            pr = rp.rule_for(onode, p.get("name"))
                            if pr is None:
                                continue
                            pe = dict(p)
                            if not pr.is_unrestricted_all:
                                pe["rows"] = None
                            parts_out.append(pe)
                        o["parts"] = parts_out
                    filtered_outputs.append(o)
                info["outputs"] = filtered_outputs
                info["docs"] = [d for d in info.get("docs", []) if rp.allows_doc(d)]
                info["actions"] = [a for a in info.get("actions", []) if a in ("copyLink", "openExternal")]
                info["live"] = [n for n in info.get("live", []) if n in eff_nodes]
                info["policy_roles"] = list(rp.roles)
                info["policy_version"] = rp.policy_version
            else:
                info["reads"] = [n for n in info.get("reads", []) if n in allowed_reads]
                info["outputs"] = [o for o in (info.get("outputs") or []) if o.get("node") in allowed_reads]
                info["docs"] = [d for d in info.get("docs", []) if d in allowed_docs]
                info["actions"] = [a for a in info.get("actions", []) if a in ("copyLink", "openExternal")]
                info["live"] = [n for n in info.get("live", []) if n in allowed_reads]
            info.pop("browser", None)
            body: dict[str, Any] = {
                "id": ctx.ws.project.root.name,
                "name": ctx.ws.project.name,
                "timezone": ctx.ws.project.config.get("timezone"),
                "params": [{"name": n, **spec, "value": resolved.get(n)} for n, spec in ctx.ws.project.params.items()],
                "views": [info],
                "nodes": [],
                "stages": [],
                "app_scoped": True,
            }
        else:
            ident = auth.current()
            if ident is not None and ident.method == "link":
                hub = getattr(request.app.state, "hub", None)
                app_access = getattr(hub, "app_access", None)
                if app_access is not None:
                    host_app = request.scope.get(APP_SCOPE)
                    target = app or (host_app.get("view") if isinstance(host_app, dict) else None)
                    if target and app_access.get_policy(pid, target) is not None:
                        raise HTTPException(
                            403,
                            "anonymous links cannot access an app protected by a data policy; "
                            "sign in with an authorized account",
                        )
            snap = ctx.ws.shared_snapshot(resolved)
            body = _with_project_instance(ctx.ws, snap)
        resp = FastJSON(body)
        tag = weak_etag("project", hashlib.blake2b(bytes(resp.body), digest_size=16).hexdigest())
        headers = {"ETag": tag, "Cache-Control": "private, no-cache"}
        if etag_matches(request.headers.get("if-none-match"), tag):
            return Response(status_code=304, headers=headers)
        for hk, hv in headers.items():
            resp.headers[hk] = hv
        return resp

    @r.patch("/project")
    def settings(body: SettingsReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        try:
            ctx.ws.set_settings(name=body.name, timezone=body.timezone, description=body.description, tags=body.tags)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return _with_project_instance(ctx.ws, ctx.ws.snapshot())

    def _can_manage_owner_policy(request: Request, ctx: Ctx) -> bool:
        from .sharing import at_least

        ident = auth.current()
        if ident is not None and ident.role == "admin":
            return True
        hub = getattr(request.app.state, "hub", None)
        if hub is not None and getattr(hub, "sharing", None) is not None:
            role = hub.sharing.current_role(ctx.ws.project_id or ctx.ws.project.root.name)
            return at_least(role, "owner")
        return True

    @r.get("/project/external-links")
    def external_links_get(request: Request, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Project external HTTPS citation allowlist and hub policy (#738)."""
        from .external_links import hub_allowed_domains, project_policy

        pol = project_policy(ctx.ws.project)
        hub_domains = hub_allowed_domains()
        return {
            "can_manage": _can_manage_owner_policy(request, ctx),
            "hub_enabled": bool(hub_domains),
            "hub_domains": hub_domains,
            "domains": pol["domains"],
            "allow_direct_urls": pol["allow_direct_urls"],
        }

    @r.put("/project/external-links")
    def external_links_put(
        request: Request,
        body: dict[str, Any] = Body(...),
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Update the project's approved external HTTPS citation domains (#738).
        Owner or hub administrator only; validated against hub policy."""
        from .external_links import hub_allowed_domains, normalize_project_policy

        if not _can_manage_owner_policy(request, ctx):
            raise HTTPException(403, "only the project owner or a hub administrator can change external link domains")
        try:
            clean = normalize_project_policy(body, check_hub=True)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        with ctx.ws.editing():
            ctx.ws.project.update_config(
                lambda cfg: (
                    cfg.__setitem__("external_links", clean)
                    if (clean["domains"] or clean["allow_direct_urls"])
                    else cfg.pop("external_links", None)
                )
            )
            ctx.ws.reload()
        hub_domains = hub_allowed_domains()
        return {
            "ok": True,
            "can_manage": True,
            "hub_enabled": bool(hub_domains),
            "hub_domains": hub_domains,
            "domains": clean["domains"],
            "allow_direct_urls": clean["allow_direct_urls"],
        }

    # -- parameters ----------------------------------------------------------
    @r.get("/params")
    def params_list(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Declared parameters, their current values, and every value run so far."""
        ws = ctx.ws
        now, seen = resolve_params(ws, None), ws.param_values()
        return {
            "params": [
                {"name": n, **spec, "value": now.get(n), "values": seen.get(n, [])}
                for n, spec in ws.project.params.items()
            ]
        }

    @r.put("/params/{name}")
    def param_put(name: str, body: ParamReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        if not NODE_NAME.match(name):
            raise HTTPException(400, "Parameter names must be snake_case identifiers.")
        if body.type not in PARAM_TYPES:
            raise HTTPException(400, f"type must be one of {', '.join(PARAM_TYPES)}")
        try:
            coerce_param(name, body.type, body.default, ctx.ws.project.today)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        ctx.ws.set_param(name, body.model_dump())
        return params_list(ctx)

    @r.delete("/params/{name}")
    def param_delete(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        ctx.ws.set_param(name, None)
        return params_list(ctx)

    # -- stages: steps of the graph on the canvas (exuvia.json `stages`) -------
    @r.get("/stages")
    def stages_list(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return {"stages": [g.to_dict() for g in ctx.ws.graph.stages.values()]}

    @r.put("/stages/{name}")
    def stage_put(name: str, body: StageReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Create or change a stage; its nodes move out of any other stage."""
        try:
            return ctx.ws.set_stage(name, body.nodes, body.title, body.description)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @r.delete("/stages/{name}")
    def stage_delete(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        if name not in ctx.ws.graph.stages:
            raise HTTPException(404, f"no stage named {name}")
        return ctx.ws.set_stage(name, None)

    # -- environment variables (envvars.py) -------------------------------------
    @r.get("/env")
    def env_list(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The project's variables (names, and plain values: a secret's value
        is never sent back), and the requests to set one that wait."""
        return ctx.ws.env_state()

    @r.put("/env/{name}")
    def env_put(name: str, body: EnvVarReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        try:
            ctx.ws.set_env_var(name, body.value, body.secret, locked=body.locked)
        except EnvError as e:
            raise HTTPException(400, str(e)) from e
        return ctx.ws.env_state()

    @r.delete("/env/{name}")
    def env_delete(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        ctx.ws.delete_env_var(name)
        return ctx.ws.env_state()

    @r.delete("/env/requests/{name}")
    def env_dismiss(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Turn down a request to set ``name`` (request_secret)."""
        ctx.ws.dismiss_env_request(name)
        return ctx.ws.env_state()

    @r.post("/env/changes/{name}")
    def env_change_approve(name: str, body: EnvChangeApprove, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Approve the proposed change to ``name`` (request_env): it is set,
        plain, to the proposed value. ``value`` is the one the person was
        shown: a 409 when the proposal changed since, a 404 when there is none."""
        try:
            ctx.ws.approve_env_change(name, body.value)
        except KeyError as e:
            raise HTTPException(404, f"no change to {name} waits for approval") from e
        except EnvError as e:
            raise HTTPException(409, str(e)) from e
        return ctx.ws.env_state()

    @r.delete("/env/changes/{name}")
    def env_change_decline(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Turn down the proposed change to ``name`` (request_env)."""
        ctx.ws.decline_env_change(name)
        return ctx.ws.env_state()

    # -- packages (the project's pyproject.toml; see packages.py) -------------------
    def _packages_error(e: Exception) -> HTTPException:
        return HTTPException(400, str(e).strip()[-4000:])

    @r.get("/packages")
    def packages_state(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The project's packages, their install status and log, and the
        agent's requests waiting for approval. Starts an install when the
        list changed on disk since the last one (an edit outside exuvia)."""
        ctx.ws.packages.prebuild()
        return ctx.ws.packages.state()

    @r.post("/packages")
    async def packages_edit(body: PackagesEdit, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Add requirements (``scipy``, ``acme-models>=2``; one without a
        version is pinned to the version it resolves to) and/or remove
        packages by name. The edit is checked against exuvia's own versions
        first: one that does not resolve is a 400 with uv's explanation and
        leaves pyproject.toml as it was. The install then runs in the
        background (``packages`` events)."""
        pk = ctx.ws.packages
        try:
            if body.remove:
                await asyncio.to_thread(pk.remove, body.remove)
            if body.add:
                await asyncio.to_thread(pk.add, body.add)
        except PackagesError as e:
            raise _packages_error(e) from e
        return pk.state()

    @r.put("/packages/manifest")
    async def packages_manifest(body: ManifestWrite, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Replace pyproject.toml as a whole, then install from it."""
        try:
            return await asyncio.to_thread(ctx.ws.packages.write_manifest, body.text)
        except PackagesError as e:
            raise _packages_error(e) from e

    @r.post("/packages/retry")
    def packages_retry(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Install the current list again after a failure (a registry that
        was down, credentials that were fixed)."""
        return ctx.ws.packages.retry()

    @r.post("/packages/requests/{request_id}/approve")
    async def packages_approve(request_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Add the packages an agent asked for."""
        try:
            return await asyncio.to_thread(ctx.ws.packages.approve, request_id)
        except KeyError:
            raise HTTPException(404, f"no package request {request_id}") from None
        except PackagesError as e:
            raise _packages_error(e) from e

    @r.delete("/packages/requests/{request_id}")
    def packages_dismiss(request_id: int, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.ws.packages.dismiss(request_id)
        except KeyError:
            raise HTTPException(404, f"no package request {request_id}") from None

    # -- npm packages for views (the project's package.json; see npm.py) -------------
    @r.get("/npm")
    def npm_state(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The npm packages the project's views may import, from its package.json."""
        return ctx.ws.npm.state()

    @r.post("/npm")
    async def npm_edit(body: PackagesEdit, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Add packages (``recharts``, ``recharts@^2``; one without a version
        is pinned to the exact version the CDN resolves it to) and/or remove
        packages by name. Each one added is checked on the CDN first: a
        package it cannot serve is a 400 and leaves package.json as it was."""
        npm = ctx.ws.npm
        try:
            if body.remove:
                await asyncio.to_thread(npm.remove, body.remove)
            if body.add:
                await asyncio.to_thread(npm.add, body.add)
        except NpmError as e:
            raise HTTPException(400, str(e)) from e
        return npm.state()

    # -- nodes -----------------------------------------------------------------
    @r.get("/nodes/{name}")
    def get_node(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        ws = ctx.ws
        _need(ws, name)
        node = ws.graph.nodes.get(name)
        source = ws.project.source(name)
        return {
            "name": name, "source": source, "source_hash": source_hash(source),
            "node": node.to_dict() if node else None,
        }

    @r.put("/nodes/{name}")
    def put_node(name: str, body: NodeWrite, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        with ctx.ws.editing():
            if body.base is not None:
                _check_base(ctx.ws, name, body.base)
            try:
                ctx.ws.project.write_node(name, body.source, body.kind)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            ctx.ws.reload()
            # As it reads back (a \r\n reads as \n): the hash a GET gives.
            saved = source_hash(ctx.ws.project.source(name))
        # The project, and the file's hash as saved: the base of the next save from the same editor.
        return {**ctx.ws.snapshot(), "source_hash": saved}

    @r.post("/nodes")
    def create_node(body: NodeCreate, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        ws = ctx.ws
        if not NODE_NAME.match(body.name):
            raise HTTPException(400, "Node names must be snake_case identifiers.")
        if ws.project.path_for(body.name):
            raise HTTPException(409, f"{body.name} already exists")
        src = body.source or ws.project.template(body.name, body.kind, body.deps, body.description)
        with ws.editing():
            try:
                ws.project.write_node(body.name, src, body.kind)
            except ValueError as e:
                raise HTTPException(400, str(e)) from e
            ws.reload()
        return ws.snapshot()

    @r.delete("/nodes/{name}")
    def delete_node(name: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        _need(ctx.ws, name)
        with ctx.ws.editing():
            ctx.ws.project.delete_node(name)
            ctx.ws.reload()
        return ctx.ws.snapshot()

    # -- helper files (lib/**/*.py) ---------------------------------------------
    @r.get("/files")
    def files_list(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Shared helper modules under ``lib/`` and the nodes that import each."""
        return {"files": ctx.ws.helpers()}

    @r.get("/files/{path:path}")
    def file_get(path: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.ws.read_helper(path)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, f"no file {path}") from e

    @r.put("/files/{path:path}")
    def file_put(path: str, body: FileSave, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Write a helper. With ``base`` (the ``source_hash`` its GET gave),
        a file changed since is a 409 conflict, as for a node."""
        ws = ctx.ws
        try:
            with ws.editing():  # check and write under one hold
                if body.base is not None:
                    try:
                        now: str | None = ws.project.read_helper(path)
                    except KeyError:
                        now = None
                    _check_file_base(ws, path, now, body.base)
                return ws.write_helper(path, body.source)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e

    @r.delete("/files/{path:path}")
    def file_delete(path: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return ctx.ws.delete_helper(path)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, f"no file {path}") from e

    # -- documents (README.md, docs/**/*.md) --------------------------------------
    def _doc_call(fn: Callable[..., Any], *args: Any) -> Any:
        """A bad path is 400, a document that is not there 404."""
        try:
            return fn(*args)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, f"no document {e.args[0]}") from e

    @r.get("/docs")
    def docs_list(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """The project's README.md and its documents under ``docs/``."""
        return {"docs": ctx.ws.docs()}

    @r.get("/docs/{path:path}")
    def doc_get(path: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return _doc_call(ctx.ws.read_doc, path)

    @r.put("/docs/{path:path}")
    def doc_put(path: str, body: FileSave, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Write a document. With ``base`` (the ``source_hash`` its GET gave),
        a document changed since is a 409 conflict, as for a node."""
        ws = ctx.ws
        with ws.editing():  # check and write under one hold
            if body.base is not None:
                rel, _ = _doc_call(ws.project.doc_file, path)
                try:
                    now: str | None = ws.project.read_doc(rel)[1]
                except KeyError:
                    now = None
                _check_file_base(ws, rel, now, body.base)
            return _doc_call(ws.write_doc, path, body.source)

    @r.delete("/docs/{path:path}")
    def doc_delete(path: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return _doc_call(ctx.ws.delete_doc, path)

    @r.post("/docs-restore/{path:path}")
    def doc_restore(path: str, body: DocRestore, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        return _doc_call(ctx.ws.restore_doc, path, body.hash)

    # -- data catalog plugins (catalogs.py) -------------------------------------
    @r.get("/catalogs")
    def catalogs_list(ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Discovered data catalog plugins (bundled, package entry points, host,
        and project-local ``catalogs/*.json``) with readiness status, and
        ``invalid``: the project's manifests that are not valid, and why."""
        return catalog_list(ctx.ws)

    def catalog_list(ws: Workspace) -> dict[str, Any]:
        return {
            "catalogs": catalogs.workspace_catalogs(ws),
            "invalid": catalogs.invalid_project_catalogs(ws.project.root),
        }

    @r.get("/catalogs/{cid}")
    def catalog_get(cid: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        try:
            return catalogs.workspace_catalog(ctx.ws, cid)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e

    @r.get("/catalogs/{cid}/browse")
    async def catalog_browse(
        cid: str,
        schema: str | None = None,
        table: str | None = None,
        limit: int = 20,
        ctx: Ctx = Depends(get_ctx),
    ) -> dict[str, Any]:
        """Browse schemas, tables, or a bounded live preview of a data catalog plugin."""
        try:
            return await asyncio.to_thread(
                catalogs.browse_catalog,
                ctx.ws,
                cid,
                schema=schema,
                table=table,
                limit=limit,
            )
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        except KeyError as e:
            raise HTTPException(404, str(e.args[0])) from e
        except Exception as e:
            raise HTTPException(502, f"Could not browse catalog {cid!r}: {e}") from e

    @r.post("/catalogs/install")
    def catalog_install(body: CatalogInstallReq, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Install a declarative data catalog manifest JSON into this project's
        ``catalogs/<id>.json``."""
        try:
            with ctx.ws.editing():
                installed = catalogs.install_project_catalog(ctx.ws.project.root, body.manifest)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        return {"installed": catalogs.workspace_catalog(ctx.ws, installed["id"]), **catalog_list(ctx.ws)}

    @r.delete("/catalogs/{cid}")
    def catalog_delete(cid: str, ctx: Ctx = Depends(get_ctx)) -> dict[str, Any]:
        """Remove a project-installed catalog manifest (``catalogs/<cid>.json``)."""
        try:
            with ctx.ws.editing():
                removed = catalogs.remove_project_catalog(ctx.ws.project.root, cid)
        except ValueError as e:
            raise HTTPException(400, str(e)) from e
        if not removed:
            raise HTTPException(404, f"No project-installed catalog named {cid!r}.")
        return catalog_list(ctx.ws)
