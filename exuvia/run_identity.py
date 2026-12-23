"""Short-lived signed identity assertions for running nodes (#577).

When a host connects external services (OAuth providers, internal gateways,
brokerages) to exuvia, node code needs to prove *who* the current run attempt
is acting for without storing personal provider tokens inside project secrets
or environments.

Opt-in server configuration (all ``EXUVIA_*`` variables are stripped from node
environments by ``pool.py`` and blocked from project variables by ``envvars.py``):

* ``EXUVIA_RUN_IDENTITY_AUDIENCES``: comma-separated list of external service
  audiences the hub may issue assertions for (off by default when unset).
* ``EXUVIA_RUN_IDENTITY_ISSUER``: ``iss`` claim (defaults to
  ``EXUVIA_PUBLIC_URL`` or ``"exuvia"``).
* ``EXUVIA_RUN_IDENTITY_TTL``: assertion lifetime in seconds (default 300;
  1 to 3600).
* ``EXUVIA_RUN_IDENTITY_KEY`` (or ``EXUVIA_RUN_IDENTITY_KEY_FILE``): one or
  more PEM-encoded ECDSA P-256 private keys (first signs, all public keys are
  published in JWKS for rotation). When unset, a keypair is created once in
  ``<state_dir>/run-identity.pem`` (mode 0600).

Signing keys never leave the hub control plane: they are never placed in node
environments, project files, logs, run history, or project/hub exports.

Each attempt of a node run gets its own short-lived ES256-signed JWT scoped to
a single configured audience, carrying trusted hub state: ``sub`` (stable hub
user ID), ``user`` (id, name, email), ``project``, ``node``, ``run_id``,
``attempt``, ``trigger``, ``delegated``, ``authorized_by_user``, ``jti``,
``iat``, ``nbf``, and ``exp``. Retries mint fresh proofs with incremented
``attempt`` and a new ``jti``.

External services verify proofs either offline using the hub's public JWKS
(``GET /.well-known/jwks.json`` / ``GET /api/identity/jwks``) via
:func:`verify_token` (or any standard JWT library), or online via
``POST /api/identity/verify`` (which also checks whether the user has been
disabled since the proof was minted, and with ``check_active=True`` checks
live attempt state in the shared hub database).
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import os
import re
import secrets
import tempfile
import time
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from .db import HubRecordStore

AUDIENCES_ENV = "EXUVIA_RUN_IDENTITY_AUDIENCES"
ISSUER_ENV = "EXUVIA_RUN_IDENTITY_ISSUER"
TTL_ENV = "EXUVIA_RUN_IDENTITY_TTL"
KEY_ENV = "EXUVIA_RUN_IDENTITY_KEY"
KEY_FILE_ENV = "EXUVIA_RUN_IDENTITY_KEY_FILE"
KEY_FILENAME = "run-identity.pem"
DEFAULT_TTL = 300
MIN_TTL = 1
MAX_TTL = 3600
MAX_AUDIENCE_LEN = 256
LIVE_VERIFY_LEEWAY = 5.0

JWKS_WELL_KNOWN_PATH = "/.well-known/jwks.json"
JWKS_API_PATH = "/api/identity/jwks"
VERIFY_PATH = "/api/identity/verify"
HANDOFF_REDEEM_PATH = "/api/identity/handoff/redeem"
PUBLIC_PATHS = frozenset({JWKS_WELL_KNOWN_PATH, JWKS_API_PATH, VERIFY_PATH, HANDOFF_REDEEM_PATH})

_PEM_BLOCK = re.compile(
    rb"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
    re.DOTALL,
)
_REQUIRED_CLAIMS = ("iss", "sub", "aud", "iat", "exp", "jti", "project", "node", "run_id", "attempt", "trigger")


class TokenVerificationError(ValueError):
    """A run-identity assertion could not be verified."""


def _b64u(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _unb64u(text: str) -> bytes:
    if not isinstance(text, str) or not text:
        raise TokenVerificationError("malformed token segment")
    pad = "=" * (-len(text) % 4)
    try:
        return base64.urlsafe_b64decode(text + pad)
    except ValueError as e:
        raise TokenVerificationError("malformed base64url segment") from e


def _int_to_b64u(n: int, length: int = 32) -> str:
    return _b64u(n.to_bytes(length, "big"))


def _b64u_to_int(text: Any) -> int:
    if not isinstance(text, str) or not text:
        raise TokenVerificationError("invalid JWK coordinate")
    return int.from_bytes(_unb64u(text), "big")


def _is_finite_number(val: Any) -> bool:
    return not isinstance(val, bool) and isinstance(val, (int, float)) and math.isfinite(val)


def generate_signing_key_pem() -> str:
    """Generate a new ECDSA P-256 private key as PKCS8 PEM text."""
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    key = ec.generate_private_key(ec.SECP256R1())
    return key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    ).decode("ascii")


def _public_jwk(private_key: Any) -> dict[str, Any]:
    from cryptography.hazmat.primitives.asymmetric import ec

    pub = private_key.public_key()
    if not isinstance(pub, ec.EllipticCurvePublicKey) or not isinstance(pub.curve, ec.SECP256R1):
        raise SystemExit(f"{KEY_ENV} must be an ECDSA P-256 (SECP256R1) private key")
    nums = pub.public_numbers()
    x, y = _int_to_b64u(nums.x, 32), _int_to_b64u(nums.y, 32)
    thumb_input = json.dumps({"crv": "P-256", "kty": "EC", "x": x, "y": y}, separators=(",", ":"), sort_keys=True)
    kid = hashlib.sha256(thumb_input.encode("ascii")).hexdigest()[:16]
    return {"kty": "EC", "crv": "P-256", "use": "sig", "alg": "ES256", "kid": kid, "x": x, "y": y}


def _load_pem_keys(raw: bytes, where: str) -> list[Any]:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import ec

    blocks = _PEM_BLOCK.findall(raw)
    if not blocks:
        raise SystemExit(f"{where} does not contain a PEM private key")
    keys: list[Any] = []
    for block in blocks:
        try:
            key = serialization.load_pem_private_key(block, password=None)
        except Exception as e:  # noqa: BLE001 - invalid PEM / unsupported format
            raise SystemExit(f"{where} could not be parsed as a PEM private key: {e}") from None
        if not isinstance(key, ec.EllipticCurvePrivateKey) or not isinstance(key.curve, ec.SECP256R1):
            raise SystemExit(f"{where} must be an ECDSA P-256 (SECP256R1) private key")
        keys.append(key)
    return keys


def configured_audiences(environ: Mapping[str, str] | None = None) -> tuple[str, ...]:
    """Parsed ``EXUVIA_RUN_IDENTITY_AUDIENCES``; empty tuple when disabled."""
    env = os.environ if environ is None else environ
    raw = (env.get(AUDIENCES_ENV) or "").strip()
    if not raw:
        return ()
    out: list[str] = []
    seen: set[str] = set()
    for part in raw.split(","):
        aud = part.strip()
        if not aud:
            continue
        if len(aud) > MAX_AUDIENCE_LEN or any(c.isspace() or ord(c) < 32 or ord(c) == 127 for c in aud):
            raise SystemExit(f"{AUDIENCES_ENV}: invalid audience {aud!r}")
        if aud not in seen:
            seen.add(aud)
            out.append(aud)
    return tuple(out)


def configured_issuer(environ: Mapping[str, str] | None = None) -> str:
    env = os.environ if environ is None else environ
    iss = (env.get(ISSUER_ENV) or "").strip()
    if iss:
        return iss.rstrip("/")
    pub = (env.get("EXUVIA_PUBLIC_URL") or "").strip().rstrip("/")
    return pub or "exuvia"


def configured_ttl(environ: Mapping[str, str] | None = None) -> int:
    env = os.environ if environ is None else environ
    raw = (env.get(TTL_ENV) or "").strip()
    if not raw:
        return DEFAULT_TTL
    try:
        val = int(raw)
    except ValueError:
        raise SystemExit(f"{TTL_ENV} must be a whole number of seconds ({MIN_TTL}..{MAX_TTL}), not {raw!r}") from None
    if not MIN_TTL <= val <= MAX_TTL:
        raise SystemExit(f"{TTL_ENV} must be between {MIN_TTL} and {MAX_TTL} seconds, not {val}")
    return val


@dataclass(frozen=True)
class SigningKey:
    kid: str
    private_key: Any
    jwk: dict[str, Any]


class RunIdentityIssuer:
    """Signs per-attempt run identity assertions (ES256 JWTs) on the hub."""

    def __init__(
        self,
        *,
        audiences: tuple[str, ...],
        issuer: str,
        ttl: int,
        keys: list[SigningKey],
        key_source: str = "configured",
    ):
        if not audiences:
            raise ValueError("at least one audience is required")
        if not keys:
            raise ValueError("at least one signing key is required")
        self.audiences = audiences
        self.issuer = issuer
        self.ttl = ttl
        self._keys = tuple(keys)
        self.key_source = key_source

    @property
    def active_key(self) -> SigningKey:
        return self._keys[0]

    @property
    def key_ids(self) -> tuple[str, ...]:
        """Public JWK ``kid`` values in JWKS order (first signs new assertions)."""
        return tuple(k.kid for k in self._keys)

    def jwks(self) -> dict[str, Any]:
        """Public JWK Set (never contains private key material)."""
        return {"issuer": self.issuer, "keys": [dict(k.jwk) for k in self._keys]}

    def describe(self) -> dict[str, Any]:
        return {
            "enabled": True,
            "issuer": self.issuer,
            "audiences": list(self.audiences),
            "ttl": self.ttl,
            "jwks_path": JWKS_WELL_KNOWN_PATH,
        }

    def mint(
        self,
        *,
        user: Any,
        project: str,
        node: str,
        run_id: str,
        attempt: int,
        trigger: str,
        delegated: bool,
        audience: str,
        project_instance: str | None = None,
        jti: str | None = None,
        now: float | None = None,
    ) -> str:
        """Mint one short-lived ES256 JWT scoped to ``audience`` for this run attempt."""
        from cryptography.hazmat.primitives import hashes
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature

        if audience not in self.audiences:
            raise ValueError(f"audience {audience!r} is not configured")
        iat = int(time.time() if now is None else now)
        key = self.active_key
        header = {"alg": "ES256", "typ": "JWT", "kid": key.kid}
        payload: dict[str, Any] = {
            "iss": self.issuer,
            "sub": user.id,
            "aud": audience,
            "iat": iat,
            "nbf": iat,
            "exp": iat + self.ttl,
            "jti": jti or secrets.token_hex(16),
            "user": {"id": user.id, "name": user.name, "email": user.email},
            "project": project,
            "node": node,
            "run_id": run_id,
            "attempt": int(attempt),
            "trigger": trigger,
            "delegated": bool(delegated),
            "authorized_by_user": user.id if delegated else None,
        }
        if project_instance:
            payload["project_instance"] = project_instance
        signing_input = (
            _b64u(json.dumps(header, separators=(",", ":"), sort_keys=True).encode("utf-8"))
            + "."
            + _b64u(json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8"))
        )
        der_sig = key.private_key.sign(signing_input.encode("ascii"), ec.ECDSA(hashes.SHA256()))
        r, s = decode_dss_signature(der_sig)
        raw_sig = r.to_bytes(32, "big") + s.to_bytes(32, "big")
        return f"{signing_input}.{_b64u(raw_sig)}"

    def verify(
        self,
        token: str,
        *,
        audience: str,
        now: float | None = None,
        leeway: float = 0.0,
    ) -> dict[str, Any]:
        """Verify a token signed by this issuer against ``audience``."""
        return verify_token(token, self.jwks(), audience=audience, issuer=self.issuer, now=now, leeway=leeway)


def _ensure_key_file(path: Path) -> bytes:
    """Read or atomically create a mode-0600 P-256 signing key file.

    Writes the complete PEM to a mode-0600 temp file in the same directory
    first, then links it into place so a concurrent process never observes a
    half-written or empty key file.
    """
    if path.is_file():
        return path.read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    pem = generate_signing_key_pem().encode("ascii")
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=".run-identity-", suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with suppress(OSError):
            os.chmod(tmp, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(pem)
            f.flush()
        try:
            os.link(tmp, path)
            return pem
        except FileExistsError:
            return path.read_bytes()
        except OSError:
            # Filesystems without hard links: atomic rename (still mode 0600 and complete).
            os.replace(tmp, path)
            return path.read_bytes()
    finally:
        with suppress(OSError):
            tmp.unlink(missing_ok=True)


def _load_env_keys(environ: Mapping[str, str] | None = None) -> tuple[str, list[Any] | None]:
    """Load explicitly configured PEM private keys from env, or ``("generated", None)``."""
    env = os.environ if environ is None else environ
    raw_pem = (env.get(KEY_ENV) or "").strip()
    key_file = (env.get(KEY_FILE_ENV) or "").strip()
    if raw_pem:
        # Support literal "\n" escapes when passed via single-line env vars.
        pem_bytes = raw_pem.replace("\\n", "\n").encode("utf-8")
        return KEY_ENV, _load_pem_keys(pem_bytes, KEY_ENV)
    if key_file:
        p = Path(key_file)
        if not p.is_file():
            raise SystemExit(f"{KEY_FILE_ENV}: file not found")
        return KEY_FILE_ENV, _load_pem_keys(p.read_bytes(), KEY_FILE_ENV)
    return "generated", None


def _dedup_signing_keys(priv_keys: list[Any]) -> list[SigningKey]:
    out: list[SigningKey] = []
    seen: set[str] = set()
    for pk in priv_keys:
        jwk = _public_jwk(pk)
        if jwk["kid"] not in seen:
            seen.add(jwk["kid"])
            out.append(SigningKey(kid=jwk["kid"], private_key=pk, jwk=jwk))
    return out


def public_key_ids_from_env(environ: Mapping[str, str] | None = None) -> tuple[str, tuple[str, ...]]:
    """Return ``(key_source, kids)`` from env without exposing private keys.

    ``key_source`` is ``EXUVIA_RUN_IDENTITY_KEY``, ``EXUVIA_RUN_IDENTITY_KEY_FILE``,
    or ``"generated"``. Raises :class:`SystemExit` if an explicitly configured key
    is unreadable or invalid.
    """
    key_source, priv_keys = _load_env_keys(environ)
    if priv_keys is None:
        return key_source, ()
    return key_source, tuple(k.kid for k in _dedup_signing_keys(priv_keys))


def from_env(state_dir: Path, environ: Mapping[str, str] | None = None) -> RunIdentityIssuer | None:
    """Construct a :class:`RunIdentityIssuer` when ``EXUVIA_RUN_IDENTITY_AUDIENCES``
    is configured, else ``None`` (opt-in disabled)."""
    env = os.environ if environ is None else environ
    audiences = configured_audiences(env)
    if not audiences:
        return None
    issuer = configured_issuer(env)
    ttl = configured_ttl(env)

    key_source, priv_keys = _load_env_keys(env)
    if priv_keys is None:
        key_path = Path(state_dir) / KEY_FILENAME
        priv_keys = _load_pem_keys(_ensure_key_file(key_path), str(key_path))

    return RunIdentityIssuer(
        audiences=audiences,
        issuer=issuer,
        ttl=ttl,
        keys=_dedup_signing_keys(priv_keys),
        key_source=key_source,
    )


def verify_token(
    token: str,
    jwks: Mapping[str, Any],
    *,
    audience: str,
    issuer: str | None = None,
    now: float | None = None,
    leeway: float = 0.0,
) -> dict[str, Any]:
    """Verify a hub-signed ES256 run-identity JWT against ``jwks``.

    Rejects tokens that are malformed, use an algorithm other than ``ES256``,
    have an invalid signature, have expired or are not yet valid, have a wrong
    issuer or audience, or are missing required hub claims.
    """
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    if not isinstance(token, str) or token.count(".") != 2:
        raise TokenVerificationError("token must be a compact JWT (3 segments)")
    if not audience or not isinstance(audience, str):
        raise TokenVerificationError("expected audience must be a non-empty string")

    h_seg, p_seg, s_seg = token.split(".")
    try:
        header = json.loads(_unb64u(h_seg))
        payload = json.loads(_unb64u(p_seg))
    except (ValueError, UnicodeDecodeError) as e:
        raise TokenVerificationError("malformed JWT JSON") from e
    if not isinstance(header, dict) or not isinstance(payload, dict):
        raise TokenVerificationError("malformed JWT object")
    if header.get("alg") != "ES256":
        raise TokenVerificationError(f"unsupported algorithm {header.get('alg')!r}; expected 'ES256'")

    sig = _unb64u(s_seg)
    if len(sig) != 64:
        raise TokenVerificationError("invalid ES256 signature length")
    r = int.from_bytes(sig[:32], "big")
    s = int.from_bytes(sig[32:], "big")
    der_sig = encode_dss_signature(r, s)

    kid = header.get("kid")
    candidates = [k for k in (jwks.get("keys") or []) if isinstance(k, dict) and k.get("kty") == "EC" and k.get("crv") == "P-256"]
    if kid is not None:
        candidates = [k for k in candidates if k.get("kid") == kid]
    if not candidates:
        raise TokenVerificationError("no matching signing key in JWKS")

    signing_input = f"{h_seg}.{p_seg}".encode("ascii")
    verified = False
    for jwk in candidates:
        try:
            pub = ec.EllipticCurvePublicNumbers(
                _b64u_to_int(jwk.get("x")), _b64u_to_int(jwk.get("y")), ec.SECP256R1()
            ).public_key()
            pub.verify(der_sig, signing_input, ec.ECDSA(hashes.SHA256()))
            verified = True
            break
        except (InvalidSignature, TokenVerificationError, ValueError):
            continue
    if not verified:
        raise TokenVerificationError("invalid token signature")

    for field in _REQUIRED_CLAIMS:
        if field not in payload or payload[field] is None or payload[field] == "":
            raise TokenVerificationError(f"missing required claim {field!r}")

    if issuer is not None and payload["iss"] != issuer:
        raise TokenVerificationError(f"issuer mismatch: expected {issuer!r}, got {payload['iss']!r}")
    if payload["aud"] != audience:
        raise TokenVerificationError(f"audience mismatch: expected {audience!r}, got {payload['aud']!r}")

    ts = time.time() if now is None else now
    exp = payload["exp"]
    nbf = payload.get("nbf", payload["iat"])
    if not _is_finite_number(exp) or not _is_finite_number(nbf):
        raise TokenVerificationError("invalid timestamp claims")
    if ts >= exp + leeway:
        raise TokenVerificationError("token has expired")
    if ts + leeway < nbf:
        raise TokenVerificationError("token is not yet valid")
    attempt = payload["attempt"]
    if isinstance(attempt, bool) or not isinstance(attempt, int) or attempt < 1:
        raise TokenVerificationError("invalid attempt claim")

    return payload


# -- Stable project instance IDs (#585) --------------------------------------
class ProjectInstanceStore(HubRecordStore):
    """Opaque, hub-managed ID per project instance (#585).

    Kept in the hub database (SQLite or Postgres), outside editable project
    files and archives, so deleting and recreating a project under the same
    route ID (or forking/importing/restoring an archive) always yields a fresh
    ``project_instance`` while restarts, evictions, and renames keep it stable.
    """

    TABLES = {
        "hub_project_instances": """create table if not exists hub_project_instances (
            scope text not null,
            project text not null,
            instance_id text not null,
            created_at double precision not null,
            primary key (scope, project),
            unique (scope, instance_id)
        )""",
    }

    def get(self, project: str) -> str | None:
        rows = self._q(
            "select instance_id from hub_project_instances where scope=? and project=?",
            (self.scope, project),
        )
        return rows[0]["instance_id"] if rows else None

    def ensure(self, project: str) -> str:
        """Return the project's instance ID, assigning one once if absent."""
        existing = self.get(project)
        if existing is not None:
            return existing
        new_id = secrets.token_hex(16)
        rows = self._q(
            "insert into hub_project_instances (scope, project, instance_id, created_at) "
            "values (?,?,?,?) on conflict (scope, project) do nothing returning instance_id",
            (self.scope, project, new_id, time.time()),
        )
        if rows:
            return rows[0]["instance_id"]
        return self.get(project) or new_id

    def rotate(self, project: str) -> str:
        """Assign a brand-new instance ID (on create, fork, import, or restore)."""
        new_id = secrets.token_hex(16)
        self._q(
            "insert into hub_project_instances (scope, project, instance_id, created_at) "
            "values (?,?,?,?) on conflict (scope, project) do update set "
            "instance_id=excluded.instance_id, created_at=excluded.created_at",
            (self.scope, project, new_id, time.time()),
        )
        return new_id

    def forget(self, project: str) -> None:
        self._q(
            "delete from hub_project_instances where scope=? and project=?",
            (self.scope, project),
        )


# -- Live attempt tracking in shared DB (#584) -------------------------------
class ActiveAttemptStore(HubRecordStore):
    """Currently executing node run attempts with minted run-identity assertions
    (#584). Backed by the hub database (SQLite or Postgres) so ``check_active=True``
    verification works across hub replicas even when the verifying replica did not
    start the run or load the project into memory."""

    ARCHIVE_TABLES = ()
    TABLES = {
        "hub_active_attempts": """create table if not exists hub_active_attempts (
            scope text not null,
            project text not null,
            run_id text not null,
            node text not null,
            attempt integer not null,
            trigger text not null,
            sub text not null,
            project_instance text not null,
            jtis text not null,
            approval_authorized_at double precision,
            approval_code_hash text,
            started_at double precision not null,
            expires_at double precision not null,
            primary key (scope, project, run_id)
        )""",
    }
    INDEXES = (
        "create index if not exists hub_active_attempts_exp on hub_active_attempts(scope, expires_at)",
    )

    def _prune(self, now: float) -> None:
        self._q("delete from hub_active_attempts where scope=? and expires_at <= ?", (self.scope, now))

    def register(self, project: str, meta: dict[str, Any], *, ttl: float, now: float | None = None) -> None:
        ts = time.time() if now is None else now
        self._prune(ts)
        exp = ts + max(float(ttl), 60.0) + 60.0
        self._q(
            "insert into hub_active_attempts "
            "(scope, project, run_id, node, attempt, trigger, sub, project_instance, jtis, "
            "approval_authorized_at, approval_code_hash, started_at, expires_at) "
            "values (?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "on conflict (scope, project, run_id) do update set "
            "node=excluded.node, attempt=excluded.attempt, trigger=excluded.trigger, sub=excluded.sub, "
            "project_instance=excluded.project_instance, jtis=excluded.jtis, "
            "approval_authorized_at=excluded.approval_authorized_at, "
            "approval_code_hash=excluded.approval_code_hash, "
            "started_at=excluded.started_at, expires_at=excluded.expires_at",
            (
                self.scope,
                project,
                meta["run_id"],
                meta["node"],
                int(meta["attempt"]),
                meta["trigger"],
                meta["sub"],
                meta["project_instance"],
                json.dumps(meta["jtis_by_aud"], sort_keys=True),
                meta.get("approval_authorized_at"),
                meta.get("approval_code_hash"),
                ts,
                exp,
            ),
        )

    def clear(self, project: str, run_id: str, *, attempt: int | None = None) -> None:
        if attempt is None:
            self._q(
                "delete from hub_active_attempts where scope=? and project=? and run_id=?",
                (self.scope, project, run_id),
            )
        else:
            self._q(
                "delete from hub_active_attempts where scope=? and project=? and run_id=? and attempt=?",
                (self.scope, project, run_id, int(attempt)),
            )

    def get(self, project: str, run_id: str, *, now: float | None = None) -> dict[str, Any] | None:
        ts = time.time() if now is None else now
        rows = self._q(
            "select run_id, node, attempt, trigger, sub, project_instance, jtis, "
            "approval_authorized_at, approval_code_hash, started_at, expires_at "
            "from hub_active_attempts where scope=? and project=? and run_id=? and expires_at > ?",
            (self.scope, project, run_id, ts),
        )
        if not rows:
            return None
        r = rows[0]
        return {
            "run_id": r["run_id"],
            "node": r["node"],
            "attempt": int(r["attempt"]),
            "trigger": r["trigger"],
            "sub": r["sub"],
            "project_instance": r["project_instance"],
            "jtis_by_aud": json.loads(r["jtis"]) if isinstance(r["jtis"], str) else (r["jtis"] or {}),
            "approval_authorized_at": r["approval_authorized_at"],
            "approval_code_hash": r["approval_code_hash"],
            "started_at": r["started_at"],
            "expires_at": r["expires_at"],
        }

    def active_run_ids(self, project: str, *, now: float | None = None) -> set[str]:
        ts = time.time() if now is None else now
        rows = self._q(
            "select run_id from hub_active_attempts where scope=? and project=? and expires_at > ?",
            (self.scope, project, ts),
        )
        return {str(r["run_id"]) for r in rows if r.get("run_id")}

    def forget_project(self, project: str) -> None:
        self._q("delete from hub_active_attempts where scope=? and project=?", (self.scope, project))


# -- User-confirmed project identity handoffs (#587) -------------------------
HANDOFF_TTL = 120.0
MAX_HANDOFF_TTL = 300.0


def _hash_code(code: str) -> str:
    return hashlib.sha256(code.encode("utf-8")).hexdigest()


class HandoffStore(HubRecordStore):
    """Short-lived, single-use handoff codes linking a confirmed browser user
    and project instance to a registered host connection page (#587).

    Only the SHA-256 hash of each handoff code is stored. Codes are never
    reusable and expire quickly (default 120s).
    """

    ARCHIVE_TABLES = ()
    TABLES = {
        "hub_identity_handoffs": """create table if not exists hub_identity_handoffs (
            scope text not null,
            code_hash text not null,
            tx text not null,
            audience text not null,
            destination_origin text not null,
            callback_url text not null,
            action text not null,
            sub text not null,
            user_name text not null,
            user_email text,
            project text not null,
            project_instance text not null,
            confirmed_at double precision not null,
            expires_at double precision not null,
            used_at double precision,
            primary key (scope, code_hash)
        )""",
    }
    INDEXES = (
        "create index if not exists hub_handoffs_exp on hub_identity_handoffs(scope, expires_at)",
    )

    def _prune(self, now: float) -> None:
        # Keep recently-used / recently-expired rows briefly so replay vs unknown is distinguishable,
        # and sweep rows older than 1 hour.
        self._q("delete from hub_identity_handoffs where scope=? and expires_at < ?", (self.scope, now - 3600.0))

    def create(
        self,
        *,
        audience: str,
        destination_origin: str,
        callback_url: str,
        action: str,
        sub: str,
        user_name: str,
        user_email: str | None,
        project: str,
        project_instance: str,
        tx: str | None = None,
        ttl: float = HANDOFF_TTL,
        now: float | None = None,
    ) -> tuple[str, str, float]:
        """Mint one single-use handoff code and transaction nonce.

        Returns ``(code, tx, expires_at)``.
        """
        ts = time.time() if now is None else now
        self._prune(ts)
        code = "hd_" + secrets.token_urlsafe(32)
        tx_val = (tx or "").strip() or secrets.token_urlsafe(24)
        exp = ts + max(5.0, min(float(ttl), MAX_HANDOFF_TTL))
        self._q(
            "insert into hub_identity_handoffs "
            "(scope, code_hash, tx, audience, destination_origin, callback_url, action, "
            "sub, user_name, user_email, project, project_instance, confirmed_at, expires_at, used_at) "
            "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,null)",
            (
                self.scope, _hash_code(code), tx_val, audience, destination_origin, callback_url,
                action, sub, user_name, user_email, project, project_instance, ts, exp,
            ),
        )
        return code, tx_val, exp

    def consume(
        self,
        *,
        code: str,
        audience: str,
        callback_url: str | None = None,
        destination_origin: str | None = None,
        tx: str | None = None,
        project: str | None = None,
        project_instance: str | None = None,
        now: float | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        """Atomically validate and consume a handoff code.

        Returns ``(record, "ok")`` on success, or ``(None, reason_code)``.
        """
        if not isinstance(code, str) or not code.strip():
            return None, "missing_code"
        ts = time.time() if now is None else now
        ch = _hash_code(code.strip())
        with self.db.transaction():
            rows = self._q(
                "select code_hash, tx, audience, destination_origin, callback_url, action, "
                "sub, user_name, user_email, project, project_instance, confirmed_at, expires_at, used_at "
                "from hub_identity_handoffs where scope=? and code_hash=?",
                (self.scope, ch),
            )
            if not rows:
                return None, "unknown_handoff"
            rec = rows[0]
            if rec["used_at"] is not None:
                return None, "handoff_replayed"
            if ts >= rec["expires_at"]:
                return None, "handoff_expired"
            if rec["audience"] != audience:
                return None, "audience_mismatch"
            if callback_url is not None and rec["callback_url"] != callback_url:
                return None, "destination_mismatch"
            if destination_origin is not None and rec["destination_origin"] != destination_origin:
                return None, "destination_mismatch"
            if not tx or not hmac.compare_digest(rec["tx"], tx):
                return None, "transaction_mismatch"
            if project is not None and rec["project"] != project:
                return None, "project_mismatch"
            if project_instance is not None and rec["project_instance"] != project_instance:
                return None, "project_mismatch"
            updated = self._q(
                "update hub_identity_handoffs set used_at=? where scope=? and code_hash=? and used_at is null returning code_hash",
                (ts, self.scope, ch),
            )
            if not updated:
                return None, "handoff_replayed"
        return rec, "ok"
