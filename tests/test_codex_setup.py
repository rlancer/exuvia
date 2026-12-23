"""Codex MCP setup (`exuvia setup codex`), `exuvia mcp-headers`, and OS credential
store (`exuvia/credstore.py`), including token rotation while a client stays running
with a stale process environment (#530)."""

from __future__ import annotations

import ctypes
import json
import os
import stat
import subprocess
import sys
import tomllib
from pathlib import Path
from unittest import mock

import httpx
import pytest

from exuvia import credstore


def run_cli(*args: str, env: dict[str, str] | None = None, stdin: str | None = None, home: Path | None = None):
    full = {
        k: v
        for k, v in os.environ.items()
        if k
        not in (
            "EXUVIA_URL",
            "EXUVIA_API_TOKEN",
            "EXUVIA_API_TOKEN_FILE",
            "EXUVIA_SECRETS_KEY",
            "EXUVIA_CREDENTIAL_STORE",
            "EXUVIA_CREDENTIAL_DIR",
            "CODEX_HOME",
        )
    }
    if home is not None:
        full["HOME"] = str(home)
        full["USERPROFILE"] = str(home)
        full["EXUVIA_CREDENTIAL_DIR"] = str(home / ".config" / "exuvia" / "credentials")
    if env:
        full.update(env)
    kw = {"input": stdin} if stdin is not None else {"stdin": subprocess.DEVNULL}
    return subprocess.run(
        [sys.executable, "-m", "exuvia.cli", *args],
        capture_output=True,
        text=True,
        env=full,
        timeout=60,
        **kw,
    )


# ---------------------------------------------------------------------------
# credstore unit tests (origin normalization, file, wincred, keychain, secret-tool)
# ---------------------------------------------------------------------------


def test_normalize_origin_canonicalizes_urls():
    assert credstore.normalize_origin("https://Exuvia.Example.com:443/mcp") == "https://exuvia.example.com"
    assert credstore.normalize_origin("https://exuvia.example.com/p/proj/mcp") == "https://exuvia.example.com"
    assert credstore.normalize_origin("http://127.0.0.1:80/mcp") == "http://127.0.0.1"
    assert credstore.normalize_origin("http://127.0.0.1:7420/mcp") == "http://127.0.0.1:7420"
    assert credstore.normalize_origin("https://[::1]:8443/mcp") == "https://[::1]:8443"
    with pytest.raises(ValueError):
        credstore.normalize_origin("ftp://exuvia.example.com")
    with pytest.raises(ValueError):
        credstore.normalize_origin("not-a-url")


