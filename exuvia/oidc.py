"""EXUVIA_AUTH=oidc: exuvia signs browsers in itself, through an OpenID
Connect provider (Keycloak, Entra ID, Okta, Authentik, ...), with no sign-in
proxy in front (README, "Sign-in with OIDC").

* **Settings** (``oidc_config``): ``EXUVIA_OIDC_ISSUER``,
  ``EXUVIA_OIDC_CLIENT_ID``, ``EXUVIA_OIDC_CLIENT_SECRET`` (a confidential
  client; without it a public client, which PKCE alone protects),
  ``EXUVIA_OIDC_SCOPES``, ``EXUVIA_OIDC_USERNAME_CLAIM``,
  ``EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL`` and ``EXUVIA_OIDC_SESSION_HOURS``,
  with ``EXUVIA_PUBLIC_URL``, which the redirect URI is built from, and the
  rules below. A bad
  one stops the server when it starts. The issuer is kept exactly as
  given, a trailing slash included, since the provider's own must match it.
* **The provider** (``Provider``): its discovery document and keys, fetched
  through ``nethttp`` (the system trust store, so a company CA works) and
  kept for an hour; the keys are fetched again when a token names a key
  they don't have.
* **Sign-in**: the authorization code flow with PKCE (S256), ``state`` and
  ``nonce``. The ID token's signature (RS*, PS*, ES*; never ``none`` or a
  shared-secret HS*), issuer, audience, ``azp``, expiry and nonce are checked
  here (``verify_id_token``), with ``cryptography``.
* **Who may sign in** (``refusal``): everyone the provider lets in, or only
  people whose verified email is in ``EXUVIA_OIDC_ALLOWED_DOMAINS`` and who
  are in one of ``EXUVIA_OIDC_ALLOWED_GROUPS`` (the claim
  ``EXUVIA_OIDC_GROUPS_CLAIM`` names). ``EXUVIA_OIDC_ADMIN_GROUPS`` hands the
  admin role to the provider too (``admin_by_group``).
* **Sessions** (``SessionStore``): one row per signed-in browser, in the
  database beside the user list, so any replica answers it. The cookie
  holds a random id; only its hash is kept. A session lasts
  ``EXUVIA_OIDC_SESSION_HOURS`` from sign-in, whatever happens meanwhile,
  and ends at sign-out or when its user is disabled.
* **App hosts** (apphosts.py) are other hosts, which the hub's cookie never
  reaches: a browser there gets a cookie of that host's and is sent to the
  hub, which gives it a one-time code for that host and that browser
  (``SessionStore.issue_code``, bound to the cookie's hash), and the app's
  host turns the code into a session of its own, ended with the hub's.

The routes and the middleware that use this are in routes_auth.py.
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from typing import Any, Mapping
from urllib.parse import quote, urlencode, urlsplit

from .db import HubRecordStore
from .users import SEEN_EVERY, User, UserStore, _user, USER_COLS

# How long a sign-in may take between leaving for the provider and coming back.
LOGIN_SECONDS = 600
# How long an app host's one-time code lasts.
CODE_SECONDS = 60
# Clock skew allowed on a token's exp and iat.
LEEWAY = 60
# How long the discovery document and the keys are kept.
DISCOVERY_SECONDS = 3600
# The keys are fetched again for an unknown key id at most this often.
JWKS_REFETCH_SECONDS = 10
# Sign-ins in progress at once, at most: more is someone flooding /auth/login.
MAX_PENDING = 10_000
MAX_TOKEN = 16_384
DEFAULT_SCOPES = "openid profile email"
DEFAULT_USERNAME_CLAIM = "preferred_username"
DEFAULT_GROUPS_CLAIM = "groups"
DEFAULT_SESSION_HOURS = 12.0

# The paths the sign-in itself answers, with no session needed.
LOGIN_PATH = "/auth/login"
CALLBACK_PATH = "/auth/callback"
LOGOUT_PATH = "/auth/logout"
SIGNED_OUT_PATH = "/auth/signed-out"
APP_PATH = "/auth/app"  # on the hub's host: a one-time code for an app's host
ACCEPT_PATH = "/auth/accept"  # on an app's host: the code turned into a session
PATHS = frozenset({LOGIN_PATH, CALLBACK_PATH, LOGOUT_PATH, SIGNED_OUT_PATH, APP_PATH, ACCEPT_PATH})

_CLAIM = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
# A groups claim can be a URL: Auth0 only sends custom claims named like https://example.com/groups.
_GROUPS_CLAIM = re.compile(r"^[!-~]{1,200}$")
_DOMAIN = re.compile(r"^(?=.{1,253}$)[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+$")
_COOKIE_VALUE = re.compile(r"^[A-Za-z0-9_-]{20,100}$")
_BIND = re.compile(r"^[0-9a-f]{64}$")


class ProviderError(Exception):
    """The provider could not be reached, or answered something unusable."""


class TokenError(Exception):
    """An ID token that does not check out."""


@dataclass(frozen=True)
class OidcConfig:
    issuer: str
    client_id: str
    client_secret: str | None
    scopes: str
    username_claim: str
    require_verified_email: bool
    session_hours: float
    public_url: str  # EXUVIA_PUBLIC_URL, without a trailing slash
    allowed_domains: tuple[str, ...] = ()  # lower case; empty: any
    allowed_groups: tuple[str, ...] = ()  # exactly as the provider sends them; empty: any
    admin_groups: tuple[str, ...] = ()  # empty: exuvia's own user list says who is an admin
    groups_claim: str = DEFAULT_GROUPS_CLAIM

    @property
    def needs_groups(self) -> bool:
        return bool(self.allowed_groups or self.admin_groups)

    @property
    def redirect_uri(self) -> str:
        return self.public_url + CALLBACK_PATH

    @property
    def signed_out_uri(self) -> str:
        return self.public_url + SIGNED_OUT_PATH

    @property
    def secure(self) -> bool:
        """Whether browsers reach exuvia over https, so its cookies are Secure
        (judged by EXUVIA_PUBLIC_URL: behind an ingress the request itself is http)."""
        return self.public_url.startswith("https://")

    @property
    def session_cookie(self) -> str:
        # __Host-: a host-only cookie that no other host can set, an app's
        # host in a parent domain included (only over https).
        return "__Host-exuvia_session" if self.secure else "exuvia_session"

    @property
    def browser_cookie(self) -> str:
        return "__Host-exuvia_signin" if self.secure else "exuvia_signin"

    @property
    def app_cookie(self) -> str:
        """On an app's own host: ties the hub's one-time code to the browser that went for it."""
        return "__Host-exuvia_app_signin" if self.secure else "exuvia_app_signin"

    @property
    def cookie_attrs(self) -> dict[str, Any]:
        """What every cookie of the sign-in's is set (and deleted) with."""
        return {"httponly": True, "samesite": "lax", "secure": self.secure, "path": "/"}


