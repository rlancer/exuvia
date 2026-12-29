"""A real workbench whose encoder is picked per request, by an ``X-Encoder``
header. ``python workbench.py FOLDER PORT`` makes the project and serves it."""

from __future__ import annotations

import asyncio
import json
import sys
from contextvars import ContextVar
from pathlib import Path

chosen: ContextVar[str] = ContextVar("chosen", default="pydantic_core")


def main(folder: Path, port: int) -> None:
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    import uvicorn

    from exuvia import http_util, outputs
    from exuvia.server import create_app
    from exuvia.workspace import Workspace
    from lib.encoders import EXACT, _json_table, encode_written, json_table_duckdb
    from lib.payloads import PAYLOADS, sql

    (folder / "nodes").mkdir(parents=True)
    (folder / "exuvia.json").write_text(json.dumps({"name": "bench"}), encoding="utf-8")
    for name in PAYLOADS:
        (folder / "nodes" / f"{name}.sql").write_text(sql(name), encoding="utf-8")

    async def seed() -> None:
        ws = Workspace(folder)
        ws.bus.bind(asyncio.get_running_loop())
        await ws.run(list(PAYLOADS))
        while pending := [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]:
            await asyncio.gather(*pending)
        ws.store.close()

    asyncio.run(seed())

    def encode(content):
        name = chosen.get()
        return (encode_written if name == "duckdb_sql" else EXACT[name])(content)

    def table(*args, **kwargs):
        return (json_table_duckdb if chosen.get() == "duckdb_sql" else _json_table)(*args, **kwargs)

    http_util.encode_json = encode
    outputs.json_table = table
    app = create_app(folder)

    async def picking(scope, receive, send):
        if scope["type"] == "http":
            chosen.set(dict(scope["headers"]).get(b"x-encoder", b"pydantic_core").decode())
        await app(scope, receive, send)

    uvicorn.run(picking, host="127.0.0.1", port=port, log_level="warning")


if __name__ == "__main__":
    main(Path(sys.argv[1]), int(sys.argv[2]))
