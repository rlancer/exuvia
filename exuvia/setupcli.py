"""``exuvia setup``: configure coding agents for an exuvia hub or project.

    exuvia setup antigravity --url URL [--token TOKEN | --token-stdin | --token-prompt | --token-file PATH] [--check]
    exuvia setup antigravity --cloud --url URL [--dir DIR] [--check]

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
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

_PROJECT_PATH = re.compile(r"^/p/([^/]+)$")


def add_parser(sub: Any) -> None:
    p = sub.add_parser(
        "setup",
        help="configure coding agents (e.g. Antigravity local MCP or Remote Agents skill)",
    )
    setup = p.add_subparsers(dest="setup_target", required=True)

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


def _normalize_url(raw: str | None, allow_http: bool) -> tuple[str, str]:
    """Validate and normalize ``--url`` (or ``EXUVIA_URL``) into
    ``(base_url, mcp_url)``."""
    from .remote import check_url

    url = (raw or os.environ.get("EXUVIA_URL") or "").strip()
    if not url:
        raise SystemExit(
            "exuvia setup antigravity: give the hub or project address with --url (or set EXUVIA_URL)"
        )
    try:
        checked = check_url(url, allow_http)
    except ValueError as e:
        raise SystemExit(f"exuvia setup antigravity: {e}") from None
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
        if not stream.isatty():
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
    elif stream.isatty() and not loopback(urlsplit(base_url).hostname or ""):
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


def _merge_mcp_config(config_path: Path, name: str, entry: dict[str, Any]) -> bool:
    """Merge ``mcpServers[name] = entry`` into ``config_path`` without dropping
    unrelated keys or servers. Returns True if an existing entry was replaced."""
    if config_path.exists():
        raw = config_path.read_text(encoding="utf-8")
        if raw.strip():
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as e:
                raise SystemExit(
                    f"exuvia setup antigravity: {config_path} is not valid JSON ({e.msg} at line {e.lineno})"
                ) from None
            if not isinstance(data, dict):
                raise SystemExit(f"exuvia setup antigravity: {config_path} must contain a JSON object")
        else:
            data = {}
    else:
        data = {}

    servers = data.get("mcpServers")
    if servers is None:
        servers = {}
        data["mcpServers"] = servers
    elif not isinstance(servers, dict):
        raise SystemExit(f"exuvia setup antigravity: mcpServers in {config_path} must be a JSON object")

    existed = name in servers
    servers[name] = entry

    config_path.parent.mkdir(parents=True, exist_ok=True)
    content = json.dumps(data, indent=2) + "\n"
    has_secret = bool(isinstance(entry.get("headers"), dict) and "Authorization" in entry["headers"])

    fd, tmp_name = tempfile.mkstemp(prefix=".mcp_config.", suffix=".tmp", dir=config_path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
        if has_secret and os.name != "nt":
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        os.replace(tmp_path, config_path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return existed


def _warn_if_gitignored(repo: Path, skill_path: Path) -> bool:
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
            "warning: .agents/skills/exuvia/SKILL.md is ignored by git (.gitignore). "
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
                f"exuvia setup antigravity: --check cannot read token file {token_file}: {e.strerror or e}"
            ) from None
    elif tok is None and token_file is None:
        try:
            tok = remote.token()
        except ValueError as e:
            raise SystemExit(f"exuvia setup antigravity: {e}") from None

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
        raise SystemExit(f"exuvia setup antigravity: {e}") from None
    except remote.Unreachable as e:
        raise SystemExit(f"exuvia setup antigravity: {e}") from None

    if r.status_code == 401:
        raise SystemExit(f"exuvia setup antigravity: {remote.auth_error(base_url, r)}")
    if r.status_code != 200:
        raise SystemExit(f"exuvia setup antigravity: GET {base_url}{endpoint} answered HTTP {r.status_code}")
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


def cmd_antigravity(args: argparse.Namespace) -> None:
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
