"""exuvia command line.

    exuvia init <dir>            scaffold a new project
    exuvia serve [dir]           run the UI + API + scheduler
    exuvia hub <dir>             serve every project under <dir> (API + UI at /p/<id>/)
    exuvia run [dir] [node...]   run nodes headlessly (CI / cron friendly);
                                 --param as_of=2026-03-02 replays a parameter set
    exuvia status [dir]          print node freshness
    exuvia publish-view [dir] <view> --out <dir>  build a static/edge bundle for a view
    exuvia publish-workbench [dir] --out <dir>    the whole workbench as static files, to look at
    exuvia mcp [dir | --url URL] the agent's tools for MCP clients (Claude Code, Cursor, ...)
    exuvia tool [name] [--url URL] the same tools from a terminal, one call per command (no MCP needed)
    exuvia setup antigravity --url URL  configure Antigravity (local MCP config, or --cloud repo skill)
    exuvia setup codex --url URL        configure Codex with OS credential store + http_headers_helper
    exuvia setup cloudflare [dir]       write the files that deploy a view with GitHub Actions + Cloudflare
    exuvia mcp-headers --url URL        print JSON Authorization header from OS credential store (for Codex)
    exuvia mirror <dest>         the project's code history as git commits; --remote / --github push them; --json
    exuvia push NODE FILE [NODE FILE ...] --url URL  upload push nodes' outputs, then cascade once
    exuvia executor              run nodes for a remote control plane (HTTP service)
    exuvia runner --url URL --label L  run a hub's runs_on nodes on this machine (approve code with `runner approve`)
    exuvia env list|set|rm       a project's environment variables (a secret is asked for, never an argument)
    exuvia users link-oidc DIR --claim C  link the users who signed in through a proxy to their OIDC sign-in
    exuvia secrets-key           print a new key for EXUVIA_SECRETS_KEY
    exuvia --version             print the installed version
"""

from __future__ import annotations

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path
from typing import Any

from .project import Project


# Settings that hold secrets. Each can instead come from a file, `<NAME>_FILE`
# (a Docker or Swarm secret at /run/secrets/..., a Kubernetes secret volume).
SECRET_ENV = (
    "EXUVIA_API_TOKEN",
    "EXUVIA_EXECUTOR_TOKEN",
    "EXUVIA_DB",
    "EXUVIA_FAILURE_WEBHOOK",
    "EXUVIA_SMTP_URL",
    "EXUVIA_SMTP_USERNAME",
    "EXUVIA_SMTP_PASSWORD",
    "EXUVIA_SECRETS_KEY",
    "EXUVIA_BACKUP_TOKEN",
    "EXUVIA_OIDC_CLIENT_SECRET",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "OPENROUTER_API_KEY",
    "PORTKEY_API_KEY",
    "OPENAI_API_KEY",
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
)


# UV_INDEX_<NAME>_USERNAME / _PASSWORD: a package index's credentials, which
# uv reads when it installs a project's packages. Their _FILE forms work too.
INDEX_SECRET = re.compile(r"^UV_INDEX_[A-Z0-9_]+_(USERNAME|PASSWORD)_FILE$")


def load_secret_files(environ: dict[str, str] | None = None) -> None:
    """Set each ``SECRET_ENV`` name whose ``<NAME>_FILE`` is set from that
    file's contents (surrounding whitespace dropped; ``~`` in the path is the
    home directory, for MCP client configs no shell expands). Setting both to
    different values is an error, as is a missing or empty file."""
    import os

    env = os.environ if environ is None else environ
    # Package index credentials for uv (packages.py), whatever the index is called.
    index = sorted({k[: -len("_FILE")] for k in env if INDEX_SECRET.match(k)})
    for name in (*SECRET_ENV, *index):
        path = env.get(f"{name}_FILE")
        if not path:
            continue
        try:
            value = Path(path).expanduser().read_text(encoding="utf-8").strip()
        except OSError as e:
            raise SystemExit(f"{name}_FILE: cannot read {path}: {e.strerror or e}") from e
        if not value:
            raise SystemExit(f"{name}_FILE: {path} is empty")
        if env.get(name) not in (None, "", value):
            raise SystemExit(f"set {name} or {name}_FILE, not both")
        env[name] = value


def _load_dotenv(root: Path) -> None:
    """Minimal .env loader (KEY=VALUE lines) so secrets stay out of node code."""
    import os

    for candidate in (root / ".env", Path.cwd() / ".env"):
        if candidate.is_file():
            for line in candidate.read_text(encoding="utf-8").splitlines():
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))
    load_secret_files()  # a .env may name secret files too
    check_secrets_key()  # or set the secrets key


def check_secrets_key() -> None:
    """Stop at start with a clear message when EXUVIA_SECRETS_KEY is malformed."""
    from .envvars import SecretsKeyError, server_keys

    try:
        server_keys()
    except SecretsKeyError as e:
        raise SystemExit(str(e)) from e


def cmd_secrets_key(args: argparse.Namespace) -> None:
    from .envvars import new_key

    print(new_key())


def _cli_params(pairs: list[str] | None) -> dict[str, str]:
    """``--param as_of=2026-03-02`` (repeatable) -> run parameters."""
    out = {}
    for pair in pairs or []:
        key, sep, value = pair.partition("=")
        if not sep or not key:
            raise SystemExit(f"--param expects name=value, got {pair!r}")
        out[key.strip()] = value.strip()
    return out


# What a project's .gitignore keeps out of git: exuvia's state, secrets, uv's environment.
IGNORED = (".exuvia/", ".env", ".venv/")


