"""exuvia — an AI-first DAG workbench.

A exuvia project is a folder of node files under ``nodes/``. Each file is one
node; its upstream dependencies are the function's parameter names (Python) or
the node names referenced as tables (SQL). The graph is read statically, so a
node with a syntax error still shows up in the graph.

    import exuvia

    @exuvia.node(schedule="0 17 * * 1-5")
    def daily_returns(prices):
        '''Log returns per ticker.'''
        ...

Run parameters (declared in ``exuvia.json``) make a run reproducible: a node
that lists ``params=["as_of"]`` reads the value with ``exuvia.param("as_of")``,
and its outputs and history are kept per parameter value.
"""

from __future__ import annotations

import time as _time
from collections.abc import Mapping
from typing import Any, BinaryIO, Callable


def __getattr__(name: str) -> Any:
    if name == "__version__":
        from importlib.metadata import PackageNotFoundError, version

        try:  # the installed package's version, which comes from its git tag
            val = version("exuvia")
        except PackageNotFoundError:  # imported from a source tree that is not installed
            val = "0.0.0"
        globals()["__version__"] = val
        return val
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")

# When this process imported exuvia (monotonic). The server reports the time
# since then as `uptime_s` on /healthz, so a host that starts it can tell its
# own start-up time apart from the container's or VM's.
_STARTED = _time.monotonic()

# Set by the runner inside a node process: {"node": str, "params": {name: value}}.
# ``params`` holds only the parameters the running node declared.
_runtime: dict[str, Any] | None = None
_MISSING: Any = object()