def test_file_store_per_hub_isolation_and_permissions(tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_CREDENTIAL_DIR", str(tmp_path / "creds"))
    monkeypatch.delenv("EXUVIA_CREDENTIAL_STORE", raising=False)
    assert credstore.backend_name() == "file"

    assert credstore.get_token("https://hub-a.example.com") is None
    credstore.set_token("https://hub-a.example.com/mcp", "exv_token_a_1")
    credstore.set_token("https://hub-b.example.com:443/p/one", "exv_token_b_1")

    assert credstore.get_token("https://hub-a.example.com") == "exv_token_a_1"
    assert credstore.get_token("https://hub-b.example.com") == "exv_token_b_1"

    # Rotate hub A; hub B stays untouched.
    credstore.set_token("https://hub-a.example.com", "exv_token_a_2")
    assert credstore.get_token("https://hub-a.example.com") == "exv_token_a_2"
    assert credstore.get_token("https://hub-b.example.com") == "exv_token_b_1"

    if os.name != "nt":
        creds_dir = tmp_path / "creds"
        assert stat.S_IMODE(creds_dir.stat().st_mode) == 0o700
        for p in creds_dir.glob("*.token"):
            assert stat.S_IMODE(p.stat().st_mode) == 0o600

    assert credstore.delete_token("https://hub-a.example.com") is True
    assert credstore.delete_token("https://hub-a.example.com") is False
    assert credstore.get_token("https://hub-a.example.com") is None
    assert credstore.get_token("https://hub-b.example.com") == "exv_token_b_1"


def test_wincred_ctypes_roundtrip_and_rotation():
    """Exercise the Windows Credential Manager ctypes wrapper on any platform
    using an in-memory stub of advapi32's CredWriteW/CredReadW/CredDeleteW/CredFree."""
    store: dict[str, bytes] = {}
    freed: list[int] = []
    last_error = [0]
    # Keep live ctypes objects so pointers remain valid until CredFree.
    allocations: dict[int, tuple[credstore._CREDENTIALW, ctypes.Array]] = {}

    class FakeAdvapi:
        def CredWriteW(self, pcred, _flags):
            cred = pcred._obj
            assert cred.Type == credstore._CRED_TYPE_GENERIC
            assert cred.Persist == credstore._CRED_PERSIST_LOCAL_MACHINE
            raw = bytes(ctypes.string_at(cred.CredentialBlob, cred.CredentialBlobSize))
            store[cred.TargetName] = raw
            last_error[0] = 0
            return 1

        def CredReadW(self, target, cred_type, _flags, out_pp):
            assert cred_type == credstore._CRED_TYPE_GENERIC
            if target not in store:
                last_error[0] = credstore._ERROR_NOT_FOUND
                return 0
            raw = store[target]
            buf = (ctypes.c_ubyte * len(raw)).from_buffer_copy(raw)
            cred = credstore._CREDENTIALW()
            cred.Type = credstore._CRED_TYPE_GENERIC
            cred.TargetName = target
            cred.CredentialBlobSize = len(raw)
            cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
            addr = ctypes.addressof(cred)
            allocations[addr] = (cred, buf)
            out_pp._obj.contents = cred
            last_error[0] = 0
            return 1

        def CredDeleteW(self, target, cred_type, _flags):
            assert cred_type == credstore._CRED_TYPE_GENERIC
            if target not in store:
                last_error[0] = credstore._ERROR_NOT_FOUND
                return 0
            del store[target]
            last_error[0] = 0
            return 1

        def CredFree(self, ptr):
            addr = ctypes.addressof(ptr.contents)
            freed.append(addr)
            allocations.pop(addr, None)

    api = FakeAdvapi()
    err_fn = lambda: last_error[0]  # noqa: E731

    origin_a = "https://hub-a.example.com"
    origin_b = "https://hub-b.example.com"
    assert credstore._wincred_get(origin_a, advapi=api, get_last_error=err_fn) is None

    credstore._wincred_set(origin_a, "exv_win_a1", advapi=api, get_last_error=err_fn)
    credstore._wincred_set(origin_b, "exv_win_b1", advapi=api, get_last_error=err_fn)
    assert credstore._wincred_get(origin_a, advapi=api, get_last_error=err_fn) == "exv_win_a1"
    assert credstore._wincred_get(origin_b, advapi=api, get_last_error=err_fn) == "exv_win_b1"

    # Rotate A; B stays intact.
    credstore._wincred_set(origin_a, "exv_win_a2", advapi=api, get_last_error=err_fn)
    assert credstore._wincred_get(origin_a, advapi=api, get_last_error=err_fn) == "exv_win_a2"
    assert credstore._wincred_get(origin_b, advapi=api, get_last_error=err_fn) == "exv_win_b1"

    # Also tolerate UTF-16-LE blobs (as written by Windows UI / PowerShell).
    store[credstore._wincred_target(origin_a)] = "exv_win_utf16".encode("utf-16-le")
    assert credstore._wincred_get(origin_a, advapi=api, get_last_error=err_fn) == "exv_win_utf16"

    assert len(freed) == 5 and not allocations
    assert credstore._wincred_delete(origin_a, advapi=api, get_last_error=err_fn) is True
    assert credstore._wincred_delete(origin_a, advapi=api, get_last_error=err_fn) is False


def test_keychain_and_secret_tool_keep_secrets_out_of_argv():
    secret = "exv_never_in_argv_999"
    with mock.patch("exuvia.credstore.subprocess.run") as run:
        run.return_value = subprocess.CompletedProcess([], 0, stdout="", stderr="")
        credstore._keychain_set("https://hub.example.com", secret)
        argv = run.call_args.args[0]
        assert argv == ["/usr/bin/security", "-i"]
        assert all(secret not in part for part in argv)
        assert secret.encode("utf-8").hex() in run.call_args.kwargs["input"]

        run.reset_mock()
        credstore._secret_tool_set("https://hub.example.com", secret)
        argv = run.call_args.args[0]
        assert argv[0] == "secret-tool"
        assert all(secret not in part for part in argv)
        assert run.call_args.kwargs["input"] == secret


# ---------------------------------------------------------------------------
# CLI: `exuvia setup codex` + `exuvia mcp-headers`
# ---------------------------------------------------------------------------


def test_setup_codex_fresh_migrates_env_var_and_preserves_other_settings(tmp_path):
    home = tmp_path / "home"
    cfg = home / ".codex" / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        '# Existing Codex settings\n'
        'model = "gpt-5"\n'
        '\n'
        '[mcp_servers.github]\n'
        'url = "https://api.githubcopilot.com/mcp"\n'
        'bearer_token_env_var = "GITHUB_TOKEN"\n'
        '\n'
        '[mcp_servers.exuvia]\n'
        '# Keep my timeout comment\n'
        'url = "https://hub.example.com/mcp"\n'
        'bearer_token_env_var = "EXUVIA_API_TOKEN"\n'
        'startup_timeout_sec = 30\n'
        'http_headers = { Authorization = "Bearer stale_inline", "X-Team" = "quant" }\n',
        encoding="utf-8",
    )

    secret1 = "exv_codex_secret_1111"
    r = run_cli(
        "setup",
        "codex",
        "--url",
        "https://hub.example.com",
        "--token-stdin",
        stdin=f"{secret1}\n",
        home=home,
    )
    assert r.returncode == 0, r.stderr
    assert secret1 not in r.stdout and secret1 not in r.stderr
    assert "Removed legacy bearer_token_env_var" in r.stdout

    raw = cfg.read_text(encoding="utf-8")
    assert secret1 not in raw
    assert "# Existing Codex settings" in raw
    assert "# Keep my timeout comment" in raw
    data = tomllib.loads(raw)
    assert data["model"] == "gpt-5"
    assert data["mcp_servers"]["github"] == {
        "url": "https://api.githubcopilot.com/mcp",
        "bearer_token_env_var": "GITHUB_TOKEN",
    }
    ex = data["mcp_servers"]["exuvia"]
    assert ex["url"] == "https://hub.example.com/mcp"
    assert ex["http_headers_helper"] == "uvx exuvia@latest mcp-headers --url https://hub.example.com"
    assert "bearer_token_env_var" not in ex
    assert ex["startup_timeout_sec"] == 30
    assert ex["http_headers"] == {"X-Team": "quant"}

    # `exuvia mcp-headers` returns the JSON Authorization header.
    hdr = run_cli("mcp-headers", "--url", "https://hub.example.com/mcp", home=home)
    assert hdr.returncode == 0, hdr.stderr
    assert hdr.stderr == ""
    assert json.loads(hdr.stdout) == {"Authorization": f"Bearer {secret1}"}


