"""A project's views (``views/<name>/``): their state for a parameter set,
what browsers report about them (renders, console logs), scripts replayed
in them, refreshing their live nodes, and reading and writing their files.
``ViewsMixin`` is that part of ``Workspace`` (workspace.py);
``check_view_steps`` checks a script's steps."""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
import uuid
from typing import Any

from .npm import bare_imports
from .outputs import output_parts
from .project import VIEW_MANIFEST, View, is_asset

# A view's console as a browser reports it (Workspace.log_view): the levels
# kept, how many entries of one frame, how long one may be, and how many
# frames' logs are kept for a version (the workbench's check out of sight,
# the Views pane, someone else's page).
VIEW_LOG_LEVELS = ("debug", "log", "info", "warn", "error")
VIEW_LOG_MAX = 300
VIEW_LOG_TEXT_CHARS = 2000
VIEW_LOG_RENDERS = 4
# A script replayed in a view by an open workbench (Workspace.run_view_script):
# how long it waits for a page to take it, how long the page then has, how
# many steps one may hold, and the frame it runs in.
VIEW_TASK_CLAIM_S = 6.0
VIEW_TASK_RUN_S = 70.0
VIEW_STEPS_MAX = 40
VIEW_STEP_ACTIONS = ("click", "hover", "fill", "press", "drag", "wait_for", "wait_ms", "eval", "read")
VIEW_TASK_SIZE = (1024, 720)


def _log_entry(e: dict[str, Any]) -> dict[str, Any]:
    """One entry of a view's console as ``Workspace.log_view`` keeps it.
    Raises ValueError when it is not one."""
    level, phase = e.get("level"), e.get("phase")
    if level not in VIEW_LOG_LEVELS:
        raise ValueError(f"unknown level {level!r}: one of {', '.join(VIEW_LOG_LEVELS)}")
    if phase not in (None, "compile", "runtime"):
        raise ValueError(f"unknown phase {phase!r}")
    text = str(e.get("text") or "")
    if len(text) > VIEW_LOG_TEXT_CHARS:
        text = text[:VIEW_LOG_TEXT_CHARS] + "…"
    line, ms = e.get("line"), e.get("ms")
    return {
        "level": level,
        "text": text,
        "file": str(e["file"])[:512] if e.get("file") else None,
        "line": int(line) if isinstance(line, (int, float)) and line > 0 else None,
        "ms": max(0, int(ms)) if isinstance(ms, (int, float)) else None,
        "phase": phase,
    }


def _place(value: Any, what: str) -> list[Any]:
    """A point of an element, `[x, y]`: each a number of pixels from its left
    or top edge, or a share of it (`"25%"`)."""
    ok = isinstance(value, (list, tuple)) and len(value) == 2 and all(
        (isinstance(c, (int, float)) and not isinstance(c, bool)) or (isinstance(c, str) and re.fullmatch(r"\s*-?\d+(\.\d+)?\s*(%|px)?\s*", c))
        for c in value
    )
    if not ok:
        raise ValueError(f'{what} is [x, y] within the element: pixels from its left and top (120), or a share ("25%")')
    return list(value)