def _env(name: str) -> str:
    return os.environ.get(name, "").strip()


def _names(name: str) -> tuple[str, ...]:
    """A comma-separated setting: its parts trimmed, each once."""
    return tuple(dict.fromkeys(p.strip() for p in _env(name).split(",") if p.strip()))


def _rule(name: str) -> tuple[str, ...]:
    """A rule's names. Set but naming nothing (``,``) stops the server: it
    would otherwise read as no rule, and let everyone in."""
    names = _names(name)
    if _env(name) and not names:
        raise SystemExit(f"{name} is set but names nothing: list one or more, comma-separated, or unset it")
    return names


def _http_url(value: str, what: str) -> str:
    parts = urlsplit(value)
    if parts.scheme not in ("http", "https") or not parts.hostname or parts.query or parts.fragment or " " in value:
        raise SystemExit(f"{what} must be an http(s) address like https://sso.example.com/realms/main, not {value!r}")
    return value


def oidc_config() -> OidcConfig | None:
    """The OIDC settings when ``EXUVIA_AUTH=oidc``, else None. SystemExit,
    naming the setting, when one is missing or makes no sense."""
    from .auth import mode

    if mode() != "oidc":
        return None
    # Exactly as given, a trailing slash included: discovery's issuer and the
    # tokens' iss are compared with it as they are (Auth0's ends in /).
    issuer = _env("EXUVIA_OIDC_ISSUER")
    if not issuer:
        raise SystemExit("EXUVIA_AUTH=oidc needs EXUVIA_OIDC_ISSUER, the provider's issuer URL "
                         "(Keycloak: https://sso.example.com/realms/<realm>)")
    _http_url(issuer, "EXUVIA_OIDC_ISSUER")
    client_id = _env("EXUVIA_OIDC_CLIENT_ID")
    if not client_id:
        raise SystemExit("EXUVIA_AUTH=oidc needs EXUVIA_OIDC_CLIENT_ID, the client exuvia is registered as at the provider")
    public = _env("EXUVIA_PUBLIC_URL").rstrip("/")
    if not public:
        raise SystemExit("EXUVIA_AUTH=oidc needs EXUVIA_PUBLIC_URL, the address browsers open exuvia at "
                         "(https://exuvia.example.com): the provider sends them back to <it>/auth/callback")
    _http_url(public, "EXUVIA_PUBLIC_URL")
    scopes = " ".join(_env("EXUVIA_OIDC_SCOPES").replace(",", " ").split()) or DEFAULT_SCOPES
    if "openid" not in scopes.split():
        raise SystemExit(f"EXUVIA_OIDC_SCOPES must include openid, not {scopes!r}")
    claim = _env("EXUVIA_OIDC_USERNAME_CLAIM") or DEFAULT_USERNAME_CLAIM
    if not _CLAIM.match(claim):
        raise SystemExit(f"EXUVIA_OIDC_USERNAME_CLAIM must be a claim name like preferred_username, not {claim!r}")
    verified = _env("EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL").lower() or "off"
    if verified not in ("on", "off", "true", "false", "1", "0", "yes", "no"):
        raise SystemExit(f"EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL must be on or off, not {verified!r}")
    raw_hours = _env("EXUVIA_OIDC_SESSION_HOURS")
    try:
        hours = float(raw_hours) if raw_hours else DEFAULT_SESSION_HOURS
    except ValueError:
        hours = -1.0
    if not 0 < hours <= 24 * 366:
        raise SystemExit(f"EXUVIA_OIDC_SESSION_HOURS must be a number of hours above 0, not {raw_hours!r}")
    domains = tuple(d.lower().removeprefix("@") for d in _rule("EXUVIA_OIDC_ALLOWED_DOMAINS"))
    for d in domains:
        if not _DOMAIN.match(d):
            raise SystemExit(f"EXUVIA_OIDC_ALLOWED_DOMAINS takes email domains like example.com, not {d!r}")
    groups_claim = _env("EXUVIA_OIDC_GROUPS_CLAIM") or DEFAULT_GROUPS_CLAIM
    if not _GROUPS_CLAIM.match(groups_claim):
        raise SystemExit(f"EXUVIA_OIDC_GROUPS_CLAIM must be a claim name like groups, not {groups_claim!r}")
    return OidcConfig(
        issuer=issuer, client_id=client_id, client_secret=_env("EXUVIA_OIDC_CLIENT_SECRET") or None, scopes=scopes,
        username_claim=claim, require_verified_email=verified in ("on", "true", "1", "yes"), session_hours=hours,
        public_url=public, allowed_domains=domains, allowed_groups=_rule("EXUVIA_OIDC_ALLOWED_GROUPS"),
        admin_groups=_rule("EXUVIA_OIDC_ADMIN_GROUPS"), groups_claim=groups_claim,
    )