def test_setup_codex_migrates_inline_table_and_stdio_relay_and_quoted_name(tmp_path):
    home = tmp_path / "home"
    codex_home = tmp_path / "custom-codex"
    cfg = codex_home / "config.toml"
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        '[mcp_servers]\n'
        'exuvia = { url = "https://hub.example.com/mcp", bearer_token_env_var = "EXUVIA_API_TOKEN", tool_timeout_sec = 90 }\n'
        'other = { url = "https://other.example.com/mcp" }\n',
        encoding="utf-8",
    )

    secret = "exv_inline_migrated_2222"
    r = run_cli(
        "setup",
        "codex",
        "--url",
        "https://hub.example.com",
        "--token-stdin",
        stdin=secret,
        home=home,
        env={"CODEX_HOME": str(codex_home)},
    )
    assert r.returncode == 0, r.stderr
    data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert data["mcp_servers"]["other"] == {"url": "https://other.example.com/mcp"}
    assert data["mcp_servers"]["exuvia"] == {
        "url": "https://hub.example.com/mcp",
        "http_headers_helper": "uvx exuvia@latest mcp-headers --url https://hub.example.com",
        "tool_timeout_sec": 90,
    }

    # Also test migrating a multi-line stdio relay entry & quoted server name with dots.
    cfg2 = tmp_path / "stdio.toml"
    cfg2.write_text(
        '[mcp_servers."prod.hub"]\n'
        'command = "uvx"\n'
        'args = [\n'
        '  "exuvia@latest",\n'
        '  "mcp",\n'
        '  "--url",\n'
        '  "https://prod.example.com",\n'
        ']\n'
        'startup_timeout_sec = 15\n'
        '\n'
        '[mcp_servers."prod.hub".env]\n'
        'EXUVIA_API_TOKEN_FILE = "~/.config/exuvia/prod.token"\n',
        encoding="utf-8",
    )
    r2 = run_cli(
        "setup",
        "codex",
        "--url",
        "https://prod.example.com",
        "--name",
        "prod.hub",
        "--config",
        str(cfg2),
        "--token-stdin",
        stdin="exv_prod_3333",
        home=home,
    )
    assert r2.returncode == 0, r2.stderr
    data2 = tomllib.loads(cfg2.read_text(encoding="utf-8"))
    assert data2["mcp_servers"]["prod.hub"] == {
        "url": "https://prod.example.com/mcp",
        "http_headers_helper": "uvx exuvia@latest mcp-headers --url https://prod.example.com",
        "startup_timeout_sec": 15,
    }