def node(
    fn: Callable[..., Any] | None = None,
    *,
    schedule: str | None = None,
    cascade: bool = True,
    chart: dict[str, Any] | None = None,
    tags: list[str] | None = None,
    params: list[str] | None = None,
    retries: int = 0,
    retry_delay: float = 30,
    overlap: str = "queue",
    timeout: float | None = None,
    memory_mb: float | None = None,
    cpu_seconds: float | None = None,
    push: bool = False,
    files: bool = False,
    editable: dict[str, Any] | None = None,
    rows_from: str | dict[str, Any] | None = None,
    apply: str = "auto",
    agents: bool = False,
    live: bool | float = False,
    partition_by: str | None = None,
    key: str | list[str] | None = None,
    on_duplicate: str = "error",
    merge: bool = False,
    runs_on: str | None = None,
    publish: str | None = None,
    schema: dict[str, str] | list[str] | None = None,
    search: str | list[str] | dict[str, Any] | None = None,
) -> Any:
    """Mark a function as a exuvia node.

    Args:
        schedule: cron expression (project timezone). The node is re-run on
            that cadence, even if its inputs did not change.
        cascade: when an upstream node produces new output, re-run this node
            automatically. Set False to only refresh on demand/schedule.
        chart: a Vega-Lite spec (without ``data``) the UI renders against the
            node's output table.
        tags: free-form labels shown in the UI.
        params: names of the run parameters this node reads with
            ``exuvia.param``. A node's output is stored per value of the
            parameters it (or anything upstream of it) declares.
        retries: how many more times to try a run that fails (0 to 10).
            Every attempt is in the same run, with one log.
        retry_delay: seconds before the first retry (default 30); each
            further retry waits twice as long as the one before.
        overlap: what a scheduled fire does while the node is still
            running: ``"queue"`` (default) runs it once that run ends,
            ``"skip"`` drops it.
        timeout: seconds an attempt may take before it is stopped and fails
            (1 to 86400); by default the server's ``EXUVIA_RUN_TIMEOUT``
            (1800). Set it on a node that reads from something that can
            hang, so a stuck attempt fails fast (and is retried, with
            ``retries``) instead of holding the node's queue.
        memory_mb: MB of memory a run may use, with every process it starts,
            before it is stopped and fails (at least 128); by default the
            server's ``EXUVIA_RUN_MEMORY_MB`` (none). DuckDB spills to disk
            before it gets there.
        cpu_seconds: seconds of CPU time a run may use, added up over its
            cores and processes, before it is stopped and fails; by default
            the server's ``EXUVIA_RUN_CPU_SECONDS`` (none).
        push: the node's output is uploaded from another machine
            (``exuvia push``, or :func:`exuvia.push` in a script there) and
            never computed by exuvia: for data only that machine has or can
            read, such as a licensed terminal's or another process's results. A push node takes no upstream
            nodes and has no schedule; its function is not run.
        files: the node is a folder of files: people add them in the
            workbench (Data, Files) from their own computer, and its output
            is one row a file (``name``, ``type``, ``media_type``, ``size``,
            ``version``, ``pages``, ``has_text``, ``sha256``, ``file_id``,
            ``added_at``). A node reading it opens one with
            :func:`exuvia.open_file`, reads a spreadsheet with
            :func:`exuvia.read_table` and its text with
            :func:`exuvia.read_pages`; :func:`exuvia.changed_files` gives only
            those it has not read yet. Like a push node it is never run.
        editable: the node is a table people fill in in the workbench (Data):
            labels, review status, notes, manual corrections. A dict of its
            columns, each a type (``"text"``, ``"integer"``, ``"number"``,
            ``"boolean"``, ``"date"``, ``"datetime"``), a list of the texts
            to choose from, or a dict with ``type`` or ``choices`` and any of
            ``default``, ``required``, ``help`` and ``override``. An
            ``override`` column also gives ``<name>_is_set``, so a value
            set to null is told from one never set. Needs a ``key``. Like a
            push node it is never run: each published version is its output.
        rows_from: for an editable table, the node whose rows it is about:
            its key's values are listed to fill in, with its other columns
            beside them. ``{"node": "themes", "show": ["name"]}`` picks the
            columns. It is not an input of the table.
        apply: for an editable table, ``"auto"`` (default): edits are
            published, and what reads them re-run, a few seconds after the
            last one; ``"manual"``: when somebody presses Apply.
        agents: for an editable table, True lets agents acting for an editor
            of the project (the workbench's own, and those with a person's
            agent token) add, change, delete and undo rows as well. By
            default only people can.
        runs_on: the label of the runners that run this node, instead of the
            project's executor: ``exuvia runner --label <label>`` on a
            person's own machine (a desktop logged in to a licensed data
            terminal, say), signed in as someone who can edit the project.
            It runs there only once that person has approved its code, and
            its output is sent back here. A ``runs_on`` node reads only
            small JSON outputs of upstream nodes, never tables (in SQL it
            takes no upstream nodes), and can't be live.
        live: re-run the node whenever a view that depends on it is opened
            (or its parameters change), so the view shows current data: it
            renders the last output at once, says it is refreshing, and
            updates when the new output lands. ``True`` re-runs every time;
            a number of seconds re-runs only when the output is older than
            that (``live=300``: at most every five minutes).
        partition_by: a column of the table the node returns. The node keeps
            one output that every run adds to: the rows a run returns
            replace the partitions (values of that column) they hold, and
            every other partition is kept. A daily run returns today's rows,
            a backfill years of them, a correction the day it fixes; ``None``
            or no rows changes nothing unless :func:`exuvia.drop_partitions`
            is called. :func:`exuvia.partitions` says what is stored already,
            and :func:`exuvia.drop_partitions` removes named partitions without
            a full refresh. Its own ``params`` don't split the output, so
            a backfill over ``as_of`` fills one history. A full refresh (run
            with ``full_refresh``) starts from an empty output.
        key: the column, or columns, that identify a row of the table the
            node returns, e.g. ``["date", "ticker"]``. Before an output is
            stored exuvia checks that no row has a null in them and no two
            rows share a key; a run that breaks that fails and the previous
            output stays. For a partitioned node the key holds across the
            whole output, not only one run's rows.
        on_duplicate: ``"error"`` (default) fails a run whose rows repeat a
            key; ``"last"`` keeps the last row for each key, in the order
            returned, for sources known to send a row twice.
        merge: for a partitioned node with a ``key``: the rows a run returns
            update or insert, by key, into the partitions they hold, instead
            of replacing them, and the stored rows they don't name stay. For
            sources that send part of a day at a time. A merge never removes
            a row implicitly; use explicit retraction (``exuvia.retract`` or
            ``retract=``), :func:`exuvia.drop_partitions`, or a full refresh
            to withdraw rows or partitions.
        publish: ``"<destination>:<table>"``, e.g. ``"lake:options.ohlc"``:
            after each run that stores a new output, exuvia writes it to that
            table of a destination named in the project's or the server's
            settings (an Iceberg catalog, Postgres). A partitioned node sends
            only the partitions whose rows changed, each replacing the same
            partition in the table; any other node replaces the whole table.
            The credentials stay on the server: node code never sees them.
        schema: optional declared table schema (``{column: type}`` or
            ``[column, ...]``) validated on push uploads before committing.
        search: declarative document search index configuration (column name,
            list of text columns, or ``{"text": ..., "filters": [...],
            "phrases": False, "mode": "auto"|"scan"|"parquet"|"split"}``).
            Exuvia builds and versions the search sidecar automatically after
            each run and picks the index tier by corpus scale under ``"auto"``.

    The decorator is a no-op at runtime; exuvia reads these keyword arguments
    from the source with ``ast`` so they must be literals.
    """

    def wrap(f: Callable[..., Any]) -> Callable[..., Any]:
        f.__exuvia__ = {  # type: ignore[attr-defined]
            "schedule": schedule,
            "cascade": cascade,
            "chart": chart,
            "tags": tags or [],
            "params": params or [],
            "retries": retries,
            "retry_delay": retry_delay,
            "overlap": overlap,
            "memory_mb": memory_mb,
            "cpu_seconds": cpu_seconds,
            "push": push,
            "files": files,
            "editable": editable,
            "rows_from": rows_from,
            "apply": apply,
            "agents": agents,
            "live": live,
            "partition_by": partition_by,
            "key": key,
            "on_duplicate": on_duplicate,
            "merge": merge,
            "runs_on": runs_on,
            "publish": publish,
            "schema": schema,
            "search": search,
        }
        return f

    return wrap(fn) if fn is not None else wrap


def action(
    fn: Callable[..., Any] | None = None,
    *,
    confirm: str | None = None,
    human_only: bool = True,
    refreshes: list[str] | None = None,
    timeout: float = 30.0,
) -> Any:
    """Mark a function under ``actions/<name>.py`` as a declared project action.

    Actions let a project (including a locked project) expose narrow, audited,
    human-confirmed operations that views can invoke via ``exuvia.action(name, args)``
    after a click and confirmation in trusted host UI.

    Args:
        confirm: confirmation prompt shown in trusted host UI before running.
            Supports ``{param}`` placeholders substituted with the argument values.
        human_only: when True (default), refuses agent tokens, API keys and share
            links (requires an interactive signed-in session) and is never offered
            to agents or MCP clients.
        refreshes: node names to queue for refresh automatically after the action
            succeeds.
        timeout: maximum runtime in seconds (1 to 300, default 30).

    The decorator is a no-op at runtime; exuvia reads these keyword arguments
    from the source with ``ast`` so they must be literals.
    """

    def wrap(f: Callable[..., Any]) -> Callable[..., Any]:
        f.__exuvia_action__ = {  # type: ignore[attr-defined]
            "confirm": confirm,
            "human_only": human_only,
            "refreshes": refreshes or [],
            "timeout": timeout,
        }
        return f

    return wrap(fn) if fn is not None else wrap