# -- PKCE, state and the path to come back to ------------------------------------
def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def pkce_challenge(verifier: str) -> str:
    return _b64(hashlib.sha256(verifier.encode("ascii")).digest())


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def safe_next(value: str | None) -> str:
    """A path on this host to send the browser to after signing in, or ``/``:
    never another site (``//evil``, ``/\\evil``, ``https://evil``), and never
    back into the sign-in itself."""
    v = value or ""
    if (
        not v.startswith("/") or v.startswith("//") or "\\" in v or len(v) > 2048
        or any(ord(c) < 33 or ord(c) == 127 for c in v)
    ):
        return "/"
    parts = urlsplit(v)
    if parts.scheme or parts.netloc:
        return "/"
    if parts.path in PATHS and parts.path != APP_PATH:
        return "/"
    return v


def cookie_value(value: str | None) -> str | None:
    """A cookie that can be one of ours (random, URL-safe), else None."""
    return value if value and _COOKIE_VALUE.match(value) else None


def bind_of(browser: str) -> str:
    """What an app's host sends the hub to tie a one-time code to its
    browser: the hash of that browser's app cookie (the cookie stays put)."""
    return _hash(browser)


def bind_value(value: str | None) -> str | None:
    """A ``bind`` as ``bind_of`` makes it, else None."""
    return value if value and _BIND.match(value) else None


# -- ID tokens ------------------------------------------------------------------
_ALGS = {"RS256", "RS384", "RS512", "PS256", "PS384", "PS512", "ES256", "ES384", "ES512"}
_CURVES = {"ES256": ("P-256", 32), "ES384": ("P-384", 48), "ES512": ("P-521", 66)}


def _unb64(s: Any) -> bytes:
    if not isinstance(s, str) or not re.fullmatch(r"[A-Za-z0-9_-]*", s):
        raise TokenError("not base64url")
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def _uint(s: Any) -> int:
    return int.from_bytes(_unb64(s), "big")


def _hash_alg(alg: str) -> Any:
    from cryptography.hazmat.primitives import hashes

    return {"256": hashes.SHA256, "384": hashes.SHA384, "512": hashes.SHA512}[alg[2:]]()


def _public_key(jwk: Mapping[str, Any], alg: str) -> Any:
    """The key a JWK describes, for ``alg``; TokenError when it can't be."""
    from cryptography.hazmat.primitives.asymmetric import ec, rsa

    try:
        if alg[:2] in ("RS", "PS"):
            if jwk.get("kty") != "RSA":
                raise TokenError("not an RSA key")
            n, e = _uint(jwk.get("n")), _uint(jwk.get("e"))
            if n.bit_length() < 2048:
                raise TokenError("an RSA key shorter than 2048 bits")
            return rsa.RSAPublicNumbers(e, n).public_key()
        crv, _size = _CURVES[alg]
        if jwk.get("kty") != "EC" or jwk.get("crv") != crv:
            raise TokenError(f"not a {crv} key")
        curve = {"P-256": ec.SECP256R1, "P-384": ec.SECP384R1, "P-521": ec.SECP521R1}[crv]()
        return ec.EllipticCurvePublicNumbers(_uint(jwk.get("x")), _uint(jwk.get("y")), curve).public_key()
    except (ValueError, TypeError) as e:
        raise TokenError(f"an unusable key: {e}") from None


