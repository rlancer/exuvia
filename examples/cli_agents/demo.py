"""Push one brief, wait for the graph and print its decision without a server."""

import argparse
import asyncio
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory

from exuvia.workspace import Workspace

ROOT = Path(__file__).resolve().parent


async def review(task):
    if os.environ.get("EXUVIA_EXECUTOR_URL"):
        raise SystemExit("Unset EXUVIA_EXECUTOR_URL to run the agents on this machine.")
    ws = Workspace(ROOT, recover_interrupted=False)
    ws.bus.bind(asyncio.get_running_loop())
    try:
        # Hold the automatic cascade so we can wait for exactly one graph run.
        with TemporaryDirectory() as folder:
            path = Path(folder) / "brief.json"
            path.write_text(json.dumps({"task": task}), encoding="utf-8")
            pushed = await ws.push("brief", path, "json", cascade=False)
        if pushed["status"] != "success":
            raise SystemExit(pushed["error"])
        runs = await ws.run(["decision"])
        for name, run in runs.items():
            if run["status"] not in ("success", "cached"):
                raise SystemExit(f"{name} failed: {run['error']}")
        for name in ("proposal", "risks", "decision"):
            print(f"\n{name.upper()}\n{ws.preview(name)['value']}")
    finally:
        await ws.stop()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("task", nargs="?", help="defaults to the sample in brief.json")
    args = parser.parse_args()
    task = args.task
    if task is None:
        task = json.loads((ROOT / "brief.json").read_text(encoding="utf-8"))["task"]
    asyncio.run(review(task))
