-- A project database as exuvia left it, for tests/test_schema_upgrade.py.
-- Made by tests/fixtures/schema/make_fixture.py (its docstring says how to make the next one):
--   make_fixture.py --base v0.4.167.sql v0.4.200
-- seeded by: v0.4.1 v0.4.18 v0.4.51 v0.4.55 v0.4.64 v0.4.65 v0.4.72 v0.4.107 v0.4.112 v0.4.115 v0.4.127 v0.4.156 v0.4.167 v0.4.200
-- schema versions: agent_mcp=3 store=13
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
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_1','https://mcp.example.com/v0_4_1','made by v0.4.1','["X-Key"]',1.79665335080778193e+09,1.79665335080778193e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_18','https://mcp.example.com/v0_4_18','made by v0.4.18','["X-Key"]',1.7966533598489449e+09,1.7966533598489449e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_51','https://mcp.example.com/v0_4_51','made by v0.4.51','["X-Key"]',1.79665336001864767e+09,1.79665336001864767e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_55','https://mcp.example.com/v0_4_55','made by v0.4.55','["X-Key"]',1.79665336030379366e+09,1.79665336030379366e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_64','https://mcp.example.com/v0_4_64','made by v0.4.64','["X-Key"]',1.79665336051753497e+09,1.79665336051753497e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_65','https://mcp.example.com/v0_4_65','made by v0.4.65','["X-Key"]',1.79665336068911147e+09,1.79665336068911147e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_72','https://mcp.example.com/v0_4_72','made by v0.4.72','["X-Key"]',1.79665336085946083e+09,1.79665336085946083e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_107','https://mcp.example.com/v0_4_107','made by v0.4.107','["X-Key"]',1.79743430862961316e+09,1.79743430862961316e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_112','https://mcp.example.com/v0_4_112','made by v0.4.112','["X-Key"]',1.79747688227889657e+09,1.79747688227889657e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_115','https://mcp.example.com/v0_4_115','made by v0.4.115','["X-Key"]',1.79752292184065961e+09,1.79752292184065961e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_127','https://mcp.example.com/v0_4_127','made by v0.4.127','["X-Key"]',1.79779295655966472e+09,1.79779295655966472e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_156','https://mcp.example.com/v0_4_156','made by v0.4.156','["X-Key"]',1.7980569601053977e+09,1.7980569601053977e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_167','https://mcp.example.com/v0_4_167','made by v0.4.167','["X-Key"]',1.79812075769612145e+09,1.79812075769612145e+09);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_200','https://mcp.example.com/v0_4_200','made by v0.4.200','["X-Key"]',1.7983844742193861e+09,1.7983844742193861e+09);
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
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_1','https://mcp.example.com/v0_4_1','{"X-Key": "secret-v0_4_1"}',NULL,1,1.79665335080732655e+09,1.79665335080732655e+09);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_18','https://mcp.example.com/v0_4_18','{"X-Key": "secret-v0_4_18"}',NULL,1,1.79665335984847545e+09,1.79665335984847545e+09);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_51','https://mcp.example.com/v0_4_51','{"X-Key": "secret-v0_4_51"}',NULL,1,1.79665336001810789e+09,1.79665336001810789e+09);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_55','https://mcp.example.com/v0_4_55','{"X-Key": "secret-v0_4_55"}',NULL,1,1.7966533603025918e+09,1.7966533603025918e+09);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_64','https://mcp.example.com/v0_4_64','{"X-Key": "secret-v0_4_64"}',NULL,1,1.79665336051694321e+09,1.79665336051694321e+09);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_65','https://mcp.example.com/v0_4_65','{"X-Key": "secret-v0_4_65"}',NULL,1,1.79665336068791627e+09,1.79665336068791627e+09);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_72','https://mcp.example.com/v0_4_72','{"X-Key": "secret-v0_4_72"}',NULL,1,1.79665336085893177e+09,1.79665336085893177e+09);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_107','https://mcp.example.com/v0_4_107','{"X-Key": "secret-v0_4_107"}',NULL,1,1.79743430862465333e+09,1.79743430862465333e+09);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_112','https://mcp.example.com/v0_4_112','{"X-Key": "secret-v0_4_112"}',NULL,1,1797476882.27249,1797476882.27249);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_115','https://mcp.example.com/v0_4_115','{"X-Key": "secret-v0_4_115"}',NULL,1,1.79752292183593368e+09,1.79752292183593368e+09);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_127','https://mcp.example.com/v0_4_127','{"X-Key": "secret-v0_4_127"}',NULL,1,1.79779295655339312e+09,1.79779295655339312e+09);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_156','https://mcp.example.com/v0_4_156','{"X-Key": "secret-v0_4_156"}',NULL,1,1.79805696009982848e+09,1.79805696009982848e+09);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_167','https://mcp.example.com/v0_4_167','{"X-Key": "secret-v0_4_167"}',NULL,1,1.79812075769552469e+09,1.79812075769552469e+09);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_200','https://mcp.example.com/v0_4_200','{"X-Key": "secret-v0_4_200"}',NULL,1,1.79838447421351528e+09,1.79838447421351528e+09);
CREATE TABLE agent_sessions (
    project text not null default '',
    id text not null,
    history text not null,     -- json: provider message history
    events text not null,      -- json: UI transcript
    updated_at double precision not null,
    title text,                -- the first thing the person asked, shortened, for the list of conversations
    created_at double precision,
    started_by text,           -- the signed-in person who started it, by name (see auth.py); null when nobody was
    started_by_user text, seen text,      -- the same person's user id (users.py)
    primary key (project, id)
);
INSERT INTO "agent_sessions" VALUES('','s_v0_4_1','[{"role": "user", "content": "hello from v0.4.1"}]','[{"type": "user", "text": "What does n_v0_4_1 do?"}]',1.79665335080557227e+09,'What does n_v0_4_1 do?',1.79665335080557227e+09,'ada','u-ada',NULL);
INSERT INTO "agent_sessions" VALUES('','s_v0_4_18','[{"role": "user", "content": "hello from v0.4.18"}]','[{"type": "user", "text": "What does n_v0_4_18 do?"}]',1.79665335984631943e+09,'What does n_v0_4_18 do?',1.79665335984631943e+09,'ada','u-ada',NULL);
INSERT INTO "agent_sessions" VALUES('','s_v0_4_51','[{"role": "user", "content": "hello from v0.4.51"}]','[{"type": "user", "text": "What does n_v0_4_51 do?"}]',1.79665336001581549e+09,'What does n_v0_4_51 do?',1.79665336001581549e+09,'ada','u-ada',NULL);
INSERT INTO "agent_sessions" VALUES('','s_v0_4_55','[{"role": "user", "content": "hello from v0.4.55"}]','[{"type": "user", "text": "What does n_v0_4_55 do?"}]',1.79665336029834771e+09,'What does n_v0_4_55 do?',1.79665336029834771e+09,'ada','u-ada',NULL);
INSERT INTO "agent_sessions" VALUES('','s_v0_4_107','[{"role": "user", "content": "hello from v0.4.107"}]','[{"type": "user", "text": "What does n_v0_4_107 do?"}]',1.79743430858730626e+09,'What does n_v0_4_107 do?',1.79743430858730626e+09,'ada','u-ada','[["nodes/n_v0_4_107.py", "h_v0_4_107"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_112','[{"role": "user", "content": "hello from v0.4.112"}]','[{"type": "user", "text": "What does n_v0_4_112 do?"}]',1.79747688222560334e+09,'What does n_v0_4_112 do?',1.79747688222560334e+09,'ada','u-ada','[["nodes/n_v0_4_112.py", "h_v0_4_112"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_115','[{"role": "user", "content": "hello from v0.4.115"}]','[{"type": "user", "text": "What does n_v0_4_115 do?"}]',1.79752292179812383e+09,'What does n_v0_4_115 do?',1.79752292179812383e+09,'ada','u-ada','[["nodes/n_v0_4_115.py", "h_v0_4_115"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_127','[{"role": "user", "content": "hello from v0.4.127"}]','[{"type": "user", "text": "What does n_v0_4_127 do?"}]',1.79779295650753831e+09,'What does n_v0_4_127 do?',1.79779295650753831e+09,'ada','u-ada','[["nodes/n_v0_4_127.py", "h_v0_4_127"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_156','[{"role": "user", "content": "hello from v0.4.156"}]','[{"type": "user", "text": "What does n_v0_4_156 do?"}]',1.79805696005345726e+09,'What does n_v0_4_156 do?',1.79805696005345726e+09,'ada','u-ada','[["nodes/n_v0_4_156.py", "h_v0_4_156"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_167','[{"role": "user", "content": "hello from v0.4.167"}]','[{"type": "user", "text": "What does n_v0_4_167 do?"}]',1.79812075769292497e+09,'What does n_v0_4_167 do?',1.79812075769292497e+09,'ada','u-ada','[["nodes/n_v0_4_167.py", "h_v0_4_167"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_200','[{"role": "user", "content": "hello from v0.4.200"}]','[{"type": "user", "text": "What does n_v0_4_200 do?"}]',1.7983844741724894e+09,'What does n_v0_4_200 do?',1.7983844741724894e+09,'ada','u-ada','[["nodes/n_v0_4_200.py", "h_v0_4_200"]]');
CREATE TABLE artifact_upload_failures (
    project text not null default '',
    path text not null,        -- artifact_path whose upload to the remote store last failed
    error text not null,       -- why the upload failed
    attempted_at double precision not null,
    primary key (project, path)
);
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
INSERT INTO "code_blobs" VALUES('','h_v0_4_107','def run():
    return ''v0.4.107''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_112','def run():
    return ''v0.4.112''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_115','def run():
    return ''v0.4.115''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_127','def run():
    return ''v0.4.127''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_156','def run():
    return ''v0.4.156''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_167','def run():
    return ''v0.4.167''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_200','def run():
    return ''v0.4.200''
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
INSERT INTO "code_revisions" VALUES('','18eefeb4174cbcbccc2707e25add4719','nodes/n_v0_4_1.py','n_v0_4_1','h_v0_4_1','api',1.79665335080585908e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18eefeb6322e88715aee7092eacd4567','nodes/n_v0_4_18.py','n_v0_4_18','h_v0_4_18','api',1.79665335984677433e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18eefeb63c47f6d417dfe504b9414b92','nodes/n_v0_4_51.py','n_v0_4_51','h_v0_4_51','api',1.79665336001621937e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18eefeb64d242d72a735e2bbe4a44b6f','nodes/n_v0_4_55.py','n_v0_4_55','h_v0_4_55','api',1.79665336029903459e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18eefeb65a0354e0d65c358996a54a7a','nodes/n_v0_4_64.py','n_v0_4_64','h_v0_4_64','api',1.79665336051504898e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18eefeb6640d5c3dcd3a1e36d1a747f3','nodes/n_v0_4_65.py','n_v0_4_65','h_v0_4_65','api',1.79665336068345737e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18eefeb66e5c1d478a3e927d4a574947','nodes/n_v0_4_72.py','n_v0_4_72','h_v0_4_72','api',1.79665336085640954e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f1c4fafeb4c5911269388ceee44c81','nodes/n_v0_4_107.py','n_v0_4_107','h_v0_4_107','api',1.79743430859158611e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f1ebb3715baebc4b7145403cdd455d','nodes/n_v0_4_112.py','n_v0_4_112','h_v0_4_112','api',1.79747688223096227e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f21592ddb335a84cf05bede71844dc','nodes/n_v0_4_115.py','n_v0_4_115','h_v0_4_115','api',1.7975229218030405e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f30b2b38afe7955e448c7e24c94daf','nodes/n_v0_4_127.py','n_v0_4_127','h_v0_4_127','api',1.79779295651331233e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f3fb47563292f418acd86f7f32423c','nodes/n_v0_4_156.py','n_v0_4_156','h_v0_4_156','api',1.79805696005827832e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f4354d618ec0f7506880f1226c45bc','nodes/n_v0_4_167.py','n_v0_4_167','h_v0_4_167','api',1.79812075769313335e+09,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f52526a8f0997161cf46d73f5c444f','nodes/n_v0_4_200.py','n_v0_4_200','h_v0_4_200','api',1.79838447417762899e+09,NULL,'ada','u-ada');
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
INSERT INTO "code_tags" VALUES('','tag_v0_4_1','18eefeb4174cbcbccc2707e25add4719','made by v0.4.1','ada','u-ada',1.7966533508062992e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_18','18eefeb6322e88715aee7092eacd4567','made by v0.4.18','ada','u-ada',1.79665335984736633e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_51','18eefeb63c47f6d417dfe504b9414b92','made by v0.4.51','ada','u-ada',1.79665336001681756e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_55','18eefeb64d242d72a735e2bbe4a44b6f','made by v0.4.55','ada','u-ada',1.79665336030027222e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_64','18eefeb65a0354e0d65c358996a54a7a','made by v0.4.64','ada','u-ada',1.79665336051561212e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_65','18eefeb6640d5c3dcd3a1e36d1a747f3','made by v0.4.65','ada','u-ada',1.79665336068428826e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_72','18eefeb66e5c1d478a3e927d4a574947','made by v0.4.72','ada','u-ada',1.79665336085695075e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_107','18f1c4fafeb4c5911269388ceee44c81','made by v0.4.107','ada','u-ada',1.7974343085965321e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_112','18f1ebb3715baebc4b7145403cdd455d','made by v0.4.112','ada','u-ada',1.7974768822367649e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_115','18f21592ddb335a84cf05bede71844dc','made by v0.4.115','ada','u-ada',1.79752292180782485e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_127','18f30b2b38afe7955e448c7e24c94daf','made by v0.4.127','ada','u-ada',1.79779295651939177e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_156','18f3fb47563292f418acd86f7f32423c','made by v0.4.156','ada','u-ada',1.7980569600639646e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_167','18f4354d618ec0f7506880f1226c45bc','made by v0.4.167','ada','u-ada',1.79812075769361305e+09);
INSERT INTO "code_tags" VALUES('','tag_v0_4_200','18f52526a8f0997161cf46d73f5c444f','made by v0.4.200','ada','u-ada',1.79838447418259382e+09);
CREATE TABLE env_vars (
    project text not null default '',
    name text not null,        -- an environment variable every node of the project gets (see envvars.py)
    value text not null,       -- a secret's is encrypted: enc:v1:<key id>:<token> (envvars.Keyring)
    secret integer not null default 1,   -- 1: never shown again once saved, and hidden in run logs
    updated_at double precision not null,
    updated_by text, locked integer not null default 0,           -- the signed-in person who last set it, by name (see auth.py)
    primary key (project, name)
);
INSERT INTO "env_vars" VALUES('','K_V0_4_1','value v0.4.1',0,1.79665335080658078e+09,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_18','value v0.4.18',0,1.79665335984773874e+09,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_51','value v0.4.51',0,1.79665336001736474e+09,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_55','value v0.4.55',0,1.79665336030108523e+09,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_64','value v0.4.64',0,1.79665336051595568e+09,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_65','value v0.4.65',0,1.79665336068492746e+09,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_72','value v0.4.72',0,1.7966533608573637e+09,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_107','value v0.4.107',0,1.79743430860114645e+09,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_112','value v0.4.112',0,1.79747688224261474e+09,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_115','value v0.4.115',0,1.79752292181223511e+09,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_127','value v0.4.127',0,1.79779295652510142e+09,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_156','value v0.4.156',0,1798056960.06912,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_167','value v0.4.167',0,1.79812075769395232e+09,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_200','value v0.4.200',0,1.79838447418797421e+09,'ada',0);
CREATE TABLE exuvia_schema (
    component text primary key,     -- whose tables: store, agent_mcp, ...
    version integer not null,       -- how many of its migration steps have run
    updated_at double precision     -- when the last of them ran
);
INSERT INTO "exuvia_schema" VALUES('store',13,1.79838447411632275e+09);
INSERT INTO "exuvia_schema" VALUES('agent_mcp',3,1.79665335080700182e+09);
CREATE TABLE node_state (
    project text not null default '',
    node text not null,
    data text not null,           -- json object
    run_id text,                  -- the run that wrote it; null when set through the API
    updated_at double precision not null,
    updated_by text,              -- the signed-in person who set it through the API, by name
    primary key (project, node)
);
INSERT INTO "node_state" VALUES('','n_v0_4_65','{"cursor": "v0.4.65"}','9c4eab1a1a38',1.79665336068623352e+09,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_72','{"cursor": "v0.4.72"}','246edaf65036',1.79665336085799479e+09,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_107','{"cursor": "v0.4.107"}','81125ffb0006',1.79743430861058735e+09,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_112','{"cursor": "v0.4.112"}','4e37584fd30d',1.7974768822543044e+09,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_115','{"cursor": "v0.4.115"}','386e52ef0ecb',1.79752292182181167e+09,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_127','{"cursor": "v0.4.127"}','02d37faeb370',1.79779295653642797e+09,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_156','{"cursor": "v0.4.156"}','f4eb06d48735',1.79805696008165192e+09,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_167','{"cursor": "v0.4.167"}','cb334591c99f',1.79812075769457745e+09,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_200','{"cursor": "v0.4.200"}','a289e38793fc',1.79838447419829583e+09,NULL);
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
INSERT INTO "output_files" VALUES('','n_v0_4_107_p','','.exuvia/artifacts/n_v0_4_107_p/v0_4_107.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_112_p','','.exuvia/artifacts/n_v0_4_112_p/v0_4_112.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_115_p','','.exuvia/artifacts/n_v0_4_115_p/v0_4_115.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_127_p','','.exuvia/artifacts/n_v0_4_127_p/v0_4_127.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_156_p','','.exuvia/artifacts/n_v0_4_156_p/v0_4_156.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_167_p','','.exuvia/artifacts/n_v0_4_167_p/v0_4_167.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_200_p','','.exuvia/artifacts/n_v0_4_200_p/v0_4_200.parquet','["2024"]',2,1,NULL);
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
INSERT INTO "output_partitions" VALUES('','n_v0_4_107_p','','2024','d_v0_4_107',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_112_p','','2024','d_v0_4_112',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_115_p','','2024','d_v0_4_115',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_127_p','','2024','d_v0_4_127',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_156_p','','2024','d_v0_4_156',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_167_p','','2024','d_v0_4_167',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_200_p','','2024','d_v0_4_200',2,1,NULL);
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
INSERT INTO "posts" VALUES('','p_v0_4_18','ee69b16041ef','n_v0_4_18',0,'manual','{"day": "1"}','day=1','ada',1.79665335984803962e+09,'Posted by **v0.4.18**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_51','f3a52168a208','n_v0_4_51',0,'manual','{"day": "1"}','day=1','ada',1.79665336001767754e+09,'Posted by **v0.4.51**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_55','958db655df8c','n_v0_4_55',0,'manual','{"day": "1"}','day=1','ada',1.79665336030177354e+09,'Posted by **v0.4.55**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_64','500c4ddb3d5f','n_v0_4_64',0,'manual','{"day": "1"}','day=1','ada',1.79665336051622676e+09,'Posted by **v0.4.64**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_65','9c4eab1a1a38','n_v0_4_65',0,'manual','{"day": "1"}','day=1','ada',1.79665336068546724e+09,'Posted by **v0.4.65**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_72','246edaf65036','n_v0_4_72',0,'manual','{"day": "1"}','day=1','ada',1.79665336085764551e+09,'Posted by **v0.4.72**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_107','81125ffb0006','n_v0_4_107',0,'manual','{"day": "1"}','day=1','ada',1.79743430860594153e+09,'Posted by **v0.4.107**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_112','4e37584fd30d','n_v0_4_112',0,'manual','{"day": "1"}','day=1','ada',1.79747688224814343e+09,'Posted by **v0.4.112**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_115','386e52ef0ecb','n_v0_4_115',0,'manual','{"day": "1"}','day=1','ada',1.79752292181660103e+09,'Posted by **v0.4.115**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_127','02d37faeb370','n_v0_4_127',0,'manual','{"day": "1"}','day=1','ada',1.79779295653073501e+09,'Posted by **v0.4.127**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_156','f4eb06d48735','n_v0_4_156',0,'manual','{"day": "1"}','day=1','ada',1.79805696007509231e+09,'Posted by **v0.4.156**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_167','cb334591c99f','n_v0_4_167',0,'manual','{"day": "1"}','day=1','ada',1.79812075769423651e+09,'Posted by **v0.4.167**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_200','a289e38793fc','n_v0_4_200',0,'manual','{"day": "1"}','day=1','ada',1.79838447419244933e+09,'Posted by **v0.4.200**',NULL);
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
INSERT INTO "publish_status" VALUES('','n_v0_4_65','day=1','wh:t_v0_4_65','9c4eab1a1a38','a_v0_4_65',1.79665336068730568e+09,1,NULL,'c_v0_4_65',1.79665336068730568e+09);
INSERT INTO "publish_status" VALUES('','n_v0_4_72','day=1','wh:t_v0_4_72','246edaf65036','a_v0_4_72',1.7966533608585906e+09,1,NULL,'c_v0_4_72',1.7966533608585906e+09);
INSERT INTO "publish_status" VALUES('','n_v0_4_107','day=1','wh:t_v0_4_107','81125ffb0006','a_v0_4_107',1.79743430861969041e+09,1,NULL,'c_v0_4_107',1.79743430861969041e+09);
INSERT INTO "publish_status" VALUES('','n_v0_4_112','day=1','wh:t_v0_4_112','4e37584fd30d','a_v0_4_112',1.79747688226659131e+09,1,NULL,'c_v0_4_112',1.79747688226659131e+09);
INSERT INTO "publish_status" VALUES('','n_v0_4_115','day=1','wh:t_v0_4_115','386e52ef0ecb','a_v0_4_115',1.79752292183102822e+09,1,NULL,'c_v0_4_115',1.79752292183102822e+09);
INSERT INTO "publish_status" VALUES('','n_v0_4_127','day=1','wh:t_v0_4_127','02d37faeb370','a_v0_4_127',1.79779295654760837e+09,1,NULL,'c_v0_4_127',1.79779295654760837e+09);
INSERT INTO "publish_status" VALUES('','n_v0_4_156','day=1','wh:t_v0_4_156','f4eb06d48735','a_v0_4_156',1.79805696009314298e+09,1,NULL,'c_v0_4_156',1.79805696009314298e+09);
INSERT INTO "publish_status" VALUES('','n_v0_4_167','day=1','wh:t_v0_4_167','cb334591c99f','a_v0_4_167',1.79812075769506764e+09,1,NULL,'c_v0_4_167',1.79812075769506764e+09);
INSERT INTO "publish_status" VALUES('','n_v0_4_200','day=1','wh:t_v0_4_200','a289e38793fc','a_v0_4_200',1.7983844742079451e+09,1,NULL,'c_v0_4_200',1.7983844742079451e+09);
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
INSERT INTO "published" VALUES('','n_v0_4_65','day=1','wh:t_v0_4_65','','a_v0_4_65',3,'c_v0_4_65',1.79665336068678975e+09);
INSERT INTO "published" VALUES('','n_v0_4_72','day=1','wh:t_v0_4_72','','a_v0_4_72',3,'c_v0_4_72',1.79665336085829424e+09);
INSERT INTO "published" VALUES('','n_v0_4_107','day=1','wh:t_v0_4_107','','a_v0_4_107',3,'c_v0_4_107',1.79743430861502218e+09);
INSERT INTO "published" VALUES('','n_v0_4_112','day=1','wh:t_v0_4_112','','a_v0_4_112',3,'c_v0_4_112',1.79747688226000928e+09);
INSERT INTO "published" VALUES('','n_v0_4_115','day=1','wh:t_v0_4_115','','a_v0_4_115',3,'c_v0_4_115',1.79752292182648038e+09);
INSERT INTO "published" VALUES('','n_v0_4_127','day=1','wh:t_v0_4_127','','a_v0_4_127',3,'c_v0_4_127',1.79779295654184889e+09);
INSERT INTO "published" VALUES('','n_v0_4_156','day=1','wh:t_v0_4_156','','a_v0_4_156',3,'c_v0_4_156',1.79805696008682394e+09);
INSERT INTO "published" VALUES('','n_v0_4_167','day=1','wh:t_v0_4_167','','a_v0_4_167',3,'c_v0_4_167',1.7981207576948421e+09);
INSERT INTO "published" VALUES('','n_v0_4_200','day=1','wh:t_v0_4_200','','a_v0_4_200',3,'c_v0_4_200',1.79838447420331358e+09);
CREATE TABLE push_batches (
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
);
CREATE TABLE retention_audits (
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
);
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
    logic_hash text, emails text, cascade_from text, authorized_by text, authorized_by_user text, restricted_to_user text, receipt text, expired_at double precision, expired_by text, boundary text,        -- code_hash with descriptions taken out (project.logic_text): what freshness compares
    primary key (project, id)
);
INSERT INTO "runs" VALUES('','67370ca51698','n_v0_4_1','b_v0_4_1','manual','success',1.79665335080243968e+09,1.79665335080274295e+09,1.79665335080274319e+09,'h_v0_4_1','{}','a_v0_4_1','.exuvia/artifacts/n_v0_4_1/a_v0_4_1.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.1
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_1',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','5f4e9fd96809','n_v0_4_1','b_v0_4_1','schedule','queued',1.7966533508034625e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','3c430aac62b2','n_v0_4_1_p','b_v0_4_1','schedule','success',1.79665335080375671e+09,NULL,1.7966533508040471e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','ee69b16041ef','n_v0_4_18','b_v0_4_18','manual','success',1.79665335984228658e+09,1.7966533598427515e+09,1.7966533598427515e+09,'h_v0_4_18','{}','a_v0_4_18','.exuvia/artifacts/n_v0_4_18/a_v0_4_18.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.18
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_18',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','1def61cf9e52','n_v0_4_18','b_v0_4_18','schedule','queued',1.79665335984374332e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','5f67ad9bca73','n_v0_4_18_p','b_v0_4_18','schedule','success',1.79665335984421944e+09,NULL,1.79665335984459519e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','f3a52168a208','n_v0_4_51','b_v0_4_51','manual','success',1.79665336001132798e+09,1.79665336001187324e+09,1.79665336001187324e+09,'h_v0_4_51','{}','a_v0_4_51','.exuvia/artifacts/n_v0_4_51/a_v0_4_51.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.51
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_51','[{"subject": "Report v0_4_51", "to": ["a@example.com"], "status": "sent"}]',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','9e9aae77e518','n_v0_4_51','b_v0_4_51','schedule','queued',1.79665336001305866e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','fe2da13b3f5f','n_v0_4_51_p','b_v0_4_51','schedule','success',1.79665336001346731e+09,NULL,1.79665336001386761e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','958db655df8c','n_v0_4_55','b_v0_4_55','manual','success',1.79665336029183387e+09,1.79665336029248785e+09,1.79665336029248833e+09,'h_v0_4_55','{}','a_v0_4_55','.exuvia/artifacts/n_v0_4_55/a_v0_4_55.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.55
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_55','[{"subject": "Report v0_4_55", "to": ["a@example.com"], "status": "sent"}]',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','d0f77123f276','n_v0_4_55','b_v0_4_55','schedule','queued',1.79665336029412627e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','6bf20c29016d','n_v0_4_55_p','b_v0_4_55','schedule','success',1.79665336029474353e+09,NULL,1.79665336029533505e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','500c4ddb3d5f','n_v0_4_64','b_v0_4_64','manual','success',1.79665336050917553e+09,1.79665336050960707e+09,1.79665336050960707e+09,'h_v0_4_64','{}','a_v0_4_64','.exuvia/artifacts/n_v0_4_64/a_v0_4_64.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.64
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_64','[{"subject": "Report v0_4_64", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_64", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','02c03185deb2','n_v0_4_64','b_v0_4_64','schedule','queued',1.79665336051041793e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','1f347c586852','n_v0_4_64_p','b_v0_4_64','schedule','success',1.79665336051078534e+09,NULL,1.79665336051338315e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','9c4eab1a1a38','n_v0_4_65','b_v0_4_65','manual','success',1.79665336067851781e+09,1.79665336067905211e+09,1.79665336067905235e+09,'h_v0_4_65','{}','a_v0_4_65','.exuvia/artifacts/n_v0_4_65/a_v0_4_65.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.65
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_65','[{"subject": "Report v0_4_65", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_65", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','3eae62026d7f','n_v0_4_65','b_v0_4_65','schedule','queued',1.79665336068024826e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','5cfb3e78d505','n_v0_4_65_p','b_v0_4_65','schedule','success',1.79665336068066906e+09,NULL,1.79665336068122267e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','246edaf65036','n_v0_4_72','b_v0_4_72','manual','success',1796653360.85212,1.7966533608533926e+09,1.79665336085339283e+09,'h_v0_4_72','{}','a_v0_4_72','.exuvia/artifacts/n_v0_4_72/a_v0_4_72.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.72
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_72','[{"subject": "Report v0_4_72", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_72", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','23f12a09f055','n_v0_4_72','b_v0_4_72','schedule','queued',1.79665336085416221e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','7607e58e430c','n_v0_4_72_p','b_v0_4_72','schedule','success',1.79665336085449147e+09,NULL,1.79665336085481476e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','81125ffb0006','n_v0_4_107','b_v0_4_107','manual','success',1.79743430854219245e+09,1.79743430854673075e+09,1.79743430854673123e+09,'h_v0_4_107','{}','a_v0_4_107','.exuvia/artifacts/n_v0_4_107/a_v0_4_107.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.107
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_107','[{"subject": "Report v0_4_107", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_107", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','d49b4feb3061','n_v0_4_107','b_v0_4_107','schedule','queued',1.79743430855658984e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','4a3438f58bd9','n_v0_4_107_p','b_v0_4_107','schedule','success',1.79743430856152415e+09,NULL,1.79743430856624436e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','4e37584fd30d','n_v0_4_112','b_v0_4_112','manual','success',1.79747688217005586e+09,1.79747688217636275e+09,1.79747688217636346e+09,'h_v0_4_112','{}','a_v0_4_112','.exuvia/artifacts/n_v0_4_112/a_v0_4_112.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.112
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_112','[{"subject": "Report v0_4_112", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_112", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','7024390599c1','n_v0_4_112','b_v0_4_112','schedule','queued',1.7974768821913855e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','f886e6f5a904','n_v0_4_112_p','b_v0_4_112','schedule','success',1.79747688219705247e+09,NULL,1.79747688220259547e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','386e52ef0ecb','n_v0_4_115','b_v0_4_115','manual','success',1.79752292175753474e+09,1.79752292176176619e+09,1.79752292176176667e+09,'h_v0_4_115','{}','a_v0_4_115','.exuvia/artifacts/n_v0_4_115/a_v0_4_115.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.115
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_115','[{"subject": "Report v0_4_115", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_115", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','abe4b6784e93','n_v0_4_115','b_v0_4_115','schedule','queued',1.79752292177129101e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','3da86f0add10','n_v0_4_115_p','b_v0_4_115','schedule','success',1.79752292177590727e+09,NULL,1.79752292178024172e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','02d37faeb370','n_v0_4_127','b_v0_4_127','manual','success',1.79779295645202016e+09,1.79779295645804953e+09,1.79779295645805025e+09,'h_v0_4_127','{}','a_v0_4_127','.exuvia/artifacts/n_v0_4_127/a_v0_4_127.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.127
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_127','[{"subject": "Report v0_4_127", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_127", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','0b8e5e9e7ae8','n_v0_4_127','b_v0_4_127','schedule','queued',1.79779295647072887e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','f4eb9473a7fc','n_v0_4_127_p','b_v0_4_127','schedule','success',1.79779295647699069e+09,NULL,1.79779295648278069e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','f4eb06d48735','n_v0_4_156','b_v0_4_156','manual','success',1.79805696000133895e+09,1.79805696000738286e+09,1.79805696000738334e+09,'h_v0_4_156','{}','a_v0_4_156','.exuvia/artifacts/n_v0_4_156/a_v0_4_156.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.156
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_156','[{"subject": "Report v0_4_156", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_156", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','6052e928aa93','n_v0_4_156','b_v0_4_156','schedule','queued',1.7980569600182693e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','2f30b2e9d0eb','n_v0_4_156_p','b_v0_4_156','schedule','success',1.79805696002413463e+09,NULL,1.79805696003028392e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','cb334591c99f','n_v0_4_167','b_v0_4_167','manual','success',1.79812075768985939e+09,1.79812075769037985e+09,1798120757.69038,'h_v0_4_167','{}','a_v0_4_167','.exuvia/artifacts/n_v0_4_167/a_v0_4_167.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.167
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_167','[{"subject": "Report v0_4_167", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_167", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','8d07067268f0','n_v0_4_167','b_v0_4_167','schedule','queued',1.79812075769123029e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','d5bc1467bd16','n_v0_4_167_p','b_v0_4_167','schedule','success',1.79812075769147801e+09,NULL,1.79812075769170713e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','a289e38793fc','n_v0_4_200','b_v0_4_200','manual','success',1.79838447412597417e+09,1.79838447413179659e+09,1.79838447413179731e+09,'h_v0_4_200','{}','a_v0_4_200','.exuvia/artifacts/n_v0_4_200/a_v0_4_200.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.200
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_200','[{"subject": "Report v0_4_200", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_200", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','3ff6c7dc22cd','n_v0_4_200','b_v0_4_200','schedule','queued',1.79838447414185118e+09,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','9324465d0f6f','n_v0_4_200_p','b_v0_4_200','schedule','success',1.79838447414683961e+09,NULL,1.79838447415191817e+09,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
CREATE TABLE schedule_authorizations (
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
);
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
INSERT INTO "schedule_state" VALUES('','n_v0_4_107','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_112','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_115','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_127','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_156','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_167','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_200','0 * * * *',1700000000.0);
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
INSERT INTO "schedules" VALUES('','n_v0_4_107',1);
INSERT INTO "schedules" VALUES('','n_v0_4_112',1);
INSERT INTO "schedules" VALUES('','n_v0_4_115',1);
INSERT INTO "schedules" VALUES('','n_v0_4_127',1);
INSERT INTO "schedules" VALUES('','n_v0_4_156',1);
INSERT INTO "schedules" VALUES('','n_v0_4_167',1);
INSERT INTO "schedules" VALUES('','n_v0_4_200',1);
CREATE TABLE source_files (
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
    rel_path text not null,       -- project-relative path under .exuvia/artifacts/<node>/files/
    created_at double precision not null,
    expired_at double precision,
    primary key (project, id)
);
CREATE TABLE stored_artifacts (
    project text not null default '',
    path text not null, bytes integer, uploaded_at double precision, manifest text,        -- artifact_path of an output that is in the remote artifact store
    primary key (project, path)
);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_1/a_v0_4_1.parquet',NULL,NULL,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_18/a_v0_4_18.parquet',NULL,NULL,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_51/a_v0_4_51.parquet',NULL,NULL,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_55/a_v0_4_55.parquet',NULL,NULL,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_64/a_v0_4_64.parquet',NULL,NULL,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_65/a_v0_4_65.parquet',NULL,NULL,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_72/a_v0_4_72.parquet',NULL,NULL,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_107/a_v0_4_107.parquet',NULL,NULL,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_112/a_v0_4_112.parquet',NULL,1.79747688222026801e+09,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_115/a_v0_4_115.parquet',NULL,1.79752292179355478e+09,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_127/a_v0_4_127.parquet',NULL,1.79779295650120759e+09,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_156/a_v0_4_156.parquet',NULL,1.79805696004800724e+09,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_167/a_v0_4_167.parquet',NULL,1.79812075769261884e+09,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_200/a_v0_4_200.parquet',NULL,1.79838447416720366e+09,NULL);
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
CREATE INDEX push_batches_idempotency on push_batches(project, idempotency_key);
CREATE INDEX retention_audits_time on retention_audits(project, applied_at);
CREATE INDEX source_files_run on source_files(project, run_id);
CREATE INDEX source_files_node_key on source_files(project, node, source_key);
COMMIT;
