# Hub: many projects from one process

`exuvia hub <dir>` serves every project under one directory, each with the
full API under its own prefix and the web UI at `/p/<project>/`. `/` is the
hub's home page: it lists the projects (each with
[what it is about](#describing-and-tagging-a-project) under its name), creates one (from a template, when
the hub has any) and opens its workbench, renames one and deletes one. Every page of
the hub, the workbench included, has the hub's left nav: **Home**, then
**Projects** as a tree, each [group](#groups-shared-access-and-secrets) you
have a role on a folder that opens and shuts on its projects, then the
projects in no group. Its **+** is a menu (New project, New group), and a
folder's own **+** (on hover) starts a project in that group. Drag a
project onto a folder, or out to the end of the list, to move it, where
you could move it from its row on the home page. After them, shut until you
open it, **Everyone on this hub** has the projects that weren't shared with
you but that their owners opened to everyone signed in; the home page lists
them apart too. Last, at its foot, comes
**Admin** (for an admin, with the admin page's sections under it). It folds to a rail of Home's and Admin's icons; the browser keeps
whether it is folded, separately for the hub's pages and for the workbench,
which starts folded unless the window is wide. Its **Connect
agent** button gives the [MCP](mcp.md) setup
for the whole hub (one server for every project): a prompt that has your
coding agent add the server itself, the `claude mcp add` and `codex mcp add`
commands, and `mcpServers` JSON for other clients. With a person's agent
token, or on a hub without a token, they connect to the hub's own `/mcp`.
With the hub's shared token, each reads it from a file
(`~/.config/exuvia/<host>.token`, which the page shows how to create) through
`exuvia mcp --url`, never from its own config. It is the shape a
multi-tenant host needs: one process (or one container) per tenant, one
project per workflow. With `EXUVIA_API_TOKEN` set, the home page asks for the
token, or a browser opens `/?token=<token>` or `/p/<project>/?token=<token>`
once; either way it gets the cookie. With `EXUVIA_BROWSER_AUTH=open` as well,
it gets the cookie without asking. With `EXUVIA_AUTH=oidc` or
`EXUVIA_AUTH=headers`, sign-in identifies each person so the home page and
every workbench open without a token, and the account menu names the person
(with **Connect an agent…**, **MCP servers…**, **Data API keys…** and
**Mirror my code…**; see
[Schedules, auth and settings](deploying.md#schedules-auth-and-settings)).

```bash
exuvia hub ./projects --templates ./templates --scheduler external
```

| Route | |
|---|---|
| `GET /` | the hub's home page (the web UI): list, create, open and delete projects |
| `GET /admin` | the admin page (the web UI): overview, users, the [audit log](#audit-log), every project, storage, API keys, app addresses, databases, hub variables, secrets, isolation, integrations, MCP servers, backup to git, export and import, and server settings |
| `GET /api/admin/settings` | how the server is set up, for the admin page: each setting's value and the environment variable that sets it, read-only; secrets show only as set or not set (admins only) |
| `GET /api/admin/audit` | the [audit log](#audit-log), newest first (admins only): `?q=` words an entry has, `outcome=ok` or `denied`, `since` and `until` in Unix seconds, `limit` (100, at most 500), `before=` the answer's `next` for older ones |
| `GET /api/admin/audit/export` | every entry that matches the same `q`, `outcome`, `since` and `until`, as a file (`format=csv` or `jsonl`; admins only) |
| `GET /api/admin/apps` | every [app address](#apps-at-addresses-of-their-own) on the hub, for the admin page's **App addresses**: the project and view each opens, who made it and when, and `missing` when that view or project is gone (the address then shows nothing). Listed without `EXUVIA_APPS_DOMAIN` too, with `url` null (admins only) |
| `GET /api/admin/storage` | what the hub keeps on disk, for the admin page's **Storage**: each project's size by kind (node outputs, its own files, its records database, caches), the folders the hub shares between projects (packages, view modules, the hub's database), the hub's largest outputs, and the disk's free space. Measured from the disk, without loading a project (admins only) |
| `GET /p/{project}/` | that project's workbench (the web UI, talking to `/p/{project}/api`) |
| `GET /api/projects` | list projects (`{projects, templates, auth, sharing, groups, hub_env, tables, agent_mcp, integrations}`; `auth`: whether clients need the API token; `tables`: editable tables granted to the caller in projects they don't edit) |
| `GET /api/working` | projects an outside MCP agent is actively working in |
| `GET /api/tools` | the project tools, as each project's `/guide` lists them (for `exuvia mcp --url <hub>`) |
| `POST /mcp` | MCP over Streamable HTTP for every project (see "MCP"); `POST /p/{project}/mcp` for that one |
| `POST /api/projects` | create one (`{id, name, template}`; templates come from `--templates` / `EXUVIA_TEMPLATES_DIR`; without `id`, one is made from the name) |
| `POST /api/projects/{project}/fork` | a copy of its code as a new project the caller owns (`{id, name, access, group}`; see [Copying a project](#copying-a-project)); answers what the copy still needs (`needs`, `paused`, `no_data`) |
| `PUT /api/projects/{project}/template` | replace its code with a template's (`{template}`): node files and views not in the template are removed (each view folder is replaced whole), the name, run history and stored outputs are kept, and removed files stay restorable from their revisions |
| `PATCH /api/projects/{project}` | rename one (`{name}`; empty goes back to its id): its display name only, the id stays (see [Renaming a project](#renaming-a-project)); anyone who can edit it |
| `DELETE /api/projects/{project}` | remove one |
| `ANY /p/{project}/api/...` | that project's API (see [HTTP API](http-api.md)) |
| `POST /api/schedule/tick` | evaluate every project's schedules; returns what started and the next due time. A project that fails to load or tick is skipped and named under `errors` (id → reason); the others still tick |
| `GET /api/hub/state` | whether anything is running, and a counter that changes when state does |
| `POST /api/runners/claim`, `POST /api/runners/jobs/{id}/log`, `PUT /api/runners/jobs/{id}/output`, `PUT /api/runners/jobs/{id}/files/{name}`, `PUT /api/runners/jobs/{id}/saved/{name}`, `GET /api/runners/jobs/{id}/input-files/{file_id}`, `POST /api/runners/jobs/{id}/result` | what `exuvia runner` calls (also on `exuvia serve`): claim a run of a `runs_on` node in a project the token's person can edit, send its log (and a heartbeat; 410 once it was cancelled), stream upstream input files, upload mid-run `exuvia.save` partitions, its output (kept only if it hashes to its `artifact_id`), attached files (checked the same way) and how it ended (see "Runners") |
| `GET /api/runners` | your runners (every one, for an admin), online or not, and the runs waiting for one in projects you can open |
| `GET /api/hub/export`, `POST /api/hub/import` | the whole directory as one archive, for hosts with no persistent disk (without outputs already in `EXUVIA_ARTIFACT_STORE`, or records already in a shared `EXUVIA_DB`). With `EXUVIA_AUTH` set it carries the user list too, which an import puts in place of the hub's. `EXUVIA_BACKUP_S3` makes one on a schedule, in a bucket ([Backups in a bucket](deploying.md#backups-in-a-bucket)) |
| `GET /api/users`, `PATCH /api/users/{id}` | the user list, for admins (see "Users and admins"): everyone who has signed in with their identities / change one's `role` or `disabled` |
| `GET /api/people?q=` | enabled users whose name or email contains `q` (id, name, email), for choosing who to share with; for anyone signed in |
| `GET /api/me/mcp`, `PUT/DELETE /api/me/mcp/{name}`, `GET /api/mcp/presets`, `PUT/DELETE /api/mcp/presets/{name}` | account-wide outside MCP servers for the built-in agent and admin-offered presets (including the bundled Kalshi preset; see [Outside MCP servers](agent.md)) |
| `GET /p/{project}/api/access` | what the request may do in the project: `role` (`viewer`, `editor`, `owner`, `app_reader`, or null), owner, general access, `group`, `admin` (`on`/`off`), whether a share link let it in, `tables` (editable tables granted to the caller), `app_access`, pending access request and options asked for (`requested_options`), and what it `may` do of what viewers can be let do (`{run, chat}`) |
| `GET/PATCH /api/projects/{project}/sharing` | who the project is shared with, its general access, owner and what its `viewers` can do besides look (the owner also gets its links, access requests and `option_requests`) / change `general` (`private`, `view`, `edit`), turn `viewers` options on or off (`{"viewers": {"run": true, "chat": false}}`; one left out stays as it is) or hand it to a new `owner` (a user id) |
| `PUT /api/projects/{project}/sharing/people`, `DELETE .../people/{principal}` | share it with someone (`{user}` or `{email}`, and `role`: `viewer` or `editor`), or change their role / stop sharing with `user:<id>` or `email:<address>`; anyone can take themselves off |
| `POST /api/projects/{project}/sharing/links`, `DELETE .../links/{id}` | a read-only share link (`{name, expires_in_days}`; the answer carries `url`, `/s/<token>`, once) / revoke one |
| `POST /api/projects/{project}/sharing/requests`, `POST .../requests/{user}/approve`, `DELETE .../requests/{user}` | ask the owner for access (`{role, message}`) / grant what was asked (or `{role}`) / dismiss it, or withdraw your own. A viewer asks for one of the `viewers` options with `{option: "run"}` or `{option: "chat"}`: turning the option on answers everyone who asked for it, and `DELETE .../requests/{user}?option=run` dismisses or withdraws one |
| `GET /s/{token}` | open a share link: the browser keeps it in a cookie for that project's pages and API, and lands on its workbench (with `?app=<view>`, on that view as an app) |

With `--scheduler external` nothing fires on its own: the host calls
`/api/schedule/tick` when it wants schedules evaluated and can sleep until the
`next` time it returns.

A project is loaded when it is first opened. With the internal scheduler the
hub also loads, in the background as it starts, every project whose nodes
have a schedule, and looks every minute for one whose files gained a
schedule on disk; a tick leaves projects with no schedule unloaded. Each
loaded project watches its files for edits made on disk with two inotify
instances, and Linux allows 128 per user by default
(`fs.inotify.max_user_instances`). Past that, a project looks for changes
every second instead, and the log says so once: raise the limit to watch
them all.

## Sharing projects

Each project on a hub is one workflow, and it is shared the way a document
is. Sharing needs a hub that people get into: one where they sign in
(`EXUVIA_AUTH=oidc` or `EXUVIA_AUTH=headers`, see
[Schedules, auth and settings](deploying.md#schedules-auth-and-settings)), or
one with an `EXUVIA_API_TOKEN`, which can share by link only. A hub nobody has
to get in to has no sharing: everyone can do everything.

- **Owner.** Whoever creates a project owns it. The owner decides who else
  can open it, can hand it to someone else (they stay on as an editor), and
  is the only one besides an admin who can delete it or replace its code
  with a template.
- **People.** The **Share** button (in the workbench's top bar, beside the
  project's name, and on each
  project on the hub's home page) adds people as a **viewer** or an
  **editor**, by name, or by email for someone who has never signed in: the
  invite takes effect on their first sign-in with that email.
- **General access.** What everyone else signed in gets: nothing ("only
  people added here"), view, or edit. A new project starts at **view**
  unless its creator picks otherwise in the New project dialog: everyone
  signed in can open it, and only its owner and the editors they add can
  change it, run it or use its agent there. Two kinds of project start at
  edit instead, as hubs did before this default, since nobody but an admin
  could change them otherwise: one made by a script with the hub token,
  which has no owner, and one made before sharing existed, which has no
  settings of its own. Both have no owner until an admin hands them to
  someone. `EXUVIA_DEFAULT_ACCESS` (`private`, `view` or `edit`) replaces
  all of these defaults; set it to `edit` for every new project to start
  open to editing, as it did before.
- **What viewers can do.** Two switches in the Share dialog, both off until
  the owner turns them on, for every viewer of the project:
  - **Run what views offer.** The run buttons of views whose `view.json`
    lists `run` in its `actions` work for viewers: they run the nodes the
    view reads and what those need that is out of date. Nodes that are up to
    date do not run again, and every other run (any node, Run stale, a
    replay) stays an editor's. The run is the viewer's in the history. A
    node that calls `exuvia.identity_token()` gets no token in it: that
    takes an editor.
  - **Chat with the agent.** A viewer's chat has the agent's
    [read-only tools](agent.md) alone, so it answers from the project and
    changes nothing, runs nothing and reaches no MCP server. It spends the
    hub's model account, as an editor's does. It also opens the
    [chats that views have](view-chat.md) to them.

  Both are for people who are signed in and can view the project: never for
  a share link, nor for someone given a single published app.
- **Share links.** A link (`/s/<token>`) opens one project read-only for
  whoever holds it, signed in or not: the graph, code, outputs, runs and
  views, but nothing that changes them. Links are never more than view-only,
  since an editing link would let anyone run code on the hub. Each can
  expire, the owner sees when it was last opened, and revoking it shuts it
  at once. exuvia keeps only a hash of each token, and the link's cookie is
  scoped to that one project's paths.
- **Access requests.** Someone who opens a project they can't see gets a
  page to ask for view or edit access, with a note. A viewer asks from
  **Request access** (in the banner, and in a view's **Tools** when it is
  shown as an app) to run what views offer, to chat with the agent, or for
  edit access. In a view shown as an app, **Ask** is there for them too, and
  opens the request for the chat. The owner sees requests on the hub's home page and answers
  them in the Share dialog; letting one viewer run or chat turns it on for
  every viewer of the project.
- **Email.** With an SMTP relay set up (`EXUVIA_SMTP_URL`, see "Email"
  under [Schedules, auth and settings](deploying.md#schedules-auth-and-settings)),
  people hear by email when a project is shared with them, handed to them,
  their request is approved, or they are given a table to fill in, and the
  owner hears when someone asks for access.

What each role may do:

| | viewer | editor | owner |
|---|---|---|---|
| Open it; read code, outputs, runs, history and views; query outputs; download them | yes | yes | yes |
| Run what a view offers; chat with the agent, which only reads | where the owner turned it on | yes | yes |
| Change code, run nodes and backfills, packages, parameters, have the agent do any of it | | yes | yes |
| Share it, make links, answer requests, hand it over, delete it | | | yes |

Callers with the hub's `EXUVIA_API_TOKEN` are owners of every project. The
project list, `/api/projects`, shows only the projects a person can open,
each with their role, its owner, its general access, and `named`: whether it
is theirs or was shared with them (by name, through its group or by a link),
or, when false, only open to everyone signed in.

**What an admin sees.** Being a hub admin changes nothing on the home page,
in the left nav, in Ctrl+K or in a project: an admin sees the projects
anyone in their place would, with the role they were given. Everything else
is on the admin page, whose **Projects** lists every project and group on
the hub, to search, share and delete. A project opened from there opens with
admin access: the admin can do in it all its owner can, a bar over the
workbench says so, and **Leave admin access** ends it. Until then it holds
in that browser for 12 hours, for that project alone (a cookie; the address
that sets it is `/p/<project>/?admin=1`, and `?admin=0` ends it). An admin's
script or MCP client asks for the same with a header on each request:
`X-Exuvia-Admin: <project id>` (several separated by commas), or
`X-Exuvia-Admin: *` for the whole hub; without it their agent token works as
theirs alone. Nobody else gets anything from the header or the cookie. An
admin's schedules, runners and data API keys still reach every project.

The same
rules hold for agents: an agent token works as its person, so the hub's MCP
endpoint lists only that person's projects, and in a project they can only
view, the agent gets only the read-only tools (`list_*`, `read_*`,
`query_data`, `search_data`, `describe_integration`, `describe_catalog`,
`browse_catalog`, `screenshot_view`, `docs`, `version`, `report_issue`),
without `read_data_file`, `read_source_file`, `read_rows` and
`list_resources`, which are for editors. Hub export and import cover every project,
so on a hub with sharing they are for admins (and the API token). The export
carries the sharing settings beside the user list, and an import restores
them.

Behind a sign-in proxy, a share link only helps people who aren't signed in
if the proxy lets them through to exuvia: let `/s/`, `/assets/` and
`/p/<project>/` through for requests that carry the `exuvia_link` cookie,
or put links behind the proxy and share them with people who can sign in
(oauth2-proxy: `--skip-auth-route='^/s/' --skip-auth-route='^/assets/'`,
plus `/p/` if links should work without signing in). That is safe in the
same way as the MCP routes: exuvia turns away a request to a project without
a valid sign-in, token or link for that project.

## Apps at addresses of their own

A view opens as an app at `/p/<project>/?app=<view>` on the hub's address
(add `&frame=hub` to keep the hub's top bar and left navigation around the
view — useful for views pinned via `EXUVIA_HOST_CONFIG`).
With `EXUVIA_APPS_DOMAIN` set, the project's owner can also give a view a
hostname of its own: `https://board.apps.example.com/` opens the view as an
app, its parameters ride along as usual (`/?p.as_of=2026-11-06`) and
`?app=<other>` switches to another of the project's views.

```bash
EXUVIA_APPS_DOMAIN=apps.example.com
EXUVIA_PUBLIC_URL=https://exuvia.example.com   # required with it: apps link back to the workbench here
```

- **Naming one.** In the Share dialog, under "Open a view as an app", pick
  the view and type a name (`a-z`, `0-9`, `-`; a few like `www` and `api` are
  reserved). Names are unique on the hub, a project can have several, and
  the owner (or an admin) adds and removes them; everyone who can open the
  project sees them. The admin page's **App addresses** lists every one on
  the hub with the project and view it opens, flags those whose view was
  renamed or deleted, and removes any. `PUT /api/projects/<id>/apps/<name>` with
  `{"view": "<view>"}`, `GET /api/projects/<id>/apps` and
  `DELETE /api/projects/<id>/apps/<name>` do the same over the API. A name
  goes when its project is deleted, travels in hub exports, and keeps
  pointing at its view's name: a view renamed or deleted under it shows as
  missing.
- **Who gets in** is exactly who can open the project: an app address is a
  second way to the same project, not a way to publish it. The host is a
  browser origin of its own, so the browser signs in there separately:
  behind a sign-in proxy, its cookie has to cover the apps domain
  (oauth2-proxy: `--cookie-domain=.example.com --whitelist-domain=.example.com`);
  with the API token, open `https://board.apps.example.com/?token=<token>`
  once. A share link works on the app's address too:
  `https://board.apps.example.com/s/<token>`, which the Share dialog gives
  when a new link opens a view that has an address.
- **What the host serves** is the app at `/`, its project's API
  (`/p/<project>/api`, `/p/<project>/mcp`), the hub's `/api` (who is signed
  in, sharing), `/assets` and `/s/<token>`. Every other path is a 404: the
  workbench and the other projects stay on the hub's own address, where
  the app's Tools button links. With several replicas a new name can take up
  to a minute to reach the others.
- **Beside the hub.** The hub's own host can sit in the apps domain too:
  with `EXUVIA_PUBLIC_URL=https://exuvia-dev.example.com` and
  `EXUVIA_APPS_DOMAIN=example.com`, `https://repo-dash.example.com/` is an
  app and `https://exuvia-dev.example.com/` stays the hub, workbench and
  all. The hub's first label (`exuvia-dev`) is then reserved: no app can
  take it. With no wildcard, DNS and the certificate need just the hub's
  host and each app's.
- **The proxy** sends every `*.apps.example.com` to the hub, on the same
  port as `EXUVIA_PUBLIC_URL`, with the `Host` header as the browser sent it
  (Traefik and nginx do by default). That takes a wildcard DNS record and a
  wildcard certificate; Let's Encrypt issues wildcards only through the
  DNS-01 challenge, so the certificate resolver needs your DNS provider's
  API. `deploy/swarm.yaml` and `deploy/compose.yaml` have the Traefik labels.

## Who else is here, and two people saving one node

The workbench shows who else has the project open: a face for each person
in the app bar beside Share, whose tooltip says which node they are on and
whether they are editing it. A node's inspector says who else is on it, and
while someone else has unsaved edits to it, a note above its code says so.
Where nobody signs in (`exuvia serve`), another tab counts too, as "Another
tab or person". Someone who opened the project with a share link and is not
signed in shows to others as "Someone with the share link", and sees that
others are here and on which node, but not their names or user ids.

Two people can still edit one node at once, and neither save is lost. Each
save says which version of the file it started from, and one that started
from a version someone has saved over since is refused. The editor then
says who saved first, and offers **Compare** (their version against yours,
change by change), **Load theirs**, or **Keep mine**, which saves yours over
theirs; theirs stays in the node's History. When the file changes under
edits that are not saved yet (someone else, the agent, an editor outside
exuvia), the same choice shows before the save. When it changes under an
editor with nothing unsaved, the editor loads it and its foot says who
saved it.

Documents and helper files (`lib/`) are saved the same way: a save from a
version someone has saved over since is refused, and the editor offers
**Load theirs** or **Keep mine**.

A tab is "here" for as long as its event stream is open
(`GET /api/events?session=<id>`), so a closed tab leaves at once, and it
says what it is on with `POST /api/presence`, again every 30 seconds. A tab
not heard from for 90 seconds is off the list until it is heard from again:
a laptop put to sleep can leave its connection open on the server for
minutes. A tab hidden for a minute,
or left ten minutes without input, closes its stream and leaves too; it
comes back as soon as it is used again. Presence lives in the
process: on a hub run as several replicas, each knows the tabs it serves.

## Renaming a project

A project has an id and a name. The id is fixed when the project is made:
it is the project's folder, its address (`/p/<id>/`), and what its sharing,
group, outputs, run history, links in mail and agents' settings point to.
The name is what the lists, the app bar and the browser's tab show, and it
can change: **Rename** (the pencil on its row on the home page, in the menu
beside its name in the workbench, or Ctrl+K) asks for a new one, and it is
in **General** on the project's Settings page. Anyone who can edit
the project can rename it. A name is one line of at most 100 characters;
left empty, the project shows its id. The name is kept in `exuvia.json`, so
a rename is a save in its code history like any other, and the
agent can do it too (`rename_project`). Over HTTP it is
`PATCH /api/projects/<id>` on the hub, or `PATCH /api/project` on a project.

To give a project another id, [make a copy](#copying-a-project) under the
new id and delete the original: the copy takes the code, not its runs.

## Describing and tagging a project

**General**, first on a project's Settings page (the gear in the app bar),
holds its name, a description and its tags, so that people can find it.
Anyone who can edit the project can change them.

- **The description** is a sentence or two, at most 500 characters. The
  home page shows it under the project's name. Left empty, the first
  paragraph of the project's `README.md` stands there instead.
- **Tags** are up to 12 short labels of at most 30 characters each, kept in
  lower case (`risk`, `daily`, `put selling`). While you type one, the tags of
  the other projects you can open are offered.
- **Finding a project.** The home page has a field that searches names, ids,
  descriptions, tags, groups and owners, and under it the tags in use: pick
  one or more to see the projects that have all of them. Ctrl+K and the admin
  page's project list search them too.

Both are kept in `exuvia.json` (`description`, `tags`), so a change is a save
in the code history, and a copy of the project has them too. The agent sees
them and, when asked, sets them (`describe_project`); an agent connected to
the hub reads them in its list of projects. Over HTTP it is `PATCH
/api/project` with `description` and `tags` (the whole list).

Renaming, describing, tagging or rearranging a project keeps its
[schedules authorized](deploying.md#connecting-external-services-delegated-schedules-and-run-identity).
This also applies to code changes by other editors. To stop a scheduled
node using your identity, choose **Settings → Schedule → Manage → Revoke**.

## Copying a project

**Make a copy** (the copy icon beside the project's name in the workbench,
or Ctrl+K) makes a new project out of one you can open, with its code as it
is now, owned by you. A viewer can try a change without asking for edit
access, and any project can serve as a starting point the way a
[template](#hub-many-projects-from-one-process) does. Anyone who can open the
project and is signed in can copy it; someone a share link let in can't.

What comes along is what **Download** gives as the project's code: the nodes,
`lib/` helpers, views, documents (`README.md`, `docs/`), `exuvia.json`,
`pyproject.toml`, `uv.lock` and the like, never `.env`. The copy takes
nothing that would act for the original or show more of it than its code:

- **No secrets.** A variable's plain value comes along: anyone who can open
  the original can read it already. A secret doesn't, nor anything the
  original gets from its group. Each name waits in the copy's Environment
  as a request to set it, saying where it came from. Anyone who can edit a
  project can read its secrets, by writing a node that prints them, so a copy
  that kept them would hand them to every viewer.
- **No group, no sharing.** The copy starts outside any group (you can pick
  one you edit in the dialog) and shared with no one: everyone else signed in
  gets the hub's default for a new project, or what you pick.
- **No failure webhook.** `failure_webhook` is dropped from `exuvia.json`, so
  the copy's failures aren't reported as the original's. The hub's
  `EXUVIA_FAILURE_WEBHOOK` still applies.
- **Schedules start paused**, so the copy doesn't fetch from the same sources
  at the same times as the original. Resume them under **Schedule**.
- **No runs or outputs.** The copy's nodes are there to run. Push and
  `runs_on` nodes stay without data until someone pushes it or runs them on
  their own machine.

The copy's name defaults to "Copy of <name>". Its code history starts with
one save, origin `fork`, by whoever made the copy, and `exuvia.json` records
where it came from (`forked_from`: the project's id and name, and the
revision its code was at). A copy keeps no link to the original after that:
neither sees the other's later changes.

The API is `POST /api/projects/{project}/fork` with `{id, name, access,
group}`, all optional (without `id`, one is made from the name); the
answer says what the copy still needs: `needs` (the variables
to set), `paused` (the scheduled nodes) and `no_data` (push and `runs_on`
nodes). The hub's MCP has it as `fork_project`.

### To another hub: export and import

A project goes to another hub, or to a backup of your own, as an **export**:
a .zip whose one folder holds the project's files and `exuvia-export.json`,
which says where it came from (the hub, the project and the revision its
code was at), the names of the variables it uses and which nodes are
scheduled. There are two kinds:

- **Code** (anyone who can edit the project): what **Download** gives as the
  project's code. The workbench's download of the whole project is a code
  export.
- **Full** (a hub admin): the code, plus its code history and tags, its runs,
  the timeline, what nodes keep between runs, every output a successful run
  recorded (fetched from the remote artifact store when it is there), and
  who it is shared with, by email. It is for moving a project between hubs.
  Outputs can hold data a node fetched with a secret, so only an admin makes
  one, and only an admin imports one.

Neither carries a variable's value, nor agent conversations, share links,
the group, the failure webhook or what was published to a destination.

**A link.** `POST /api/projects/{project}/export` with `{"tier": "code"}` or
`{"tier": "full"}` answers a `url` to download it from. It needs no sign-in,
so treat it as a password while it lasts: ten minutes, and only while the
project's code stays as it was (a save makes it answer 410; make a new
one). It works more than once in that time, so a download that broke can
start again, and only while whoever made it can still edit the project
(and, for a full export, is still an admin). The archive is built when the
link is used. The hub's MCP has it as `export_project`: an agent downloads
the link for a local backup (`curl -o sales.zip <url>`) or passes it on.

**Import.** A project made from an export is always a new one, with its own
id, finished as a [copy](#copying-a-project) is: every schedule paused, no
failure webhook, no group, and each variable the export names asked for
again in its Environment (`needs`), plain values too. From a full export the
original's owner owns it when they have an account here, and each person it
was shared with gets their role on it when an account here has their
email; the answer's `not_shared` lists the emails nobody here has. Turn its
schedules on once the original is off, so the two don't fetch at once. The
original is never touched: delete it yourself once the copy is right.

- In the workbench: **New project**, Start from **An export (.zip)**.
- `POST /api/projects/import?id=&name=&access=&group=` with the .zip as the
  body.
- `POST /api/projects` with `{"from_export": "<link>"}`, which the hub
  downloads (the hub's MCP: `create_project` with `from_export`). It fetches
  only an export link (`…/api/exports/<token>`) and checks each address it
  is sent to, redirects included: no other page, and none on a private,
  loopback or link-local network unless the hub needs no sign-in or
  `EXUVIA_IMPORT_PRIVATE=1`, connecting to the address it checked, as the
  agent's MCP servers do.

What an import accepts is what an export holds: one folder, nothing
outside it (no absolute path, `..` or link), and only the files an export
of its kind has. It takes at most `EXUVIA_IMPORT_MAX_MB` (default 100) for a
code export and `EXUVIA_IMPORT_FULL_MAX_MB` (default 4096) for a full one.

## Groups: shared access and secrets

A group is a folder of projects on a hub. The projects in it share the
group's people and the group's environment variables and secrets, so an API
key many projects need is set once, and a team gets access to all of its
projects at once.

- **Anyone signed in can create one** (**New group** beside New project on
  the hub's home page, or under the left nav's **+**) and owns it. The owner adds people as a **viewer** or an **editor**, by
  name or by email, as in a project's Share dialog, and can hand the group
  over (the old owner stays on as an editor), rename it or delete it.
  Deleting a group deletes its variables; its projects stay, outside any
  group.
- **A project is in at most one group.** A group role is also a role on
  every project in the group: a group viewer can open each of them, a group
  editor can change and run each of them. The group's owner gets editor on
  them too, not owner: deleting a project and its own sharing stay with the
  project's owner. A person's role on a project is the highest that the
  project's own sharing and its group give them.
- **Variables.** A group's variables work like a project's (same names,
  values, encryption, masking in logs; a secret's value is never shown
  again), and every project in the group gets them. The project's own
  variable of the same name wins, then the group's, then the hub's (see
  [Variables for every project](#variables-for-every-project)), then the
  server's environment. Secrets are encrypted with `EXUVIA_SECRETS_KEY`, or
  else with a key the hub makes in `<hub>/.exuvia/secrets.key`. A request
  from the agent (`request_secret`) stays with the project; setting the
  variable on the group answers it too.

| | group viewer | group editor | group owner |
|---|---|---|---|
| See the group, its people, its projects and its variables' names (and plain values) | yes | yes | yes |
| Open the group's projects | view | edit | edit |
| Set, rotate and remove the group's variables | | yes | yes |
| Add one of your own projects to it; take a project out | | yes | yes |
| Add people, hand it over, rename it, delete it | | | yes |

**Adding a project needs its owner and an editor of the group** (one person
who is both). Both sides give something away: the group's people get their
role on the project, and **anyone who can edit the project can read every
secret the group gives it**, because whoever can change a node can run code
that reads `os.environ`. Masking a secret in logs only stops accidents. So
before adding a project, look at who can edit it (its editors, and everyone
signed in when its general access is *edit*): they will be able to read the
group's secrets. The dialog that adds a project says so. Taking a project
out of its group needs its owner or an editor of the group. A group's page
lists its projects, so its people can see where its secrets go.

**Starting a project in a group.** A group's editors start one from the
group's page (**New project**), or pick the group in the New project dialog;
whoever creates it owns it, so it goes straight in. **Add a project** on the
group's page puts in one of your projects that is already there, and a
project's own row on the home page moves it between groups or takes it out,
as does dragging it in the left nav.

The hub's API token owns every group, and so does a hub admin on the admin
page, whose **Projects** lists them all; elsewhere an admin has the groups
they have a role in, like anyone. The groups are kept
beside the sharing settings (the hub's `.exuvia/hub.db`, or the shared
`EXUVIA_DB`), and a hub export carries them, with the hub's key file when
there is no `EXUVIA_SECRETS_KEY` (as with each project's key). On a hub
nobody signs in to, groups still share variables; they just have no people.

The API: `GET /api/groups` (the groups you have a role on), `POST
/api/groups` `{name}`, `GET`, `PATCH` `{name, owner}` and `DELETE
/api/groups/{id}`, `PUT /api/groups/{id}/people` `{user | email, role}`,
`DELETE /api/groups/{id}/people/{principal}`, `GET /api/groups/{id}/env`,
`PUT` / `DELETE /api/groups/{id}/env/{name}` `{value, secret}`, `PUT
/api/projects/{project}/group` `{group}` (`null` takes it out), and `group`
in `POST /api/projects` to create a project in a group you edit. The agent's
`list_env` tool gives each variable's `source` (`project`, `group` or
`hub`).

## Variables for every project

Some keys every project on a hub needs: an LLM gateway's key, a
warehouse's address, an error tracker's DSN. Rather than set them in every
project or every group, a hub admin sets them once as **hub variables**
(**Hub variables** on the admin page, `/admin`), and every
project on the hub gets them.

- **They work like a project's variables** (same names, values,
  encryption, masking in logs; a secret's value is never shown again). Where
  a name is set in more than one place the project's own variable wins,
  then its group's, then the hub's, then the server's environment.
- **Only admins change them**: hub admins (`EXUVIA_ADMINS`, or made admin
  in **Users**) and the hub's API token. On a hub nobody signs in to,
  everyone who gets in is the operator and can. Anyone signed in sees their
  names and plain values, never a secret.
- **Everyone who can edit any project on the hub can read them.** Whoever
  can change a node can run code that reads `os.environ` and send it
  anywhere; masking in logs only stops accidents. So "admins only" is about
  who sets a key, not who can use it. Put a key here only when everyone on
  the hub may have it; one for some people belongs in a
  [group](#groups-shared-access-and-secrets).
- **Better than the server's environment** for this: they are set without a
  restart, masked in run logs, reach a remote executor with each run, and
  the Environment dialog and the agent's `list_env` show them, so the agent
  does not ask for a key that is already set.

They are encrypted with `EXUVIA_SECRETS_KEY`, or else with the hub's own
key in `<hub>/.exuvia/secrets.key`, kept beside the groups (the hub's
`.exuvia/hub.db`, or the shared `EXUVIA_DB`), and a hub export carries
them. The API: `GET /api/hub/env` (anyone on the hub), `PUT` / `DELETE
/api/hub/env/{name}` `{value, secret}` (admins). `exuvia env ... --url
<hub> --hub` does the same from a terminal.

## Project grants for secrets and databases

For a key or database that only some projects should use, open **Admin →
Secrets** and choose **New secret**, or **Admin → Databases** and choose
**New database**. Give it a name such as `SERVICE_TOKEN` or `warehouse`.
Choose a name that tells editors what to request without putting private
information in it.
Project editors can see the names and types. Only admins see the list of
projects that have requested or received access.

1. In the project's **Settings → Environment**, choose **Request access**
   (or over MCP, use `list_resources`, `request_resource` and
   `withdraw_resource_request` as a project editor). An editor can withdraw
   a pending request there.
2. In **Admin → Secrets** or **Admin → Databases**, approve or dismiss the
   request.
   To grant access without a request, choose **Manage**, pick the project
   and choose **Grant access**.
3. **Manage** also lets you revoke one project's access, replace a value
   for all its grants, or delete the resource and all its grants. Changes
   apply from the next run. A copy of a project needs its own grants.
   Existing outputs and runs in progress are kept.

**Secrets.** A node reads `os.environ["SERVICE_TOKEN"]`. A key of several lines, such
as a PEM file, keeps them: paste it, or load it from its file. Project and group
variables take precedence, then granted secrets, then the hub variables
available to everyone. All the usual rules for [masking and encryption](environment.md)
apply. Anyone who can edit the project can write code that reads the
secret. A remote executor receives it too. Use a database connection
instead when only the hub should handle the login.

**Databases.** The container image includes the drivers. If you installed
exuvia with Python, install `exuvia[sources]` on the hub. The hub reads
Arrow batches through ADBC for PostgreSQL, directly from the Oracle
driver, and over HTTP from ClickHouse. Enter a PostgreSQL URL
(`postgresql://user:password@host/database`), an Oracle data source
(`host:1521/service`), user and password, or the URL of ClickHouse's HTTP
interface (`https://user:password@host:8443/database`, with special
characters in the password percent-encoded).
Use a dedicated read-only account limited to the tables and functions you
intend to share. Every editor of a granted project can run queries with
that account and save the results.
The [execution model](execution-model.md) still applies to local executors.
To keep the login in a file the operator mounts, and out of the hub's
records, see [Database logins from files](#database-logins-from-files) below.

Start a SQL node with the connection name and write the query in the
database's SQL dialect. Filter, aggregate and select just the columns
you need there so fewer rows and bytes reach the hub. For example, the
database runs the entire query below and sends one row per region. It
may still scan many rows on the server. A filter on a downstream DuckDB
node only acts on the result the hub has already downloaded.

```sql
-- connection: warehouse
select region, sum(amount) as revenue
from sales.orders
where order_date >= date '2026-01-01'
group by region
```

This is a source node. It runs one `SELECT` or `WITH` query (only a final
semicolon is supported) in a read-only transaction, or, in ClickHouse,
with `readonly = 2`. The hub checks the
grant each attempt and opens a fresh session in a pre-warmed, single-use
reader process (`EXUVIA_SOURCE_WARM_READERS`, default 2), even with a
remote executor. Set `EXUVIA_SOURCE_REUSE_SESSIONS=1` to opt into
per-project, credential-keyed PostgreSQL session reuse across runs: each
attempt still checks the grant and runs in a read-only transaction, resets
with `ROLLBACK` and `DISCARD ALL` before returning to the pool, and
discards the session on any error, timeout, cancellation, revocation or
credential rotation. Connection details stay out of node environments.
The hub writes Arrow batches straight to the usual Parquet output. Use
another node for project parameters, joins to other nodes, DuckDB attachments
or a runner. Set a schedule to refresh data when the source changes.

**Queries at once.** `EXUVIA_MAX_PARALLEL` limits each project, so thirty
projects that refresh at nine could still send a database a hundred queries
together. **Queries at once**, on the connection, limits them over every
project and every replica of the hub. The form for a new database starts at
8; empty, or a connection made before this setting, is no limit. Change it
under **Manage**, for the queries that start from then on. The list shows
how many run and wait now.

A run over the limit waits its turn, first come first served. It shows as
queued, its log says which connection it waits for, and it can be stopped.
It takes none of the project's run slots, so nodes that don't need the
database go on, and its own timeout starts with the query. The limit is the
connection's: two connections to one server each have their own. It counts
queries, not sessions: with `EXUVIA_SOURCE_REUSE_SESSIONS=1`, each replica
may keep up to four idle PostgreSQL sessions besides. If a replica dies in
the middle of a query, its turn is free again within a minute.

A PostgreSQL `numeric(p,s)` column of up to 38 digits is stored as an
exact decimal with that precision and scale, never as a binary float, so
`sum` and sorting work downstream. A `numeric` without a declared
precision, which is what arithmetic and `sum` in PostgreSQL usually
return, has no bound to choose a decimal from, and DuckDB has no decimal
wider than 38 digits: such a column is stored as text, and the run log
names it. Cast it in the query to store a decimal, for example
`sum(amount)::numeric(18,2)`. A `NaN` in a `numeric(p,s)` column fails
the run, since a decimal cannot hold it: filter it out or cast that
column to `float8` or `text`.

From ClickHouse, a `DateTime` is stored as a timestamp, and an `Enum`,
`UUID`, IP address, `FixedString`, `JSON`, `Variant` or `Dynamic` as text.
So are integers over 64 bits and decimals over 38 digits, which the run log
names: cast them in the query to store numbers, for example
`sum(amount)::Decimal(38, 2)`. Text that is not UTF-8 fails the run: read
it with `hex()` or `base64Encode()`. An aggregate state, such as
`sumState(x)`, does too: finish it in the query, with `sumMerge(x)`.

The hub keeps the encrypted values and access records alongside its other
variables, with the same key rotation and hub export rules. The API uses
`/api/admin/resources` for listing and creating resources,
`GET /api/admin/connection-files` for configured login files, `/{id}` under
`/api/admin/resources` for replacing a value or deleting it, `/{id}/limit` for
the queries at once (`PUT {"max_queries": 8}`, or `null`; also in the body that
creates one), `/{id}/grants/{project}` for granting (`PUT`) or revoking
(`DELETE`), and `DELETE /{id}/requests/{project}` to dismiss a pending request.
Editors list `/api/projects/{project}/resources` and use `PUT` or `DELETE` on
`/{id}/request` under it to request access or withdraw (and over MCP,
`list_resources`, `request_resource` and `withdraw_resource_request`).

### Grant and test an Oracle connection

From an authorized hub admin client, send this JSON to
`POST /api/admin/resources`. Oracle requires the DSN in `value` and both
`user` and `password`. Fill in the placeholders only in the admin client.
Keep credentials out of MCP prompts and node source.

```json
{
  "name": "warehouse",
  "kind": "oracle",
  "value": "host:1521/service",
  "user": "<read-only user>",
  "password": "<from secret manager>"
}
```

1. The response lists all resources. Find the entry with
   `"name": "warehouse"` and `"kind": "oracle"`. Use its `id` for `{id}` below.
2. For `{project}`, use the ID of one project you can edit.
   Send `PUT /api/admin/resources/{id}/grants/{project}` with no body.
3. Call `GET /api/projects/{project}/resources`. Check that the entry with
   that same `id` has `"status": "granted"`. Project editors can also
   check this with `list_resources` over MCP.

In that project, create a SQL source node with `write_node`. Use a new name
such as `warehouse_probe`, set `kind` to `sql` and use these two lines as
`source`. On the hub's `/mcp` endpoint, pass the project ID as `project` to
both `write_node` and `run_node`.

```sql
-- connection: warehouse
SELECT 1 AS probe FROM dual
```

Call `run_node` with `name` set to `warehouse_probe`. Expect one row with
the value `1` (shown as `"1"` in the JSON preview).

For a temporary test, delete the probe node and revoke the grant with
`DELETE /api/admin/resources/{id}/grants/{project}`. If you created the
connection just for this test, remove it with
`DELETE /api/admin/resources/{id}`. This removes all its grants.

### Exact numbers and timestamps

For an Oracle `NUMBER` expression without a declared precision, the hub
reads the exact digits and chooses a 38-digit decimal with the scale of
the first batch (up to 8,192 rows). If a value needs more digits or a
later batch needs more decimal places, the run fails. Give the column a
consistent type in the query, for example `CAST(amount AS NUMBER(22,6))`,
or return text with `TO_CHAR(amount, 'TM9')`.

The hub stores `TIMESTAMP(9)` with all nine fractional digits. It converts
timestamps with a time zone to UTC instants at microsecond precision.
If a zoned value needs finer precision or a timestamp falls outside the
nanosecond range, the run fails. Use `SYS_EXTRACT_UTC(ts)` for a UTC
timestamp or `TO_CHAR(ts, 'YYYY-MM-DD HH24:MI:SS.FF9 TZH:TZM')` to keep
both the fraction and the offset as text.

## Database logins from files

A login that something else issues and rotates (a Docker or Swarm secret, a
Kubernetes secret, a vault's agent) can stay in its file. The operator says
which files the hub may use, by name, in `EXUVIA_CONNECTION_FILES`:

```yaml
# Compose
services:
  hub:
    environment:
      EXUVIA_CONNECTION_FILES: >-
        {"warehouse_ro": "/run/secrets/warehouse_ro", "ledger_ro": "/run/secrets/ledger_ro"}
    secrets: [warehouse_ro, ledger_ro]
secrets:
  warehouse_ro: {file: ./secrets/warehouse_ro}
  ledger_ro: {file: ./secrets/ledger_ro}
```

```yaml
# Kubernetes: mount the whole volume, not a subPath, which is never updated
containers:
  - name: hub
    env:
      - {name: EXUVIA_CONNECTION_FILES, value: '{"warehouse_ro": "/etc/exuvia-db/warehouse_ro"}'}
    volumeMounts: [{name: db, mountPath: /etc/exuvia-db, readOnly: true}]
volumes: [{name: db, secret: {secretName: exuvia-db}}]
```

A file is UTF-8 text the hub's user can read, and holds one login:

- **PostgreSQL**: the connection URL, on one line:
  `postgresql://<user>:<password>@<host>:5432/<database>`
- **Oracle**: `{"dsn": "<host>:1521/<service>", "user": "<user>", "password": "<password>"}`
- **ClickHouse**: the URL, on one line:
  `https://<user>:<password>@<host>:8443/<database>`

An admin then picks the file as the connection's **Login** in **Admin →
Databases** (over the API, `"file": "warehouse_ro"` instead of
`value`). An existing connection can be switched to a file, or back, and
keeps its grants. Admins see names, never where the files are; project
editors see neither.

**Rotation.** The hub reads the file at each attempt, so a new login is used
from the first attempt after the file changes. Runs in progress keep the one
they started with. A PostgreSQL session kept for reuse is never used with a
login other than its own. When a mount changes depends on the platform:

- A Kubernetes secret volume is updated in place, usually within a minute
  or two. So is a file replaced on a bind-mounted folder.
- A Swarm secret can't change while a service uses it: create one with a new
  name, point the service at it with the same `target`, and the hub restarts
  with it. A Kubernetes `subPath` mount, and a Compose `file:` secret
  replaced by a new file, need a restart too.
- Keep the old login valid until the new one is in use, or runs fail in
  between.

A file that is missing, empty, unreadable or malformed fails the run and
says which it is, without quoting the file. The hub never goes on with the
last login that worked. The same message is under the connection in **Admin
→ Databases**. The hub's records and exports hold only the
file's name: a hub restored without that name in `EXUVIA_CONNECTION_FILES`
refuses the connection until the operator adds it.

## Data API: read-only keys for your own apps

Views show a project's data inside exuvia. An app of your own (a dashboard
elsewhere, a notebook, a service) can read the same outputs, from as many
projects as it needs, with a **data API key**: **Data API keys** in the
account menu (or **Data API** on the home page of a hub nobody signs in to)
makes one and picks the projects it reads.

- **Read-only.** A key lists its projects' tables, reads node outputs and
  runs SQL. It can't change code, run a node or touch a setting, and it
  works only under `/api/data/`: everywhere else it is turned away.
- **Never more than its maker.** Each request checks the key's projects
  against what the person who made it can still open, so unsharing a
  project with them, or disabling their account, takes it off their keys
  too. A key made with the hub's API token (or on a hub nobody signs in to)
  reads the projects it names. Deleting a project takes it off every key.
- **One query across projects.** Each project is a DuckDB catalog named
  after it, with the tables a project's own `/api/query` has:
  `"sales".orders`, `"sales".orders__runs`, `"sales".prices.close` for one
  output of a node with several. Only one `SELECT` (or `EXPLAIN`) runs per
  request, in the same sandbox as `/api/query` (no other file, no network).
- **Fast.** The query's connection is kept between requests and reused
  until one of its projects changes (a run finishes, code is saved), so a
  join across two projects answers in a few milliseconds. On a hub with
  several replicas a change made on another one shows within 5 seconds.
  Only the projects whose id the SQL mentions are attached, unless the
  request names its `projects`. Send `Accept:
  application/vnd.apache.arrow.stream` for typed columns (including GeoArrow
  `geoarrow.wkb`) and every row, or `Accept: application/geo+json` for an
  RFC 7946 GeoJSON `FeatureCollection` (see
  [Binary data](http-api.md#binary-data-arrow-and-parquet)). DuckDB spatial `ST_*`
  functions (`ST_Intersects`, `ST_MakeEnvelope`, `ST_SimplifyPreserveTopology`,
  `ST_Centroid`, `ST_Distance`) run inside the read-only query sandbox.
- **Limited per key.** A key may have 4 queries and node reads running at
  once (`EXUVIA_DATA_KEY_CONCURRENCY`); one more answers 429 with
  `Retry-After: 1`, so one busy app can't take every core from the others.
  The data API runs on threads of its own (`EXUVIA_DATA_WORKERS`), so its
  queries neither wait behind the rest of the hub nor hold it up.
  A query is stopped after 60 seconds (`EXUVIA_DATA_QUERY_TIMEOUT`; as
  Arrow, until its first rows arrive) and answers 400. Listing projects
  isn't limited, and is kept between requests until a project changes.
  `scripts/loadtest_data_api.py` drives a hub with concurrent clients, to
  see what one serves, how stale its cached answers get and whether a proxy
  ever gives one key's answer to another (`--proxy nginx`).
- **Cached by ETag.** Every answer has an `ETag` naming what it was made
  from: a node read's names the run and the stored output it read, a
  query's its SQL, `limit` and the files behind the projects it attached
  (all content-addressed, so every replica gives the same data the same
  tag). Send it back in `If-None-Match` on a `GET` and, while nothing it
  read has changed, the answer is `304 Not Modified`: DuckDB does not run
  and no JSON is written. Answers say `Cache-Control: no-cache` (a browser
  or proxy may keep one, but asks again before each use, so nothing is ever
  stale) and `Vary: Authorization, Accept` (a shared cache keeps each key's
  answers apart). With `EXUVIA_DATA_CACHE_SECONDS=N` they say `public,
  max-age=N, stale-while-revalidate=N` instead: caches answer for N seconds
  without asking, and an answer is at most about 2 × N seconds old. Arrow
  answers are tagged and cached the same way. A query that uses `now()`,
  `random()`, `current_date` or the like answers differently each time, so
  it has no tag (`no-store`); errors are never cached. A 304 counts as a
  request in the key's usage. `deploy/nginx/exuvia.conf` puts nginx in
  front of a hub with a cache on disk for `/api/data/`.
- **Outputs by their hash, cached for good.** The listing gives each
  node's `artifact_id` (a hash of its output's content) and `url`,
  `/api/data/projects/{project}/nodes/{node}/artifacts/{artifact_id}.parquet`
  (`.json` for a JSON output, `.zip` for several, or
  `.../{artifact_id}/{part}.parquet` for one of them): the stored file,
  byte for byte, with `Cache-Control: public, max-age=31536000, immutable`,
  since what an id names never changes. An app revalidates the listing,
  and fetches data only when an id changed. The key must read the project,
  and only an output that node produced is served: a hash from another
  project gets a 404.
- **Repeated queries from memory.** Without a cache in front of the hub,
  a JSON query asked again is answered from memory: the hub keeps the
  written answer while none of the projects it read has changed (and for
  at most 5 seconds, which bounds a change made on another replica), up to
  64 MiB in all (`EXUVIA_DATA_RESULT_CACHE_MB`; `0` turns it off). Only
  answers that took 10 ms or more and are at most 2 MiB are kept; Arrow
  answers and errors never are. Identical queries that arrive while one is
  running wait for it, kept or not. An answer from memory takes none of the
  key's 4 running requests, and still counts as a request. Its counters
  (hits, misses, waits, evictions, bytes) are in `GET
  /api/data-keys/usage` as `result_cache`.
- **A query as a GET.** `GET /api/data/query?sql=...&limit=...&projects=...`
  is the POST as a URL, which browsers and proxies cache (they don't cache
  POST). The URL is limited in length (8 KB in nginx unless raised; the
  example config allows 16 KB) and the SQL ends up in access logs: POST a
  query that is long or names something that shouldn't be logged.
- **Counted.** Each key's requests are counted by day (UTC), with how many
  were queries and how many failed, and kept for 90 days; requests with an
  unknown or revoked key are counted too. An admin sees them under **API
  keys** on the admin page (`/admin`), and can revoke any key there.

```bash
curl -s https://hub.example.com/api/data/query \
  -H "Authorization: Bearer exd_..." -H "Content-Type: application/json" \
  -d '{"sql": "select a.name, sum(o.amount) from \"sales\".orders o join crm.accounts a using (account) group by 1"}'
```

**For agents and code generators**, the data API has an OpenAPI spec of
its own at `GET /api/data/openapi.json`: only the routes a key can use, the
`exd_` bearer scheme, typed answers and errors, and the Arrow option. It
needs no key, so hand an agent the hub's URL and a key and it can find the
rest. The dialog that shows a new key does that for you: beside the `curl`
example it has a prompt to paste into a coding agent, with the address, the
key, how to keep the key out of a commit and the spec to start from, and it
links these docs and the spec. (`/openapi.json` and `/docs` cover the whole
HTTP API.)

| Route | |
|---|---|
| `GET /api/data/openapi.json` | the data API's OpenAPI spec (no key needed) |
| `GET /api/data/projects` | the projects the key reads, each with its nodes: `kind` (`table`, `multi`, `json`, or null before a run), `rows`, `columns`, `parts`, `partitioned`, `history` (whether `<node>__runs` exists) and the current `run_id` / `artifact_id` / `url` (the output by its hash) |
| `GET /api/data/projects/{project}` | one of them |
| `GET /api/data/projects/{project}/nodes/{node}/artifacts/{artifact_id}.parquet` | the node's stored output by its hash (`.json`, `.zip`; `/{artifact_id}/{part}.parquet` for one of several), cached for good; `Range` honoured |
| `GET /api/data/projects/{project}/nodes/{node}` | a node's output, as `/api/nodes/{name}/data` answers it (`limit`, `offset`, `params`, `part`, `partitions`, `geometry`; JSON, Arrow, or `Accept: application/geo+json`); 409 for a node that has not run yet (for these `params`) |
| `POST /api/data/query` | `{sql, limit, projects, geometry}`: one SELECT across the key's projects (JSON, Arrow, or `Accept: application/geo+json`). JSON: the first `limit` rows (500 unless given, 5000 at most), `truncated` when more follow, and the `projects` attached; Arrow: every row unless `limit`. 409 when it names a node with no table to read (not run yet, or a JSON output), 400 for other bad SQL |
| `GET /api/data/query` | the same as `?sql=...&limit=...&projects=a&projects=b&geometry=...`, which caches keep; with `If-None-Match`, 304 while nothing it read has changed |
| `GET /api/data-keys`, `POST /api/data-keys` | your keys (`?all=true`: every key, for an admin) / make one (`{name, projects}`; each a project you can open). `key` is in the answer once: only a hash is kept |
| `PATCH /api/data-keys/{id}`, `DELETE /api/data-keys/{id}` | rename it or replace its `projects` / revoke it (its maker, or an admin) |
| `GET /api/data-keys/usage` | every key on the hub with its use, for the admin page's **API keys**: requests today, in 7 days and over `days` (30 unless given, 90 at most), how many were queries and how many failed, by day; and the requests turned away for an unknown or revoked key (admins only) |

Keys are managed by a signed-in person (not with an agent token or a share
link) or the operator. They live beside the groups (the hub's
`.exuvia/hub.db`, or the shared `EXUVIA_DB`) and a hub export carries them.
For a browser app on another origin, add it to `EXUVIA_CORS_ORIGINS`.

## App-scoped reader access

When a published app view should be shared with readers who should not open
the project workbench, inspect code, or read unrelated outputs, the project
owner can grant **app-only reader access** from **Share → App-only readers**
(or `/api/projects/{project}/apps/{view}/access*`):

- **Explicit output approval.** The owner selects which of the view's
  declared `reads` (and `docs`) are approved for app-only readers. Any
  unapproved input is blocked on the server and flagged in the Share dialog.
- **Minimal narrowed surface.** App-scoped readers open the app directly
  (`role: "app_reader"`), never mount the workbench, cannot view project
  code, node lists, secrets, or `<node>__runs` history tables, and cannot
  trigger runs or project sharing. They can fill in an
  [editable table](editable-tables.md#in-your-own-app) in the app when they are
  [given it](editable-tables.md#people-who-arent-editors) as well.
- **User and group grants.** Grants can target individual hub users or
  groups (subject to the same broadening checks as project shares), may carry
  an app role (such as `employee`, `manager`, `org_analyst`, or `app_admin`),
  and are revoked immediately when removed or when a group is deleted.
- **Per-reader data policies.** Owners can attach a server-enforced JSON data
  policy (`PUT /api/projects/{project}/apps/{view}/access/policy`) to enforce
  row-level filtering, column restrictions, safe-grain aggregation, and
  per-output / per-document access across all audiences on one shared dataset:
  - **Server-derived identity.** Identity (`uid`, `email`, or `user`) comes
    strictly from the authenticated session. Anonymous share links, missing
    identity mappings, and failed policy evaluation fail closed (403) and
    grant no protected data.
  - **Private entitlement and role tables.** A policy can look up reader roles
    (`role_source`) and allowed row keys (`entitlement`) from private DAG
    nodes. Those tables cannot be approved in `approved_reads` and are never
    exposed to reader SQL, direct reads, or downloads.
  - **Enforced before SQL, pagination, and exports.** Policy-filtered,
    column-restricted, and aggregated outputs are materialized before locking
    DuckDB (`allowed_paths` never exposes protected or entitlement Parquet
    files). Direct reads, counts, filter choices, SQL, Arrow/GeoJSON streams,
    exports, external link verification, and source files all enforce the same
    policy.
  - **Policy-aware caching.** Responses use `private, no-cache` and include
    the effective reader permissions, policy version, and entitlement output
    stamps in `ETag` validators, server caches, and view output tokens, so
    entitlement changes take effect immediately even when the data table is
    unchanged.
  - **Broader project roles.** Separate project roles (`viewer`, `editor`,
    `owner`), non-private general access, group membership, and active share
    links grant broader project access than the app; the Share dialog and
    `GET /api/projects/{project}/apps/{view}/access` highlight these clearly
    to the owner.

## Scoped data publishers and external citation policy

- **Scoped data publishers.** Owners can grant per-push-node write tokens
  (`exp_...`) or user grants from **Share → Data publishers**
  (`/api/projects/{project}/publishers`) without making the caller a full
  project editor (see [Push nodes](push-nodes.md#scoped-data-publishers)).
- **Tables to fill in.** Owners can let someone fill in named
  [editable tables](editable-tables.md#people-who-arent-editors) from
  **Share → Tables to fill in**, without any other access to the project.
- **External links from views.** Sandboxed views cannot open outside websites
  by default. Set `EXUVIA_EXTERNAL_LINK_DOMAINS` on the hub (unset/closed by
  default; comma-separated hosts like `example.org`, subdomain wildcards like
  `*.nih.gov`, or `*`) to define the ceiling of HTTPS domains that project
  owners may approve under **Settings → External links**. Each project still
  lists specific domains (`*` is not accepted per project). This only permits
  clickable `<ExternalLink>` / `openExternal()` links opened in a new tab
  after confirmation — it does not give views background `fetch()` access or
  affect outbound HTTP from Python nodes (see
  [Approved external citations](views.md#approved-external-citations)).

## Audit log

The hub records who changed who can get in, what they can reach and which
secrets they use. An admin reads it on the admin page, under **Audit log**:
search it, show only what was denied, or download it as CSV.

An entry says when, who (and whether it was their agent's token, a share
link or the shared API token), what they did, on which project, and whether
it went through or was denied for want of access. It records:

- OIDC sign-ins, let in or turned away and why; a user's role, and disabling
  them. Behind a sign-in proxy, sign-ins are in the proxy's log.
- sharing a project, share links, requests for access, groups, who may read
  an app and its data policy
- agent tokens, data API keys and publishers, made and revoked
- editable tables given to people to fill in, and taken back
- variables and secrets set or removed, grants of shared secrets and
  databases, integrations, MCP servers on offer
- projects made, copied, renamed, exported and deleted; hub exports and
  imports; the backup to git and code mirrors
- isolation, schedules that run as a person, packages an admin approved,
  retention and external links
- an admin opening a project with their admin access, and downloads of the
  log itself

It never holds a secret's value, a token or a link, only names. It does not
record reading data, nor saves and runs, which are in each project's history
with who did them.

Entries are kept for a year (`EXUVIA_AUDIT_DAYS`; `0` keeps them for good),
in the hub's own database or the shared `EXUVIA_DB`. exuvia has no way to
change or delete one sooner, but whoever can write to that database can. For
a copy out of their reach, `EXUVIA_AUDIT_STDOUT=on` also prints each entry as
a line of JSON (`{"exuvia": "audit", ...}`), for the log collector you
already run. A hub export leaves the log out, and an import leaves this
hub's as it is.

`exuvia serve` keeps no audit log.