def _signature_ok(key: Any, alg: str, signature: bytes, data: bytes) -> bool:
    from cryptography.exceptions import InvalidSignature
    from cryptography.hazmat.primitives.asymmetric import ec, padding
    from cryptography.hazmat.primitives.asymmetric.utils import encode_dss_signature

    h = _hash_alg(alg)
    try:
        if alg.startswith("RS"):
            key.verify(signature, data, padding.PKCS1v15(), h)
        elif alg.startswith("PS"):
            key.verify(signature, data, padding.PSS(mgf=padding.MGF1(h), salt_length=h.digest_size), h)
        else:
            size = _CURVES[alg][1]
            if len(signature) != 2 * size:
                return False
            r, s = int.from_bytes(signature[:size], "big"), int.from_bytes(signature[size:], "big")
            key.verify(encode_dss_signature(r, s), data, ec.ECDSA(h))
    except InvalidSignature:
        return False
    return True


class UnknownKey(TokenError):
    """The token names a key the provider's key set does not have (yet)."""


def token_header(token: str) -> dict[str, Any]:
    """A JWT's header, checked for what this accepts."""
    if not isinstance(token, str) or len(token) > MAX_TOKEN or token.count(".") != 2:
        raise TokenError("not a signed JWT")
    try:
        header = json.loads(_unb64(token.split(".")[0]))
    except (ValueError, UnicodeDecodeError):
        raise TokenError("an unreadable header") from None
    if not isinstance(header, dict):
        raise TokenError("an unreadable header")
    alg = header.get("alg")
    if alg not in _ALGS:  # none, HS256 (a shared secret: anyone with the client secret could sign), ...
        raise TokenError(f"the algorithm {alg!r} is not accepted (one of {', '.join(sorted(_ALGS))})")
    if "crit" in header:
        raise TokenError("a header with critical extensions this does not know")
    return header


def verify_id_token(
    token: str, jwks: Mapping[str, Any], *, issuer: str, client_id: str, nonce: str, now: float | None = None,
) -> dict[str, Any]:
    """The claims of an ID token, once its signature (a key in ``jwks``),
    issuer, audience, ``azp``, expiry, issue time and nonce check out.
    TokenError otherwise (UnknownKey: no key in ``jwks`` has its key id)."""
    now = time.time() if now is None else now
    header = token_header(token)
    alg, kid = header["alg"], header.get("kid")
    head, body, sig = token.split(".")
    keys = [
        k for k in (jwks.get("keys") or []) if isinstance(k, dict)
        and k.get("use", "sig") == "sig" and k.get("alg", alg) == alg
        and (kid is None or k.get("kid") == kid)
    ]
    if not keys:
        raise UnknownKey(f"the provider has no {alg} key {kid!r}")
    usable: list[Any] = []
    why = TokenError(f"the provider has no usable {alg} key {kid!r}")
    for k in keys:  # without a key id, every key that fits the algorithm is tried
        try:
            usable.append(_public_key(k, alg))
        except TokenError as e:
            why = e
    if not usable:
        raise why
    signature, data = _unb64(sig), f"{head}.{body}".encode("ascii")
    if not any(_signature_ok(key, alg, signature, data) for key in usable):
        raise TokenError("the signature does not match the provider's key")
    try:
        claims = json.loads(_unb64(body))
    except (ValueError, UnicodeDecodeError):
        raise TokenError("unreadable claims") from None
    if not isinstance(claims, dict):
        raise TokenError("unreadable claims")
    if claims.get("iss") != issuer:
        raise TokenError(f"issued by {claims.get('iss')!r}, not {issuer!r}")
    aud = claims.get("aud")
    auds = [aud] if isinstance(aud, str) else aud if isinstance(aud, list) else []
    if client_id not in auds:
        raise TokenError(f"not issued to the client {client_id!r}")
    azp = claims.get("azp")
    if (azp is not None or len(auds) > 1) and azp != client_id:
        raise TokenError(f"authorized for {azp!r}, not {client_id!r}")
    exp, iat = claims.get("exp"), claims.get("iat")
    if not _number(exp) or not _number(iat):
        raise TokenError("no exp or iat")
    if exp < now - LEEWAY:
        raise TokenError("expired")
    if iat > now + LEEWAY:
        raise TokenError("issued in the future")
    got = claims.get("nonce")
    if not isinstance(got, str) or not secrets.compare_digest(got.encode(), nonce.encode()):
        raise TokenError("the nonce does not match this sign-in")
    sub = claims.get("sub")
    if not isinstance(sub, str) or not sub or len(sub) > 255:
        raise TokenError("no sub")
    return claims


def _number(v: Any) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


# -- who the claims say this is ----------------------------------------------------
def _text(value: Any) -> str | None:
    """A claim as a name: a string, trimmed, printable, at most 256 characters."""
    if isinstance(value, bool) or not isinstance(value, (str, int)):
        return None
    v = str(value).strip()
    if not v or len(v) > 256 or any(ord(c) < 32 or ord(c) == 127 for c in v):
        return None
    return v


