-- A project database as exuvia left it, for tests/test_schema_upgrade.py.
-- Made by tests/fixtures/schema/make_fixture.py (its docstring says how to make the next one):
--   make_fixture.py v0.4.1
-- seeded by: v0.4.1
-- schema versions: agent_mcp=3 store=1
BEGIN TRANSACTION;
CREATE TABLE agent_mcp_presets (
    scope text not null default '',
    name text not null,          -- the name each person's copy gets
    url text not null,
    description text not null default '',
    headers text not null,       -- a JSON list of the header names each person fills in when they connect
    created_at double precision not null,
    updated_at double precision not null,
    primary key (scope, name)
);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_1','https://mcp.example.com/v0_4_1','made by v0.4.1','["X-Key"]',1796653350.8077819,1796653350.8077819);
CREATE TABLE agent_mcp_servers (
    scope text not null default '',
    owner text not null,         -- a user id (users.py); '' on a server nobody signs in to
    name text not null,          -- the tools' prefix: <name>__<tool>
    url text not null,
    headers text not null,       -- a JSON object; the values are secrets and never leave the server
    oauth text,                  -- an OAuth sign-in (JSON: the registered client and the tokens), secret too
    enabled integer not null default 1,
    created_at double precision not null,
    updated_at double precision not null,
    primary key (scope, owner, name)
);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_1','https://mcp.example.com/v0_4_1','{"X-Key": "secret-v0_4_1"}',NULL,1,1796653350.8073266,1796653350.8073266);
CREATE TABLE agent_sessions (
    project text not null default '',
    id text not null,
    history text not null,     -- json: provider message history
    events text not null,      -- json: UI transcript
    updated_at double precision not null,
    title text,                -- the first thing the person asked, shortened, for the list of conversations
    created_at double precision,
    started_by text,           -- the signed-in person who started it, by name (see auth.py); null when nobody was
    started_by_user text,      -- the same person's user id (users.py)
    primary key (project, id)
);
INSERT INTO "agent_sessions" VALUES('','s_v0_4_1','[{"role": "user", "content": "hello from v0.4.1"}]','[{"type": "user", "text": "What does n_v0_4_1 do?"}]',1796653350.8055723,'What does n_v0_4_1 do?',1796653350.8055723,'ada','u-ada');
CREATE TABLE code_blobs (
    project text not null default '',
    hash text not null,        -- project._hash(source), the same value runs.code_hash holds
    source text not null,
    primary key (project, hash)
);
INSERT INTO "code_blobs" VALUES('','h_v0_4_1','def run():
    return ''v0.4.1''
');
CREATE TABLE code_revisions (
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
);
INSERT INTO "code_revisions" VALUES('','18eefeb4174cbcbccc2707e25add4719','nodes/n_v0_4_1.py','n_v0_4_1','h_v0_4_1','api',1796653350.8058591,NULL,'ada','u-ada');
CREATE TABLE code_tags (
    project text not null default '',
    name text not null,        -- v1, q3-review, ...: one per project (see workspace.TAG_NAME)
    revision text not null,    -- code_revisions.id: the last revision of the save it was made at
    message text,              -- what it marks, in words
    author text,               -- the signed-in person who made it, by name (see auth.py)
    author_user text,          -- the same person's user id (users.py)
    created_at double precision not null,
    primary key (project, name)
);
INSERT INTO "code_tags" VALUES('','tag_v0_4_1','18eefeb4174cbcbccc2707e25add4719','made by v0.4.1','ada','u-ada',1796653350.8062992);
CREATE TABLE env_vars (
    project text not null default '',
    name text not null,        -- an environment variable every node of the project gets (see envvars.py)
    value text not null,       -- a secret's is encrypted: enc:v1:<key id>:<token> (envvars.Keyring)
    secret integer not null default 1,   -- 1: never shown again once saved, and hidden in run logs
    updated_at double precision not null,
    updated_by text,           -- the signed-in person who last set it, by name (see auth.py)
    primary key (project, name)
);
INSERT INTO "env_vars" VALUES('','K_V0_4_1','value v0.4.1',0,1796653350.8065808,'ada');
CREATE TABLE exuvia_schema (
    component text primary key,     -- whose tables: store, agent_mcp, ...
    version integer not null,       -- how many of its migration steps have run
    updated_at double precision     -- when the last of them ran
);
INSERT INTO "exuvia_schema" VALUES('store',1,1796653350.8012338);
INSERT INTO "exuvia_schema" VALUES('agent_mcp',3,1796653350.8070018);
CREATE TABLE output_files (
    project text not null default '',
    node text not null,
    params_key text not null default '',
    file text not null,        -- a Parquet chunk, relative to the project root (.exuvia/artifacts/<node>/<sha>.parquet)
    partitions text not null,  -- json: the partition values it holds
    rows integer not null,
    since integer not null,
    until integer,
    primary key (project, node, params_key, file, since)
);
INSERT INTO "output_files" VALUES('','n_v0_4_1_p','','.exuvia/artifacts/n_v0_4_1_p/v0_4_1.parquet','["2024"]',2,1,NULL);
CREATE TABLE output_partitions (
    project text not null default '',
    node text not null,
    params_key text not null default '',
    value text not null,       -- one partition: the partition column's value as text
    digest text not null,      -- SHA-256 of its rows as text, sorted (partitioned.py)
    rows integer not null,
    since integer not null,    -- the version that wrote it
    until integer,             -- the version that replaced or dropped it; null while current
    primary key (project, node, params_key, value, since)
);
INSERT INTO "output_partitions" VALUES('','n_v0_4_1_p','','2024','d_v0_4_1',2,1,NULL);
CREATE TABLE runs (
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
    primary key (project, id)
);
INSERT INTO "runs" VALUES('','67370ca51698','n_v0_4_1','b_v0_4_1','manual','success',1796653350.8024397,1796653350.802743,1796653350.8027432,'h_v0_4_1','{}','a_v0_4_1','.exuvia/artifacts/n_v0_4_1/a_v0_4_1.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.1
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_1');
INSERT INTO "runs" VALUES('','5f4e9fd96809','n_v0_4_1','b_v0_4_1','schedule','queued',1796653350.8034625,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','3c430aac62b2','n_v0_4_1_p','b_v0_4_1','schedule','success',1796653350.8037567,NULL,1796653350.8040471,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL);
CREATE TABLE schedule_state (
    project text not null default '',
    node text not null,
    cron text not null,
    last_fired double precision not null,   -- also "first seen" for a new/changed cron
    primary key (project, node)
);
INSERT INTO "schedule_state" VALUES('','n_v0_4_1','0 * * * *',1700000000.0);
CREATE TABLE schedules (
    project text not null default '',
    node text not null,
    paused integer not null default 0,
    primary key (project, node)
);
INSERT INTO "schedules" VALUES('','n_v0_4_1',1);
CREATE TABLE stored_artifacts (
    project text not null default '',
    path text not null,        -- artifact_path of an output that is in the remote artifact store
    primary key (project, path)
);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_1/a_v0_4_1.parquet');
CREATE INDEX runs_node on runs(project, node, queued_at);
CREATE INDEX runs_node_key on runs(project, node, params_key, queued_at);
CREATE INDEX code_revisions_path on code_revisions(project, path, saved_at);
CREATE INDEX code_revisions_node on code_revisions(project, node, saved_at);
CREATE INDEX code_revisions_view on code_revisions(project, view_name, saved_at);
CREATE INDEX output_partitions_version on output_partitions(project, node, params_key, since);
CREATE INDEX output_files_version on output_files(project, node, params_key, since);
CREATE INDEX output_files_file on output_files(project, file);
COMMIT;
