"""`exuvia setup antigravity` (local mcp_config.json merging and --cloud repo
skill scaffolding) and `exuvia setup claude --cloud` (.mcp.json for Claude Code cloud sessions)."""

import json
import os
import stat
import subprocess
import sys


def setup_cli(*args, env=None, stdin=None, cwd=None, home=None):
    full = {
        k: v
        for k, v in os.environ.items()
        if k not in ("EXUVIA_URL", "EXUVIA_API_TOKEN", "EXUVIA_API_TOKEN_FILE", "EXUVIA_SECRETS_KEY")
    }
    if home is not None:
        full["HOME"] = str(home)
        full["USERPROFILE"] = str(home)
    if env:
        full.update(env)
    kw = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
    return subprocess.run(
        [sys.executable, "-m", "exuvia.cli", "setup", "antigravity", *args],
        capture_output=True,
        text=True,
        env=full,
        cwd=cwd,
        timeout=60,
        **kw,
    )


def test_local_mode_merges_mcp_config_with_token_without_printing_secret(tmp_path):
    home = tmp_path / "home"
    cfg_path = home / ".gemini" / "config" / "mcp_config.json"
    cfg_path.parent.mkdir(parents=True)
    cfg_path.write_text(
        json.dumps({"otherSetting": True, "mcpServers": {"github": {"command": "gh-mcp"}}}),
        encoding="utf-8",
    )

    secret = "exv_super_secret_agent_token_987654321"
    r = setup_cli("--url", "https://exuvia.dunderquest.com", "--token", secret, home=home)
    assert r.returncode == 0, r.stderr
    assert secret not in r.stdout and secret not in r.stderr
    assert "Added MCP server 'exuvia'" in r.stdout

    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert data["otherSetting"] is True
    assert data["mcpServers"]["github"] == {"command": "gh-mcp"}
    assert data["mcpServers"]["exuvia"] == {
        "serverUrl": "https://exuvia.dunderquest.com/mcp",
        "headers": {"Authorization": f"Bearer {secret}"},
    }
    if os.name != "nt":
        assert stat.S_IMODE(cfg_path.stat().st_mode) == 0o600

    # Updating an existing entry with --token-stdin keeps other servers intact and never echoes secret.
    secret2 = "exv_rotated_secret_token_1122334455"
    r2 = setup_cli(
        "--url", "https://exuvia.dunderquest.com/mcp", "--token-stdin", stdin=f"{secret2}\n", home=home
    )
    assert r2.returncode == 0, r2.stderr
    assert secret2 not in r2.stdout and secret2 not in r2.stderr
    assert "Updated MCP server 'exuvia'" in r2.stdout
    data2 = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert data2["mcpServers"]["exuvia"] == {
        "serverUrl": "https://exuvia.dunderquest.com/mcp",
        "headers": {"Authorization": f"Bearer {secret2}"},
    }
    assert data2["mcpServers"]["github"] == {"command": "gh-mcp"}


def test_local_mode_relay_with_token_file_and_no_auth(tmp_path):
    home = tmp_path / "home"
    cfg_path = home / ".gemini" / "config" / "mcp_config.json"

    # --token-file configures the local stdio relay (even if the token file does not exist yet).
    r = setup_cli(
        "--url",
        "https://exuvia.example.com",
        "--token-file",
        "~/.config/exuvia/exuvia.example.com.token",
        home=home,
    )
    assert r.returncode == 0, r.stderr
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert data["mcpServers"]["exuvia"] == {
        "command": "uvx",
        "args": ["exuvia@latest", "mcp", "--url", "https://exuvia.example.com"],
        "env": {"EXUVIA_API_TOKEN_FILE": "~/.config/exuvia/exuvia.example.com.token"},
    }

    # EXUVIA_API_TOKEN_FILE in env also uses relay mode rather than inlining the secret.
    cfg2 = tmp_path / "custom_mcp.json"
    r_env = setup_cli(
        "--url",
        "https://exuvia.example.com",
        "--config",
        str(cfg2),
        env={"EXUVIA_API_TOKEN_FILE": "~/.config/exuvia/env.token"},
        home=home,
    )
    assert r_env.returncode == 0, r_env.stderr
    assert json.loads(cfg2.read_text(encoding="utf-8"))["mcpServers"]["exuvia"] == {
        "command": "uvx",
        "args": ["exuvia@latest", "mcp", "--url", "https://exuvia.example.com"],
        "env": {"EXUVIA_API_TOKEN_FILE": "~/.config/exuvia/env.token"},
    }

    # Local loopback without auth writes serverUrl without headers.
    r_local = setup_cli("--url", "http://127.0.0.1:7420", "--name", "local-exuvia", home=home)
    assert r_local.returncode == 0, r_local.stderr
    data = json.loads(cfg_path.read_text(encoding="utf-8"))
    assert data["mcpServers"]["local-exuvia"] == {"serverUrl": "http://127.0.0.1:7420/mcp"}