def test_setup_codex_two_hubs_and_missing_headers_error(tmp_path):
    home = tmp_path / "home"
    cfg = home / ".codex" / "config.toml"

    r_missing = run_cli("mcp-headers", "--url", "https://hub-a.example.com", home=home)
    assert r_missing.returncode != 0
    assert "uvx exuvia@latest setup codex --url https://hub-a.example.com" in r_missing.stderr
    assert r_missing.stdout == ""

    r_a = run_cli(
        "setup", "codex", "--url", "https://hub-a.example.com", "--name", "exuvia-a", "--token-stdin",
        stdin="exv_hub_a_v1", home=home,
    )
    r_b = run_cli(
        "setup", "codex", "--url", "https://hub-b.example.com", "--name", "exuvia-b", "--token-stdin",
        stdin="exv_hub_b_v1", home=home,
    )
    assert r_a.returncode == 0 and r_b.returncode == 0

    # Rotate hub A only.
    r_a2 = run_cli(
        "setup", "codex", "--url", "https://hub-a.example.com", "--name", "exuvia-a", "--token-stdin",
        stdin="exv_hub_a_v2", home=home,
    )
    assert r_a2.returncode == 0

    hdr_a = run_cli("mcp-headers", "--url", "https://hub-a.example.com", home=home)
    hdr_b = run_cli("mcp-headers", "--url", "https://hub-b.example.com", home=home)
    assert json.loads(hdr_a.stdout) == {"Authorization": "Bearer exv_hub_a_v2"}
    assert json.loads(hdr_b.stdout) == {"Authorization": "Bearer exv_hub_b_v1"}

    data = tomllib.loads(cfg.read_text(encoding="utf-8"))
    assert data["mcp_servers"]["exuvia-a"]["url"] == "https://hub-a.example.com/mcp"
    assert data["mcp_servers"]["exuvia-b"]["url"] == "https://hub-b.example.com/mcp"