def verified_email(claims: Mapping[str, Any]) -> str | None:
    """The email, only when the provider says it is verified."""
    if claims.get("email_verified") not in (True, "true"):
        return None
    email = _text(claims.get("email"))
    return email.lower() if email and "@" in email else None


def groups(claims: Mapping[str, Any], claim: str) -> frozenset[str] | None:
    """The groups a sign-in says it is in: the claim's strings, exactly as the
    provider sent them (a list, or one name). None: it sent no such claim."""
    value = claims.get(claim)
    if isinstance(value, str):
        return frozenset({value})
    if isinstance(value, list):
        return frozenset(v for v in value if isinstance(v, str))
    return None


def refusal(cfg: OidcConfig, claims: Mapping[str, Any]) -> str | None:
    """Why a sign-in that checked out is not let in, or None when it is.
    Every rule that is set has to pass, for the admins in EXUVIA_ADMINS too."""
    email = verified_email(claims)
    if cfg.require_verified_email and email is None:
        return ("exuvia needs a verified email address for you (EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL), "
                "and the sign-in provider gave none.")
    if cfg.allowed_domains:
        if email is None:
            return ("This hub lets in people by email domain (EXUVIA_OIDC_ALLOWED_DOMAINS), "
                    "and the sign-in provider gave no verified email address for you.")
        if email.rsplit("@", 1)[1] not in cfg.allowed_domains:
            return f"The email domain of {email} is not one this hub lets in: ask an admin."
    if cfg.allowed_groups:
        mine = groups(claims, cfg.groups_claim)
        if mine is None:
            return (f"This hub lets in people by group (EXUVIA_OIDC_ALLOWED_GROUPS), and the sign-in provider "
                    f"sent no {cfg.groups_claim} claim for you.")
        if mine.isdisjoint(cfg.allowed_groups):
            return "You are not in a group this hub lets in: ask an admin."
    return None


def admin_by_group(cfg: OidcConfig, claims: Mapping[str, Any]) -> bool | None:
    """Whether the provider's groups make this person an admin. None: no
    EXUVIA_OIDC_ADMIN_GROUPS, so the user list keeps the role it has."""
    if not cfg.admin_groups:
        return None
    return not (groups(claims, cfg.groups_claim) or frozenset()).isdisjoint(cfg.admin_groups)


def username(claims: Mapping[str, Any], claim: str) -> str:
    """The name records show: the username claim, else preferred_username,
    else the verified email, else the subject."""
    return (
        _text(claims.get(claim)) or _text(claims.get(DEFAULT_USERNAME_CLAIM)) or verified_email(claims)
        or str(claims["sub"])
    )


def link_claims(claims: Mapping[str, Any]) -> dict[str, Any]:
    """The claims a link may match: all but an email the provider has not verified."""
    out = dict(claims)
    if verified_email(claims) is None:
        out.pop("email", None)
    return out


