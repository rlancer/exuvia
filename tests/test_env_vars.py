"""A project's environment variables (exuvia/envvars.py): set in the
workbench, given to every node's process, secrets never shown again and
masked in run logs."""

import asyncio
import sys
import json
import textwrap

import pytest
from fastapi.testclient import TestClient

from exuvia import envvars
from exuvia.agent import READ_TOOLS, Agent
from exuvia.envvars import EnvError, Redactor
from exuvia.server import create_app
from exuvia.workspace import Workspace

ENV_NODE = '''
import os

import exuvia

AT_IMPORT = os.environ.get("FRED_API_KEY")


@exuvia.node()
def env():
    """What the node sees, and a log line that prints the secret."""
    print("calling with key", os.environ.get("FRED_API_KEY"))
    return {"key": os.environ.get("FRED_API_KEY"), "at_import": AT_IMPORT,
            "region": os.environ.get("REGION"), "shared": os.environ.get("SHARED")}
'''

LEAKY = '''
import os

import exuvia


@exuvia.node()
def leaky():
    raise RuntimeError("bad key " + os.environ["FRED_API_KEY"])
'''


def write(root, rel, body):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


def run(ws, targets):
    async def go():
        ws.bus.bind(asyncio.get_running_loop())
        return await ws.run(targets, cascade=False)

    return asyncio.run(go())


def output(ws, node):
    last = ws.store.last_success(node, "")
    assert last is not None, ws.store.last_run(node)
    return json.loads((ws.project.root / last["artifact_path"]).read_text(encoding="utf-8"))


def test_a_node_gets_the_projects_variables_and_the_log_hides_secrets(tmp_path, monkeypatch):
    monkeypatch.setenv("SHARED", "from the server")
    monkeypatch.setenv("REGION", "server-region")
    write(tmp_path, "nodes/env.py", ENV_NODE)
    ws = Workspace(tmp_path)
    ws.set_env_var("FRED_API_KEY", "fred-secret-123", secret=True)
    ws.set_env_var("REGION", "eu-west-1", secret=False)
    run(ws, ["env"])
    # Set before the module is imported; a project variable wins over the server's.
    assert output(ws, "env") == {
        "key": "fred-secret-123", "at_import": "fred-secret-123", "region": "eu-west-1", "shared": "from the server",
    }
    log = ws.store.run(ws.store.last_run("env", "")["id"])["log"]
    assert "calling with key ***" in log and "fred-secret-123" not in log


PROVIDER_NODE = """
import os

import exuvia


@exuvia.node()
def keys():
    return {"anthropic": os.environ.get("ANTHROPIC_API_KEY"), "openrouter": os.environ.get("OPENROUTER_API_KEY")}
"""


