# Execution model

- **Content-addressed outputs.** Each run writes its result to
  `.exuvia/artifacts/<node>/<sha>.parquet` (or `.json`, or `.zip` for
  several outputs: one member per output, written so the same outputs make
  the same bytes), keyed by the
  node's parameter set (see "Run parameters and replays"). Paths are stored
  relative to the project, so a project directory can be moved or restored
  elsewhere with its outputs intact.
- **Outputs in object storage (optional).** Set `EXUVIA_ARTIFACT_STORE` to an
  S3 URL and the bucket becomes the durable copy of every output (AWS S3,
  Cloudflare R2, MinIO, anything S3-compatible). Each output is uploaded when
  its run finishes; SQL queries and previews stream Parquet directly from S3
  into DuckDB's in-memory file cache (and small JSON/manifests into a bounded
  in-memory cache), and hub exports leave uploaded outputs out. Outputs
  recorded before the store was set (or whose upload failed) are uploaded in
  the background when the project loads, and stay in exports until they are.
  Deleting a project deletes its objects. Uploaded local scratch copies under
  `.exuvia/artifacts/` are swept automatically every 10 minutes once they have
  been idle for 15 minutes; outputs not yet uploaded are never dropped, and
  without a bucket nothing is ever swept because the local folder is the only
  copy.
- **Freshness is derived, not flagged.** A node is *fresh* when its code
  (descriptions aside) matches its last successful run's and each upstream's
  current artifact is the one that run consumed. Otherwise it is *stale*, and the reason says why.
- **Run = target + stale ancestors**, in dependency order, in parallel where
  the graph allows (`EXUVIA_MAX_PARALLEL`, default 4).
- **A failed refresh doesn't block what reads it.** When an ancestor's latest
  run failed but its last good output is still current (same code, same
  inputs), runs below it read that output instead of retrying it. A monthly
  source whose API is down doesn't stop the node that runs every 5 minutes on
  top of it; the source retries on its own schedule or when you run it. An
  ancestor whose code or inputs changed since its last good output still runs
  first.
- **A failure stands until the node runs again.** A node is *failed* while
  its latest attempt (a run that succeeded or failed) failed; runs that were
  cached or skipped don't clear it. Refreshing everything stale
  (`POST /api/run-stale`, `exuvia run`) retries failed nodes.
- **Run stale or Run all.** **Run stale** in the top bar, beside download, runs what is
  stale, new or failed. Its chevron opens a menu with **Run all**, which
  re-runs every node, fresh ones too (`POST /api/run` with
  `{"force": true}`, `exuvia run --force`). When every node is fresh, Run
  stale is greyed out and the chevron still reaches Run all.
- **Subprocess isolation.** Every node runs in its own Python process: crash
  isolation, clean per-run logs (stdout and stderr in the order printed,
  streamed live to the UI and readable with `read_run` while the run goes
  on), killable timeouts (`EXUVIA_RUN_TIMEOUT`, default 1800 s; per node,
  `timeout=<seconds>`, SQL `-- timeout: 300`). A run that times out fails
  with `timed out after ...`; a runner killed from outside says so (a
  SIGKILL exuvia did not send is usually the out-of-memory killer). A timeout
  or a stop also ends the processes the node started. A run ends with its
  node: a process the node leaves running may go on for as long as the run
  could have taken, but what it prints is no longer kept, so wait for it in
  the node. A run's
  log is capped (`EXUVIA_MAX_LOG_KB`, default 1024, per attempt): past the
  cap, a marker line says so, the middle is dropped, and the end, where a
  traceback lands, is kept.