def push(url: str, node: str, value: Any = None, **kw: Any) -> dict[str, Any]:
    """Upload ``value`` as push node ``node``'s output to the exuvia at ``url``
    (``<hub>/p/<project>``, or an ``exuvia serve`` address). ``value`` is a
    DataFrame (pandas, polars or pyarrow), a path to a .parquet, .csv or
    .json file, or a JSON-able value (or ``None`` when ``retract=`` or
    ``drop_partitions=`` is given on a partitioned push node). Returns the run
    it recorded, whose output cascades when it is new; see
    ``exuvia.pushing.push`` for the keyword arguments. ``cascade=False`` leaves
    what is downstream alone: for several related nodes, use ``push_many``,
    which pushes them all and then cascades once."""
    from .pushing import push as _push

    return _push(url, node, value, **kw)


def retract(url: str, node: str, keys: Any, **kw: Any) -> dict[str, Any]:
    """Explicitly retract keyed rows from a keyed merge push node (#741).
    ``keys`` is a list of ``{partition_col: ..., key_col: ...}`` mappings, a
    DataFrame, or a path to a JSON/CSV/Parquet file of keys to withdraw."""
    from .pushing import retract as _retract

    return _retract(url, node, keys, **kw)


def push_many(url: str, values: dict[str, Any], **kw: Any) -> dict[str, Any]:
    """Upload several related push nodes' outputs (``{node: value}``) to the
    exuvia at ``url``, then cascade once from all of them, so nothing
    downstream is built while some still hold the old data. Pass
    ``atomic=True`` to stage every target and flip the visible snapshot in one
    commit (#743), and cascade only from those whose output is new. Returns
    ``{"runs": {node: run}, "cascade": [nodes started], "up_to_date": [nodes
    downstream already fresh], "already_running": {node: id of the run
    already going that brings it up to date}}``; see
    ``exuvia.pushing.push_many``."""
    from .pushing import push_many as _push_many

    return _push_many(url, values, **kw)


def partitions() -> list[str]:
    """Inside a partitioned node's run (``@exuvia.node(partition_by=...)``):
    the partition values its output already holds, as text, in order (ISO
    dates sort as dates, numbers by value). Empty on the first run and on a
    full refresh, when the node should return everything. Outside a node
    run (a REPL, a unit test) it is empty."""
    rt = _runtime
    if rt is None:
        return []
    if "partitions" not in rt:
        raise RuntimeError(
            f"node `{rt['node']}` is not partitioned: exuvia.partitions() is for @exuvia.node(partition_by=...)."
        )
    return list(rt["partitions"])


def save(rows: Any) -> None:
    """Inside a partitioned node's run (``@exuvia.node(partition_by=...)``):
    keep these rows now, so that a run that is then stopped, times out or
    fails does not lose them::

        @exuvia.node(partition_by="state", timeout=1800, retries=2)
        def findings(states):
            done = set(exuvia.partitions())
            for s in states["state"]:
                if s not in done:
                    exuvia.save(research(s))   # a table with a `state` column

    ``rows`` is a table like the one the node returns, holding all the rows of
    one or more partitions. The output still changes only when a run succeeds,
    which stores the saved rows with the returned ones (a returned partition
    replaces a saved one; the node may return None). When the run does not
    succeed they wait for the next one, a retry or a later run: it finds their
    partitions in :func:`exuvia.partitions` and does the rest.

    The node's :func:`exuvia.state` is kept as it is at each save, so change
    it before saving what it describes. A full refresh starts without what
    earlier runs saved. Files attached with :func:`exuvia.attach_file` are
    kept only by a run that succeeds, so rows can't be saved after attaching
    one. Safe to call from several threads. Outside a node run (a REPL, a
    unit test) nothing is kept."""
    rt = _runtime
    if rt is None:
        return
    if not rt.get("partition_by"):
        raise RuntimeError(
            f"node `{rt['node']}` is not partitioned: exuvia.save() is for @exuvia.node(partition_by=...), whose output "
            "is made a partition at a time."
        )
    from .saved_rows import write

    write(rt, rows)


def drop_partitions(*values: Any) -> None:
    """Inside a partitioned node's run (``@exuvia.node(partition_by=...)``):
    mark one or more stored partition values to be removed when this run
    commits, without a full refresh (#851).

    Accepts one or more partition values or iterables of them (for example
    ``exuvia.drop_partitions("a")``, ``exuvia.drop_partitions("a", "b")``, or
    ``exuvia.drop_partitions(gone_docs)``). Strings and bytes are treated as a
    single value, never iterated character by character. Dropping a partition
    that is not stored is a no-op; returning rows for a partition and dropping
    that same partition in the same run fails. Outside a node run (a REPL, a
    unit test) arguments are validated and nothing else happens."""
    from collections.abc import Iterable

    from .partitioned import normalize_partition_value

    rt = _runtime
    if rt is not None and "partitions" not in rt:
        raise RuntimeError(
            f"node `{rt['node']}` is not partitioned: exuvia.drop_partitions() is for @exuvia.node(partition_by=...)."
        )
    cleaned: list[str] = []
    seen: set[str] = set()
    for arg in values:
        if arg is None:
            raise ValueError("exuvia.drop_partitions: partition value cannot be None")
        if isinstance(arg, dict):
            raise TypeError("exuvia.drop_partitions: expected partition values or an iterable of them, not dict")
        if isinstance(arg, Iterable) and not isinstance(arg, (str, bytes, bytearray, memoryview)):
            items: Iterable[Any] = arg
        else:
            items = (arg,)
        for item in items:
            s = normalize_partition_value(item)
            if s not in seen:
                seen.add(s)
                cleaned.append(s)
    if rt is None or not cleaned:
        return
    if saved := [s for s in cleaned if s in rt.get("saved_partitions", ())]:
        raise ValueError(f"exuvia.drop_partitions: {', '.join(saved[:5])} was saved with exuvia.save() in this run")
    drops: list[str] = rt.setdefault("drop_partitions", [])
    existing = set(drops)
    for s in cleaned:
        if s not in existing:
            existing.add(s)
            drops.append(s)


