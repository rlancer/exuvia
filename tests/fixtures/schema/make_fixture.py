"""Make a database fixture for tests/test_schema_upgrade.py from released exuvia.

Each fixture is a SQLite dump (``<release>.sql``) of a project database as a
release of exuvia left it: made by that release's own code, with records it
wrote through its own ``Store`` and ``McpServers``. The test opens it under
the current code and checks that the upgrade ends where a new database
starts. Run from the repository root, with the release tags fetched
(``git fetch --tags``)::

    uv run python tests/fixtures/schema/make_fixture.py v0.4.1
    uv run python tests/fixtures/schema/make_fixture.py --base v0.4.1.sql \\
        v0.4.18 v0.4.51 v0.4.55 v0.4.64 v0.4.65 v0.4.72

The first makes ``v0.4.1.sql``: a new database made by 0.4.1, the first
release that recorded schema versions. The second opens that database with
each release in turn (those that added a store migration step, then the
latest), each seeding its own records, and writes ``v0.4.72.sql``, named by
the last: a database that has lived through those upgrades, as one in use
since 0.4.1 has. Each release's code is ``git archive <tag> exuvia``, run in a
process of its own.

The next one: when a release adds a migration step (to ``store.STEPS`` or
``agent_mcp.STEPS``), or before changing the schema again, add a fixture of
the latest release, made from the latest fixture::

    uv run python tests/fixtures/schema/make_fixture.py --base v0.4.72.sql v0.4.80

and keep the old ones: each is a database that exists somewhere.
"""

from __future__ import annotations

import argparse
import io
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
REPO = HERE.parents[2]

# Runs under the release's code: sys.argv = [-, package dir, database, tag].
SEED = r'''
import inspect, json, sys, time
sys.path.insert(0, sys.argv[1])
import exuvia
assert exuvia.__file__.startswith(sys.argv[1]), exuvia.__file__
from pathlib import Path
from exuvia import agent_mcp, store
from exuvia.db import SQLiteDatabase

db = SQLiteDatabase(Path(sys.argv[2]))
tag = sys.argv[3]
t = tag.replace(".", "_")             # v0_4_1
node = "n_" + t
s = store.Store(db)                   # how a project opens its database (store.open_store)

run_kw = {}
if "cascade_from" in inspect.signature(s.create_run).parameters:
    run_kw["cascade_from"] = {"node": "up_" + t, "id": "r0", "trigger": "manual"}
rid = s.create_run(node, "b_" + t, "manual", params={"day": "1"}, params_key="day=1",
                   started_by="ada", started_by_user="u-ada", **run_kw)
done = dict(status="success", started_at=time.time(), finished_at=time.time(), artifact_id="a_" + t,
            artifact_path=f".exuvia/artifacts/{node}/a_{t}.parquet", kind="table", rows=3,
            schema=[{"name": "x", "type": "int64"}], code_hash="h_" + t, inputs={})
if "logic_hash" in db.columns("runs"):
    done["logic_hash"] = "l_" + t
if "unique_key" in db.columns("runs"):
    done["unique_key"] = json.dumps(["x"])
if "emails" in db.columns("runs"):
    done["emails"] = json.dumps([{"subject": "Report " + t, "to": ["a@example.com"], "status": "sent"}])
s.update_run(rid, **done)
s.append_log(rid, f"made by {tag}\n")
s.create_run(node, "b_" + t, "schedule")  # still queued

part = node + "_p"
pid = s.create_run(part, "b_" + t, "schedule")
s.record_manifest(part, "", ({"2024": ("d_" + t, 2)},
                  [{"file": f".exuvia/artifacts/{part}/{t}.parquet", "partitions": ["2024"], "rows": 2}]),
                  pid, finished_at=time.time(), partition_by="year", kind="table", rows=2)

s.set_paused(node, True)
s.set_schedule_state(node, "0 * * * *", 1700000000.0)
s.mark_stored(f".exuvia/artifacts/{node}/a_{t}.parquet")
kw = {}
if "seen" in inspect.signature(s.save_agent_session).parameters:
    kw["seen"] = [[f"nodes/{node}.py", "h_" + t]]
# A release that writes `seen` cannot save a conversation in a database that
# lacks the column (#476): it seeds none there, as none could be saved.
if "seen" not in kw or "seen" in db.columns("agent_sessions"):
    s.save_agent_session("s_" + t, [{"role": "user", "content": "hello from " + tag}],
                         [{"type": "user", "text": "What does " + node + " do?"}],
                         started_by="ada", started_by_user="u-ada", **kw)
s.record_code([(f"nodes/{node}.py", node, None, "h_" + t, "def run():\n    return '" + tag + "'\n")],
              "api", author="ada", author_user="u-ada")
rev = s.code_revisions(path=f"nodes/{node}.py", limit=1)[0]["id"]
s.create_tag("tag_" + t, rev, "made by " + tag, author="ada", author_user="u-ada")
s.set_env_var("K_" + t.upper(), "value " + tag, secret=False, updated_by="ada")
if hasattr(s, "add_posts"):
    s.add_posts([{"id": "p_" + t, "run_id": rid, "node": node, "seq": 0, "trigger": "manual",
                  "params": {"day": "1"}, "params_key": "day=1", "started_by": "ada",
                  "created_at": time.time(), "body": "Posted by **" + tag + "**", "view": None}])
if hasattr(s, "set_node_state"):
    s.set_node_state(node, {"cursor": tag}, run_id=rid)
if hasattr(s, "record_published"):
    s.record_published(node, "day=1", "wh:t_" + t, {"": ("a_" + t, 3)}, (), "c_" + t)
    s.set_publish_status(node, "day=1", "wh:t_" + t, run_id=rid, artifact_id="a_" + t, ok=True,
                         error=None, commit_id="c_" + t)

mcp = agent_mcp.McpServers(db, people=True, allow_private=True)
name = "m" + t[1:]                    # m0_4_1
mcp.put("u-ada", name, url="https://mcp.example.com/" + t, headers={"X-Key": "secret-" + t})
mcp.put_preset("p" + t[1:], url="https://mcp.example.com/" + t, description="made by " + tag, headers=["X-Key"])
print(json.dumps({"store": len(store.STEPS), "agent_mcp": len(agent_mcp.STEPS)}))
'''


