"""Wide numbers in a view (#446): what DuckDB gives as HUGEINT (a SUM over
a BIGINT column), UHUGEINT, DECIMAL, BIGINT or UBIGINT reaches a view's
``rows()`` as a JS number when it is one exactly (an integer within the
safe range, a decimal a double gives back at its scale), else as the plain
digits, never a string with quotes inside (``"\\"3\\""``).

Through the path a view's ``useQuery`` takes: the server's Arrow stream,
the page's view host, the view's frame, in a real Chrome (EXUVIA_TEST_CHROME;
skipped without one, or without the UI build)."""

import asyncio
import json
import socket
import threading
import time
from pathlib import Path

import pytest

from exuvia import render
from exuvia.mail import view_link
from tests.test_render import PATIENCE, UI, Browser, chrome  # noqa: F401 - the fixture

NODE = '''
import exuvia

@exuvia.node()
def counts():
    import pandas as pd
    return pd.DataFrame({"n": [1, 2]})
'''

# Each value under its own name, read back by rows() and written as JSON.
SQL = """select
  sum(n) as total,
  3::uhugeint as uh,
  3::ubigint as ub,
  9007199254740991::bigint as safe,
  9007199254740993::bigint as big,
  -9007199254740993::bigint as bigneg,
  18446744073709551615::ubigint as ubmax,
  170141183460469231731687303715884105727::hugeint as hmax,
  -170141183460469231731687303715884105727::hugeint - 1 as hmin,
  340282366920938463463374607431768211455::uhugeint as umax,
  170141183460469231731687303715884105728::uhugeint as uhalf,
  1.5::decimal(38,2) as d38,
  1.5::decimal(18,2) as d18,
  -0.05::decimal(4,2) as dneg,
  0.0000001::decimal(10,7) as dtiny,
  12345678901234567890.12::decimal(38,2) as dwide,
  -12345678901234567890.12::decimal(38,2) as dwideneg,
  100000000000000000000000000000::decimal(38,0) as dint,
  null::hugeint as nothing
from counts"""

APP = (
    'import { rows, useQuery } from "exuvia";\n'
    "export default function App() {\n"
    f"  const q = useQuery({json.dumps(SQL)});\n"
    "  if (q.error) return <pre id=\"out\">{'failed: ' + q.error}</pre>;\n"
    "  if (!q.data) return null;\n"
    "  const [r] = rows(q.data);\n"
    "  return <pre id=\"out\">{JSON.stringify({...r, doubled: (r.total as number) * 2})}</pre>;\n"
    "}\n"
)

EXPECTED = {
    "total": 3,
    "uh": 3,
    "ub": 3,
    "safe": 9007199254740991,
    "big": "9007199254740993",
    "bigneg": "-9007199254740993",
    "ubmax": "18446744073709551615",
    "hmax": "170141183460469231731687303715884105727",
    "hmin": "-170141183460469231731687303715884105728",
    "umax": "340282366920938463463374607431768211455",
    "uhalf": "170141183460469231731687303715884105728",
    "d38": 1.5,
    "d18": 1.5,
    "dneg": -0.05,
    "dtiny": 1e-7,
    "dwide": "12345678901234567890.12",
    "dwideneg": "-12345678901234567890.12",
    "dint": "100000000000000000000000000000",
    "nothing": None,
    "doubled": 6,
}


def project(root: Path) -> Path:
    (root / "nodes").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "sums"}), encoding="utf-8")
    (root / "nodes" / "counts.py").write_text(NODE.lstrip(), encoding="utf-8")
    board = root / "views" / "board"
    board.mkdir(parents=True)
    (board / "view.json").write_text(json.dumps({"title": "Sums", "reads": ["counts"]}), encoding="utf-8")
    (board / "App.tsx").write_text(APP, encoding="utf-8")
    return root


def test_the_query_answers_wide_numbers_as_arrow_decimals(tmp_path):
    """What the view's frame is given: a SUM over BIGINT is a 128-bit
    decimal, a UHUGEINT one too (signed: the column's DuckDB type in the
    stream's metadata says to read it unsigned)."""
    import pyarrow as pa

    from exuvia.workspace import Workspace
    from test_engine import run

    ws = Workspace(project(tmp_path / "p"))
    assert run(ws, ["counts"])["counts"]["status"] == "success"
    stream = ws.view_query_arrow("board", "select sum(n) as total, 3::uhugeint as uh from counts")
    table = pa.ipc.open_stream(b"".join(stream)).read_all()
    assert [str(f.type) for f in table.schema] == ["decimal128(38, 0)", "decimal128(38, 0)"]
    meta = json.loads(table.schema.metadata[b"exuvia"])
    assert meta["columns"] == [{"name": "total", "type": "HUGEINT"}, {"name": "uh", "type": "UHUGEINT"}]


@pytest.mark.skipif(not UI.exists(), reason="the UI is not built (python scripts/dev.py ui-build)")
def test_a_view_gets_wide_numbers_as_numbers_or_plain_digits(chrome, tmp_path, monkeypatch):  # noqa: F811
    import uvicorn

    from exuvia.server import create_app

    for name in ("EXUVIA_AUTH", "EXUVIA_BROWSER_AUTH", "EXUVIA_DB", "EXUVIA_API_TOKEN"):
        monkeypatch.delenv(name, raising=False)
    app = create_app(project(tmp_path / "p"))
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    try:
        deadline = time.monotonic() + PATIENCE
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.05)
        ws = app.state.ws
        done = asyncio.run_coroutine_threadsafe(ws.run(["counts"], force={"counts"}), ws.bus._loop).result(150)
        assert done["counts"]["status"] == "success", done
        url = view_link(f"{base}/", "board", {})
        assert url is not None
        with Browser(chrome) as b:
            page = render._Page(b, 800, 600, 1)
            try:
                page.main = page.cmd("Page.navigate", {"url": url})["frameId"]
                out = None
                deadline = time.monotonic() + PATIENCE
                while out is None and time.monotonic() < deadline:
                    b.pump(0.2)
                    found = [t for t in page.frame_eval("document.getElementById('out')?.textContent ?? null")
                             if isinstance(t, str)]
                    out = found[0] if found else None
                assert out is not None, "the view did not show its numbers"
                assert json.loads(out) == EXPECTED
            finally:
                page.close()
    finally:
        server.should_exit = True
        thread.join(10)
