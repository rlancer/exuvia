"""Run history, schedules, agent sessions and code revisions.

The rows live in a ``Database`` (``db.py``): by default a SQLite file at
``.exuvia/exuvia.db`` in the project, or a shared SQLite or Postgres database
when ``EXUVIA_DB`` is set. Every row carries its project's scope, so one
database can hold many projects.

A node's *current* output is the artifact of its latest successful run **for a
given set of run parameters** (``params_key``; empty when the node depends on
no parameter). Staleness is derived from what that run consumed versus what is
current now, so there is no separate "dirty" flag to drift out of sync.

Environment variables (``env_vars``) are the project's own settings for its
nodes: API keys and the like, set in the workbench (see ``envvars.py``).

Code revisions record every version of the project's files (node files,
``exuvia.json``, ``AGENTS.md``) as it was saved. The text is kept once per
content hash in ``code_blobs``, keyed by the same hash runs record in
``code_hash``, so the exact source behind any run can be looked up. A code
tag (``code_tags``) names the whole project's code as of one revision.
"""

from __future__ import annotations

import json
import threading
import time
import uuid
import weakref
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable

from .db import Database, Migration, SQLiteDatabase, database_url, migrate, scope_prefix, shared_database

if TYPE_CHECKING:
    from .project import Project

# One dialect for every backend (see db.py). `project` is the scope column.
TABLES = {
    "runs": """create table if not exists runs (
    project text not null default '',
    id text not null,
    node text not null,
    batch_id text,
    trigger text not null,
    status text not null,
    queued_at double precision not null,
    started_at double precision,
    finished_at double precision,
    code_hash text,
    inputs text,            -- json {dep: artifact_id}
    artifact_id text,
    artifact_path text,     -- relative to the project root
    kind text,              -- table | json | multi | none (pickle: written by older versions, never read)
    rows integer,
    schema text,            -- json [{name, type}]
    log text default '',
    error text,
    params text,            -- json {name: value}: the parameters this node depends on
    params_key text not null default '',
    started_by text,        -- the signed-in person who started it, or whose run cascaded into it, by name (see auth.py)
    started_by_user text,   -- the same person's user id (users.py)
    version integer,        -- a partitioned node's output: its manifest version (output_partitions; 0: empty)
    partition_by text,      -- and the column it is partitioned by
    unique_key text,        -- json [column]: the key its whole output was checked against (keys.py)
    logic_hash text,        -- code_hash with descriptions taken out (project.logic_text): what freshness compares
    emails text,            -- json [{subject, to, status, error, refused, left_out}]: what became of each exuvia.email (mail.Outcomes)
    cascade_from text,      -- a cascade's: json {node, id, trigger} of the run that set it off (trigger as timeline.as_trigger resolves it)
    authorized_by text,     -- delegated schedule: the user who authorized it, by name (delegation.py)
    authorized_by_user text, -- delegated schedule: the authorizing user's stable hub id (users.py)
    restricted_to_user text, -- private delegated output policy (#588): stable hub id of the only non-admin user who may view this run's output
    receipt text,           -- json run receipt (submitted_by, submitted_at, counts; #740/#741)
    expired_at double precision, -- when superseded output payload was expired (#742); null while retained
    expired_by text,        -- who expired this run's output payload (#742)
    boundary text,          -- where its last attempt ran: server | executor | pool:<name> | runner:<label> | database | none (Workspace._place)
    search_index text,      -- json search index sidecar descriptor (search_index.py)
    primary key (project, id)
)""",
    "schedules": """create table if not exists schedules (
    project text not null default '',
    node text not null,
    paused integer not null default 0,
    primary key (project, node)
)""",
    "schedule_state": """create table if not exists schedule_state (
    project text not null default '',
    node text not null,
    cron text not null,
    last_fired double precision not null,   -- also "first seen" for a new/changed cron
    primary key (project, node)
)""",
    "schedule_authorizations": """create table if not exists schedule_authorizations (
    project text not null default '',
    node text not null,
    user_id text not null,                  -- authorizing user's stable hub id (users.py)
    user_name text not null,                -- their display name when they authorized it
    code_hash text not null,                -- files_hash of approved node, helpers, ancestors and dependencies
    covered_files text not null,            -- json {rel_path: sha256}
    authorized_at double precision not null,
    revoked_at double precision,            -- null while active; set when revoked so delegation stays paused
    revoked_by text,                        -- who revoked it (user id or name)
    primary key (project, node)
)""",
    "agent_sessions": """create table if not exists agent_sessions (
    project text not null default '',
    id text not null,
    history text not null,     -- json: provider message history
    events text not null,      -- json: UI transcript
    updated_at double precision not null,
    title text,                -- the first thing the person asked, shortened, for the list of conversations
    created_at double precision,
    started_by text,           -- the signed-in person who started it, by name (see auth.py); null when nobody was
    started_by_user text,      -- the same person's user id (users.py)
    seen text,                 -- json: [[file key, hash or null], ...], what the agent last read of each file
    primary key (project, id)
)""",
    "stored_artifacts": """create table if not exists stored_artifacts (
    project text not null default '',
    path text not null,        -- artifact_path of an output that is in the remote artifact store
    bytes integer,             -- durable byte size recorded when uploaded (or verified); null for older records
    uploaded_at double precision, -- when it was uploaded to the remote store
    manifest text,             -- json manifest for multi-output parts uploaded independently; null for single-file/legacy
    primary key (project, path)
)""",
    "artifact_upload_failures": """create table if not exists artifact_upload_failures (
    project text not null default '',
    path text not null,        -- artifact_path whose upload to the remote store last failed
    error text not null,       -- why the upload failed
    attempted_at double precision not null,
    primary key (project, path)
)""",
    "code_blobs": """create table if not exists code_blobs (
    project text not null default '',
    hash text not null,        -- project._hash(source), the same value runs.code_hash holds
    source text not null,
    primary key (project, hash)
)""",
    "code_revisions": """create table if not exists code_revisions (
    project text not null default '',
    id text not null,
    path text not null,        -- relative to the project root: nodes/x.py, views/v/App.tsx, exuvia.json, ...
    node text,                 -- node name for a node file
    hash text,                 -- code_blobs.hash; null when the file was deleted
    origin text not null,      -- who saved it: agent, api, file, load, template, restore, ...
    saved_at double precision not null,
    view_name text,            -- view name for a file under views/<name>/
    author text,               -- the signed-in person who saved it, by name (see auth.py); null when nobody was
    author_user text,          -- the same person's user id (users.py)
    primary key (project, id)
)""",
    # A name for the whole project's code as of one revision (git's tags):
    # every file's latest revision up to and including it. Never moved: a
    # tag is deleted and made again instead, so a name always meant one thing.
    "code_tags": """create table if not exists code_tags (
    project text not null default '',
    name text not null,        -- v1, q3-review, ...: one per project (see revisions.TAG_NAME)
    revision text not null,    -- code_revisions.id: the last revision of the save it was made at
    message text,              -- what it marks, in words
    author text,               -- the signed-in person who made it, by name (see auth.py)
    author_user text,          -- the same person's user id (users.py)
    created_at double precision not null,
    primary key (project, name)
)""",
    "env_vars": """create table if not exists env_vars (
    project text not null default '',
    name text not null,        -- an environment variable every node of the project gets (see envvars.py)
    value text not null,       -- a secret's is encrypted: enc:v1:<key id>:<token> (envvars.Keyring)
    secret integer not null default 1,   -- 1: never shown again once saved, and hidden in run logs
    updated_at double precision not null,
    updated_by text,           -- the signed-in person who last set it, by name (see auth.py)
    locked integer not null default 0,   -- 1: agents may not propose changes via request_env (#609)
    primary key (project, name)
)""",
    # A partitioned node's output (partitioned.py), one manifest version per
    # successful run that changed it. A row is part of every version from
    # `since` up to, not including, `until`, so storage grows with the
    # partitions written, not with partitions times runs.
    "output_partitions": """create table if not exists output_partitions (
    project text not null default '',
    node text not null,
    params_key text not null default '',
    value text not null,       -- one partition: the partition column's value as text
    digest text not null,      -- SHA-256 of its rows as text, sorted (partitioned.py)
    rows integer not null,
    since integer not null,    -- the version that wrote it
    until integer,             -- the version that replaced or dropped it; null while current
    primary key (project, node, params_key, value, since)
)""",
    "output_files": """create table if not exists output_files (
    project text not null default '',
    node text not null,
    params_key text not null default '',
    file text not null,        -- a Parquet chunk, relative to the project root (.exuvia/artifacts/<node>/<sha>.parquet)
    partitions text not null,  -- json: the partition values it holds
    rows integer not null,
    since integer not null,
    until integer,
    primary key (project, node, params_key, file, since)
)""",
    # What a node keeps between its runs (exuvia.state()): a cursor, a work
    # queue, when each item was last checked. Written only when the run that
    # changed it succeeds.
    "node_state": """create table if not exists node_state (
    project text not null default '',
    node text not null,
    data text not null,           -- json object
    run_id text,                  -- the run that wrote it; null when set through the API
    updated_at double precision not null,
    updated_by text,              -- the signed-in person who set it through the API, by name
    primary key (project, node)
)""",
    # What a node's output put in a destination table (destinations.py),
    # one row per partition (value '' for an output that isn't partitioned):
    # the digest of its rows when it was published, so a run publishes only
    # the partitions whose rows changed since.
    "published": """create table if not exists published (
    project text not null default '',
    node text not null,
    params_key text not null default '',
    target text not null,         -- <destination>:<table>, as the node's `publish` names it
    value text not null,          -- the partition, as text; '' for an output that isn't partitioned
    digest text not null,         -- the partition's digest (partitioned.py), or the output's artifact_id
    rows integer not null,
    commit_id text,               -- the destination's own id of the commit that wrote it
    published_at double precision not null,
    primary key (project, node, params_key, target, value)
)""",
    # The last time each node's output was published, or tried to be.
    "publish_status": """create table if not exists publish_status (
    project text not null default '',
    node text not null,
    params_key text not null default '',
    target text not null,
    run_id text,                  -- the run whose output it was
    artifact_id text,             -- that output's id
    attempted_at double precision not null,
    ok integer not null,
    error text,                   -- why it failed; null when it worked
    commit_id text,               -- the destination's id of the last commit that worked
    published_at double precision,  -- when the output last reached the destination in full
    primary key (project, node, params_key, target)
)""",
    "posts": """create table if not exists posts (
    project text not null default '',
    id text not null,
    run_id text not null,         -- the run that posted it (timeline.py): kept only when that run succeeded
    node text not null,
    seq integer not null,         -- its place among the run's posts
    trigger text not null,        -- the run's, or a cascade's the run it follows (timeline.as_trigger): runs someone asked for are hidden from the timeline unless asked for
    params text,                  -- json {name: value}: the run's parameters
    params_key text not null default '',
    started_by text,
    created_at double precision not null,
    body text not null,           -- Markdown
    view text,                    -- json: the view it shows, pinned (timeline.snapshot_view), or null
    primary key (project, id)
)""",
    "push_batches": """create table if not exists push_batches (
    project text not null default '',
    id text not null,
    idempotency_key text,
    nodes text not null,          -- json list of target push node names
    params text not null,         -- json {name: value}
    params_key text not null default '',
    note text,
    status text not null,         -- staging | committed | aborted
    created_at double precision not null,
    created_by text,
    created_by_user text,
    committed_at double precision,
    staged text not null,         -- json {node: {path, fmt, rows, schema, retract, ...}}
    result text,                  -- json committed response for idempotent retries
    primary key (project, id)
)""",
    "retention_audits": """create table if not exists retention_audits (
    project text not null default '',
    id text not null,
    applied_at double precision not null,
    applied_by text,
    applied_by_user text,
    scope_node text,              -- null for whole project, or a node name
    policy text not null,         -- json policy applied
    expired_runs integer not null default 0,
    reclaimed_local integer not null default 0,
    reclaimed_remote integer not null default 0,
    reclaimed_bytes integer not null default 0,
    retained_summary text not null, -- json summary of retained references (no expired payload)
    errors text,                  -- json list of non-fatal reclamation errors
    primary key (project, id)
)""",
    "source_files": """create table if not exists source_files (
    project text not null default '',
    id text not null,             -- opaque versioned reference: exf_<hex>
    run_id text not null,
    node text not null,
    params_key text not null default '',
    source_key text,              -- optional logical key/label (e.g. report-42)
    filename text not null,
    media_type text not null,
    size integer not null,
    sha256 text not null,
    rel_path text not null,       -- project-relative: .exuvia/artifacts/.files/ (uploaded) or .../<node>/files/ (attached by a run)
    created_at double precision not null,
    expired_at double precision,
    details text,                 -- json, a folder's file: {"version", "pages", "has_text"}
    added_by text,                -- who uploaded it (a label), and their uid
    added_by_user text,
    erased_at double precision,   -- deleted for good by a person: its bytes are gone
    erased_by text,
    primary key (project, id)
)""",
    # The rows of an editable table (tables.py) as they are now. They belong to
    # the node's name, not to its runs: no refresh, retention or change to its
    # code removes them.
    "table_rows": """create table if not exists table_rows (
    project text not null default '',
    node text not null,
    row_key text not null,        -- json {key column: value} (tablespec.row_key)
    data text not null,           -- json {column: value}: only the columns somebody set
    revision integer not null,    -- the save that last changed it (table_saves)
    updated_at double precision not null,
    updated_by text,              -- the signed-in person who saved it, by name, and their user id
    updated_by_user text,
    by_agent text,                -- the kind of agent that saved it for them (table_saves); null: they did
    primary key (project, node, row_key)
)""",
    # Every save of an editable table: one numbered revision, whole or not at all.
    "table_saves": """create table if not exists table_saves (
    project text not null default '',
    node text not null,
    revision integer not null,
    request_id text not null,     -- the browser's name for it: sent twice, it is saved once
    request_hash text not null,   -- of what was asked, so another request can't pass for it
    saved_at double precision not null,
    saved_by text,
    saved_by_user text,
    reverts integer,              -- the revision it undoes
    by_agent text,                -- saved by an agent, for saved_by: agent (the workbench's), mcp, api; null: by hand
    primary key (project, node, revision)
)""",
    "table_changes": """create table if not exists table_changes (
    project text not null default '',
    node text not null,
    revision integer not null,
    row_key text not null,
    before text,                  -- json, the row as it was; null: it wasn't there
    after text,                   -- json, the row as saved; null: deleted
    primary key (project, node, revision, row_key)
)""",
}