def test_setup_codex_no_auth_and_live_rotation_with_stale_process_env(tmp_path, monkeypatch):
    """Simulate a running Codex client whose process environment still holds an old
    EXUVIA_API_TOKEN while the user rotates their personal agent token on a live hub:
    1) Initial token works against POST /mcp `initialize`.
    2) Token is revoked and replaced via `exuvia setup codex`.
    3) Client's cached old token gets HTTP 401; re-running `exuvia mcp-headers`
       (without restarting or updating process env) yields the new token and
       `initialize` succeeds with HTTP 200."""
    import threading
    import time

    import uvicorn

    from exuvia.server import create_hub_app

    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMIN_USERS", "alice")
    app = create_hub_app(tmp_path / "hub")

    config = uvicorn.Config(app, host="127.0.0.1", port=0, log_level="warning")
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 20
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.05)
    assert server.started
    port = server.servers[0].sockets[0].getsockname()[1]
    base_url = f"http://127.0.0.1:{port}"

    alice_headers = {"X-Forwarded-User": "alice", "X-Forwarded-Email": "alice@example.com"}
    home = tmp_path / "home"
    cfg = home / ".codex" / "config.toml"
    # Pre-seed a legacy env-var config to verify migration too.
    cfg.parent.mkdir(parents=True)
    cfg.write_text(
        f'[mcp_servers.exuvia]\nurl = "{base_url}/mcp"\nbearer_token_env_var = "EXUVIA_API_TOKEN"\n',
        encoding="utf-8",
    )

    init_body = {
        "jsonrpc": "2.0",
        "id": 1,
        "method": "initialize",
        "params": {
            "protocolVersion": "2025-03-26",
            "capabilities": {},
            "clientInfo": {"name": "codex-test", "version": "0.177.4"},
        },
    }

    try:
        # 1. Mint token 1 and configure Codex via `exuvia setup codex --check`.
        tok1_resp = httpx.post(f"{base_url}/api/me/tokens", json={"name": "codex-1"}, headers=alice_headers, timeout=10)
        assert tok1_resp.status_code == 201, tok1_resp.text
        tok1 = tok1_resp.json()

        r1 = run_cli(
            "setup", "codex", "--url", base_url, "--token-stdin", "--check",
            stdin=tok1["token"], home=home,
        )
        assert r1.returncode == 0, r1.stderr
        assert "Verified connection" in r1.stdout
        assert "Removed legacy bearer_token_env_var" in r1.stdout
        assert tok1["token"] not in r1.stdout and tok1["token"] not in cfg.read_text(encoding="utf-8")

        # Simulated running Codex process with a STALE EXUVIA_API_TOKEN in its env.
        stale_codex_env = {"EXUVIA_API_TOKEN": "exv_stale_process_env_token"}
        h1 = json.loads(run_cli("mcp-headers", "--url", base_url, home=home, env=stale_codex_env).stdout)
        assert h1 == {"Authorization": f"Bearer {tok1['token']}"}

        resp1 = httpx.post(
            f"{base_url}/mcp",
            json=init_body,
            headers={**h1, "Accept": "application/json, text/event-stream"},
            timeout=10,
        )
        assert resp1.status_code == 200, resp1.text

        # 2. Rotate: mint token 2, revoke token 1, update credential store via `exuvia setup codex`.
        tok2_resp = httpx.post(f"{base_url}/api/me/tokens", json={"name": "codex-2"}, headers=alice_headers, timeout=10)
        assert tok2_resp.status_code == 201, tok2_resp.text
        tok2 = tok2_resp.json()
        rev = httpx.delete(f"{base_url}/api/me/tokens/{tok1['id']}", headers=alice_headers, timeout=10)
        assert rev.status_code in (200, 204)

        r2 = run_cli("setup", "codex", "--url", base_url, "--token-stdin", stdin=tok2["token"], home=home)
        assert r2.returncode == 0, r2.stderr

        # 3. Cached token 1 now fails with 401 -> Codex re-runs `mcp-headers` -> retries with token 2 -> 200!
        resp_stale = httpx.post(
            f"{base_url}/mcp",
            json=init_body,
            headers={**h1, "Accept": "application/json, text/event-stream"},
            timeout=10,
        )
        assert resp_stale.status_code == 401

        h2 = json.loads(run_cli("mcp-headers", "--url", base_url, home=home, env=stale_codex_env).stdout)
        assert h2 == {"Authorization": f"Bearer {tok2['token']}"}
        resp2 = httpx.post(
            f"{base_url}/mcp",
            json=init_body,
            headers={**h2, "Accept": "application/json, text/event-stream"},
            timeout=10,
        )
        assert resp2.status_code == 200, resp2.text

        # Also verify --no-auth works cleanly on another config path.
        no_auth_cfg = tmp_path / "no-auth.toml"
        r_noauth = run_cli(
            "setup", "codex", "--url", base_url, "--config", str(no_auth_cfg), "--no-auth", home=home
        )
        assert r_noauth.returncode == 0, r_noauth.stderr
        parsed = tomllib.loads(no_auth_cfg.read_text(encoding="utf-8"))
        assert parsed["mcp_servers"]["exuvia"] == {"url": f"{base_url}/mcp"}
    finally:
        server.should_exit = True
        thread.join(timeout=10)