# How much a node may keep in exuvia.state(), as JSON.
STATE_MAX_BYTES = 1_000_000


class State:
    """What a node keeps between its runs: :func:`exuvia.state`. A dict of
    JSON values (``state["cursor"] = 37``, ``state.get("cursor", 0)``),
    saved when the run succeeds and given back to its next run. A run that
    fails saves nothing, so its retry starts from where it did, or from its
    last :func:`exuvia.save`, which keeps the state with the rows."""

    def __init__(self, data: dict[str, Any] | None = None):
        import json

        self._data: dict[str, Any] = json.loads(json.dumps(data or {}))
        self._start = json.dumps(self._data, sort_keys=True)

    @staticmethod
    def _check(key: Any, value: Any) -> None:
        import json

        if not isinstance(key, str):
            raise TypeError(f"exuvia.state() keys are text, not {type(key).__name__}")
        try:
            json.dumps(value, allow_nan=False)
        except (TypeError, ValueError) as e:
            raise TypeError(
                f"exuvia.state()[{key!r}] must be a JSON value (text, a number, True/False, None, "
                f"or a list or dict of those): {e}"
            ) from e

    def get(self, key: str, default: Any = None) -> Any:
        return self._data.get(key, default)

    def set(self, key: str, value: Any) -> None:
        self[key] = value

    def __getitem__(self, key: str) -> Any:
        return self._data[key]

    def __setitem__(self, key: str, value: Any) -> None:
        import json

        self._check(key, value)
        self._data[key] = json.loads(json.dumps(value))  # a copy: changing the list later doesn't change the state

    def __delitem__(self, key: str) -> None:
        del self._data[key]

    def pop(self, key: str, default: Any = _MISSING) -> Any:
        return self._data.pop(key) if default is _MISSING else self._data.pop(key, default)

    def __contains__(self, key: object) -> bool:
        return key in self._data

    def __iter__(self) -> Any:
        return iter(self._data)

    def __len__(self) -> int:
        return len(self._data)

    def keys(self) -> Any:
        return self._data.keys()

    def items(self) -> Any:
        return self._data.items()

    def update(self, other: dict[str, Any] | None = None, **kw: Any) -> None:
        for k, v in {**(other or {}), **kw}.items():
            self[k] = v

    def clear(self) -> None:
        self._data.clear()

    def to_dict(self) -> dict[str, Any]:
        import json

        return json.loads(json.dumps(self._data))

    def __repr__(self) -> str:
        return f"exuvia.State({self._data!r})"

    def _changed(self) -> dict[str, Any] | None:
        """What to save: the whole state when it differs from what the run
        started with, else None. ValueError when it is too big to keep."""
        import json

        text = json.dumps(self._data, sort_keys=True)
        if text == self._start:
            return None
        if len(text.encode()) > STATE_MAX_BYTES:
            raise ValueError(
                f"exuvia.state() holds {len(text.encode()) / 1e6:.1f} MB, over the {STATE_MAX_BYTES / 1e6:g} MB "
                "it may: keep a cursor or a short list there, and return the data itself as the node's output"
            )
        return json.loads(text)


_REPL_STATE: State | None = None


def state() -> State:
    """Inside a Python node's run: what the node kept from its last runs, a
    dict of JSON values it can read and change (``exuvia.state()["cursor"] =
    37``). The changes are saved only if the run succeeds, and its next run
    gets them back. For a cursor through a source too big to read in one
    run, a short work queue, or when each item was last checked; the data
    itself belongs in the output. At most 1 MB. A full refresh starts from
    an empty state. Outside a node run (a REPL, a unit test) it is an empty
    state that is never saved."""
    global _REPL_STATE
    rt = _runtime
    if rt is None:
        if _REPL_STATE is None:
            _REPL_STATE = State()
        return _REPL_STATE
    st = rt.get("state")
    if st is None:
        st = rt["state"] = State()
    return st


def post(markdown: str, *, view: str | None = None) -> None:
    """Publish ``markdown`` to the project's timeline from a running node,
    with ``view`` (a view's name) shown under it as it is when the run ends:
    pinned to the outputs it reads then and to its code then.

    A post belongs to its run: it is kept only if the run succeeds, so a
    failed or cancelled run posts nothing, and a node served from cache
    posts nothing new. Call it only when there is something to say. At most
    ``timeline.MAX_POSTS`` posts per run, ``timeline.MAX_CHARS`` characters
    each. Outside a node run (a REPL, a unit test) the post is printed and
    nothing else happens."""
    from .timeline import MAX_CHARS, MAX_POSTS, check_view_name

    if not isinstance(markdown, str):
        raise TypeError(f"exuvia.post takes Markdown text, not {type(markdown).__name__}")
    if not markdown.strip():
        raise ValueError("exuvia.post: the post is empty")
    if len(markdown) > MAX_CHARS:
        raise ValueError(f"exuvia.post: a post is at most {MAX_CHARS:,} characters; this one is {len(markdown):,}")
    if view is not None:
        check_view_name(view)
    rt = _runtime
    if rt is None:
        print(f"exuvia.post (not in a node run, so not kept){f' with view {view}' if view else ''}:\n{markdown}")
        return
    posts = rt.setdefault("posts", [])
    if len(posts) >= MAX_POSTS:
        raise RuntimeError(f"exuvia.post: a run posts at most {MAX_POSTS} times")
    posts.append({"markdown": markdown, "view": view})