INDEXES = (
    "create index if not exists runs_node on runs(project, node, queued_at)",
    "create index if not exists runs_node_key on runs(project, node, params_key, queued_at)",
    "create index if not exists runs_recent on runs(project, queued_at)",
    "create index if not exists runs_success on runs(project, node, params_key, status, finished_at)",
    "create index if not exists code_revisions_path on code_revisions(project, path, saved_at)",
    "create index if not exists code_revisions_node on code_revisions(project, node, saved_at)",
    "create index if not exists code_revisions_view on code_revisions(project, view_name, saved_at)",
    "create index if not exists output_partitions_version on output_partitions(project, node, params_key, since)",
    "create index if not exists output_files_version on output_files(project, node, params_key, since)",
    "create index if not exists output_files_file on output_files(project, file)",
    "create index if not exists posts_time on posts(project, created_at)",
    "create index if not exists posts_node on posts(project, node, created_at)",
    # Covers the per-node counts every GET /project and timeline page make
    # (latest_posts, post_counts), so they read the index alone.
    "create index if not exists posts_trigger on posts(project, node, trigger, created_at)",
    "create index if not exists push_batches_idempotency on push_batches(project, idempotency_key)",
    "create index if not exists retention_audits_time on retention_audits(project, applied_at)",
    "create index if not exists source_files_run on source_files(project, run_id)",
    "create index if not exists source_files_node_key on source_files(project, node, source_key)",
    "create unique index if not exists table_saves_request on table_saves(project, node, request_id)",
    "create index if not exists table_changes_row on table_changes(project, node, row_key, revision)",
)

# Columns each table had before scopes existed, in order (for the rebuild).
LEGACY_COLUMNS = {
    "runs": (
        "id,node,batch_id,trigger,status,queued_at,started_at,finished_at,code_hash,inputs,"
        "artifact_id,artifact_path,kind,rows,schema,log,error,params,params_key"
    ),
    "schedules": "node,paused",
    "schedule_state": "node,cron,last_fired",
    "agent_sessions": "id,history,events,updated_at",
    "stored_artifacts": "path",
}

# Columns agent_sessions gained after it first shipped (all may be null).
AGENT_SESSION_ADDED = (
    ("title", "text"),
    ("created_at", "double precision"),
    ("started_by", "text"),
    ("started_by_user", "text"),
    ("seen", "text"),
)

# How long a conversation's title is in the list of conversations.
TITLE_CHARS = 80

RUN_COLS = (
    "id,node,batch_id,trigger,status,queued_at,started_at,finished_at,"
    "artifact_id,kind,rows,error,params,params_key,started_by,started_by_user,"
    "authorized_by,authorized_by_user,restricted_to_user,version,partition_by,unique_key,emails,cascade_from,"
    "receipt,expired_at,expired_by,boundary,search_index"
)

# Every runs column except ``project`` and ``log``: for status, output views and
# listings that never read the (potentially large) run log.
RUN_NO_LOG_COLS = (
    "id,node,batch_id,trigger,status,queued_at,started_at,finished_at,"
    "code_hash,inputs,artifact_id,artifact_path,kind,rows,schema,error,"
    "params,params_key,started_by,started_by_user,authorized_by,authorized_by_user,"
    "restricted_to_user,version,partition_by,unique_key,logic_hash,emails,cascade_from,"
    "receipt,expired_at,expired_by,boundary,search_index"
)

_LAST_RUN_COLS = (
    "id,status,trigger,queued_at,started_at,finished_at,error,rows,params,params_key,"
    "started_by,started_by_user,authorized_by,authorized_by_user,restricted_to_user"
)
_LAST_ATTEMPT_WHERE = (
    "status in ('success','failed') and not (status='failed' and error='cancelled' and started_at is null)"
)
# Pairs per batched lookup: 200 pairs = 400 bind parameters, well under SQLite's
# and Postgres's parameter limits while keeping large projects to a few queries.
_BATCH_CHUNK = 200

# One changed file for ``Store.record_code``: (path, node, view, hash,
# source). ``node`` / ``view`` name the node or view the file belongs to (or
# None); hash and source are None for a deletion.
CodeChange = tuple[str, str | None, str | None, str | None, str | None]

# One version of a partitioned output as ``Store.manifest`` reads it:
# ({value: (digest, rows)}, [{file, partitions, rows}]).
Manifest = tuple[dict[str, tuple[str, int]], list[dict[str, Any]]]

# Who changed the code, recorded on each revision.
ORIGIN_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789_-")


def clean_origin(origin: str | None, default: str) -> str:
    o = (origin or "").strip().lower()[:32]
    return o if o and set(o) <= ORIGIN_CHARS else default


_revision_lock = threading.Lock()
_last_revision_ns = 0


# The columns a code revision is read with; _revision names view_name "view".
REVISION_COLUMNS = "id, path, node, view_name, hash, origin, author, author_user, saved_at"


def _revision(row: dict[str, Any]) -> dict[str, Any]:
    row["view"] = row.pop("view_name")
    return row


def save_key(r: dict[str, Any]) -> tuple[Any, ...]:
    """What the revisions one save recorded share: its time, route and author."""
    return (r["saved_at"], r["origin"], r.get("author") or "", r.get("author_user") or "")


def saves(revisions: Iterable[dict[str, Any]]) -> list[list[dict[str, Any]]]:
    """Revisions (oldest first) grouped by the save that wrote them: one save
    records all its files at one time, by one person, through one route.
    The one definition of a save: ``exuvia mirror`` makes each group one git
    commit, and Store.save_end (where an exuvia tag points) uses it too."""
    out: list[list[dict[str, Any]]] = []
    for r in revisions:
        if out and save_key(out[-1][0]) == save_key(r):
            out[-1].append(r)
        else:
            out.append([r])
    return out


def revision_id() -> str:
    """A unique id that sorts after every id this process made before it.

    Revisions are read newest first by ``saved_at``, and two saves can share a
    ``saved_at``: the clock does not tick between them (``time.time()`` moves
    in 15.6 ms steps on Windows before Python 3.13) or one change records
    several files. The id breaks such ties in the order the revisions were
    written: 16 hex digits of a strictly increasing nanosecond counter, then
    16 random ones so ids from different processes cannot collide."""
    global _last_revision_ns
    with _revision_lock:
        _last_revision_ns = max(time.time_ns(), _last_revision_ns + 1)
        ns = _last_revision_ns
    return f"{ns:016x}{uuid.uuid4().hex[:16]}"


_prepared: "weakref.WeakSet[Any]" = weakref.WeakSet()



def prepare(db: Database) -> None:
    """Create or upgrade the schema once per database connection, by the
    ordered steps in ``STEPS`` (db.migrate: each runs once, the database
    records how many have, and processes starting together on a shared
    Postgres database wait for the first under its schema lock)."""
    if db in _prepared:
        return
    migrate(db, "store", STEPS)
    _prepared.add(db)


def _baseline(db: Database) -> None:
    """Step 1: what every database had before versions were recorded. The
    older checks bring a database from before then up to date, and every
    table and index is created in its latest shape, so a new database is
    complete after this step and the later ones find nothing to do."""
    _upgrade_legacy(db)
    for ddl in TABLES.values():
        db.query(ddl)
    for ddl in INDEXES:
        db.query(ddl)


def _upgrade_legacy(db: Database) -> None:
    """Project databases written before scopes existed: rebuild each table
    with the ``project`` column (rows keep the empty scope)."""
    cols = db.columns("runs")
    if cols and "params" not in cols:
        db.query("alter table runs add column params text")
    if cols and "params_key" not in cols:
        db.query("alter table runs add column params_key text not null default ''")
    if cols and "started_by" not in cols:  # from before signed-in users
        db.query("alter table runs add column started_by text")
    if cols and "started_by_user" not in cols:  # from before the user list
        db.query("alter table runs add column started_by_user text")
    if cols and "version" not in cols:  # from before partitioned outputs
        db.query("alter table runs add column version integer")
        db.query("alter table runs add column partition_by text")
    if cols and "unique_key" not in cols:  # from before keys
        db.query("alter table runs add column unique_key text")
    if cols and "logic_hash" not in cols:  # from before description edits kept nodes fresh
        db.query("alter table runs add column logic_hash text")
    cols = db.columns("code_revisions")
    if cols and "view_name" not in cols:  # from before views existed
        db.query("alter table code_revisions add column view_name text")
    if cols and "author" not in cols:  # from before signed-in users
        db.query("alter table code_revisions add column author text")
    if cols and "author_user" not in cols:  # from before the user list
        db.query("alter table code_revisions add column author_user text")
    cols = db.columns("agent_sessions")
    for col, kind in AGENT_SESSION_ADDED:  # from before the list of conversations
        if cols and col not in cols:
            db.query(f"alter table agent_sessions add column {col} {kind}")
    for table, legacy in LEGACY_COLUMNS.items():
        have = db.columns(table)
        if not have or "project" in have:
            continue
        db.query(f"alter table {table} rename to {table}_legacy")
        db.query(TABLES[table])
        db.query(f"insert into {table} ({legacy}) select {legacy} from {table}_legacy")
        db.query(f"drop table {table}_legacy")  # its old indexes go with it


# The store's schema, step by step (see db.migrate for how to write one).
# To change it: change TABLES or INDEXES, the shape a new database gets, and
# append a step that brings an existing database to the same shape, checking
# first (a new one already has it), e.g.
#   def _runs_add_note(db): "note" in db.columns("runs") or db.query("alter table runs add column note text")
# A new table or index is one ``create ... if not exists`` from TABLES/INDEXES.
# Never only in TABLES or _upgrade_legacy: step 1 has already run on every
# existing database (#476). tests/test_schema_upgrade.py upgrades databases
# made by earlier releases and fails when one ends up unlike a new one.
def _add_posts(db: Database) -> None:
    """Step 2: the timeline's posts (timeline.py)."""
    db.query(TABLES["posts"])
    for ddl in INDEXES:
        if " on posts(" in ddl:
            db.query(ddl)


def _runs_add_emails(db: Database) -> None:
    """Step 3: what became of the emails a run sent (mail.Outcomes)."""
    if "emails" not in db.columns("runs"):
        db.query("alter table runs add column emails text")