def release(tag: str, into: Path) -> Path:
    """The ``exuvia`` package as released at ``tag``."""
    data = subprocess.run(["git", "archive", tag, "exuvia"], cwd=REPO, capture_output=True, check=True).stdout
    with tarfile.open(fileobj=io.BytesIO(data)) as tar:
        tar.extractall(into / tag, filter="data")
    return into / tag


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base", help="start from this fixture (a file in this folder) instead of a new database")
    ap.add_argument("tags", nargs="+", help="the releases that open and seed it, in order; the last names the fixture")
    args = ap.parse_args()
    header = [
        "-- A project database as exuvia left it, for tests/test_schema_upgrade.py.",
        "-- Made by tests/fixtures/schema/make_fixture.py (its docstring says how to make the next one):",
        f"--   make_fixture.py {'--base ' + args.base + ' ' if args.base else ''}{' '.join(args.tags)}",
    ]
    with tempfile.TemporaryDirectory() as tmp:
        work = Path(tmp)
        path = work / "exuvia.db"
        seeded: list[str] = []
        if args.base:
            text = (HERE / args.base).read_text()
            seeded = next(line for line in text.splitlines() if line.startswith("-- seeded by:")).split(":")[1].split()
            con = sqlite3.connect(path)
            con.executescript(text)
            con.close()
        for tag in args.tags:
            out = subprocess.run(
                [sys.executable, "-c", SEED, str(release(tag, work)), str(path), tag],
                capture_output=True, text=True, check=False,
            )
            if out.returncode:
                sys.exit(f"{tag}: {out.stderr}")
            print(tag, out.stdout.strip())
            seeded.append(tag)
        con = sqlite3.connect(path)
        versions = dict(con.execute("select component, version from exuvia_schema order by component"))
        dump = "\n".join(con.iterdump())
        con.close()
    header += [
        "-- seeded by: " + " ".join(seeded),
        "-- schema versions: " + " ".join(f"{k}={v}" for k, v in versions.items()),
    ]
    target = HERE / f"{args.tags[-1]}.sql"
    target.write_text("\n".join(header) + "\n" + dump + "\n")
    print("wrote", target.relative_to(REPO))


if __name__ == "__main__":
    main()