def test_a_node_gets_a_model_key_only_from_the_project(tmp_path, monkeypatch):
    """The server's model keys are the agent's: a node that calls a model
    itself is given its own key as a project variable."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "server-anthropic-key")
    monkeypatch.setenv("OPENROUTER_API_KEY", "server-openrouter-key")
    write(tmp_path, "nodes/keys.py", PROVIDER_NODE)
    ws = Workspace(tmp_path)
    run(ws, ["keys"])
    assert output(ws, "keys") == {"anthropic": None, "openrouter": None}
    ws.set_env_var("ANTHROPIC_API_KEY", "the-projects-own-key", secret=True)

    async def again():  # a new variable doesn't make the node stale: run it anyway
        ws.bus.bind(asyncio.get_running_loop())
        return await ws.run(["keys"], force={"keys"}, cascade=False)

    asyncio.run(again())
    assert output(ws, "keys") == {"anthropic": "the-projects-own-key", "openrouter": None}


def test_a_failed_runs_error_hides_secrets(tmp_path):
    write(tmp_path, "nodes/leaky.py", LEAKY)
    ws = Workspace(tmp_path)
    ws.set_env_var("FRED_API_KEY", "fred-secret-123", secret=True)
    run(ws, ["leaky"])
    last = ws.store.run(ws.store.last_run("leaky", "")["id"])
    assert last["status"] == "failed"
    assert "bad key ***" in last["error"] and "fred-secret-123" not in last["error"] + last["log"]


def test_setting_and_listing_variables(tmp_path):
    ws = Workspace(tmp_path)
    ws.set_env_var("TOKEN", "abc-secret", secret=True)
    ws.set_env_var("MODE", "fast", secret=False)
    listed = {v["name"]: v for v in ws.env_vars()}
    assert listed["TOKEN"]["value"] is None and listed["TOKEN"]["secret"]
    assert listed["MODE"]["value"] == "fast" and not listed["MODE"]["secret"]
    # Making a plain variable secret keeps its value; the reverse needs a new one.
    ws.set_env_var("MODE", None, secret=True)
    mode = ws._env_rows()[0]
    assert (mode["name"], mode["value"], mode["secret"]) == ("MODE", "fast", True)
    with pytest.raises(EnvError, match="new value"):
        ws.set_env_var("TOKEN", None, secret=False)
    with pytest.raises(EnvError, match="not set yet"):
        ws.set_env_var("MISSING", None, secret=True)
    ws.set_env_var("TOKEN", "now-plain", secret=False)
    assert {v["name"]: v["value"] for v in ws.env_vars()}["TOKEN"] == "now-plain"
    ws.delete_env_var("TOKEN")
    assert [v["name"] for v in ws.env_vars()] == ["MODE"]


@pytest.mark.parametrize("name", [
    "", "1ABC", "MY-KEY", "A B", "EXUVIA_API_TOKEN", "exuvia_db", "PORTKEY_API_KEY", "UV_INDEX_CORP_PASSWORD",
    "PATH", "PYTHONPATH", "x" * 200,
])
def test_names_exuvia_keeps_for_itself_or_cannot_set_are_refused(name):
    with pytest.raises(EnvError):
        envvars.check_name(name)


def test_exuvia_model_says_how_a_node_picks_its_model():
    """#455: a node does not get EXUVIA_MODEL; it passes model= to the call."""
    for name in ("EXUVIA_MODEL", "exuvia_model"):
        with pytest.raises(EnvError) as refused:
            envvars.check_name(name)
        text = str(refused.value)
        assert text.startswith(f"{name} is one of exuvia's own settings, which nodes never get. "
                               "Set it in the server's environment. ")
        assert 'llm.complete(..., model="claude-haiku-5-5")' in text and "llm.run_tools(..., model=...)" in text
    with pytest.raises(EnvError) as other:
        envvars.check_name("EXUVIA_API_TOKEN")
    assert "model=" not in str(other.value)


def test_values_are_checked():
    assert envvars.check_value("-----BEGIN KEY-----\nabc\n-----END KEY-----").startswith("-----")
    for bad in ("a\x00b", "x" * (envvars.MAX_VALUE_CHARS + 1)):
        with pytest.raises(EnvError):
            envvars.check_value(bad)


def test_redactor():
    r = Redactor([
        {"name": "A", "value": "abcd1234", "secret": True},
        {"name": "B", "value": "abcd1234-longer", "secret": True},
        {"name": "C", "value": "plain-value", "secret": False},
        {"name": "D", "value": "on", "secret": True},  # too short to look for
        {"name": "PEM", "value": "line-one-xx\nline-two-yy", "secret": True},
    ])
    assert r("got abcd1234-longer and abcd1234") == "got *** and ***"
    assert r("plain-value stays, so does on") == "plain-value stays, so does on"
    assert r("line-two-yy\n") == "***\n"
    assert r(None) is None
    assert not Redactor([{"name": "C", "value": "plain", "secret": False}])


