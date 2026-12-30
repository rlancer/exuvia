-- A project database as exuvia left it, for tests/test_schema_upgrade.py.
-- Made by tests/fixtures/schema/make_fixture.py (its docstring says how to make the next one):
--   make_fixture.py --base v0.4.210.sql v0.4.217
-- seeded by: v0.4.1 v0.4.18 v0.4.51 v0.4.55 v0.4.64 v0.4.65 v0.4.72 v0.4.107 v0.4.112 v0.4.115 v0.4.127 v0.4.156 v0.4.167 v0.4.200 v0.4.203 v0.4.210 v0.4.217
-- schema versions: agent_mcp=3 store=16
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
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_107','https://mcp.example.com/v0_4_107','made by v0.4.107','["X-Key"]',1797434308.6296132,1797434308.6296132);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_112','https://mcp.example.com/v0_4_112','made by v0.4.112','["X-Key"]',1797476882.2788966,1797476882.2788966);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_115','https://mcp.example.com/v0_4_115','made by v0.4.115','["X-Key"]',1797522921.8406596,1797522921.8406596);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_127','https://mcp.example.com/v0_4_127','made by v0.4.127','["X-Key"]',1797792956.5596647,1797792956.5596647);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_156','https://mcp.example.com/v0_4_156','made by v0.4.156','["X-Key"]',1798056960.1053977,1798056960.1053977);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_167','https://mcp.example.com/v0_4_167','made by v0.4.167','["X-Key"]',1798120757.6961215,1798120757.6961215);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_200','https://mcp.example.com/v0_4_200','made by v0.4.200','["X-Key"]',1798384474.2193861,1798384474.2193861);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_203','https://mcp.example.com/v0_4_203','made by v0.4.203','["X-Key"]',1798431496.6116707,1798431496.6116707);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_210','https://mcp.example.com/v0_4_210','made by v0.4.210','["X-Key"]',1798558978.1140916,1798558978.1140916);
INSERT INTO "agent_mcp_presets" VALUES('','p0_4_217','https://mcp.example.com/v0_4_217','made by v0.4.217','["X-Key"]',1798587512.2355044,1798587512.2355044);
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
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_107','https://mcp.example.com/v0_4_107','{"X-Key": "secret-v0_4_107"}',NULL,1,1797434308.6246533,1797434308.6246533);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_112','https://mcp.example.com/v0_4_112','{"X-Key": "secret-v0_4_112"}',NULL,1,1797476882.27249,1797476882.27249);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_115','https://mcp.example.com/v0_4_115','{"X-Key": "secret-v0_4_115"}',NULL,1,1797522921.8359337,1797522921.8359337);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_127','https://mcp.example.com/v0_4_127','{"X-Key": "secret-v0_4_127"}',NULL,1,1797792956.5533931,1797792956.5533931);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_156','https://mcp.example.com/v0_4_156','{"X-Key": "secret-v0_4_156"}',NULL,1,1798056960.0998285,1798056960.0998285);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_167','https://mcp.example.com/v0_4_167','{"X-Key": "secret-v0_4_167"}',NULL,1,1798120757.6955247,1798120757.6955247);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_200','https://mcp.example.com/v0_4_200','{"X-Key": "secret-v0_4_200"}',NULL,1,1798384474.2135153,1798384474.2135153);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_203','https://mcp.example.com/v0_4_203','{"X-Key": "secret-v0_4_203"}',NULL,1,1798431496.6112454,1798431496.6112454);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_210','https://mcp.example.com/v0_4_210','{"X-Key": "secret-v0_4_210"}',NULL,1,1798558978.1133757,1798558978.1133757);
INSERT INTO "agent_mcp_servers" VALUES('','u-ada','m0_4_217','https://mcp.example.com/v0_4_217','{"X-Key": "secret-v0_4_217"}',NULL,1,1798587512.2349339,1798587512.2349339);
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
INSERT INTO "agent_sessions" VALUES('','s_v0_4_1','[{"role": "user", "content": "hello from v0.4.1"}]','[{"type": "user", "text": "What does n_v0_4_1 do?"}]',1796653350.8055723,'What does n_v0_4_1 do?',1796653350.8055723,'ada','u-ada',NULL);
INSERT INTO "agent_sessions" VALUES('','s_v0_4_18','[{"role": "user", "content": "hello from v0.4.18"}]','[{"type": "user", "text": "What does n_v0_4_18 do?"}]',1796653359.8463194,'What does n_v0_4_18 do?',1796653359.8463194,'ada','u-ada',NULL);
INSERT INTO "agent_sessions" VALUES('','s_v0_4_51','[{"role": "user", "content": "hello from v0.4.51"}]','[{"type": "user", "text": "What does n_v0_4_51 do?"}]',1796653360.0158155,'What does n_v0_4_51 do?',1796653360.0158155,'ada','u-ada',NULL);
INSERT INTO "agent_sessions" VALUES('','s_v0_4_55','[{"role": "user", "content": "hello from v0.4.55"}]','[{"type": "user", "text": "What does n_v0_4_55 do?"}]',1796653360.2983477,'What does n_v0_4_55 do?',1796653360.2983477,'ada','u-ada',NULL);
INSERT INTO "agent_sessions" VALUES('','s_v0_4_107','[{"role": "user", "content": "hello from v0.4.107"}]','[{"type": "user", "text": "What does n_v0_4_107 do?"}]',1797434308.5873063,'What does n_v0_4_107 do?',1797434308.5873063,'ada','u-ada','[["nodes/n_v0_4_107.py", "h_v0_4_107"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_112','[{"role": "user", "content": "hello from v0.4.112"}]','[{"type": "user", "text": "What does n_v0_4_112 do?"}]',1797476882.2256033,'What does n_v0_4_112 do?',1797476882.2256033,'ada','u-ada','[["nodes/n_v0_4_112.py", "h_v0_4_112"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_115','[{"role": "user", "content": "hello from v0.4.115"}]','[{"type": "user", "text": "What does n_v0_4_115 do?"}]',1797522921.7981238,'What does n_v0_4_115 do?',1797522921.7981238,'ada','u-ada','[["nodes/n_v0_4_115.py", "h_v0_4_115"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_127','[{"role": "user", "content": "hello from v0.4.127"}]','[{"type": "user", "text": "What does n_v0_4_127 do?"}]',1797792956.5075383,'What does n_v0_4_127 do?',1797792956.5075383,'ada','u-ada','[["nodes/n_v0_4_127.py", "h_v0_4_127"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_156','[{"role": "user", "content": "hello from v0.4.156"}]','[{"type": "user", "text": "What does n_v0_4_156 do?"}]',1798056960.0534573,'What does n_v0_4_156 do?',1798056960.0534573,'ada','u-ada','[["nodes/n_v0_4_156.py", "h_v0_4_156"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_167','[{"role": "user", "content": "hello from v0.4.167"}]','[{"type": "user", "text": "What does n_v0_4_167 do?"}]',1798120757.692925,'What does n_v0_4_167 do?',1798120757.692925,'ada','u-ada','[["nodes/n_v0_4_167.py", "h_v0_4_167"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_200','[{"role": "user", "content": "hello from v0.4.200"}]','[{"type": "user", "text": "What does n_v0_4_200 do?"}]',1798384474.1724894,'What does n_v0_4_200 do?',1798384474.1724894,'ada','u-ada','[["nodes/n_v0_4_200.py", "h_v0_4_200"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_203','[{"role": "user", "content": "hello from v0.4.203"}]','[{"type": "user", "text": "What does n_v0_4_203 do?"}]',1798431496.6094532,'What does n_v0_4_203 do?',1798431496.6094532,'ada','u-ada','[["nodes/n_v0_4_203.py", "h_v0_4_203"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_210','[{"role": "user", "content": "hello from v0.4.210"}]','[{"type": "user", "text": "What does n_v0_4_210 do?"}]',1798558978.1093526,'What does n_v0_4_210 do?',1798558978.1093526,'ada','u-ada','[["nodes/n_v0_4_210.py", "h_v0_4_210"]]');
INSERT INTO "agent_sessions" VALUES('','s_v0_4_217','[{"role": "user", "content": "hello from v0.4.217"}]','[{"type": "user", "text": "What does n_v0_4_217 do?"}]',1798587512.2305951,'What does n_v0_4_217 do?',1798587512.2305951,'ada','u-ada','[["nodes/n_v0_4_217.py", "h_v0_4_217"]]');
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
INSERT INTO "code_blobs" VALUES('','h_v0_4_203','def run():
    return ''v0.4.203''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_210','def run():
    return ''v0.4.210''
');
INSERT INTO "code_blobs" VALUES('','h_v0_4_217','def run():
    return ''v0.4.217''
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
INSERT INTO "code_revisions" VALUES('','18f1c4fafeb4c5911269388ceee44c81','nodes/n_v0_4_107.py','n_v0_4_107','h_v0_4_107','api',1797434308.5915861,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f1ebb3715baebc4b7145403cdd455d','nodes/n_v0_4_112.py','n_v0_4_112','h_v0_4_112','api',1797476882.2309623,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f21592ddb335a84cf05bede71844dc','nodes/n_v0_4_115.py','n_v0_4_115','h_v0_4_115','api',1797522921.8030405,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f30b2b38afe7955e448c7e24c94daf','nodes/n_v0_4_127.py','n_v0_4_127','h_v0_4_127','api',1797792956.5133123,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f3fb47563292f418acd86f7f32423c','nodes/n_v0_4_156.py','n_v0_4_156','h_v0_4_156','api',1798056960.0582783,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f4354d618ec0f7506880f1226c45bc','nodes/n_v0_4_167.py','n_v0_4_167','h_v0_4_167','api',1798120757.6931334,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f52526a8f0997161cf46d73f5c444f','nodes/n_v0_4_200.py','n_v0_4_200','h_v0_4_200','api',1798384474.177629,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f54feaec4b7dd1d26b4dc435774387','nodes/n_v0_4_203.py','n_v0_4_203','h_v0_4_203','api',1798431496.6096561,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f5c3dc85d496d0084887d91da2455f','nodes/n_v0_4_210.py','n_v0_4_210','h_v0_4_210','api',1798558978.1098337,NULL,'ada','u-ada');
INSERT INTO "code_revisions" VALUES('','18f5ddd023fa959533c1308a3eda4ca5','nodes/n_v0_4_217.py','n_v0_4_217','h_v0_4_217','api',1798587512.2309091,NULL,'ada','u-ada');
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
INSERT INTO "code_tags" VALUES('','tag_v0_4_107','18f1c4fafeb4c5911269388ceee44c81','made by v0.4.107','ada','u-ada',1797434308.5965321);
INSERT INTO "code_tags" VALUES('','tag_v0_4_112','18f1ebb3715baebc4b7145403cdd455d','made by v0.4.112','ada','u-ada',1797476882.2367649);
INSERT INTO "code_tags" VALUES('','tag_v0_4_115','18f21592ddb335a84cf05bede71844dc','made by v0.4.115','ada','u-ada',1797522921.8078249);
INSERT INTO "code_tags" VALUES('','tag_v0_4_127','18f30b2b38afe7955e448c7e24c94daf','made by v0.4.127','ada','u-ada',1797792956.5193918);
INSERT INTO "code_tags" VALUES('','tag_v0_4_156','18f3fb47563292f418acd86f7f32423c','made by v0.4.156','ada','u-ada',1798056960.0639646);
INSERT INTO "code_tags" VALUES('','tag_v0_4_167','18f4354d618ec0f7506880f1226c45bc','made by v0.4.167','ada','u-ada',1798120757.6936131);
INSERT INTO "code_tags" VALUES('','tag_v0_4_200','18f52526a8f0997161cf46d73f5c444f','made by v0.4.200','ada','u-ada',1798384474.1825938);
INSERT INTO "code_tags" VALUES('','tag_v0_4_203','18f54feaec4b7dd1d26b4dc435774387','made by v0.4.203','ada','u-ada',1798431496.6099894);
INSERT INTO "code_tags" VALUES('','tag_v0_4_210','18f5c3dc85d496d0084887d91da2455f','made by v0.4.210','ada','u-ada',1798558978.1105812);
INSERT INTO "code_tags" VALUES('','tag_v0_4_217','18f5ddd023fa959533c1308a3eda4ca5','made by v0.4.217','ada','u-ada',1798587512.2314277);
CREATE TABLE env_vars (
    project text not null default '',
    name text not null,        -- an environment variable every node of the project gets (see envvars.py)
    value text not null,       -- a secret's is encrypted: enc:v1:<key id>:<token> (envvars.Keyring)
    secret integer not null default 1,   -- 1: never shown again once saved, and hidden in run logs
    updated_at double precision not null,
    updated_by text, locked integer not null default 0,           -- the signed-in person who last set it, by name (see auth.py)
    primary key (project, name)
);
INSERT INTO "env_vars" VALUES('','K_V0_4_1','value v0.4.1',0,1796653350.8065808,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_18','value v0.4.18',0,1796653359.8477387,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_51','value v0.4.51',0,1796653360.0173647,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_55','value v0.4.55',0,1796653360.3010852,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_64','value v0.4.64',0,1796653360.5159557,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_65','value v0.4.65',0,1796653360.6849275,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_72','value v0.4.72',0,1796653360.8573637,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_107','value v0.4.107',0,1797434308.6011465,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_112','value v0.4.112',0,1797476882.2426148,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_115','value v0.4.115',0,1797522921.8122351,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_127','value v0.4.127',0,1797792956.5251014,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_156','value v0.4.156',0,1798056960.0691199,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_167','value v0.4.167',0,1798120757.6939523,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_200','value v0.4.200',0,1798384474.1879742,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_203','value v0.4.203',0,1798431496.6102185,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_210','value v0.4.210',0,1798558978.111001,'ada',0);
INSERT INTO "env_vars" VALUES('','K_V0_4_217','value v0.4.217',0,1798587512.23206,'ada',0);
CREATE TABLE exuvia_schema (
    component text primary key,     -- whose tables: store, agent_mcp, ...
    version integer not null,       -- how many of its migration steps have run
    updated_at double precision     -- when the last of them ran
);
INSERT INTO "exuvia_schema" VALUES('store',16,1798587512.2271247);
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
INSERT INTO "node_state" VALUES('','n_v0_4_107','{"cursor": "v0.4.107"}','81125ffb0006',1797434308.6105874,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_112','{"cursor": "v0.4.112"}','4e37584fd30d',1797476882.2543044,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_115','{"cursor": "v0.4.115"}','386e52ef0ecb',1797522921.8218117,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_127','{"cursor": "v0.4.127"}','02d37faeb370',1797792956.536428,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_156','{"cursor": "v0.4.156"}','f4eb06d48735',1798056960.0816519,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_167','{"cursor": "v0.4.167"}','cb334591c99f',1798120757.6945775,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_200','{"cursor": "v0.4.200"}','a289e38793fc',1798384474.1982958,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_203','{"cursor": "v0.4.203"}','aafd2746d803',1798431496.6105981,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_210','{"cursor": "v0.4.210"}','d337868e8bbf',1798558978.1118965,NULL);
INSERT INTO "node_state" VALUES('','n_v0_4_217','{"cursor": "v0.4.217"}','1d01dec29c0d',1798587512.2336736,NULL);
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
INSERT INTO "output_files" VALUES('','n_v0_4_203_p','','.exuvia/artifacts/n_v0_4_203_p/v0_4_203.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_210_p','','.exuvia/artifacts/n_v0_4_210_p/v0_4_210.parquet','["2024"]',2,1,NULL);
INSERT INTO "output_files" VALUES('','n_v0_4_217_p','','.exuvia/artifacts/n_v0_4_217_p/v0_4_217.parquet','["2024"]',2,1,NULL);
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
INSERT INTO "output_partitions" VALUES('','n_v0_4_203_p','','2024','d_v0_4_203',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_210_p','','2024','d_v0_4_210',2,1,NULL);
INSERT INTO "output_partitions" VALUES('','n_v0_4_217_p','','2024','d_v0_4_217',2,1,NULL);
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
INSERT INTO "posts" VALUES('','p_v0_4_107','81125ffb0006','n_v0_4_107',0,'manual','{"day": "1"}','day=1','ada',1797434308.6059415,'Posted by **v0.4.107**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_112','4e37584fd30d','n_v0_4_112',0,'manual','{"day": "1"}','day=1','ada',1797476882.2481434,'Posted by **v0.4.112**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_115','386e52ef0ecb','n_v0_4_115',0,'manual','{"day": "1"}','day=1','ada',1797522921.816601,'Posted by **v0.4.115**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_127','02d37faeb370','n_v0_4_127',0,'manual','{"day": "1"}','day=1','ada',1797792956.530735,'Posted by **v0.4.127**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_156','f4eb06d48735','n_v0_4_156',0,'manual','{"day": "1"}','day=1','ada',1798056960.0750923,'Posted by **v0.4.156**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_167','cb334591c99f','n_v0_4_167',0,'manual','{"day": "1"}','day=1','ada',1798120757.6942365,'Posted by **v0.4.167**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_200','a289e38793fc','n_v0_4_200',0,'manual','{"day": "1"}','day=1','ada',1798384474.1924493,'Posted by **v0.4.200**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_203','aafd2746d803','n_v0_4_203',0,'manual','{"day": "1"}','day=1','ada',1798431496.6103597,'Posted by **v0.4.203**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_210','d337868e8bbf','n_v0_4_210',0,'manual','{"day": "1"}','day=1','ada',1798558978.1114125,'Posted by **v0.4.210**',NULL);
INSERT INTO "posts" VALUES('','p_v0_4_217','1d01dec29c0d','n_v0_4_217',0,'manual','{"day": "1"}','day=1','ada',1798587512.2330909,'Posted by **v0.4.217**',NULL);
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
INSERT INTO "publish_status" VALUES('','n_v0_4_107','day=1','wh:t_v0_4_107','81125ffb0006','a_v0_4_107',1797434308.6196904,1,NULL,'c_v0_4_107',1797434308.6196904);
INSERT INTO "publish_status" VALUES('','n_v0_4_112','day=1','wh:t_v0_4_112','4e37584fd30d','a_v0_4_112',1797476882.2665913,1,NULL,'c_v0_4_112',1797476882.2665913);
INSERT INTO "publish_status" VALUES('','n_v0_4_115','day=1','wh:t_v0_4_115','386e52ef0ecb','a_v0_4_115',1797522921.8310282,1,NULL,'c_v0_4_115',1797522921.8310282);
INSERT INTO "publish_status" VALUES('','n_v0_4_127','day=1','wh:t_v0_4_127','02d37faeb370','a_v0_4_127',1797792956.5476084,1,NULL,'c_v0_4_127',1797792956.5476084);
INSERT INTO "publish_status" VALUES('','n_v0_4_156','day=1','wh:t_v0_4_156','f4eb06d48735','a_v0_4_156',1798056960.093143,1,NULL,'c_v0_4_156',1798056960.093143);
INSERT INTO "publish_status" VALUES('','n_v0_4_167','day=1','wh:t_v0_4_167','cb334591c99f','a_v0_4_167',1798120757.6950676,1,NULL,'c_v0_4_167',1798120757.6950676);
INSERT INTO "publish_status" VALUES('','n_v0_4_200','day=1','wh:t_v0_4_200','a289e38793fc','a_v0_4_200',1798384474.2079451,1,NULL,'c_v0_4_200',1798384474.2079451);
INSERT INTO "publish_status" VALUES('','n_v0_4_203','day=1','wh:t_v0_4_203','aafd2746d803','a_v0_4_203',1798431496.6109746,1,NULL,'c_v0_4_203',1798431496.6109746);
INSERT INTO "publish_status" VALUES('','n_v0_4_210','day=1','wh:t_v0_4_210','d337868e8bbf','a_v0_4_210',1798558978.112761,1,NULL,'c_v0_4_210',1798558978.112761);
INSERT INTO "publish_status" VALUES('','n_v0_4_217','day=1','wh:t_v0_4_217','1d01dec29c0d','a_v0_4_217',1798587512.2343473,1,NULL,'c_v0_4_217',1798587512.2343473);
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
INSERT INTO "published" VALUES('','n_v0_4_107','day=1','wh:t_v0_4_107','','a_v0_4_107',3,'c_v0_4_107',1797434308.6150222);
INSERT INTO "published" VALUES('','n_v0_4_112','day=1','wh:t_v0_4_112','','a_v0_4_112',3,'c_v0_4_112',1797476882.2600093);
INSERT INTO "published" VALUES('','n_v0_4_115','day=1','wh:t_v0_4_115','','a_v0_4_115',3,'c_v0_4_115',1797522921.8264804);
INSERT INTO "published" VALUES('','n_v0_4_127','day=1','wh:t_v0_4_127','','a_v0_4_127',3,'c_v0_4_127',1797792956.5418489);
INSERT INTO "published" VALUES('','n_v0_4_156','day=1','wh:t_v0_4_156','','a_v0_4_156',3,'c_v0_4_156',1798056960.0868239);
INSERT INTO "published" VALUES('','n_v0_4_167','day=1','wh:t_v0_4_167','','a_v0_4_167',3,'c_v0_4_167',1798120757.6948421);
INSERT INTO "published" VALUES('','n_v0_4_200','day=1','wh:t_v0_4_200','','a_v0_4_200',3,'c_v0_4_200',1798384474.2033136);
INSERT INTO "published" VALUES('','n_v0_4_203','day=1','wh:t_v0_4_203','','a_v0_4_203',3,'c_v0_4_203',1798431496.6107616);
INSERT INTO "published" VALUES('','n_v0_4_210','day=1','wh:t_v0_4_210','','a_v0_4_210',3,'c_v0_4_210',1798558978.1123753);
INSERT INTO "published" VALUES('','n_v0_4_217','day=1','wh:t_v0_4_217','','a_v0_4_217',3,'c_v0_4_217',1798587512.2341051);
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
    logic_hash text, emails text, cascade_from text, authorized_by text, authorized_by_user text, restricted_to_user text, receipt text, expired_at double precision, expired_by text, boundary text, search_index text,        -- code_hash with descriptions taken out (project.logic_text): what freshness compares
    primary key (project, id)
);
INSERT INTO "runs" VALUES('','67370ca51698','n_v0_4_1','b_v0_4_1','manual','success',1796653350.8024397,1796653350.802743,1796653350.8027432,'h_v0_4_1','{}','a_v0_4_1','.exuvia/artifacts/n_v0_4_1/a_v0_4_1.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.1
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_1',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','5f4e9fd96809','n_v0_4_1','b_v0_4_1','schedule','queued',1796653350.8034625,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','3c430aac62b2','n_v0_4_1_p','b_v0_4_1','schedule','success',1796653350.8037567,NULL,1796653350.8040471,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','ee69b16041ef','n_v0_4_18','b_v0_4_18','manual','success',1796653359.8422866,1796653359.8427515,1796653359.8427515,'h_v0_4_18','{}','a_v0_4_18','.exuvia/artifacts/n_v0_4_18/a_v0_4_18.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.18
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_18',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','1def61cf9e52','n_v0_4_18','b_v0_4_18','schedule','queued',1796653359.8437433,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','5f67ad9bca73','n_v0_4_18_p','b_v0_4_18','schedule','success',1796653359.8442195,NULL,1796653359.8445952,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','f3a52168a208','n_v0_4_51','b_v0_4_51','manual','success',1796653360.011328,1796653360.0118733,1796653360.0118733,'h_v0_4_51','{}','a_v0_4_51','.exuvia/artifacts/n_v0_4_51/a_v0_4_51.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.51
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_51','[{"subject": "Report v0_4_51", "to": ["a@example.com"], "status": "sent"}]',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','9e9aae77e518','n_v0_4_51','b_v0_4_51','schedule','queued',1796653360.0130587,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','fe2da13b3f5f','n_v0_4_51_p','b_v0_4_51','schedule','success',1796653360.0134673,NULL,1796653360.0138676,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','958db655df8c','n_v0_4_55','b_v0_4_55','manual','success',1796653360.2918339,1796653360.2924879,1796653360.2924883,'h_v0_4_55','{}','a_v0_4_55','.exuvia/artifacts/n_v0_4_55/a_v0_4_55.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.55
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_55','[{"subject": "Report v0_4_55", "to": ["a@example.com"], "status": "sent"}]',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','d0f77123f276','n_v0_4_55','b_v0_4_55','schedule','queued',1796653360.2941263,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','6bf20c29016d','n_v0_4_55_p','b_v0_4_55','schedule','success',1796653360.2947435,NULL,1796653360.2953351,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','500c4ddb3d5f','n_v0_4_64','b_v0_4_64','manual','success',1796653360.5091755,1796653360.5096071,1796653360.5096071,'h_v0_4_64','{}','a_v0_4_64','.exuvia/artifacts/n_v0_4_64/a_v0_4_64.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.64
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_64','[{"subject": "Report v0_4_64", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_64", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','02c03185deb2','n_v0_4_64','b_v0_4_64','schedule','queued',1796653360.5104179,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','1f347c586852','n_v0_4_64_p','b_v0_4_64','schedule','success',1796653360.5107853,NULL,1796653360.5133832,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','9c4eab1a1a38','n_v0_4_65','b_v0_4_65','manual','success',1796653360.6785178,1796653360.6790521,1796653360.6790524,'h_v0_4_65','{}','a_v0_4_65','.exuvia/artifacts/n_v0_4_65/a_v0_4_65.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.65
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_65','[{"subject": "Report v0_4_65", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_65", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','3eae62026d7f','n_v0_4_65','b_v0_4_65','schedule','queued',1796653360.6802483,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','5cfb3e78d505','n_v0_4_65_p','b_v0_4_65','schedule','success',1796653360.6806691,NULL,1796653360.6812227,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','246edaf65036','n_v0_4_72','b_v0_4_72','manual','success',1796653360.8521199,1796653360.8533926,1796653360.8533928,'h_v0_4_72','{}','a_v0_4_72','.exuvia/artifacts/n_v0_4_72/a_v0_4_72.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.72
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_72','[{"subject": "Report v0_4_72", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_72", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','23f12a09f055','n_v0_4_72','b_v0_4_72','schedule','queued',1796653360.8541622,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','7607e58e430c','n_v0_4_72_p','b_v0_4_72','schedule','success',1796653360.8544915,NULL,1796653360.8548148,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','81125ffb0006','n_v0_4_107','b_v0_4_107','manual','success',1797434308.5421925,1797434308.5467308,1797434308.5467312,'h_v0_4_107','{}','a_v0_4_107','.exuvia/artifacts/n_v0_4_107/a_v0_4_107.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.107
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_107','[{"subject": "Report v0_4_107", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_107", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','d49b4feb3061','n_v0_4_107','b_v0_4_107','schedule','queued',1797434308.5565898,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','4a3438f58bd9','n_v0_4_107_p','b_v0_4_107','schedule','success',1797434308.5615242,NULL,1797434308.5662444,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','4e37584fd30d','n_v0_4_112','b_v0_4_112','manual','success',1797476882.1700559,1797476882.1763628,1797476882.1763635,'h_v0_4_112','{}','a_v0_4_112','.exuvia/artifacts/n_v0_4_112/a_v0_4_112.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.112
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_112','[{"subject": "Report v0_4_112", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_112", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','7024390599c1','n_v0_4_112','b_v0_4_112','schedule','queued',1797476882.1913855,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','f886e6f5a904','n_v0_4_112_p','b_v0_4_112','schedule','success',1797476882.1970525,NULL,1797476882.2025955,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','386e52ef0ecb','n_v0_4_115','b_v0_4_115','manual','success',1797522921.7575347,1797522921.7617662,1797522921.7617667,'h_v0_4_115','{}','a_v0_4_115','.exuvia/artifacts/n_v0_4_115/a_v0_4_115.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.115
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_115','[{"subject": "Report v0_4_115", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_115", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','abe4b6784e93','n_v0_4_115','b_v0_4_115','schedule','queued',1797522921.771291,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','3da86f0add10','n_v0_4_115_p','b_v0_4_115','schedule','success',1797522921.7759073,NULL,1797522921.7802417,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','02d37faeb370','n_v0_4_127','b_v0_4_127','manual','success',1797792956.4520202,1797792956.4580495,1797792956.4580503,'h_v0_4_127','{}','a_v0_4_127','.exuvia/artifacts/n_v0_4_127/a_v0_4_127.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.127
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_127','[{"subject": "Report v0_4_127", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_127", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','0b8e5e9e7ae8','n_v0_4_127','b_v0_4_127','schedule','queued',1797792956.4707289,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','f4eb9473a7fc','n_v0_4_127_p','b_v0_4_127','schedule','success',1797792956.4769907,NULL,1797792956.4827807,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','f4eb06d48735','n_v0_4_156','b_v0_4_156','manual','success',1798056960.001339,1798056960.0073829,1798056960.0073834,'h_v0_4_156','{}','a_v0_4_156','.exuvia/artifacts/n_v0_4_156/a_v0_4_156.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.156
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_156','[{"subject": "Report v0_4_156", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_156", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','6052e928aa93','n_v0_4_156','b_v0_4_156','schedule','queued',1798056960.0182693,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','2f30b2e9d0eb','n_v0_4_156_p','b_v0_4_156','schedule','success',1798056960.0241346,NULL,1798056960.0302839,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','cb334591c99f','n_v0_4_167','b_v0_4_167','manual','success',1798120757.6898594,1798120757.6903799,1798120757.6903801,'h_v0_4_167','{}','a_v0_4_167','.exuvia/artifacts/n_v0_4_167/a_v0_4_167.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.167
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_167','[{"subject": "Report v0_4_167", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_167", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','8d07067268f0','n_v0_4_167','b_v0_4_167','schedule','queued',1798120757.6912303,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','d5bc1467bd16','n_v0_4_167_p','b_v0_4_167','schedule','success',1798120757.691478,NULL,1798120757.6917071,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','a289e38793fc','n_v0_4_200','b_v0_4_200','manual','success',1798384474.1259742,1798384474.1317966,1798384474.1317973,'h_v0_4_200','{}','a_v0_4_200','.exuvia/artifacts/n_v0_4_200/a_v0_4_200.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.200
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_200','[{"subject": "Report v0_4_200", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_200", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','3ff6c7dc22cd','n_v0_4_200','b_v0_4_200','schedule','queued',1798384474.1418512,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','9324465d0f6f','n_v0_4_200_p','b_v0_4_200','schedule','success',1798384474.1468396,NULL,1798384474.1519182,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','aafd2746d803','n_v0_4_203','b_v0_4_203','manual','success',1798431496.6073144,1798431496.6075583,1798431496.6075583,'h_v0_4_203','{}','a_v0_4_203','.exuvia/artifacts/n_v0_4_203/a_v0_4_203.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.203
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_203','[{"subject": "Report v0_4_203", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_203", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','f374f6d54534','n_v0_4_203','b_v0_4_203','schedule','queued',1798431496.6080914,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','94686a2da53e','n_v0_4_203_p','b_v0_4_203','schedule','success',1798431496.6082978,NULL,1798431496.6084344,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','d337868e8bbf','n_v0_4_210','b_v0_4_210','manual','success',1798558978.1046207,1798558978.1051629,1798558978.1051631,'h_v0_4_210','{}','a_v0_4_210','.exuvia/artifacts/n_v0_4_210/a_v0_4_210.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.210
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_210','[{"subject": "Report v0_4_210", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_210", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','5244fe7fbdde','n_v0_4_210','b_v0_4_210','schedule','queued',1798558978.1063774,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','f9d22ac81827','n_v0_4_210_p','b_v0_4_210','schedule','success',1798558978.1067793,NULL,1798558978.1071794,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','1d01dec29c0d','n_v0_4_217','b_v0_4_217','manual','success',1798587512.2277861,1798587512.2280862,1798587512.2280862,'h_v0_4_217','{}','a_v0_4_217','.exuvia/artifacts/n_v0_4_217/a_v0_4_217.parquet','table',3,'[{"name": "x", "type": "int64"}]','made by v0.4.217
',NULL,'{"day": "1"}','day=1','ada','u-ada',NULL,NULL,'["x"]','l_v0_4_217','[{"subject": "Report v0_4_217", "to": ["a@example.com"], "status": "sent"}]','{"id": "r0", "node": "up_v0_4_217", "trigger": "manual"}',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','bf62961e8aaa','n_v0_4_217','b_v0_4_217','schedule','queued',1798587512.2286227,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,'',NULL,'{}','',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
INSERT INTO "runs" VALUES('','7658d41e6c24','n_v0_4_217_p','b_v0_4_217','schedule','success',1798587512.2288778,NULL,1798587512.2293448,NULL,NULL,NULL,NULL,'table',2,NULL,'',NULL,'{}','',NULL,NULL,1,'year',NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL,NULL);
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
INSERT INTO "schedule_state" VALUES('','n_v0_4_203','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_210','0 * * * *',1700000000.0);
INSERT INTO "schedule_state" VALUES('','n_v0_4_217','0 * * * *',1700000000.0);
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
INSERT INTO "schedules" VALUES('','n_v0_4_203',1);
INSERT INTO "schedules" VALUES('','n_v0_4_210',1);
INSERT INTO "schedules" VALUES('','n_v0_4_217',1);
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
    expired_at double precision, details text, added_by text, added_by_user text, erased_at double precision, erased_by text,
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
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_112/a_v0_4_112.parquet',NULL,1797476882.220268,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_115/a_v0_4_115.parquet',NULL,1797522921.7935548,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_127/a_v0_4_127.parquet',NULL,1797792956.5012076,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_156/a_v0_4_156.parquet',NULL,1798056960.0480073,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_167/a_v0_4_167.parquet',NULL,1798120757.6926189,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_200/a_v0_4_200.parquet',NULL,1798384474.1672037,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_203/a_v0_4_203.parquet',NULL,1798431496.6091666,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_210/a_v0_4_210.parquet',NULL,1798558978.108752,NULL);
INSERT INTO "stored_artifacts" VALUES('','.exuvia/artifacts/n_v0_4_217/a_v0_4_217.parquet',NULL,1798587512.2302558,NULL);
CREATE TABLE table_changes (
    project text not null default '',
    node text not null,
    revision integer not null,
    row_key text not null,
    before text,                  -- json, the row as it was; null: it wasn't there
    after text,                   -- json, the row as saved; null: deleted
    primary key (project, node, revision, row_key)
);
CREATE TABLE table_rows (
    project text not null default '',
    node text not null,
    row_key text not null,        -- json {key column: value} (tablespec.row_key)
    data text not null,           -- json {column: value}: only the columns somebody set
    revision integer not null,    -- the save that last changed it (table_saves)
    updated_at double precision not null,
    updated_by text,              -- the signed-in person who saved it, by name, and their user id
    updated_by_user text,
    primary key (project, node, row_key)
);
CREATE TABLE table_saves (
    project text not null default '',
    node text not null,
    revision integer not null,
    request_id text not null,     -- the browser's name for it: sent twice, it is saved once
    request_hash text not null,   -- of what was asked, so another request can't pass for it
    saved_at double precision not null,
    saved_by text,
    saved_by_user text,
    reverts integer,              -- the revision it undoes
    primary key (project, node, revision)
);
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
CREATE UNIQUE INDEX table_saves_request on table_saves(project, node, request_id);
CREATE INDEX table_changes_row on table_changes(project, node, row_key, revision);
COMMIT;