def progress(
    completed: int | float,
    total: int | float | None = None,
    unit: str | None = None,
    phase: str | None = None,
) -> None:
    """Report application progress from a running Python node, for views
    (``useRun``, ``onRun``, ``runStatus``) and the workbench.

    ``completed`` is how much work is done (``>= 0``); ``total`` is the
    expected total (or ``None`` when unknown). ``unit`` names what is counted
    (for example ``"files"`` or ``"tickers"``) and ``phase`` is a short
    optional label for the current step.

    Updates are rate-limited and coalesced automatically, keyed by run and
    attempt, and cleared on retry, cancellation, failure or completion.
    Outside a node run (a REPL, a unit test) arguments are validated and
    nothing else happens.
    """
    from .run_progress import normalize

    norm = normalize(completed, total, unit, phase)
    rt = _runtime
    if rt is None:
        return
    writer = rt.get("progress")
    if writer is not None:
        writer.report_normalized(norm)


def email(
    to: str | list[str],
    subject: str,
    markdown: str,
    *,
    view: str | None = None,
    attach: dict[str, Any] | None = None,
    picture: bool = False,
) -> None:
    """Email ``markdown`` from a running node, as HTML and plain text, when
    the run succeeds: a daily report, an alert, a table of what changed.

    ``to`` is an address or a list of them (``"Data <data@example.com>"``
    works). ``view`` names a view to link to, opened at this run's
    parameters; with ``picture=True`` the email also shows a picture of
    the view as it is once the run has succeeded, drawn by the server's
    headless browser (``EXUVIA_RENDER_URL``; without one, the link alone).
    ``attach`` maps file names to what goes in them: a table
    (pandas, polars, pyarrow) as ``.csv``, ``.xlsx``, ``.parquet`` or
    ``.json`` by its name, text, bytes, or a JSON-able value as ``.json``.
    :func:`exuvia.table` writes a table into the Markdown, and
    :func:`exuvia.chart` and :func:`exuvia.image` a picture, sent inside the
    email.

    Like :func:`exuvia.post`, an email belongs to its run: a failed or
    cancelled run sends nothing, and a node served from cache sends
    nothing new. Runs exuvia starts on its own (a schedule, a cascade) and
    ``exuvia run`` send to ``to``; a run someone starts in the workbench,
    through the agent or the API sends a ``[test]`` copy to that person
    alone, and so do the nodes downstream that it sets off (a cascade sends
    as the run that set it off); a live refresh or a backfill sends nothing. The run's log says
    what went where. Needs email on the server (``EXUVIA_SMTP_URL``). At
    most ``mail.MAX_EMAILS`` emails per run. Outside a node run (a REPL, a
    unit test) the email is checked and printed and nothing is sent."""
    from .mail import MAX_EMAILS, compose

    msg = compose(to, subject, markdown, view=view, attach=attach, picture=picture)
    rt = _runtime
    if rt is None:
        files = f"; attached: {', '.join(f['name'] for f in msg['attach'])}" if msg["attach"] else ""
        print(f"exuvia.email (not in a node run, so not sent) to {', '.join(msg['to'])}: {msg['subject']}{files}\n{markdown}")
        return
    emails = rt.setdefault("emails", [])
    if len(emails) >= MAX_EMAILS:
        raise RuntimeError(f"exuvia.email: a run sends at most {MAX_EMAILS} emails")
    emails.append(msg)


def table(value: Any, limit: int = 20) -> str:
    """A table (pandas, polars, pyarrow) as Markdown: its first ``limit``
    rows, numbers aligned right, and a line saying how many more there
    are. For the text of :func:`exuvia.email` or :func:`exuvia.post`."""
    from .mail import markdown_table

    return markdown_table(value, limit)


def chart(
    data: Any,
    spec: dict[str, Any],
    *,
    alt: str | None = None,
    width: int | None = None,
    height: int | None = None,
) -> str:
    """A Vega-Lite chart of ``data`` (a pandas, polars or pyarrow table) as
    a picture in the Markdown of :func:`exuvia.email`: put what it returns
    into the email's text.

    ``spec`` is Vega-Lite without ``data``, as ``@exuvia.node(chart=...)``
    takes it: ``{"mark": "line", "encoding": {"x": {"field": "day", "type":
    "temporal"}, "y": {"field": "pnl", "type": "quantitative"}}}``. Without
    a ``width`` of its own the chart fills the email (``mail.CONTENT_WIDTH``
    pixels); ``height`` defaults to 240. ``alt`` is the text shown where a
    mail app blocks pictures (by default the spec's title). It is sent
    inside the email (not as a link), so it shows in Gmail, Outlook and
    Apple Mail. The server's headless browser (``EXUVIA_RENDER_URL``, render.py)
    draws it as the email is sent, with the Vega the views use; where the
    node has vl-convert-python (the project lists it, or ``pip install
    'exuvia[charts]'``) it is drawn in the node instead, no browser needed.
    With neither, the email shows ``alt`` and the run's log says why."""
    from .mail import CONTENT_WIDTH, chart_png, chart_spec, keep_chart, keep_image

    shown = min(width or CONTENT_WIDTH, CONTENT_WIDTH)
    full = chart_spec(data, spec, width=shown, height=height)
    title = spec.get("title") if isinstance(spec, dict) else None
    if isinstance(title, dict):
        title = title.get("text")
    words = alt or (title if isinstance(title, str) else None) or "chart"
    png = chart_png(full)
    if png is None:
        return keep_chart(full, words, shown)
    return keep_image(png, words, scale=2, what="exuvia.chart")