def _add_indexes(db: Database) -> None:
    """Step 4: the project's latest runs (recent_runs, /api/runs), each
    node's last good run (last_success, which status() asks for every node)
    and each node's posts by trigger (latest_posts, post_counts: the
    snapshot and the timeline count them) without reading every row."""
    for ddl in INDEXES:
        if any(f" {name} " in ddl for name in ("runs_recent", "runs_success", "posts_trigger")):
            db.query(ddl)


def _runs_add_cascade_from(db: Database) -> None:
    """Step 5: the run a cascade follows (#447)."""
    if "cascade_from" not in db.columns("runs"):
        db.query("alter table runs add column cascade_from text")


def _add_state_and_publishing(db: Database) -> None:
    """Step 6: what nodes keep between runs (#464) and what they published (#463)."""
    for table in ("node_state", "published", "publish_status"):
        db.query(TABLES[table])


def _agent_sessions_add_seen(db: Database) -> None:
    """Step 7: what a conversation's agent last read of each file (agent.py).
    The column went into the new table and the legacy upgrade in step 1 only
    (0.4.59), so a database that had run step 1 before then lacked it (#476).
    tests/test_schema_upgrade.py compares upgraded databases with new ones."""
    if "seen" not in db.columns("agent_sessions"):
        db.query("alter table agent_sessions add column seen text")


def _stored_artifacts_metadata(db: Database) -> None:
    """Step 8: record remote artifact byte sizes, upload timestamps,
    multi-output manifests (#565), and failed upload attempts (#566)."""
    cols = db.columns("stored_artifacts")
    for col, kind in (("bytes", "integer"), ("uploaded_at", "double precision"), ("manifest", "text")):
        if cols and col not in cols:
            db.query(f"alter table stored_artifacts add column {col} {kind}")
    db.query(TABLES["artifact_upload_failures"])


def _add_schedule_authorizations(db: Database) -> None:
    """Step 9: delegated schedule identity authorizations (#576) and separate
    authorizing-user columns on runs."""
    cols = db.columns("runs")
    for col in ("authorized_by", "authorized_by_user"):
        if cols and col not in cols:
            db.query(f"alter table runs add column {col} text")
    db.query(TABLES["schedule_authorizations"])


def _runs_add_restricted_to_user(db: Database) -> None:
    """Step 10: private delegated output policy (#588)."""
    cols = db.columns("runs")
    if cols and "restricted_to_user" not in cols:
        db.query("alter table runs add column restricted_to_user text")


def _env_vars_add_locked(db: Database) -> None:
    """Step 11: per-variable lock stopping agents from proposing changes via request_env (#609)."""
    cols = db.columns("env_vars")
    if cols and "locked" not in cols:
        db.query("alter table env_vars add column locked integer not null default 0")


def _add_push_batches_retention_and_files(db: Database) -> None:
    """Step 12: atomic push batches (#743), run receipts (#740/#741),
    output retention/expiration (#742), and versioned source files (#737)."""
    cols = db.columns("runs")
    for col, kind in (("receipt", "text"), ("expired_at", "double precision"), ("expired_by", "text")):
        if cols and col not in cols:
            db.query(f"alter table runs add column {col} {kind}")
    db.query(TABLES["push_batches"])
    db.query("create index if not exists push_batches_idempotency on push_batches(project, idempotency_key)")
    db.query(TABLES["retention_audits"])
    db.query("create index if not exists retention_audits_time on retention_audits(project, applied_at)")
    db.query(TABLES["source_files"])
    db.query("create index if not exists source_files_run on source_files(project, run_id)")
    db.query("create index if not exists source_files_node_key on source_files(project, node, source_key)")


def _runs_add_boundary(db: Database) -> None:
    """Step 13: where a run's code ran (#791)."""
    cols = db.columns("runs")
    if cols and "boundary" not in cols:
        db.query("alter table runs add column boundary text")


def _runs_add_search_index(db: Database) -> None:
    """Step 14: declarative document search index sidecar metadata on runs."""
    cols = db.columns("runs")
    if cols and "search_index" not in cols:
        db.query("alter table runs add column search_index text")


def _source_files_add_folder_columns(db: Database) -> None:
    """Step 15: what a folder of files keeps of each file, who added it, and who deleted it for good."""
    cols = db.columns("source_files")
    for col, kind in (
        ("details", "text"), ("added_by", "text"), ("added_by_user", "text"),
        ("erased_at", "double precision"), ("erased_by", "text"),
    ):
        if cols and col not in cols:
            db.query(f"alter table source_files add column {col} {kind}")


def _add_editable_tables(db: Database) -> None:
    """Step 16: the rows people enter in editable tables, and every save of them (tables.py)."""
    for table in ("table_rows", "table_saves", "table_changes"):
        db.query(TABLES[table])
    for ddl in INDEXES:
        if " on table_saves(" in ddl or " on table_changes(" in ddl:
            db.query(ddl)


def _editable_tables_add_by_agent(db: Database) -> None:
    """Step 17: which rows of editable tables, and which saves of them, are an agent's."""
    for table in ("table_rows", "table_saves"):
        cols = db.columns(table)
        if cols and "by_agent" not in cols:
            db.query(f"alter table {table} add column by_agent text")


STEPS: tuple[Migration, ...] = (
    _baseline, _add_posts, _runs_add_emails, _add_indexes, _runs_add_cascade_from, _add_state_and_publishing,
    _agent_sessions_add_seen, _stored_artifacts_metadata, _add_schedule_authorizations, _runs_add_restricted_to_user,
    _env_vars_add_locked, _add_push_batches_retention_and_files, _runs_add_boundary, _runs_add_search_index,
    _source_files_add_folder_columns, _add_editable_tables, _editable_tables_add_by_agent,
)


def open_store(project: "Project") -> "Store":
    """The store for ``project``, in whichever database ``EXUVIA_DB`` names."""
    url = database_url()
    if not url:
        return Store(SQLiteDatabase(project.state_dir / "exuvia.db"), scope="", owns_db=True)
    return Store(shared_database(url), scope=project_scope(project.root.name), owns_db=False)


def project_scope(project_id: str) -> str:
    """The scope a hub project has in a shared database."""
    return scope_prefix() + project_id