# -- the provider ------------------------------------------------------------------
class Provider:
    """The provider's discovery document and keys, kept a while, and the
    calls to its token and userinfo endpoints."""

    def __init__(self, cfg: OidcConfig):
        self.cfg = cfg
        self._discovery: tuple[dict[str, Any], float] | None = None
        self._jwks: tuple[dict[str, Any], float] | None = None
        self._refreshed = float("-inf")  # when the keys were last fetched for an unknown key id

    def _client(self, url: str) -> Any:
        import httpx

        from .nethttp import client_options

        return httpx.AsyncClient(timeout=15, follow_redirects=False, **client_options(url))

    async def _json(self, method: str, url: str, **kw: Any) -> dict[str, Any]:
        import httpx

        try:
            async with self._client(url) as client:
                r = await client.request(method, url, **kw)
        except httpx.HTTPError as e:
            from .nethttp import proxy_hint

            raise ProviderError(f"{_where(url)} could not be reached: {type(e).__name__}.{proxy_hint(url, e)}") from None
        if r.status_code != 200:
            detail = ""
            try:
                body = r.json()
                if isinstance(body, dict) and isinstance(body.get("error"), str):
                    detail = f": {body['error'][:100]}"
            except ValueError:
                pass
            raise ProviderError(f"{_where(url)} answered {r.status_code}{detail}")
        try:
            data = r.json()
        except ValueError:
            raise ProviderError(f"{_where(url)} did not answer JSON") from None
        if not isinstance(data, dict):
            raise ProviderError(f"{_where(url)} did not answer a JSON object")
        return data

    async def discovery(self) -> dict[str, Any]:
        """``<issuer>/.well-known/openid-configuration`` (one slash between, whether
        or not the issuer ends in one), kept DISCOVERY_SECONDS
        (and longer when the provider can't be reached meanwhile)."""
        now = time.monotonic()
        if self._discovery and now - self._discovery[1] < DISCOVERY_SECONDS:
            return self._discovery[0]
        try:
            doc = await self._json("GET", self.cfg.issuer.rstrip("/") + "/.well-known/openid-configuration")
        except ProviderError:
            if self._discovery:
                return self._discovery[0]
            raise
        named = doc.get("issuer")
        if named != self.cfg.issuer:
            why = f"the provider's discovery document names the issuer {named!r}, not EXUVIA_OIDC_ISSUER ({self.cfg.issuer!r})"
            if isinstance(named, str) and named.rstrip("/") == self.cfg.issuer.rstrip("/"):
                which = "with" if named.endswith("/") else "without"
                why += f": only the trailing slash differs, so set EXUVIA_OIDC_ISSUER to exactly {named!r}, {which} it"
            raise ProviderError(why)
        for key in ("authorization_endpoint", "token_endpoint", "jwks_uri"):
            if not isinstance(doc.get(key), str) or urlsplit(doc[key]).scheme not in ("http", "https"):
                raise ProviderError(f"the provider's discovery document has no {key}")
        self._discovery = (doc, now)
        return doc

    async def jwks(self, refresh: bool = False) -> dict[str, Any]:
        """The provider's keys; ``refresh`` fetches them again (a token named
        a key they lack), at most every JWKS_REFETCH_SECONDS."""
        now = time.monotonic()
        if self._jwks and (now - self._refreshed < JWKS_REFETCH_SECONDS if refresh
                           else now - self._jwks[1] < DISCOVERY_SECONDS):
            return self._jwks[0]
        if refresh:
            self._refreshed = now
        doc = await self.discovery()
        keys = await self._json("GET", doc["jwks_uri"])
        if not isinstance(keys.get("keys"), list):
            raise ProviderError("the provider's key set has no keys")
        self._jwks = (keys, now)
        return keys

    async def authorize_url(self, state: str, nonce: str, verifier: str) -> str:
        doc = await self.discovery()
        params = urlencode({
            "response_type": "code", "client_id": self.cfg.client_id, "redirect_uri": self.cfg.redirect_uri,
            "scope": self.cfg.scopes, "state": state, "nonce": nonce,
            "code_challenge": pkce_challenge(verifier), "code_challenge_method": "S256",
        }, quote_via=quote)
        endpoint = doc["authorization_endpoint"]
        return f"{endpoint}{'&' if urlsplit(endpoint).query else '?'}{params}"

    async def exchange(self, code: str, verifier: str) -> dict[str, Any]:
        """The token endpoint's answer for an authorization code."""
        doc = await self.discovery()
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": self.cfg.redirect_uri,
                "code_verifier": verifier, "client_id": self.cfg.client_id}
        headers = {"Accept": "application/json"}
        secret = self.cfg.client_secret
        if secret:
            methods = doc.get("token_endpoint_auth_methods_supported") or ["client_secret_basic"]
            if "client_secret_basic" in methods:
                pair = f"{quote(self.cfg.client_id, safe='')}:{quote(secret, safe='')}"
                headers["Authorization"] = "Basic " + base64.b64encode(pair.encode()).decode()
            else:
                form["client_secret"] = secret
        answer = await self._json("POST", doc["token_endpoint"], data=form, headers=headers)
        if not isinstance(answer.get("id_token"), str):
            raise ProviderError("the provider's token endpoint gave no ID token (is openid in EXUVIA_OIDC_SCOPES?)")
        return answer

    async def verify(self, id_token: str, nonce: str) -> dict[str, Any]:
        """The ID token's claims, checked against the provider's keys
        (fetched again once when it names a key they lack)."""
        kw = {"issuer": self.cfg.issuer, "client_id": self.cfg.client_id, "nonce": nonce}
        try:
            return verify_id_token(id_token, await self.jwks(), **kw)
        except UnknownKey:
            return verify_id_token(id_token, await self.jwks(refresh=True), **kw)

    async def userinfo(self, access_token: str, sub: str) -> dict[str, Any]:
        """The userinfo endpoint's claims, for those the ID token lacks; {}
        when the provider has none or they are for someone else."""
        doc = await self.discovery()
        url = doc.get("userinfo_endpoint")
        if not isinstance(url, str) or not access_token:
            return {}
        try:
            info = await self._json("GET", url, headers={"Authorization": f"Bearer {access_token}", "Accept": "application/json"})
        except ProviderError:
            return {}
        return info if info.get("sub") == sub else {}

    async def end_session_url(self, id_token: str | None) -> str | None:
        """Where to send a browser that signs out, so the provider ends its
        own session too; None when it has no end_session_endpoint."""
        try:
            doc = await self.discovery()
        except ProviderError:
            return None
        endpoint = doc.get("end_session_endpoint")
        if not isinstance(endpoint, str) or urlsplit(endpoint).scheme not in ("http", "https"):
            return None
        params = {"client_id": self.cfg.client_id, "post_logout_redirect_uri": self.cfg.signed_out_uri}
        if id_token:
            params["id_token_hint"] = id_token
        return f"{endpoint}{'&' if urlsplit(endpoint).query else '?'}{urlencode(params, quote_via=quote)}"