def image(value: Any, *, alt: str = "picture", width: int | None = None) -> str:
    """A picture in the Markdown of :func:`exuvia.email`: PNG, JPEG or GIF
    bytes, a matplotlib figure (drawn at twice its size, so it is sharp) or
    a PIL image. ``width`` is how wide it shows, in pixels (at most
    ``mail.CONTENT_WIDTH``); ``alt`` the text shown where pictures are
    blocked. Sent inside the email, like :func:`exuvia.chart`."""
    from .mail import keep_image, picture_bytes

    data, scale = picture_bytes(value)
    return keep_image(data, alt, width, scale)


def param(name: str, default: Any = _MISSING) -> Any:
    """The value of run parameter ``name`` inside a running node.

    The node must declare it (``@exuvia.node(params=["as_of"])``, or
    ``-- params: as_of`` in SQL) so exuvia knows which outputs depend on it.
    ``date`` parameters arrive as ISO ``YYYY-MM-DD`` strings. Outside a node
    run (a REPL, a unit test) the ``default`` is returned.
    """
    rt = _runtime
    if rt is None:
        if default is _MISSING:
            raise RuntimeError("exuvia.param() has no value outside a node run; pass a default.")
        return default
    if name not in rt["params"]:
        raise KeyError(
            f"node `{rt['node']}` reads parameter `{name}` without declaring it. "
            f'Add params=["{name}"] to @exuvia.node (SQL: `-- params: {name}`).'
        )
    value = rt["params"][name]
    return default if value is None and default is not _MISSING else value


class RunIdentityError(RuntimeError):
    """Raised by :func:`exuvia.identity_token` when run identity is unavailable
    or not authorized for the current run attempt."""


def identity_token(audience: str) -> str:
    """Short-lived signed assertion proving this run attempt's user and hub
    context to an external service configured for ``audience`` (#577).

    Raises :class:`RunIdentityError` when called outside a node run, when run
    identity is not enabled on the server (``EXUVIA_RUN_IDENTITY_AUDIENCES``),
    when ``audience`` is not configured, or when the current run has no
    authorized user identity (for example an ordinary schedule, a live view
    refresh, a cascade, or a delegated schedule whose approval was revoked or
    invalidated by a code change). Never falls back to a shared account.
    """
    if not isinstance(audience, str) or not audience.strip():
        raise RunIdentityError("exuvia.identity_token() requires a non-empty audience string")
    audience = audience.strip()
    rt = _runtime
    if rt is None:
        raise RunIdentityError("exuvia.identity_token() is only available inside a node run")
    info = rt.get("run_identity")
    if not isinstance(info, dict) or not info.get("enabled"):
        raise RunIdentityError(
            "run identity assertions are not enabled on this server "
            "(configure EXUVIA_RUN_IDENTITY_AUDIENCES on the hub)"
        )
    audiences = info.get("audiences") or []
    if audience not in audiences:
        raise RunIdentityError(
            f"audience {audience!r} is not configured on this server (EXUVIA_RUN_IDENTITY_AUDIENCES)"
        )
    tokens = info.get("tokens")
    if isinstance(tokens, dict) and isinstance(tokens.get(audience), str) and tokens[audience]:
        return tokens[audience]
    reason = info.get("reason") or "this run has no authorized user identity"
    raise RunIdentityError(str(reason))


class SourceFile(dict):
    """Opaque versioned reference to an attached source file (#737).

    Behaves as a JSON-serializable ``dict`` (containing ``$exuvia_file``,
    ``id``, ``filename``, ``media_type``, ``size``, ``sha256``, and
    ``source_key``) with attribute access (``.id``, ``.filename``, etc.) so
    nodes can return it directly, nest it in JSON, or store ``ref.id`` in a
    DataFrame column for views to pass to ``<DocumentViewer />``.
    """

    @property
    def id(self) -> str:
        return str(self["id"])

    @property
    def filename(self) -> str:
        return str(self["filename"])

    @property
    def media_type(self) -> str:
        return str(self["media_type"])

    @property
    def size(self) -> int:
        return int(self["size"])

    @property
    def sha256(self) -> str:
        return str(self["sha256"])

    @property
    def source_key(self) -> str | None:
        val = self.get("source_key")
        return str(val) if val is not None else None


