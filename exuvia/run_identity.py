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
disabled since the proof was minted).
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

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

JWKS_WELL_KNOWN_PATH = "/.well-known/jwks.json"
JWKS_API_PATH = "/api/identity/jwks"
VERIFY_PATH = "/api/identity/verify"
PUBLIC_PATHS = frozenset({JWKS_WELL_KNOWN_PATH, JWKS_API_PATH, VERIFY_PATH})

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
            "jti": secrets.token_hex(16),
            "user": {"id": user.id, "name": user.name, "email": user.email},
            "project": project,
            "node": node,
            "run_id": run_id,
            "attempt": int(attempt),
            "trigger": trigger,
            "delegated": bool(delegated),
            "authorized_by_user": user.id if delegated else None,
        }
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
    """Read or atomically create a mode-0600 P-256 signing key file."""
    if path.is_file():
        return path.read_bytes()
    path.parent.mkdir(parents=True, exist_ok=True)
    pem = generate_signing_key_pem().encode("ascii")
    try:
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        return path.read_bytes()
    with os.fdopen(fd, "wb") as f:
        f.write(pem)
    return pem


def public_key_ids_from_env(environ: Mapping[str, str] | None = None) -> tuple[str, tuple[str, ...]]:
    """Return ``(key_source, kids)`` from env without exposing private keys.

    ``key_source`` is ``EXUVIA_RUN_IDENTITY_KEY``, ``EXUVIA_RUN_IDENTITY_KEY_FILE``,
    or ``"generated"``. Raises :class:`SystemExit` if an explicitly configured key
    is unreadable or invalid.
    """
    env = os.environ if environ is None else environ
    raw_pem = (env.get(KEY_ENV) or "").strip()
    key_file = (env.get(KEY_FILE_ENV) or "").strip()
    if raw_pem:
        pem_bytes = raw_pem.replace("\\n", "\n").encode("utf-8")
        priv_keys = _load_pem_keys(pem_bytes, KEY_ENV)
        return KEY_ENV, tuple(_public_jwk(pk)["kid"] for pk in priv_keys)
    if key_file:
        p = Path(key_file)
        if not p.is_file():
            raise SystemExit(f"{KEY_FILE_ENV}: file not found")
        priv_keys = _load_pem_keys(p.read_bytes(), KEY_FILE_ENV)
        return KEY_FILE_ENV, tuple(_public_jwk(pk)["kid"] for pk in priv_keys)
    return "generated", ()


def from_env(state_dir: Path, environ: Mapping[str, str] | None = None) -> RunIdentityIssuer | None:
    """Construct a :class:`RunIdentityIssuer` when ``EXUVIA_RUN_IDENTITY_AUDIENCES``
    is configured, else ``None`` (opt-in disabled)."""
    env = os.environ if environ is None else environ
    audiences = configured_audiences(env)
    if not audiences:
        return None
    issuer = configured_issuer(env)
    ttl = configured_ttl(env)

    raw_pem = (env.get(KEY_ENV) or "").strip()
    key_file = (env.get(KEY_FILE_ENV) or "").strip()
    if raw_pem:
        # Support literal "\n" escapes when passed via single-line env vars.
        pem_bytes = raw_pem.replace("\\n", "\n").encode("utf-8")
        priv_keys = _load_pem_keys(pem_bytes, KEY_ENV)
        key_source = KEY_ENV
    elif key_file:
        p = Path(key_file)
        if not p.is_file():
            raise SystemExit(f"{KEY_FILE_ENV}: file not found: {key_file}")
        priv_keys = _load_pem_keys(p.read_bytes(), KEY_FILE_ENV)
        key_source = KEY_FILE_ENV
    else:
        key_path = Path(state_dir) / KEY_FILENAME
        priv_keys = _load_pem_keys(_ensure_key_file(key_path), str(key_path))
        key_source = "generated"

    signing_keys = [SigningKey(kid=jwk["kid"], private_key=pk, jwk=jwk) for pk in priv_keys for jwk in (_public_jwk(pk),)]
    return RunIdentityIssuer(audiences=audiences, issuer=issuer, ttl=ttl, keys=signing_keys, key_source=key_source)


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
    if not isinstance(exp, (int, float)) or not isinstance(nbf, (int, float)):
        raise TokenVerificationError("invalid timestamp claims")
    if ts >= exp + leeway:
        raise TokenVerificationError("token has expired")
    if ts + leeway < nbf:
        raise TokenVerificationError("token is not yet valid")
    if not isinstance(payload["attempt"], int) or payload["attempt"] < 1:
        raise TokenVerificationError("invalid attempt claim")

    return payload
