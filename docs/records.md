# Records: SQLite, Postgres, or your own adapter

Run history, schedules, agent sessions, code revisions, environment variables,
node state, timeline posts, source file metadata, and editable-table rows and
history are small rows; node outputs are files ([Storage](storage.md)). On a
hub, hub-wide tables (users, sharing, groups, editable-table grants, data API
keys and the audit log) live in `.exuvia/hub.db` or the shared `EXUVIA_DB`.
The rows go wherever `EXUVIA_DB` points:

| `EXUVIA_DB` | |
|---|---|
| unset | SQLite at `.exuvia/exuvia.db` in each project. Nothing to set up; a hub export carries it. |
| `sqlite:///<path>` | one SQLite file for every project the process serves |
| `postgresql://…` | Postgres (`pip install 'exuvia[postgres]'`) |

In a shared database every row carries its project's scope,
`EXUVIA_DB_SCOPE` + the project id, so several hubs (one per user, say) can
share one database by each setting their own `EXUVIA_DB_SCOPE`. A hub export
then leaves the records out, since they already live in the database, and
deleting a project deletes its rows. A project's identity there is its
directory name, so moving a standalone project to a differently named folder
starts a fresh history. One process at a time serves a given project.

The SQL is one dialect SQLite and Postgres both accept (`?` placeholders,
`on conflict` upserts, window functions). Another backend, such as an HTTP
SQL service like Cloudflare D1, is a class implementing `exuvia.db.Database`:
`query`, `transaction`, `columns`, `backup_to`, `close` (plus `dialect` and `file`).

**Upgrades.** A database written by an older exuvia is upgraded in place
when it opens, by ordered migration steps that each run once. The
`exuvia_schema` table records how many steps each part (`store`,
`agent_mcp`) has run, so a half-upgraded database is easy to diagnose: a
failed upgrade leaves it at the version before. Processes starting together
on a shared Postgres database wait for the first under an advisory lock and
then find the work done, and once a database is at the latest version
opening it runs no DDL. A step only adds or backfills, never drops or
renames what an older version reads. So during a rolling deploy the release
before keeps working against the upgraded database: it notes the newer
version and uses the database as it is.
