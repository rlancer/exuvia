"""What the SQL editors complete (sqlcatalog.py): the tables and columns
of the outputs (GET /api/sql/tables) and DuckDB's functions, keywords and
types (GET /api/sql/dictionary)."""

import textwrap
from pathlib import Path

from fastapi.testclient import TestClient

from exuvia.server import create_app


def write(root: Path, rel: str, body: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(textwrap.dedent(body).lstrip(), encoding="utf-8")


def test_tables_are_the_outputs_a_query_reads(tmp_path):
    write(tmp_path, "nodes/px.py", '''
        import exuvia

        @exuvia.node()
        def px():
            import pandas as pd
            return pd.DataFrame({"ticker": ["A"], "close": [1.5]})
    ''')
    write(tmp_path, "nodes/fit.py", '''
        import exuvia

        @exuvia.node()
        def fit():
            import pandas as pd
            return {"coefs": pd.DataFrame({"k": [1, 2]}), "metrics": {"r2": 0.9}}
    ''')
    write(tmp_path, "nodes/later.sql", "select 1 as one\n")
    with TestClient(create_app(tmp_path)) as client:
        assert client.get("/api/sql/tables").json() == {"tables": []}  # nothing has run
        for node in ("px", "fit"):
            assert client.post(f"/api/nodes/{node}/run", json={"wait": 60}).json()["ok"]
        tables = client.get("/api/sql/tables").json()["tables"]
        # A node with several outputs is a schema; its "fit.coefs" alias view is left out.
        assert tables == [
            {"schema": "fit", "name": "coefs", "columns": [{"name": "k", "type": "BIGINT"}]},
            {"schema": None, "name": "px", "columns": [{"name": "ticker", "type": "VARCHAR"}, {"name": "close", "type": "DOUBLE"}]},
        ]
        # Answered again once the outputs change.
        assert client.post("/api/nodes/later/run", json={"wait": 60}).json()["ok"]
        names = [t["name"] for t in client.get("/api/sql/tables").json()["tables"]]
        assert names == ["coefs", "later", "px"]


def test_dictionary_is_duckdbs_functions_keywords_and_types(tmp_path):
    with TestClient(create_app(tmp_path)) as client:
        got = client.get("/api/sql/dictionary").json()
    fns = {f["name"]: f for f in got["functions"]}
    assert fns["sum"]["kind"] == "aggregate" and fns["sum"]["description"]
    assert fns["date_trunc"]["kind"] == "scalar"
    assert any(s.startswith("date_trunc(part VARCHAR") for s in fns["date_trunc"]["signatures"])
    assert fns["range"]["kind"] == "table" and fns["row_number"]["kind"] == "window"
    # Operators, pragmas and the per-locale collations are not offered by name.
    assert "+" not in fns and "~~" not in fns and "show_tables" not in fns
    assert not [n for n in fns if "collate_" in n]
    assert all(len(f["signatures"]) <= 4 for f in fns.values())
    assert "select" in got["keywords"] and "qualify" in got["keywords"]
    assert "select" in got["reserved"] and "qualify" in got["reserved"] and "close" not in got["reserved"]
    assert "varchar" in got["types"] and "timestamp" in got["types"]
