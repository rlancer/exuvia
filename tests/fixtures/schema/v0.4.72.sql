-- A project database as exuvia left it, for tests/test_schema_upgrade.py.
-- Made by tests/fixtures/schema/make_fixture.py (its docstring says how to make the next one):
--   make_fixture.py --base v0.4.1.sql v0.4.18 v0.4.51 v0.4.55 v0.4.64 v0.4.65 v0.4.72
-- seeded by: v0.4.1 v0.4.18 v0.4.51 v0.4.55 v0.4.64 v0.4.65 v0.4.72
-- schema versions: agent_mcp=3 store=6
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
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_18','https://mcp.example.com/v0_4_18','made by v0.4.18','["X-Key"]',1796653359.8489449,1796653359.8489449);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_51','https://mcp.example.com/v0_4_51','made by v0.4.51','["X-Key"]',1796653360.0186477,1796653360.0186477);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_55','https://mcp.example.com/v0_4_55','made by v0.4.55','["X-Key"]',1796653360.3037937,1796653360.3037937);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_64','https://mcp.example.com/v0_4_64','made by v0.4.64','["X-Key"]',1796653360.517535,1796653360.517535);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_65','https://mcp.example.com/v0_4_65','made by v0.4.65','["X-Key"]',1796653360.6891115,1796653360.6891115);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_72','https://mcp.example.com/v0_4_72','made by v0.4.72','["X-Key"]',1796653360.8594608,1796653360.8594608);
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
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_18','https://mcp.example.com/v0_4_18','{"X-Key": "secret-v0_4_18"}',NULL,1,1796653359.8484755,1796653359.8484755);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_51','https://mcp.example.com/v0_4_51','{"X-Key": "secret-v0_4_51"}',NULL,1,1796653360.0181079,1796653360.0181079);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_55','https://mcp.example.com/v0_4_55','{"X-Key": "secret-v0_4_55"}',NULL,1,1796653360.3025918,1796653360.3025918);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_64','https://mcp.example.com/v0_4_64','{"X-Key": "secret-v0_4_64"}',NULL,1,1796653360.5169432,1796653360.5169432);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_65','https://mcp.example.com/v0_4_65','{"X-Key": "secret-v0_4_65"}',NULL,1,1796653360.6879163,1796653360.6879163);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_72','https://mcp.example.com/v0_4_72','{"X-Key": "secret-v0_4_72"}',NULL,1,1796653360.8589318,1796653360.8589318);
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
INSERT INTO "agent_sessions" VALUES('','s_v0_4_18','[{"role": "user", "content": "hello from v0.4.18"}]','[{"type": "user", "text": "What does n_v0_4_18 do?"}]',1796653359.8463194,'What does n_v0_4_18 do?',1796653359.8463194,'ada','u-ada');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_51','[{"role": "user", "content": "hello from v0.4.51"}]','[{"type": "user", "text": "What does n_v0_4_51 do?"}]',1796653360.0158155,'What does n_v0_4_51 do?',1796653360.0158155,'ada','u-ada');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_55','[{"role": "user", "content": "hello from v0.4.55"}]','[{"type": "user", "text": "What does n_v0_4_55 do?"}]',1796653360.2983477,'What does n_v0_4_55 do?',1796653360.2983477,'ada','u-ada');
CREATE TABLE code_blobs (
    project text not null default '',
    hash text not null,        -- project._hash(source), the same value runs.code_hash holds
    source text not null,
    primary key (project, hash)
);
INSERT INTO "code_blobs" VALUES('','h_v0_4_1','def run():
    return ''v0.4.1''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_18','def run():
    return ''v0.4.18''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_51','def run():
    return ''v0.4.51''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_55','def run():
    return ''v0.4.55''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_64','def run():
    return ''v0.4.64''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_65','def run():
    return ''v0.4.65''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_72','def run():
    return ''v0.4.72''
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
INSERT INTO "code_revisions" VALUES('','18eefeb6322e88715aee7092eacd4567','nodes/n_v0_4_18.py','n_v0_4_18','h_v0_4_18','api',1796653359.8467743,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18eefeb63c47f6d417dfe504b9414b92','nodes/n_v0_4_51.py','n_v0_4_51','h_v0_4_51','api',1796653360.0162194,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18eefeb64d242d72a735e2bbe4a44b6f','nodes/n_v0_4_55.py','n_v0_4_55','h_v0_4_55','api',1796653360.2990346,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18eefeb65a0354e0d65c358996a54a7a','nodes/n_v0_4_64.py','n_v0_4_64','h_v0_4_64','api',1796653360.515049,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18eefeb6640d5c3dcd3a1e36d1a747f3','nodes/n_v0_4_65.py','n_v0_4_65','h_v0_4_65','api',1796653360.6834574,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18eefeb66e5c1d478a3e927d4a574947','nodes/n_v0_4_72.py','n_v0_4_72','h_v0_4_72','api',1796653360.8564096,NULL,'ada','u-ada');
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
INSERT INTO "code_tags" VALUES('','tag_v0_4_18','18eefeb6322e88715aee7092eacd4567','made by v0.4.18','ada','u-ada',1796653359.8473663);
INSERT INTO "code_tags" VALUES('','tag_v0_4_51','18eefeb63c47f6d417dfe504b9414b92','made by v0.4.51','ada','u-ada',1796653360.0168176);
INSERT INTO "code_tags" VALUES('','tag_v0_4_55','18eefeb64d242d72a735e2bbe4a44b6f','made by v0.4.55','ada','u-ada',1796653360.3002722);
INSERT INTO "code_tags" VALUES('','tag_v0_4_64','18eefeb65a0354e0d65c358996a54a7a','made by v0.4.64','ada','u-ada',1796653360.5156121);
INSERT INTO "code_tags" VALUES('','tag_v0_4_65','18eefeb6640d5c3dcd3a1e36d1a747f3','made by v0.4.65','ada','u-ada',1796653360.6842883);
INSERT INTO "code_tags" VALUES('','tag_v0_4_72','18eefeb66e5c1d478a3e927d4a574947','made by v0.4.72','ada','u-ada',1796653360.8569508);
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
INSERT INTO "env_vars" VALUES('','K_V0_4_18','value v0.4.18',0,1796653359.8477387,'ada');
INSERT INTO "env_vars" VALUES('','K_V0_4_51','value v0.4.51',0,1796653360.0173647,'ada');
INSERT INTO "env_vars" VALUES('','K_V0_4_55','value v0.4.55',0,1796653360.3010852,'ada');
INSERT INTO "env_vars" VALUES('','K_V0_4_64','value v0.4.64',0,1796653360.5159557,'ada');
INSERT INTO "env_vars" VALUES('','K_V0_4_65','value v0.4.65',0,1796653360.6849275,'ada');
INSERT INTO "env_vars" VALUES('','K_V0_4_72','value v0.4.72',0,1796653360.8573637,'ada');
CREATE TABLE exuvia_schema (
    component text primary key,     -- whose tables: store, agent_mcp, ...
    version integer not null,       -- how many of its migration steps have run
    updated_at double precision     -- when the last of them ran
);
INSERT INTO "exuvia_schema" VALUES('store',6,1796653360.6769564);
INSERT INTO "exuvia_schema" VALUES('agent_mcp',3,1796653350.8070018);
CREATE TABLE node_state (
    project text not null default '',
    node text not null,
    data text not null,           -- json object
    run_id text,                  -- the run that wrote it; null when set through the API
    updated_at double precision not null,
    updated_by text,              -- the signed-in person who set it through the API, by name
    primary key (project, node)
);
INSERT INTO "node_state" VALUES('','n_v0_4_65','{"cursor": "v0.4.65"}','9c4eab1a1a38',1796653360.6862335,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_72','{"cursor": "v0.4.72"}','246edaf65036',1796653360.8579948,NULL);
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
INSERT INTO "output_files" VALUES('','n_v0_4_18_p','','.exuvia/artifacts/n_v0_4_18_p/v0_4_18.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_51_p','','.exuvia/artifacts/n_v0_4_51_p/v0_4_51.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_55_p','','.exuvia/artifacts/n_v0_4_55_p/v0_4_55.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_64_p','','.exuvia/artifacts/n_v0_4_64_p/v0_4_64.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_65_p','','.exuvia/artifacts/n_v0_4_65_p/v0_4_65.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_72_p','','.exuvia/artifacts/n_v0_4_72_p/v0_4_72.parquet','["2024"]',2,1,NULL);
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
INSERT INTO "output_partitions" VALUES('','n_v0_4_18_p','','2024','d_v0_4_18',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_51_p','','2024','d_v0_4_51',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_55_p','','2024','d_v0_4_55',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_64_p','','2024','d_v0_4_64',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_65_p','','2024','d_v0_4_65',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_72_p','','2024','d_v0_4_72',2,1,NULL);
CREATE TABLE posts (
    project text not null default '',
    id text not null,
    run_id text not null,         -- the run that posted it (timeline.py): kept only when that run succeeded
    node text not null,
    seq integer not null,         -- its place among the run's posts
    trigger text not null,        -- the run's: manual and cli are hidden from the timeline unless asked for
    params text,                  -- json {name: value}: the run's parameters
    params_key text not null default '',
    started_by text,
    created_at double precision not null,
    body text not null,           -- Markdown
    view text,                    -- json: the view it shows, pinned (timeline.snapshot_view), or null
    primary key (project, id)
);
INSERT INTO "posts" VALUES('','p_v0_4_18','ee69b16041ef','n_v0_4_18',0,'manual','{"day": "1"}','day=1','ada',1796653359.8480396,'Posted by **v0.4.18**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_51','f3a52168a208','n_v0_4_51',0,'manual','{"day": "1"}','day=1','ada',1796653360.0176776,'Posted by **v0.4.51**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_55','958db655df8c','n_v0_4_55',0,'manual','{"day": "1"}','day=1','ada',1796653360.3017736,'Posted by **v0.4.55**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_64','500c4ddb3d5f','n_v0_4_64',0,'manual','{"day": "1"}','day=1','ada',1796653360.5162268,'Posted by **v0.4.64**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_65','9c4eab1a1a38','n_v0_4_65',0,'manual','{"day": "1"}','day=1','ada',1796653360.6854672,'Posted by **v0.4.65**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_72','246edaf65036','n_v0_4_72',0,'manual','{"day": "1"}','day=1','ada',1796653360.8576455,'Posted by **v0.4.72**',NULL);
CREATE TABLE publish_status (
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
);
INSERT INTO "publish_status" VALUES('','n_v0_4_65','day=1','wh:t_v0_4_65','9c4eab1a1a38','a_v0_4_65',1796653360.6873057,1,NULL,'c_v0_4_65',1796653360.6873057);
INSERT INTO "publish_status" VALUES('','n_v0_4_72','day=1','wh:t_v0_4_72','246edaf65036','a_v0_4_72',1796653360.8585906,1,NULL,'c_v0_4_72',1796653360.8585906);
CREATE TABLE published (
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
);
INSERT INTO "published" VALUES('','n_v0_4_65','day=1','wh:t_v0_4_65','','a_v0_4_65',3,'c_v0_4_65',1796653360.6867898);
INSERT INTO "published" VALUES('','n_v0_4_72','day=1','wh:t_v0_4_72','','a_v0_4_72',3,'c_v0_4_72',1796653360.8582943);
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
    logic_hash text, emails text, cascade_from text,        -- code_hash with descriptions taken out (project.logic_text): what freshness compares
    primary key (project, id)
);
INSERT INTO "runs" VALUES('','67370ca51698','n_v0_4_1','b_v0_4_1','manual','success',1796653350.8024397,1796653350.802743,1796653350.8027432,'h_v0_4_1','{}','a_v0_4_1','.exuvia/artifacts/n_v0_4_1/a_v0_4_1.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.1
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_1',NULL,NULL);
INSERT INTO "runs" VALUES('','5f4e9fd96809','n_v0_4_1','b_v0_4_1','schedule','queued',1796653350.8034625,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','3c430aac62b2','n_v0_4_1_p','b_v0_4_1','schedule','success',1796653350.8037567,NULL,1796653350.8040471,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','ee69b16041ef','n_v0_4_18','b_v0_4_18','manual','success',1796653359.8422866,1796653359.8427515,1796653359.8427515,'h_v0_4_18','{}','a_v0_4_18','.exuvia/artifacts/n_v0_4_18/a_v0_4_18.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.18
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_18',NULL,NULL);
INSERT INTO "runs" VALUES('','1def61cf9e52','n_v0_4_18','b_v0_4_18','schedule','queued',1796653359.8437433,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','5f67ad9bca73','n_v0_4_18_p','b_v0_4_18','schedule','success',1796653359.8442195,NULL,1796653359.8445952,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','f3a52168a208','n_v0_4_51','b_v0_4_51','manual','success',1796653360.011328,1796653360.0118733,1796653360.0118733,'h_v0_4_51','{}','a_v0_4_51','.exuvia/artifacts/n_v0_4_51/a_v0_4_51.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.51
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_51','[{"subject": "Report v0_4_51", "to": ["a@example.com"], "status": "sent"}]',NULL);
INSERT INTO "runs" VALUES('','9e9aae77e518','n_v0_4_51','b_v0_4_51','schedule','queued',1796653360.0130587,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','fe2da13b3f5f','n_v0_4_51_p','b_v0_4_51','schedule','success',1796653360.0134673,NULL,1796653360.0138676,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','958db655df8c','n_v0_4_55','b_v0_4_55','manual','success',1796653360.2918339,1796653360.2924879,1796653360.2924883,'h_v0_4_55','{}','a_v0_4_55','.exuvia/artifacts/n_v0_4_55/a_v0_4_55.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.55
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_55','[{"subject": "Report v0_4_55", "to": ["a@example.com"], "status": "sent"}]',NULL);
INSERT INTO "runs" VALUES('','d0f77123f276','n_v0_4_55','b_v0_4_55','schedule','queued',1796653360.2941263,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','6bf20c29016d','n_v0_4_55_p','b_v0_4_55','schedule','success',1796653360.2947435,NULL,1796653360.2953351,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','500c4ddb3d5f','n_v0_4_64','b_v0_4_64','manual','success',1796653360.5091755,1796653360.5096071,1796653360.5096071,'h_v0_4_64','{}','a_v0_4_64','.exuvia/artifacts/n_v0_4_64/a_v0_4_64.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.64
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_64','[{"subject": "Report v0_4_64", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_64", "trigger": "manual"}');
INSERT INTO "runs" VALUES('','02c03185deb2','n_v0_4_64','b_v0_4_64','schedule','queued',1796653360.5104179,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','1f347c586852','n_v0_4_64_p','b_v0_4_64','schedule','success',1796653360.5107853,NULL,1796653360.5133832,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','9c4eab1a1a38','n_v0_4_65','b_v0_4_65','manual','success',1796653360.6785178,1796653360.6790521,1796653360.6790524,'h_v0_4_65','{}','a_v0_4_65','.exuvia/artifacts/n_v0_4_65/a_v0_4_65.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.65
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_65','[{"subject": "Report v0_4_65", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_65", "trigger": "manual"}');
INSERT INTO "runs" VALUES('','3eae62026d7f','n_v0_4_65','b_v0_4_65','schedule','queued',1796653360.6802483,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','5cfb3e78d505','n_v0_4_65_p','b_v0_4_65','schedule','success',1796653360.6806691,NULL,1796653360.6812227,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','246edaf65036','n_v0_4_72','b_v0_4_72','manual','success',1796653360.8521199,1796653360.8533926,1796653360.8533928,'h_v0_4_72','{}','a_v0_4_72','.exuvia/artifacts/n_v0_4_72/a_v0_4_72.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.72
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_72','[{"subject": "Report v0_4_72", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_72", "trigger": "manual"}');
INSERT INTO "runs" VALUES('','23f12a09f055','n_v0_4_72','b_v0_4_72','schedule','queued',1796653360.8541622,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','7607e58e430c','n_v0_4_72_p','b_v0_4_72','schedule','success',1796653360.8544915,NULL,1796653360.8548148,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL);
CREATE TABLE schedule_state (
    project text not null default '',
    node text not null,
    cron text not null,
    last_fired double precision not null,   -- also "first seen" for a new/changed cron
    primary key (project, node)
);
INSERT INTO "schedule_state" VALUES('','n_v0_4_1','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_18','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_51','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_55','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_64','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_65','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_72','0 * * * *',1700000000.0);
CREATE TABLE schedules (
    project text not null default '',
    node text not null,
    paused integer not null default 0,
    primary key (project, node)
);
INSERT INTO "schedules" VALUES('','n_v0_4_1',1);
INSERT INTO "schedules" VALUES('','n_v0_4_18',1);
INSERT INTO "schedules" VALUES('','n_v0_4_51',1);
INSERT INTO "schedules" VALUES('','n_v0_4_55',1);
INSERT INTO "schedules" VALUES('','n_v0_4_64',1);
INSERT INTO "schedules" VALUES('','n_v0_4_65',1);
INSERT INTO "schedules" VALUES('','n_v0_4_72',1);
CREATE TABLE stored_artifacts (
    project text not null default '',
    path text not null,        -- artifact_path of an output that is in the remote artifact store
    primary key (project, path)
);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_1/a_v0_4_1.parquet');
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_18/a_v0_4_18.parquet');
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_51/a_v0_4_51.parquet');
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_55/a_v0_4_55.parquet');
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_64/a_v0_4_64.parquet');
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_65/a_v0_4_65.parquet');
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_72/a_v0_4_72.parquet');
CREATE INDEX runs_node on runs(project, node, queued_at);
CREATE INDEX runs_node_key on runs(project, node, params_key, queued_at);
CREATE INDEX code_revisions_path on code_revisions(project, path, saved_at);
CREATE INDEX code_revisions_node on code_revisions(project, node, saved_at);
CREATE INDEX code_revisions_view on code_revisions(project, view_name, saved_at);
CREATE INDEX output_partitions_version on output_partitions(project, node, params_key, since);
CREATE INDEX output_files_version on output_files(project, node, params_key, since);
CREATE INDEX output_files_file on output_files(project, file);
CREATE INDEX posts_time on posts(project, created_at);
CREATE INDEX posts_node on posts(project, node, created_at);
CREATE INDEX runs_recent on runs(project, queued_at);
CREATE INDEX runs_success on runs(project, node, params_key, status, finished_at);
CREATE INDEX posts_trigger on posts(project, node, trigger, created_at);
COMMIT;
