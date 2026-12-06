"""A node's kind is python or sql: any other kind is refused, not written as
SQL (write_node(name, "python", source) once wrote the word python as a
SQL node, #442)."""

import pytest
from fastapi.testclient import TestClient

from exuvia.project import Project
from exuvia.server import create_app

SRC = 'import exuvia\n\n\n@exuvia.node()\ndef nums():\n    return {"n": 1}\n'


def test_write_node_refuses_another_kind_and_writes_nothing(tmp_path):
    p = Project(tmp_path)
    with pytest.raises(ValueError, match="python or sql"):
        p.write_node("nums", "python", SRC)  # source and kind swapped
    assert p.node_files() == []
    p.write_node("nums", SRC, "python")
    with pytest.raises(ValueError, match="python or sql, not 'r'"):
        p.write_node("nums", "x <- 1", "r")
    assert p.node_files() == [tmp_path / "nodes" / "nums.py"] and p.source("nums") == SRC
    # The two kinds, and none given (the file's own, or python), as before.
    p.write_node("nums", "select 1 as n", "sql")
    p.write_node("nums", "select 2 as n")
    assert p.node_files() == [tmp_path / "nodes" / "nums.sql"] and p.source("nums") == "select 2 as n"


def test_the_api_answers_400_for_another_kind(tmp_path):
    Project(tmp_path)
    with TestClient(create_app(tmp_path)) as client:
        r = client.post("/api/nodes", json={"name": "nums", "kind": "r"})
        assert r.status_code == 400 and "python or sql" in r.json()["detail"]
        r = client.put("/api/nodes/nums", json={"source": SRC, "kind": "r"})
        assert r.status_code == 400 and "python or sql" in r.json()["detail"]
        assert client.post("/api/nodes", json={"name": "nums", "kind": "sql"}).status_code == 200
        assert (tmp_path / "nodes" / "nums.sql").exists()