- **Memory and CPU limits.** A run can be held to an amount of memory and of CPU
  time: for every run with `EXUVIA_RUN_MEMORY_MB` and `EXUVIA_RUN_CPU_SECONDS`
  (neither is set by default), for one node with `memory_mb=2048` and
  `cpu_seconds=600` (SQL `-- memory_mb: 2048`, `-- cpu_seconds: 600`), which
  replace the server's. Both count the node's process and everything it starts.
  CPU time adds up over cores: four busy cores use 600 seconds in two and a half
  minutes. A run past a limit is stopped and fails with `used more than its
  memory limit of 2,048 MB` or `used more than its limit of 600s of CPU time`;
  `retries` applies as to any failure.
  - DuckDB spills joins and sorts to disk at 70% of the run's memory limit, so
    most SQL nodes get slower near it rather than stopped.
  - On the local executor nodes share the machine or container with the hub. Set
    `EXUVIA_RUN_MEMORY_MB` so that as many runs as go at once
    (`EXUVIA_MAX_PARALLEL`) fit beside it: 1500 for 4 runs in an 8 GB container.
    The run is measured several times a second, so one that allocates very fast
    can pass its limit for a moment; leave some room.
  - With no limit set, Linux is still told to stop a node before the hub when
    memory runs out. Where the whole container is stopped instead (Kubernetes
    with cgroup v2), only a limit, or an executor of its own, protects the hub.
  - On a remote executor or a desktop runner the limits of a node apply there,
    and the settings are those of that machine. Project actions have the
    server's limits. A SQL source with a `connection` has only its `timeout`:
    the hub reads it in batches.
- **Stopping a run.** A queued or running run can be stopped from the
  workbench (Stop), the MCP `cancel_run` tool, `exuvia cancel <run id> --url
  <project>` or `POST /api/runs/{id}/cancel`: a running attempt is killed, a
  queued one (waiting behind another run of the node, or for its upstream
  nodes) ends at once. It ends failed with the error `cancelled`, is not
  retried, sends no failure webhook, and the runs downstream of it in its
  batch are skipped. Queued runs run the node's code as it is when they
  start, not as it was when they were queued.
- **Nodes don't get exuvia's own settings.** A node's process starts from the
  server's environment minus every `EXUVIA_*` and `PORTKEY_*` variable and
  package index credentials (`UV_INDEX_<NAME>_USERNAME` / `_PASSWORD`), with
  their `_FILE` forms. So node code, which the agent may have written, is
  not handed the API or executor token, the database URL or the failure webhook.
  Nor do the keys exuvia spends itself: the agent's model keys
  (`ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`, `OPENROUTER_API_KEY`,
  `OPEN_ROUTER_KEY`, `OPENAI_API_KEY`) and, when outputs or the hub's backups go
  to a bucket (`EXUVIA_ARTIFACT_STORE`, `EXUVIA_BACKUP_S3`), every variable that leads to its credentials:
  the `AWS_*` keys, the profile and its files, web identity and the
  container endpoint, each with its `_FILE` form (the full list is in
  [Storage](storage.md), "Kept from node code").
  Without a bucket those `AWS_*` settings are not exuvia's, and they stay.
  Everything else still reaches every node (`PATH`, proxies, a project's
  `.env`), and the project's own variables are set on top (see
  [Environment variables and secrets](environment.md)):
  a node that calls a model or the bucket itself gets its key there, as a
  secret of the project, its group or the hub. The installer keeps the
  index credentials, because uv needs them. The one exception is the model
  endpoint a host gives every node, `EXUVIA_NODE_LLM_BASE_URL` and
  `EXUVIA_NODE_LLM_MODEL`, which hold no key and reach nodes as they are
  (see "A model from a node" under [The agent](agent.md)).
- **That guards against accidents; it is not a sandbox.** With the local
  executor a node runs as the same operating-system user as the server, so
  code that goes looking can read what that user can: the server's own
  environment (on Linux, through `/proc`), exuvia's database and, on a hub,
  what the hub keeps for every project, secrets included. Anyone who can
  edit a project can write a node. So on a hub with the local executor,
  everyone who can edit a project is trusted with the hub's machine: let in
  only people you would give a shell there. For anyone else, run nodes on a
  [remote executor](architecture.md): a node there
  can read what that container holds (the executor's token, and the code
  and inputs of the projects it runs) and nothing on the control plane. To
  keep projects apart from each other too, give them
  [workers of their own](isolation.md).
