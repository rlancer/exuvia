"""`exuvia setup antigravity`: local mcp_config.json merging and --cloud repo
skill scaffolding for Antigravity Remote Agents."""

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
    return subprocess.run(
        [sys.executable, "-m", "exuvia.cli", "setup", "antigravity", *args],
        capture_output=True,
        text=True,
        env=full,
        input=stdin,
        cwd=cwd,
        timeout=60,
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
    assert "https://exuvia.dunderquest.com" in content
    assert "uvx exuvia@latest tool --url https://exuvia.dunderquest.com list_projects" in content
    assert "uvx exuvia@latest tool --url https://exuvia.dunderquest.com guide" in content
    assert "EXUVIA_API_TOKEN" in content
    assert "exuvia.dunderquest.com" in content
    assert "Allowed host" in content and "Bearer" in content and "401" in content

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
    assert "https://exuvia.dunderquest.com/p/research" in content2
    assert "project `research`" in content2
    assert "uvx exuvia@latest tool --url https://exuvia.dunderquest.com/p/research guide" in content2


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

    # Corrupt mcp_config.json is reported rather than overwritten.
    bad = tmp_path / "bad.json"
    bad.write_text("{not valid json", encoding="utf-8")
    r = setup_cli("--url", "https://exuvia.example.com", "--config", str(bad), home=tmp_path)
    assert r.returncode != 0 and "not valid JSON" in r.stderr
    assert bad.read_text(encoding="utf-8") == "{not valid json"