def check_view_steps(steps: Any) -> list[dict[str, Any]]:
    """The steps of a script to replay in a view (``Workspace.run_view_script``;
    the browser's side is ui/src/views/script.ts), checked: each names one
    action of ``VIEW_STEP_ACTIONS`` and what goes with it. Raises ValueError
    saying which step is wrong and how to write it."""
    if not isinstance(steps, list) or not steps:
        raise ValueError("`steps` is a list of at least one step")
    if len(steps) > VIEW_STEPS_MAX:
        raise ValueError(f"at most {VIEW_STEPS_MAX} steps")
    out = []
    for i, step in enumerate(steps, 1):
        try:
            if not isinstance(step, dict):
                raise ValueError("a step is an object")
            named = [a for a in VIEW_STEP_ACTIONS if a in step]
            if len(named) > 1:  # the browser would do the first and skip the rest
                raise ValueError(f"a step does one thing, and this one names {' and '.join(named)}: "
                                 "make each its own step")
            if not named:
                raise ValueError(f"a step names one of {', '.join(VIEW_STEP_ACTIONS)}")
            action = named[0]
            also = {"click": ("at",), "hover": ("at",), "fill": ("value",), "press": ("on",), "drag": ("from", "to", "moves"), "wait_for": ("timeout",)}
            unknown = sorted(set(step) - {action, *also.get(action, ())})
            if unknown:
                raise ValueError(f"{action} does not take {', '.join(unknown)}")
            what = step[action]
            if action == "wait_ms":
                if isinstance(what, bool) or not isinstance(what, (int, float)) or not 0 <= what <= 15000:
                    raise ValueError("wait_ms is a number of milliseconds, at most 15000")
            elif not isinstance(what, str) or not what.strip():
                kind = "an expression" if action == "eval" else "a key (Enter, Escape, a)" if action == "press" else "a selector"
                raise ValueError(f"{action} takes {kind}")
            clean = {action: what}
            if "at" in step:
                clean["at"] = _place(step["at"], "at")
            if action == "fill":
                if not isinstance(step.get("value"), str):
                    raise ValueError("fill takes `value`, the text to type")
                clean["value"] = step["value"]
            if "on" in step:
                if not isinstance(step["on"], str) or not step["on"].strip():
                    raise ValueError("`on` is a selector")
                clean["on"] = step["on"]
            if action == "drag":
                if "from" not in step or "to" not in step:
                    raise ValueError("drag takes `from` and `to`, each [x, y] within the element")
                clean["from"], clean["to"] = _place(step["from"], "from"), _place(step["to"], "to")
                if "moves" in step:
                    if isinstance(step["moves"], bool) or not isinstance(step["moves"], int) or not 1 <= step["moves"] <= 60:
                        raise ValueError("`moves` is a whole number from 1 to 60")
                    clean["moves"] = step["moves"]
            if "timeout" in step:
                if isinstance(step["timeout"], bool) or not isinstance(step["timeout"], (int, float)) or not 0 <= step["timeout"] <= 15000:
                    raise ValueError("`timeout` is a number of milliseconds, at most 15000")
                clean["timeout"] = step["timeout"]
            out.append(clean)
        except ValueError as e:
            raise ValueError(f"step {i}: {e}") from None
    return out


