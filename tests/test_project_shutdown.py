import sqlite3

import pytest
from fastapi.testclient import TestClient

from exuvia.server import create_app


def test_single_project_closes_database_on_shutdown(tmp_path):
    app = create_app(tmp_path)
    with TestClient(app) as client:
        assert client.get("/api/project").status_code == 200
    with pytest.raises(sqlite3.ProgrammingError, match="closed"):
        app.state.ws.store.db.query("select 1")