- **Ad-hoc SQL reads outputs only.** `query_data` and `POST /api/query` run
  DuckDB in the server's process, on a connection locked like a view's (see
  "Rendering a view"). It can read every node's outputs, but no other file
  (the server's environment through `/proc/self/environ`, the project's
  files, exuvia's database), no network and no extensions. Code that needs
  another file reads it in a node. (An editor's agent can look into a data
  file of the project with `read_data_file`, on a connection that can open
  that one file.)
- **Per-node schedules + cascade.** A scheduled node is forced to re-run on its
  cron. If it produces *different* output, downstream nodes with
  `cascade=True` refresh automatically; identical output stops the cascade.
  Schedules can be paused from the UI without editing code.
- **Schedule**, on the **Settings** page (the gear in the top bar), lists the scheduled
  nodes and when each runs next; **Open schedule** (`#schedule`) shows when
  the graph runs by itself: every scheduled node, soonest first, with its cron,
  its next run (its next few in a tooltip) on the project's clock, its last
  scheduled run, the nodes a new output from it re-runs, and Pause/Resume;
  the next dozen fires across the project; and the live nodes with the views
  that refresh them. `GET /api/schedule` is the same as JSON (times in Unix
  seconds).
- **Storage**, on the same page (**Open storage**, `#storage`), shows what
  the project keeps on disk, by node, with Parquet compression and compaction: see
  [Storage](storage.md).
- **A scheduled run is for its cron slot.** A `date` run parameter whose
  default is `today` gets the date of the slot the run was due at, in the
  project `timezone`, not the date it happened to start. A run delayed past
  midnight, or a catch-up run on Monday for Friday's missed 16:30, computes
  the day it was due for.
- **Overlapping fires.** A fire that comes while the node is still running
  waits and runs once that run ends (`overlap="queue"`, the default; at most
  one waits), or is dropped with `overlap="skip"` (SQL: `-- overlap: skip`).
- **Retries.** `retries=N` (0 to 10; SQL: `-- retries: N`) tries a failed run
  again up to N more times, `retry_delay` seconds after the failure (default
  30, SQL `-- retry_delay: 60`), twice as long before each further retry. The
  attempts share one run and one log, the run waits as `queued` between them,
  and a failure is reported (webhook, downstream skipped) only once the last
  attempt fails. Cancelling the run ends its wait and stops the retries.
- **Run history** lives in a database: status, trigger (manual / schedule /
  cascade / backfill / live / agent / mcp / cli / push / action), timings, logs, schema. Schedule state (last fire
  per node) is persisted too, so restarts neither drop nor double-fire
  schedules. By default that is `.exuvia/exuvia.db` (SQLite) inside the
  project; see "Records: SQLite, Postgres, or your own adapter".
- **Every version of the code is kept.** Each time a node file, a `lib/` helper,
  a view file, a document (`README.md`, `docs/`), `exuvia.json`, `AGENTS.md`, `pyproject.toml` or `package.json` changes, by any
  route (UI, API, agent, an editor, a template), the new text is saved as a
  revision with who saved it (`agent`, `ui` for the workbench, `api` or the
  caller's `X-Exuvia-Origin`, `file`,
  `template`, `import`, `restore`, `load`, `fork`). A deletion is a revision too.
  Revisions are keyed by the same hash each run records, so every output can
  show the exact code that produced it, and any version can be restored (a
  restore is itself a revision). The agent has `list_revisions`,
  `read_revision`, `restore_node`, `restore_view_file` and `restore_doc`. A
  [tag](#tags-a-name-for-one-version-of-the-whole-project) names the whole
  project's code at one save.

**Browsing and restoring code.** The workbench shows the same history in
three places:

- a node's **History** tab in the inspector, next to Code, Data and Runs;
- a view's **History** tab (also reached from **History** in its Code tab);
- the side panel's **History** tab: the project's latest saves, and a
  **Deleted** list of deleted nodes, view files and other files by the last
  version saved before the deletion. Picking one opens the project's whole
  history in place of the graph (`#history`), on that file and version.

Each lists the revisions newest first with when, who (the signed-in
`author`, `—` without sign-in), how it was saved (`origin`) and, where
several files are listed, the path; a file picker narrows the list to one
file. Picking a version shows its text as a diff against the version before
it (**vs previous**: what that save changed) or against the file now (**vs
current**: what restoring it would change). **Restore** (with a
confirmation) makes a node's, a view file's or a document's version current
again through `POST /api/nodes/{name}/restore`, `POST /api/views/{name}/restore`
or `POST /api/docs-restore/{path}`, which also brings back a deleted node,
file, view or document. Other files (`lib/`, `exuvia.json`, `AGENTS.md`,
`pyproject.toml`, `package.json`) can be read and compared there but not
restored from the workbench.

## Tags: a name for one version of the whole project

Revisions are kept per file, so "the code as it was when we showed the Q3
numbers" is many versions of many files. A **tag** names all of them at once,
as a git tag names a commit: every node, view, `lib/` helper and config file
as it was at one save. Tag before a big change, or for the version behind
numbers someone was shown, then find it and compare it by name later.

- **Making one.** **New tag** in the side panel's **History** tab, under
  **Tags**, tags the code as it is now. A name is letters, digits, `.`, `_`
  and `-` (up to 64): `v1`, `v1.2.0`, `q3-review`. A message is optional. The
  agent has `create_tag`, and `POST /api/code/tags` takes
  `{"name", "message", "revision"}`, where `revision` (an id from
  `GET /api/code/revisions`) tags an earlier save instead of now.
- **A name never moves.** Tagging a taken name fails; delete the tag and make
  it again to point the name elsewhere. Deleting a tag removes only the name:
  the code it named stays in the history.
- **Comparing.** Picking a tag opens it next to the graph: the files that
  differ from the code now (`changed`, `deleted` since, or `new` since), or all
  of them, and each one's diff from the tag to now. **Restore this version**
  makes a node's or a view file's version at the tag current again (a restore,
  recorded like any other). The agent has `list_tags` and `read_tag` (the
  same comparison, or one file's text at the tag with `path`).
- **In git.** `exuvia mirror` makes each tag an annotated git tag of the same
  name on the commit of that save, and pushes it with the branch (see below).
- Tags are code only. A tag does not keep outputs: a run records the code it
  ran (`code_hash`), so the runs behind a tag's version of a node are the ones
  with that file's hash.

## The history in git: `exuvia mirror`, for code backups

`exuvia mirror` copies that history into a git repository, one commit per
save, so it can be cloned, diffed and blamed with ordinary tools, kept on
GitHub, or backed up off the server: a git backup of the project's code. It runs on your machine with your own `git`, and pushes with
whatever git already uses there (SSH keys, a credential helper, `gh auth`):
exuvia never holds a git credential, and nothing runs on the server.

```bash
# a hub project (or an `exuvia serve` address), pushed to a remote
exuvia mirror ./sales-code --url https://exuvia.example.com/p/sales --remote git@github.com:me/sales-code.git
# the same through the GitHub CLI, which creates the repository (private) the first time
exuvia mirror ./sales-code --url https://exuvia.example.com/p/sales --github me/sales-code
# a project folder on this machine (default: the current one); no push
exuvia mirror ../sales-code --project .
```

- `--url` sends `EXUVIA_API_TOKEN` (or `EXUVIA_API_TOKEN_FILE`), as `exuvia
  push` does: your own agent token from the workbench's account menu, or the
  server's. `--project DIR` reads the folder's records directly (`EXUVIA_DB`
  included) without starting a server. It mirrors what exuvia has recorded:
  a file edited while no server was running is recorded when one next opens
  the project.
- `--url` is the project's address, and under it `exuvia mirror` only reads,
  from three routes: `GET <url>/api/code/revisions?after=<id>&limit=1000`
  (every revision, oldest first, a page at a time), `GET
  <url>/api/code/blobs/<hash>` (a saved version's text) and `GET
  <url>/api/code/tags`, with `Authorization: Bearer <token>` and
  `X-Exuvia-Origin: mirror`. A proxy in front of a hub need pass on only
  those. A 404 names the address asked (`GET
  https://exuvia.example.com/sales/api/code/revisions answered 404`), so a
  `--url` without its `/p/` or a path the proxy drops shows; without the
  tags route, a run mirrors no tags and says so.
- `--json` prints one line of JSON on stdout instead of the sentence, for a
  script that mirrors many projects:
  `{"commits": 2, "tip": "<commit>", "revision": "<revision id>", "prefix":
  "sales", "pushed": true, "remote": "origin", "tags": 1, "tags_pushed": 1}`.
  `commits` is how many it added, `tip` the branch's commit now (null when
  it has none), `revision` the newest code revision the branch holds (under
  `prefix`), added by this run or an earlier one: the project's last
  `Exuvia-Revision:`. `prefix` is the `--prefix` folder (or null),
  `pushed` whether it pushed the branch (false when the remote had it
  already), `remote` where (the address `--github` found), and `tags` and
  `tags_pushed` the git tags it made and pushed. A project with no code
  revisions yet gives `commits` 0 and `revision` null. An error prints
  `{"error": "<why>"}` and exits 1; what a run says on the way (a tag left
  out) goes to stderr.
- The destination is made (`git init`) when it is missing or an empty
  folder, with the branch checked out, so the files are there to read. In a
  repository that already exists, the branch's files are updated only if it
  is the one checked out (and never over a change made there).
- History goes on one branch, `exuvia` (`--branch` for another). Each commit's
  author is the signed-in person who saved it, or how it was saved (`agent`,
  `ui`, `api`, `file`, `template`, ...), at an `@exuvia.invalid` address; its
  date is the save's. Files saved together (a template, a view's files) are
  one commit. Each message ends in `Exuvia-Origin:` and `Exuvia-Revision:
  <id>` trailers.
- Run it again and it carries on from the last revision the branch holds:
  the repository is the cursor, so there is no state file, and a fresh
  folder with `--remote` picks up from the remote's branch. The committer is
  always `exuvia` and every date comes from the revisions, so mirroring the
  same history again makes the same commit hashes.
- Each [tag](#tags-a-name-for-one-version-of-the-whole-project) becomes an
  annotated git tag of the same name on the commit of the save it was made
  at, tagged by whoever made it, on its date, with an `Exuvia-Revision:`
  trailer, and is pushed along with the branch. Mirroring again makes the
  same tag objects. A git tag of that name already on another commit (a tag
  deleted and made again in exuvia) is left as it is, here and on the
  remote, with a line saying so: delete it in git to have it made again.
- It is one way: it never force-pushes, and it stops when the branch holds a
  commit it did not make. Edit the code in exuvia, not in the mirror.

To keep a GitHub mirror current without a machine of your own, run it on a
schedule in the mirror repository itself. The workflow file is a commit the
mirror did not make, so keep it off the `exuvia` branch: leave it on the
repository's default branch (`main`). The job checks out `main`, and
`mirror .` fetches `exuvia` from `origin`, adds the new commits to it and
pushes it; the files of `main` aren't touched.

```yaml
# .github/workflows/mirror.yml on the main branch of me/sales-code
on:
  schedule: [{cron: "17 * * * *"}]
  workflow_dispatch:
permissions:
  contents: write
jobs:
  mirror:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v6
      - run: uvx exuvia mirror . --url https://exuvia.example.com/p/sales --remote origin
        env:
          EXUVIA_API_TOKEN: ${{ secrets.EXUVIA_API_TOKEN }}
```

### Or the hub backs itself up: Admin → Backup to git

A hub can run that mirror itself, for every project, with no machine or
workflow of your own. A hub admin gives it a repository and a branch on
the admin page, and from then on:

- **A while after code changes** (a save, a code tag made or removed) the
  hub backs it up: `EXUVIA_BACKUP_DELAY` seconds (default 300) after the
  first save not backed up yet, so a burst of edits is one run. A failed
  run is tried again after 5, 10, 20, 40, then every 60 minutes, and three
  failures in a row show on the panel. "Back up now" runs it at once.
- **Each project in a folder of its own** on the one branch (`--prefix`),
  named from its name when it is first backed up (`-2` on a clash) and kept
  after a rename. A deleted project's folder is never given to another.
  A project can be left out.
- **Deleting a project backs it up one last time first**; when that fails
  the project is kept, and the error says why. Leave it out of the backup
  to delete it anyway.
- **The credential** is a token saved on the panel (a GitHub fine-grained
  token with Contents: read and write on that one repository, a GitLab
  project token, ...), sealed with the hub's secrets key; or
  `EXUVIA_BACKUP_TOKEN` (`_FILE`); or none, for git's own (SSH keys, a
  credential helper) on the hub's machine. It reaches git as a header in
  the git process's environment, never on disk, and a node's run never
  sees it.
- **A host can decide where backups go**: `EXUVIA_BACKUP_REMOTE` fixes the
  repository (the panel can't change it). A host that keeps credentials out
  of the hub points it at a proxy of its own that adds them
  (`http://git.internal/repo.git`), and `EXUVIA_BACKUP_MANAGE_URL` links
  the panel to the host's own page for it. `GET /api/hub/state` gives
  `backup_due_at` and `backing_up`, for a host that stops idle hubs to wake
  this one for a backup and keep it up while one runs.

What is backed up is the saved code (for the run history, people and outputs
too, see [Backups in a bucket](deploying.md#backups-in-a-bucket)): a file changed on disk while its
project was closed is saved, and backed up, when the project next opens.
The settings and each project's last backup live beside the hub's groups
(`.exuvia/hub.db` or `EXUVIA_DB`) and don't travel in hub exports. The local
repository is only a cache (`EXUVIA_BACKUP_WORK`, default `.exuvia/backup`):
delete it any time. The same panel downloads every project's history as one
`git bundle` (`git clone -b exuvia exuvia-code.bundle`), with or without a
repository set up.

| Route | What |
| --- | --- |
| `GET /api/admin/backup` | Settings (never the token), run state, each project's folder and last backup |
| `PUT /api/admin/backup` | `{remote, branch, username, token, enabled}`, each optional |
| `DELETE /api/admin/backup` | Forget the repository and the token |
| `POST /api/admin/backup/run` | Back up now (`{"wait": true}` answers how it went) |
| `PATCH /api/admin/backup/projects/<id>` | `{included, folder}`; the folder only before its first backup |
| `GET /api/admin/backup/bundle` | Every project's history as a `git bundle` |

Admins only; changing the settings also needs a signed-in admin, not an
agent's token.

### Or each person mirrors their own: Mirror my code

The backup above is the admin's, of the whole hub. Each person on a hub can
also pick where *their* projects' code goes: account menu → Mirror my code.
A mirror is one repository, one branch and the person's own token, and it
runs the same way as the backup (each project in a folder of its own, a
while after a save, the same retries, one last push before a project is
deleted).

- **Which projects**: any the person can edit (owner or editor; for an
  admin too, only those they own or were given, not the whole hub). The ones they own are in it from the start (on
  a hub without sharing, all of them); one they can only edit is theirs to
  add. Edit access is checked at every run: a project they can no longer
  edit is skipped, and its folder stays.
- **The credential is theirs**: an `https://` repository and a token that
  can push to it, sealed with the hub's secrets key. Never the hub
  machine's own: SSH URLs are refused, and git runs with no system or
  global configuration and no credential helper, so one person's mirror
  can't push with the operator's keys. (On the local executor a node runs
  as the hub's OS user, so treat the hub as holding these tokens.)
- **Deleting a project** pushes it to every mirror that has it first. When
  the deleting person's own mirror fails, the project is kept; someone
  else's failure shows only on their mirror.
- **A host that keeps credentials out of the hub** sets
  `EXUVIA_MIRROR_REMOTE` to a proxy of its own
  (`http://git.internal/repo.git`) on a hub of one person's projects: every
  mirror goes there, on the branch `exuvia`, and the person chooses the
  repository on the host's page (`EXUVIA_MIRROR_MANAGE_URL`, shown as a
  link; the host's page can link back to the hub with `/#mirror`, which
  opens Mirror my code). `GET /api/hub/state` gives `mirror_due_at` and
  `mirroring`, as for the backup.
- `EXUVIA_MIRRORS=off` turns people's mirrors off. On a hub nobody signs in
  to there is one mirror, the operator's (the API has it; the page is the
  admin's backup). Admin → Backup to git lists everyone's mirror.

| Route | What |
| --- | --- |
| `GET /api/mirror` | Your mirror: settings (never the token), run state, each project you can edit |
| `PUT /api/mirror` | `{remote, branch, username, token, enabled}`, each optional |
| `DELETE /api/mirror` | Forget the repository and the token |
| `POST /api/mirror/run` | Push now (`{"wait": true}` answers how it went) |
| `PATCH /api/mirror/projects/<id>` | `{included, folder}`; only projects you can edit go in |
| `GET /api/mirror/bundle` | The history of every project you can edit as one `git bundle`, set up or not |
| `GET /api/admin/mirrors` | Everyone's mirror, for an admin |

An agent's token can read a mirror and push it now, but not change it.

## Several projects in one git repository: `exuvia mirror --prefix`

`--prefix DIR` puts a project's files under `DIR/` and leaves the rest of
the branch alone, so one branch can hold several projects side by side
(`sales/nodes/...`, `marketing/nodes/...`), next to files of your own such
as a README or the workflow:

```bash
exuvia mirror ./code --url https://exuvia.example.com/p/sales --prefix sales --branch main --remote origin
exuvia mirror ./code --url https://exuvia.example.com/p/marketing --prefix marketing --branch main --remote origin
```

- Each commit also carries an `Exuvia-Prefix: DIR` trailer. A project
  carries on from the last commit with its own prefix, whatever was
  committed to the branch since (another project's saves, a README).
- Only a commit that changed `DIR/` and wasn't the mirror's stops it, and
  only for that project. Another project's folder, or a `DIR/` already
  holding another project, is refused as without a prefix.
- Its tags are named `DIR/<tag>` (`sales/v1`, `marketing/v1`), so the same
  tag name in two projects doesn't clash.
- A branch holding prefixed projects is refused without `--prefix`, rather
  than read as one project's mirror.

The scheduled workflow for several projects loops over them, on the branch
it lives on:

```yaml
# .github/workflows/mirror.yml on the main branch of me/exuvia-code
on:
  schedule: [{cron: "17 * * * *"}]
  workflow_dispatch:
permissions:
  contents: write
concurrency: mirror
jobs:
  mirror:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v4
      - uses: astral-sh/setup-uv@v6
      - run: |
          for p in sales marketing; do
            uvx exuvia mirror . --url "https://exuvia.example.com/p/$p" --prefix "$p" --branch main --remote origin
          done
        env:
          EXUVIA_API_TOKEN: ${{ secrets.EXUVIA_API_TOKEN }}
```

With `main` checked out, its files move along with each project's commits.
One branch per project (`--branch sales`) still works too, without a prefix.