def _ignore(path: Path) -> None:
    """Add what is missing of IGNORED to a .gitignore, keeping what is there.
    The file is only ever appended to, as bytes, so its encoding, its line
    endings and every rule the person wrote stay. A line that already names
    an entry counts whatever its spelling (``/.env``, ``.venv/*``), and so
    does one that un-ignores it (``!.env``): a rule added below would undo
    that choice."""
    old = path.read_bytes() if path.exists() else b""
    lines = old.removeprefix(b"\xef\xbb\xbf").split(b"\n")
    missing = []
    for entry in IGNORED:
        name = re.escape(entry.rstrip("/").encode())
        # `.env/` is only a folder of that name, so it does not stand for `.env`.
        tail = rb"(/\*{0,2})?" if entry.endswith("/") else rb""
        if not any(re.fullmatch(rb"!?(\*\*/|/)?" + name + tail + rb" *\r?", line) for line in lines):
            missing.append(entry.encode())
    if not missing:
        return
    eol = b"\r\n" if lines[0].endswith(b"\r") else b"\n"
    start = eol if old and not old.endswith(b"\n") else b""
    with path.open("ab") as f:
        f.write(start + b"".join(entry + eol for entry in missing))
    if old.startswith((b"\xff\xfe", b"\xfe\xff")):  # what `echo x > .gitignore` writes in Windows PowerShell
        print(f"warning: {path} is UTF-16, which git cannot read: save it as UTF-8, or its own rules ignore nothing")


def cmd_init(args: argparse.Namespace) -> None:
    root = Path(args.dir)
    p = Project(root)
    if not p.node_files():
        p.write_node(
            "hello",
            '"""A first node: returns a tiny table."""\nimport exuvia\n\n\n@exuvia.node()\ndef hello():\n'
            '    import pandas as pd\n\n    return pd.DataFrame({"x": [1, 2, 3], "y": [1, 4, 9]})\n',
        )
    pyproject = root / "pyproject.toml"
    if not pyproject.exists():
        from .packages import PYPROJECT_TEMPLATE, dist_name

        pyproject.write_text(PYPROJECT_TEMPLATE.format(name=dist_name(p.root.name)), encoding="utf-8")
    _ignore(root / ".gitignore")
    print(f"Initialized exuvia project at {p.root}\n  exuvia serve {args.dir}")


def cmd_serve(args: argparse.Namespace) -> None:
    root = Path(args.dir).resolve()
    _load_dotenv(root)
    import os

    if args.executor:
        os.environ["EXUVIA_EXECUTOR_URL"] = args.executor
    if args.scheduler:
        os.environ["EXUVIA_SCHEDULER"] = args.scheduler
    from . import serving
    from .server import create_app

    app = create_app(root, host=args.host)
    serving.run(
        app,
        args.host,
        args.port,
        on_started=lambda port: print(f"exuvia · {root.name} · http://{args.host}:{port}", flush=True),
    )


def cmd_hub(args: argparse.Namespace) -> None:
    import os

    root = Path(args.dir).resolve()
    root.mkdir(parents=True, exist_ok=True)
    _load_dotenv(root)
    if args.executor:
        os.environ["EXUVIA_EXECUTOR_URL"] = args.executor
    if args.scheduler:
        os.environ["EXUVIA_SCHEDULER"] = args.scheduler
    from . import serving
    from .server import create_hub_app

    app = create_hub_app(root, args.templates or os.environ.get("EXUVIA_TEMPLATES_DIR"), host=args.host)
    serving.run(
        app,
        args.host,
        args.port,
        on_started=lambda port: print(f"exuvia hub · {root} · http://{args.host}:{port}", flush=True),
    )


def cmd_run(args: argparse.Namespace) -> None:
    from .workspace import Workspace

    root = Path(args.dir).resolve()
    _load_dotenv(root)

    async def go() -> int:
        ws = Workspace(root)
        ws.bus.bind(asyncio.get_running_loop())
        ws.executor.start()
        targets = args.nodes or list(ws.graph.nodes)
        try:
            finals = await ws.run(
                targets,
                params=_cli_params(args.param),
                force=set(args.nodes) if args.force else set(),
                full_refresh=set(args.nodes) if args.full_refresh else None,
                trigger="cli",
                cascade=False,
            )
        finally:
            ws.executor.close()
        from . import mail

        # What the relay said about each email; pictures can take the browser
        # longer than the relay's own timeout, so no limit of our own.
        await asyncio.to_thread(mail.wait, None)
        failed = 0
        for name, run in finals.items():
            status = (run or {}).get("status")
            failed += status in ("failed", "skipped")
            line = f"{status:>8}  {name}"
            if run and run.get("error"):
                line += f"  — {run['error']}"
            print(line)
            stored = ws.store.run(run["id"]) if run and run.get("id") else None
            for e in (stored or {}).get("emails") or []:
                print(email_line(e))
        if not finals:
            print("everything is fresh")
        # An email that failed is reported, not a failed run: the node did its work.
        return 1 if failed else 0

    sys.exit(asyncio.run(go()))


def email_line(e: dict) -> str:
    """One email a run sent, under its node in ``exuvia run``'s output:
    ``   email  accepted  "Daily report" to a@example.com``."""
    to = ", ".join(e.get("to") or []) or "nobody"
    line = f"   email  {e.get('status', '?').replace('_', ' ')}  \"{e.get('subject', '')}\" to {to}"
    if e.get("refused"):
        line += f" (refused: {', '.join(e['refused'])})"
    if e.get("left_out"):
        line += f" (EXUVIA_MAIL_DOMAINS left out: {', '.join(e['left_out'])})"
    if e.get("error"):
        line += f"  — {e['error']}"
    return line