def test_cloud_and_workspace_mode_scaffolds_skill_and_prints_network_secret(tmp_path):
    repo = tmp_path / "myrepo"
    repo.mkdir()

    r = setup_cli("--cloud", "--url", "https://exuvia.dunderquest.com", cwd=repo)
    assert r.returncode == 0, r.stderr
    skill = repo / ".agents" / "skills" / "exuvia" / "SKILL.md"
    assert skill.is_file()
    content = skill.read_text(encoding="utf-8")
    assert "name: exuvia" in content
    assert "exuvia hub at `https://exuvia.dunderquest.com`" in content
    assert "uvx exuvia@latest tool --url https://exuvia.dunderquest.com list_projects" in content
    assert "uvx exuvia@latest tool --url https://exuvia.dunderquest.com guide" in content
    assert "EXUVIA_API_TOKEN" in content
    assert "**Allowed host:** `exuvia.dunderquest.com`" in content
    assert "**Auth:** `Bearer`" in content and "HTTP 401" in content

    # Output prints exact Network secret fields for Antigravity Project Settings.
    assert "Env var:      EXUVIA_API_TOKEN" in r.stdout
    assert "Allowed host: exuvia.dunderquest.com" in r.stdout
    assert "Auth:         Bearer" in r.stdout

    # --workspace alias works for a project-scoped URL too.
    r2 = setup_cli(
        "--workspace", "--url", "https://exuvia.dunderquest.com/p/research", "--dir", str(repo)
    )
    assert r2.returncode == 0, r2.stderr
    assert "Updated" in r2.stdout
    assert "Allowed host: exuvia.dunderquest.com" in r2.stdout
    content2 = skill.read_text(encoding="utf-8")
    assert "exuvia project `research` at `https://exuvia.dunderquest.com/p/research`" in content2
    assert "uvx exuvia@latest tool --url https://exuvia.dunderquest.com/p/research guide" in content2


def test_cloud_mode_warns_when_agents_dir_is_gitignored(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".gitignore").write_text(".agents/\n", encoding="utf-8")

    r = setup_cli("--cloud", "--url", "https://exuvia.example.com", cwd=repo)
    assert r.returncode == 0, r.stderr
    assert "ignored by git" in r.stderr