def attach_file(
    content: bytes | bytearray | memoryview | str | Any,
    *,
    filename: str | None = None,
    media_type: str | None = None,
    source_key: str | None = None,
) -> SourceFile:
    """Attach a versioned source file of any type to the current node run (#737).

    ``content`` may be raw ``bytes``/``bytearray``/``memoryview``, a ``pathlib.Path``
    (read byte-for-byte from disk), or ``str`` (UTF-8 encoded). Preserves the
    exact bytes, filename, media type, size and SHA-256 independently of any
    preview or conversion. Returns a :class:`SourceFile` reference whose
    opaque ``.id`` (``exf_...``) can be placed in a table column or JSON output.
    """
    from pathlib import Path as _Path

    from .source_files import clean_filename, guess_media_type, new_file_id, write_bytes_to_dir

    if isinstance(content, _Path):
        raw = content.read_bytes()
        fname = filename or content.name
    elif isinstance(content, (bytes, bytearray, memoryview)):
        raw = bytes(content)
        fname = filename or "file.bin"
    elif isinstance(content, str):
        raw = content.encode("utf-8")
        fname = filename or "file.txt"
    else:
        raise TypeError(f"exuvia.attach_file takes bytes, str, or pathlib.Path, not {type(content).__name__}")

    rt = _runtime
    if rt is None or not rt.get("out_dir"):
        import hashlib as _hashlib

        cname = clean_filename(fname)
        fid = new_file_id()
        return SourceFile({
            "$exuvia_file": fid,
            "id": fid,
            "filename": cname,
            "media_type": guess_media_type(cname, media_type),
            "size": len(raw),
            "sha256": _hashlib.sha256(raw).hexdigest(),
            "source_key": source_key,
        })

    files_dir = _Path(rt["out_dir"]) / "files"
    _, meta = write_bytes_to_dir(
        files_dir,
        raw,
        filename=fname,
        media_type=media_type,
        source_key=source_key,
    )
    rt.setdefault("source_files", []).append(meta)
    public = {k: v for k, v in meta.items() if k != "local_name"}
    return SourceFile(public)


file = attach_file


def _extract_file_id(ref: Any, fn_name: str) -> str:
    if isinstance(ref, str):
        fid = ref.strip()
        if not fid:
            raise ValueError(f"{fn_name}: file reference cannot be empty")
        return fid
    if isinstance(ref, Mapping):
        val = ref.get("$exuvia_file") or ref.get("id")
        if isinstance(val, str) and val.strip():
            return val.strip()
        raise ValueError(f"{fn_name}: mapping reference must contain a non-empty 'id' or '$exuvia_file' string")
    raise TypeError(f"{fn_name} takes a source file ID (str) or SourceFile/mapping, not {type(ref).__name__}")


def open_file(ref: str | Mapping[str, Any]) -> BinaryIO:
    """Open an attached source file from a declared upstream input for binary reading (#852).

    ``ref`` may be an opaque ``exf_...`` file ID string or a :class:`SourceFile`
    (or dict) containing ``"id"`` or ``"$exuvia_file"``. Returns a seekable binary
    file object usable as a context manager (``with exuvia.open_file(ref) as f: ...``),
    directly compatible with ``pypdf.PdfReader``, ``zipfile.ZipFile``,
    ``pandas.read_csv``, and similar libraries.

    Access is scoped strictly to non-expired source files attached to this node's
    declared upstream inputs. Raises :class:`RuntimeError` outside a node run and
    :class:`FileNotFoundError` if ``ref`` is not attached to any declared upstream input.
    """
    rt = _runtime
    if rt is None:
        raise RuntimeError("exuvia.open_file() can only be called inside a node run")
    fid = _extract_file_id(_file_ref(ref), "exuvia.open_file")
    return open(_input_file(rt, fid)["path"], "rb")


def _input_file(rt: dict[str, Any], fid: str) -> dict[str, Any]:
    """What is known of an upstream source file, on this machine: one that is
    not is asked for (executor.FileFetcher), and waited for."""
    entry = (rt.get("input_files") or {}).get(fid)
    if not isinstance(entry, dict):
        raise FileNotFoundError(
            f"source file {fid!r} is not attached to any declared upstream input of node `{rt['node']}`"
        )
    import os as _os

    if entry.get("path") and _os.path.isfile(entry["path"]):
        return entry
    if not rt.get("fetch_dir"):
        raise FileNotFoundError(f"source file {fid!r} is not available to node `{rt['node']}`")
    import json as _json
    import time as _time
    from pathlib import Path as _Path

    folder = _Path(rt["fetch_dir"])
    got = folder / f"{fid}.got"
    got.unlink(missing_ok=True)
    (folder / f"{fid}.want").touch()
    while not got.is_file():  # as long as the run may take: its own time limit ends the wait
        _time.sleep(0.02)
    answer = _json.loads(got.read_text(encoding="utf-8"))
    if not answer.get("path"):
        raise FileNotFoundError(f"source file {entry.get('filename') or fid}: {answer.get('error') or 'not available'}")
    entry["path"] = answer["path"]
    return entry


class FolderFile(dict):
    """One file of a folder: its row, with each column also an attribute
    (``f.name``, ``f.type``, ``f.version``, ``f.pages``, ``f.file_id``)."""

    def __getattr__(self, name: str) -> Any:
        try:
            return self[name]
        except KeyError:
            raise AttributeError(f"a folder's file has no {name!r}: it has {', '.join(self)}") from None

    @property
    def id(self) -> str:  # so it can be given to exuvia.open_file as it is
        return str(self["file_id"])


def _folder_rows(folder: Any) -> list[FolderFile]:
    import pandas as pd

    df = folder
    if not isinstance(df, pd.DataFrame):  # polars and pyarrow, else a DuckDB relation
        df = df.to_pandas() if hasattr(df, "to_pandas") else df.df() if hasattr(df, "df") else df
    gone = {"name", "file_id"} - {str(c) for c in getattr(df, "columns", [])}
    if gone:
        raise ValueError(f"this takes a folder of files (a node with files=True), and this table has no {' or '.join(sorted(gone))} column")
    return [
        FolderFile({k: None if pd.isna(v) else v for k, v in row.items()})
        for row in df.astype(object).to_dict(orient="records")
    ]