def cmd_backfill(args: argparse.Namespace) -> None:
    """Replay the graph (or the named nodes) once per value of one
    parameter, headlessly: what POST /api/backfill does on a server."""
    from .workspace import Workspace

    root = Path(args.dir).resolve()
    _load_dotenv(root)
    if args.values and (args.start or args.end):
        raise SystemExit("exuvia backfill: give --values, or --from and --to, not both")

    async def go() -> int:
        ws = Workspace(root)
        ws.bus.bind(asyncio.get_running_loop())
        ws.executor.start()
        try:
            try:
                bf = ws.backfill(
                    args.param,
                    values=[v for v in args.values.split(",") if v.strip()] if args.values else None,
                    start=args.start, end=args.end, weekdays=not args.every_day,
                    targets=args.nodes or None, params=_cli_params(args.with_param), force=args.force,
                )
            except (ValueError, KeyError, RuntimeError) as e:
                raise SystemExit(f"exuvia backfill: {e.args[0] if isinstance(e, KeyError) else e}") from None
            total = len(bf["values"])
            print(f"replaying {total} value{'s' * (total != 1)} of {args.param}: {bf['values'][0]} .. {bf['values'][-1]}")
            seen = 0
            while True:
                bf = ws.backfill_status() or bf
                while seen < bf["done"]:
                    v = bf["values"][seen]
                    seen += 1
                    print(f"{'failed' if v in bf['failed'] else 'done':>8}  {args.param}={v}  ({seen}/{total})")
                if bf["state"] != "running":
                    break
                await asyncio.sleep(0.2)
        finally:
            ws.executor.close()
        if bf["state"] == "failed":
            print(f"exuvia backfill: {bf['error']}", file=sys.stderr)
            return 1
        if bf["failed"]:
            print(f"{len(bf['failed'])} value(s) had a failed run: {', '.join(map(str, bf['failed']))}")
            return 1
        return 0

    sys.exit(asyncio.run(go()))


def cmd_status(args: argparse.Namespace) -> None:
    from .workspace import Workspace

    ws = Workspace(Path(args.dir).resolve(), recover_interrupted=False)
    st = ws.status(_cli_params(args.param))
    if args.json:
        print(json.dumps(st, default=str, indent=2))
        return
    for name in ws.graph.topo_order() if not ws.graph.cycle_members() else sorted(ws.graph.nodes):
        s = st[name]
        print(f"{s['state']:>8}  {name}" + (f"  ({s['reason']})" if s.get("reason") else ""))


def _cli_param_sets(specs: list[str] | None) -> list[dict[str, str]]:
    """``--param-set a=1,b=2`` (repeatable) -> list of parameter dicts."""
    out: list[dict[str, str]] = []
    for raw in specs or []:
        row: dict[str, str] = {}
        for item in raw.split(","):
            item = item.strip()
            if not item:
                continue
            key, sep, value = item.partition("=")
            if not sep or not key.strip():
                raise SystemExit(f"--param-set expects k=v[,k2=v2...], got {raw!r}")
            row[key.strip()] = value.strip()
        if row:
            out.append(row)
    return out


def cmd_publish_view(args: argparse.Namespace) -> None:
    from .view_publish import PublishViewError, publish_view

    root = Path(args.dir).resolve()
    _load_dotenv(root)
    out = Path(args.out).resolve() if args.out else (root / "dist" / args.view)
    try:
        res = publish_view(
            root,
            args.view,
            out,
            data_only=args.data_only,
            server=args.server,
            query_mode=args.query_mode,
            origin_url=args.origin_url,
            duckdb_url=args.duckdb_url,
            public_url=args.public_url,
            table_format=args.table_format,
            inline_limit=args.inline_limit,
            params=_cli_params(args.param),
            param_sets=_cli_param_sets(args.param_set),
            all_params=args.all_params,
            chrome=args.chrome,
            precompress=args.precompress,
        )
    except PublishViewError as e:
        if args.json:
            _json_error(str(e))
        raise SystemExit(str(e)) from e

    if args.json:
        print(json.dumps(res, indent=2))
        return
    mode_tag = "data-only refresh" if res["data_only"] else "published"
    br_note = f", {res['cold_load_br_bytes'] / 1024:.1f} KiB Brotli" if res["cold_load_br_bytes"] is not None else ""
    assets = res["assets"]
    asset_note = f", {len(assets)} picture, font and other files {sum(a['bytes'] for a in assets) / 1024:.1f} KiB" if assets else ""
    print(
        f"{mode_tag} {res['view']} -> {res['out']} "
        f"(query_mode={res['query_mode']}, format={res['format']}, "
        f"{res['cold_load_requests']} cold-load reqs, {res['cold_load_raw_bytes'] / 1024:.1f} KiB raw{br_note}{asset_note})"
    )
    for w in res["warnings"]:
        print(f"warning: {w}", file=sys.stderr)