def test_check_flag_verifies_live_hub_and_surfaces_401_diagnostic(tmp_path, monkeypatch):
    import socket
    import threading
    import time

    import uvicorn

    from exuvia.server import create_hub_app

    for var in ("EXUVIA_AUTH", "EXUVIA_DB", "EXUVIA_PUBLIC_URL"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("EXUVIA_API_TOKEN", "live-hub-secret")

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    server = uvicorn.Server(
        uvicorn.Config(create_hub_app(tmp_path / "hub"), host="127.0.0.1", port=port, log_level="warning")
    )
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 30
    while not server.started:
        assert time.monotonic() < deadline, "server did not start"
        time.sleep(0.05)

    url = f"http://127.0.0.1:{port}"
    home = tmp_path / "home"
    try:
        # Valid token succeeds with --check.
        ok = setup_cli("--url", url, "--token", "live-hub-secret", "--check", home=home)
        assert ok.returncode == 0, ok.stderr
        assert "Verified connection to" in ok.stdout and "hub" in ok.stdout
        assert "live-hub-secret" not in ok.stdout

        # Token file also works with --check.
        tok_file = tmp_path / "hub.token"
        tok_file.write_text("live-hub-secret\n", encoding="utf-8")
        ok_file = setup_cli("--url", url, "--token-file", str(tok_file), "--check", home=home)
        assert ok_file.returncode == 0, ok_file.stderr
        assert "Verified connection to" in ok_file.stdout

        # Wrong placeholder token fails --check and surfaces the rejected Bearer 401 diagnostic.
        bad = setup_cli("--url", url, "--token", "WRONG_PLACEHOLDER_TOKEN", "--check", home=home)
        assert bad.returncode != 0
        assert "Authorization: Bearer token was rejected" in bad.stderr
        assert "Allowed host" in bad.stderr
        assert "WRONG_PLACEHOLDER_TOKEN" not in bad.stderr
    finally:
        server.should_exit = True
        thread.join(timeout=10)


def test_interactive_token_prompt_in_tty(monkeypatch):
    import io

    from exuvia import setupcli

    class FakeTTY(io.StringIO):
        def isatty(self) -> bool:
            return True

    # Explicit --token-prompt uses getpass without echo.
    monkeypatch.setattr(setupcli.getpass, "getpass", lambda _prompt: "exv_prompted_secret_123456")
    entry, desc, bearer, tok_file = setupcli._local_entry(
        "https://exuvia.example.com",
        "https://exuvia.example.com/mcp",
        token=None,
        token_stdin=False,
        token_prompt=True,
        token_file=None,
        stdin=FakeTTY(),
    )
    assert entry == {
        "serverUrl": "https://exuvia.example.com/mcp",
        "headers": {"Authorization": "Bearer exv_prompted_secret_123456"},
    }
    assert bearer == "exv_prompted_secret_123456" and tok_file is None
    assert "exv_prompted_secret_123456" not in desc

    # Automatic prompt on non-loopback TTY when no token flags/env are set; Enter skips auth.
    monkeypatch.delenv("EXUVIA_API_TOKEN", raising=False)
    monkeypatch.delenv("EXUVIA_API_TOKEN_FILE", raising=False)
    monkeypatch.setattr(setupcli.getpass, "getpass", lambda _prompt: "")
    entry2, _, bearer2, _ = setupcli._local_entry(
        "https://exuvia.example.com",
        "https://exuvia.example.com/mcp",
        token=None,
        token_stdin=False,
        token_prompt=False,
        token_file=None,
        stdin=FakeTTY(),
    )
    assert entry2 == {"serverUrl": "https://exuvia.example.com/mcp"} and bearer2 is None


def test_setup_antigravity_validation_errors(tmp_path):
    # Missing URL.
    r = setup_cli(home=tmp_path)
    assert r.returncode != 0 and "--url" in r.stderr

    # Plain HTTP to non-loopback refused unless --allow-http.
    r = setup_cli("--url", "http://exuvia.example.com", home=tmp_path)
    assert r.returncode != 0 and "plain http" in r.stderr

    # --cloud refuses --token so secrets never leak into committed skill files.
    r = setup_cli("--cloud", "--url", "https://exuvia.example.com", "--token", "exv_nope", cwd=tmp_path)
    assert r.returncode != 0 and "never embeds tokens" in r.stderr

    # --token-prompt refused without an interactive terminal.
    r = setup_cli("--url", "https://exuvia.example.com", "--token-prompt", home=tmp_path)
    assert r.returncode != 0 and "interactive terminal" in r.stderr

    # Corrupt mcp_config.json is reported rather than overwritten.
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid json", encoding="utf-8")
    r = setup_cli("--url", "https://exuvia.example.com", "--config", str(bad), home=tmp_path)
    assert r.returncode != 0 and "not valid JSON" in r.stderr
    assert bad.read_text(encoding="utf-8") == "{not valid json"


def claude_cli(*args, env=None, cwd=None, umask=-1):
    full = {k: v for k, v in os.environ.items() if k not in ("EXUVIA_URL", "EXUVIA_API_TOKEN", "EXUVIA_API_TOKEN_FILE")}
    full.update(env or {})
    kw = {"umask": umask} if os.name != "nt" and umask >= 0 else {}
    return subprocess.run(
        [sys.executable, "-m", "exuvia.cli", "setup", "claude", *args],
        capture_output=True, text=True, env=full, cwd=cwd, stdin=subprocess.DEVNULL, timeout=60, **kw,
    )


def _current_umask() -> int:
    mask = os.umask(0)
    os.umask(mask)
    return mask


def test_setup_claude_cloud_writes_mcp_json_with_env_token(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    (repo / ".mcp.json").write_text(json.dumps({"mcpServers": {"github": {"command": "gh-mcp"}}}), encoding="utf-8")

    # A token in the environment is never written into the committed file.
    secret = "exv_cloud_secret_should_not_appear_42"
    r = claude_cli("--cloud", "--url", "https://exuvia.dunderquest.com/p/ops", cwd=repo,
                   env={"EXUVIA_API_TOKEN": secret})
    assert r.returncode == 0, r.stderr
    raw = (repo / ".mcp.json").read_text(encoding="utf-8")
    assert secret not in raw and secret not in r.stdout + r.stderr
    data = json.loads(raw)
    assert data["mcpServers"]["github"] == {"command": "gh-mcp"}
    assert data["mcpServers"]["exuvia"] == {
        "type": "http",
        "url": "https://exuvia.dunderquest.com/p/ops/mcp",
        "headers": {"Authorization": "Bearer ${EXUVIA_API_TOKEN:-}"},
    }
    if os.name != "nt":
        assert stat.S_IMODE((repo / ".mcp.json").stat().st_mode) == (0o666 & ~_current_umask())
        # Under a normal umask (0022), .mcp.json is not restricted to 0600 like secret configs (#618).
        r_mode = claude_cli("--cloud", "--url", "https://exuvia.dunderquest.com/p/ops", cwd=repo, umask=0o022)
        assert r_mode.returncode == 0, r_mode.stderr
        assert stat.S_IMODE((repo / ".mcp.json").stat().st_mode) & 0o044
    assert "Added MCP server 'exuvia'" in r.stdout
    assert "choose Edit" in r.stdout and "EXUVIA_API_TOKEN=<that exv_... token>" in r.stdout
    assert "Start a new session" in r.stdout and "Claude Code cloud" in r.stdout
    # No .claude/settings.json: none is made, and the approval is explained instead.
    assert not (repo / ".claude").exists()
    assert '"enabledMcpjsonServers": ["exuvia"]' in r.stdout

    # With .claude/settings.json the server is approved there, once, keeping other settings.
    (repo / ".claude").mkdir()
    settings = repo / ".claude" / "settings.json"
    settings.write_text(json.dumps({"permissions": {"allow": ["Bash"]}, "enabledMcpjsonServers": ["other"]}),
                        encoding="utf-8")
    for _ in range(2):
        r2 = claude_cli("--cloud", "--url", "https://exuvia.dunderquest.com/mcp", "--env-var", "HUB_TOKEN",
                        "--dir", str(repo))
        assert r2.returncode == 0, r2.stderr
    assert "Updated MCP server 'exuvia'" in r2.stdout
    assert json.loads(settings.read_text(encoding="utf-8")) == {
        "permissions": {"allow": ["Bash"]}, "enabledMcpjsonServers": ["other", "exuvia"]}
    assert json.loads((repo / ".mcp.json").read_text(encoding="utf-8"))["mcpServers"]["exuvia"] == {
        "type": "http",
        "url": "https://exuvia.dunderquest.com/mcp",
        "headers": {"Authorization": "Bearer ${HUB_TOKEN:-}"},
    }


def test_setup_claude_validation_and_gitignore(tmp_path):
    r = claude_cli("--url", "https://exuvia.example.com", cwd=tmp_path)
    assert r.returncode != 0 and "--cloud" in r.stderr and "claude mcp add" in r.stderr
    r = claude_cli("--cloud", cwd=tmp_path)
    assert r.returncode != 0 and "exuvia setup claude: give the hub or project address" in r.stderr
    r = claude_cli("--cloud", "--url", "https://exuvia.example.com", "--env-var", "not a name", cwd=tmp_path)
    assert r.returncode != 0 and "--env-var" in r.stderr
    (tmp_path / ".mcp.json").write_text("[1]", encoding="utf-8")
    r = claude_cli("--cloud", "--url", "https://exuvia.example.com", cwd=tmp_path)
    assert r.returncode != 0 and "must contain a JSON object" in r.stderr
    assert (tmp_path / ".mcp.json").read_text(encoding="utf-8") == "[1]"

    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".gitignore").write_text(".mcp.json\n", encoding="utf-8")
    r = claude_cli("--cloud", "--url", "https://exuvia.example.com", cwd=repo)
    assert r.returncode == 0, r.stderr
    assert ".mcp.json is ignored by git" in r.stderr


def test_the_null_device_is_not_a_terminal():
    """On Windows NUL is a character device, so isatty() is True for it: a
    prompt must not take it for a person at a keyboard (#541)."""
    from exuvia.terminal import is_terminal

    with open(os.devnull) as null:
        assert not is_terminal(null)
    r = subprocess.run(
        [sys.executable, "-c", "import sys; from exuvia.terminal import is_terminal; print(is_terminal(sys.stdin))"],
        capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=60,
    )
    assert r.stdout.strip() == "False", r.stderr