def test_the_api_never_sends_a_secret_back(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        assert c.get("/api/env").json() == {"variables": [], "requests": [], "changes": [], "group": None, "inherited": []}
        r = c.put("/api/env/FRED_API_KEY", json={"value": "fred-secret-123", "secret": True})
        assert r.status_code == 200 and "fred-secret-123" not in r.text
        c.put("/api/env/REGION", json={"value": "eu", "secret": False})
        got = c.get("/api/env")
        assert "fred-secret-123" not in got.text
        assert [(v["name"], v["value"], v["secret"]) for v in got.json()["variables"]] == [
            ("FRED_API_KEY", None, True), ("REGION", "eu", False),
        ]
        bad = c.put("/api/env/EXUVIA_API_TOKEN", json={"value": "x"})
        assert bad.status_code == 400 and "exuvia's own" in bad.json()["detail"]
        assert c.put("/api/env/FRED_API_KEY", json={"secret": False}).status_code == 400
        assert c.delete("/api/env/REGION").json()["variables"][0]["name"] == "FRED_API_KEY"


def test_the_agent_lists_names_but_never_a_secret(tmp_path):
    ws = Workspace(tmp_path)
    ws.set_env_var("FRED_API_KEY", "fred-secret-123", secret=True)
    ws.set_env_var("REGION", "eu", secret=False)
    agent = Agent(ws)

    async def go():
        ws.bus.bind(asyncio.get_running_loop())
        return await agent._call("list_env", {})

    ok, text, _ = asyncio.run(go())
    assert ok and "fred-secret-123" not in text
    assert json.loads(text) == {"variables": [
        {"name": "FRED_API_KEY", "secret": True, "value": None, "source": "project"},
        {"name": "REGION", "secret": False, "value": "eu", "source": "project"},
    ]}
    assert "list_env" in READ_TOOLS


def test_variables_are_per_project_in_a_shared_database(tmp_path, monkeypatch):
    from exuvia.db import close_shared

    monkeypatch.setenv("EXUVIA_DB", f"sqlite:///{(tmp_path / 'shared.db').as_posix()}")
    close_shared()
    try:
        a, b = Workspace(tmp_path / "a"), Workspace(tmp_path / "b")
        a.set_env_var("KEY", "for-a", secret=True)
        assert [v["name"] for v in a.env_vars()] == ["KEY"] and b.env_vars() == []
        a.store.delete_all()
        assert a.env_vars() == []
    finally:
        close_shared()


# -- encryption at rest ------------------------------------------------------------

def raw(ws, name):
    return next(r["value"] for r in ws.store.env_vars() if r["name"] == name)


@pytest.fixture
def no_server_key(monkeypatch):
    monkeypatch.delenv(envvars.KEY_ENV, raising=False)


def test_secrets_are_stored_encrypted_with_the_projects_own_key(tmp_path, no_server_key):
    ws = Workspace(tmp_path)
    key_file = tmp_path / ".exuvia" / envvars.KEY_FILE
    assert not key_file.exists()  # made only when a secret is saved
    ws.set_env_var("TOKEN", "abc-secret-123", secret=True)
    ws.set_env_var("MODE", "fast", secret=False)
    assert raw(ws, "TOKEN").startswith("enc:v1:") and "abc-secret-123" not in raw(ws, "TOKEN")
    assert raw(ws, "MODE") == "fast"  # plain variables stay readable in the database
    assert key_file.is_file()
    if sys.platform != "win32":
        assert key_file.stat().st_mode & 0o777 == 0o600
    db = (tmp_path / ".exuvia" / "exuvia.db").read_bytes()
    assert b"abc-secret-123" not in db
    # A new process with the same key file reads it.
    assert Workspace(tmp_path)._env_rows()[1]["value"] == "abc-secret-123"


def test_secrets_saved_before_encryption_are_encrypted_on_load(tmp_path, no_server_key):
    ws = Workspace(tmp_path)
    ws.store.set_env_var("OLD", "legacy-secret", True)  # as the first release stored it
    ws.store.set_env_var("PLAIN", "p", False)
    ws.store.close()
    ws = Workspace(tmp_path)
    assert raw(ws, "OLD").startswith("enc:v1:") and raw(ws, "PLAIN") == "p"
    assert {r["name"]: r["value"] for r in ws._env_rows()} == {"OLD": "legacy-secret", "PLAIN": "p"}


def test_a_server_key_encrypts_and_rotates(tmp_path, monkeypatch):
    a, b = envvars.new_key(), envvars.new_key()
    monkeypatch.setenv(envvars.KEY_ENV, a)
    ws = Workspace(tmp_path)
    ws.set_env_var("TOKEN", "rotate-me-123", secret=True)
    assert not (tmp_path / ".exuvia" / envvars.KEY_FILE).exists()  # the server's key, no file
    assert raw(ws, "TOKEN").startswith(f"enc:v1:{envvars.key_id(a)}:")
    ws.store.close()
    # New key first, old one still listed: re-encrypted with the new one on load.
    monkeypatch.setenv(envvars.KEY_ENV, f"{b},{a}")
    ws = Workspace(tmp_path)
    assert raw(ws, "TOKEN").startswith(f"enc:v1:{envvars.key_id(b)}:")
    ws.store.close()
    monkeypatch.setenv(envvars.KEY_ENV, b)  # the old key retired
    ws = Workspace(tmp_path)
    assert ws._env_rows()[0]["value"] == "rotate-me-123"


def test_moving_from_the_projects_key_to_a_server_key(tmp_path, monkeypatch, no_server_key):
    ws = Workspace(tmp_path)
    ws.set_env_var("TOKEN", "move-me-123", secret=True)
    ws.store.close()
    key = envvars.new_key()
    monkeypatch.setenv(envvars.KEY_ENV, key)
    ws = Workspace(tmp_path)  # the file's key still decrypts; the server's encrypts
    assert raw(ws, "TOKEN").startswith(f"enc:v1:{envvars.key_id(key)}:")
    assert ws._env_rows()[0]["value"] == "move-me-123"


def test_a_secret_without_its_key_is_reported_not_guessed(tmp_path, no_server_key):
    write(tmp_path, "nodes/env.py", ENV_NODE)
    ws = Workspace(tmp_path)
    ws.set_env_var("FRED_API_KEY", "fred-secret-123", secret=True)
    ws.store.close()
    (tmp_path / ".exuvia" / envvars.KEY_FILE).unlink()  # the key is lost
    ws = Workspace(tmp_path)
    [listed] = ws.env_vars()
    assert listed["readable"] is False and listed["value"] is None
    run(ws, ["env"])
    assert output(ws, "env")["key"] is None  # left out, never a wrong value
    log = ws.store.run(ws.store.last_run("env", "")["id"])["log"]
    assert "FRED_API_KEY is not set for this run" in log and "enter the value again" in log
    with pytest.raises(EnvError, match="new value"):
        ws.set_env_var("FRED_API_KEY", None, secret=True)
    ws.set_env_var("FRED_API_KEY", "entered-again-1", secret=True)
    assert ws.env_vars()[0]["readable"] is True


def test_a_malformed_server_key_stops_the_project_loading(tmp_path, monkeypatch):
    monkeypatch.setenv(envvars.KEY_ENV, "change-me")
    with pytest.raises(envvars.SecretsKeyError, match="exuvia secrets-key"):
        Workspace(tmp_path)


def test_hub_exports_carry_the_projects_key_only_without_a_server_key(tmp_path, monkeypatch, no_server_key):
    import tarfile

    from exuvia.hub import Hub

    ws = Workspace(tmp_path / "hub" / "a")
    ws.set_env_var("TOKEN", "abc-secret-123", secret=True)
    ws.store.close()
    hub = Hub(tmp_path / "hub")
    with tarfile.open(hub.export()) as tar:
        assert "a/.exuvia/secrets.key" in tar.getnames()
    monkeypatch.setenv(envvars.KEY_ENV, envvars.new_key())
    with tarfile.open(hub.export()) as tar:
        assert "a/.exuvia/secrets.key" not in tar.getnames()


# -- multi-line values: PEM keys ----------------------------------------------------

PEM_NODE = '''
import os

import exuvia


@exuvia.node()
def signer():
    """Loads the PEM key and signs with it."""
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import padding

    pem = os.environ["SIGNING_KEY"]
    print(pem)
    key = serialization.load_pem_private_key(pem.encode(), password=None)
    sig = key.sign(b"hello", padding.PKCS1v15(), hashes.SHA256())
    key.public_key().verify(sig, b"hello", padding.PKCS1v15(), hashes.SHA256())
    return {"ok": True, "ends_with_newline": pem.endswith("\\n"), "has_cr": "\\r" in pem}
'''


def rsa_pem() -> str:
    from cryptography.hazmat.primitives import serialization
    from cryptography.hazmat.primitives.asymmetric import rsa

    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    return key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()


def test_a_pem_key_pasted_from_windows_works_in_a_node(tmp_path, no_server_key):
    pem = rsa_pem()
    pasted = "\r\n  " + pem.replace("\n", "\r\n") + "\r\n\r\n"  # CRLF, stray blank lines
    write(tmp_path, "nodes/signer.py", PEM_NODE)
    ws = Workspace(tmp_path)
    ws.set_env_var("SIGNING_KEY", pasted, secret=True)
    assert ws._env_rows()[0]["value"] == pem  # exactly the PEM, one final newline
    run(ws, ["signer"])
    assert output(ws, "signer") == {"ok": True, "ends_with_newline": True, "has_cr": False}
    log = ws.store.run(ws.store.last_run("signer", "")["id"])["log"]
    body = [ln for ln in pem.splitlines() if not ln.startswith("-----")]
    assert not any(ln in log for ln in body)  # every line of the key is masked
    assert "-----BEGIN PRIVATE KEY-----" in log and "***" in log  # its armour is not


def test_normalize():
    assert envvars.normalize("  abc \n") == "abc"
    assert envvars.normalize("a\r\nb") == "a\nb\n"
    assert envvars.normalize("\n\na\nb\n\n\n") == "a\nb\n"
    assert envvars.normalize('{"k": "-----BEGIN-----\\nabc"}') == '{"k": "-----BEGIN-----\\nabc"}'  # escapes stay
    assert envvars.normalize("") == ""


# -- request_secret: the agent asks, the person enters the value ------------------------

def test_the_agent_asks_for_a_secret_by_name_only(tmp_path):
    ws = Workspace(tmp_path)
    agent = Agent(ws)

    def call(name, args, origin="agent"):
        async def go():
            ws.bus.bind(asyncio.get_running_loop())
            return await agent.call_tool(name, args, origin)

        return asyncio.run(go())

    ok, text, _ = call("request_secret", {"name": "FRED_API_KEY", "reason": "the rates node"}, "mcp")
    assert ok and "exuvia env set FRED_API_KEY" in json.loads(text)["message"]
    ok, text, _ = call("request_secret", {"name": "FRED_API_KEY", "reason": "the rates node"})
    res = json.loads(text)
    assert ok and res["status"] == "requested" and "a card in this chat takes the value" in res["message"]
    assert "value" not in json.loads(json.dumps(res))  # there is nowhere to put one
    [req] = ws.env_state()["requests"]
    assert (req["name"], req["reason"], req["origin"]) == ("FRED_API_KEY", "the rates node", "agent")
    # Asking again replaces the request; an invalid name is refused.
    call("request_secret", {"name": "FRED_API_KEY", "reason": "still needed"})
    assert [r["reason"] for r in ws.env_state()["requests"]] == ["still needed"]
    ok, text, _ = call("request_secret", {"name": "EXUVIA_API_TOKEN", "reason": "x"})
    assert not ok and "exuvia's own" in text
    ok, text, _ = call("request_secret", {"name": "K", "reason": "x", "value": "sneaky"})
    assert not ok and "INVALID_INPUT" in text  # the tool takes no value
    # Setting it answers the request; asking for a set one says so.
    ws.set_env_var("FRED_API_KEY", "fred-secret-123", secret=True)
    assert ws.env_state()["requests"] == []
    ok, text, _ = call("request_secret", {"name": "FRED_API_KEY", "reason": "x"})
    assert ok and json.loads(text)["status"] == "set" and "fred-secret" not in text
    # A request is dismissed by the person, or answered from another process.
    call("request_secret", {"name": "OTHER", "reason": "x"})
    ws.dismiss_env_request("OTHER")
    assert ws.env_state()["requests"] == []
    call("request_secret", {"name": "THIRD", "reason": "x"})
    ws.env.set("THIRD", "set-elsewhere-1", True)  # as `exuvia env set <dir>` does
    assert ws.env_state()["requests"] == []
    assert "request_secret" not in READ_TOOLS  # a viewer cannot ask


# -- request_env: the agent proposes a plain value, the person approves it ---------------

def test_the_agent_proposes_a_plain_change_and_nothing_changes_until_approved(tmp_path):
    """#607: request_env is request_secret's twin for a plain setting: the
    proposal shows the value now and the one proposed, and only a person's
    approval sets it; the agent learns the answer by asking again."""
    ws = Workspace(tmp_path)
    agent = Agent(ws)
    ws.set_env_var("AUTO_PUBLISH_ENABLED", "false", secret=False)

    def call(name, args):
        async def go():
            ws.bus.bind(asyncio.get_running_loop())
            return await agent.call_tool(name, args)

        return asyncio.run(go())

    def ask(value="true", reason="publish the daily video"):
        ok, text, _ = call("request_env", {"name": "AUTO_PUBLISH_ENABLED", "value": value, "reason": reason})
        assert ok, text
        return json.loads(text)

    res = ask()
    assert (res["status"], res["current"], res["value"]) == ("pending", "false", "true")
    assert "a card in this chat asks the user. Nothing changes until they approve it" in res["message"]
    [change] = ws.env_state()["changes"]
    assert {k: change[k] for k in ("name", "value", "current", "reason", "origin")} == {
        "name": "AUTO_PUBLISH_ENABLED", "value": "true", "current": "false",
        "reason": "publish the daily video", "origin": "agent",
    }
    assert ws.effective_env()[0]["value"] == "false"  # not changed by asking
    assert ask()["status"] == "pending" and len(ws.env_state()["changes"]) == 1
    # Approving the value shown sets it, plain; a stale value is refused.
    with pytest.raises(EnvError, match="changed"):
        ws.approve_env_change("AUTO_PUBLISH_ENABLED", "yes")
    ws.approve_env_change("AUTO_PUBLISH_ENABLED", "true")
    [var] = ws.env_vars()
    assert (var["value"], var["secret"]) == ("true", False) and ws.env_state()["changes"] == []
    res = ask()
    assert res["status"] == "approved" and "approved" in res["message"]
    assert ask()["status"] == "set"  # the answer is reported once
    with pytest.raises(KeyError):
        ws.approve_env_change("AUTO_PUBLISH_ENABLED", "true")
    # Declined: reported to the next ask of the same value, which proposes nothing.
    assert ask("false", "pause it")["status"] == "pending"
    ws.decline_env_change("AUTO_PUBLISH_ENABLED")
    res = ask("false", "pause it")
    assert res["status"] == "declined" and "Don't ask again" in res["message"]
    assert ws.env_state()["changes"] == [] and ws.env_vars()[0]["value"] == "true"
    # A variable that is not set yet can be proposed; setting it by hand answers it.
    ok, text, _ = call("request_env", {"name": "REGION", "value": "eu-west-1", "reason": "x"})
    assert ok and json.loads(text)["current"] is None
    ws.set_env_var("REGION", "eu-west-1", secret=False)
    assert ws.env_state()["changes"] == []
    # A secret is refused (its value would show), as are an empty value and exuvia's own names.
    ws.set_env_var("FRED_API_KEY", "fred-secret-123", secret=True)
    ok, text, _ = call("request_env", {"name": "FRED_API_KEY", "value": "x", "reason": "x"})
    assert not ok and "request_secret" in text and "fred-secret" not in text
    ok, text, _ = call("request_env", {"name": "REGION", "value": "  ", "reason": "x"})
    assert not ok
    ok, text, _ = call("request_env", {"name": "EXUVIA_API_TOKEN", "value": "x", "reason": "x"})
    assert not ok and "exuvia's own" in text
    # A proposal whose variable becomes a secret meanwhile no longer waits.
    ask("maybe")
    ws.set_env_var("AUTO_PUBLISH_ENABLED", "hidden-1", secret=True)
    assert ws.env_state()["changes"] == []
    assert "request_env" not in READ_TOOLS  # a viewer cannot propose


def test_a_proposed_change_is_approved_or_declined_over_the_api(tmp_path):
    with TestClient(create_app(tmp_path)) as c:
        c.put("/api/env/AUTO_PUBLISH_ENABLED", json={"value": "false", "secret": False})
        asked = c.post("/api/tools/request_env", json={"name": "AUTO_PUBLISH_ENABLED", "value": "true", "reason": "go"}).json()
        assert asked["ok"] and json.loads(asked["text"])["status"] == "pending"
        [change] = c.get("/api/env").json()["changes"]
        assert (change["current"], change["value"]) == ("false", "true")
        assert c.post("/api/env/changes/AUTO_PUBLISH_ENABLED", json={"value": "other"}).status_code == 409
        assert c.post("/api/env/changes/NOPE", json={"value": "x"}).status_code == 404
        state = c.post("/api/env/changes/AUTO_PUBLISH_ENABLED", json={"value": "true"}).json()
        assert state["changes"] == [] and state["variables"][0]["value"] == "true"
        c.post("/api/tools/request_env", json={"name": "AUTO_PUBLISH_ENABLED", "value": "false", "reason": "stop"})
        state = c.delete("/api/env/changes/AUTO_PUBLISH_ENABLED").json()
        assert state["changes"] == [] and state["variables"][0]["value"] == "true"
        asked = c.post("/api/tools/request_env", json={"name": "AUTO_PUBLISH_ENABLED", "value": "false", "reason": "stop"}).json()
        assert json.loads(asked["text"])["status"] == "declined"


def test_locked_gate_variable_refuses_request_env_and_clears_pending_proposals(tmp_path):
    """#609: a project editor can lock a plain gate variable in the store so
    request_env refuses it and any pending proposal is dropped."""
    with TestClient(create_app(tmp_path)) as c:
        st = c.put("/api/env/AUTO_PUBLISH_ENABLED", json={"value": "false", "secret": False, "locked": True}).json()
        assert st["variables"][0]["locked"] is True

        # list_env tells the agent the variable is locked.
        listed = json.loads(c.post("/api/tools/list_env", json={}).json()["text"])
        assert listed["variables"][0]["locked"] is True

        # request_env is refused, even if proposing the current value, and creates no proposal.
        for val in ("true", "false"):
            asked = c.post("/api/tools/request_env", json={"name": "AUTO_PUBLISH_ENABLED", "value": val, "reason": "go"}).json()
            assert not asked["ok"]
            assert "by hand" in asked["text"]
        assert c.get("/api/env").json()["changes"] == []

        # Changing the value without passing `locked` preserves the lock.
        st2 = c.put("/api/env/AUTO_PUBLISH_ENABLED", json={"value": "true", "secret": False}).json()
        assert (st2["variables"][0]["value"], st2["variables"][0]["locked"]) == ("true", True)

        # Unlocking (with value omitted) keeps the saved value and allows proposals again.
        st3 = c.put("/api/env/AUTO_PUBLISH_ENABLED", json={"secret": False, "locked": False}).json()
        assert (st3["variables"][0]["value"], st3["variables"][0]["locked"]) == ("true", False)
        asked = c.post("/api/tools/request_env", json={"name": "AUTO_PUBLISH_ENABLED", "value": "false", "reason": "pause"}).json()
        assert asked["ok"] and json.loads(asked["text"])["status"] == "pending"
        assert len(c.get("/api/env").json()["changes"]) == 1

        # Locking a variable with a pending proposal drops the proposal and refuses approval.
        st4 = c.put("/api/env/AUTO_PUBLISH_ENABLED", json={"secret": False, "locked": True}).json()
        assert st4["changes"] == [] and st4["variables"][0]["locked"] is True
        assert c.post("/api/env/changes/AUTO_PUBLISH_ENABLED", json={"value": "false"}).status_code == 404
        # Making it secret clears locked.
        st5 = c.put("/api/env/AUTO_PUBLISH_ENABLED", json={"secret": True}).json()
        assert (st5["variables"][0]["secret"], st5["variables"][0]["locked"]) == (True, False)