def cmd_publish_workbench(args: argparse.Namespace) -> None:
    from .workbench_publish import PublishWorkbenchError, publish_workbench

    root = Path(args.dir).resolve()
    _load_dotenv(root)
    out = Path(args.out).resolve() if args.out else (root / "dist" / "workbench")
    try:
        res = publish_workbench(root, out, docs_url=args.docs_url)
    except PublishWorkbenchError as e:
        if args.json:
            _json_error(str(e))
        raise SystemExit(str(e)) from e
    if args.json:
        print(json.dumps(res, indent=2))
        return
    print(
        f"published the workbench of {res['project']} -> {res['out']} "
        f"({res['files']} files, {res['bytes'] / 2**20:.1f} MiB, {res['data_bytes'] / 2**20:.1f} of them data)"
    )
    if res["missing"]:
        print(f"warning: no output to show for {', '.join(res['missing'])}: run the project first", file=sys.stderr)


def cmd_mcp(args: argparse.Namespace) -> None:
    import os

    if not args.url:
        root = Path(args.dir or ".").resolve()
        _load_dotenv(root)
        if args.executor:
            os.environ["EXUVIA_EXECUTOR_URL"] = args.executor
        # Schedules belong to `exuvia serve`; an MCP session only edits and runs.
        os.environ.setdefault("EXUVIA_SCHEDULER", "external")
    from .mcp_server import main as mcp_main

    mcp_main(args.dir, args.url, args.compact)


def _cli_retract_keys(retract_file: str | None, retract_specs: list[str] | None) -> list[dict[str, Any]] | None:
    from .pushing import encode_retract_keys

    if retract_file is None and not retract_specs:
        return None
    out: list[dict[str, Any]] = []
    if retract_file is not None:
        out.extend(encode_retract_keys(retract_file))
    for spec in retract_specs or ():
        entry: dict[str, Any] = {}
        for part in spec.split(","):
            part = part.strip()
            if not part:
                continue
            if "=" not in part:
                raise SystemExit(f"exuvia push: --retract-key expects col=val,col2=val2, got {spec!r}")
            k, v = part.split("=", 1)
            entry[k.strip()] = v.strip()
        if not entry:
            raise SystemExit(f"exuvia push: empty --retract-key {spec!r}")
        out.append(entry)
    return out


def cmd_push(args: argparse.Namespace) -> None:
    from .pushing import PushError, push, push_many

    retract_keys = _cli_retract_keys(args.retract, args.retract_key)
    kw = {"params": _cli_params(args.param) or None, "note": args.note, "allow_http": args.allow_http}
    fresh: list[str] = []
    going: dict[str, str] = {}

    if args.file is None:
        if retract_keys is None:
            raise SystemExit("exuvia push: give a FILE to push, or --retract / --retract-key to withdraw keys")
        if args.more:
            raise SystemExit("exuvia push: --retract without a data file applies to one node")
        files: dict[str, str | None] = {args.node: None}
    else:
        pairs = [args.node, args.file, *(args.more or [])]
        if len(pairs) % 2:
            raise SystemExit("exuvia push: give each node with its file: NODE FILE [NODE FILE ...]")
        files = dict(zip(pairs[::2], pairs[1::2], strict=True))
        if len(files) * 2 != len(pairs):
            raise SystemExit("exuvia push: a node is named twice")
        if retract_keys is not None and len(files) > 1:
            raise SystemExit("exuvia push: --retract / --retract-key applies to a single node push")

    def shape(run: dict) -> str:
        return f"{run['rows']} rows" if run.get("rows") is not None else run.get("kind") or "output"

    try:
        if len(files) == 1:
            node_name, file_arg = next(iter(files.items()))
            run = push(
                args.url, node_name, file_arg, cascade=not args.no_cascade, retract=retract_keys, **kw
            )
            runs, started = {node_name: run}, run.get("cascade") or []
            fresh, going = run.get("up_to_date") or [], run.get("already_running") or {}
        elif args.atomic:
            done = push_many(
                args.url, files, cascade=not args.no_cascade, atomic=True,
                idempotency_key=args.idempotency_key, **kw,
            )
            runs, started = done["runs"], done.get("cascade") or []
            fresh, going = done.get("up_to_date") or [], done.get("already_running") or {}
        else:
            if args.no_cascade:
                runs = {}
                for n, f in files.items():
                    try:
                        runs[n] = push(args.url, n, f, cascade=False, **kw)
                    except PushError as e:
                        # As push_many says: the ones before it have new output.
                        done_msg = f" ({', '.join(runs)} already pushed, nothing cascaded)" if runs else ""
                        raise PushError(f"{n}: {e}{done_msg}") from None
                started = []
            else:
                done = push_many(args.url, files, **kw)
                runs, started = done["runs"], done["cascade"]
                fresh, going = done.get("up_to_date") or [], done.get("already_running") or {}
    except PushError as e:
        raise SystemExit(str(e)) from None
    for node, run in runs.items():
        print(f"pushed {node}: {shape(run)}, output {run.get('artifact_id')} (run {run.get('id')})")
    if args.no_cascade:
        print("nothing downstream was started (--no-cascade)")
        return
    if started:
        print(f"cascading to {', '.join(started)}")
    if fresh:
        print(f"already up to date: {', '.join(fresh)}")
    if going:
        # Left to a run already going, which brings it up to date (#424).
        print("already running: " + ", ".join(f"{n} (run {r})" for n, r in going.items()))
    if len(runs) == 1 and not (started or fresh or going):
        # The hub cascades from one push only when its output is new (#764). An older hub doesn't say.
        [run] = runs.values()
        if (run.get("receipt") or {}).get("changed") is False:
            print("unchanged: nothing downstream was started")


def cmd_cancel(args: argparse.Namespace) -> None:
    from .pushing import PushError, cancel_run

    try:
        cancel_run(args.url, args.run_id, allow_http=args.allow_http)
    except PushError as e:
        raise SystemExit(str(e)) from None
    print(f"stopping run {args.run_id}: it ends failed, with the error `cancelled`")


