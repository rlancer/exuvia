"""OS credential store for hub-scoped MCP tokens (used by Codex ``http_headers_helper``).

Each token is stored under the hub's canonical origin (``https://hub.example.com``
or ``http://127.0.0.1:7420``), so multiple hubs keep separate credentials and
rotating one hub's token never affects another.

Backends (chosen automatically, or via ``EXUVIA_CREDENTIAL_STORE``):
  - Windows: Windows Credential Manager via ``advapi32.dll`` (DPAPI-encrypted,
    per-user generic credential, no subprocesses).
  - macOS: Keychain via ``/usr/bin/security`` (writes over stdin via ``-i`` so
    secrets never appear in process arguments).
  - Linux with D-Bus + ``secret-tool``: libsecret / GNOME Keyring / KWallet
    (writes over stdin).
  - Fallback (headless Linux / containers / tests): private ``0600`` file under
    ``~/.config/exuvia/credentials/`` (or ``EXUVIA_CREDENTIAL_DIR``).
"""

from __future__ import annotations

import ctypes
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

SERVICE = "exuvia-mcp"
_CRED_TYPE_GENERIC = 1
_CRED_PERSIST_LOCAL_MACHINE = 2
_ERROR_NOT_FOUND = 1168


class CredentialStoreError(RuntimeError):
    """Raised when the OS credential store fails unexpectedly."""


def normalize_origin(url: str) -> str:
    """Canonical hub origin ``scheme://host[:port]`` (lowercased, default port
    stripped, path/query/fragment removed)."""
    raw = (url or "").strip()
    parts = urlsplit(raw)
    scheme = parts.scheme.lower()
    if scheme not in ("http", "https") or not parts.hostname:
        raise ValueError(f"invalid hub URL: {url!r}")
    host = parts.hostname.lower()
    if ":" in host and not host.startswith("["):
        host = f"[{host}]"
    port = parts.port
    if (scheme == "https" and port == 443) or (scheme == "http" and port == 80):
        port = None
    return f"{scheme}://{host}:{port}" if port is not None else f"{scheme}://{host}"


def origin_slug(origin: str) -> str:
    """Filesystem-safe, collision-free key derived from a canonical origin."""
    canon = normalize_origin(origin)
    readable = re.sub(r"[^a-z0-9.-]+", "-", canon.split("://", 1)[1]).strip("-") or "hub"
    digest = hashlib.sha256(canon.encode("utf-8")).hexdigest()[:8]
    return f"{readable}-{digest}"


def _validate_token(token: str) -> str:
    cleaned = token.strip()
    if not cleaned:
        raise ValueError("token cannot be empty")
    if "\r" in cleaned or "\n" in cleaned or "\x00" in cleaned:
        raise ValueError("token cannot contain newlines or NUL bytes")
    return cleaned


def backend_name() -> str:
    """Name of the active credential store backend."""
    forced = (os.environ.get("EXUVIA_CREDENTIAL_STORE") or "").strip().lower()
    if forced:
        if forced not in ("wincred", "keychain", "secret-tool", "file"):
            raise CredentialStoreError(
                f"unknown EXUVIA_CREDENTIAL_STORE={forced!r} (expected wincred, keychain, secret-tool, or file)"
            )
        return forced
    if os.environ.get("EXUVIA_CREDENTIAL_DIR"):
        return "file"
    if sys.platform == "win32":
        return "wincred"
    if sys.platform == "darwin":
        return "keychain"
    if os.environ.get("DBUS_SESSION_BUS_ADDRESS") and shutil.which("secret-tool"):
        return "secret-tool"
    return "file"


def backend_description(name: str | None = None) -> str:
    b = name or backend_name()
    return {
        "wincred": "Windows Credential Manager",
        "keychain": "macOS Keychain",
        "secret-tool": "Linux Secret Service (secret-tool)",
        "file": f"private token file ({_file_dir()})",
    }[b]


# ---------------------------------------------------------------------------
# Windows Credential Manager (advapi32.dll)
# ---------------------------------------------------------------------------


class _FILETIME(ctypes.Structure):
    _fields_ = [("dwLowDateTime", ctypes.c_uint32), ("dwHighDateTime", ctypes.c_uint32)]


class _CREDENTIALW(ctypes.Structure):
    _fields_ = [
        ("Flags", ctypes.c_uint32),
        ("Type", ctypes.c_uint32),
        ("TargetName", ctypes.c_wchar_p),
        ("Comment", ctypes.c_wchar_p),
        ("LastWritten", _FILETIME),
        ("CredentialBlobSize", ctypes.c_uint32),
        ("CredentialBlob", ctypes.POINTER(ctypes.c_ubyte)),
        ("Persist", ctypes.c_uint32),
        ("AttributeCount", ctypes.c_uint32),
        ("Attributes", ctypes.c_void_p),
        ("TargetAlias", ctypes.c_wchar_p),
        ("UserName", ctypes.c_wchar_p),
    ]