class ViewsMixin:
    """The views of a ``Workspace``. Keeps what browsers said about them in
    ``_view_reports``, ``_last_view_report``, ``_view_logs`` and
    ``_view_tasks``, and the live refreshes it started in ``_live_pending``
    (all made by ``Workspace.__init__``). Uses the workspace's ``project``,
    ``graph``, ``bus`` and ``npm``, its ``status()``, ``resolve_params()``,
    ``editing()``, ``reload()``, ``spawn()`` and ``run()``, and the runs in
    flight (``_inflight``, read by ``refresh_view``)."""

    # -- views ---------------------------------------------------------------
    def _view_dict(self, view: View, status: dict[str, dict[str, Any]]) -> dict[str, Any]:
        """A view with its state for one parameter set, derived from the nodes
        it reads: ``ready`` when each has a fresh output, ``missing`` when one
        has none yet, ``stale`` when one has an output that is out of date
        (or being refreshed), ``error`` when the view itself is broken.
        ``outputs`` lists, per read node, the output the view would show now
        (``artifact_id`` names its stored file, see /artifacts)."""
        outputs = []
        for n in view.reads:
            st = status.get(n)
            if st is None:
                continue  # an unknown node: already the view's parse_error
            out = {"node": n, "state": st["state"], "artifact_id": st["artifact_id"], "kind": st["output_kind"]}
            if st["output_kind"] == "multi":
                out["parts"] = output_parts(st["schema"])
            outputs.append(out)
        live = self._view_live(view)
        missing = [o["node"] for o in outputs if not o["artifact_id"]]
        stale = [f"{o['node']} ({o['state']})" for o in outputs if o["artifact_id"] and o["state"] != "fresh"]
        if view.parse_error:
            state, reason = "error", view.parse_error
        elif missing:
            state, reason = "missing", f"no output yet: {', '.join(missing)}"
        elif stale:
            state, reason = "stale", f"out of date: {', '.join(stale)}"
        else:
            state, reason = "ready", None
        out = {**view.to_dict(), "state": state, "reason": reason, "outputs": outputs, "live": live}
        sig = self.npm.signature()
        if sig:  # the npm packages a view may import are part of what it runs
            out["hash"] = hashlib.sha256(f"{out['hash']}\0{sig}".encode()).hexdigest()[: len(out["hash"]) or 16]
        rep = self._view_reports.get(view.name)
        seen = ("phase", "error", "file", "line", "at")
        out["browser"] = {k: rep.get(k) for k in seen} if rep and rep["hash"] == out["hash"] else None
        return out

    def report_view(
        self, name: str, digest: str, phase: str, error: str | None = None, file: str | None = None, line: int | None = None
    ) -> None:
        """What a browser saw rendering version ``digest`` of a view (its
        ``hash`` in ``views``): ``rendered``, or a ``compile`` or ``runtime``
        error with its message, file and line. A view's code runs only in a
        browser, so this is how the server (and the agent, through
        ``browser`` in ``views``) learns that it crashed. An error stands
        until the view changes: a later ``rendered`` of the same version
        (another page, or the same page after the error) does not clear it.
        Raises KeyError when there is no such view."""
        if name not in self.graph.views:
            raise KeyError(name)
        if phase not in ("rendered", "compile", "runtime"):
            raise ValueError(f"unknown phase {phase!r}")
        now = time.time()
        self._last_view_report = now
        was = self._view_reports.get(name)
        if phase == "rendered" and was and was["hash"] == digest and was["phase"] != "rendered":
            return
        self._view_reports[name] = {
            "hash": digest, "phase": phase, "error": (error or "")[:2000] or None, "file": file, "line": line, "at": now,
        }
        self.bus.touch()  # a view's ``browser`` in the snapshot changed (shared_snapshot)

    def log_view(self, name: str, digest: str, render: str, entries: list[dict[str, Any]]) -> None:
        """What version ``digest`` of a view wrote to the console of the
        frame ``render`` (an id the page makes up for each frame it loads),
        and the errors it threw there, in order: each entry is ``{level,
        text, file, line, ms, phase}``, ``level`` one of ``VIEW_LOG_LEVELS``,
        ``ms`` since the frame loaded, ``phase`` (``compile`` or ``runtime``)
        on an error that was thrown rather than logged. Like ``report_view``,
        this is how the server learns what only a browser sees. An entry the
        same as the one before it is counted, not kept twice; a frame's log
        holds ``VIEW_LOG_MAX`` entries and says how many came after.
        Raises KeyError when there is no such view, ValueError on a bad entry."""
        if name not in self.graph.views:
            raise KeyError(name)
        clean = [_log_entry(e) for e in entries]
        now = time.time()
        self._last_view_report = now
        log = self._view_logs.get(name)
        if log is None or log["hash"] != digest:
            log = self._view_logs[name] = {"hash": digest, "renders": {}}
        renders = log["renders"]
        one = renders.setdefault(render, {"entries": [], "more": 0, "started": now, "at": now})
        one["at"] = now
        for e in clean:
            last = one["entries"][-1] if one["entries"] else None
            if last and all(last[k] == e[k] for k in ("level", "text", "file", "line", "phase")):
                last["count"] += 1
            elif len(one["entries"]) >= VIEW_LOG_MAX:
                one["more"] += 1
            else:
                one["entries"].append({**e, "count": 1})
        while len(renders) > VIEW_LOG_RENDERS:  # the frames heard from longest ago go
            del renders[min(renders, key=lambda r: renders[r]["at"])]

    def view_log(self, name: str) -> dict[str, Any]:
        """The console of a view's current version: ``browser`` (what a
        browser saw rendering it, as in ``views``; null when none has) and
        the ``entries`` of the frame heard from last (``log_view``), with
        ``more`` (entries past ``VIEW_LOG_MAX``, not kept), ``at`` (when it
        last wrote) and ``renders`` (how many frames reported a console for
        this version). A frame that wrote nothing reports nothing, so no
        entries for a version that rendered means a silent console.
        Raises KeyError when there is no such view."""
        info = self.view_info(name)
        log = self._view_logs.get(name)
        renders = log["renders"] if log and log["hash"] == info["hash"] else {}
        last = max(renders.values(), key=lambda r: r["at"]) if renders else None
        return {
            "name": name,
            "hash": info["hash"],
            "state": info["state"],
            "browser": info["browser"],
            "entries": [dict(e) for e in last["entries"]] if last else [],
            "more": last["more"] if last else 0,
            "at": last["at"] if last else None,
            "renders": len(renders),
        }

    async def run_view_script(
        self, name: str, steps: list[dict[str, Any]], width: int | None = None, height: int | None = None, dark: bool | None = None
    ) -> dict[str, Any]:
        """Replay ``steps`` (``check_view_steps``) in the view's current
        version, in a frame of ``width`` by ``height`` pixels that an open
        workbench loads out of sight, and return what happened: ``{view,
        hash, width, height, dark, steps, requests, console}``, ``steps``
        holding ``{ok, ms, said, value, error}`` for each step that ran (the
        first to fail is the last), ``requests`` what the view asked the
        page for from when the steps began, ``console`` what the frame
        wrote to its console and threw, from its load. ``error`` instead of
        ``steps`` says why nothing was replayed: the view did not render,
        or no page took the script (``claimed`` false: no workbench is open
        on this project for someone who can edit it).

        A view's code runs only in a browser, so the server asks one: every
        open workbench hears of the script (a ``view_task`` event), the
        first to claim it runs it and posts the result. The steps happen in
        the view's sandboxed frame, as events the browser does not take for
        a person's, so they can set off none of the view's actions.
        Raises KeyError (no such view) or ValueError (bad steps or size, or
        a view that can't be rendered)."""
        steps = check_view_steps(steps)
        info = self.view_info(name)
        if info["state"] == "error":
            raise ValueError(f"view {name} can't be rendered: {info['reason']}")
        size = []
        for given, default, word in ((width, VIEW_TASK_SIZE[0], "width"), (height, VIEW_TASK_SIZE[1], "height")):
            if given is None:
                given = default
            if isinstance(given, bool) or not isinstance(given, int) or not 200 <= given <= 2400:
                raise ValueError(f"`{word}` is a number of pixels from 200 to 2400")
            size.append(given)
        task_id = uuid.uuid4().hex[:12]
        task: dict[str, Any] = {
            "id": task_id, "view": name, "hash": info["hash"], "steps": steps, "width": size[0], "height": size[1],
            "dark": dark if isinstance(dark, bool) else None, "claimed": None, "result": None,
        }
        self._view_tasks[task_id] = task
        base = {"view": name, "hash": info["hash"], "width": size[0], "height": size[1]}
        try:
            self.bus.publish({"type": "view_task", "id": task_id, "view": name})
            started = time.monotonic()
            while task["result"] is None:
                waited = time.monotonic() - started
                if task["claimed"] is None and waited >= VIEW_TASK_CLAIM_S:
                    return {**base, "claimed": False, "error": "no open workbench took the script"}
                if waited >= VIEW_TASK_CLAIM_S + VIEW_TASK_RUN_S:
                    return {**base, "claimed": True, "error": "the page that took the script did not answer"}
                await asyncio.sleep(0.05)
            return {**base, "claimed": True, **task["result"]}
        finally:
            self._view_tasks.pop(task_id, None)

    def claim_view_task(self, name: str, task_id: str) -> dict[str, Any]:
        """Take a script to replay (``run_view_script``): the page that calls
        first gets ``{id, view, steps, width, height, dark}``. Raises
        KeyError when it is not waiting any more, ValueError when another
        page has it."""
        task = self._view_tasks.get(task_id)
        if task is None or task["view"] != name:
            raise KeyError(task_id)
        if task["claimed"] is not None:
            raise ValueError("another page is running this script")
        task["claimed"] = time.time()
        return {k: task[k] for k in ("id", "view", "steps", "width", "height", "dark")}

    def finish_view_task(self, name: str, task_id: str, result: dict[str, Any]) -> None:
        """What the page that claimed a script made of it: ``{error}`` or
        ``{steps, requests}``, with ``console`` (entries as ``log_view``
        takes them) and ``dark``. Raises KeyError when nobody waits for it
        any more, ValueError on a result that is not one."""
        task = self._view_tasks.get(task_id)
        if task is None or task["view"] != name or task["claimed"] is None:
            raise KeyError(task_id)
        clean: dict[str, Any] = {"dark": bool(result.get("dark")), "console": [_log_entry(e) for e in (result.get("console") or [])[:VIEW_LOG_MAX]]}
        if result.get("error"):
            clean["error"] = str(result["error"])[:VIEW_LOG_TEXT_CHARS]
        else:
            done = result.get("steps")
            if not isinstance(done, list) or len(done) > len(task["steps"]):
                raise ValueError("`steps` holds a result for each step that ran")
            clean["steps"] = [
                {
                    "ok": bool(s.get("ok")),
                    "ms": max(0, int(s["ms"])) if isinstance(s.get("ms"), (int, float)) else None,
                    **{k: str(s[k])[:6000] for k in ("said", "value", "error") if s.get(k) is not None},
                }
                for s in done
            ]
            clean["requests"] = [
                {
                    "method": str(r.get("method"))[:40],
                    "what": str(r.get("what") or "")[:400],
                    "ms": max(0, int(r["ms"])) if isinstance(r.get("ms"), (int, float)) else None,
                    **({"error": str(r["error"])[:400]} if r.get("error") else {}),
                }
                for r in (result.get("requests") or [])[:200]
                if isinstance(r, dict)
            ]
        task["result"] = clean

    def views_watched(self, within: float = 1800) -> bool:
        """Whether a browser has reported rendering a view lately: a workbench
        that renders each new version of a view is open."""
        return time.time() - self._last_view_report < within

    def _view_live(self, view: View) -> list[str]:
        """The live nodes a view depends on: those it reads and those
        upstream of them (see ``Node.live``), in run order."""
        g = self.graph
        reads = [n for n in view.reads if n in g.nodes]
        around = set(reads).union(*(g.ancestors(n) for n in reads)) if reads else set()
        live = {n for n in around if g.nodes[n].live is not None and not g.nodes[n].parse_error}
        try:
            return g.topo_order(live) if live else []
        except ValueError:
            return sorted(live)

    def refresh_view(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """Re-run the live nodes a view depends on, for one parameter set, as
        the view is opened: the view shows what is stored now and updates
        when the new outputs land. A live node runs unless it is already
        running (or about to) for these parameters, or its output is newer
        than its ``live`` seconds; the nodes between it and what the view
        reads are rechecked after it, so the view's reads come up to date
        in the same batch. Never waits for the runs. Raises KeyError when
        there is no such view.

        Returns ``{"live", "started", "skipped", "params"}``: the view's live
        nodes, the ones re-run now, and why each other one was not."""
        self.graph = self.project.load()
        view = self.graph.views.get(name)
        if view is None:
            raise KeyError(name)
        g = self.graph
        params = self.resolve_params(params)
        live = self._view_live(view)
        status = self.status(params) if live else {}
        now = time.time()
        started: list[str] = []
        skipped: dict[str, str] = {}
        keys: dict[str, str] = {}
        for n in live:
            st = status[n]
            keys[n] = st["params_key"]
            age = now - st["finished_at"] if st.get("finished_at") else None
            if (n, keys[n]) in self._inflight or (n, keys[n]) in self._live_pending:
                skipped[n] = "already running"
            elif st["state"] == "fresh" and age is not None and age < (g.nodes[n].live or 0):
                skipped[n] = f"refreshed {int(age)}s ago"
            else:
                started.append(n)
        if started:
            reads = {n for n in view.reads if n in g.nodes}
            # What the view reads, between a live node and the view: re-run
            # after it when its output changed, cached otherwise.
            below = set().union(*(g.descendants(n) for n in started))
            between = (reads.union(*(g.ancestors(r) for r in reads)) & below) - set(started)
            pending = {(n, keys[n]) for n in started}
            self._live_pending |= pending

            async def go() -> None:
                try:
                    await self.run(
                        sorted(set(started) | between), params=params, force=set(started), recheck=between, trigger="live"
                    )
                finally:
                    self._live_pending -= pending

            self.spawn(go())
        return {"live": live, "started": started, "skipped": skipped, "params": params}

    def views(self, params: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        st = self.status(params)
        return [self._view_dict(v, st) for v in self.graph.views.values()]

    def view_info(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """One view as ``views`` lists it. Raises KeyError when it does not exist."""
        view = self.graph.views.get(name)
        if view is None:
            raise KeyError(name)
        return self._view_dict(view, self.status(params))

    def read_view(self, name: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        """A view, its parsed manifest (null when ``view.json`` is missing or
        not JSON) and the source of every file (a picture or font's is its
        data: URL). Raises KeyError / ValueError."""
        self.project.view_dir(name)
        info = self.view_info(name, params)
        sources = []
        for rel in info["files"]:
            try:
                sources.append({"path": rel, "source": self.project.read_view_file(name, rel)})
            except (KeyError, OSError, ValueError):
                continue  # removed, not text or an asset that is too big (the view's parse_error)
        text = next((f["source"] for f in sources if f["path"] == VIEW_MANIFEST), None)
        try:
            manifest = json.loads(text) if text is not None else None
        except json.JSONDecodeError:
            manifest = None
        return {**info, "manifest": manifest, "sources": sources}

    def view_packages(self, name: str) -> dict[str, Any]:
        """The npm modules a view needs: for each bare import of its code of
        a package in the project's package.json, the modules it is made of,
        fetched through the cache (npm.Npm.modules). Raises KeyError / ValueError."""
        self.project.view_dir(name)
        view = self.graph.views.get(name)
        if view is None:
            raise KeyError(name)
        sources: dict[str, str] = {}
        for rel in view.files:
            if is_asset(rel):
                continue
            try:
                sources[rel] = self.project.read_view_file(name, rel)
            except (KeyError, OSError, UnicodeDecodeError):
                continue
        return self.npm.modules(bare_imports(sources))

    def view_bundle(self, name: str) -> dict[str, Any]:
        """Compile a view (its files and declared npm packages) into a CJS
        bundle, CSS list and view-only line map for the iframe runtime
        (exuvia/view_bundle.py). Raises KeyError / ValueError."""
        from .npm import NpmError
        from .view_bundle import bundle_view_sources

        self.project.view_dir(name)
        view = self.graph.views.get(name)
        if view is None:
            raise KeyError(name)
        info = self.view_info(name)
        files: dict[str, str] = {}
        code_sources: dict[str, str] = {}
        for rel in view.files:
            try:
                text = self.project.read_view_file(name, rel)
            except (KeyError, OSError, ValueError):
                continue
            files[rel] = text
            if not is_asset(rel):
                code_sources[rel] = text
        try:
            pkgs = self.npm.modules(bare_imports(code_sources))
        except NpmError as e:
            pkgs = {"declared": [], "entries": {}, "modules": {}, "errors": {}, "error": str(e)}
        bundled = bundle_view_sources(view.entry, files, packages=pkgs, npm=self.npm)
        return {
            "name": view.name,
            "title": view.title,
            "entry": view.entry,
            "reads": list(view.reads),
            "docs": list(view.docs),
            "actions": list(view.actions),
            "hash": info["hash"],
            "has_cdn_errors": bool(pkgs.get("errors") or pkgs.get("error")),
            **bundled,
        }

    def check_view_compile(self, name: str) -> dict[str, Any] | None:
        """Fast offline compile check for ``name`` (returns ``{message, file, line}``
        on syntax/import error, or ``None`` when valid or incomplete)."""
        from .npm import NpmError, declared as declared_npm
        from .view_bundle import check_view_compile

        view = self.graph.views.get(name)
        if view is None or view.parse_error:
            return None
        files: dict[str, str] = {}
        for rel in view.files:
            try:
                files[rel] = self.project.read_view_file(name, rel)
            except (KeyError, OSError, ValueError):
                continue
        if view.entry not in files:
            return None
        try:
            declared = sorted(declared_npm(self.project.root))
        except NpmError:
            declared = []
        return check_view_compile(view.entry, files, declared=declared)

    def write_view_manifest(self, name: str, manifest: dict[str, Any]) -> dict[str, Any]:
        """Create or replace a view's manifest (creates the view)."""
        with self.editing():
            self.project.write_view_manifest(name, manifest)
            self.reload()
        return self.view_info(name)

    def write_view_file(self, name: str, rel: str, source: str) -> dict[str, Any]:
        """Write one file of a view (creating the view folder if needed)."""
        with self.editing():
            self.project.write_view_file(name, rel, source)
            self.reload()
        return self.view_info(name)

    def delete_view_file(self, name: str, rel: str) -> dict[str, Any]:
        with self.editing():
            self.project.delete_view_file(name, rel)
            self.reload()
        return self.view_info(name)

    def delete_view(self, name: str) -> dict[str, Any]:
        with self.editing():
            self.project.delete_view(name)
            self.reload()
        return {"deleted": name}