def cmd_mirror(args: argparse.Namespace) -> None:
    from .mirror import LocalSource, MirrorError, RemoteSource, mirror

    # --json: stdout is one JSON line, whatever happens; the lines a run
    # says along the way (a tag left out, say) go to stderr.
    say = (lambda line: print(line, file=sys.stderr)) if args.json else print
    dest = Path(args.dest).resolve()
    try:
        if args.url and args.project:
            raise MirrorError("give --url or --project, not both")
        if args.url:
            source: RemoteSource | LocalSource = RemoteSource(args.url, allow_http=args.allow_http)
        else:
            root = Path(args.project or ".").resolve()
            if dest == root or root in dest.parents:
                raise MirrorError(f"{dest} is inside the project: mirror into a folder outside it")
            _load_dotenv(root)
            source = LocalSource(root)
        done = mirror(
            source, dest, branch=args.branch, remote=args.remote, github=args.github, prefix=args.prefix, log=say
        )
    except MirrorError as e:
        if args.json:
            _json_error(str(e))
        raise SystemExit(f"exuvia mirror: {e}") from None
    except SystemExit as e:  # a .env that names an unreadable secret file, say
        if args.json and isinstance(e.code, str):
            _json_error(e.code)
        raise
    except Exception as e:
        if args.json:  # still one line for the caller; the traceback goes to stderr
            print(json.dumps({"error": f"{type(e).__name__}: {e}"}), flush=True)
        raise
    if args.json:
        print(json.dumps(done), flush=True)
        return
    if not done["tip"]:
        print(f"nothing to mirror: {source.where} has no code revisions yet")
        return
    # The tip goes with the branch it names, not at the end of the line, where
    # it would read as the commit of whatever came last (a new tag, say).
    where = f"{args.branch} at {done['tip'][:12]} in {dest}" + (f" under {done['prefix']}/" if done["prefix"] else "")
    line = f"{done['commits']} new commit{'s' * (done['commits'] != 1)} on {where}" if done["commits"] else (
        f"{where} is up to date"
    )
    if done["pushed"]:
        line += f", pushed to {done['remote']}"
    if done.get("tags"):
        line += f"; {done['tags']} new tag{'s' * (done['tags'] != 1)}"
    if done.get("tags_pushed"):
        line += f" ({done['tags_pushed']} pushed)" if done.get("tags") else f"; {done['tags_pushed']} tag{'s' * (done['tags_pushed'] != 1)} pushed"
    print(line)


def _json_error(message: str) -> None:
    """``{"error": message}`` as the one line on stdout, then exit 1."""
    print(json.dumps({"error": message}), flush=True)
    raise SystemExit(1)


def cmd_runner(args: argparse.Namespace) -> None:
    from .desktop import Approvals, DesktopRunner, RunnerStop, approve_pending, home

    if args.action == "approve":
        approve_pending(Approvals(home()))
        return
    if not args.url or not args.label:
        raise SystemExit("exuvia runner: give the hub (--url) and at least one --label (the nodes' runs_on)")
    try:
        runner = DesktopRunner(args.url, args.label, name=args.name, allow_http=args.allow_http)
    except RunnerStop as e:
        raise SystemExit(f"exuvia runner: {e}") from None
    try:
        if args.once:
            done = runner.run_once()
            print("no run came" if done is None else ("done" if done.get("ok") else f"failed: {done.get('error')}"))
        else:
            runner.run_forever()
    except RunnerStop as e:
        raise SystemExit(f"exuvia runner: {e}") from None
    except KeyboardInterrupt:
        pass
    finally:
        runner.close()


def cmd_users(args: argparse.Namespace) -> None:
    """``exuvia users link-oidc``: link each user who signed in through a
    sign-in proxy to the OIDC claim value their first OIDC sign-in will
    have (users.propose_links). A dry run unless --apply."""
    from .db import SQLiteDatabase, database_url
    from .users import open_users, propose_links

    root = Path(args.dir).resolve()
    _load_dotenv(root)
    hub_db, project_db = root / ".exuvia" / "hub.db", root / ".exuvia" / "exuvia.db"
    if database_url() or hub_db.is_file():
        store = open_users(hub_db)  # a hub's list (or the shared EXUVIA_DB's, under EXUVIA_DB_SCOPE)
    elif project_db.is_file():
        store = open_users(SQLiteDatabase(project_db))  # `exuvia serve`'s, in the project's database
    else:
        raise SystemExit(f"exuvia users: no user list at {root}: give the hub's folder (or a project's, for exuvia serve)")
    try:
        try:
            plan = propose_links(store, args.claim, args.source, args.strip_domain)
        except ValueError as e:
            raise SystemExit(f"exuvia users: {e}") from None
        if args.apply:
            for r in plan["links"]:
                store.add_link(r["user_id"], r["claim"], r["value"], by="exuvia users link-oidc")
        if args.json:
            print(json.dumps({**plan, "applied": bool(args.apply)}))
            return
        verb = "linked" if args.apply else "would link"
        print(f"{verb} {len(plan['links'])} user{'s' * (len(plan['links']) != 1)} to their first OIDC sign-in"
              f" with {plan['claim']}:")
        for r in plan["links"]:
            print(f"  {r['name']} ({r['user_id']}, signed in as {r['from']}) -> {r['claim']}={r['value']}")
        if plan["skipped"]:
            print(f"skipped {len(plan['skipped'])}:")
            for r in plan["skipped"]:
                print(f"  {r['name']} ({r['user_id']}): {r['why']}")
        if not args.apply:
            print("dry run: nothing was written. Run it again with --apply to make these links.")
    finally:
        store.close()