def _win32_advapi() -> tuple[Any, Any]:
    """Return ``(advapi32, get_last_error)`` configured for Cred*W calls."""
    if not hasattr(ctypes, "WinDLL"):
        raise CredentialStoreError("Windows Credential Manager is only available on Windows")
    advapi = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi.CredWriteW.argtypes = [ctypes.POINTER(_CREDENTIALW), ctypes.c_uint32]
    advapi.CredWriteW.restype = ctypes.c_int
    advapi.CredReadW.argtypes = [
        ctypes.c_wchar_p,
        ctypes.c_uint32,
        ctypes.c_uint32,
        ctypes.POINTER(ctypes.POINTER(_CREDENTIALW)),
    ]
    advapi.CredReadW.restype = ctypes.c_int
    advapi.CredDeleteW.argtypes = [ctypes.c_wchar_p, ctypes.c_uint32, ctypes.c_uint32]
    advapi.CredDeleteW.restype = ctypes.c_int
    advapi.CredFree.argtypes = [ctypes.c_void_p]
    advapi.CredFree.restype = None
    return advapi, ctypes.get_last_error


def _wincred_target(origin: str) -> str:
    return f"{SERVICE}:{origin}"


def _wincred_set(origin: str, token: str, *, advapi: Any = None, get_last_error: Any = None) -> None:
    if advapi is None:
        advapi, get_last_error = _win32_advapi()
    blob = token.encode("utf-8")
    buf = (ctypes.c_ubyte * len(blob)).from_buffer_copy(blob)
    cred = _CREDENTIALW()
    cred.Flags = 0
    cred.Type = _CRED_TYPE_GENERIC
    cred.TargetName = _wincred_target(origin)
    cred.Comment = "Exuvia MCP agent token"
    cred.CredentialBlobSize = len(blob)
    cred.CredentialBlob = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    cred.Persist = _CRED_PERSIST_LOCAL_MACHINE
    cred.UserName = origin
    if not advapi.CredWriteW(ctypes.byref(cred), 0):
        err = get_last_error() if get_last_error else 0
        raise CredentialStoreError(f"Windows Credential Manager CredWriteW failed (error {err})")


def _wincred_get(origin: str, *, advapi: Any = None, get_last_error: Any = None) -> str | None:
    if advapi is None:
        advapi, get_last_error = _win32_advapi()
    pcred = ctypes.POINTER(_CREDENTIALW)()
    if not advapi.CredReadW(_wincred_target(origin), _CRED_TYPE_GENERIC, 0, ctypes.byref(pcred)):
        err = get_last_error() if get_last_error else 0
        if err == _ERROR_NOT_FOUND:
            return None
        raise CredentialStoreError(f"Windows Credential Manager CredReadW failed (error {err})")
    try:
        cred = pcred.contents
        size = int(cred.CredentialBlobSize)
        if size <= 0 or not cred.CredentialBlob:
            return None
        raw = bytes(ctypes.string_at(cred.CredentialBlob, size))
        # Decode UTF-8 (our format); tolerate UTF-16-LE if edited via Windows UI / PowerShell.
        if b"\x00" in raw and len(raw) % 2 == 0:
            try:
                return raw.decode("utf-16-le").strip() or None
            except UnicodeDecodeError:
                pass
        return raw.decode("utf-8").strip() or None
    finally:
        advapi.CredFree(pcred)


def _wincred_delete(origin: str, *, advapi: Any = None, get_last_error: Any = None) -> bool:
    if advapi is None:
        advapi, get_last_error = _win32_advapi()
    if not advapi.CredDeleteW(_wincred_target(origin), _CRED_TYPE_GENERIC, 0):
        err = get_last_error() if get_last_error else 0
        if err == _ERROR_NOT_FOUND:
            return False
        raise CredentialStoreError(f"Windows Credential Manager CredDeleteW failed (error {err})")
    return True


# ---------------------------------------------------------------------------
# macOS Keychain (/usr/bin/security)
# ---------------------------------------------------------------------------


