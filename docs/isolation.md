# Isolated projects

On a hub, node code runs as the hub's own user, or on one executor that
every project shares ([Execution model](execution-model.md)). Whoever can
edit a project can then write code that reads what other projects leave
there. That suits a team that trusts its editors. For projects that must be
kept apart, give them a **worker pool**: an `exuvia executor` of their own,
which their nodes run on or not at all.

A pool is one trust domain. Projects in the same pool can read each other's
files and secrets on it, so give each group of people you want to keep apart
a pool of its own.

## Set it up

The operator starts a worker for each pool and names it to the hub. Each
pool needs an address and a token that nothing else uses:

```yaml
# compose.yaml, beside your hub's own settings
services:
  hub:
    environment:
      EXUVIA_EXECUTOR_POOLS: >-
        {"finance": {"url": "http://exec-finance:8080", "token_file": "/run/secrets/pool_finance"},
         "research": {"url": "http://exec-research:8080", "token_file": "/run/secrets/pool_research"}}
      # The projects with no pool share this one. Without it they can't run nodes.
      EXUVIA_EXECUTOR_URL: http://exec-shared:8080
      EXUVIA_EXECUTOR_TOKEN_FILE: /run/secrets/exec_shared
    secrets: [pool_finance, pool_research, exec_shared]
    networks: [default, finance, research, shared]

  exec-finance:
    image: ghcr.io/rlancer/exuvia:latest
    command: ["exuvia", "executor", "--host", "0.0.0.0", "--port", "8080"]
    environment:
      EXUVIA_EXECUTOR_POOL: finance
      EXUVIA_EXECUTOR_TOKEN_FILE: /run/secrets/pool_finance
    secrets: [pool_finance]
    networks: [finance]
  # exec-research and exec-shared: the same, each with its own token and
  # network. exec-shared has no EXUVIA_EXECUTOR_POOL.

networks: {finance: {}, research: {}, shared: {}}
secrets:
  pool_finance: {file: ./secrets/pool_finance}    # openssl rand -hex 32
  pool_research: {file: ./secrets/pool_research}
  exec_shared: {file: ./secrets/exec_shared}
```

A worker holds the state of its runs in memory, so run each as one task
(`replicas: 1`) and size it with `EXUVIA_MAX_PARALLEL`. On Swarm and
Kubernetes the settings are the same: one service per pool, its token given
to it and to the hub alone. A mistake in `EXUVIA_EXECUTOR_POOLS` stops the
hub as it starts, with the reason.

Then a hub admin opens **Admin → Isolation**, checks that each pool says
**Ready**, picks a project and a pool, and chooses **Isolate**. The API is
`GET /api/admin/isolation`, and `PUT` (`{"pool": "finance"}`) or `DELETE` on
`/api/admin/isolation/{project}`.

## What it guarantees

- **Every run is checked.** The hub looks the project's pool up at each
  attempt, whatever started it: a person, an agent, a schedule, a cascade, a
  retry or a backfill. An admin's change holds from the next attempt; one in
  progress ends where it is.
- **There is no fallback.** When the pool is down, does not answer to its
  name, or is no longer defined, the run fails and says which. Nothing runs
  elsewhere. Runs past the worker's `EXUVIA_MAX_PARALLEL` wait their turn.
- **Editors can't change it.** Nothing in a project names a pool. A node with
  `runs_on` is refused in an isolated project, since that hands the run to a
  person's machine. A copy made on the hub must run where the original must.
- **The worker checks too.** It refuses requests without its token, and
  those meant for another pool.
- **No node code on the hub.** Once a pool is defined, or a project needs
  one, no project's nodes run in the hub's container, where they could read
  its secrets and every project's data. Projects without a pool need
  `EXUVIA_EXECUTOR_URL`.
- **It shows.** Each run records where its last attempt ran, as `boundary`
  on `GET /api/runs/{id}`: `pool:<name>`, `executor` (the shared one),
  `server` (the hub's machine), `runner:<label>`, `database` for a query
  the hub ran itself, or `none` when no execution ran. A node's **Runs** tab
  names the pool, and the run's log starts with it.
- **Restores keep it.** A hub export carries the requirements. Restoring one
  only adds them: it never takes a project's away. A hub that does not
  define the pool refuses the project's runs.

## Where everything runs

| | Where |
|---|---|
| Nodes, Python and SQL, with their variables and inputs | the project's pool |
| [Packages](packages.md): installing them, and building the ones without a wheel | the pool, before the run that needs them |
| Adding a package, which works out its versions | the hub, from wheels alone: a package that would have to be built is refused there. Write it in `pyproject.toml` and the pool builds it |
| Queries of [hub database connections](hub.md#project-grants-for-secrets-and-databases) | the hub's reader process, which runs no project code. The login never reaches a pool |
| Uploaded [folder files](files.md) and [editable table](editable-tables.md) saves | stored and published on the hub with no user code running; upstream folder files stream on demand to the project's pool during a run |
| Compiling and publishing [views](views.md) | the hub, which bundles their source without running it; it runs in the reader's browser |
| Queries on stored outputs (the Data tab, views, the data API) | the hub, on the project's own outputs |

A worker keeps project code, installed packages and
[partitioned](partitioned-nodes.md) inputs on its disk between runs, and
node code can leave files and processes behind. All of it stays in the pool.

## What you still trust

- **The hub.** It holds every project's code, outputs and secrets, and sends
  each pool its own. Its admins and operator can move a project.
- **The boundary you deploy.** Exuvia decides which worker gets a run. What
  keeps the workers apart is the containers or machines you put them in:
  no shared volumes, process namespaces, users or container socket. Two
  workers side by side on one machine as the same user are not isolated.
- **The network.** Put each worker on a network with the hub alone, as
  above, use `https://` between machines, and block what node code should not
  reach, such as the cloud's instance metadata address and the hub's
  database. Give a worker no secret but its own token, which node code on it
  can read.
- **People at a shell.** `exuvia run` on the hub's machine runs nodes there,
  as whoever types it.
- **Archives.** A project downloaded and uploaded again is a new project,
  with no requirement until an admin sets one.

## Moving projects into pools

1. If projects ran on the hub itself until now, their code could read the
   hub's secrets. Rotate them: `EXUVIA_SECRETS_KEY`
   ([Environment](environment.md)), the sign-in and API secrets, and the
   database and bucket logins.
2. Start the workers, with `EXUVIA_EXECUTOR_URL` for the projects that need
   no pool. Set `EXUVIA_EXECUTOR_POOLS` and restart the hub. From then on no
   nodes run on it.
3. Isolate the projects in **Admin → Isolation**, and run a node in each. The
   run says which pool it was in.
4. Take `runs_on` out of the nodes of isolated projects.

**Changing a pool.** Before a pool passes to people who should not see what
its projects left, stop its worker, delete its disk and start it with a new
token. Do the same with the shared executor once a project moves off it to be
kept from the others.