class Store:
    def __init__(self, db: Database, scope: str = "", owns_db: bool = True):
        self.db = db
        self.scope = scope
        self._owns_db = owns_db
        prepare(db)

    def fail_interrupted(self, exclude_run_ids: set[str] | None = None) -> None:
        """Runs left queued or running by a process that died never finish;
        mark them failed, leaving any run currently active on another replica
        (``exclude_run_ids``) untouched."""
        skip = sorted(exclude_run_ids or ())
        if skip:
            ph = ",".join("?" for _ in skip)
            self._q(
                f"update runs set status='failed', error='interrupted (server restarted)', finished_at=? "
                f"where project=? and status in ('queued','running') and id not in ({ph})",
                (time.time(), self.scope, *skip),
            )
            return
        self._q(
            "update runs set status='failed', error='interrupted (server restarted)', finished_at=? "
            "where project=? and status in ('queued','running')",
            (time.time(), self.scope),
        )

    def _q(self, sql: str, args: Iterable[Any] = ()) -> list[dict[str, Any]]:
        return self.db.query(sql, tuple(args))

    def reopen(self) -> None:
        """A new app lifespan reuses the database object held by the routes."""
        if self._owns_db and isinstance(self.db, SQLiteDatabase):
            self.db.open()

    def close(self) -> None:
        if self._owns_db:
            self.db.close()

    def backup_to(self, target: Path) -> None:
        """A consistent copy of the database (safe while runs are writing).
        Only for a per-project SQLite file (``path`` is set)."""
        self.db.backup_to(target)

    def delete_all(self) -> None:
        """Remove every row of this scope (the project is being deleted)."""
        with self.db.transaction():
            for table in TABLES:
                self._q(f"delete from {table} where project=?", (self.scope,))

    # -- runs --------------------------------------------------------------
    def create_run(
        self,
        node: str,
        batch_id: str,
        trigger: str,
        params: dict[str, Any] | None = None,
        params_key: str = "",
        started_by: str | None = None,
        started_by_user: str | None = None,
        cascade_from: dict[str, Any] | None = None,
        authorized_by: str | None = None,
        authorized_by_user: str | None = None,
        restricted_to_user: str | None = None,
    ) -> str:
        """A queued run. ``cascade_from``: for a cascade, the run that set it
        off, ``{node, id, trigger}``. ``authorized_by`` / ``authorized_by_user``:
        for a delegated scheduled run, the user who authorized it (separate
        from ``trigger`` and ``started_by``)."""
        run_id = uuid.uuid4().hex[:12]
        self._q(
            "insert into runs (project, id, node, batch_id, trigger, status, queued_at, params, params_key, "
            "started_by, started_by_user, cascade_from, authorized_by, authorized_by_user, restricted_to_user) "
            "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self.scope, run_id, node, batch_id, trigger, "queued", time.time(),
                json.dumps(params or {}, sort_keys=True), params_key, started_by, started_by_user,
                json.dumps(cascade_from, sort_keys=True) if cascade_from else None,
                authorized_by, authorized_by_user, restricted_to_user,
            ),
        )
        return run_id

    def ran_with(self, node: str, params_key: str, params: dict[str, Any]) -> bool | None:
        """Whether ``node`` has a successful run (under ``params_key``) with
        exactly ``params`` recorded: a partitioned node's runs record the
        values of its own parameters, which don't split its output. None
        when none of its runs records any parameter (runs from before they
        did): nothing is known."""
        rows = self._q(
            "select params from runs where project=? and node=? and params_key=? and status='success' "
            "and (params=? or (params is not null and params != '{}')) order by params=? desc limit 1",
            (self.scope, node, params_key, json.dumps(params, sort_keys=True), json.dumps(params, sort_keys=True)),
        )
        if not rows:
            return None
        return json.loads(rows[0]["params"] or "{}") == params

    def update_run(self, run_id: str, **fields: Any) -> None:
        if not fields:
            return
        for k in ("inputs", "schema", "receipt", "search_index"):
            if k in fields and not isinstance(fields[k], str) and fields[k] is not None:
                fields[k] = json.dumps(fields[k])
        cols = ", ".join(f"{k}=?" for k in fields)
        self._q(f"update runs set {cols} where project=? and id=?", (*fields.values(), self.scope, run_id))

    def append_log(self, run_id: str, text: str) -> None:
        self._q("update runs set log = coalesce(log,'') || ? where project=? and id=?", (text, self.scope, run_id))

    def run(self, run_id: str) -> dict[str, Any] | None:
        rows = self._q("select * from runs where project=? and id=?", (self.scope, run_id))
        return _row(rows[0]) if rows else None

    def runs_for(self, node: str, limit: int = 30, params_key: str | None = None) -> list[dict[str, Any]]:
        where, args = "project=? and node=?", [self.scope, node]
        if params_key is not None:
            where += " and params_key=?"
            args.append(params_key)
        rows = self._q(f"select {RUN_COLS} from runs where {where} order by queued_at desc limit ?", (*args, limit))
        return [_row(r) for r in rows]

    def recent_runs(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._q(
            f"select {RUN_COLS} from runs where project=? order by queued_at desc limit ?", (self.scope, limit)
        )
        return [_row(r) for r in rows]

    def runs_by_batch(self, batch_id: str) -> list[dict[str, Any]]:
        rows = self._q(
            f"select {RUN_COLS} from runs where project=? and batch_id=? order by queued_at asc",
            (self.scope, batch_id),
        )
        return [_row(r) for r in rows]

    def last_success(self, node: str, params_key: str = "", *, include_log: bool = True) -> dict[str, Any] | None:
        # The newest is picked by id first: sorting whole rows would carry
        # every candidate's log through the sort (status() asks per node).
        cols = "*" if include_log else RUN_NO_LOG_COLS
        rows = self._q(
            f"select {cols} from runs where project=? and id=(select id from runs where project=? and node=? "
            "and params_key=? and status='success' order by finished_at desc limit 1)",
            (self.scope, self.scope, node, params_key),
        )
        return _row(rows[0]) if rows else None

    def last_successes(self, pairs: Iterable[tuple[str, str]]) -> dict[tuple[str, str], dict[str, Any]]:
        """The latest successful run (without ``log``) for each ``(node, params_key)``
        in ``pairs``, using ``runs_success`` per pair in one query per chunk."""
        unique = list(dict.fromkeys(pairs))
        out: dict[tuple[str, str], dict[str, Any]] = {}
        for i in range(0, len(unique), _BATCH_CHUNK):
            chunk = unique[i : i + _BATCH_CHUNK]
            values = ", ".join("(cast(? as text), cast(? as text))" for _ in chunk)
            flat = [x for pair in chunk for x in pair]
            rows = self._q(
                f"with wanted(node, params_key) as (values {values}) "
                f"select {RUN_NO_LOG_COLS} from runs where project=? and id in ("
                "select (select r.id from runs r where r.project=? and r.node=wanted.node "
                "and r.params_key=wanted.params_key and r.status='success' "
                "order by r.finished_at desc limit 1) from wanted)",
                (*flat, self.scope, self.scope),
            )
            for r in rows:
                d = _row(r)
                out[(d["node"], d["params_key"])] = d
        return out

    def run_with_artifact(self, node: str, artifact_id: str) -> dict[str, Any] | None:
        """The latest successful run of ``node`` whose output is ``artifact_id``,
        preferring a non-expired run when an active run shares the same content."""
        rows = self._q(
            "select * from runs where project=? and node=? and artifact_id=? and status='success' "
            "order by case when expired_at is null then 0 else 1 end asc, finished_at desc limit 1",
            (self.scope, node, artifact_id),
        )
        return _row(rows[0]) if rows else None

    def last_run(self, node: str, params_key: str = "") -> dict[str, Any] | None:
        rows = self._q(
            f"select {_LAST_RUN_COLS} "
            "from runs where project=? and node=? and params_key=? order by queued_at desc limit 1",
            (self.scope, node, params_key),
        )
        return _row(rows[0]) if rows else None

    def last_runs(self, pairs: Iterable[tuple[str, str]]) -> dict[tuple[str, str], dict[str, Any]]:
        """``last_run`` for each ``(node, params_key)`` in ``pairs``, using
        ``runs_node_key`` per pair in one query per chunk."""
        unique = list(dict.fromkeys(pairs))
        out: dict[tuple[str, str], dict[str, Any]] = {}
        for i in range(0, len(unique), _BATCH_CHUNK):
            chunk = unique[i : i + _BATCH_CHUNK]
            values = ", ".join("(cast(? as text), cast(? as text))" for _ in chunk)
            flat = [x for pair in chunk for x in pair]
            rows = self._q(
                f"with wanted(node, params_key) as (values {values}) "
                f"select node, {_LAST_RUN_COLS} from runs where project=? and id in ("
                "select (select r.id from runs r where r.project=? and r.node=wanted.node "
                "and r.params_key=wanted.params_key order by r.queued_at desc limit 1) from wanted)",
                (*flat, self.scope, self.scope),
            )
            for r in rows:
                d = _row(r)
                node = d.pop("node")
                out[(node, d["params_key"])] = d
        return out

    def last_by_trigger(self, node: str, trigger: str) -> dict[str, Any] | None:
        """The latest run of ``node`` that ``trigger`` started (``schedule``,
        ``live``, ...), for any parameter set."""
        rows = self._q(
            f"select {_LAST_RUN_COLS} "
            "from runs where project=? and node=? and trigger=? order by queued_at desc limit 1",
            (self.scope, node, trigger),
        )
        return _row(rows[0]) if rows else None

    def last_by_triggers(self, nodes: Iterable[str], trigger: str) -> dict[str, dict[str, Any]]:
        """``last_by_trigger`` for each node in ``nodes``, in one query per chunk."""
        unique = list(dict.fromkeys(nodes))
        out: dict[str, dict[str, Any]] = {}
        for i in range(0, len(unique), _BATCH_CHUNK):
            chunk = unique[i : i + _BATCH_CHUNK]
            values = ", ".join("(cast(? as text))" for _ in chunk)
            rows = self._q(
                f"with wanted(node) as (values {values}) "
                f"select node, {_LAST_RUN_COLS} from runs where project=? and id in ("
                "select (select r.id from runs r where r.project=? and r.node=wanted.node "
                "and r.trigger=? order by r.queued_at desc limit 1) from wanted)",
                (*chunk, self.scope, self.scope, trigger),
            )
            for r in rows:
                d = _row(r)
                node = d.pop("node")
                out[node] = d
        return out

    def last_attempt(self, node: str, params_key: str = "") -> dict[str, Any] | None:
        """The latest run that executed the node's code: one that succeeded or
        failed. Runs that were cached or skipped, are still queued, or were
        cancelled before they started didn't try, so they say nothing about
        whether the node works."""
        rows = self._q(
            f"select id,status,queued_at,error from runs where project=? and node=? and params_key=? "
            f"and {_LAST_ATTEMPT_WHERE} "
            "order by queued_at desc limit 1",
            (self.scope, node, params_key),
        )
        return _row(rows[0]) if rows else None

    def last_attempts(self, pairs: Iterable[tuple[str, str]]) -> dict[tuple[str, str], dict[str, Any]]:
        """``last_attempt`` for each ``(node, params_key)`` in ``pairs``, using
        ``runs_node_key`` per pair in one query per chunk."""
        unique = list(dict.fromkeys(pairs))
        out: dict[tuple[str, str], dict[str, Any]] = {}
        for i in range(0, len(unique), _BATCH_CHUNK):
            chunk = unique[i : i + _BATCH_CHUNK]
            values = ", ".join("(cast(? as text), cast(? as text))" for _ in chunk)
            flat = [x for pair in chunk for x in pair]
            rows = self._q(
                f"with wanted(node, params_key) as (values {values}) "
                "select node, params_key, id, status, queued_at, error from runs where project=? and id in ("
                "select (select r.id from runs r where r.project=? and r.node=wanted.node "
                f"and r.params_key=wanted.params_key and {_LAST_ATTEMPT_WHERE} "
                "order by r.queued_at desc limit 1) from wanted)",
                (*flat, self.scope, self.scope),
            )
            for r in rows:
                d = _row(r)
                key = (d.pop("node"), d.pop("params_key"))
                out[key] = d
        return out

    def history(self, node: str, limit: int = 400, until: float | None = None) -> list[dict[str, Any]]:
        """The current output of ``node`` for every parameter set it has run
        with: one row per ``params_key``, most recent first. ``until``: as
        it was at that time (no run that finished after it)."""
        cut, args = ("and finished_at <= ?", (until,)) if until is not None else ("", ())
        rows = self._q(
            "select * from (select runs.*, row_number() over (partition by params_key order by finished_at desc) rn "
            f"from runs where project=? and node=? and status='success' and expired_at is null {cut}) latest where rn=1 "
            "order by finished_at desc limit ?",
            (self.scope, node, *args, limit),
        )
        out = []
        for r in rows:
            d = _row(r)
            d.pop("rn", None)
            d.pop("log", None)
            d.pop("project", None)
            out.append(d)
        return out

    # -- timeline (timeline.py) ----------------------------------------------
    def add_posts(self, rows: list[dict[str, Any]]) -> None:
        with self.db.transaction():
            for r in rows:
                self._q(
                    "insert into posts (project, id, run_id, node, seq, trigger, params, params_key, started_by, "
                    "created_at, body, view) values (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        self.scope, r["id"], r["run_id"], r["node"], r["seq"], r["trigger"],
                        json.dumps(r.get("params") or {}, sort_keys=True), r.get("params_key") or "",
                        r.get("started_by"), r["created_at"], r["body"],
                        json.dumps(r["view"]) if r.get("view") is not None else None,
                    ),
                )

    def posts(
        self,
        *,
        nodes: list[str] | None = None,
        triggers: Iterable[str] | None = None,
        run_id: str | None = None,
        before: float | None = None,
        since: float | None = None,
        limit: int = 50,
    ) -> list[dict[str, Any]]:
        """Posts newest first (a run's own in the order it posted them)."""
        where, args = ["project=?"], [self.scope]
        if nodes is not None:
            if not nodes:
                return []
            where.append(f"node in ({','.join('?' * len(nodes))})")
            args.extend(nodes)
        if triggers is not None:
            only = list(triggers)
            marks = ",".join("?" * len(only)) or "''"
            where.append(f"trigger in ({marks})")
            args.extend(only)
        if run_id is not None:
            where.append("run_id=?")
            args.append(run_id)
        if before is not None:
            where.append("created_at < ?")
            args.append(before)
        if since is not None:
            where.append("created_at >= ?")
            args.append(since)
        rows = self._q(
            f"select * from posts where {' and '.join(where)} order by created_at desc, seq asc limit ?",
            (*args, limit),
        )
        return [_post(r) for r in rows]

    def post(self, post_id: str) -> dict[str, Any] | None:
        rows = self._q("select * from posts where project=? and id=?", (self.scope, post_id))
        return _post(rows[0]) if rows else None

    def post_counts(self, automatic: Iterable[str]) -> dict[str, Any]:
        """``nodes``: each node's number of posts, whoever started the run;
        ``by_hand``: how many came from runs without one of the
        ``automatic`` triggers, and ``nodes_by_hand`` how many of each
        node's did."""
        auto = list(automatic)
        marks = ",".join("?" * len(auto)) or "''"
        rows = self._q(
            f"select node, count(*) n, sum(case when trigger in ({marks}) then 0 else 1 end) h "
            "from posts where project=? group by node",
            (*auto, self.scope),
        )
        return {
            "nodes": {r["node"]: int(r["n"]) for r in rows},
            "nodes_by_hand": {r["node"]: int(r["h"] or 0) for r in rows if r["h"]},
            "by_hand": sum(int(r["h"] or 0) for r in rows),
            "total": sum(int(r["n"]) for r in rows),
        }

    def latest_posts(self, automatic: Iterable[str]) -> dict[str, dict[str, Any]]:
        """Per node, when its newest post from a run with one of the
        ``automatic`` triggers was made (``at``) and how many such posts it
        has (``count``)."""
        auto = list(automatic)
        marks = ",".join("?" * len(auto)) or "''"
        rows = self._q(
            "select node, max(created_at) at, count(*) n from posts "
            f"where project=? and trigger in ({marks}) group by node",
            (self.scope, *auto),
        )
        return {r["node"]: {"at": r["at"], "count": int(r["n"])} for r in rows}

    def keep_blob(self, digest: str, source: str) -> None:
        """Keep ``source`` under its hash (``code_source``), as a saved
        version's is: what a timeline post's view pins."""
        self._q(
            "insert into code_blobs(project, hash, source) values(?,?,?) on conflict(project, hash) do nothing",
            (self.scope, digest, source),
        )

    # -- remote artifact store ------------------------------------------------
    def mark_stored(
        self,
        path: str,
        *,
        size: int | None = None,
        manifest: dict[str, Any] | None = None,
        uploaded_at: float | None = None,
    ) -> None:
        when = time.time() if uploaded_at is None else uploaded_at
        raw_manifest = json.dumps(manifest, separators=(",", ":")) if manifest is not None else None
        self._q(
            "insert into stored_artifacts(project, path, bytes, uploaded_at, manifest) values(?,?,?,?,?) "
            "on conflict(project, path) do update set "
            "bytes=coalesce(excluded.bytes, stored_artifacts.bytes), "
            "uploaded_at=coalesce(excluded.uploaded_at, stored_artifacts.uploaded_at), "
            "manifest=coalesce(excluded.manifest, stored_artifacts.manifest)",
            (self.scope, path, size, when, raw_manifest),
        )
        self._q("delete from artifact_upload_failures where project=? and path=?", (self.scope, path))

    def set_stored_bytes(self, path: str, size: int) -> None:
        """Backfill durable byte size on an already-recorded remote artifact without overwriting ``uploaded_at``."""
        self._q(
            "update stored_artifacts set bytes=? where project=? and path=? and bytes is null",
            (int(size), self.scope, path),
        )

    def record_upload_failure(self, path: str, error: str, *, attempted_at: float | None = None) -> None:
        when = time.time() if attempted_at is None else attempted_at
        self._q(
            "insert into artifact_upload_failures(project, path, error, attempted_at) values(?,?,?,?) "
            "on conflict(project, path) do update set error=excluded.error, attempted_at=excluded.attempted_at",
            (self.scope, path, str(error)[:1000], when),
        )

    def upload_failures(self) -> dict[str, dict[str, Any]]:
        rows = self._q(
            "select path, error, attempted_at from artifact_upload_failures where project=?",
            (self.scope,),
        )
        return {r["path"]: {"error": r["error"], "attempted_at": r["attempted_at"]} for r in rows}

    def stored_paths(self, *, include_parts: bool = False) -> set[str]:
        if not include_parts:
            return {r["path"] for r in self._q("select path from stored_artifacts where project=?", (self.scope,))}
        from .runner import manifest_part_rels

        recs = self.stored_records()
        paths = set(recs)
        for rel, rec in recs.items():
            paths.update(manifest_part_rels(rel, rec.get("manifest")))
        return paths

    def stored_records(self) -> dict[str, dict[str, Any]]:
        """Every output recorded in the remote store: path -> {bytes, uploaded_at, manifest}."""
        rows = self._q(
            "select path, bytes, uploaded_at, manifest from stored_artifacts where project=?",
            (self.scope,),
        )
        out: dict[str, dict[str, Any]] = {}
        for r in rows:
            manifest = None
            if r["manifest"]:
                try:
                    manifest = json.loads(r["manifest"])
                except ValueError:
                    manifest = None
            out[r["path"]] = {"bytes": r["bytes"], "uploaded_at": r["uploaded_at"], "manifest": manifest}
        return out

    def stored_manifest(self, path: str) -> dict[str, Any] | None:
        """The part manifest recorded for a multi-output artifact, or None."""
        rows = self._q(
            "select manifest from stored_artifacts where project=? and path=?",
            (self.scope, path),
        )
        if not rows or not rows[0]["manifest"]:
            return None
        try:
            data = json.loads(rows[0]["manifest"])
        except ValueError:
            return None
        return data if isinstance(data, dict) else None

    def unstored_outputs(self) -> list[str]:
        """Outputs recorded by successful runs (including search sidecars) not in the remote store yet."""
        rows = self._q(
            "select distinct artifact_path from runs where project=? and status='success' "
            "and artifact_path is not null "
            "and artifact_path not in (select path from stored_artifacts where project=?) "
            "union select distinct file from output_files where project=? "
            "and file not in (select path from stored_artifacts where project=?)",
            (self.scope, self.scope, self.scope, self.scope),
        )
        paths = [r["artifact_path"] for r in rows]
        paths += [r["rel_path"] for r in self._q(
            "select distinct rel_path from source_files where project=? and expired_at is null "
            "and rel_path not in (select path from stored_artifacts where project=?)", (self.scope, self.scope),
        )]
        seen = set(paths)
        stored = self.stored_paths()
        for r in self._q(
            "select search_index from runs where project=? and status='success' "
            "and expired_at is null and search_index is not null",
            (self.scope,),
        ):
            raw_si = r.get("search_index")
            try:
                si = json.loads(raw_si) if isinstance(raw_si, str) else raw_si
            except ValueError:
                continue
            rel = si.get("rel_path") if isinstance(si, dict) else None
            if isinstance(rel, str) and rel and rel not in stored and rel not in seen:
                seen.add(rel)
                paths.append(rel)
        return paths

    # -- storage (storage.py) ---------------------------------------------------
    def output_records(self) -> list[dict[str, Any]]:
        """Every successful run's output, oldest first: id, node, params_key,
        artifact_id, artifact_path (null for a partitioned one), version,
        kind, rows, finished_at and search_index."""
        return self._q(
            "select id, node, params_key, artifact_id, artifact_path, version, kind, rows, finished_at, search_index "
            "from runs where project=? and status='success' order by queued_at",
            (self.scope,),
        )

    def chunk_records(self) -> list[dict[str, Any]]:
        """Every chunk file any version of a partitioned output used:
        node, params_key, file, since and until (null while current)."""
        return self._q(
            "select node, params_key, file, partitions, since, until from output_files where project=?",
            (self.scope,),
        )

    def counts(self) -> dict[str, int]:
        """How many rows this project has in each table that grows with use."""
        tables = ("runs", "code_revisions", "code_blobs", "agent_sessions", "output_partitions", "output_files")
        selects = ", ".join(f"(select count(*) from {t} where project=?) as {t}" for t in tables)
        (row,) = self._q(f"select {selects}", (self.scope,) * len(tables))
        return {t: int(row[t]) for t in tables}

    def run_counts(self) -> dict[str, int]:
        """How many runs each node has had, by node."""
        rows = self._q("select node, count(*) as n from runs where project=? group by node", (self.scope,))
        return {r["node"]: int(r["n"]) for r in rows}

    def param_sets(self) -> list[dict[str, Any]]:
        """Every distinct parameter set any run has used."""
        rows = self._q(
            "select distinct params from runs where project=? and params is not null and params != '{}'",
            (self.scope,),
        )
        return [json.loads(r["params"]) for r in rows]

    # -- partitioned outputs (partitioned.py) ------------------------------------
    def manifest(self, node: str, params_key: str, version: int | None) -> Manifest:
        """The partitions ({value: (digest, rows)}) and files of one version
        of a partitioned output; empty for version None or 0."""
        if not version:
            return {}, []
        where = "project=? and node=? and params_key=? and since<=? and (until is null or until>?)"
        args = (self.scope, node, params_key, version, version)
        parts = {
            r["value"]: (r["digest"], int(r["rows"]))
            for r in self._q(f"select value, digest, rows from output_partitions where {where}", args)
        }
        return parts, self.manifest_files(node, params_key, version)

    def manifest_files(self, node: str, params_key: str, version: int | None) -> list[dict[str, Any]]:
        """``manifest``'s files alone (what a reader needs)."""
        if not version:
            return []
        rows = self._q(
            "select file, partitions, rows from output_files where project=? and node=? and params_key=? "
            "and since<=? and (until is null or until>?) order by file",
            (self.scope, node, params_key, version, version),
        )
        return [{"file": r["file"], "partitions": json.loads(r["partitions"]), "rows": int(r["rows"])} for r in rows]

    def _write_manifest_in_tx(self, node: str, params_key: str, new: Manifest, run_id: str, **run: Any) -> int:
        """Write a new partitioned manifest version and mark ``run_id`` successful
        inside an already-open transaction."""
        new_parts, new_files = new
        key = (self.scope, node, params_key)
        (row,) = self._q(
            "select max(v) as v from (select max(coalesce(until, since)) as v from output_partitions "
            "where project=? and node=? and params_key=? union all select max(coalesce(until, since)) "
            "from output_files where project=? and node=? and params_key=?) t",
            (*key, *key),
        )
        version = int(row["v"] or 0) + 1
        open_parts = {
            r["value"]: r["digest"]
            for r in self._q(
                "select value, digest from output_partitions where project=? and node=? and params_key=? "
                "and until is null",
                key,
            )
        }
        open_files = {
            r["file"]
            for r in self._q(
                "select file from output_files where project=? and node=? and params_key=? and until is null", key
            )
        }
        for value, digest in open_parts.items():
            if (new_parts.get(value) or (None,))[0] != digest:
                self._q(
                    "update output_partitions set until=? where project=? and node=? and params_key=? "
                    "and value=? and until is null",
                    (version, *key, value),
                )
        for value, (digest, rows) in new_parts.items():
            if open_parts.get(value) != digest:
                self._q(
                    "insert into output_partitions (project, node, params_key, value, digest, rows, since) "
                    "values (?,?,?,?,?,?,?)",
                    (*key, value, digest, rows, version),
                )
        kept = {f["file"] for f in new_files}
        for file in open_files - kept:
            self._q(
                "update output_files set until=? where project=? and node=? and params_key=? "
                "and file=? and until is null",
                (version, *key, file),
            )
        for f in new_files:
            if f["file"] not in open_files:
                self._q(
                    "insert into output_files (project, node, params_key, file, partitions, rows, since) "
                    "values (?,?,?,?,?,?,?)",
                    (*key, f["file"], json.dumps(f["partitions"]), f["rows"], version),
                )
        self.update_run(run_id, status="success", version=version, **run)
        return version

    def record_manifest(self, node: str, params_key: str, new: Manifest, run_id: str, **run: Any) -> int:
        """Record ``new`` as the next version of a partitioned output (what
        differs from the current version: partitions and files it no longer
        has are closed, new ones added) and mark run ``run_id`` successful
        with it (and ``run``'s other fields), in one transaction: a version
        exists only with its run. Returns the version."""
        with self.db.transaction():
            return self._write_manifest_in_tx(node, params_key, new, run_id, **run)

    # -- atomic push batches (#743) ------------------------------------------
    def create_push_batch(
        self,
        nodes: list[str],
        params: dict[str, Any],
        params_key: str,
        *,
        note: str | None = None,
        idempotency_key: str | None = None,
        created_by: str | None = None,
        created_by_user: str | None = None,
    ) -> dict[str, Any]:
        bid = uuid.uuid4().hex[:12]
        now = time.time()
        self._q(
            "insert into push_batches (project, id, idempotency_key, nodes, params, params_key, note, status, "
            "created_at, created_by, created_by_user, committed_at, staged, result) "
            "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self.scope, bid, idempotency_key, json.dumps(list(nodes)),
                json.dumps(params or {}, sort_keys=True), params_key, note, "staging",
                now, created_by, created_by_user, None, "{}", None,
            ),
        )
        out = self.push_batch(bid)
        assert out is not None
        return out

    def push_batch(self, batch_id: str) -> dict[str, Any] | None:
        rows = self._q("select * from push_batches where project=? and id=?", (self.scope, batch_id))
        return _push_batch(rows[0]) if rows else None

    def push_batch_by_idempotency(self, key: str) -> dict[str, Any] | None:
        if not key:
            return None
        rows = self._q(
            "select * from push_batches where project=? and idempotency_key=? order by created_at desc limit 1",
            (self.scope, key),
        )
        return _push_batch(rows[0]) if rows else None

    def update_push_batch(self, batch_id: str, **fields: Any) -> None:
        if not fields:
            return
        for k in ("nodes", "params", "staged", "result"):
            if k in fields and not isinstance(fields[k], str) and fields[k] is not None:
                fields[k] = json.dumps(fields[k])
        cols = ", ".join(f"{k}=?" for k in fields)
        self._q(f"update push_batches set {cols} where project=? and id=?", (*fields.values(), self.scope, batch_id))

    def commit_push_batch(
        self,
        batch_id: str,
        entries: list[dict[str, Any]],
        *,
        committed_at: float,
    ) -> dict[str, dict[str, Any]]:
        """Atomically record every target node's run (and partitioned manifest
        where applicable) inside ONE database transaction, then mark the batch
        ``committed``. Returns ``{node: run_dict}``."""
        with self.db.transaction():
            # Re-verify batch is still staging inside the transaction.
            rows = self._q("select status from push_batches where project=? and id=?", (self.scope, batch_id))
            if not rows:
                raise KeyError(f"no push batch {batch_id}")
            if rows[0]["status"] != "staging":
                raise RuntimeError(f"push batch {batch_id} is {rows[0]['status']}, not staging")
            for entry in entries:
                run_id = entry["run_id"]
                node = entry["node"]
                params_key = entry["params_key"]
                own_params = entry["params"]
                started_by = entry.get("started_by")
                started_by_user = entry.get("started_by_user")
                log_text = entry.get("log", "")
                fields = dict(entry["fields"])
                manifest = entry.get("manifest")  # (parts, files) or None
                self._q(
                    "insert into runs (project, id, node, batch_id, trigger, status, queued_at, started_at, "
                    "finished_at, code_hash, logic_hash, inputs, params, params_key, started_by, started_by_user, log) "
                    "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (
                        self.scope, run_id, node, batch_id, "push", "running",
                        committed_at, committed_at, committed_at,
                        entry.get("code_hash"), entry.get("logic_hash"), "{}",
                        json.dumps(own_params or {}, sort_keys=True), params_key,
                        started_by, started_by_user, log_text,
                    ),
                )
                if manifest is not None:
                    version = self._write_manifest_in_tx(
                        node, params_key, manifest, run_id,
                        **{k: v for k, v in fields.items() if k != "version"},
                        finished_at=committed_at,
                    )
                    fields["version"] = version
                else:
                    self.update_run(run_id, status="success", finished_at=committed_at, **fields)
                for sf in entry.get("source_files") or ():
                    self._insert_source_file_in_tx(sf)
            self._q(
                "update push_batches set status='committed', committed_at=? where project=? and id=?",
                (committed_at, self.scope, batch_id),
            )
        out: dict[str, dict[str, Any]] = {}
        for entry in entries:
            r = self.run(entry["run_id"])
            if r is not None:
                out[entry["node"]] = r
        return out

    # -- retention audits (#742) ---------------------------------------------
    def record_retention_audit(
        self,
        *,
        applied_by: str | None,
        applied_by_user: str | None,
        scope_node: str | None,
        policy: dict[str, Any],
        expired_runs: int,
        reclaimed_local: int,
        reclaimed_remote: int,
        reclaimed_bytes: int,
        retained_summary: dict[str, Any],
        errors: list[str] | None = None,
        applied_at: float | None = None,
    ) -> dict[str, Any]:
        aid = uuid.uuid4().hex[:12]
        when = time.time() if applied_at is None else applied_at
        self._q(
            "insert into retention_audits (project, id, applied_at, applied_by, applied_by_user, scope_node, "
            "policy, expired_runs, reclaimed_local, reclaimed_remote, reclaimed_bytes, retained_summary, errors) "
            "values (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                self.scope, aid, when, applied_by, applied_by_user, scope_node,
                json.dumps(policy, sort_keys=True), int(expired_runs), int(reclaimed_local),
                int(reclaimed_remote), int(reclaimed_bytes), json.dumps(retained_summary, sort_keys=True),
                json.dumps(errors or []),
            ),
        )
        return self.retention_audits(limit=1)[0]

    def retention_audits(self, limit: int = 50) -> list[dict[str, Any]]:
        rows = self._q(
            "select * from retention_audits where project=? order by applied_at desc limit ?",
            (self.scope, limit),
        )
        out: list[dict[str, Any]] = []
        for r in rows:
            d = dict(r)
            d.pop("project", None)
            for k in ("policy", "retained_summary", "errors"):
                if isinstance(d.get(k), str):
                    d[k] = json.loads(d[k])
            out.append(d)
        return out

    # -- versioned source files (#737) ---------------------------------------
    def _insert_source_file_in_tx(self, sf: dict[str, Any]) -> None:
        self._q(
            "insert into source_files (project, id, run_id, node, params_key, source_key, "
            "filename, media_type, size, sha256, rel_path, created_at, expired_at, details, added_by, added_by_user) "
            "values (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?) "
            "on conflict(project, id) do nothing",
            (
                self.scope, sf["id"], sf["run_id"], sf["node"], sf.get("params_key") or "",
                sf.get("source_key"), sf["filename"], sf["media_type"], int(sf["size"]),
                sf["sha256"], sf["rel_path"], float(sf.get("created_at") or time.time()), None,
                json.dumps(sf["details"]) if sf.get("details") else None, sf.get("added_by"), sf.get("added_by_user"),
            ),
        )

    def add_source_files(self, files: list[dict[str, Any]]) -> None:
        if not files:
            return
        with self.db.transaction():
            for sf in files:
                self._insert_source_file_in_tx(sf)

    def source_file(self, file_id: str) -> dict[str, Any] | None:
        rows = self._q("select * from source_files where project=? and id=?", (self.scope, file_id))
        if not rows:
            return None
        d = dict(rows[0])
        d.pop("project", None)
        return d

    def source_files_for_run(self, run_id: str) -> list[dict[str, Any]]:
        rows = self._q(
            "select * from source_files where project=? and run_id=? order by created_at asc, id asc",
            (self.scope, run_id),
        )
        out = []
        for r in rows:
            d = dict(r)
            d.pop("project", None)
            out.append(d)
        return out

    def source_files_for_node(self, node: str, params_key: str = "") -> list[dict[str, Any]]:
        """Non-expired source files attached to succeeded, non-expired runs of
        ``(node, params_key)`` (for partitioned upstream nodes whose output
        spans multiple runs; excludes unbound ``staged-*`` placeholders)."""
        rows = self._q(
            "select sf.* from source_files sf "
            "join runs r on r.project = sf.project and r.id = sf.run_id "
            "where sf.project=? and sf.node=? and sf.params_key=? "
            "and sf.expired_at is null and r.status='success' and r.expired_at is null "
            "order by sf.created_at asc, sf.id asc",
            (self.scope, node, params_key),
        )
        out = []
        for r in rows:
            d = dict(r)
            d.pop("project", None)
            out.append(d)
        return out

    def source_files_by_id(self, file_ids: Iterable[str]) -> list[dict[str, Any]]:
        """The records of ``file_ids`` that are still there (not expired, not deleted), in that order."""
        ids = list(dict.fromkeys(file_ids))
        found: dict[str, dict[str, Any]] = {}
        for i in range(0, len(ids), 400):
            part = ids[i:i + 400]
            for r in self._q(
                f"select * from source_files where project=? and expired_at is null and id in ({','.join('?' * len(part))})",
                (self.scope, *part),
            ):
                d = dict(r)
                d.pop("project", None)
                found[d["id"]] = d
        return [found[i] for i in ids if i in found]

    def folder_files(self, node: str) -> list[dict[str, Any]]:
        """Every record of a folder's files, oldest first: each version of each, staged and deleted ones too."""
        out = []
        for r in self._q(
            "select * from source_files where project=? and node=? order by created_at asc, id asc", (self.scope, node)
        ):
            d = dict(r)
            d.pop("project", None)
            out.append(d)
        return out

    def active_source_files(self) -> list[dict[str, Any]]:
        """The source files whose bytes are kept, oldest first."""
        return [dict(r) for r in self._q(
            "select node, run_id, sha256, rel_path, created_at from source_files "
            "where project=? and expired_at is null order by created_at asc, id asc", (self.scope,),
        )]

    def bytes_in_use(self, rel_path: str, besides: Iterable[str] = ()) -> list[dict[str, Any]]:
        """The records, other than ``besides``, that still need the file stored at ``rel_path``."""
        gone = set(besides)
        rows = self._q(
            "select id, node, source_key, filename, run_id from source_files "
            "where project=? and rel_path=? and expired_at is null", (self.scope, rel_path),
        )
        return [dict(r) for r in rows if r["id"] not in gone]

    def name_source_files(self, recs: list[dict[str, Any]]) -> None:
        """Save the name each file goes by in its folder (``source_key``) and its ``details``."""
        with self.db.transaction():
            for r in recs:
                self._q(
                    "update source_files set source_key=?, details=? where project=? and id=?",
                    (r["source_key"], json.dumps(r["details"]), self.scope, r["id"]),
                )

    def drop_source_files(self, file_ids: Iterable[str]) -> None:
        """Forget records of files that never became part of an output (uploads given up)."""
        with self.db.transaction():
            for fid in file_ids:
                self._q("delete from source_files where project=? and id=? and run_id like 'staged-%'", (self.scope, fid))

    def erase_source_files(self, file_ids: Iterable[str], *, by: str | None) -> None:
        """Mark files deleted for good: a reader is told so, and nothing opens them again."""
        now = time.time()
        with self.db.transaction():
            for fid in file_ids:
                self._q(
                    "update source_files set erased_at=?, erased_by=?, expired_at=coalesce(expired_at, ?) where project=? and id=?",
                    (now, by, now, self.scope, fid),
                )

    def forget_stored(self, rel_path: str) -> None:
        """Nothing is stored at ``rel_path`` any more."""
        with self.db.transaction():
            self._q("delete from stored_artifacts where project=? and path=?", (self.scope, rel_path))
            self._q("delete from artifact_upload_failures where project=? and path=?", (self.scope, rel_path))

    def rebind_source_files(self, file_ids: list[str], node: str, run_id: str, params_key: str) -> list[str]:
        """Bind staged/existing source files belonging to ``node`` to ``run_id``."""
        bound: list[str] = []
        if not file_ids:
            return bound
        with self.db.transaction():
            for fid in file_ids:
                rows = self._q(
                    "select id, node from source_files where project=? and id=? and expired_at is null",
                    (self.scope, fid),
                )
                if not rows:
                    raise KeyError(f"source file {fid} not found")
                if rows[0]["node"] != node:
                    raise ValueError(f"source file {fid} belongs to node {rows[0]['node']}, not {node}")
                self._q(
                    "update source_files set run_id=?, params_key=? where project=? and id=?",
                    (run_id, params_key, self.scope, fid),
                )
                bound.append(fid)
        return bound

    def source_file_paths(self, *, active_only: bool = True) -> set[str]:
        where = "project=? and expired_at is null" if active_only else "project=?"
        return {r["rel_path"] for r in self._q(f"select distinct rel_path from source_files where {where}", (self.scope,))}

    def chunk(self, node: str, name: str) -> str | None:
        """The recorded path of chunk ``name`` (``<sha>.parquet``) of
        ``node``'s partitioned output, when some version lists it."""
        for r in self._q(
            "select distinct file from output_files where project=? and node=? and file like ?",
            (self.scope, node, f"%{name}"),
        ):
            if r["file"].rsplit("/", 1)[-1] == name:
                return r["file"]
        return None

    def restricted_summary(self) -> dict[str, Any]:
        """Summary of private delegated runs, outputs, derived state, and posts
        recorded in this project (#588)."""
        rows = self._q(
            "select id, node, status, restricted_to_user from runs "
            "where project=? and restricted_to_user is not null",
            (self.scope,),
        )
        if not rows:
            return {
                "has_data": False,
                "owners": [],
                "runs": 0,
                "in_flight": 0,
                "nodes": [],
                "state_nodes": [],
                "posts": 0,
            }
        run_ids = [r["id"] for r in rows]
        owners = sorted({r["restricted_to_user"] for r in rows if r.get("restricted_to_user")})
        nodes = sorted({r["node"] for r in rows if r.get("node")})
        in_flight = sum(1 for r in rows if r.get("status") in ("queued", "running"))
        state_nodes = sorted(
            {
                r["node"]
                for r in self._q(
                    "select node, run_id from node_state where project=? and run_id is not null",
                    (self.scope,),
                )
                if r["run_id"] in run_ids
            }
        )
        posts_count = sum(
            1
            for r in self._q("select run_id from posts where project=?", (self.scope,))
            if r["run_id"] in run_ids
        )
        return {
            "has_data": True,
            "owners": owners,
            "runs": len(rows),
            "in_flight": in_flight,
            "nodes": nodes,
            "state_nodes": state_nodes,
            "posts": posts_count,
        }

    def has_restricted_outputs(self) -> bool:
        """Whether any private delegated run/output/state exists in this project (#588)."""
        return bool(
            self._q("select 1 from runs where project=? and restricted_to_user is not null limit 1", (self.scope,))
        )

    def clear_restricted_data(self) -> dict[str, Any]:
        """Delete all private delegated runs, their derived state, posts,
        partitioned versions, and publish records (#588).

        Refuses with ``RuntimeError`` while any restricted run is still queued
        or running. Returns counts plus project-relative artifact paths that are
        no longer referenced by any remaining run (so the caller can unlink them
        locally and from S3).
        """
        from .runner import manifest_part_rels

        with self.db.transaction():
            rows = self._q(
                "select id, node, params_key, status, artifact_path, version, search_index "
                "from runs where project=? and restricted_to_user is not null",
                (self.scope,),
            )
            if not rows:
                return {"runs": 0, "state_nodes": 0, "posts": 0, "unreferenced_paths": []}
            if any(r.get("status") in ("queued", "running") for r in rows):
                raise RuntimeError(
                    "A private delegated run is still in progress: wait for it to finish or cancel it before clearing restricted outputs."
                )
            rids = {r["id"] for r in rows}
            candidate_paths: set[str] = set()
            part_keys: set[tuple[str, str]] = set()

            def _si_rel(raw_si: Any) -> str | None:
                if not raw_si:
                    return None
                si = raw_si
                if isinstance(si, str):
                    try:
                        si = json.loads(si)
                    except ValueError:
                        return None
                rel = si.get("rel_path") if isinstance(si, dict) else None
                return rel if isinstance(rel, str) and rel else None

            for r in rows:
                if r.get("artifact_path"):
                    candidate_paths.add(r["artifact_path"])
                if si_rel := _si_rel(r.get("search_index")):
                    candidate_paths.add(si_rel)
                if r.get("version") is not None:
                    part_keys.add((r["node"], r.get("params_key") or ""))

            # Gather part files referenced by stored manifests of candidate paths.
            stored_recs = self.stored_records()
            for rel in list(candidate_paths):
                rec = stored_recs.get(rel)
                if rec:
                    candidate_paths.update(manifest_part_rels(rel, rec.get("manifest")))

            # Delete derived state, posts, publish records, and partitioned manifests for affected nodes.
            state_rows = self._q(
                "select node, run_id from node_state where project=? and run_id is not null",
                (self.scope,),
            )
            cleared_states = 0
            for sr in state_rows:
                if sr["run_id"] in rids:
                    self._q("delete from node_state where project=? and node=?", (self.scope, sr["node"]))
                    cleared_states += 1

            post_rows = self._q("select id, run_id from posts where project=?", (self.scope,))
            cleared_posts = 0
            for pr in post_rows:
                if pr["run_id"] in rids:
                    self._q("delete from posts where project=? and id=?", (self.scope, pr["id"]))
                    cleared_posts += 1

            for rid in rids:
                self._q("delete from publish_status where project=? and run_id=?", (self.scope, rid))

            for node, pkey in part_keys:
                for fr in self._q(
                    "select distinct file from output_files where project=? and node=? and params_key=?",
                    (self.scope, node, pkey),
                ):
                    candidate_paths.add(fr["file"])
                self._q(
                    "delete from output_partitions where project=? and node=? and params_key=?",
                    (self.scope, node, pkey),
                )
                self._q(
                    "delete from output_files where project=? and node=? and params_key=?",
                    (self.scope, node, pkey),
                )
                self._q(
                    "delete from published where project=? and node=? and params_key=?",
                    (self.scope, node, pkey),
                )

            self._q("delete from runs where project=? and restricted_to_user is not null", (self.scope,))

            # Keep any artifact path still referenced by a remaining non-restricted run or chunk.
            still_used: set[str] = {
                r["artifact_path"]
                for r in self._q(
                    "select distinct artifact_path from runs where project=? and artifact_path is not null",
                    (self.scope,),
                )
            }
            for r in self._q(
                "select search_index from runs where project=? and search_index is not null",
                (self.scope,),
            ):
                if si_rel := _si_rel(r.get("search_index")):
                    still_used.add(si_rel)
            still_used.update(
                r["file"]
                for r in self._q("select distinct file from output_files where project=?", (self.scope,))
            )
            for rel in list(still_used):
                rec = stored_recs.get(rel)
                if rec:
                    still_used.update(manifest_part_rels(rel, rec.get("manifest")))

            unreferenced = sorted(candidate_paths - still_used)
            for rel in unreferenced:
                self._q("delete from stored_artifacts where project=? and path=?", (self.scope, rel))
                self._q("delete from artifact_upload_failures where project=? and path=?", (self.scope, rel))

        return {
            "runs": len(rows),
            "state_nodes": cleared_states,
            "posts": cleared_posts,
            "unreferenced_paths": unreferenced,
        }

    # -- schedules ---------------------------------------------------------
    def paused(self) -> set[str]:
        return {r["node"] for r in self._q("select node from schedules where project=? and paused=1", (self.scope,))}

    def set_paused(self, node: str, paused: bool) -> None:
        self._q(
            "insert into schedules(project, node, paused) values(?,?,?) "
            "on conflict(project, node) do update set paused=excluded.paused",
            (self.scope, node, int(paused)),
        )

    def schedule_states(self) -> dict[str, dict[str, Any]]:
        rows = self._q("select node, cron, last_fired from schedule_state where project=?", (self.scope,))
        return {r["node"]: r for r in rows}

    def set_schedule_state(self, node: str, cron: str, last_fired: float) -> None:
        self._q(
            "insert into schedule_state(project, node, cron, last_fired) values(?,?,?,?) "
            "on conflict(project, node) do update set cron=excluded.cron, last_fired=excluded.last_fired",
            (self.scope, node, cron, last_fired),
        )

    # -- schedule identity authorizations (delegation.py) -------------------
    def schedule_authorization(self, node: str) -> dict[str, Any] | None:
        rows = self._q(
            "select node, user_id, user_name, code_hash, covered_files, authorized_at, revoked_at, revoked_by "
            "from schedule_authorizations where project=? and node=?",
            (self.scope, node),
        )
        if not rows:
            return None
        r = dict(rows[0])
        r["covered_files"] = json.loads(r["covered_files"]) if r.get("covered_files") else {}
        return r

    def schedule_authorizations(self) -> dict[str, dict[str, Any]]:
        rows = self._q(
            "select node, user_id, user_name, code_hash, covered_files, authorized_at, revoked_at, revoked_by "
            "from schedule_authorizations where project=?",
            (self.scope,),
        )
        out: dict[str, dict[str, Any]] = {}
        for row in rows:
            r = dict(row)
            r["covered_files"] = json.loads(r["covered_files"]) if r.get("covered_files") else {}
            out[r["node"]] = r
        return out

    def set_schedule_authorization(
        self,
        node: str,
        *,
        user_id: str,
        user_name: str,
        code_hash: str,
        covered_files: dict[str, str],
        authorized_at: float | None = None,
    ) -> dict[str, Any]:
        prev = self.schedule_authorization(node) if authorized_at is None else None
        when = time.time() if authorized_at is None else authorized_at
        if prev is not None and when <= prev["authorized_at"]:
            when = prev["authorized_at"] + 1e-6
        self._q(
            "insert into schedule_authorizations("
            "project, node, user_id, user_name, code_hash, covered_files, authorized_at, revoked_at, revoked_by"
            ") values(?,?,?,?,?,?,?,null,null) "
            "on conflict(project, node) do update set "
            "user_id=excluded.user_id, user_name=excluded.user_name, code_hash=excluded.code_hash, "
            "covered_files=excluded.covered_files, authorized_at=excluded.authorized_at, "
            "revoked_at=null, revoked_by=null",
            (self.scope, node, user_id, user_name, code_hash, json.dumps(covered_files, sort_keys=True), when),
        )
        row = self.schedule_authorization(node)
        assert row is not None
        return row

    def revoke_schedule_authorization(
        self, node: str, *, revoked_by: str | None = None, revoked_at: float | None = None
    ) -> dict[str, Any] | None:
        when = time.time() if revoked_at is None else revoked_at
        self._q(
            "update schedule_authorizations set revoked_at=?, revoked_by=? "
            "where project=? and node=? and revoked_at is null",
            (when, revoked_by, self.scope, node),
        )
        return self.schedule_authorization(node)

    def delete_schedule_authorization(self, node: str) -> bool:
        had = bool(
            self._q("select 1 from schedule_authorizations where project=? and node=?", (self.scope, node))
        )
        self._q("delete from schedule_authorizations where project=? and node=?", (self.scope, node))
        return had

    # -- node state (exuvia.state()) ---------------------------------------
    def node_state(self, node: str) -> dict[str, Any] | None:
        """``{data, run_id, updated_at, updated_by}``, or None when ``node`` keeps none."""
        rows = self._q(
            "select data, run_id, updated_at, updated_by from node_state where project=? and node=?", (self.scope, node)
        )
        if not rows:
            return None
        r = rows[0]
        return {**r, "data": json.loads(r["data"])}

    def set_node_state(
        self, node: str, data: dict[str, Any], *, run_id: str | None = None, updated_by: str | None = None
    ) -> None:
        self._q(
            "insert into node_state(project, node, data, run_id, updated_at, updated_by) values(?,?,?,?,?,?) "
            "on conflict(project, node) do update set data=excluded.data, run_id=excluded.run_id, "
            "updated_at=excluded.updated_at, updated_by=excluded.updated_by",
            (self.scope, node, json.dumps(data, sort_keys=True), run_id, time.time(), updated_by),
        )

    # -- publishing (destinations.py) ----------------------------------------
    def published(self, node: str, params_key: str, target: str) -> dict[str, tuple[str, int]]:
        """What ``node``'s output put in ``target``: {value: (digest, rows)}."""
        rows = self._q(
            "select value, digest, rows from published where project=? and node=? and params_key=? and target=?",
            (self.scope, node, params_key, target),
        )
        return {r["value"]: (r["digest"], r["rows"]) for r in rows}

    def record_published(
        self, node: str, params_key: str, target: str, wrote: dict[str, tuple[str, int]], dropped: Iterable[str],
        commit_id: str | None,
    ) -> None:
        """After a commit to ``target``: the partitions it wrote, and those it removed."""
        now = time.time()
        with self.db.transaction():
            for value in dropped:
                self._q(
                    "delete from published where project=? and node=? and params_key=? and target=? and value=?",
                    (self.scope, node, params_key, target, value),
                )
            for value, (digest, n) in wrote.items():
                self._q(
                    "insert into published(project, node, params_key, target, value, digest, rows, commit_id, "
                    "published_at) values(?,?,?,?,?,?,?,?,?) on conflict(project, node, params_key, target, value) "
                    "do update set digest=excluded.digest, rows=excluded.rows, commit_id=excluded.commit_id, "
                    "published_at=excluded.published_at",
                    (self.scope, node, params_key, target, value, digest, n, commit_id, now),
                )

    def forget_published(self, node: str, params_key: str, target: str) -> None:
        """Forget what was published to ``target``, so the next publish sends the whole output."""
        self._q(
            "delete from published where project=? and node=? and params_key=? and target=?",
            (self.scope, node, params_key, target),
        )

    def set_publish_status(
        self, node: str, params_key: str, target: str, *, run_id: str | None, artifact_id: str | None,
        ok: bool, error: str | None, commit_id: str | None,
    ) -> None:
        now = time.time()
        self._q(
            "insert into publish_status(project, node, params_key, target, run_id, artifact_id, attempted_at, ok, "
            "error, commit_id, published_at) values(?,?,?,?,?,?,?,?,?,?,?) "
            "on conflict(project, node, params_key, target) do update set run_id=excluded.run_id, "
            "artifact_id=excluded.artifact_id, attempted_at=excluded.attempted_at, ok=excluded.ok, "
            "error=excluded.error, commit_id=coalesce(excluded.commit_id, publish_status.commit_id), "
            "published_at=coalesce(excluded.published_at, publish_status.published_at)",
            (self.scope, node, params_key, target, run_id, artifact_id, now, int(ok), error, commit_id,
             now if ok else None),
        )

    def publish_status(self, node: str) -> list[dict[str, Any]]:
        rows = self._q(
            "select params_key, target, run_id, artifact_id, attempted_at, ok, error, commit_id, published_at "
            "from publish_status where project=? and node=? order by target, params_key",
            (self.scope, node),
        )
        return [{**r, "ok": bool(r["ok"])} for r in rows]

    # -- agent sessions ----------------------------------------------------
    def agent_session(self, session_id: str) -> dict[str, Any] | None:
        rows = self._q(
            "select history, events, updated_at, seen from agent_sessions where project=? and id=?",
            (self.scope, session_id),
        )
        if not rows:
            return None
        r = rows[0]
        return {
            "history": json.loads(r["history"]),
            "events": json.loads(r["events"]),
            "updated_at": r["updated_at"],
            "seen": json.loads(r["seen"]) if r["seen"] else [],
        }

    def agent_session_starter(self, session_id: str) -> tuple[str | None, str | None] | None:
        """The user id and name of who started a conversation (each None when
        unknown); None when there is no such conversation."""
        rows = self._q(
            "select started_by_user, started_by from agent_sessions where project=? and id=?", (self.scope, session_id)
        )
        return (rows[0]["started_by_user"], rows[0]["started_by"]) if rows else None

    def save_agent_session(
        self,
        session_id: str,
        history: list[Any],
        events: list[Any],
        started_by: str | None = None,
        started_by_user: str | None = None,
        seen: list[Any] | None = None,
    ) -> None:
        """Save a conversation, with ``seen``: the version of each file its
        agent last read (agent.py). Its title (the first thing asked), when it
        was started and who started it are set by the first save and kept."""
        now = time.time()
        self._q(
            "insert into agent_sessions(project, id, history, events, updated_at, title, created_at, started_by, "
            "started_by_user, seen) values(?,?,?,?,?,?,?,?,?,?) "
            "on conflict(project, id) do update set history=excluded.history, events=excluded.events, "
            "updated_at=excluded.updated_at, title=coalesce(agent_sessions.title, excluded.title), "
            "seen=excluded.seen",
            (
                self.scope,
                session_id,
                json.dumps(history, default=_dump),
                json.dumps(events, default=str),
                now,
                _session_title(events),
                now,
                started_by,
                started_by_user,
                json.dumps(seen or []),
            ),
        )

    def agent_sessions(
        self, *, started_by_user: str | None = None, started_by: str | None = None, limit: int = 50
    ) -> list[dict[str, Any]]:
        """Saved conversations, the latest first, without their transcripts:
        every one, or only those one person started (by user id, or by name
        where there is no user list)."""
        sql = (
            "select id, title, created_at, updated_at, started_by from agent_sessions where project=?"
        )
        args: list[Any] = [self.scope]
        if started_by_user is not None:
            sql += " and started_by_user=?"
            args.append(started_by_user)
        if started_by is not None:
            sql += " and started_by=?"
            args.append(started_by)
        sql += " order by updated_at desc limit ?"
        args.append(int(limit))
        return [
            {
                "id": r["id"],
                "title": r["title"] or "",
                "created_at": r["created_at"] if r["created_at"] is not None else r["updated_at"],
                "updated_at": r["updated_at"],
                "started_by": r["started_by"],
            }
            for r in self._q(sql, tuple(args))
        ]

    def delete_agent_session(self, session_id: str) -> None:
        self._q("delete from agent_sessions where project=? and id=?", (self.scope, session_id))

    # -- environment variables (envvars.py) ----------------------------------------
    def env_vars(self) -> list[dict[str, Any]]:
        """Every variable, by name, with its value: for runs, never for clients."""
        rows = self._q(
            "select name, value, secret, locked, updated_at, updated_by from env_vars where project=? order by name",
            (self.scope,),
        )
        return [{**r, "secret": bool(r["secret"]), "locked": bool(r.get("locked"))} for r in rows]

    def set_env_var(
        self, name: str, value: str, secret: bool, updated_by: str | None = None, locked: bool = False
    ) -> None:
        self._q(
            "insert into env_vars (project, name, value, secret, locked, updated_at, updated_by) "
            "values (?,?,?,?,?,?,?) "
            "on conflict (project, name) do update set value=excluded.value, secret=excluded.secret, "
            "locked=excluded.locked, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
            (self.scope, name, value, int(secret), int(locked), time.time(), updated_by),
        )

    def reseal_env_var(self, name: str, old: str, new: str) -> None:
        """Replace a secret's stored form (encrypted again, same value),
        unless someone changed it in between."""
        self._q("update env_vars set value=? where project=? and name=? and value=?", (new, self.scope, name, old))

    def delete_env_var(self, name: str) -> bool:
        had = bool(self._q("select 1 from env_vars where project=? and name=?", (self.scope, name)))
        self._q("delete from env_vars where project=? and name=?", (self.scope, name))
        return had

    # -- code revisions -----------------------------------------------------
    def latest_code(self) -> dict[str, str | None]:
        """Each recorded path's latest content hash (None: deleted)."""
        rows = self._q(
            "select path, hash from (select path, hash, row_number() over "
            "(partition by path order by saved_at desc, id desc) rn from code_revisions where project=?) latest "
            "where rn=1",
            (self.scope,),
        )
        return {r["path"]: r["hash"] for r in rows}

    def record_code(
        self,
        changes: list[CodeChange],
        origin: str,
        now: float | None = None,
        author: str | None = None,
        author_user: str | None = None,
    ) -> int:
        """Record changed files as new revisions (see ``CodeChange``),
        saved by ``author`` (the signed-in person's name, if any; their user
        id is ``author_user``) through ``origin``."""
        if not changes:
            return 0
        saved_at = time.time() if now is None else now
        with self.db.transaction():
            for path, node, view, digest, source in changes:
                if digest is not None:
                    self._q(
                        "insert into code_blobs(project, hash, source) values(?,?,?) "
                        "on conflict(project, hash) do nothing",
                        (self.scope, digest, source),
                    )
                self._q(
                    "insert into code_revisions(project, id, path, node, view_name, hash, origin, author, author_user, "
                    "saved_at) values(?,?,?,?,?,?,?,?,?,?)",
                    (self.scope, revision_id(), path, node, view, digest, origin, author, author_user, saved_at),
                )
        return len(changes)

    def code_revisions(
        self, *, node: str | None = None, view: str | None = None, path: str | None = None, limit: int = 200
    ) -> list[dict[str, Any]]:
        """Revisions newest first, optionally for one node, one view's files
        or one path."""
        where, args = "project=?", [self.scope]
        for column, value in (("node", node), ("view_name", view), ("path", path)):
            if value is not None:
                where += f" and {column}=?"
                args.append(value)
        rows = self._q(
            f"select {REVISION_COLUMNS} from code_revisions where {where} order by saved_at desc, id desc limit ?",
            (*args, limit),
        )
        return [_revision(r) for r in rows]

    def code_revision_of(self, digest: str, *, node: str | None = None, path: str | None = None) -> dict[str, Any] | None:
        """The newest revision of node ``node`` (or of file ``path``, or of
        any file) that recorded the content ``digest``; None when none did."""
        column, value = ("node", node) if node is not None else ("path", path)
        rows = self._q(
            f"select {REVISION_COLUMNS} from code_revisions where project=? and hash=? "
            f"{f'and {column}=? ' if value is not None else ''}order by saved_at desc, id desc limit 1",
            (self.scope, digest, *([value] if value is not None else [])),
        )
        return _revision(rows[0]) if rows else None

    def code_revisions_after(self, after: str | None, limit: int = 1000) -> list[dict[str, Any]]:
        """Revisions saved after revision ``after`` (from the first when it
        is None), oldest first: the order ``exuvia mirror`` replays them in,
        a page at a time. KeyError when no revision has the id ``after``."""
        where, args = "project=?", [self.scope]
        if after:
            found = self._q("select saved_at from code_revisions where project=? and id=?", (self.scope, after))
            if not found:
                raise KeyError(after)
            t = found[0]["saved_at"]
            where += " and (saved_at > ? or (saved_at = ? and id > ?))"
            args += [t, t, after]
        rows = self._q(
            f"select {REVISION_COLUMNS} from code_revisions where {where} order by saved_at, id limit ?",
            (*args, limit),
        )
        return [_revision(r) for r in rows]

    def code_head(self) -> dict[str, Any]:
        """The latest revision's id (None: no code saved yet) and every tag
        with its revision: what changes when the code or its tags do."""
        latest = self._q(
            "select id from code_revisions where project=? order by saved_at desc, id desc limit 1", (self.scope,)
        )
        tags = self._q("select name, revision from code_tags where project=?", (self.scope,))
        return {"revision": latest[0]["id"] if latest else None, "tags": tags}

    def code_source(self, digest: str) -> str | None:
        """The text with this content hash, if any revision recorded it."""
        rows = self._q("select source from code_blobs where project=? and hash=?", (self.scope, digest))
        return rows[0]["source"] if rows else None

    def code_revision(self, rid: str) -> dict[str, Any] | None:
        rows = self._q(f"select {REVISION_COLUMNS} from code_revisions where project=? and id=?", (self.scope, rid))
        return _revision(rows[0]) if rows else None

    def save_end(self, rid: str) -> str | None:
        """The last revision of the save revision ``rid`` belongs to, as
        :func:`saves` groups them (and ``exuvia mirror`` makes each group one
        commit, so a tag lands on the same commit in git); None when there is
        no revision ``rid``. With no ``rid``, the project's latest revision."""
        if not rid:
            rows = self._q(
                "select id from code_revisions where project=? order by saved_at desc, id desc limit 1", (self.scope,)
            )
            return rows[0]["id"] if rows else None
        r = self.code_revision(rid)
        if r is None:
            return None
        # A save's revisions share their time, so its group is among that time's revisions.
        rows = self._q(
            f"select {REVISION_COLUMNS} from code_revisions where project=? and saved_at=? order by id",
            (self.scope, r["saved_at"]),
        )
        return next(save[-1]["id"] for save in saves(_revision(x) for x in rows) if any(x["id"] == rid for x in save))

    def code_at(self, rid: str) -> dict[str, dict[str, Any]]:
        """The project's code as of revision ``rid``: each file's latest
        revision up to and including it, by path, leaving out files deleted
        by then. Empty when there is no revision ``rid``."""
        r = self.code_revision(rid)
        if r is None:
            return {}
        t = r["saved_at"]
        rows = self._q(
            f"select {REVISION_COLUMNS} from (select *, row_number() "
            "over (partition by path order by saved_at desc, id desc) rn from code_revisions where project=? "
            "and (saved_at < ? or (saved_at = ? and id <= ?))) upto where rn=1 and hash is not null order by path",
            (self.scope, t, t, rid),
        )
        return {row["path"]: row for row in map(_revision, rows)}

    # -- code tags ----------------------------------------------------------
    def create_tag(
        self,
        name: str,
        revision: str,
        message: str | None = None,
        author: str | None = None,
        author_user: str | None = None,
        now: float | None = None,
    ) -> dict[str, Any]:
        """Name the code as of ``revision``. ValueError when the name is taken."""
        with self.db.transaction():
            if self._q("select 1 from code_tags where project=? and name=?", (self.scope, name)):
                raise ValueError(f"there is already a tag {name}: delete it first to tag another version with that name")
            self._q(
                "insert into code_tags(project, name, revision, message, author, author_user, created_at) "
                "values(?,?,?,?,?,?,?)",
                (self.scope, name, revision, message or None, author, author_user, time.time() if now is None else now),
            )
        tag = self.code_tag(name)
        assert tag is not None
        return tag

    def code_tags(self) -> list[dict[str, Any]]:
        """Every tag, newest first, with when its revision was saved."""
        return self._q(
            "select t.name, t.revision, t.message, t.author, t.author_user, t.created_at, r.saved_at "
            "from code_tags t left join code_revisions r on r.project = t.project and r.id = t.revision "
            "where t.project=? order by t.created_at desc, t.name",
            (self.scope,),
        )

    def code_tag(self, name: str) -> dict[str, Any] | None:
        rows = self._q(
            "select t.name, t.revision, t.message, t.author, t.author_user, t.created_at, r.saved_at "
            "from code_tags t left join code_revisions r on r.project = t.project and r.id = t.revision "
            "where t.project=? and t.name=?",
            (self.scope, name),
        )
        return rows[0] if rows else None

    def delete_tag(self, name: str) -> bool:
        had = bool(self._q("select 1 from code_tags where project=? and name=?", (self.scope, name)))
        self._q("delete from code_tags where project=? and name=?", (self.scope, name))
        return had


