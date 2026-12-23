"""``exuvia setup``: configure coding agents for an exuvia hub or project.

    exuvia setup antigravity --url URL [--token TOKEN | --token-stdin | --token-prompt | --token-file PATH] [--check]
    exuvia setup antigravity --cloud --url URL [--dir DIR] [--check]
    exuvia setup claude --cloud --url URL [--dir DIR] [--name NAME] [--env-var VAR] [--check]
    exuvia setup codex --url URL [--name NAME] [--config PATH] [--token-stdin | --token-prompt | --no-auth] [--check]
    exuvia setup claude|codex|antigravity --cli [--url URL] [--dir DIR] [--check]
    exuvia mcp-headers --url URL

Local mode (default) merges an ``exuvia`` entry into Antigravity's MCP config
(``~/.gemini/config/mcp_config.json``): direct Streamable HTTP (``serverUrl``)
when using an agent token or an unauthenticated server, or the local stdio
relay (``uvx exuvia@latest mcp --url ...``) when reading a shared token from
``EXUVIA_API_TOKEN_FILE``. Secrets are never printed to stdout or stderr.

Cloud / workspace mode (``--cloud`` or ``--workspace``) scaffolds
``.agents/skills/exuvia/SKILL.md`` in the repository so Antigravity Remote
Agents — which ignore repo-scoped ``.agents/mcp_config.json`` — auto-discover
the hub or project URL, ``uvx exuvia@latest tool`` commands, and the exact
Network secret settings to configure in Antigravity Project Settings.

``exuvia setup claude --cloud`` is for Claude Code on the web (claude.ai/code),
where servers added with ``claude mcp add --scope user`` don't carry over: it
writes or merges the repository's ``.mcp.json`` with an HTTP server whose
``Authorization`` header is ``Bearer ${EXUVIA_API_TOKEN:-}``, filled in from
the cloud environment's variables when a session starts (never a literal
token), approves the server in ``.claude/settings.json`` when the repository
has one, and prints the steps left to do in claude.ai/code.

``exuvia setup codex`` stores a hub-specific token in the OS credential store
(Windows Credential Manager, macOS Keychain, Linux Secret Service, or a private
``0600`` file fallback) and writes/migrates ``[mcp_servers.<name>]`` in
``~/.codex/config.toml`` to use ``http_headers_helper`` (``exuvia mcp-headers``),
removing any legacy ``bearer_token_env_var`` so token rotation works without
restarting Codex and credentials never enter config files or command arguments.

``--cli`` (each of the three) sets up no MCP server: it writes a short skill
into the repository that has the agent use ``exuvia tool`` and ``exuvia run``
from its shell (setup_skill.py).
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import subprocess
import sys
import tempfile
import tomllib
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from .terminal import is_terminal

_PROJECT_PATH = re.compile(r"^/p/([^/]+)$")


def add_parser(sub: Any) -> None:
    p = sub.add_parser(
        "setup",
        help="configure coding agents (Antigravity, Claude Code cloud sessions, Codex), or a free Cloudflare deploy",
    )
    setup = p.add_subparsers(dest="setup_target", required=True)

    from .setup_cloudflare import add_parser as add_cloudflare_parser

    add_cloudflare_parser(setup)

    q = setup.add_parser(
        "antigravity",
        help="configure Antigravity (local ~/.gemini/config/mcp_config.json, or --cloud repo skill)",
        description=(
            "Configure Antigravity for an exuvia hub or project. By default, merges an entry into "
            "~/.gemini/config/mcp_config.json for Local Antigravity (App / CLI / IDE). With --cloud "
            "(or --workspace), scaffolds .agents/skills/exuvia/SKILL.md in the current repo for "
            "Antigravity Remote Agents and prints the Network secret settings to add."
        ),
    )
    q.add_argument(
        "--url",
        metavar="URL",
        help="the exuvia hub or project address (env EXUVIA_URL), e.g. https://exuvia.example.com",
    )
    q.add_argument(
        "--allow-http",
        action="store_true",
        help="allow a plain-http address on another machine",
    )
    q.add_argument(
        "--cloud",
        "--workspace",
        dest="cloud",
        action="store_true",
        help="scaffold .agents/skills/exuvia/SKILL.md for Antigravity Remote Agents instead of local mcp_config.json",
    )
    q.add_argument(
        "--dir",
        default=".",
        metavar="DIR",
        help="repository directory for --cloud / --workspace (default: .)",
    )
    q.add_argument(
        "--name",
        default="exuvia",
        metavar="NAME",
        help="MCP server name in mcp_config.json (default: exuvia)",
    )
    q.add_argument(
        "--config",
        metavar="PATH",
        help="path to Antigravity mcp_config.json (default: ~/.gemini/config/mcp_config.json)",
    )
    q.add_argument(
        "--check",
        action="store_true",
        help="verify connectivity and authentication against --url after writing the configuration",
    )
    auth = q.add_mutually_exclusive_group()
    auth.add_argument(
        "--token",
        metavar="TOKEN",
        help="bearer token (e.g. exv_... agent token) for direct serverUrl config (never printed)",
    )
    auth.add_argument(
        "--token-stdin",
        action="store_true",
        help="read the bearer token from stdin instead of passing it as an argument",
    )
    auth.add_argument(
        "--token-prompt",
        action="store_true",
        help="prompt for the bearer token without echo on an interactive terminal",
    )
    auth.add_argument(
        "--token-file",
        metavar="PATH",
        help="path to a file holding the shared API token; configures the uvx exuvia@latest mcp relay",
    )
    q.set_defaults(fn=cmd_antigravity)

    c = setup.add_parser(
        "claude",
        help="configure Claude Code cloud sessions (claude.ai/code): writes the repo's .mcp.json",
        description=(
            "Configure Claude Code on the web (claude.ai/code) for an exuvia hub or project. With --cloud, "
            "writes or merges .mcp.json in the repository with an HTTP server whose Authorization header reads "
            "the agent token from an environment variable (never a literal token), approves it in "
            ".claude/settings.json when the repository has one, and prints the steps left in claude.ai/code. "
            "For Claude Code on your own computer, use the claude mcp add command on the hub's Connect page."
        ),
    )
    c.add_argument(
        "--url",
        metavar="URL",
        help="the exuvia hub or project address (env EXUVIA_URL), e.g. https://exuvia.example.com",
    )
    c.add_argument("--allow-http", action="store_true", help="allow a plain-http address on another machine")
    c.add_argument(
        "--cloud",
        action="store_true",
        help="write the repository's .mcp.json for Claude Code cloud sessions (this or --cli is required)",
    )
    c.add_argument("--dir", default=".", metavar="DIR", help="repository directory (default: .)")
    c.add_argument("--name", default="exuvia", metavar="NAME", help="MCP server name in .mcp.json (default: exuvia)")
    c.add_argument(
        "--env-var",
        default="EXUVIA_API_TOKEN",
        metavar="VAR",
        help="environment variable that holds the agent token in the cloud environment (default: EXUVIA_API_TOKEN)",
    )
    c.add_argument(
        "--check",
        action="store_true",
        help="verify the connection with the token in --env-var (or EXUVIA_API_TOKEN) after writing .mcp.json",
    )
    c.set_defaults(fn=cmd_claude)

    x = setup.add_parser(
        "codex",
        help="configure Codex (~/.codex/config.toml) with an OS credential store + http_headers_helper",
        description=(
            "Configure Codex for a remote exuvia hub or project over Streamable HTTP. Stores the hub-specific "
            "token in the OS credential store (Windows Credential Manager, macOS Keychain, Linux Secret Service, "
            "or a private 0600 file fallback) and writes/migrates [mcp_servers.<name>] in ~/.codex/config.toml "
            "to use http_headers_helper (removing any legacy bearer_token_env_var). Secrets never enter config "
            "files, command arguments, or logs; re-run this command to rotate the token while Codex is running."
        ),
    )
    x.add_argument(
        "--url",
        metavar="URL",
        help="the exuvia hub or project address (env EXUVIA_URL), e.g. https://exuvia.example.com",
    )
    x.add_argument("--allow-http", action="store_true", help="allow a plain-http address on another machine")
    x.add_argument("--name", default="exuvia", metavar="NAME", help="MCP server name in config.toml (default: exuvia)")
    x.add_argument(
        "--config",
        metavar="PATH",
        help="path to Codex config.toml (default: $CODEX_HOME/config.toml or ~/.codex/config.toml)",
    )
    x.add_argument(
        "--helper",
        metavar="CMD",
        help="override the http_headers_helper command written to config.toml (default: uvx exuvia@latest mcp-headers --url <origin>)",
    )
    x.add_argument(
        "--check",
        action="store_true",
        help="verify connectivity and authentication against --url after saving the token and config",
    )
    xauth = x.add_mutually_exclusive_group()
    xauth.add_argument(
        "--token-stdin",
        action="store_true",
        help="read the bearer token from stdin (keeps it out of command arguments and shell history)",
    )
    xauth.add_argument(
        "--token-prompt",
        action="store_true",
        help="prompt for the bearer token without echo on an interactive terminal",
    )
    xauth.add_argument(
        "--no-auth",
        action="store_true",
        help="configure an unauthenticated HTTP server (no credential stored or http_headers_helper set)",
    )
    x.set_defaults(fn=cmd_codex)

    for agent in (q, c, x):
        agent.add_argument(
            "--cli",
            action="store_true",
            help="write a skill into the repository (--dir) that uses `exuvia tool` and `exuvia run` from the agent's "
                 "shell, instead of an MCP server; without --url it works on the project folder itself",
        )
    x.add_argument("--dir", default=".", metavar="DIR", help="repository directory for --cli (default: .)")

    h = sub.add_parser(
        "mcp-headers",
        help="print JSON HTTP Authorization header for a hub from the OS credential store (Codex http_headers_helper)",
        description=(
            "Print {\"Authorization\": \"Bearer <token>\"} for the hub's origin from the OS credential store. "
            "Intended for Codex's mcp_servers.<name>.http_headers_helper setting; do not run in shared transcripts."
        ),
    )
    h.add_argument(
        "--url",
        metavar="URL",
        help="the exuvia hub or project address (env EXUVIA_URL), e.g. https://exuvia.example.com",
    )
    h.set_defaults(fn=cmd_mcp_headers)


def _normalize_url(raw: str | None, allow_http: bool, prog: str = "exuvia setup antigravity") -> tuple[str, str]:
    """Validate and normalize ``--url`` (or ``EXUVIA_URL``) into
    ``(base_url, mcp_url)``."""
    from .remote import check_url

    url = (raw or os.environ.get("EXUVIA_URL") or "").strip()
    if not url:
        raise SystemExit(
            f"{prog}: give the hub or project address with --url (or set EXUVIA_URL)"
        )
    try:
        checked = check_url(url, allow_http)
    except ValueError as e:
        raise SystemExit(f"{prog}: {e}") from None
    if checked.endswith("/mcp"):
        return checked[:-4], checked
    return checked, f"{checked}/mcp"


def _local_entry(
    base_url: str,
    mcp_url: str,
    *,
    token: str | None,
    token_stdin: bool,
    token_prompt: bool,
    token_file: str | None,
    stdin: Any = None,
) -> tuple[dict[str, Any], str, str | None, str | None]:
    """Build the ``mcpServers.<name>`` entry, a short mode description (never
    containing the secret), and ``(bearer, token_file)`` for optional ``--check``."""
    from .nethttp import loopback

    stream = stdin or sys.stdin
    if token_file is not None:
        tf = token_file.strip()
        if not tf:
            raise SystemExit("exuvia setup antigravity: --token-file cannot be empty")
        return (
            {
                "command": "uvx",
                "args": ["exuvia@latest", "mcp", "--url", base_url],
                "env": {"EXUVIA_API_TOKEN_FILE": tf},
            },
            f"stdio relay using EXUVIA_API_TOKEN_FILE={tf}",
            None,
            tf,
        )

    bearer: str | None = None
    if token_stdin:
        bearer = stream.read().strip()
        if not bearer:
            raise SystemExit("exuvia setup antigravity: --token-stdin read an empty token")
    elif token_prompt:
        if not is_terminal(stream):
            raise SystemExit(
                "exuvia setup antigravity: --token-prompt needs an interactive terminal "
                "(use --token-stdin or EXUVIA_API_TOKEN instead)"
            )
        bearer = getpass.getpass("Agent token (exv_..., not shown): ").strip()
        if not bearer:
            raise SystemExit("exuvia setup antigravity: no token given")
    elif token is not None:
        bearer = token.strip()
        if not bearer:
            raise SystemExit("exuvia setup antigravity: --token cannot be empty")
    elif os.environ.get("EXUVIA_API_TOKEN_FILE"):
        tf = os.environ["EXUVIA_API_TOKEN_FILE"].strip()
        return (
            {
                "command": "uvx",
                "args": ["exuvia@latest", "mcp", "--url", base_url],
                "env": {"EXUVIA_API_TOKEN_FILE": tf},
            },
            f"stdio relay using EXUVIA_API_TOKEN_FILE={tf}",
            None,
            tf,
        )
    elif os.environ.get("EXUVIA_API_TOKEN"):
        bearer = os.environ["EXUVIA_API_TOKEN"].strip()
    elif is_terminal(stream) and not loopback(urlsplit(base_url).hostname or ""):
        entered = getpass.getpass("Agent token (exv_..., not shown; press Enter to skip): ").strip()
        if entered:
            bearer = entered

    if bearer:
        return (
            {
                "serverUrl": mcp_url,
                "headers": {"Authorization": f"Bearer {bearer}"},
            },
            f"direct Streamable HTTP ({mcp_url}) with Authorization: Bearer header",
            bearer,
            None,
        )

    return (
        {"serverUrl": mcp_url},
        f"direct Streamable HTTP ({mcp_url}) without auth headers",
        None,
        None,
    )


def _read_json_object(config_path: Path, prog: str) -> dict[str, Any]:
    """The JSON object in ``config_path`` ({} when it is missing or blank);
    exits rather than overwrite a file that is not a JSON object."""
    if not config_path.exists():
        return {}
    raw = config_path.read_text(encoding="utf-8")
    if not raw.strip():
        return {}
    try:
        data = json.loads(raw)
    except json.JSONDecodeError as e:
        raise SystemExit(f"{prog}: {config_path} is not valid JSON ({e.msg} at line {e.lineno})") from None
    if not isinstance(data, dict):
        raise SystemExit(f"{prog}: {config_path} must contain a JSON object")
    return data


def _umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


def _write_json(config_path: Path, data: dict[str, Any], *, private: bool) -> None:
    """Write ``data`` to ``config_path`` atomically (mode 0600 when ``private``)."""
    config_path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(data, indent=2) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{config_path.stem}.", suffix=".tmp", dir=config_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        if os.name != "nt":
            try:
                # mkstemp makes the file 0600; a file meant to be committed gets the usual mode.
                os.chmod(tmp_path, 0o600 if private else 0o666 & ~_umask())
            except OSError:
                pass
        os.replace(tmp_path, config_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _merge_mcp_config(
    config_path: Path,
    name: str,
    entry: dict[str, Any],
    *,
    prog: str = "exuvia setup antigravity",
    private: bool | None = None,
) -> bool:
    """Merge ``mcpServers[name] = entry`` into ``config_path`` without dropping
    unrelated keys or servers. Returns True if an existing entry was replaced.
    The file is written 0600 when ``private`` (by default: when the entry
    carries an Authorization header)."""
    data = _read_json_object(config_path, prog)
    servers = data.get("mcpServers")
    if servers is None:
        servers = {}
        data["mcpServers"] = servers
    elif not isinstance(servers, dict):
        raise SystemExit(f"{prog}: mcpServers in {config_path} must be a JSON object")

    existed = name in servers
    servers[name] = entry
    if private is None:
        private = bool(isinstance(entry.get("headers"), dict) and "Authorization" in entry["headers"])
    _write_json(config_path, data, private=private)
    return existed


def _warn_if_gitignored(repo: Path, skill_path: Path, warning: str | None = None) -> bool:
    """Print a warning to stderr when ``skill_path`` is ignored by git in ``repo``."""
    try:
        r = subprocess.run(
            ["git", "check-ignore", "-q", str(skill_path)],
            cwd=repo,
            capture_output=True,
            timeout=5,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if r.returncode == 0:
        print(
            warning
            or "warning: .agents/skills/exuvia/SKILL.md is ignored by git (.gitignore). "
            "Antigravity Remote Agents only auto-load committed skills; unignore .agents/skills/ before committing.",
            file=sys.stderr,
        )
        return True
    return False


def _check_connection(
    base_url: str,
    allow_http: bool,
    *,
    bearer: str | None = None,
    token_file: str | None = None,
    prog: str = "exuvia setup antigravity",
) -> str:
    """Verify reachability and auth against ``base_url``. Returns a concise
    status line on success or raises ``SystemExit`` with actionable diagnostics."""
    from . import remote

    tok = bearer
    if tok is None and token_file:
        try:
            tok = Path(token_file).expanduser().read_text(encoding="utf-8").strip() or None
        except OSError as e:
            raise SystemExit(
                f"{prog}: --check cannot read token file {token_file}: {e.strerror or e}"
            ) from None
    elif tok is None and token_file is None:
        try:
            tok = remote.token()
        except ValueError as e:
            raise SystemExit(f"{prog}: {e}") from None

    try:
        with remote.connect(base_url, allow_http, origin="setup", token=tok, timeout=15.0) as http:
            health = http.get("/healthz")
            is_hub = False
            if health.status_code == 200:
                try:
                    is_hub = health.json().get("mode") == "hub"
                except ValueError:
                    is_hub = False
            endpoint = "/api/projects" if is_hub else "/api/guide"
            r = http.get(endpoint)
    except ValueError as e:
        raise SystemExit(f"{prog}: {e}") from None
    except remote.Unreachable as e:
        raise SystemExit(f"{prog}: {e}") from None

    if r.status_code == 401:
        raise SystemExit(f"{prog}: {remote.auth_error(base_url, r)}")
    if r.status_code != 200:
        raise SystemExit(f"{prog}: GET {base_url}{endpoint} answered HTTP {r.status_code}")
    if is_hub:
        try:
            n = len(r.json().get("projects", []))
        except ValueError:
            return f"Verified connection to {base_url} (hub)."
        return f"Verified connection to {base_url} (hub, {n} project{'s' * (n != 1)})."
    return f"Verified connection to {base_url}."


def render_antigravity_skill(base_url: str) -> str:
    """Render ``.agents/skills/exuvia/SKILL.md`` for Antigravity Remote Agents."""
    parts = urlsplit(base_url)
    host = parts.netloc
    origin = f"{parts.scheme}://{parts.netloc}"
    m = _PROJECT_PATH.match(parts.path.rstrip("/"))
    project_id = m.group(1) if m else None
    scope_desc = f"exuvia project `{project_id}` at `{base_url}`" if project_id else f"exuvia hub at `{base_url}`"

    if project_id:
        commands = f"""```bash
# List available tools
uvx exuvia@latest tool --url {base_url}

# Read the project guide first (how to write nodes, helpers, views, and parameters)
uvx exuvia@latest tool --url {base_url} guide

# Inspect a tool's description and input schema
uvx exuvia@latest tool --url {base_url} run_node --schema

# Run a node
uvx exuvia@latest tool --url {base_url} run_node -a name=<node>

# Write a node via JSON on stdin
echo '{{"name": "hello", "kind": "sql", "source": "select 1"}}' | uvx exuvia@latest tool --url {base_url} write_node -
```"""
    else:
        commands = f"""```bash
# List available tools
uvx exuvia@latest tool --url {base_url}

# Read the hub guide first
uvx exuvia@latest tool --url {base_url} guide

# List projects on the hub
uvx exuvia@latest tool --url {base_url} list_projects

# Read a specific project's guide
uvx exuvia@latest tool --url {base_url} guide -a project=<project_id>

# Inspect a tool's description and input schema
uvx exuvia@latest tool --url {base_url} run_node --schema

# Run a node in a project
uvx exuvia@latest tool --url {base_url} run_node -a project=<project_id> -a name=<node>

# Write a node via JSON on stdin
echo '{{"project": "<project_id>", "name": "hello", "kind": "sql", "source": "select 1"}}' | uvx exuvia@latest tool --url {base_url} write_node -
```"""

    return f"""---
