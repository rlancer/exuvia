"""EXUVIA_AUTH=oidc: exuvia signs browsers in itself through an OpenID
Connect provider (oidc.py), here a small one of the tests' own
(oidc_idp.py); README "Sign-in with OIDC"."""

import json
import os
import time
import uuid
from contextlib import nullcontext
from urllib.parse import parse_qs, urlsplit

import pytest
from fastapi.testclient import TestClient
from oidc_idp import FakeIdP, Key

from exuvia import oidc, server
from exuvia.server import create_app, create_hub_app
from exuvia.users import UserStore, propose_links
from exuvia.db import SQLiteDatabase

PAGE = {"Accept": "text/html,application/xhtml+xml"}
JDOE = {"sub": "u-jdoe", "preferred_username": "jdoe", "windows_username": "CORP-jdoe",
        "email": "jdoe@example.com", "email_verified": True}
ENV = ("EXUVIA_API_TOKEN", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_ADMINS", "EXUVIA_APPS_DOMAIN",
       "EXUVIA_OIDC_CLIENT_SECRET", "EXUVIA_OIDC_SCOPES", "EXUVIA_OIDC_USERNAME_CLAIM",
       "EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL", "EXUVIA_OIDC_SESSION_HOURS", "EXUVIA_TOKENS", "EXUVIA_SHARING",
       "EXUVIA_OIDC_ALLOWED_DOMAINS", "EXUVIA_OIDC_ALLOWED_GROUPS", "EXUVIA_OIDC_ADMIN_GROUPS", "EXUVIA_OIDC_GROUPS_CLAIM")


@pytest.fixture
def idp(monkeypatch, tmp_path):
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    provider = FakeIdP()
    monkeypatch.setenv("EXUVIA_AUTH", "oidc")
    monkeypatch.setenv("EXUVIA_OIDC_ISSUER", provider.issuer)
    monkeypatch.setenv("EXUVIA_OIDC_CLIENT_ID", "exuvia")
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "http://testserver")
    static = tmp_path / "static"
    (static / "assets").mkdir(parents=True)
    (static / "index.html").write_text("<!doctype html><title>workbench</title>", encoding="utf-8")
    monkeypatch.setattr(server, "STATIC", static)
    yield provider
    provider.close()


def sign_in(client, idp, claims=JDOE, path="/", host=None, **over):
    """Open ``path`` in a browser with no session and sign in at the
    provider: the answer exuvia's callback gives (a redirect back)."""
    hdrs = {**PAGE, **({"Host": host} if host else {})}
    r = client.get(path, headers=hdrs, follow_redirects=False)
    assert r.status_code == 302 and r.headers["location"].startswith("/auth/login?"), (r.status_code, r.text)
    r = client.get(r.headers["location"], headers=hdrs, follow_redirects=False)
    assert r.status_code == 302, r.text
    back = idp.authorize(r.headers["location"], claims, **over)
    return client.get("/auth/callback", params=back, headers=hdrs, follow_redirects=False)


def me(client, **kw):
    return client.get("/api/me", **kw)


# -- settings ------------------------------------------------------------------------
@pytest.mark.parametrize(("name", "value", "says"), [
    ("EXUVIA_OIDC_ISSUER", "", "EXUVIA_OIDC_ISSUER"),
    ("EXUVIA_OIDC_ISSUER", "sso.example.com", "EXUVIA_OIDC_ISSUER"),
    ("EXUVIA_OIDC_CLIENT_ID", "", "EXUVIA_OIDC_CLIENT_ID"),
    ("EXUVIA_PUBLIC_URL", "", "EXUVIA_PUBLIC_URL"),
    ("EXUVIA_PUBLIC_URL", "exuvia.example.com", "EXUVIA_PUBLIC_URL"),
    ("EXUVIA_OIDC_SCOPES", "profile email", "openid"),
    ("EXUVIA_OIDC_USERNAME_CLAIM", "user name", "EXUVIA_OIDC_USERNAME_CLAIM"),
    ("EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL", "maybe", "EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL"),
    ("EXUVIA_OIDC_SESSION_HOURS", "0", "EXUVIA_OIDC_SESSION_HOURS"),
    ("EXUVIA_OIDC_SESSION_HOURS", "soon", "EXUVIA_OIDC_SESSION_HOURS"),
    ("EXUVIA_OIDC_ALLOWED_DOMAINS", "example", "EXUVIA_OIDC_ALLOWED_DOMAINS"),
    ("EXUVIA_OIDC_ALLOWED_DOMAINS", "*.example.com", "EXUVIA_OIDC_ALLOWED_DOMAINS"),
    ("EXUVIA_OIDC_ALLOWED_DOMAINS", ",", "EXUVIA_OIDC_ALLOWED_DOMAINS"),  # a rule that names nothing lets nobody guess
    ("EXUVIA_OIDC_ALLOWED_GROUPS", " , ", "EXUVIA_OIDC_ALLOWED_GROUPS"),
    ("EXUVIA_OIDC_GROUPS_CLAIM", "my groups", "EXUVIA_OIDC_GROUPS_CLAIM"),
])
def test_bad_settings_stop_the_server_at_start(idp, tmp_path, monkeypatch, name, value, says):
    monkeypatch.setenv(name, value)
    with pytest.raises(SystemExit) as e:
        create_hub_app(tmp_path / "hub")
    assert says in str(e.value)


def test_the_settings_and_their_defaults(idp, monkeypatch):
    cfg = oidc.oidc_config()
    assert cfg is not None
    assert (cfg.scopes, cfg.username_claim, cfg.session_hours, cfg.require_verified_email, cfg.client_secret) == (
        "openid profile email", "preferred_username", 12.0, False, None)
    assert cfg.redirect_uri == "http://testserver/auth/callback" and not cfg.secure
    assert cfg.session_cookie == "exuvia_session"
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.example.com/")
    monkeypatch.setenv("EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL", "on")
    monkeypatch.setenv("EXUVIA_OIDC_SESSION_HOURS", "1.5")
    cfg = oidc.oidc_config()
    assert cfg.secure and cfg.session_cookie == "__Host-exuvia_session" and cfg.browser_cookie.startswith("__Host-")
    assert cfg.redirect_uri == "https://exuvia.example.com/auth/callback"
    assert cfg.require_verified_email and cfg.session_hours == 1.5


def test_the_client_secret_can_come_from_a_file(tmp_path):
    from exuvia.cli import load_secret_files

    (tmp_path / "s").write_text("s3cret\n", encoding="utf-8")
    env = {"EXUVIA_OIDC_CLIENT_SECRET_FILE": str(tmp_path / "s")}
    load_secret_files(env)
    assert env["EXUVIA_OIDC_CLIENT_SECRET"] == "s3cret"