def _dump(obj: Any) -> Any:
    """Provider SDK objects (pydantic content blocks) -> plain JSON."""
    if hasattr(obj, "model_dump"):
        return obj.model_dump(mode="json", exclude_none=True)
    return str(obj)


def _row(r: dict[str, Any]) -> dict[str, Any]:
    d = dict(r)
    d.pop("project", None)
    for k in ("inputs", "schema", "params", "emails", "cascade_from", "receipt", "search_index"):
        if d.get(k):
            d[k] = json.loads(d[k])
    return d


def _push_batch(r: dict[str, Any]) -> dict[str, Any]:
    d = dict(r)
    d.pop("project", None)
    for k in ("nodes", "params", "staged", "result"):
        if d.get(k):
            d[k] = json.loads(d[k])
    return d


def _post(r: dict[str, Any]) -> dict[str, Any]:
    d = dict(r)
    d.pop("project", None)
    d["params"] = json.loads(d["params"]) if d.get("params") else {}
    d["view"] = json.loads(d["view"]) if d.get("view") else None
    return d


def stored_paths_at(db: Path) -> set[str]:
    """``Store.stored_paths`` for a per-project database file that is not
    open (an unloaded project, or a copy of one), including individual part
    files referenced by stored multi-output manifests."""
    import sqlite3

    from .runner import manifest_part_rels

    con = sqlite3.connect(db)
    try:
        out: set[str] = set()
        try:
            rows = con.execute("select path, manifest from stored_artifacts").fetchall()
        except sqlite3.OperationalError:
            rows = [(r[0], None) for r in con.execute("select path from stored_artifacts").fetchall()]
        for rel, raw_m in rows:
            out.add(rel)
            if raw_m:
                try:
                    m = json.loads(raw_m)
                except ValueError:
                    continue
                out.update(manifest_part_rels(rel, m))
        return out
    except sqlite3.OperationalError:
        return set()  # created before the remote store existed
    finally:
        con.close()


def _session_title(events: list[Any]) -> str | None:
    """A conversation's title: the first thing the person asked, on one line."""
    for ev in events:
        if isinstance(ev, dict) and ev.get("type") == "user":
            text = " ".join(str(ev.get("text", "")).split())
            return text if len(text) <= TITLE_CHARS else text[: TITLE_CHARS - 1].rstrip() + "…"
    return None