def _keychain_set(origin: str, token: str) -> None:
    # Pass via stdin to `security -i` with hex (-X) so the secret never appears
    # in command-line arguments and needs no shell quoting.
    hex_tok = token.encode("utf-8").hex()
    cmd = f'add-generic-password -U -s "{SERVICE}" -a "{origin}" -X {hex_tok}\n'
    r = subprocess.run(
        ["/usr/bin/security", "-i"],
        input=cmd,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if r.returncode != 0:
        raise CredentialStoreError(f"macOS Keychain write failed (exit {r.returncode}): {(r.stderr or '').strip()}")


def _keychain_get(origin: str) -> str | None:
    r = subprocess.run(
        ["/usr/bin/security", "find-generic-password", "-s", SERVICE, "-a", origin, "-w"],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if r.returncode == 44:  # errSecItemNotFound
        return None
    if r.returncode != 0:
        raise CredentialStoreError(f"macOS Keychain read failed (exit {r.returncode}): {(r.stderr or '').strip()}")
    val = r.stdout.strip()
    return val or None


def _keychain_delete(origin: str) -> bool:
    r = subprocess.run(
        ["/usr/bin/security", "delete-generic-password", "-s", SERVICE, "-a", origin],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if r.returncode == 44:
        return False
    if r.returncode != 0:
        raise CredentialStoreError(f"macOS Keychain delete failed (exit {r.returncode}): {(r.stderr or '').strip()}")
    return True


# ---------------------------------------------------------------------------
# Linux Secret Service (secret-tool)
# ---------------------------------------------------------------------------


def _secret_tool_set(origin: str, token: str) -> None:
    r = subprocess.run(
        ["secret-tool", "store", "--label", f"Exuvia MCP ({origin})", "service", SERVICE, "account", origin],
        input=token,
        capture_output=True,
        text=True,
        timeout=15,
    )
    if r.returncode != 0:
        raise CredentialStoreError(f"secret-tool store failed (exit {r.returncode}): {(r.stderr or '').strip()}")


def _secret_tool_get(origin: str) -> str | None:
    r = subprocess.run(
        ["secret-tool", "lookup", "service", SERVICE, "account", origin],
        capture_output=True,
        text=True,
        timeout=15,
    )
    if r.returncode != 0:
        if not r.stdout.strip() and not r.stderr.strip():
            return None
        raise CredentialStoreError(f"secret-tool lookup failed (exit {r.returncode}): {(r.stderr or '').strip()}")
    return r.stdout.strip() or None


def _secret_tool_delete(origin: str) -> bool:
    r = subprocess.run(
        ["secret-tool", "clear", "service", SERVICE, "account", origin],
        capture_output=True,
        text=True,
        timeout=15,
    )
    return r.returncode == 0


# ---------------------------------------------------------------------------
# Private file store fallback (mode 0700 dir / 0600 file)
# ---------------------------------------------------------------------------


def _file_dir() -> Path:
    explicit = (os.environ.get("EXUVIA_CREDENTIAL_DIR") or "").strip()
    if explicit:
        return Path(explicit).expanduser()
    xdg = (os.environ.get("XDG_CONFIG_HOME") or "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    return base / "exuvia" / "credentials"


def _file_path(origin: str) -> Path:
    return _file_dir() / f"{origin_slug(origin)}.token"


def _file_set(origin: str, token: str) -> None:
    path = _file_path(origin)
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name != "nt":
        try:
            os.chmod(path.parent, 0o700)
        except OSError:
            pass
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.stem}.", suffix=".tmp", dir=path.parent)
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(token + "\n")
        if os.name != "nt":
            try:
                os.chmod(tmp_path, 0o600)
            except OSError:
                pass
        os.replace(tmp_path, path)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise


def _file_get(origin: str) -> str | None:
    path = _file_path(origin)
    if not path.is_file():
        return None
    try:
        return path.read_text(encoding="utf-8").strip() or None
    except OSError as e:
        raise CredentialStoreError(f"cannot read credential file {path}: {e.strerror or e}") from None


def _file_delete(origin: str) -> bool:
    path = _file_path(origin)
    if not path.exists():
        return False
    path.unlink()
    return True


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------


def set_token(url: str, token: str) -> str:
    """Store ``token`` for ``url``'s canonical origin. Returns the backend name."""
    origin = normalize_origin(url)
    cleaned = _validate_token(token)
    b = backend_name()
    if b == "wincred":
        _wincred_set(origin, cleaned)
    elif b == "keychain":
        _keychain_set(origin, cleaned)
    elif b == "secret-tool":
        _secret_tool_set(origin, cleaned)
    else:
        _file_set(origin, cleaned)
    return b


def get_token(url: str) -> str | None:
    """Read the stored token for ``url``'s canonical origin, or None if missing."""
    origin = normalize_origin(url)
    b = backend_name()
    if b == "wincred":
        return _wincred_get(origin)
    if b == "keychain":
        return _keychain_get(origin)
    if b == "secret-tool":
        return _secret_tool_get(origin)
    return _file_get(origin)


def delete_token(url: str) -> bool:
    """Remove the stored token for ``url``'s canonical origin. Returns True if it existed."""
    origin = normalize_origin(url)
    b = backend_name()
    if b == "wincred":
        return _wincred_delete(origin)
    if b == "keychain":
        return _keychain_delete(origin)
    if b == "secret-tool":
        return _secret_tool_delete(origin)
    return _file_delete(origin)
