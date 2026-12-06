"""`/openapi.json` is the same on every start.

FastAPI names a route's operation after one of its methods, picked out of a
set, so a route that takes GET and HEAD got an id that followed the hash
seed: a client generated from one start's schema broke on the next.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys

SCRIPT = """
import json, sys, tempfile
from pathlib import Path
from exuvia.server import create_app, create_hub_app

tmp = Path(tempfile.mkdtemp())
specs = {"project": create_app(tmp / "p").openapi(), "hub": create_hub_app(tmp / "hub").openapi()}
json.dump(specs, sys.stdout, sort_keys=True)
"""


def _specs(seeds: list[str]) -> dict[str, str]:
    """The schemas, each built in a process of its own with that hash seed (side by side)."""
    procs = {
        seed: subprocess.Popen(
            [sys.executable, "-c", SCRIPT], env={**os.environ, "PYTHONHASHSEED": seed},
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        for seed in seeds
    }
    out = {}
    for seed, proc in procs.items():
        stdout, stderr = proc.communicate(timeout=120)
        assert proc.returncode == 0, stderr
        out[seed] = stdout
    return out


def test_operation_ids_do_not_follow_the_hash_seed():
    specs = _specs(["0", "1", "2", "3", "4"])
    assert len(set(specs.values())) == 1, "the OpenAPI schema differs between PYTHONHASHSEED values"
    # And each operation has an id of its own, as OpenAPI requires: GET and
    # HEAD on one route shared one.
    for app, spec in json.loads(specs["0"]).items():
        ids = [op["operationId"] for ops in spec["paths"].values() for op in ops.values()]
        assert ids and len(ids) == len(set(ids)), (app, sorted(i for i in ids if ids.count(i) > 1))


def test_artifact_routes_still_answer_head(tmp_path):
    from fastapi.testclient import TestClient

    from exuvia.server import create_app

    with TestClient(create_app(tmp_path / "p")) as client:
        for path in ("/api/artifacts/n/abc.parquet", "/api/artifacts/n/abc/part.parquet"):
            assert client.head(path).status_code == 404  # not 405: HEAD is routed
            got = client.get(path)
            assert got.status_code == 404 and "no output" in got.json()["detail"]
