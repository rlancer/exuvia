"""A small OpenID Connect provider for the tests (test_oidc.py): discovery,
keys, an authorization code with PKCE turned into a signed ID token, and
userinfo, served over HTTP on this machine. Real Keycloak is tried by hand
(README, "Sign-in with OIDC")."""

from __future__ import annotations

import base64
import hashlib
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlsplit

from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import ec, padding, rsa
from cryptography.hazmat.primitives.asymmetric.utils import decode_dss_signature


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def _uint(n: int, size: int | None = None) -> str:
    return b64(n.to_bytes(size or (n.bit_length() + 7) // 8, "big"))


class Key:
    """A signing key and its JWK: RSA for RS*/PS*, EC for ES*."""

    def __init__(self, alg: str = "RS256", kid: str = "k1", bits: int = 2048):
        self.alg, self.kid = alg, kid
        if alg.startswith("ES"):
            curve = {"ES256": ec.SECP256R1(), "ES384": ec.SECP384R1(), "ES512": ec.SECP521R1()}[alg]
            self.private = ec.generate_private_key(curve)
        else:
            self.private = rsa.generate_private_key(public_exponent=65537, key_size=bits)

    def jwk(self) -> dict[str, Any]:
        pub = self.private.public_key().public_numbers()
        if self.alg.startswith("ES"):
            crv, size = {"ES256": ("P-256", 32), "ES384": ("P-384", 48), "ES512": ("P-521", 66)}[self.alg]
            return {"kty": "EC", "crv": crv, "x": _uint(pub.x, size), "y": _uint(pub.y, size), "kid": self.kid,
                    "use": "sig", "alg": self.alg}
        return {"kty": "RSA", "n": _uint(pub.n), "e": _uint(pub.e), "kid": self.kid, "use": "sig", "alg": self.alg}

    def sign(self, claims: dict[str, Any], header: dict[str, Any] | None = None) -> str:
        head = {"alg": self.alg, "typ": "JWT", "kid": self.kid, **(header or {})}
        data = f"{b64(json.dumps(head).encode())}.{b64(json.dumps(claims).encode())}".encode()
        h = {"256": hashes.SHA256(), "384": hashes.SHA384(), "512": hashes.SHA512()}[self.alg[2:]]
        if self.alg.startswith("RS"):
            sig = self.private.sign(data, padding.PKCS1v15(), h)
        elif self.alg.startswith("PS"):
            sig = self.private.sign(data, padding.PSS(mgf=padding.MGF1(h), salt_length=h.digest_size), h)
        else:
            r, s = decode_dss_signature(self.private.sign(data, ec.ECDSA(h)))
            size = {"ES256": 32, "ES384": 48, "ES512": 66}[self.alg]
            sig = r.to_bytes(size, "big") + s.to_bytes(size, "big")
        return f"{data.decode()}.{b64(sig)}"


REALM = "/realms/test"
_DEFAULT_KEY: Key | None = None


def _default_key() -> Key:
    global _DEFAULT_KEY
    if _DEFAULT_KEY is None:
        _DEFAULT_KEY = Key()
    return _DEFAULT_KEY


class FakeIdP:
    """Serves at ``self.issuer``. ``authorize(url, claims)`` plays the
    browser at the provider's sign-in page: it records what the code will
    be exchanged for and returns the code."""

    def __init__(self, client_id: str = "exuvia", client_secret: str | None = None, end_session: bool = True):
        self.client_id, self.client_secret = client_id, client_secret
        self.key = _default_key()
        self.keys = [self.key]
        self.codes: dict[str, dict[str, Any]] = {}
        self.userinfo: dict[str, Any] = {}
        self.end_session = end_session
        self.token_requests: list[dict[str, Any]] = []
        self.jwks_fetches = 0
        self.issuer_override: str | None = None
        idp = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *_a: Any) -> None:
                pass

            def _json(self, status: int, body: Any) -> None:
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self) -> None:
                path = self.path.split("?", 1)[0]  # as sent: a // in it is not folded into /
                if not path.startswith(REALM):
                    return self._json(404, {"error": "not_found"})
                path = path[len(REALM):]
                if path == "/.well-known/openid-configuration":
                    self._json(200, idp.discovery())
                elif path == "/jwks":
                    idp.jwks_fetches += 1
                    self._json(200, {"keys": [k.jwk() for k in idp.keys]})
                elif path == "/userinfo":
                    if self.headers.get("Authorization") != "Bearer at-1":
                        return self._json(401, {"error": "invalid_token"})
                    self._json(200, idp.userinfo)
                else:
                    self._json(404, {"error": "not_found"})

            def do_POST(self) -> None:
                if self.path.split("?", 1)[0] != REALM + "/token":
                    return self._json(404, {"error": "not_found"})
                form = {k: v[0] for k, v in parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode()).items()}
                idp.token_requests.append({"form": form, "authorization": self.headers.get("Authorization")})
                if idp.client_secret:
                    want = "Basic " + base64.b64encode(f"{idp.client_id}:{idp.client_secret}".encode()).decode()
                    if self.headers.get("Authorization") != want:
                        return self._json(401, {"error": "invalid_client"})
                grant = idp.codes.pop(form.get("code", ""), None)
                if grant is None:
                    return self._json(400, {"error": "invalid_grant"})
                challenge = b64(hashlib.sha256(form.get("code_verifier", "").encode()).digest())
                if challenge != grant["challenge"] or form.get("redirect_uri") != grant["redirect_uri"]:
                    return self._json(400, {"error": "invalid_grant"})
                self._json(200, {"id_token": grant["id_token"], "access_token": "at-1", "token_type": "Bearer"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        # With a path, as Keycloak's (/realms/<realm>) and Okta's have.
        self.issuer = f"http://127.0.0.1:{self.server.server_address[1]}{REALM}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def discovery(self) -> dict[str, Any]:
        doc = {
            "issuer": self.issuer_override or self.issuer,
            "authorization_endpoint": self.issuer + "/authorize",
            "token_endpoint": self.issuer + "/token",
            "jwks_uri": self.issuer + "/jwks",
            "userinfo_endpoint": self.issuer + "/userinfo",
            "token_endpoint_auth_methods_supported": ["client_secret_basic", "client_secret_post"],
        }
        if self.end_session:
            doc["end_session_endpoint"] = self.issuer + "/logout"
        return doc

    def id_token(self, claims: dict[str, Any], nonce: str, over: dict[str, Any] | None = None) -> str:
        """Signed with the current key; ``over`` replaces claims (None: drops one)."""
        now = int(time.time())
        body = {"iss": self.issuer_override or self.issuer, "aud": self.client_id, "azp": self.client_id, "iat": now, "exp": now + 300,
                "nonce": nonce, **claims, **(over or {})}
        return self.key.sign({k: v for k, v in body.items() if v is not None})

    def authorize(self, url: str, claims: dict[str, Any], code: str = "code-1", **over: Any) -> dict[str, str]:
        """Sign in at the provider: what the browser comes back to exuvia with."""
        q = {k: v[0] for k, v in parse_qs(urlsplit(url).query).items()}
        assert url.startswith(self.issuer + "/authorize?")
        assert q["client_id"] == self.client_id and q["response_type"] == "code"
        assert q["code_challenge_method"] == "S256"
        self.codes[code] = {"challenge": q["code_challenge"], "redirect_uri": q["redirect_uri"],
                            "id_token": self.id_token(claims, q["nonce"], over)}
        return {"code": code, "state": q["state"]}

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()