# -- signing in ------------------------------------------------------------------------
def test_a_browser_is_sent_to_sign_in_and_back_where_it_was_going(idp, tmp_path):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        r = hub.get("/p/wf/?view=board", headers=PAGE, follow_redirects=False)
        assert r.status_code == 302
        assert r.headers["location"] == "/auth/login?next=%2Fp%2Fwf%2F%3Fview%3Dboard"
        r = hub.get(r.headers["location"], follow_redirects=False)
        assert r.status_code == 302
        q = parse_qs(urlsplit(r.headers["location"]).query)
        assert q["redirect_uri"] == ["http://testserver/auth/callback"] and q["scope"] == ["openid profile email"]
        assert q["code_challenge_method"] == ["S256"] and len(q["code_challenge"][0]) == 43
        assert len(q["state"][0]) >= 40 and len(q["nonce"][0]) >= 30
        back = idp.authorize(r.headers["location"], JDOE)
        r = hub.get("/auth/callback", params=back, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/p/wf/?view=board"
        cookie = r.headers["set-cookie"]
        assert cookie.startswith("exuvia_session=") and "HttpOnly" in cookie and "SameSite=lax" in cookie
        assert "Secure" not in cookie  # http here; https: test_the_settings_and_their_defaults
        # PKCE: the verifier went to the token endpoint, which checked it against the challenge.
        assert idp.token_requests[-1]["form"]["code_verifier"] and idp.token_requests[-1]["authorization"] is None
        who = me(hub).json()
        assert who["auth"] == "oidc"
        assert {k: who["user"][k] for k in ("user", "email", "method", "role")} == {
            "user": "jdoe", "email": "jdoe@example.com", "method": "oidc", "role": "member"}
        assert hub.get("/", headers=PAGE).text.endswith("<title>workbench</title>")
        assert hub.post("/api/projects", json={"id": "wf"}).status_code == 200
        [row] = hub.app.state.hub.users.list()
        assert row["identities"][0]["method"] == "oidc"
        assert row["identities"][0]["subject"] == f"{idp.issuer} u-jdoe"  # bound to iss + sub


def test_api_and_mcp_get_a_401_never_a_redirect(idp, tmp_path):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        for method, path in (("GET", "/api/projects"), ("GET", "/api/me"), ("POST", "/mcp"), ("POST", "/p/wf/mcp"),
                             ("GET", "/p/wf/api/project")):
            r = hub.request(method, path, headers=PAGE, follow_redirects=False)
            assert r.status_code == 401, path
            assert "open http://testserver in a browser" in r.json()["detail"], path
        # Not a page a browser opens (a script, a fetch): a 401 too.
        assert hub.get("/p/wf/", headers={"Accept": "*/*"}, follow_redirects=False).status_code == 401
        assert hub.post("/", headers=PAGE, follow_redirects=False).status_code in (401, 405)
        assert hub.get("/healthz").status_code == 200
        # A bearer that isn't one: 401 as well.
        r = hub.get("/api/projects", headers={"Authorization": "Bearer exv_" + "x" * 40})
        assert r.status_code == 401


def test_serve_signs_in_the_same_way(idp, tmp_path):
    with TestClient(create_app(tmp_path / "p")) as client:
        assert client.get("/api/project").status_code == 401
        assert sign_in(client, idp, path="/nodes/x").headers["location"] == "/nodes/x"
        assert client.get("/api/project").status_code == 200
        assert me(client).json()["user"]["user"] == "jdoe"


def test_the_way_back_is_a_path_on_this_host(idp, tmp_path):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        for bad in ("//evil.example/x", "https://evil.example/", "/\\evil.example", "/%0d%0aLocation:x", "x/y",
                    "/auth/logout", "/ok\nbad"):
            r = hub.get("/auth/login", params={"next": bad}, follow_redirects=False)
            back = idp.authorize(r.headers["location"], JDOE, code=f"c-{bad}")
            r = hub.get("/auth/callback", params=back, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"] in ("/", "/%0d%0aLocation:x"), (bad, r.headers["location"])
            hub.cookies.clear()
    assert oidc.safe_next("/p/x/?a=1#b") == "/p/x/?a=1#b"
    assert oidc.safe_next("/auth/app?app=x&next=/") == "/auth/app?app=x&next=/"
    assert oidc.safe_next(None) == "/" and oidc.safe_next("/ x") == "/"


def test_a_sign_in_finishes_only_once_and_only_in_the_browser_that_started_it(idp, tmp_path):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        r = hub.get("/auth/login", follow_redirects=False)
        back = idp.authorize(r.headers["location"], JDOE)
        # Someone else's browser (no sign-in cookie, or another one) can't finish it...
        with nullcontext(TestClient(hub.app)) as other:
            other.cookies.set("exuvia_signin", "o" * 43)  # a sign-in cookie of its own
            r = other.get("/auth/callback", params=back, follow_redirects=False)
            assert r.status_code == 400 and "another browser" in r.text
            assert other.get("/api/me").status_code == 401
        # ...and that used it up: the browser that started it starts again.
        r = hub.get("/auth/callback", params=back, follow_redirects=False)
        assert r.status_code == 400 and "Sign in again" in r.text
        r = hub.get("/auth/callback", params={"state": "made-up", "code": "x"}, follow_redirects=False)
        assert r.status_code == 400
        # An answer that says it is from another provider (RFC 9207's iss) is not taken.
        r = hub.get("/auth/login", follow_redirects=False)
        back = idp.authorize(r.headers["location"], JDOE, code="c-iss")
        r = hub.get("/auth/callback", params={**back, "iss": "http://evil.example"}, follow_redirects=False)
        assert r.status_code == 400 and "another sign-in provider" in r.text and "c-iss" in idp.codes  # never exchanged
        r = hub.get("/auth/login", follow_redirects=False)
        back = idp.authorize(r.headers["location"], JDOE, code="c-iss2")
        assert hub.get("/auth/callback", params={**back, "iss": idp.issuer}, follow_redirects=False).status_code == 303
        r = hub.get("/auth/callback", params={"error": "access_denied", "error_description": "Call 555 to unlock"})
        assert r.status_code == 401 and "access_denied" in r.text and "555" not in r.text
        r = hub.get("/auth/callback", params={"error": "<script>x</script>"})
        assert r.status_code == 401 and "<script>" not in r.text and "an error" in r.text


def test_the_id_token_is_checked(idp, tmp_path):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        for over, says in (
            ({"iss": "http://evil.example"}, "issued by"),
            ({"aud": "someone-else"}, "not issued to"),
            ({"aud": ["exuvia", "other"], "azp": "other"}, "authorized for"),
            ({"exp": int(time.time()) - 3600}, "expired"),
            ({"iat": int(time.time()) + 3600}, "future"),
            ({"nonce": "not-this-one"}, "nonce"),
        ):
            r = sign_in(hub, idp, **over)
            assert r.status_code == 401 and says in r.text, (over, r.text)
            assert me(hub).status_code == 401
            hub.cookies.clear()


def test_tokens_with_no_or_a_shared_secret_algorithm_are_refused():
    k = Key()
    jwks = {"keys": [k.jwk()]}
    good = k.sign({"iss": "i", "aud": "c", "exp": time.time() + 60, "iat": time.time(), "nonce": "n", "sub": "s"})
    kw = {"issuer": "i", "client_id": "c", "nonce": "n"}
    assert oidc.verify_id_token(good, jwks, **kw)["sub"] == "s"
    head, body, sig = good.split(".")
    import base64

    def header(h):
        return base64.urlsafe_b64encode(json.dumps(h).encode()).rstrip(b"=").decode()

    for alg in ("none", "HS256", "HS512", None):
        with pytest.raises(oidc.TokenError, match="not accepted"):
            oidc.verify_id_token(f"{header({'alg': alg, 'kid': 'k1'})}.{body}.{sig}", jwks, **kw)
        with pytest.raises(oidc.TokenError):
            oidc.verify_id_token(f"{header({'alg': alg})}.{body}.", jwks, **kw)
    # A changed claim breaks the signature.
    forged = base64.urlsafe_b64encode(json.dumps({**json.loads(base64.urlsafe_b64decode(body + "==")), "sub": "admin"})
                                      .encode()).rstrip(b"=").decode()
    with pytest.raises(oidc.TokenError, match="signature"):
        oidc.verify_id_token(f"{head}.{forged}.{sig}", jwks, **kw)
    # Another key, under the same key id: no.
    with pytest.raises(oidc.TokenError, match="signature"):
        oidc.verify_id_token(Key().sign(json.loads(base64.urlsafe_b64decode(body + "=="))), jwks, **kw)
    with pytest.raises(oidc.TokenError, match="critical"):
        oidc.verify_id_token(k.sign({"sub": "s"}, {"crit": ["exp"]}), jwks, **kw)
    with pytest.raises(oidc.TokenError):
        oidc.verify_id_token("a.b", jwks, **kw)


@pytest.mark.parametrize("alg", ["RS256", "RS512", "PS256", "PS384", "ES256", "ES384", "ES512"])
def test_each_signature_algorithm(alg):
    k = Key(alg)
    claims = {"iss": "i", "aud": ["c"], "exp": time.time() + 60, "iat": time.time(), "nonce": "n", "sub": "s"}
    assert oidc.verify_id_token(k.sign(claims), {"keys": [k.jwk()]}, issuer="i", client_id="c", nonce="n")["sub"] == "s"
    # Signed by one algorithm, presented as another of the same key type: no.
    other = {"RS": "PS256", "PS": "RS256", "ES": "ES256" if alg != "ES256" else "ES384"}[alg[:2]]
    head, body, sig = k.sign(claims).split(".")
    import base64

    fake = base64.urlsafe_b64encode(json.dumps({"alg": other, "kid": "k1"}).encode()).rstrip(b"=").decode()
    jwk = {**k.jwk(), "alg": other}
    with pytest.raises(oidc.TokenError):
        oidc.verify_id_token(f"{fake}.{body}.{sig}", {"keys": [jwk]}, issuer="i", client_id="c", nonce="n")


def test_a_short_rsa_key_is_refused():
    k = Key(bits=1024)
    claims = {"iss": "i", "aud": "c", "exp": time.time() + 60, "iat": time.time(), "nonce": "n", "sub": "s"}
    with pytest.raises(oidc.TokenError, match="2048"):
        oidc.verify_id_token(k.sign(claims), {"keys": [k.jwk()]}, issuer="i", client_id="c", nonce="n")


def test_keys_are_fetched_again_when_the_provider_rotates_them(idp, tmp_path):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        assert sign_in(hub, idp).status_code == 303
        assert idp.jwks_fetches == 1
        hub.cookies.clear()
        assert sign_in(hub, idp, {**JDOE, "sub": "u-2"}, code="c2").status_code == 303
        assert idp.jwks_fetches == 1  # kept
        idp.key = Key(kid="k2")  # rotated: the new key signs, the set still has the old one only
        idp.keys = [idp.key]
        hub.cookies.clear()
        assert sign_in(hub, idp, {**JDOE, "sub": "u-3"}, code="c3").status_code == 303
        assert idp.jwks_fetches == 2


def test_a_discovery_document_for_another_issuer_is_refused(idp, tmp_path):
    idp.issuer_override = "http://evil.example"
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        r = hub.get("/auth/login", follow_redirects=False)
        assert r.status_code == 502 and "evil.example" in r.text and "EXUVIA_OIDC_ISSUER" in r.text


def test_a_confidential_client_authenticates_at_the_token_endpoint(idp, tmp_path, monkeypatch):
    idp.client_secret = "s3cret"
    monkeypatch.setenv("EXUVIA_OIDC_CLIENT_SECRET", "s3cret")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        assert sign_in(hub, idp).status_code == 303
        assert idp.token_requests[-1]["authorization"].startswith("Basic ")
        assert "client_secret" not in idp.token_requests[-1]["form"]
        assert me(hub).status_code == 200
    monkeypatch.setenv("EXUVIA_OIDC_CLIENT_SECRET", "wrong")
    with TestClient(create_hub_app(tmp_path / "hub2")) as hub:
        r = sign_in(hub, idp, code="c2")
        assert r.status_code == 502 and "invalid_client" in r.text and "wrong" not in r.text


# -- who the sign-in is -----------------------------------------------------------------
def test_the_username_claim_names_the_person_and_falls_back(idp, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_OIDC_USERNAME_CLAIM", "windows_username")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp)
        assert me(hub).json()["user"]["id"] == "CORP-jdoe"
        hub.cookies.clear()
        sign_in(hub, idp, {"sub": "u-2", "preferred_username": "ann"}, code="c2")
        assert me(hub).json()["user"]["id"] == "ann"  # no windows_username: preferred_username
        hub.cookies.clear()
        sign_in(hub, idp, {"sub": "u-3", "email": "bo@example.com", "email_verified": True}, code="c3")
        assert me(hub).json()["user"]["id"] == "bo@example.com"
        hub.cookies.clear()
        sign_in(hub, idp, {"sub": "u-4"}, code="c4")
        assert me(hub).json()["user"]["id"] == "u-4"


def test_a_claim_only_userinfo_has_is_read_from_there(idp, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_OIDC_USERNAME_CLAIM", "windows_username")
    idp.userinfo = {"sub": "u-jdoe", "windows_username": "jdoe-from-userinfo"}
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp, {k: v for k, v in JDOE.items() if k != "windows_username"})
        assert me(hub).json()["user"]["id"] == "jdoe-from-userinfo"
    idp.userinfo = {"sub": "someone-else", "windows_username": "mallory"}  # not this person's: ignored
    with TestClient(create_hub_app(tmp_path / "hub2")) as hub:
        sign_in(hub, idp, {k: v for k, v in JDOE.items() if k != "windows_username"}, code="c2")
        assert me(hub).json()["user"]["id"] == "jdoe"


def test_an_unverified_email_is_neither_kept_nor_an_admins(idp, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_ADMINS", "boss@example.com")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp, {"sub": "u-1", "preferred_username": "eve", "email": "boss@example.com",
                           "email_verified": False})
        user = me(hub).json()["user"]
        assert user["email"] is None and user["role"] == "member"
        hub.cookies.clear()
        sign_in(hub, idp, {"sub": "u-2", "preferred_username": "boss", "email": "Boss@Example.com",
                           "email_verified": True}, code="c2")
        user = me(hub).json()["user"]
        assert user["email"] == "boss@example.com" and user["role"] == "admin"


def test_admins_by_user_name(idp, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_ADMINS", "jdoe")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp)
        assert me(hub).json()["user"]["role"] == "admin"


def test_a_verified_email_can_be_required(idp, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL", "on")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        r = sign_in(hub, idp, {**JDOE, "email_verified": False})
        assert r.status_code == 403 and "verified email" in r.text
        assert me(hub).status_code == 401
        assert sign_in(hub, idp, code="c2").status_code == 303
        assert me(hub).status_code == 200


# -- who may sign in, and who is an admin -------------------------------------------------
def test_only_people_in_an_allowed_email_domain_get_in(idp, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_OIDC_ALLOWED_DOMAINS", "Example.com, @corp.example")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        for claims, says in (
            ({"email": "jdoe@elsewhere.example"}, "email domain of jdoe@elsewhere.example is not one"),
            ({"email": "jdoe@sub.example.com"}, "is not one this hub lets in"),  # a subdomain is another domain
            ({"email": "jdoe@example.com@elsewhere.example"}, "is not one this hub lets in"),
            ({"email_verified": False}, "no verified email address"),
        ):
            r = sign_in(hub, idp, {**JDOE, **claims}, code="c-" + uuid.uuid4().hex)
            assert r.status_code == 403 and says in r.text, r.text
            assert me(hub).status_code == 401
        assert hub.app.state.hub.users.list() == []  # someone turned away leaves no account
        assert sign_in(hub, idp, {**JDOE, "email": "JDoe@Example.com"}).status_code == 303


@pytest.mark.parametrize("where", ["token", "userinfo"])
def test_only_people_in_an_allowed_group_get_in(idp, tmp_path, monkeypatch, where):
    """The groups come in the ID token, or from userinfo when it has none."""
    monkeypatch.setenv("EXUVIA_OIDC_ALLOWED_GROUPS", "/data team,analysts")
    monkeypatch.setenv("EXUVIA_OIDC_GROUPS_CLAIM", "https://example.com/groups")
    monkeypatch.setenv("EXUVIA_ADMINS", "jdoe")  # the rules hold for an admin too
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        def attempt(groups):
            sent = {} if groups is None else {"https://example.com/groups": groups}
            idp.userinfo = {"sub": "u-jdoe", **(sent if where == "userinfo" else {})}
            return sign_in(hub, idp, {**JDOE, **(sent if where == "token" else {})}, code="c-" + uuid.uuid4().hex)

        for groups, says in ((None, "sent no https://example.com/groups claim"), ([], "You are not in a group"),
                             (["Analysts", "/data"], "You are not in a group"), ({"analysts": True}, "sent no")):
            r = attempt(groups)
            assert r.status_code == 403 and says in r.text, r.text
        assert attempt("analysts").status_code == 303  # one group, not in a list
        hub.cookies.clear()
        assert attempt(["other", "/data team"]).status_code == 303


def test_a_provider_group_makes_admins_at_each_sign_in(idp, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_OIDC_ADMIN_GROUPS", "exuvia-admins")
    monkeypatch.setenv("EXUVIA_ADMINS", "root")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        def role(claims):
            hub.cookies.clear()
            assert sign_in(hub, idp, claims, code="c-" + uuid.uuid4().hex).status_code == 303
            return me(hub).json()["user"]["role"]

        assert role({**JDOE, "groups": ["staff", "exuvia-admins"]}) == "admin"
        token = hub.post("/api/me/tokens", json={}).json()["token"]

        def as_agent():
            return TestClient(hub.app).get("/api/me", headers={"Authorization": f"Bearer {token}"}).json()["user"]["role"]

        assert as_agent() == "admin"
        assert role({**JDOE, "groups": ["staff"]}) == "member"
        assert as_agent() == "member"  # their agent token loses it with the sign-in, not a minute later
        assert role({**JDOE, "groups": ["exuvia-admins"]}) == "admin"
        assert role(JDOE) == "member"  # no groups claim: in no group
        assert role({"sub": "u-root", "preferred_username": "root"}) == "admin"  # EXUVIA_ADMINS stays


def test_without_admin_groups_a_role_given_by_hand_stays(idp, tmp_path):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp)
        users = hub.app.state.hub.users
        users.update(users.list()[0]["id"], role="admin")
        hub.cookies.clear()
        sign_in(hub, idp, {**JDOE, "groups": ["staff"]}, code="c2")
        assert me(hub).json()["user"]["role"] == "admin"


def test_no_join_by_email_and_two_users_can_share_one(idp, tmp_path, monkeypatch):
    """Headers mode joins a new identity to the user with its email; OIDC
    doesn't: without a link it is a new user, though the email is the same."""
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        old = me(hub, headers={"X-Forwarded-User": "jd", "X-Forwarded-Email": "jdoe@example.com"}).json()["user"]
    monkeypatch.setenv("EXUVIA_AUTH", "oidc")
    monkeypatch.setenv("EXUVIA_ADMINS", "jdoe@example.com")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp)
        new = me(hub).json()["user"]
        assert new["uid"] != old["uid"] and new["email"] == old["email"] == "jdoe@example.com"
        users = hub.app.state.hub.users
        assert {u["email"] for u in users.list()} == {"jdoe@example.com"} and len(users.list()) == 2
        assert all(u["pinned_admin"] for u in users.list())
        # Sharing by that email finds the one seen most recently and not disabled: the OIDC user.
        assert users.by_email("jdoe@example.com").id == new["uid"]
        assert hub.post("/api/projects", json={"id": "wf"}).status_code == 200


# -- sessions -------------------------------------------------------------------------
def test_a_session_lasts_its_hours_and_no_longer(idp, tmp_path):
    db = SQLiteDatabase(tmp_path / "u.db")
    users = UserStore(db)
    sessions = oidc.SessionStore(users)
    user = users.oidc_sign_in("http://i", "s", "jdoe", None, {}, now=1000)
    raw = sessions.create(user.id, 2, "idt", now=1000)
    assert sessions.lookup(raw, now=1000 + 7199).id == user.id
    sessions.forget()
    assert sessions.lookup(raw, now=1000 + 7201) is None
    # Only a hash is kept.
    assert raw not in json.dumps(db.query("select * from user_sessions"))
    assert sessions.lookup("x" * 43) is None and sessions.lookup("../../") is None


def test_session_hours_setting(idp, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_OIDC_SESSION_HOURS", "2")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        r = sign_in(hub, idp)
        assert "Max-Age=7200" in r.headers["set-cookie"]
        [row] = hub.app.state.hub.users.db.query("select created_at, expires_at from user_sessions")
        assert row["expires_at"] - row["created_at"] == 7200


def test_a_disabled_user_is_signed_out(idp, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_ADMINS", "boss")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        boss = TestClient(hub.app)
        sign_in(hub, idp)
        sign_in(boss, idp, {"sub": "u-boss", "preferred_username": "boss"}, code="c2")
        uid = me(hub).json()["user"]["uid"]
        assert boss.patch(f"/api/users/{uid}", json={"disabled": True}).status_code == 200
        assert hub.get("/api/projects").status_code in (401, 403)
        assert hub.app.state.hub.users.db.query("select * from user_sessions where user_id=?", (uid,)) == []
        # Signing in again while disabled: turned away.
        hub.cookies.clear()
        r = sign_in(hub, idp, code="c3")
        assert r.status_code == 403 and "disabled" in r.text


def test_sign_out_ends_the_session_and_the_providers(idp, tmp_path):
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp)
        stolen = dict(hub.cookies)
        id_token = hub.app.state.hub.users.db.query("select id_token from user_sessions")[0]["id_token"]
        assert hub.get("/auth/logout").status_code == 200  # a page that asks
        assert me(hub).status_code == 200
        r = hub.post("/auth/logout", headers={"Origin": "http://evil.example"}, follow_redirects=False)
        assert r.status_code == 403 and me(hub).status_code == 200
        r = hub.post("/auth/logout", headers={"Origin": "http://testserver"}, follow_redirects=False)
        assert r.status_code == 303
        where = urlsplit(r.headers["location"])
        assert f"{where.scheme}://{where.netloc}{where.path}" == idp.issuer + "/logout"
        q = {k: v[0] for k, v in parse_qs(where.query).items()}
        assert q == {"client_id": "exuvia", "post_logout_redirect_uri": "http://testserver/auth/signed-out",
                     "id_token_hint": id_token}
        assert me(hub).status_code == 401
        # The old cookie, kept by someone, no longer works either.
        assert me(TestClient(hub.app, cookies=stolen)).status_code == 401
        # The signed-out page stays put: no redirect, a way back in.
        r = hub.get("/auth/signed-out", headers=PAGE, follow_redirects=False)
        assert r.status_code == 200 and "Sign in again" in r.text and "refresh" not in r.text.lower()
        assert "/auth/login?next=%2F" in r.text


def test_without_an_end_session_endpoint_sign_out_lands_here(idp, tmp_path):
    idp.end_session = False
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp)
        r = hub.post("/auth/logout", follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/auth/signed-out"
        assert me(hub).status_code == 401


def test_a_new_sign_in_replaces_the_browsers_old_session(idp, tmp_path):
    """Two tabs that both went to sign in: the second to come back ends the
    first one's session, so the browser has one."""
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        first = hub.get("/auth/login", follow_redirects=False)
        second = hub.get("/auth/login", follow_redirects=False)
        assert hub.get("/auth/callback", params=idp.authorize(first.headers["location"], JDOE),
                       follow_redirects=False).status_code == 303
        old = dict(hub.cookies)
        assert hub.get("/auth/callback", params=idp.authorize(second.headers["location"], JDOE, code="c2"),
                       follow_redirects=False).status_code == 303
        assert me(hub).status_code == 200 and dict(hub.cookies) != old
        assert me(TestClient(hub.app, cookies=old)).status_code == 401
        assert len(hub.app.state.hub.users.db.query("select id from user_sessions")) == 1
        # Signed in already: /auth/login goes straight on.
        r = hub.get("/auth/login", params={"next": "/p/x/"}, follow_redirects=False)
        assert r.status_code == 303 and r.headers["location"] == "/p/x/"


# -- credentials that are not a browser's ----------------------------------------------------
def test_agent_tokens_the_api_token_and_share_links_still_work(idp, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_API_TOKEN", "shared-secret-token")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp)
        assert hub.post("/api/projects", json={"id": "wf", "access": "private"}).status_code == 200
        token = hub.post("/api/me/tokens", json={"name": "laptop"}).json()["token"]
        link = hub.post("/api/projects/wf/sharing/links", json={}).json()
        with nullcontext(TestClient(hub.app)) as agent:
            r = agent.get("/p/wf/api/project", headers={"Authorization": f"Bearer {token}"})
            assert r.status_code == 200
            assert agent.get("/api/me", headers={"Authorization": f"Bearer {token}"}).json()["user"]["method"] == "token"
            r = agent.post("/mcp", headers={"Authorization": f"Bearer {token}", "Accept": "application/json, text/event-stream"},
                           json={"jsonrpc": "2.0", "id": 1, "method": "tools/list"})
            assert r.status_code == 200 and "list_projects" in r.text
            assert agent.get("/api/projects", headers={"Authorization": "Bearer shared-secret-token"}).status_code == 200
            assert agent.get("/api/projects", headers={"Authorization": "Bearer nope"}).status_code == 401
            # A browser with the API token is let in without the provider.
            r = agent.get("/?token=shared-secret-token", headers=PAGE, follow_redirects=False)
            assert r.status_code == 307 and agent.get("/", headers=PAGE, follow_redirects=False).status_code == 200
        with nullcontext(TestClient(hub.app)) as visitor:
            r = visitor.get(f"/s/{link['token']}", follow_redirects=False)
            assert r.status_code in (302, 303, 307)
            assert visitor.get("/p/wf/api/project").status_code == 200  # the link, no sign-in
            assert visitor.get("/api/projects").status_code == 401


# -- linking the users who signed in through a proxy ------------------------------------------
def header_users(tmp_path, monkeypatch, *names):
    """Users who signed in through a sign-in proxy (EXUVIA_AUTH=headers), each owning a project."""
    monkeypatch.setenv("EXUVIA_AUTH", "headers")
    monkeypatch.setenv("EXUVIA_ADMINS", "ada")
    out = {}
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        for name in names:
            h = {"X-Forwarded-User": name, "X-Forwarded-Email": f"{name.replace(chr(92), '.')}@example.com"}
            out[name] = me(hub, headers=h).json()["user"]["uid"]
            hub.post("/api/projects", json={"id": f"p-{name.split(chr(92))[-1]}", "access": "private"}, headers=h)
    return out


def test_an_admin_links_a_proxy_user_and_their_first_oidc_sign_in_keeps_their_projects(idp, tmp_path, monkeypatch):
    uids = header_users(tmp_path, monkeypatch, "ada", "jd")
    ada = {"X-Forwarded-User": "ada"}
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        # Made while still on the proxy: an admin's.
        assert hub.post(f"/api/users/{uids['jd']}/links", json={"claim": "windows_username", "value": "CORP-JDoe"},
                        headers=ada).status_code == 201
        assert hub.post(f"/api/users/{uids['jd']}/links", json={"claim": "x", "value": "y"},
                        headers={"X-Forwarded-User": "jd"}).status_code == 403
    monkeypatch.setenv("EXUVIA_AUTH", "oidc")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp)  # windows_username: CORP-jdoe, any case
        who = me(hub).json()["user"]
        assert who["uid"] == uids["jd"] and who["user"] == "jdoe"
        assert hub.get("/p/p-jd/api/project").status_code == 200  # theirs still
        assert hub.get("/p/p-ada/api/project").status_code == 403  # not someone else's
        users = hub.app.state.hub.users
        assert users.links() == []  # used up
        [row] = [u for u in users.list() if u["id"] == uids["jd"]]
        assert {i["method"] for i in row["identities"]} == {"headers", "oidc"}
        # The next sign-in of the same OIDC identity is the same user; another identity with that claim is not.
        hub.cookies.clear()
        sign_in(hub, idp, code="c2")
        assert me(hub).json()["user"]["uid"] == uids["jd"]
        hub.cookies.clear()
        sign_in(hub, idp, {**JDOE, "sub": "u-other"}, code="c3")
        assert me(hub).json()["user"]["uid"] != uids["jd"]


def test_links_that_match_two_users_refuse_the_sign_in(idp, tmp_path, monkeypatch):
    uids = header_users(tmp_path, monkeypatch, "ada", "jd", "jd2")
    monkeypatch.setenv("EXUVIA_AUTH", "oidc")
    monkeypatch.setenv("EXUVIA_API_TOKEN", "op-token")
    op = {"Authorization": "Bearer op-token"}
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        assert hub.post(f"/api/users/{uids['jd']}/links", json={"claim": "preferred_username", "value": "jdoe"},
                        headers=op).status_code == 201
        assert hub.post(f"/api/users/{uids['jd2']}/links", json={"claim": "windows_username", "value": "corp-jdoe"},
                        headers=op).status_code == 201
        r = sign_in(hub, idp)
        assert r.status_code == 403 and "more than one" in r.text
        assert len(hub.get("/api/users/links", headers=op).json()["links"]) == 2  # nothing used up


def test_the_link_routes(idp, tmp_path, monkeypatch):
    uids = header_users(tmp_path, monkeypatch, "ada", "jd", "kim")
    ada = {"X-Forwarded-User": "ada"}
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        url = f"/api/users/{uids['jd']}/links"
        assert hub.post(url, json={"claim": "preferred_username", "value": " JDoe "}, headers=ada).json() == {
            "user_id": uids["jd"], "claim": "preferred_username", "value": "jdoe"}
        assert hub.post(url, json={"claim": "preferred_username", "value": "jdoe"}, headers=ada).status_code == 201
        r = hub.post(f"/api/users/{uids['kim']}/links", json={"claim": "preferred_username", "value": "jdoe"}, headers=ada)
        assert r.status_code == 409
        assert hub.post(url, json={"claim": "bad claim", "value": "x"}, headers=ada).status_code == 400
        assert hub.post(url, json={"claim": "c", "value": ""}, headers=ada).status_code == 400
        assert hub.post("/api/users/nobody/links", json={"claim": "c", "value": "x"}, headers=ada).status_code == 404
        [link] = hub.get("/api/users/links", headers=ada).json()["links"]
        assert link["user_id"] == uids["jd"] and link["created_by"] == uids["ada"]
        [jd] = [u for u in hub.get("/api/users", headers=ada).json()["users"] if u["id"] == uids["jd"]]
        assert [(r["claim"], r["value"]) for r in jd["links"]] == [("preferred_username", "jdoe")]
        assert hub.get("/api/users/links", headers={"X-Forwarded-User": "kim"}).status_code == 403
        assert hub.delete(url, params={"claim": "preferred_username", "value": "JDOE"}, headers=ada).status_code == 200
        assert hub.delete(url, params={"claim": "preferred_username", "value": "jdoe"}, headers=ada).status_code == 404
        # The links travel in a hub export, as the user list does.
        hub.post(url, json={"claim": "preferred_username", "value": "jdoe"}, headers=ada)
        blob = hub.get("/api/hub/export", headers=ada)
        assert blob.status_code == 200
    with TestClient(create_hub_app(tmp_path / "hub2")) as other:
        assert other.post("/api/hub/import", content=blob.content, headers=ada).status_code == 200
        assert [r["value"] for r in other.app.state.hub.users.links()] == ["jdoe"]


def test_the_cli_proposes_links_and_writes_them_only_when_asked(idp, tmp_path, monkeypatch, capsys):
    uids = header_users(tmp_path, monkeypatch, "ada", "CORP\\jd", "CORP\\kim", "OTHER\\kim")
    from exuvia import cli

    def run(*args):
        monkeypatch.setattr("sys.argv", ["exuvia", "users", "link-oidc", str(tmp_path / "hub"), *args])
        cli.main()
        return capsys.readouterr().out

    out = run("--claim", "windows_username", "--strip-domain")
    assert "would link 2 users" in out and "CORP\\jd" in out and "windows_username=jd" in out
    assert "more than one user would get windows_username=kim" in out and "dry run" in out
    users = UserStore(SQLiteDatabase(tmp_path / "hub" / ".exuvia" / "hub.db"))
    assert users.links() == []
    plan = json.loads(run("--claim", "windows_username", "--strip-domain", "--apply", "--json"))
    assert plan["applied"] and sorted(r["value"] for r in plan["links"]) == ["ada", "jd"]
    assert sorted((r["user_id"], r["value"]) for r in users.links()) == sorted([(uids["ada"], "ada"), (uids["CORP\\jd"], "jd")])
    out = run("--claim", "windows_username")
    assert "would link 2 users" in out and "already has a link" in out  # the kims, as given; the others are linked
    # The links work: jd's first OIDC sign-in is jd.
    monkeypatch.setenv("EXUVIA_AUTH", "oidc")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp, {"sub": "s-jd", "preferred_username": "jd", "windows_username": "JD"})
        assert me(hub).json()["user"]["uid"] == uids["CORP\\jd"]
    plan = propose_links(users, "windows_username")
    assert any(r["why"] == "already signs in with OIDC" for r in plan["skipped"])
    with pytest.raises(SystemExit, match="no user list"):
        monkeypatch.setattr("sys.argv", ["exuvia", "users", "link-oidc", str(tmp_path / "nothing"), "--claim", "x"])
        cli.main()


# -- app hosts ---------------------------------------------------------------------------------
def test_an_app_host_signs_in_through_the_hub(idp, tmp_path, monkeypatch):
    """The hub's cookie never reaches an app's own host: a browser there is
    sent to the hub, which hands it a one-time code for that host, which
    only that browser can use."""
    from test_apphosts import add_view

    monkeypatch.setenv("EXUVIA_APPS_DOMAIN", "apps.example.com")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp)
        assert hub.post("/api/projects", json={"id": "wf"}).status_code == 200
        add_view(tmp_path / "hub", "wf", "board")
        assert hub.put("/api/projects/wf/apps/board", json={"view": "board"}).status_code == 200

        def on_app(host="board"):
            return nullcontext(TestClient(hub.app, base_url=f"http://{host}.apps.example.com"))

        def to_hub(app_browser, path="/?x=1"):
            """What the app's host sends a browser without a session to: the hub's /auth/app."""
            r = app_browser.get(path, headers=PAGE, follow_redirects=False)
            assert r.status_code == 302, r.text
            assert "HttpOnly" in r.headers["set-cookie"] and r.headers["set-cookie"].startswith("exuvia_app_signin=")
            return r.headers["location"]

        def code_for(ask):
            """The hub's answer to /auth/app, for the browser signed in there: a code for the app's host."""
            r = hub.get(ask.removeprefix("http://testserver"), follow_redirects=False)
            assert r.status_code == 302, r.text
            to = urlsplit(r.headers["location"])
            assert (to.scheme, to.netloc, to.path) == ("http", "board.apps.example.com", "/auth/accept")
            return parse_qs(to.query)["code"][0]

        with on_app() as app_browser:
            ask = to_hub(app_browser)
            q = parse_qs(urlsplit(ask).query)
            assert ask.startswith("http://testserver/auth/app?") and q["app"] == ["board"] and q["next"] == ["/?x=1"]
            assert q["bind"] == [oidc.bind_of(app_browser.cookies["exuvia_app_signin"])]
            assert to_hub(app_browser, "/") and app_browser.cookies["exuvia_app_signin"]  # kept for another tab
            assert app_browser.get("/api/me").status_code == 401
            assert app_browser.get("/p/wf/api/project").status_code == 401
            # At the hub without a session: sign in first, then on to the app (the bind goes along).
            with nullcontext(TestClient(hub.app)) as fresh:
                r = fresh.get(ask.removeprefix("http://testserver"), follow_redirects=False)
                assert r.status_code == 302 and r.headers["location"].startswith("/auth/login?next=%2Fauth%2Fapp%3Fapp%3Dboard")
                assert "bind%3D" in r.headers["location"]
            # Without a bind (not sent by the app's host): back to the app's host, which sets its cookie.
            r = hub.get("/auth/app", params={"app": "board", "next": "/?x=1"}, follow_redirects=False)
            assert r.status_code == 302 and r.headers["location"] == "http://board.apps.example.com/?x=1"
            assert hub.get("/auth/app", params={"app": "evil.example.com/x", "bind": q["bind"][0]},
                           follow_redirects=False).status_code == 404
            # A code works on its own app's host only ...
            with on_app("other") as other:
                assert other.get("/auth/accept", params={"code": code_for(ask)},
                                 follow_redirects=False).status_code in (400, 404)
            with nullcontext(TestClient(hub.app)) as on_hub:
                assert on_hub.get("/auth/accept", params={"code": code_for(ask)}, follow_redirects=False).status_code == 404
            # ... in the browser that asked for it only ...
            with on_app() as someone_else:
                assert someone_else.get("/auth/accept", params={"code": code_for(ask)},
                                        follow_redirects=False).status_code == 400  # no app cookie
                to_hub(someone_else)  # an app cookie of their own
                r = someone_else.get("/auth/accept", params={"code": code_for(ask)}, follow_redirects=False)
                assert r.status_code == 400 and "expired" in r.text
                assert someone_else.get("/api/me").status_code == 401
            # ... once.
            code = code_for(ask)
            r = app_browser.get("/auth/accept", params={"code": code}, follow_redirects=False)
            assert r.status_code == 303 and r.headers["location"] == "/?x=1"
            assert "exuvia_app_signin" not in app_browser.cookies  # used up
            assert app_browser.get("/auth/accept", params={"code": code}, follow_redirects=False).status_code == 400
            assert app_browser.get("/api/me").json()["user"]["user"] == "jdoe"
            assert app_browser.get("/", headers=PAGE, follow_redirects=False).status_code == 200
            assert app_browser.get("/p/wf/api/project").status_code == 200
            # Signing out at the hub signs the app's host out too.
            assert hub.post("/auth/logout", follow_redirects=False).status_code == 303
            assert app_browser.get("/api/me").status_code == 401


def test_an_app_cookie_is_secure_and_host_only_over_https(idp, tmp_path, monkeypatch):
    from test_apphosts import add_view

    monkeypatch.setenv("EXUVIA_APPS_DOMAIN", "apps.example.com")
    monkeypatch.setenv("EXUVIA_PUBLIC_URL", "https://exuvia.example.com")
    monkeypatch.setenv("EXUVIA_API_TOKEN", "op-token")
    op = {"Authorization": "Bearer op-token"}
    with TestClient(create_hub_app(tmp_path / "hub"), base_url="https://exuvia.example.com") as hub:
        assert hub.post("/api/projects", json={"id": "wf"}, headers=op).status_code == 200
        add_view(tmp_path / "hub", "wf", "board")
        assert hub.put("/api/projects/wf/apps/board", json={"view": "board"}, headers=op).status_code == 200
        r = hub.get("/", headers={**PAGE, "Host": "board.apps.example.com"}, follow_redirects=False)
        assert r.status_code == 302 and r.headers["location"].startswith("https://exuvia.example.com/auth/app?")
        cookie = r.headers["set-cookie"]
        assert cookie.startswith("__Host-exuvia_app_signin=") and "Secure" in cookie and "HttpOnly" in cookie
        assert "Path=/" in cookie and "Domain" not in cookie and "SameSite=lax" in cookie


def test_a_render_pass_lets_the_headless_browser_draw_a_view_on_serve(idp, tmp_path):
    """`exuvia serve` with OIDC: the browser drawing a view (render.py) can't
    sign in, so it gets a pass of its own, as with a sign-in proxy."""
    from exuvia import mail

    with TestClient(create_app(tmp_path / "p")) as client:
        given, done = mail.render_access(client.app.state.ws)
        assert list(given) == ["X-Exuvia-Render"]
        assert client.get("/api/project", headers=given).status_code == 200
        assert client.get("/api/me/tokens", headers=given).status_code == 403  # the view's reads only
        done()
        assert client.get("/api/project", headers=given).status_code == 401


def test_the_admin_page_lists_the_oidc_settings_but_not_the_secret(idp, tmp_path, monkeypatch):
    monkeypatch.setenv("EXUVIA_OIDC_CLIENT_SECRET", "very-secret-value")
    monkeypatch.setenv("EXUVIA_OIDC_USERNAME_CLAIM", "windows_username")
    monkeypatch.setenv("EXUVIA_ADMINS", "corp-jdoe")  # the user name that claim gives, any case
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp)
        r = hub.get("/api/admin/settings")
        assert r.status_code == 200 and "very-secret-value" not in r.text
        rows = {i["env"]: i for g in r.json()["groups"] if g["title"] == "Sign-in" for i in g["items"]}
        assert rows["EXUVIA_AUTH"]["value"] == "exuvia signs them in through an OIDC provider"
        assert rows["EXUVIA_OIDC_ISSUER"]["value"] == idp.issuer
        assert rows["EXUVIA_OIDC_CLIENT_ID"]["value"] == "exuvia"
        assert rows["EXUVIA_OIDC_CLIENT_SECRET"]["value"] == "set"
        assert rows["EXUVIA_OIDC_USERNAME_CLAIM"]["value"] == "windows_username"
        assert rows["EXUVIA_OIDC_SESSION_HOURS"]["value"] == "12 hours"
        assert rows["EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL"]["value"] == "no"
        assert hub.get("/api/me").json()["auth"] == "oidc"


def test_a_link_on_the_email_needs_it_verified(idp, tmp_path, monkeypatch):
    """Anyone can give a provider an email it doesn't verify: a link on the
    email claim matches only a verified one."""
    uids = header_users(tmp_path, monkeypatch, "ada", "jd")
    monkeypatch.setenv("EXUVIA_AUTH", "oidc")
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        hub.app.state.hub.users.add_link(uids["jd"], "email", "jd@example.com")
        sign_in(hub, idp, {"sub": "u-eve", "preferred_username": "eve", "email": "jd@example.com", "email_verified": False})
        assert me(hub).json()["user"]["uid"] != uids["jd"]
        hub.cookies.clear()
        sign_in(hub, idp, {"sub": "u-jd", "preferred_username": "jd", "email": "jd@example.com", "email_verified": True},
                code="c2")
        assert me(hub).json()["user"]["uid"] == uids["jd"]


def test_another_replica_turns_a_disabled_user_away(idp, tmp_path):
    """Disabled where this server's sessions aren't ended (another replica,
    the store itself): the session still stops working."""
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        sign_in(hub, idp)
        users = hub.app.state.hub.users
        users.update(me(hub).json()["user"]["uid"], disabled=True)
        r = hub.get("/api/projects")
        assert r.status_code == 403 and "disabled" in r.json()["detail"]
        assert hub.get("/", headers=PAGE).status_code == 403


# -- a shared database ---------------------------------------------------------------------
PG_URL = os.environ.get("EXUVIA_TEST_POSTGRES_URL", "")


@pytest.mark.parametrize("db", ["sqlite-shared"] + (["postgres"] if PG_URL else []))
def test_on_a_shared_database_two_replicas_share_sessions_and_links(idp, tmp_path, monkeypatch, db):
    """With EXUVIA_DB (SQLite shared, or Postgres) under a scope, a session
    made on one replica works on another, a link is used once, and a
    sign-out on one ends the session on the other once it reads again."""
    from exuvia import users as users_mod
    from exuvia.db import close_shared

    monkeypatch.setenv("EXUVIA_DB", PG_URL if db == "postgres" else f"sqlite:///{(tmp_path / 'shared.db').as_posix()}")
    monkeypatch.setenv("EXUVIA_DB_SCOPE", f"t{uuid.uuid4().hex[:8]}/")
    close_shared()
    try:
        uids = header_users(tmp_path, monkeypatch, "ada", "jd")
        monkeypatch.setenv("EXUVIA_AUTH", "oidc")
        with TestClient(create_hub_app(tmp_path / "hub")) as one, TestClient(create_hub_app(tmp_path / "hub2")) as two:
            one.app.state.hub.users.add_link(uids["jd"], "preferred_username", "jdoe")
            sign_in(one, idp)
            assert me(one).json()["user"]["uid"] == uids["jd"]
            two.cookies.update(dict(one.cookies))  # the same browser, answered by the other replica
            assert me(two).json()["user"]["uid"] == uids["jd"]
            assert two.app.state.hub.users.links() == []
            assert one.post("/auth/logout", follow_redirects=False).status_code == 303
            monkeypatch.setattr(users_mod, "SEEN_EVERY", 0.0)
            monkeypatch.setattr(oidc, "SEEN_EVERY", 0.0)
            assert me(two).status_code == 401
    finally:
        close_shared()


def test_an_issuer_that_ends_in_a_slash_is_kept_as_it_is(idp, tmp_path, monkeypatch):
    """Auth0's issuer is https://tenant.auth0.com/: discovery's issuer and the
    tokens' iss are that, slash and all, and so is the account's subject."""
    idp.issuer_override = idp.issuer + "/"
    monkeypatch.setenv("EXUVIA_OIDC_ISSUER", idp.issuer + "/")
    assert oidc.oidc_config().issuer == idp.issuer + "/"
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        r = sign_in(hub, idp)
        assert r.status_code == 303, r.text
        assert me(hub).json()["user"]["user"] == "jdoe"
        [row] = hub.app.state.hub.users.list()
        assert row["identities"][0]["subject"] == f"{idp.issuer}/ u-jdoe"
        # RFC 9207's iss is compared as it is too.
        hub.cookies.clear()
        r = hub.get("/auth/login", follow_redirects=False)
        back = idp.authorize(r.headers["location"], JDOE, code="c2")
        assert hub.get("/auth/callback", params={**back, "iss": idp.issuer + "/"},
                       follow_redirects=False).status_code == 303


@pytest.mark.parametrize("configured_slash", [True, False])
def test_a_trailing_slash_that_differs_is_named_as_the_problem(idp, tmp_path, monkeypatch, configured_slash):
    if configured_slash:
        monkeypatch.setenv("EXUVIA_OIDC_ISSUER", idp.issuer + "/")
    else:
        idp.issuer_override = idp.issuer + "/"
    with TestClient(create_hub_app(tmp_path / "hub")) as hub:
        r = hub.get("/auth/login", follow_redirects=False)
        assert r.status_code == 502
        assert "only the trailing slash differs" in r.text
        assert ("without it" if configured_slash else "with it") in r.text


def test_deploy_manifests_forward_oidc_env_vars():
    """deploy/compose.yaml must forward every EXUVIA_OIDC_* setting to the hub (#611)."""
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parent.parent
    compose = yaml.safe_load((root / "deploy" / "compose.yaml").read_text(encoding="utf-8"))
    env = compose["services"]["hub"]["environment"]
    expected = {
        "EXUVIA_OIDC_ISSUER",
        "EXUVIA_OIDC_CLIENT_ID",
        "EXUVIA_OIDC_CLIENT_SECRET",
        "EXUVIA_OIDC_SCOPES",
        "EXUVIA_OIDC_USERNAME_CLAIM",
        "EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL",
        "EXUVIA_OIDC_SESSION_HOURS",
        "EXUVIA_OIDC_ALLOWED_DOMAINS",
        "EXUVIA_OIDC_ALLOWED_GROUPS",
        "EXUVIA_OIDC_ADMIN_GROUPS",
        "EXUVIA_OIDC_GROUPS_CLAIM",
    }
    assert expected <= set(env), f"missing in compose.yaml: {sorted(expected - set(env))}"
    swarm = yaml.safe_load((root / "deploy" / "swarm.yaml").read_text(encoding="utf-8"))
    swarm_env = swarm["services"]["hub"]["environment"]
    assert (expected - {"EXUVIA_OIDC_CLIENT_SECRET"}) <= set(swarm_env)