def _where(url: str) -> str:
    """A provider URL in an error: its host and path, never a query."""
    parts = urlsplit(url)
    return f"the sign-in provider ({parts.scheme}://{parts.netloc}{parts.path})"


# -- sessions ------------------------------------------------------------------------
TABLES = {
    "user_sessions": """create table if not exists user_sessions (
    scope text not null default '',
    id text not null,            -- sha256 of the cookie; the cookie itself is never kept
    user_id text not null,
    created_at double precision not null,
    expires_at double precision not null,
    id_token text,               -- for the provider's sign-out (id_token_hint)
    parent text,                 -- an app host's session: the hub session it came from
    primary key (scope, id)
)""",
    "oidc_logins": """create table if not exists oidc_logins (
    scope text not null default '',
    id text not null,            -- sha256 of the state
    browser text not null,       -- sha256 of the browser's sign-in cookie
    verifier text not null,      -- PKCE
    nonce text not null,
    next text not null,
    created_at double precision not null,
    taken text,
    primary key (scope, id)
)""",
    "oidc_codes": """create table if not exists oidc_codes (
    scope text not null default '',
    id text not null,            -- sha256 of the code
    session text not null,       -- the hub session it is for
    app text not null,           -- the app's name: the one host it works on
    bind text not null,          -- sha256 of the app host's cookie in the browser that asked
    next text not null,
    created_at double precision not null,
    taken text,
    primary key (scope, id)
)""",
}
INDEXES = (
    "create index if not exists user_sessions_user on user_sessions(scope, user_id)",
    "create index if not exists user_sessions_parent on user_sessions(scope, parent)",
)


@dataclass(frozen=True)
class Login:
    verifier: str
    nonce: str
    next: str