name: exuvia
description: Work with the {scope_desc} using `uvx exuvia@latest tool`, including Antigravity Remote Agents Network secret authentication and 401 troubleshooting.
---

# exuvia ({host})

Use this skill whenever working with the {scope_desc}.

Antigravity Remote Agents ignore repo-scoped `.agents/mcp_config.json` servers, so call exuvia's tools over HTTPS via the `exuvia tool` CLI instead.

## Commands

{commands}

## Authentication (Antigravity Network Secret)

`uvx exuvia@latest tool` automatically reads `EXUVIA_API_TOKEN` from the environment and sends it as `Authorization: Bearer <token>`. Never print, echo, or commit the token value.

### If a command returns HTTP 401

If a call fails with **HTTP 401** (for example, `Authorization: Bearer token was rejected` or a proxy placeholder warning):

1. Open **Antigravity Project Settings → Environment** and configure a **Network secret** with these exact settings:
   - **Env var:** `EXUVIA_API_TOKEN`
   - **Allowed host:** `{host}`
   - **Auth:** `Bearer`
   - **Value:** your agent token (`exv_...`) from `{origin}` → Account menu → **Connect an agent** (or the hub's shared API token).
2. Double-check that **Allowed host** is set to `{host}` exactly. If it points to an old or different hostname, the proxy does not swap the placeholder and exuvia receives an unswapped placeholder string in `Authorization: Bearer`, returning 401.
3. Re-run `uvx exuvia@latest tool --url {base_url} {"guide" if project_id else "list_projects"}` to verify.
"""


def cmd_skill(agent: str, args: argparse.Namespace) -> None:
    """``--cli``: write the skill for ``agent`` (setup_skill.py)."""
    from . import setup_skill

    prog = f"exuvia setup {agent}"
    given = [f"--{k.replace('_', '-')}" for k in ("cloud", "token", "token_stdin", "token_prompt", "token_file", "no_auth", "config", "helper")
             if getattr(args, k, None)]
    if given:
        raise SystemExit(f"{prog}: --cli writes a skill and sets up no MCP server, so {', '.join(given)} does not go with it")
    base_url = None
    if args.url or os.environ.get("EXUVIA_URL"):
        base_url, _ = _normalize_url(args.url, args.allow_http, prog)
    repo = Path(args.dir).resolve()
    if not repo.is_dir():
        raise SystemExit(f"{prog}: {repo} is not a directory")
    if base_url is None and not (repo / "nodes").is_dir():
        raise SystemExit(f"{prog}: {repo} is not an exuvia project (no nodes/): give --dir <project folder>, or --url")
    path, existed = setup_skill.write(repo, agent, base_url)
    print(f"{'Updated' if existed else 'Created'} {path}")
    _warn_if_gitignored(repo, path, f"warning: {path.relative_to(repo)} is ignored by git (.gitignore), so only this copy has it.")
    if base_url:
        print("The commands read the agent token from EXUVIA_API_TOKEN (or EXUVIA_API_TOKEN_FILE); it is not in the skill.")
    print("Start a new session, so the agent finds the skill.")
    if args.check:
        if base_url is None:
            raise SystemExit(f"{prog}: --check checks the connection to --url")
        print(_check_connection(base_url, args.allow_http, prog=prog))


def cmd_antigravity(args: argparse.Namespace) -> None:
    if args.cli:
        return cmd_skill("antigravity", args)
    base_url, mcp_url = _normalize_url(args.url, args.allow_http)

    if args.cloud:
        if args.token or args.token_stdin or args.token_prompt or args.token_file or args.config:
            raise SystemExit(
                "exuvia setup antigravity: --cloud / --workspace writes a repo skill file and never embeds "
                "tokens or modifies local mcp_config.json. Configure EXUVIA_API_TOKEN as a Network secret "
                "in Antigravity Project Settings instead."
            )
        repo = Path(args.dir).resolve()
        skill_path = repo / ".agents" / "skills" / "exuvia" / "SKILL.md"
        existed = skill_path.exists()
        skill_path.parent.mkdir(parents=True, exist_ok=True)
        skill_path.write_text(render_antigravity_skill(base_url), encoding="utf-8")

        parts = urlsplit(base_url)
        host = parts.netloc
        origin = f"{parts.scheme}://{parts.netloc}"
        verb = "Updated" if existed else "Created"
        print(f"{verb} {skill_path}")
        _warn_if_gitignored(repo, skill_path)
        print()
        print("Configure this Network secret in Antigravity Project Settings -> Environment:")
        print("  Env var:      EXUVIA_API_TOKEN")
        print(f"  Allowed host: {host}")
        print("  Auth:         Bearer")
        print(f"  Value:        <agent token (exv_...) from {origin} -> Connect an agent>")
        print()
        print("Commit .agents/skills/exuvia/SKILL.md so Antigravity Remote Agents auto-load it.")
        if args.check:
            print(_check_connection(base_url, args.allow_http))
        return

    entry, mode_desc, bearer, token_file = _local_entry(
        base_url,
        mcp_url,
        token=args.token,
        token_stdin=args.token_stdin,
        token_prompt=args.token_prompt,
        token_file=args.token_file,
    )
    config_path = Path(args.config).expanduser() if args.config else Path.home() / ".gemini" / "config" / "mcp_config.json"
    existed = _merge_mcp_config(config_path, args.name, entry)
    verb = "Updated" if existed else "Added"
    print(f"{verb} MCP server {args.name!r} in {config_path} ({mode_desc}).")
    print("Restart or reload Antigravity so it picks up the updated MCP server configuration.")
    if args.check:
        print(_check_connection(base_url, args.allow_http, bearer=bearer, token_file=token_file))


_CLAUDE = "exuvia setup claude"
_ENV_VAR = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def claude_cloud_entry(mcp_url: str, env_var: str = "EXUVIA_API_TOKEN") -> dict[str, Any]:
    """The ``.mcp.json`` server entry for Claude Code cloud sessions: the
    token comes from ``env_var`` when the session starts, and an unset
    variable expands to nothing rather than failing the whole file."""
    return {
        "type": "http",
        "url": mcp_url,
        "headers": {"Authorization": f"Bearer ${{{env_var}:-}}"},
    }


def _approve_in_claude_settings(settings_path: Path, name: str) -> bool | None:
    """Add ``name`` to ``enabledMcpjsonServers`` in ``.claude/settings.json``
    so a cloud session uses the server without asking. Only when the file
    is already there. Returns None when there is no file, False when the
    server was already listed, True when it was added."""
    if not settings_path.is_file():
        return None
    data = _read_json_object(settings_path, _CLAUDE)
    enabled = data.get("enabledMcpjsonServers")
    if enabled is None:
        enabled = []
        data["enabledMcpjsonServers"] = enabled
    elif not isinstance(enabled, list):
        raise SystemExit(f"{_CLAUDE}: enabledMcpjsonServers in {settings_path} must be a JSON array")
    if name in enabled:
        return False
    enabled.append(name)
    _write_json(settings_path, data, private=False)
    return True


def cmd_claude(args: argparse.Namespace) -> None:
    if args.cli:
        return cmd_skill("claude", args)
    if not args.cloud:
        raise SystemExit(
            f"{_CLAUDE}: give --cloud to write .mcp.json for Claude Code cloud sessions (claude.ai/code), or --cli "
            "for a skill that uses the command line instead of MCP. "
            "For Claude Code on this computer, run the claude mcp add command from the hub's Connect page "
            "(account menu -> Connect an agent)."
        )
    if not _ENV_VAR.match(args.env_var or ""):
        raise SystemExit(f"{_CLAUDE}: --env-var must be an environment variable name, such as EXUVIA_API_TOKEN")
    base_url, mcp_url = _normalize_url(args.url, args.allow_http, _CLAUDE)
    repo = Path(args.dir).resolve()
    if not repo.is_dir():
        raise SystemExit(f"{_CLAUDE}: {repo} is not a directory")

    mcp_json = repo / ".mcp.json"
    existed = _merge_mcp_config(
        mcp_json, args.name, claude_cloud_entry(mcp_url, args.env_var), prog=_CLAUDE, private=False
    )
    print(f"{'Updated' if existed else 'Added'} MCP server {args.name!r} in {mcp_json}")
    _warn_if_gitignored(
        repo,
        mcp_json,
        "warning: .mcp.json is ignored by git (.gitignore). Claude Code cloud sessions only see "
        "committed files; unignore .mcp.json before committing.",
    )
    settings = repo / ".claude" / "settings.json"
    approved = _approve_in_claude_settings(settings, args.name)
    if approved:
        print(f"Approved {args.name!r} in {settings} (enabledMcpjsonServers), so sessions use it without asking.")

    origin = "{0.scheme}://{0.netloc}".format(urlsplit(base_url))
    print()
    print("Next steps:")
    print(f"  1. Make an agent token for cloud sessions: {origin} -> account menu -> Connect an agent.")
    print("     Name it e.g. \"Claude Code cloud\", so it can be revoked on its own.")
    print("  2. In claude.ai/code, open the environment menu, choose Edit, and add the environment variable")
    print(f"     {args.env_var}=<that exv_... token>. Anyone who uses the environment can read it.")
    files = ".mcp.json" + (" and .claude/settings.json" if approved else "")
    print(f"  3. Commit and push {files}.")
    print("  4. Start a new session: Claude Code reads MCP servers when a session starts.")
    if approved is None:
        print()
        print("Claude Code may ask before it uses a server from .mcp.json. To approve it ahead of time, add")
        print(f'  "enabledMcpjsonServers": ["{args.name}"]  to .claude/settings.json and commit it.')
    if args.check:
        token = os.environ.get(args.env_var, "").strip() or None
        print(_check_connection(base_url, args.allow_http, bearer=token, prog=_CLAUDE))


# ---------------------------------------------------------------------------
# Codex (~/.codex/config.toml + http_headers_helper + OS credential store)
# ---------------------------------------------------------------------------

_CODEX = "exuvia setup codex"
_MCP_HEADERS = "exuvia mcp-headers"
_BARE_TOML_KEY = re.compile(r"^[A-Za-z0-9_-]+$")
_TABLE_HEADER_RE = re.compile(r"^\s*\[(?!\[)([^\[\]]+)\]\s*(?:#.*)?$")
_ARRAY_TABLE_RE = re.compile(r"^\s*\[\[")
_CODEX_REPLACED_KEYS = frozenset(
    {"url", "http_headers_helper", "bearer_token_env_var", "bearer_token", "command", "args", "env"}
)


def _codex_config_path(explicit: str | None) -> Path:
    if explicit:
        return Path(explicit).expanduser()
    codex_home = (os.environ.get("CODEX_HOME") or "").strip()
    if codex_home:
        return Path(codex_home).expanduser() / "config.toml"
    return Path.home() / ".codex" / "config.toml"


def _toml_key(k: str) -> str:
    return k if _BARE_TOML_KEY.match(k) else json.dumps(k)


def _toml_value(v: Any) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, str):
        return json.dumps(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_value(item) for item in v) + "]"
    if isinstance(v, dict):
        items = ", ".join(f"{_toml_key(str(k))} = {_toml_value(val)}" for k, val in v.items())
        return "{ " + items + " }" if items else "{}"
    raise ValueError(f"unsupported TOML value type: {type(v).__name__}")


def _table_path(line: str) -> tuple[str, ...] | None:
    """Parse a ``[a.b."c"]`` TOML table header into its exact key path, or None."""
    m = _TABLE_HEADER_RE.match(line)
    if not m:
        return None
    try:
        parsed = tomllib.loads(f"[{m.group(1)}]\n")
    except tomllib.TOMLDecodeError:
        return None
    path: list[str] = []
    cur: Any = parsed
    while isinstance(cur, dict) and len(cur) == 1:
        k, cur = next(iter(cur.items()))
        path.append(k)
    return tuple(path) if path else None


def _assignment_key_path(line: str) -> tuple[str, ...] | None:
    """Extract the LHS key path of a TOML key = value line (ignoring comments/blanks)."""
    stripped = line.strip()
    if not stripped or stripped.startswith("#") or stripped.startswith("["):
        return None
    # Split LHS from RHS at the first '=' outside quotes.
    in_quote: str | None = None
    escaped = False
    eq_idx = -1
    for i, ch in enumerate(stripped):
        if escaped:
            escaped = False
            continue
        if in_quote == '"' and ch == "\\":
            escaped = True
            continue
        if in_quote:
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "#":
            return None
        elif ch == "=":
            eq_idx = i
            break
    if eq_idx <= 0:
        return None
    lhs = stripped[:eq_idx].strip()
    try:
        parsed = tomllib.loads(f"{lhs} = 0\n")
    except tomllib.TOMLDecodeError:
        return None
    path: list[str] = []
    cur: Any = parsed
    while isinstance(cur, dict) and len(cur) == 1:
        k, cur = next(iter(cur.items()))
        path.append(k)
    return tuple(path) if path else None


def _bracket_delta(line: str) -> int:
    """Net change in ``[``/``{`` depth on ``line``, ignoring strings and ``#`` comments."""
    depth = 0
    in_quote: str | None = None
    escaped = False
    for ch in line:
        if escaped:
            escaped = False
            continue
        if in_quote == '"' and ch == "\\":
            escaped = True
            continue
        if in_quote:
            if ch == in_quote:
                in_quote = None
            continue
        if ch in ('"', "'"):
            in_quote = ch
        elif ch == "#":
            break
        elif ch in ("[", "{"):
            depth += 1
        elif ch in ("]", "}"):
            depth -= 1
    return depth


def _consume_assignment(lines: list[str], start: int) -> int:
    """Return index of the next line after a (possibly multi-line) TOML assignment."""
    depth = _bracket_delta(lines[start])
    idx = start + 1
    while depth > 0 and idx < len(lines):
        depth += _bracket_delta(lines[idx])
        idx += 1
    return idx


def _write_text_atomic(path: Path, content: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    existing_mode = None
    if os.name != "nt" and path.exists():
        try:
            existing_mode = path.stat().st_mode & 0o777
        except OSError:
            existing_mode = None
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        if os.name != "nt":
            try:
                mode = existing_mode if existing_mode is not None else (0o666 & ~_umask())
                os.chmod(tmp_path, mode)
            except OSError:
                pass
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _merge_codex_config(
    config_path: Path,
    name: str,
    mcp_url: str,
    helper_cmd: str | None,
) -> tuple[bool, bool]:
    """Update ``[mcp_servers.<name>]`` in Codex's ``config.toml`` while preserving
    comments, unrelated sections, and non-auth server settings.

    Removes ``bearer_token_env_var``, ``bearer_token``, static ``Authorization``
    headers, and legacy stdio relay fields (``command``/``args``/``env``) so
    ``http_headers_helper`` takes effect without being shadowed.

    Returns ``(existed, migrated_from_env)``.
    """
    raw = config_path.read_text(encoding="utf-8") if config_path.exists() else ""
    if raw.strip():
        try:
            data = tomllib.loads(raw)
        except tomllib.TOMLDecodeError as e:
            raise SystemExit(f"{_CODEX}: {config_path} is not valid TOML ({e})") from None
    else:
        data = {}

    servers = data.get("mcp_servers")
    if servers is not None and not isinstance(servers, dict):
        raise SystemExit(f"{_CODEX}: mcp_servers in {config_path} must be a TOML table")
    existing_entry = servers.get(name) if isinstance(servers, dict) else None
    existed = existing_entry is not None
    if existed and not isinstance(existing_entry, dict):
        raise SystemExit(f"{_CODEX}: mcp_servers.{name} in {config_path} must be a TOML table")

    migrated_from_env = bool(
        isinstance(existing_entry, dict)
        and ("bearer_token_env_var" in existing_entry or "bearer_token" in existing_entry)
    )

    # Split existing file into sections: list of (header_path, header_line_or_None, body_lines).
    # Array-of-tables headers (`[[...]]`) get path=() so we never touch them.
    raw_lines = raw.splitlines()
    sections: list[tuple[tuple[str, ...] | None, str | None, list[str]]] = []
    cur_path: tuple[str, ...] | None = ()
    cur_header: str | None = None
    cur_body: list[str] = []
    for line in raw_lines:
        if _ARRAY_TABLE_RE.match(line):
            sections.append((cur_path, cur_header, cur_body))
            cur_path, cur_header, cur_body = None, line, []
        else:
            tp = _table_path(line)
            if tp is not None:
                sections.append((cur_path, cur_header, cur_body))
                cur_path, cur_header, cur_body = tp, line, []
            else:
                cur_body.append(line)
    sections.append((cur_path, cur_header, cur_body))

    desired_lines = [f"url = {_toml_value(mcp_url)}"]
    if helper_cmd is not None:
        desired_lines.append(f"http_headers_helper = {_toml_value(helper_cmd)}")

    preserved_extra: dict[str, Any] = {}
    has_direct_section = any(p == ("mcp_servers", name) for p, _, _ in sections)

    def _clean_headers_dict(d: Any) -> dict[str, Any]:
        if not isinstance(d, dict):
            return {}
        return {k: v for k, v in d.items() if str(k).lower() != "authorization"}

    rebuilt: list[tuple[tuple[str, ...] | None, str | None, list[str]]] = []
    for path, header, body in sections:
        # Drop [mcp_servers.<name>.env] when switching from stdio relay to HTTP.
        if path == ("mcp_servers", name, "env"):
            continue

        # Strip Authorization from [mcp_servers.<name>.http_headers] / env_http_headers subtables.
        if path in (("mcp_servers", name, "http_headers"), ("mcp_servers", name, "env_http_headers")):
            if helper_cmd is None:
                rebuilt.append((path, header, body))
                continue
            new_body: list[str] = []
            i = 0
            has_entries = False
            while i < len(body):
                kp = _assignment_key_path(body[i])
                if kp is not None:
                    nxt = _consume_assignment(body, i)
                    if kp[0].lower() != "authorization":
                        new_body.extend(body[i:nxt])
                        has_entries = True
                    i = nxt
                else:
                    new_body.append(body[i])
                    i += 1
            if has_entries:
                rebuilt.append((path, header, new_body))
            continue

        # Direct [mcp_servers.<name>] section: replace url + http_headers_helper and strip auth/stdio keys.
        if path == ("mcp_servers", name):
            new_body = list(desired_lines)
            i = 0
            while i < len(body):
                kp = _assignment_key_path(body[i])
                if kp is not None:
                    nxt = _consume_assignment(body, i)
                    top_key = kp[0]
                    if top_key in _CODEX_REPLACED_KEYS:
                        i = nxt
                        continue
                    if helper_cmd is not None and top_key in ("http_headers", "env_http_headers"):
                        if len(kp) >= 2 and kp[1].lower() == "authorization":
                            i = nxt
                            continue
                        if len(kp) == 1:
                            chunk = "\n".join(body[i:nxt]) + "\n"
                            try:
                                parsed_chunk = tomllib.loads(chunk)
                                cleaned = _clean_headers_dict(parsed_chunk.get(top_key))
                                if cleaned:
                                    new_body.append(f"{top_key} = {_toml_value(cleaned)}")
                            except tomllib.TOMLDecodeError:
                                new_body.extend(body[i:nxt])
                            i = nxt
                            continue
                    new_body.extend(body[i:nxt])
                    i = nxt
                else:
                    new_body.append(body[i])
                    i += 1
            rebuilt.append((path, header, new_body))
            continue

        # [mcp_servers] table: remove inline `exuvia = { ... }` or dotted `exuvia.key = ...` entries.
        if path == ("mcp_servers",):
            new_body = []
            i = 0
            while i < len(body):
                kp = _assignment_key_path(body[i])
                if kp is not None and kp[0] == name:
                    nxt = _consume_assignment(body, i)
                    if isinstance(existing_entry, dict) and not has_direct_section:
                        for k, v in existing_entry.items():
                            if k in _CODEX_REPLACED_KEYS:
                                continue
                            if helper_cmd is not None and k in ("http_headers", "env_http_headers"):
                                cleaned = _clean_headers_dict(v)
                                if cleaned:
                                    preserved_extra[k] = cleaned
                            else:
                                preserved_extra[k] = v
                    i = nxt
                else:
                    new_body.append(body[i])
                    i += 1
            # Keep [mcp_servers] only if it still has content or comments.
            if any(ln.strip() for ln in new_body):
                rebuilt.append((path, header, new_body))
            continue

        # Root section: strip dotted `mcp_servers.<name>.* = ...` if present.
        if path == ():
            new_body = []
            i = 0
            while i < len(body):
                kp = _assignment_key_path(body[i])
                if kp is not None and len(kp) >= 2 and kp[0] == "mcp_servers" and kp[1] == name:
                    nxt = _consume_assignment(body, i)
                    if isinstance(existing_entry, dict) and not has_direct_section:
                        for k, v in existing_entry.items():
                            if k in _CODEX_REPLACED_KEYS:
                                continue
                            if helper_cmd is not None and k in ("http_headers", "env_http_headers"):
                                cleaned = _clean_headers_dict(v)
                                if cleaned:
                                    preserved_extra[k] = cleaned
                            else:
                                preserved_extra[k] = v
                    i = nxt
                else:
                    new_body.append(body[i])
                    i += 1
            rebuilt.append((path, header, new_body))
            continue

        rebuilt.append((path, header, body))

    if not has_direct_section:
        new_section_lines = list(desired_lines)
        for k, v in preserved_extra.items():
            new_section_lines.append(f"{_toml_key(k)} = {_toml_value(v)}")
        rebuilt.append((("mcp_servers", name), f"[mcp_servers.{_toml_key(name)}]", new_section_lines))

    # Render back to TOML text.
    out_parts: list[str] = []
    for _, header, body in rebuilt:
        if header is None:
            if body:
                out_parts.append("\n".join(body).rstrip())
        else:
            block = [header, *body]
            out_parts.append("\n".join(block).rstrip())
    new_text = "\n\n".join(part for part in out_parts if part) + "\n"

    # Validate before touching disk.
    try:
        verified = tomllib.loads(new_text)
    except tomllib.TOMLDecodeError as e:
        raise SystemExit(f"{_CODEX}: internal error producing valid TOML for {config_path} ({e})") from None

    entry = verified.get("mcp_servers", {}).get(name, {})
    if entry.get("url") != mcp_url or "bearer_token_env_var" in entry or "bearer_token" in entry:
        raise SystemExit(f"{_CODEX}: verification failed for [mcp_servers.{name}] in {config_path}")
    if helper_cmd is not None and entry.get("http_headers_helper") != helper_cmd:
        raise SystemExit(f"{_CODEX}: verification failed for http_headers_helper in {config_path}")

    _write_text_atomic(config_path, new_text)
    return existed, migrated_from_env


def _read_codex_token(
    base_url: str,
    *,
    token_stdin: bool,
    token_prompt: bool,
    no_auth: bool,
    stdin: Any = None,
) -> str | None:
    """Read the token for ``exuvia setup codex`` without accepting it on the command line."""
    from .nethttp import loopback

    if no_auth:
        return None
    stream = stdin or sys.stdin
    if token_stdin:
        tok = stream.read().strip()
        if not tok:
            raise SystemExit(f"{_CODEX}: --token-stdin read an empty token")
        return tok
    if token_prompt:
        if not is_terminal(stream):
            raise SystemExit(f"{_CODEX}: --token-prompt needs an interactive terminal (use --token-stdin instead)")
        tok = getpass.getpass("Agent token (exv_..., not shown): ").strip()
        if not tok:
            raise SystemExit(f"{_CODEX}: no token given")
        return tok
    if is_terminal(stream):
        is_local = loopback(urlsplit(base_url).hostname or "")
        prompt_text = (
            "Agent token (exv_..., not shown; press Enter to skip): "
            if is_local
            else "Agent token (exv_..., not shown): "
        )
        tok = getpass.getpass(prompt_text).strip()
        if tok:
            return tok
        if is_local:
            return None
        raise SystemExit(f"{_CODEX}: no token given (pass --no-auth if this hub requires no authentication)")
    raise SystemExit(
        f"{_CODEX}: stdin is not an interactive terminal; pass --token-stdin to pipe the token "
        "(keeping it out of command arguments), or --no-auth if the hub needs no authentication"
    )


def cmd_codex(args: argparse.Namespace) -> None:
    if args.cli:
        return cmd_skill("codex", args)
    from . import credstore

    base_url, mcp_url = _normalize_url(args.url, args.allow_http, _CODEX)
    origin = credstore.normalize_origin(base_url)
    token = _read_codex_token(
        base_url,
        token_stdin=args.token_stdin,
        token_prompt=args.token_prompt,
        no_auth=args.no_auth,
    )

    helper_cmd: str | None = None
    if token is not None:
        try:
            backend = credstore.set_token(origin, token)
        except (ValueError, credstore.CredentialStoreError) as e:
            raise SystemExit(f"{_CODEX}: {e}") from None
        helper_cmd = (args.helper or f"uvx exuvia@latest mcp-headers --url {origin}").strip()
        print(f"Saved token for {origin} in {credstore.backend_description(backend)}.")

    config_path = _codex_config_path(args.config)
    existed, migrated = _merge_codex_config(config_path, args.name, mcp_url, helper_cmd)
    verb = "Updated" if existed else "Added"
    if helper_cmd is not None:
        print(f"{verb} MCP server {args.name!r} in {config_path} using http_headers_helper.")
        if migrated:
            print("Removed legacy bearer_token_env_var so Codex uses http_headers_helper.")
        print("To rotate the token later, re-run this command: a running Codex refreshes headers after 401/403.")
    else:
        print(f"{verb} MCP server {args.name!r} in {config_path} (no auth headers).")

    if args.check:
        stored = credstore.get_token(origin) if helper_cmd is not None else None
        print(_check_connection(base_url, args.allow_http, bearer=stored, prog=_CODEX))


def cmd_mcp_headers(args: argparse.Namespace) -> None:
    from . import credstore

    raw_url = (args.url or os.environ.get("EXUVIA_URL") or "").strip()
    if not raw_url:
        raise SystemExit(f"{_MCP_HEADERS}: give the hub address with --url (or set EXUVIA_URL)")
    try:
        origin = credstore.normalize_origin(raw_url)
    except ValueError as e:
        raise SystemExit(f"{_MCP_HEADERS}: {e}") from None
    try:
        token = credstore.get_token(origin)
    except credstore.CredentialStoreError as e:
        raise SystemExit(f"{_MCP_HEADERS}: {e}") from None
    if not token:
        raise SystemExit(
            f"{_MCP_HEADERS}: no stored token for {origin}. Run: uvx exuvia@latest setup codex --url {origin}"
        )
    print(json.dumps({"Authorization": f"Bearer {token}"}))

