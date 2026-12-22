"""Regression tests for test-harness environment isolation in tests/conftest.py (#514)."""

import os
import subprocess
import sys
from pathlib import Path

from tests.conftest import _strip_ambient_env

REPO_ROOT = Path(__file__).resolve().parents[1]
# Built dynamically so test_shard.py does not classify this file as needing a Postgres service.
PG_TEST_VAR = "EXUVIA_TEST_" + "POSTGRES_URL"


def test_strip_ambient_env_clears_runtime_vars_and_keeps_test_vars():
    env = {
        "EXUVIA_API_TOKEN": "ambient-secret",
        "EXUVIA_AUTH": "headers",
        "EXUVIA_BROWSER_AUTH": "token",
        "EXUVIA_DB": "postgresql://127.0.0.1:1/prod",
        "EXUVIA_DB_SCOPE": "prod/",
        "EXUVIA_SECRETS_KEY": "k",
        "EXUVIA_EXECUTOR_URL": "http://127.0.0.1:8080",
        "EXUVIA_TEST_CHROME": "/usr/bin/google-chrome",
        PG_TEST_VAR: "postgresql://postgres:ci@127.0.0.1:5432/postgres",
        "EXUVIA_TEST_CUSTOM": "keep",
        "PATH": "/usr/bin",
    }

    removed = _strip_ambient_env(env)

    assert sorted(removed) == [
        "EXUVIA_API_TOKEN",
        "EXUVIA_AUTH",
        "EXUVIA_BROWSER_AUTH",
        "EXUVIA_DB",
        "EXUVIA_DB_SCOPE",
        "EXUVIA_EXECUTOR_URL",
        "EXUVIA_SECRETS_KEY",
    ]
    assert env == {
        "EXUVIA_TEST_CHROME": "/usr/bin/google-chrome",
        PG_TEST_VAR: "postgresql://postgres:ci@127.0.0.1:5432/postgres",
        "EXUVIA_TEST_CUSTOM": "keep",
        "PATH": "/usr/bin",
    }


def test_monkeypatch_can_still_set_exuvia_vars(monkeypatch):
    monkeypatch.setenv("EXUVIA_API_TOKEN", "per-test-token")
    monkeypatch.setenv("EXUVIA_DB", "sqlite:///tmp/test.db")
    assert os.environ["EXUVIA_API_TOKEN"] == "per-test-token"
    assert os.environ["EXUVIA_DB"] == "sqlite:///tmp/test.db"


def test_conftest_import_strips_ambient_env_before_exuvia_import():
    env = {
        **os.environ,
        "EXUVIA_API_TOKEN": "ambient-secret",
        "EXUVIA_AUTH": "headers",
        "EXUVIA_DB": "postgresql://127.0.0.1:1/nope",
        "EXUVIA_RUN_TIMEOUT": "42",
        "PYTHONDONTWRITEBYTECODE": "1",
        "EXUVIA_TEST_CHROME": "/fake/chrome",
        PG_TEST_VAR: "postgresql://postgres:ci@127.0.0.1:5432/postgres",
    }
    script = (
        "import os, tests.conftest, exuvia.executor\n"
        "for k in ('EXUVIA_API_TOKEN', 'EXUVIA_AUTH', 'EXUVIA_DB', 'EXUVIA_RUN_TIMEOUT'):\n"
        "    assert k not in os.environ, k\n"
        "assert exuvia.executor.RUN_TIMEOUT_S == 1800\n"
        "from exuvia.pool import node_environ\n"
        "assert 'PYTHONDONTWRITEBYTECODE' not in node_environ()\n"  # runners keep their bytecode
        "assert os.environ['EXUVIA_TEST_CHROME'] == '/fake/chrome'\n"
        f"assert os.environ[{PG_TEST_VAR!r}] == 'postgresql://postgres:ci@127.0.0.1:5432/postgres'\n"
    )
    res = subprocess.run([sys.executable, "-c", script], cwd=REPO_ROOT, env=env, capture_output=True, text=True)
    assert res.returncode == 0, res.stderr or res.stdout


def test_pytest_isolates_ambient_exuvia_token_and_auth():
    env = {
        **os.environ,
        "EXUVIA_API_TOKEN": "ambient-secret",
        "EXUVIA_AUTH": "headers",
        "EXUVIA_DB": "postgresql://127.0.0.1:1/nope",
        "EXUVIA_TEST_CHROME": "/fake/chrome",
    }
    res = subprocess.run(
        [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider",
         "tests/test_hub.py::test_create_from_template_list_delete"],
        cwd=REPO_ROOT,
        env=env,
        capture_output=True,
        text=True,
    )
    assert res.returncode == 0, res.stdout + res.stderr