class SessionStore(HubRecordStore):
    """Browser sessions, sign-ins in progress and app hosts' one-time codes,
    beside the user list (same database and scope). Not part of a hub
    export: an archive carries no sessions, and a session whose user an
    import removes no longer signs anyone in."""

    TABLES, INDEXES = TABLES, INDEXES
    ARCHIVE_WHAT = "sessions"

    def __init__(self, users: UserStore):
        super().__init__(users.db, users.scope)
        self.users = users
        self._lock = threading.Lock()
        # session hash -> ((user, expires_at), when read)
        self._seen: dict[str, tuple[tuple[User, float], float]] = {}
        users.on_change.append(self.forget)

    def forget(self) -> None:
        with self._lock:
            self._seen.clear()

    def _take(self, table: str, key: str) -> dict[str, Any] | None:
        """The row ``key`` names, once: whoever marks it first has it (two
        replicas included), and it is deleted."""
        mark = uuid.uuid4().hex
        with self.db.transaction():
            self._q(f"update {table} set taken=? where scope=? and id=? and taken is null", (mark, self.scope, key))
            rows = self._q(f"select * from {table} where scope=? and id=? and taken=?", (self.scope, key, mark))
            self._q(f"delete from {table} where scope=? and id=?", (self.scope, key))
        return rows[0] if rows else None

    # -- a sign-in in progress
    def start_login(self, browser: str, next_path: str, now: float | None = None) -> tuple[str, Login]:
        """A new sign-in for this browser (the value of its sign-in cookie):
        the ``state`` to send the provider, and what comes back with it.
        RuntimeError: too many sign-ins in progress."""
        now = time.time() if now is None else now
        state, login = secrets.token_urlsafe(32), Login(secrets.token_urlsafe(48), secrets.token_urlsafe(24), next_path)
        with self.db.transaction():
            self._q("delete from oidc_logins where scope=? and created_at<?", (self.scope, now - LOGIN_SECONDS))
            if self._q("select count(*) as n from oidc_logins where scope=?", (self.scope,))[0]["n"] >= MAX_PENDING:
                raise RuntimeError("too many sign-ins in progress: try again in a few minutes")
            self._q(
                "insert into oidc_logins (scope, id, browser, verifier, nonce, next, created_at, taken) "
                "values (?,?,?,?,?,?,?,null)",
                (self.scope, _hash(state), _hash(browser), login.verifier, login.nonce, next_path, now),
            )
        return state, login

    def finish_login(self, state: str, browser: str | None, now: float | None = None) -> Login | None:
        """The sign-in ``state`` belongs to, once, if it is this browser's and
        not too old (None otherwise)."""
        now = time.time() if now is None else now
        row = self._take("oidc_logins", _hash(state))
        if row is None or browser is None or now - row["created_at"] > LOGIN_SECONDS:
            return None
        if not secrets.compare_digest(row["browser"], _hash(browser)):
            return None
        return Login(row["verifier"], row["nonce"], row["next"])

    # -- sessions
    def create(self, user_id: str, hours: float, id_token: str | None = None, now: float | None = None) -> str:
        """A new session for this user: the cookie's value (kept only as a hash)."""
        now = time.time() if now is None else now
        raw = secrets.token_urlsafe(32)
        with self.db.transaction():
            self._q("delete from user_sessions where scope=? and expires_at<?", (self.scope, now))
            self._q(
                "insert into user_sessions (scope, id, user_id, created_at, expires_at, id_token, parent) "
                "values (?,?,?,?,?,?,null)",
                (self.scope, _hash(raw), user_id, now, now + hours * 3600, id_token),
            )
        return raw

    def lookup(self, raw: str | None, now: float | None = None) -> User | None:
        """The user a session cookie signs in (None: no such session, or it
        has expired). Answered from memory for SEEN_EVERY, like a header
        sign-in, so another replica can take that long to notice a sign-out."""
        raw = cookie_value(raw)
        if raw is None:
            return None
        now = time.time() if now is None else now
        h = _hash(raw)
        with self._lock:
            hit = self._seen.get(h)
        if hit and now - hit[1] < SEEN_EVERY:
            user, expires = hit[0]
            return user if expires > now else None
        rows = self._q(
            "select s.expires_at as expires_at, " + ", ".join(f"u.{c}" for c in USER_COLS.split(", ")) +
            " from user_sessions s join users u on u.scope=s.scope and u.id=s.user_id where s.scope=? and s.id=?",
            (self.scope, h),
        )
        if not rows or rows[0]["expires_at"] <= now:
            with self._lock:
                self._seen.pop(h, None)
            return None
        self._q("update users set last_seen=? where scope=? and id=?", (now, self.scope, rows[0]["id"]))
        user = _user(rows[0])
        with self._lock:
            self._seen[h] = ((user, rows[0]["expires_at"]), now)
        return user

    def id_token(self, raw: str | None) -> str | None:
        raw = cookie_value(raw)
        if raw is None:
            return None
        rows = self._q("select id_token from user_sessions where scope=? and id=?", (self.scope, _hash(raw)))
        return rows[0]["id_token"] if rows else None

    def end(self, raw: str | None) -> None:
        """Sign a session out, with the app hosts' sessions made from it."""
        raw = cookie_value(raw)
        if raw is None:
            return
        h = _hash(raw)
        with self.db.transaction():
            self._q("delete from user_sessions where scope=? and (id=? or parent=?)", (self.scope, h, h))
            self._q("delete from oidc_codes where scope=? and session=?", (self.scope, h))
        self.forget()

    def end_user(self, user_id: str) -> None:
        """End every session of a user (they were disabled)."""
        self._q("delete from user_sessions where scope=? and user_id=?", (self.scope, user_id))
        self.forget()

    # -- app hosts
    def issue_code(self, raw: str, app: str, bind: str, next_path: str, now: float | None = None) -> str | None:
        """A one-time code that signs the browser in on an app's host, for
        the hub session ``raw`` (None: no such session). ``bind`` (bind_of)
        ties it to the browser that went for it: only that browser's app
        cookie redeems it, so a code passed to someone else is no use."""
        now = time.time() if now is None else now
        raw_ok = cookie_value(raw)
        user = self.lookup(raw_ok, now) if raw_ok is not None else None
        if raw_ok is None or user is None or user.disabled or bind_value(bind) is None:
            return None
        code = secrets.token_urlsafe(32)
        with self.db.transaction():
            self._q("delete from oidc_codes where scope=? and created_at<?", (self.scope, now - CODE_SECONDS))
            self._q(
                "insert into oidc_codes (scope, id, session, app, bind, next, created_at, taken) "
                "values (?,?,?,?,?,?,?,null)",
                (self.scope, _hash(code), _hash(raw_ok), app, bind, next_path, now),
            )
        return code

    def redeem_code(self, code: str | None, app: str, browser: str | None,
                    now: float | None = None) -> tuple[str, str] | None:
        """A session on the app's host for a one-time code issued for it and
        for this browser (``browser``: its app cookie): the session cookie's
        value and the path to go on to. It ends when the hub session it came
        from does. None: no such code (used, expired, another app's, or
        another browser's)."""
        now = time.time() if now is None else now
        code, browser = cookie_value(code), cookie_value(browser)
        if code is None:
            return None
        row = self._take("oidc_codes", _hash(code))
        if row is None or row["app"] != app or now - row["created_at"] > CODE_SECONDS:
            return None
        if browser is None or not secrets.compare_digest(row["bind"], bind_of(browser)):
            return None
        parent = self._q(
            "select user_id, expires_at from user_sessions where scope=? and id=?", (self.scope, row["session"])
        )
        if not parent or parent[0]["expires_at"] <= now:
            return None
        raw = secrets.token_urlsafe(32)
        self._q(
            "insert into user_sessions (scope, id, user_id, created_at, expires_at, id_token, parent) "
            "values (?,?,?,?,?,null,?)",
            (self.scope, _hash(raw), parent[0]["user_id"], now, parent[0]["expires_at"], row["session"]),
        )
        return raw, row["next"]