def cmd_executor(args: argparse.Namespace) -> None:
    import os

    from . import serving
    from .executor_service import create_executor_app

    if not os.environ.get("EXUVIA_EXECUTOR_TOKEN") and args.host not in ("127.0.0.1", "localhost"):
        print("warning: EXUVIA_EXECUTOR_TOKEN is not set and the executor is listening beyond localhost", file=sys.stderr)
    serving.run(
        create_executor_app(),
        args.host,
        args.port,
        on_started=lambda port: print(f"exuvia executor · http://{args.host}:{port}", flush=True),
    )


def main() -> None:
    from . import __version__

    ap = argparse.ArgumentParser(prog="exuvia", description="Build, schedule and share internal data apps with your coding agent")
    # Before any subcommand is required, and without reading settings or
    # secrets, so a container's smoke check works whatever its setup.
    ap.add_argument("--version", action="version", version=f"exuvia {__version__}")
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="scaffold a project")
    p.add_argument("dir", help="the folder to make the project in (made when missing)")
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("serve", help="run UI + API + scheduler")
    p.add_argument("dir", nargs="?", default=".", help="the project folder (default: .)")
    p.add_argument("--host", default="127.0.0.1", help="the address to listen on (default: 127.0.0.1, this machine only)")
    p.add_argument("--port", type=int, default=7420, help="the port to listen on (default: 7420)")
    p.add_argument("--executor", metavar="URL", help="run nodes on a remote `exuvia executor` (env EXUVIA_EXECUTOR_URL)")
    p.add_argument("--scheduler", choices=["internal", "external"],
                   help="external: schedules only advance via POST /api/schedule/tick (env EXUVIA_SCHEDULER)")
    p.set_defaults(fn=cmd_serve)

    p = sub.add_parser("hub", help="serve many projects from one directory")
    p.add_argument("dir", help="the folder whose subfolders are the projects")
    p.add_argument("--host", default="127.0.0.1", help="the address to listen on (default: 127.0.0.1, this machine only)")
    p.add_argument("--port", type=int, default=7420, help="the port to listen on (default: 7420)")
    p.add_argument("--templates", metavar="DIR", help="project templates (env EXUVIA_TEMPLATES_DIR)")
    p.add_argument("--executor", metavar="URL", help="run nodes on a remote `exuvia executor` (env EXUVIA_EXECUTOR_URL)")
    p.add_argument("--scheduler", choices=["internal", "external"],
                   help="external: schedules only advance via POST /api/schedule/tick (env EXUVIA_SCHEDULER)")
    p.set_defaults(fn=cmd_hub)

    p = sub.add_parser("run", help="run nodes headlessly")
    p.add_argument("dir", nargs="?", default=".", help="the project folder (default: .)")
    p.add_argument("nodes", nargs="*", help="these nodes and their stale upstream; default every stale node")
    p.add_argument("--force", action="store_true", help="re-run named nodes even if fresh")
    p.add_argument(
        "--full-refresh", action="store_true",
        help="rebuild the named partitioned nodes from an empty output (what the run returns becomes all of it)",
    )
    p.add_argument("--param", action="append", metavar="NAME=VALUE",
                   help="run parameter, repeatable (e.g. --param as_of=2026-03-02)")
    p.set_defaults(fn=cmd_run)

    p = sub.add_parser(
        "backfill", help="replay the graph once per value of a parameter (a date range of as_of, say), headlessly"
    )
    p.add_argument("dir", nargs="?", default=".", help="the project folder (default: .)")
    p.add_argument("nodes", nargs="*", help="only these nodes (and what they need); default every node")
    p.add_argument("--param", required=True, metavar="NAME", help="the parameter to replay, e.g. as_of")
    p.add_argument("--from", dest="start", metavar="YYYY-MM-DD", help="the first date (a date parameter)")
    p.add_argument("--to", dest="end", metavar="YYYY-MM-DD", help="the last date, included")
    p.add_argument("--every-day", action="store_true", help="weekends too (default: Monday to Friday)")
    p.add_argument("--values", metavar="A,B,...", help="the values to replay, instead of a date range")
    p.add_argument("--force", action="store_true", help="re-run nodes that are already fresh for a value")
    p.add_argument("--with", dest="with_param", action="append", metavar="NAME=VALUE",
                   help="another parameter's value for every run, repeatable")
    p.set_defaults(fn=cmd_backfill)

    p = sub.add_parser("status", help="print node freshness")
    p.add_argument("dir", nargs="?", default=".", help="the project folder (default: .)")
    p.add_argument("--json", action="store_true", help="print it as JSON")
    p.add_argument("--param", action="append", metavar="NAME=VALUE", help="status for this parameter set")
    p.set_defaults(fn=cmd_status)

    p = sub.add_parser(
        "publish-view",
        help="pre-bundle an unmodified view and its content-addressed data into a portable static/edge directory",
    )
    p.add_argument("dir", help="the project folder (e.g. . or examples/climate_warming)")
    p.add_argument("view", help="the view's name under views/<name>/")
    p.add_argument("-o", "--out", metavar="DIR", help="output directory (default: <project>/dist/<view>)")
    p.add_argument(
        "--data-only", action="store_true",
        help="refresh content-addressed data artifacts, the manifest and the page's title and card without rebuilding JS",
    )
    p.add_argument(
        "--server", action="store_true",
        help="also emit a zero-dependency Node 22 static server (server.mjs + package.json) for Cloud Run --no-build",
    )
    p.add_argument(
        "--query-mode", choices=["auto", "static", "duckdb-wasm", "origin", "hybrid"], default="auto",
        help="how to handle dynamic useQuery(sql) calls (default: auto)",
    )
    p.add_argument(
        "--origin-url", metavar="URL",
        help="Exuvia origin URL for edge-cached GET /api/views/{name}/query fallback",
    )
    p.add_argument("--duckdb-url", metavar="URL", help="custom DuckDB-WASM ESM bundle URL")
    p.add_argument(
        "--public-url", metavar="URL",
        help="the address the bundle will be served at (https://example.com/app/): the picture named by \"card\" in "
        "view.json shows in chat apps and social sites only with it. --data-only keeps the one published before",
    )
    p.add_argument(
        "--format", dest="table_format", choices=["auto", "columnar", "arrow"], default="auto",
        help="table artifact encoding: auto (compact columnar unless apache-arrow is imported), columnar or arrow",
    )
    p.add_argument(
        "--inline-limit", type=int, default=16384, metavar="BYTES",
        help="inline data artifacts at or below this byte size directly in index.html (default: 16384; 0 disables)",
    )
    p.add_argument("--param", action="append", metavar="NAME=VALUE", help="default parameter override, repeatable")
    p.add_argument(
        "--param-set", action="append", metavar="K=V[,K2=V2...]",
        help="additional parameter combination to pre-export for useParams, repeatable",
    )
    p.add_argument(
        "--all-params", action="store_true",
        help="export every historical parameter combination stored for the view's read nodes",
    )
    p.add_argument(
        "--chrome", choices=["minimal", "none"],
        help="minimal floating theme/parameter pill (default) or none. --data-only keeps the one published before",
    )
    p.add_argument("--precompress", action="store_true", default=None, help="write .br and .gz sidecars")
    p.add_argument("--no-precompress", dest="precompress", action="store_false", help="skip .br and .gz sidecars")
    p.add_argument("--json", action="store_true", help="print a JSON summary")
    p.set_defaults(fn=cmd_publish_view)

    p = sub.add_parser(
        "publish-workbench",
        help="write a project's whole workbench as static files: everything to look at, and no server to run it",
    )
    p.add_argument("dir", nargs="?", default=".", help="the project folder (default: .)")
    p.add_argument("-o", "--out", metavar="DIR", help="output directory (default: <project>/dist/workbench)")
    p.add_argument(
        "--docs-url", metavar="URL", default="https://exuvia.run/docs/getting-started/",
        help="where the page sends someone who tries what needs a server (default: %(default)s)",
    )
    p.add_argument("--json", action="store_true", help="print a JSON summary")
    p.set_defaults(fn=cmd_publish_workbench)

    p = sub.add_parser("mcp", help="serve a project's agent tools to MCP clients over stdio")
    p.add_argument("dir", nargs="?", help="project to open in this process (default: .)")
    p.add_argument("--url", metavar="URL",
                   help="relay to a running `exuvia serve` (its address) or hub project (<hub>/p/<project>) instead; "
                        "sends EXUVIA_API_TOKEN when set")
    p.add_argument("--executor", metavar="URL", help="run nodes on a remote `exuvia executor` (env EXUVIA_EXECUTOR_URL)")
    p.add_argument("--compact", action="store_true",
                   help="offer the tools nearly every task uses and the rest behind `read` and `write`, for a client that "
                        "puts every tool's schema in the model's context")
    p.set_defaults(fn=cmd_mcp)

    p = sub.add_parser("push", help="upload a push node's output to a running exuvia (from the machine that has the data)")
    p.add_argument("node", help="the push node (@exuvia.node(push=True))")
    p.add_argument("file", nargs="?", help="a .parquet, .csv or .json file (optional with --retract / --retract-key)")
    p.add_argument("more", nargs="*", metavar="NODE FILE",
                   help="more push nodes and their files: all are pushed, then what is downstream runs once")
    p.add_argument("--retract", metavar="FILE",
                   help="withdraw keys listed in a .json, .csv or .parquet file (keyed merge push nodes)")
    p.add_argument("--retract-key", action="append", metavar="COL=VAL,...",
                   help="withdraw one key (e.g. --retract-key day=2026-01-01,id=B), repeatable")
    p.add_argument("--atomic", action="store_true",
                   help="stage all targets and switch the visible snapshot together in one atomic commit")
    p.add_argument("--idempotency-key", metavar="KEY",
                   help="idempotency key for safe retries of an --atomic multi-node push")
    p.add_argument("--no-cascade", action="store_true",
                   help="start nothing downstream (POST /api/cascade, or a later push, does it)")
    p.add_argument("--url", required=True, metavar="URL",
                   help="the project: <hub>/p/<project>, or an `exuvia serve` address; sends EXUVIA_API_TOKEN")
    p.add_argument("--param", action="append", metavar="NAME=VALUE",
                   help="the run parameters this output is for, repeatable (e.g. --param as_of=2026-11-20)")
    p.add_argument("--note", help="a line for the run's log, e.g. where the data came from")
    p.add_argument("--allow-http", action="store_true", help="send to a plain-http address on another machine anyway")
    p.set_defaults(fn=cmd_push)

    p = sub.add_parser("runner", help="run a hub's runs_on nodes on this machine, once you approve their code")
    p.add_argument("action", nargs="?", choices=["approve"],
                   help="approve: show the code runs brought that waits for approval here, and approve it")
    p.add_argument("--url", metavar="URL", help="the hub (or an `exuvia serve` address); sends EXUVIA_API_TOKEN")
    p.add_argument("--label", action="append", metavar="LABEL",
                   help="run nodes with this runs_on, repeatable (e.g. --label desk)")
    p.add_argument("--name", help="this runner's name on the hub (default: the machine's name)")
    p.add_argument("--once", action="store_true", help="wait for one run (up to 25 s), run it and stop")
    p.add_argument("--allow-http", action="store_true", help="talk to a plain-http address on another machine anyway")
    p.set_defaults(fn=cmd_runner)

    p = sub.add_parser("cancel", help="stop a queued or running run on a running exuvia")
    p.add_argument("run_id", help="the run's id (the workbench's run history, or the MCP list_runs tool)")
    p.add_argument("--url", required=True, metavar="URL",
                   help="the project: <hub>/p/<project>, or an `exuvia serve` address; sends EXUVIA_API_TOKEN")
    p.add_argument("--allow-http", action="store_true", help="send to a plain-http address on another machine anyway")
    p.set_defaults(fn=cmd_cancel)

    p = sub.add_parser("mirror", help="copy a project's code history into a git repository, and push it")
    p.add_argument("dest", help="the git repository to commit to (made when it is missing or an empty folder)")
    p.add_argument("--url", metavar="URL",
                   help="the project: <hub>/p/<project>, or an `exuvia serve` address; sends EXUVIA_API_TOKEN")
    p.add_argument("--project", metavar="DIR", help="a project folder on this machine instead (default: .)")
    p.add_argument("--branch", default="exuvia", help="the branch the history goes on (default: exuvia)")
    p.add_argument("--prefix", metavar="DIR",
                   help="put the project's files under this folder and leave the rest of the branch alone, "
                        "so one branch can hold several projects; its tags are named DIR/<tag>")
    p.add_argument("--remote", metavar="REMOTE", help="push the branch here afterwards: a remote's name or a git URL")
    p.add_argument("--github", metavar="OWNER/NAME",
                   help="push to this GitHub repository through the gh CLI, creating it (private) when missing")
    p.add_argument("--allow-http", action="store_true", help="read from a plain-http address on another machine anyway")
    p.add_argument("--json", action="store_true",
                   help='print one JSON line: {"commits", "tip", "revision", "prefix", "pushed", "remote", "tags", '
                        '"tags_pushed"}, or {"error"} and exit 1')
    p.set_defaults(fn=cmd_mirror)

    p = sub.add_parser("executor", help="serve node execution over HTTP")
    p.add_argument("--host", default="127.0.0.1", help="the address to listen on (default: 127.0.0.1, this machine only)")
    p.add_argument("--port", type=int, default=8080, help="the port to listen on (default: 8080)")
    p.set_defaults(fn=cmd_executor)

    from .toolcli import add_parser as add_tool_parser

    add_tool_parser(sub)

    from .envcli import add_parser as add_env_parser

    add_env_parser(sub)

    from .setupcli import add_parser as add_setup_parser

    add_setup_parser(sub)

    p = sub.add_parser("users", help="a hub's user list: link people to their OIDC sign-in before switching to it")
    users_sub = p.add_subparsers(dest="action", required=True)
    q = users_sub.add_parser(
        "link-oidc",
        help="link each user who signed in through a sign-in proxy to the OIDC claim value their first OIDC "
             "sign-in will have, so it keeps their projects (a dry run unless --apply)",
    )
    q.add_argument("dir", help="the hub's folder (or a project's, for exuvia serve)")
    q.add_argument("--claim", required=True, metavar="CLAIM",
                   help="the OIDC claim to match, e.g. preferred_username or windows_username")
    q.add_argument("--from", dest="source", choices=["subject", "name", "email"], default="subject",
                   help="the value to expect: the user header's value (subject, the default), their name or email")
    q.add_argument("--strip-domain", action="store_true", help=r"drop a DOMAIN\ prefix or an @REALM suffix")
    q.add_argument("--apply", action="store_true", help="write the links (without it, only list them)")
    q.add_argument("--json", action="store_true", help="print the plan as JSON")
    q.set_defaults(fn=cmd_users)

    p = sub.add_parser("secrets-key", help="print a new key for EXUVIA_SECRETS_KEY (encrypts the projects' secrets)")
    p.set_defaults(fn=cmd_secrets_key)

    _safe_stdio()
    args = ap.parse_args()
    try:
        if args.cmd not in ("setup", "mcp-headers"):
            load_secret_files()
        if args.cmd not in ("secrets-key", "setup", "mcp-headers"):
            check_secrets_key()
    except SystemExit as e:
        if args.cmd == "mirror" and args.json and isinstance(e.code, str):
            _json_error(e.code)  # `mirror --json` answers in JSON, a bad setting too
        raise
    args.fn(args)


def _safe_stdio() -> None:
    """Keep CLI output from crashing with UnicodeEncodeError when stdout or
    stderr uses a legacy non-UTF-8 code page (e.g. piped Windows cp1252; #559).
    A pipe there is opened with errors='surrogateescape', not 'strict', and
    that fails on a character the code page lacks all the same."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        encoding = (getattr(stream, "encoding", None) or "").lower().replace("-", "").replace("_", "")
        if (callable(reconfigure) and not encoding.startswith("utf")
                and getattr(stream, "errors", None) in ("strict", "surrogateescape")):
            try:
                reconfigure(errors="replace")
            except (OSError, ValueError):
                pass


if __name__ == "__main__":
    main()