def read_table(folder: Any, name: str | None = None, *, sheet: str | None = None) -> Any:
    """The table in a spreadsheet (CSV, TSV, Excel) of a folder of files, as
    a pandas DataFrame: ``exuvia.read_table(uploads, "rates.xlsx", sheet="2027")``.

    ``folder`` is the upstream folder node's table and ``name`` the file in it;
    or give one file's ``file_id`` and no name. Without ``sheet`` it is the
    workbook's first. The first row that is not empty names the columns, empty
    rows and columns are left out, and a column whose cells are of different
    kinds is text."""
    from pathlib import Path as _Path

    from .filetext import read_table as _read

    rt = _runtime
    if rt is None:
        raise RuntimeError("exuvia.read_table() can only be called inside a node run")
    if name is None:
        fid = _extract_file_id(folder if isinstance(folder, str) else {"id": folder.get("file_id") or folder.get("id")}, "exuvia.read_table")
    else:
        row = next((r for r in _folder_rows(folder) if r["name"] == name), None)
        if row is None:
            raise FileNotFoundError(f"there is no file named {name!r} in the folder: it was renamed, or taken out")
        fid = row["file_id"]
    entry = _input_file(rt, fid)
    return _read(_Path(entry["path"]), name or entry["filename"], sheet)


def read_pages(ref: str | Mapping[str, Any]) -> list[dict[str, Any]]:
    """The text of an upstream source file, a page at a time:
    ``[{"page": 1, "text": "..."}]``. The pages of a PDF, the slides of a deck,
    the sheets of a workbook; Word, email, HTML and text files are one page. A
    page with no text in it (a scan) has ``""``, and a picture gives none."""
    from pathlib import Path as _Path

    from .filetext import pages as _pages

    rt = _runtime
    if rt is None:
        raise RuntimeError("exuvia.read_pages() can only be called inside a node run")
    entry = _input_file(rt, _extract_file_id(_file_ref(ref), "exuvia.read_pages"))
    return _pages(_Path(entry["path"]), entry["filename"], entry.get("media_type") or "")


def _file_ref(ref: Any) -> Any:
    return ref["file_id"] if isinstance(ref, FolderFile) else ref


def changed_files(folder: Any, *, redo_on_code_change: bool = True) -> list[FolderFile]:
    """The files of a folder this node has not read yet: added, or changed,
    since its last run that succeeded. For a node partitioned by the file's
    name, so that adding one file to three hundred reads one::

        @exuvia.node(partition_by="name")
        def clauses(contracts):
            rows = []
            for f in exuvia.changed_files(contracts):
                for page in exuvia.read_pages(f.file_id):
                    rows.append({"name": f.name, "page": page["page"], "text": page["text"]})
            return pd.DataFrame(rows) if rows else None

    The rows of files that are gone from the folder, and those of a changed
    file that this run returns nothing for, are dropped from the output. What
    was read is kept in :func:`exuvia.state` (under ``changed_files``) when
    the run succeeds. When the node's code changes every file is read again;
    ``redo_on_code_change=False`` leaves the old ones as they are. So does a
    full refresh. Filter the folder first to take only some of its files."""
    rows = _folder_rows(folder)
    rt = _runtime
    if rt is None:
        return rows
    if "partitions" not in rt:
        raise RuntimeError(
            f"node `{rt['node']}` is not partitioned: exuvia.changed_files() is for "
            '@exuvia.node(partition_by="name"), which keeps the rows of the files it does not read again.'
        )
    key = (rt.get("input_names") or {}).get(id(folder)) or "files"
    kept = dict(rt["state"].get("changed_files") or {})
    was = kept.get(key) or {}
    code = rt.get("code") if redo_on_code_change else None
    seen: dict[str, str] = was.get("files") or {}
    if code and was.get("code") and was["code"] != code:
        seen = {}
    now = {str(r["name"]): str(r.get("sha256") or r["file_id"])[:16] for r in rows}
    rt.setdefault("replaced", set()).update(
        [n for n, h in now.items() if seen.get(n) != h], [n for n in {*(was.get("files") or {}), *seen} if n not in now],
    )
    rt.setdefault("reading", {})[key] = {"was": list(was.get("files") or {}), "seen": seen, "now": now, "code": rt.get("code")}
    rt["state"]["changed_files"] = {**kept, key: {"files": now, "code": rt.get("code")}}
    return [r for r in rows if seen.get(str(r["name"])) != now[str(r["name"])]]


def read_file(ref: str | Mapping[str, Any]) -> bytes:
    """Read and return the exact bytes of an attached source file from a declared
    upstream input (#852).

    Accepts the same ``exf_...`` file ID or :class:`SourceFile`/dict reference
    as :func:`exuvia.open_file`.
    """
    rt = _runtime
    if rt is None:
        raise RuntimeError("exuvia.read_file() can only be called inside a node run")
    fid = _extract_file_id(_file_ref(ref), "exuvia.read_file")
    with open_file(fid) as f:
        return f.read()


def push_file(
    node: str,
    content: bytes | bytearray | memoryview | str | Any,
    *,
    filename: str | None = None,
    media_type: str | None = None,
    source_key: str | None = None,
    url: str | None = None,
    project: str | None = None,
    params: dict[str, Any] | None = None,
    note: str | None = None,
    cascade: bool = True,
    stage: bool = False,
    run_id: str | None = None,
    token: str | None = None,
    timeout: float = 300.0,
) -> dict[str, Any]:
    """Upload a raw versioned source file of any type to push node ``node`` (#737)."""
    from .pushing import push_file as _push_file

    return _push_file(
        node,
        content,
        filename=filename,
        media_type=media_type,
        source_key=source_key,
        url=url,
        project=project,
        params=params,
        note=note,
        cascade=cascade,
        stage=stage,
        run_id=run_id,
        token=token,
        timeout=timeout,
    )


