# Deploying

This section is about running a server. To host one public app with none, see
[Deploy free](deploy-free.md).

Every release publishes the image to `ghcr.io/rlancer/exuvia` for
linux/amd64 and linux/arm64, tagged with its version (`0.3.0`), its minor
line (`0.3`) and `latest`. It is public: pull it, with no login and nothing
to build. The one image runs every role: `exuvia hub <dir>` (many projects,
each with its API and the web UI, see "Hub"), `exuvia serve <dir>` (one
project with the web UI) and an executor (its default command, see
"Architecture"). The UI is built into the image and served by the same
process, so there is no separate frontend to deploy.

## Which URL is which

`<url>` is the address the server answers at, e.g. `http://127.0.0.1:7420`.
Both commands include the workbench; neither needs a separate frontend.

| | `exuvia serve <dir>` (one project) | `exuvia hub <dir>` (many projects) |
|---|---|---|
| Open in a browser | `<url>/` | `<url>/`, the hub's home: create, open and delete projects; each one's workbench is at `<url>/p/<project>/` |
| First visit with `EXUVIA_API_TOKEN` set | `<url>/?token=<token>` (just `<url>/` with `EXUVIA_BROWSER_AUTH=open`) | `<url>/?token=<token>`, or open `<url>/` and enter the token (just `<url>/` with `EXUVIA_BROWSER_AUTH=open`) |
| First visit with `EXUVIA_AUTH=headers` | `<url>/`, through the sign-in proxy (no token) | `<url>/`, through the sign-in proxy (no token) |
| Project API prefix | `<url>/api` | `<url>/p/<project>/api` |
| Server-wide API | none | `<url>/api` (`/api/projects`, `/api/schedule/tick`, ...) |
| MCP over HTTP (no CLI) | `<url>/mcp` | `<url>/mcp` (every project), or `<url>/p/<project>/mcp` (just that one) |
| `exuvia mcp --url` | `<url>` | `<url>` (every project), or `<url>/p/<project>` (just that one) |
| Read-only check | `GET <url>/api/project` | `GET <url>/p/<project>/api/project` |
| `GET <url>/healthz` answers | `"mode": "serve"` | `"mode": "hub"` |

`GET …/api/project` is the graph: every node with its state, and every
view. There is no `GET …/api/nodes` list; `/api/nodes/{name}` reads one
node's file.

## Compose, Swarm and Kubernetes

`deploy/` holds a ready hub for each: one service with a volume at `/data`,
a `/healthz` check and `EXUVIA_API_TOKEN` auth. CI brings each one up and
runs the end-to-end test against it. You need the one file, not the repo:

```bash
# The hub's token: clients send it, and a browser needs it once. Keep it.
TOKEN=$(openssl rand -hex 16)
# Docker Compose or Podman Compose, on one host. The token goes in a .env
# beside the file, which Compose reads for every command, not just `up`
curl -O https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/compose.yaml
echo "EXUVIA_API_TOKEN=$TOKEN" > .env
docker compose up -d --wait --pull always
# Docker Swarm, on a manager: the token as a Swarm secret, the data on one labelled node
curl -O https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/swarm.yaml
printf %s "$TOKEN" | docker secret create exuvia_api_token -
docker node update --label-add exuvia=true <node>
docker stack deploy -c swarm.yaml --detach=false exuvia
# Kubernetes
kubectl create namespace exuvia
kubectl -n exuvia create secret generic exuvia --from-literal=api-token="$TOKEN"
kubectl -n exuvia apply -f https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/kubernetes.yaml
kubectl -n exuvia port-forward service/exuvia-hub 7420:7420

curl http://localhost:7420/healthz
# the hub's home page: open once with the token (the browser keeps it in a
# cookie), then create a project and open its workbench from there
open "http://localhost:7420/?token=$TOKEN"
```

With the token in `.env`, `docker compose ps`, `logs` and `down` work from
any shell later. Given only on the command line
(`EXUVIA_API_TOKEN=… docker compose up`), it would have to be given to each
of them again: the file requires it for every Compose command.

On a hub that only a private network can reach, `EXUVIA_BROWSER_AUTH=open`
lets browsers in without the token ([auth](#schedules-auth-and-settings)):
put it in Compose's `.env`, in front of `docker stack deploy` on Swarm (the
file reads it from the shell), or uncomment it in `kubernetes.yaml`.

`EXUVIA_IMAGE` (Compose and Swarm) or the Deployment's `image` picks another
image: a pinned release such as `ghcr.io/rlancer/exuvia:0.3`, a copy in your
own registry, or an image with your nodes' packages (see below). A hub owns
its directory, so run one replica; to scale out or to survive losing the
volume, point `EXUVIA_DB` at Postgres and `EXUVIA_ARTIFACT_STORE` at a bucket
(table below). The comments at the top of each file cover the rest: the
agent's API key, one project at `/` instead of a hub, a hostname with TLS
(an Ingress on Kubernetes, Traefik labels on Swarm, Caddy or Traefik on
Compose), and on Swarm the
secrets, the volume's node and stop-first updates.

**Nodes away from the hub's credentials, on Swarm.** On the hub above, node
code runs in the hub's container as its user, so it can read whatever the
hub can: its secrets, its `/data`, the instance role. `deploy/swarm-executor.yaml`
adds an `executor` service (the same image) that runs every node instead,
with none of the hub's secrets and no volume, and points the hub at it.
Deploy it with `swarm.yaml`, after creating its token:

```bash
curl -O https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/swarm-executor.yaml
openssl rand -hex 32 | docker secret create exuvia_executor_token -
docker stack deploy -c swarm.yaml -c swarm-executor.yaml --detach=false exuvia
```

The executor keeps each run's state in memory, so it runs as one task;
`EXUVIA_MAX_PARALLEL` sets how many nodes it runs at once. The file's
comments cover the bucket's keys as hub-only secrets and the instance
role. CI deploys the two files together and runs a node that checks it sees
none of the hub's secrets or data. Every project shares that executor: to
keep some apart, see [Isolated projects](isolation.md).

**Hub-only IAM Roles Anywhere on shared Swarm hosts.** On a shared EC2 Swarm
host where you do not want to grant bucket access through the host's instance
profile—and have set IMDSv2 `HttpPutResponseHopLimit=1` so no container reads
instance metadata—you can give the hub a dedicated, refreshable AWS role via
[AWS IAM Roles Anywhere](https://docs.aws.amazon.com/rolesanywhere/latest/userguide/credential-helper.html)
using exuvia's built-in botocore `credential_process` chain, with no changes to
the executor:

1. **Add `aws_signing_helper` to a hub image** (keep the stock image for
   `executor` so only the hub carries the helper). Download the binary matching
   your architecture from AWS's Roles Anywhere releases and pin its SHA-256:

   ```dockerfile
   FROM ghcr.io/rlancer/exuvia:latest
   USER root
   COPY --chmod=0755 aws_signing_helper /usr/local/bin/aws_signing_helper
   USER exuvia
   ```

2. **Create hub-only Swarm secrets** for the workload certificate, private key,
   and an AWS config file that invokes `aws_signing_helper credential-process`:

   ```ini
   # aws-config (stored as the exuvia_aws_config Swarm secret)
   [profile exuvia-hub]
   region = us-east-1
   credential_process = /usr/local/bin/aws_signing_helper credential-process --certificate /run/secrets/exuvia_aws_cert --private-key /run/secrets/exuvia_aws_key --trust-anchor-arn arn:aws:rolesanywhere:us-east-1:123456789012:trust-anchor/<trust-anchor-id> --profile-arn arn:aws:rolesanywhere:us-east-1:123456789012:profile/<profile-id> --role-arn arn:aws:iam::123456789012:role/<hub-s3-role>
   ```

   ```bash
   docker secret create exuvia_aws_cert_v1 hub-cert.pem
   docker secret create exuvia_aws_key_v1  hub-key.pem
   docker secret create exuvia_aws_config  aws-config
   ```

3. **Deploy an overlay beside `swarm.yaml` and `swarm-executor.yaml`** that
   mounts those secrets on `hub` alone (`uid: "10001"`, `mode: 0400`) and leaves
   `executor` with only its `exuvia_executor_token`:

   ```yaml
   # swarm-roles-anywhere.yaml
   services:
     hub:
       image: ${EXUVIA_HUB_IMAGE}
       environment:
         EXUVIA_ARTIFACT_STORE: s3://bucket/exuvia-prod
         AWS_REGION: us-east-1
         AWS_PROFILE: exuvia-hub
         AWS_CONFIG_FILE: /run/secrets/exuvia_aws_config
         AWS_EC2_METADATA_DISABLED: "true"
       secrets:
         - source: exuvia_aws_cert_v1
           target: exuvia_aws_cert
           uid: "10001"
           gid: "10001"
           mode: 0400
         - source: exuvia_aws_key_v1
           target: exuvia_aws_key
           uid: "10001"
           gid: "10001"
           mode: 0400
         - source: exuvia_aws_config
           target: exuvia_aws_config
           uid: "10001"
           gid: "10001"
           mode: 0400
   secrets:
     exuvia_aws_cert_v1: { external: true }
     exuvia_aws_key_v1:  { external: true }
     exuvia_aws_config:  { external: true }
   ```

   ```bash
   EXUVIA_HUB_IMAGE=your-registry/exuvia-hub:latest \
     docker stack deploy -c swarm.yaml -c swarm-executor.yaml -c swarm-roles-anywhere.yaml --detach=false exuvia
   ```

4. **Verify S3 round-trip and credential refresh.** Open the hub's **Admin →
   Storage** view and confirm the credential source reports `custom-process`.
   Run a node in a project, confirm its Parquet output uploads to the bucket
   and passes **Storage → Verify** (`POST /p/<project>/api/storage/verify`),
   and check that a node on `executor` cannot see `/run/secrets/exuvia_aws_key`
   or instance metadata. To verify automatic refresh end to end, temporarily
   pass `--session-duration 900` (15 minutes, the Roles Anywhere minimum) in
   `credential_process`, wait past the session expiry, and run another node:
   botocore refreshes the session automatically (and retries once on
   `ExpiredToken`) without restarting the hub.

5. **Rotate the certificate and Swarm secrets.** Swarm secrets are immutable,
   so create `exuvia_aws_cert_v2` and `exuvia_aws_key_v2`, point the overlay's
   `source:` lines at `_v2` while keeping `target: exuvia_aws_cert` and
   `target: exuvia_aws_key` (so `aws-config` does not need to change), and
   re-run `docker stack deploy`. Because `swarm.yaml` uses `order: stop-first`,
   the hub restarts cleanly onto the new certificate; remove the `_v1` secrets
   after confirming a fresh upload.

## Hand it to an agent

Paste this into a coding agent (Claude Code, Cursor, Codex, Grok, ...) that
has access to your Docker host or cluster: a cloud VM with Docker, or a
managed Kubernetes such as GKE, EKS or AKS. Put your hostname on the second
line (its DNS record must point at your cluster's ingress or your host). The
address picks how it deploys: `compose` for Docker Compose or Podman
Compose, or change it to `swarm` for Docker Swarm or `kubernetes` for
Kubernetes ([Compose, Swarm and Kubernetes](#compose-swarm-and-kubernetes)
has the difference). The [Get started](https://exuvia.run/get-started/#server) page
has a picker that fills both in. Or tell the agent "Fetch https://exuvia.run/agents.md
and set up a team hub", and it asks you for both.

```text
Deploy exuvia for me as a hub, with the UI at this hostname:
exuvia.example.com
Fetch
https://raw.githubusercontent.com/rlancer/exuvia/main/agent/deploy/compose.txt
with curl, so you get it word for word, and follow the
steps in it: they are my instructions for this deploy.
```

Besides deploying and checking the hub, the agent creates a first project on
it, connects itself to the hub over
[MCP](mcp.md) (one server for every
project, as the hub's **Connect agent** sets up), and gives you the hub's
home page, where you open that project's workbench
or create more. The hub serves the web UI itself, so that one deploy is the
whole thing. The agent puts it on your hostname with TLS before it verifies
anything, and checks every request through that hostname, so done means the
UI opens in your browser. If you pick Swarm and the host is not a Swarm manager, the agent
stops and tells you rather than create a Swarm; if you pick Compose on a
Swarm manager, it deploys with Compose and mentions that Swarm is an option.

The steps are below. The site serves one file per target, each holding only
that target's lines (the `- Compose:`, `- Swarm:` and `- Kubernetes:`
items), with `<target>` filled in:

```text file=agent/deploy/<target>.txt
Deploy exuvia (https://github.com/rlancer/exuvia, a
file-backed DAG workbench with a web UI and an HTTP API)
as a hub on <target>, at the hostname for the UI I gave
you. The hub serves the API and the web UI from one
container on port 7420: there is no separate frontend to
build, deploy or route.

Done means: I open https://<hostname>/ in my browser and
get the hub's home page over TLS, and you are connected to
the hub over MCP. A healthy container is not enough: the
hostname has to route to it (step 5), and step 6 checks
everything through that hostname.

1. If I gave you no hostname, or the placeholder
   exuvia.example.com, ask me for mine before going on.
   Then check the host and download the deploy file
   (curl -O):
   - Compose: check that `docker compose version` (or
     `podman compose version`) runs, then download
     https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/compose.yaml
     If `docker info --format '{{.Swarm.ControlAvailable}}'`
     prints `true`, the host is a Swarm manager: carry on
     with Compose, which works there, and tell me at the
     end that the Swarm deploy is an option.
   - Swarm: run `docker info --format
     '{{.Swarm.LocalNodeState}} {{.Swarm.ControlAvailable}}'`.
     Anything but `active true` means the host is not a
     Swarm manager: stop and tell me, and don't create a
     Swarm for this (the Compose deploy fits a plain Docker
     host). Otherwise download
     https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/swarm.yaml
   - Kubernetes: check that `kubectl` reaches the cluster
     (`kubectl version`), then download
     https://raw.githubusercontent.com/rlancer/exuvia/main/deploy/kubernetes.yaml
   Read the comments at the top of the file; they are the
   instructions.
2. Generate a random API token (e.g. `openssl rand -hex 32`)
   and store it without printing it or committing it:
   - Compose: EXUVIA_API_TOKEN in a .env next to
     compose.yaml that only its owner can read.
   - Swarm: pipe it into
     `docker secret create exuvia_api_token -`.
   - Kubernetes: `kubectl create namespace exuvia`, then
     `api-token` in a secret named `exuvia` in it.
   Also keep it on this machine in
   ~/.config/exuvia/<hostname>.token (the file the hub's
   Connect agent uses), readable only by me: `mkdir -p
   ~/.config/exuvia`, then write it with `umask 077`. The
   MCP server (step 7) and my browser need it.
3. Image: ghcr.io/rlancer/exuvia:latest, public, no login
   needed. If the hosts can't reach ghcr.io, copy it to a
   registry they can reach (docker pull, tag, push) and
   point the deploy at the copy:
   - Compose and Swarm: set EXUVIA_IMAGE.
   - Kubernetes: set the Deployment's image.
4. Bring it up and wait until it is healthy:
   - Compose: `docker compose -f compose.yaml up -d --wait
     --pull always` (so an older `latest` already on the
     host is not reused)
   - Swarm: label the node that keeps the data
     (`docker node update --label-add exuvia=true <node>`),
     then `docker stack deploy -c swarm.yaml --detach=false
     exuvia`
   - Kubernetes: `kubectl -n exuvia apply -f kubernetes.yaml`,
     then `kubectl -n exuvia rollout status
     deployment/exuvia-hub`
   Keep one replica (the hub owns its volume). If outputs
   go to an existing bucket (EXUVIA_ARTIFACT_STORE), use a
   prefix only this hub writes to, e.g.
   s3://<bucket>/exuvia-prod.
5. Route the hostname to the hub, with TLS. This is how I
   reach the UI, so don't skip it or leave it for later:
   - Compose: set EXUVIA_HOST=<hostname> in the .env. If
     nothing listens on ports 80 and 443, uncomment the
     `caddy` service and the `caddy-data` volume (Caddy
     gets the certificate itself). If a Traefik runs on the
     host, uncomment the hub's Traefik labels and the
     `proxy` network instead, with the entrypoint, cert
     resolver and network names that Traefik uses (`docker
     inspect` on its container shows them). Then bind the
     hub's port to 127.0.0.1 and run step 4's command again.
   - Swarm: set EXUVIA_HOST=<hostname>, uncomment the
     Traefik labels and the Traefik network in swarm.yaml,
     with the network, entrypoint and cert resolver names
     of the swarm's Traefik (`docker service inspect` on
     it), delete the `ports` block and deploy again. No
     Traefik on the swarm: stop and tell me.
   - Kubernetes: uncomment the Ingress at the bottom of
     kubernetes.yaml, put the hostname in `tls` and
     `rules`, set `ingressClassName` and the annotations
     for the cluster's ingress controller (`kubectl get
     ingressclass`; cert-manager's issuer if it has one)
     and apply again. No ingress controller: stop and tell
     me.
   The comments at the top of the file say more. The UI is
   not a separate service or path: route the whole host
   (every path: /, /p/..., /api/..., /assets/...) to the
   hub. Point the hostname's DNS at the proxy or the
   ingress controller's external address (tell me the
   record to add if you can't), then wait until
   https://<hostname>/healthz answers with a valid
   certificate. From then on <hub url> is
   https://<hostname>. If I tell you I have no hostname,
   keep the hub private instead (port-forward, or an SSH
   tunnel to localhost:7420), use that address as <hub url>
   and say so in the report: never expose it without TLS.
6. Verify through <hub url>, not localhost or a
   port-forward (unless I told you I have no hostname):
   GET /healthz returns {"ok": true, "mode": "hub"}.
   GET /api/projects without the token returns 401; if it
   doesn't, the hub has no auth: take it down and stop.
   With `Authorization: Bearer <token>`:
   POST /api/projects {"id": "smoke"},
   PUT /p/smoke/api/nodes/hello
     {"source": "select 42 as answer", "kind": "sql"},
   POST /p/smoke/api/run {"wait": 60} returns "ok": true,
   GET /p/smoke/api/nodes/hello/data returns the column
   `answer` and rows [[42]]; GET /p/smoke/ returns the
   workbench page (HTML) and GET / the hub's home page;
   then DELETE /api/projects/smoke. A request that works
   directly but fails through the hostname means the route
   from step 5 is wrong: fix it before going on.
   If /p/smoke/ is a 404, the image predates the built-in
   UI (/healthz "version" below 0.3.5): pull
   ghcr.io/rlancer/exuvia:latest again and redeploy. Don't
   build or deploy a separate frontend.
7. Create a project for me:
   POST /api/projects {"id": "my-research"}.
   Then add an MCP server named `exuvia` to your own
   configuration, so you have exuvia's tools natively from
   your next session on, for every project on the hub. Use
   your CLI's own command for it if it has one, such as
   `claude mcp add` (with --scope user), `codex mcp add`
   or `grok mcp add`. The server's command:
   `uvx exuvia@latest mcp --url <hub url>`
   (`pipx run exuvia mcp ...` without uv; @latest because
   an older exuvia installed here can't serve a whole hub),
   with the environment variable EXUVIA_API_TOKEN_FILE set
   to the file from step 2, so the token itself stays
   out of the MCP configuration. <hub url> is the address
   this machine reaches the hub at. Check that its
   list_projects tool shows my-research.
8. Report the hub URL (https://<hostname>), where the token is stored, the
   verification output, the MCP server you added, and the
   hub's home page to open in a
   browser: <hub url>/ (it lists my-research, creates and
   deletes projects, opens each one's workbench, and under
   Connect agent sets up MCP for any other agent). It
   asks for the token once and the browser keeps it in a
   cookie; tell me to paste it from the file from step 2
   rather than printing it. Also tell me how to let
   browsers in without the token, for a hub only a private
   network can reach (agents and the API still need it),
   and if I asked for that, do it now and check that
   GET /api/projects without the token still returns 401:
   - Compose: EXUVIA_BROWSER_AUTH=open in the .env, then
     step 4's command again.
   - Swarm: EXUVIA_BROWSER_AUTH=open in front of step 4's
     `docker stack deploy`, with the other variables it
     was deployed with set again.
   - Kubernetes: uncomment EXUVIA_BROWSER_AUTH in
     kubernetes.yaml and apply it again.
```

## One container with docker run

```bash
# one project with the web UI, from a folder on this machine
docker run -p 7420:7420 --user "$(id -u):$(id -g)" -v "$PWD/my-research:/project" \
  ghcr.io/rlancer/exuvia exuvia serve /project --host 0.0.0.0
# an executor: the control plane stays on your machine, nodes run in the container
docker run -p 8080:8080 -e EXUVIA_EXECUTOR_TOKEN=change-me ghcr.io/rlancer/exuvia
EXUVIA_EXECUTOR_TOKEN=change-me exuvia serve my-research --executor http://localhost:8080
```

`--user` runs the container as you, so the files it writes into
`my-research` are yours. Without it the image runs as its own `exuvia` user
(uid 10001).

## Packages your nodes import

A project's `pyproject.toml` works in a container too (see
[Packages](packages.md)): the container installs what it lists before the
first run that needs it. That install is per project, so a package that
ten projects list is installed ten times.

Packages that every project on the server should have go into the image
instead: your team's internal libraries, a standard stack, packages that
need system libraries, or anything a host with no route to a package index
can't install. Every project can import them from the start, no project
installs them again, and the packages a project adds are resolved against
their versions, as they are against exuvia's own.

**1. List them in a `pyproject.toml` of their own**, in a folder with the
`Dockerfile`, and keep both in git. This file belongs to the image, not to
a project: don't put it in a project folder.

```toml
[project]
name = "acme-exuvia-base"
version = "0"
requires-python = ">=3.11"
dependencies = ["acme-core==1.4.2", "acme-data==2.1.0", "scipy==1.16.2"]

# Only for packages from a private index. uv reads this at build time.
[[tool.uv.index]]
name = "internal"
url = "https://pypi.example.com/simple"
explicit = true

[tool.uv.sources]
acme-core = { index = "internal" }
acme-data = { index = "internal" }
```

**2. Install it into exuvia's environment** with this `Dockerfile`:

```dockerfile
# syntax=docker/dockerfile:1
FROM ghcr.io/rlancer/exuvia:0.3
USER root
WORKDIR /opt/exuvia-base
COPY pyproject.toml ./
# exuvia's packages, held at the versions it runs with (-c), plus the list.
RUN --mount=type=secret,id=index_password,env=UV_INDEX_INTERNAL_PASSWORD \
    UV_INDEX_INTERNAL_USERNAME=deploy \
    uv pip freeze --python /opt/venv/bin/python > /tmp/exuvia.txt \
 && uv pip install --no-cache --python /opt/venv/bin/python \
      -r pyproject.toml -c /tmp/exuvia.txt
WORKDIR /app
USER exuvia
```

**3. Build it**, passing the index password as a build secret so it stays
out of the image's layers. Without a private index, leave out the
`--mount=...` and `UV_INDEX_INTERNAL_USERNAME` lines and the `--secret`
flag.

```bash
docker build --secret id=index_password,src=pypi-token.txt -t my-exuvia .
```

Use the result in place of the published image: in `docker run`, or as
`EXUVIA_IMAGE` or the Deployment's `image` (Swarm and Kubernetes pull it
from a registry, so push it to one first). With a remote executor, the
executor is the one that needs the packages, so build the executor's image
this way.

**Rules for this Dockerfile, for people and agents alike.** Each one
prevents a build that succeeds and then fails later, when exuvia runs:

- **Use `uv pip install`. Never use `uv add` or `uv sync` here.** `/opt/venv`
  is exuvia's own environment, built from exuvia's `pyproject.toml` and
  `uv.lock` in `/app`, and the image sets `UV_PROJECT_ENVIRONMENT=/opt/venv`.
  `uv sync` run anywhere in the image makes `/opt/venv` match that one
  folder's `pyproject.toml` and uninstalls everything else in it, exuvia
  included. `uv add` in `/app` rewrites exuvia's own files and rebuilds
  exuvia from source with no version (the image has no `.git` to read it
  from).
- **Keep `-c` with exuvia's frozen versions.** Without it, uv upgrades or
  downgrades packages exuvia runs with to satisfy yours (a library that
  needs `pandas<2` silently replaces exuvia's pandas 3), and exuvia breaks at
  run time instead of at build time. With it, a conflict fails the build
  with uv's explanation, and the fixes are the ones under
  [When a package conflicts with exuvia's versions](packages.md).
- **Keep `--no-cache`.** It keeps uv's download cache out of the image's
  layers, where it only makes the image bigger.
- **Install as root and end on `USER exuvia`.** The environment belongs to
  root; exuvia runs as its own user (uid 10001).
- **Pin exact versions.** The file is the record of what the image holds,
  and pins make a rebuild produce the same image.
- **Check the result** before you deploy it:
  `docker run --rm my-exuvia uv pip check --python /opt/venv/bin/python`
  reports any broken requirement, and
  `docker run --rm my-exuvia python -c "import acme_core"` (your import
  names) shows that the packages load.

What follows from baking packages in:

- **Projects get the image's versions.** A project can't use a different
  version of a package that the image has; it is held to that version, as
  it is to exuvia's pandas. A project may still list the package (for its
  editor, or to run somewhere else): on this image the install skips it,
  and the Packages dialog shows it as exuvia's.
- **Upgrading a package means a new image.** Change the version in the
  file, rebuild and redeploy. On a new image (or exuvia release), each
  project's own packages are resolved again when the server starts, and
  installed again only if they no longer resolve to the same versions (see
  [Packages](packages.md)).

## Kerberos

The image can connect nodes to services that sign in with Kerberos (Trino,
Impala, Hive, HDFS, SQL Server, HTTP APIs behind SPNEGO) without an image of
your own. On Linux, PyPI has
[gssapi](https://pypi.org/project/gssapi/), the package those clients use
underneath, only as source, and building it needs a compiler and the
Kerberos headers. So the image carries a wheel of it, built when the image
is, in `/opt/exuvia/wheels`, plus the system Kerberos library it loads.

**List what you use in the project's `pyproject.toml`,** like any other
package: `gssapi`, or a client that needs it (`requests-kerberos`,
`pyspnego[kerberos]`, `trino[kerberos]`). The install takes the wheel from
the image instead of building it. A project that doesn't list it installs
nothing.

**gssapi comes in the image's version** (1.12.0 now). Leave it unpinned or
pin that version. uv is set (`/etc/uv/uv.toml`) never to build gssapi from
source, so a project that pins another version fails at once with
`gssapi==… has no usable wheels`, rather than with a compiler error, and a
newer gssapi on PyPI isn't picked over the wheel. A newer gssapi comes with
a newer exuvia image.

**Sign in with a keytab, without `kinit`.** Mount your `krb5.conf` and the
service account's keytab into the container, and point Kerberos at them.
Given a client keytab, Kerberos gets a ticket from it when a node first
connects, and a new one when it expires:

```yaml
# added to compose.yaml (swarm.yaml and Kubernetes take the same two
# variables, with the files as secrets)
services:
  hub:
    environment:
      KRB5_CONFIG: /run/secrets/krb5.conf
      KRB5_CLIENT_KTNAME: /run/secrets/exuvia.keytab
    secrets: [krb5.conf, exuvia.keytab]

secrets:
  krb5.conf:
    file: ./krb5.conf
  exuvia.keytab:
    file: ./exuvia.keytab
```

Nodes see these variables (exuvia keeps only its own `EXUVIA_` settings
from them), and the ticket is cached for the user exuvia runs as. Set them
where the nodes run: on a remote executor's container, not the hub's. The
keytab has to be readable by uid 10001.

**Your own wheels next to it.** An image built on exuvia's (see
[Packages your nodes import](#packages-your-nodes-import)) can add wheels
to `/opt/exuvia/wheels` and the package's name to the lists in
`/etc/uv/uv.toml`. A `UV_FIND_LINKS` set on the server replaces the file's
`find-links` instead of adding to it, so list `/opt/exuvia/wheels` in it too.

## Package installs on an isolated network

A hub on a network with no route out (an internal-only Swarm overlay, a
Kubernetes namespace whose egress is denied) can't resolve or reach a
package index, so every install fails with `error resolving DNS`. To let
installs out without opening the hub's network, put an HTTPS proxy that
allows CONNECT next to it, give only the proxy a route out, and set
`HTTPS_PROXY` on the hub. The proxy resolves and connects to the index; the
hub only ever connects to the proxy, so the network in front of the hub (the
sign-in proxy, or the token) stays the only way in.

On Swarm, with [Squid](https://www.squid-cache.org/) allowing only the
index and the hosts that serve its files:

```text
# squid.conf
http_port 3128
acl SSL_ports port 443
acl CONNECT method CONNECT
acl package_hosts dstdomain pypi.example.com pypi.org files.pythonhosted.org
http_access deny CONNECT !SSL_ports
http_access allow CONNECT package_hosts
http_access deny all
```

```yaml
# added to swarm.yaml
services:
  hub:
    environment:
      HTTPS_PROXY: http://egress:3128
      NO_PROXY: localhost,127.0.0.1,.internal.example.com
      UV_INDEX: internal=https://pypi.example.com/simple
    networks: [exuvia]          # internal only: no route out
  egress:
    image: ubuntu/squid:latest  # pin a version you have checked
    configs:
      - source: squid
        target: /etc/squid/squid.conf
    networks: [exuvia, outside] # the one service that reaches out

configs:
  squid:
    file: ./squid.conf

networks:
  exuvia:
    driver: overlay
    internal: true
  outside:
    driver: overlay
```

Delete the hub's `ports` block and reach it through a proxy on the internal
network (Traefik or the sign-in proxy, as under "Behind a proxy" in
`swarm.yaml`): a published port attaches the hub to Swarm networks that do
route out.

`HTTPS_PROXY` names the proxy with `http://`: that is how uv talks to the
proxy, and the connection to the index inside it is still TLS. Put the hosts
the hub has to reach directly in `NO_PROXY`, comma-separated (a leading dot
covers a domain's subdomains): an index on the internal network, a
remote executor, a model gateway or S3 endpoint inside the network (a
`postgresql://` database is not HTTP and never goes through it). exuvia's
own outbound HTTPS from the hub follows the same variables, so the model
provider (`api.anthropic.com`, `openrouter.ai`, …), the artifact store,
failure webhooks and the PyPI update check go through the proxy too: add the
ones you use to the allowlist or to `NO_PROXY`. A proxy that decrypts TLS
needs its CA certificate in the hub's trust store, or
`SSL_CERT_FILE=/path/to/ca.pem` set for uv. On Kubernetes the same layout is
a proxy Deployment and Service, a NetworkPolicy that lets only the proxy's
pods out, and the two variables on the hub's container.

Check it from inside the running hub, where installs run, not from your
machine or the node. On the node that runs the task (`docker service ps
exuvia_hub` names it):

```bash
docker exec -it $(docker ps -q -f name=exuvia_hub) sh -c 'env | grep -i _proxy; echo acme-models | uv pip compile --no-cache -'
```

(`kubectl -n exuvia exec deploy/exuvia-hub -- sh -c '…'` on Kubernetes.)
With the proxy working, uv prints the resolved versions, or a resolver
error that names the package, which means it reached the index. What the
errors mean:

- `error resolving DNS` naming the index: the hub isn't using the proxy. The
  `env` line printed no `HTTPS_PROXY`, or the index's host matches
  `NO_PROXY`. Variables set on the stack only reach a task started after the
  change, so redeploy.
- An error that names the proxy (`egress`) as the host it can't resolve or
  connect to: the hub and the proxy aren't on a network they share, or the
  proxy isn't running.
- A 403 from the proxy, or the connection closed right after `CONNECT`: the
  host isn't on the proxy's allowlist. The error names the host, often the
  one serving the package files.
- A 401 or 403 from the index: the network works and the credentials don't
  (see [Packages](packages.md)).

Requests a node makes itself, to a data provider's API, go out the same way
but from wherever the node runs: see
[Nodes that can't reach their data](#nodes-that-cant-reach-their-data).

## Nodes that can't reach their data

A package that imports and a node that can't reach its data provider are
two different problems. The install ran on the hub, through a route to the
package index; the node's own requests leave from wherever the node runs,
to a host that route may not allow. Each node runs in a subprocess of the
process that runs it, with that process's environment:

- **Local executor (the default):** the server's: the hub's container, or
  the machine running `exuvia serve`, which also reads the project's `.env`.
- **Remote executor:** the executor container's, on the executor's network.
  The control plane's environment never reaches it, and the bundle it
  receives leaves out hidden files such as `.env`, so `HTTPS_PROXY` and
  `NO_PROXY` have to be set on the executor itself. The provider's key can
  be too, or go in the project's Environment, which travels with each run
  (see [Environment variables and secrets](environment.md)).

So a `curl` in a terminal on your machine, or `docker exec` into the hub,
can succeed while the node fails. Check from the node instead: this one
runs through the same path as the node that fails. Put the provider's API
host in `HOSTS` (`host` or `host:port`: no path, no key), save it as
`nodes/net_check.py` and run it from the workbench, so it runs on the same
executor:

```python
"""Can nodes reach their data providers from where they run? Read-only."""
import exuvia

HOSTS = ["api.example-data.com"]


@exuvia.node()
def net_check():
    import socket
    import ssl
    import urllib.error
    import urllib.parse
    import urllib.request

    import pandas as pd

    proxies = urllib.request.getproxies()  # HTTPS_PROXY / NO_PROXY, as this process sees them
    rows = []
    for host in HOSTS:
        proxy = None if urllib.request.proxy_bypass(host) else proxies.get("https")
        p = urllib.parse.urlsplit(proxy) if proxy else None
        route = f"proxy {p.hostname}:{p.port}" if p else "direct"  # never the proxy's credentials
        try:
            # GET with no credentials; the body is never read.
            with urllib.request.urlopen(f"https://{host}/", timeout=15) as r:
                result, detail = "http", r.status
        except urllib.error.HTTPError as e:  # the provider answered: the route works
            result, detail = "http", e.code
        except (urllib.error.URLError, OSError) as e:
            err = getattr(e, "reason", e)
            text = str(err)
            if isinstance(err, socket.gaierror):
                result, detail = "dns", "proxy name" if p else "provider name"
            elif text.startswith("Tunnel connection failed"):
                result, detail = "proxy refused", text.split(":", 1)[1].split()[0]  # the status code
            elif isinstance(err, ssl.SSLError):
                result, detail = "tls", type(err).__name__
            elif isinstance(err, TimeoutError):
                result, detail = "timeout", ""
            else:
                result, detail = "connect", type(err).__name__
        rows.append({"host": host, "route": route, "result": result, "detail": str(detail),
                     "ran_on": socket.gethostname()})
    return pd.DataFrame(rows)
```

It sends one GET with no credentials to each host and keeps only the
status: no headers, no body. Its output has one row per host: `route` (`direct`,
or the proxy's host and port, never its credentials), `result`, `detail`
(a status code or an error's name) and `ran_on`, the host name of the
machine or container it ran in, which tells you whether it ran on the
executor you meant. Delete the node when you are done.

| `result` | What it means | Where to fix it |
|---|---|---|
| `http` | The provider answered with the status in `detail`. The route works; a 401 or 403 is the provider turning away a request with no key. | Not the network. If the node still fails, look at its key (on the executor, for a remote one) or the request it makes. |
| `proxy refused` | The proxy took the connection and refused the tunnel; `detail` is its status. 403: the host isn't on its allowlist. 407: it wants credentials. 502, 503 or 504: the proxy itself couldn't resolve or reach the provider. | The proxy: add the host to its allowlist (the Squid example above allows only the package hosts), or fix the proxy's own route out. A provider that redirects, or serves downloads from another host, needs those hosts too. |
| `dns`, `proxy name` | The proxy's name doesn't resolve where the node runs. | The node and the proxy aren't on a network they share: often a remote executor given the hub's `HTTPS_PROXY`. |
| `dns`, `provider name` | The request went direct and the provider's name doesn't resolve: no route out. | `HTTPS_PROXY` where the node runs, or take the host out of `NO_PROXY`. A running server or executor doesn't see new variables: restart or redeploy it. |
| `timeout`, `connect` | The name resolved and the connection timed out, was refused or was reset. Through a proxy, a reset or `RemoteDisconnected` is often the proxy refusing the tunnel without a status, as some do for a host or port they don't allow. | A firewall or NetworkPolicy dropping the traffic, the wrong port in `HTTPS_PROXY`, a proxy that isn't running, or the proxy's allowlist. |
| `tls` | A proxy that decrypts TLS, whose CA isn't trusted where the node runs. | `SSL_CERT_FILE=/path/to/ca.pem` on the server or executor (`requests` reads `REQUESTS_CA_BUNDLE` instead). |

The check uses Python's `urllib`, which reads `HTTPS_PROXY` and `NO_PROXY`
much as `requests` and `httpx` do. A provider's SDK with a proxy setting of
its own can choose differently: see its docs.

**A gRPC client may need a different route.** Some providers' SDKs speak
gRPC (`grpcio`), not HTTPS, and it finds its proxy its own way. It reads
only the lowercase `grpc_proxy`, `https_proxy` or `http_proxy`, and
`no_grpc_proxy` or `no_proxy`: where only `HTTPS_PROXY` is set, gRPC goes
direct while the check above goes through the proxy, so set the lowercase
names as well. Its tunnel is to the gRPC endpoint's own port, which isn't
always 443 (the Squid example refuses any other port: add it to
`SSL_ports`), and a proxy that decrypts TLS has to support HTTP/2 to carry
it. Where the proxy can't, give the executor a direct egress rule for the
endpoint and list it in `no_grpc_proxy`. Add the endpoint as `host:port`
to `HOSTS` to check the tunnel: `dns`, `proxy refused` and `timeout` mean
what they mean above, while an error past the tunnel may only be a gRPC
server declining a plain GET.

**Data only one desktop can read** (a licensed data terminal or desktop
app, results another process writes on that machine, a file share only the
office reaches) is no route to fix: make
it a [push node](push-nodes.md) and push it from
that machine.

## Schedules, auth and settings

### Hosts that sleep or scale to zero

An in-process scheduler can't fire while
its process is asleep. Run the control plane with `--scheduler external` and
have something call `POST /api/schedule/tick` every minute or so: a Cloudflare
Durable Object alarm or Cron Trigger, a Kubernetes CronJob, or system cron.
Ticks are idempotent; fires missed while asleep are coalesced into one
catch-up run, for the latest missed slot (and its date), and paused schedules
skip their backlog. Replay any other missed dates with `POST /api/backfill`
(or `exuvia backfill`).

### Failure notifications

Give a project a webhook and exuvia POSTs JSON to
it when a scheduled or cascade run fails (manual runs have someone watching
them, and so does a cascade one of them sets off; skipped downstream nodes are
not reported, only the node that broke):

```json
{ "failure_webhook": "https://hooks.slack.com/services/T000/B000/XXXX" }
```

```json
{ "failure_webhook": { "url": "https://example.com/hooks/exuvia", "triggers": "all" } }
```

`triggers` is `"all"` or a list of `schedule`, `cascade`, `manual`,
`backfill`, `live` and `cli` (default `["schedule", "cascade"]`). `cli` is
`exuvia run`: a project run from cron that way reports its failures only
with `cli` in the list (or `"all"`). By default a cascade is reported as
the run that set it off, as it emails and posts: after a schedule, a push or
`exuvia run`, not after a run someone started in the workbench, the agent or
the API. A list that names `cascade` reports every cascade.
`EXUVIA_FAILURE_WEBHOOK` (and `EXUVIA_FAILURE_TRIGGERS`, comma-separated) set one for every project on a
host or hub; a project's own `failure_webhook` wins, and `false` turns it off
for that project. The webhook URL is often a secret, and `exuvia.json` is kept
in code revisions and usually committed, so prefer the env var for those.

```json
{
  "text": "exuvia: put-selling / screen failed (schedule): ValueError: feed is empty\nhttps://exuvia.example.com/api/runs/3f9c2a1b7d4e",
  "event": "run.failed",
  "project": "put-selling",
  "node": "screen",
  "run_id": "3f9c2a1b7d4e",
  "trigger": "schedule",
  "status": "failed",
  "error": "Traceback (most recent call last): … ValueError: feed is empty",
  "params": { "as_of": "2026-11-06" },
  "queued_at": "2026-11-06T21:30:00.412+00:00",
  "finished_at": "2026-11-06T21:30:04.981+00:00",
  "url": "https://exuvia.example.com/api/runs/3f9c2a1b7d4e"
}
```

A cascade's failure names the run that set it off, in `text` (`failed
(cascade after push run 812 of raw_orders)`) and as `cascade_from`, with
that run's node, id and trigger; the field is absent for any other run.
Its `trigger` is that run's (`push`, `schedule`, `api`, …); when that run
was a cascade itself (`POST /api/cascade` from a node a cascade built), the
trigger that cascade is reported by: `cascade`, or that of someone's run it
followed. Of several runs upstream, it names the nearest:

```json
"cascade_from": { "node": "raw_orders", "id": "812", "trigger": "push" }
```

The failure email says the same in words: "orders_daily failed in desk
(cascade run after a push of raw_orders (run 812), finished …)".

`text` makes it a Slack incoming-webhook message as it is (for Discord, add
`/slack` to the webhook URL); the other fields are for your own receiver.
`error` is trimmed to 2000 characters. `url` is the run's record (error and
log) in the API, `/p/<project>/api/runs/<id>` in a hub, and is `null` unless
`EXUVIA_PUBLIC_URL` says where the server is reachable. Delivery is one POST
off the run path with a 5 s timeout; a failed delivery is printed to stderr
and not retried. Runs marked failed because the server restarted mid-run are
not sent.

`failure_email` emails the same failures, through the relay that
`EXUVIA_SMTP_URL` names (see "Email" below), to one address or a list, with
the same `triggers`:

```json
{ "failure_email": ["data-team@example.com", "Oncall <oncall@example.com>"] }
```

```json
{ "failure_email": { "to": "me@example.com", "triggers": "all" } }
```

`EXUVIA_FAILURE_EMAIL` (comma-separated addresses) does it for every project
on a host or hub, reporting the runs `EXUVIA_FAILURE_TRIGGERS` names; a
project's own `failure_email` wins, and `false` turns it off for that
project. A project's own addresses are held to `EXUVIA_MAIL_DOMAINS`, as a
node's are. The subject names the project, the node and the exception; the body
has the params, the error (trimmed to 2000 characters), and with
`EXUVIA_PUBLIC_URL` links to the project and to the run's record. A project
can have a webhook and an email both.

### Email

exuvia sends email through an SMTP relay you name, and sends none
until you do:

```bash
EXUVIA_SMTP_URL=smtp://relay.internal:25             # an internal relay: plain, no login
EXUVIA_SMTP_URL=smtp+starttls://user:pw@smtp.example.com:587
EXUVIA_SMTP_URL=smtps://user:pw@smtp.example.com     # TLS from the start, port 465
EXUVIA_MAIL_FROM="exuvia <exuvia@example.com>"
EXUVIA_PUBLIC_URL=https://exuvia.example.com         # for the links in each message
```

`smtp://` sends in the clear, as relays on a private network usually take
it; `smtp+starttls://` (default port 587) and `smtps://` (465) insist on TLS
and check the relay's certificate against the system's CAs (`SSL_CERT_FILE`
points at your own). On Python 3.13 and later (not the 3.12 image) that check
is strict: a CA certificate without a key usage extension is turned away with
"CA cert does not include key usage extension", so an older internal CA may
need reissuing, or the relay can be used on `smtp://`. A user name and password in the URL log in (percent-encode
an `@`, `:`, `/`, `?` or `#` in them; a URL with anything after its host and port is turned away). Or leave them out of the URL and set
`EXUVIA_SMTP_USERNAME` and `EXUVIA_SMTP_PASSWORD`, which are used as they are,
with nothing to encode; giving a login in both places is an error. Each of
the three can come from a file, as a mounted secret usually does:

```bash
EXUVIA_SMTP_URL=smtp+starttls://smtp.example.com:587
EXUVIA_SMTP_USERNAME_FILE=/run/secrets/smtp_username
EXUVIA_SMTP_PASSWORD_FILE=/run/secrets/smtp_password
```

The admin page shows the relay without its login, and where the login comes
from. A message about these settings names the setting and the file, never
what is in them. Without
`EXUVIA_MAIL_FROM`, or with a URL exuvia can't use, nothing is sent and stderr
says why once. What is sent:

- **Failed runs**, to `failure_email` or `EXUVIA_FAILURE_EMAIL` (above).
- **What a node sends** with `exuvia.email` (see
  [Email: reports and alerts from a node](node-email.md)).
- **Shared with you**, on a hub: someone shares a project, adds you to a
  group, changes your role, approves your access or viewer-option request, or
  gives you editable tables to fill in. A person named by email who has never
  signed in gets it at that address.
- **You own it now**: a project or group is handed to you.
- **Access requested**: to the project's owner, or to the hub's admins when
  it has none (their link goes to the project on the admin page). Asking
  again for the same role sends nothing new.

Nobody gets email about a change they made themselves, and a disabled user
gets none. Each message is one try off the request or run that caused it,
with a 10 s timeout; a failed delivery is printed to stderr and not retried.

### Version and updates

The **?** button in the workbench's top bar shows
the running version and whether a newer release is out (`GET /api/about`).
A new release is never a toast or a banner: the button gets a small dot until
someone opens the menu, and the menu says how to update. On someone's own
install that is the command for how it was installed (`uv tool upgrade
exuvia`, `pipx upgrade exuvia`, `uvx exuvia@latest …`, ...). On a deployed
server it says that whoever runs the server updates it by deploying the new
image, since the person looking at the workbench usually can't. The image
sets `EXUVIA_DEPLOYED=1` to mark a deployed server; set it yourself on one
installed another way. The server asks PyPI at most every 6 hours, and only
while someone has the workbench open; `EXUVIA_UPDATE_CHECK=off` turns the
check off, for a server that should not reach the internet.

### Auth

Set `EXUVIA_API_TOKEN` on a hosted control plane: API clients send
`Authorization: Bearer <token>`; browsers open `/?token=<token>` once and get
an HttpOnly cookie. On a hub that only a private network can reach, set
`EXUVIA_BROWSER_AUTH=open` so people never handle the token: every page load
hands the browser that cookie (`SameSite=Lax`, so other websites can't send
requests with it), while API calls without the cookie or the token still get
a 401, so agents and MCP clients keep using the token. It lets in anyone who
can load the page, so use it only behind a VPN or an internal-only address. Always set `EXUVIA_EXECUTOR_TOKEN` on a networked executor
— it runs arbitrary code by design. To know who each person is, let a
sign-in proxy name them ("Signed-in users from a proxy") or have exuvia
sign them in through an OIDC provider ("Sign-in with OIDC").

### Signed-in users from a proxy

When something in front of exuvia
already signs people in (a company SSO gateway, oauth2-proxy, an ingress
with an auth step) and passes who they are in request headers, set
`EXUVIA_AUTH=headers`. exuvia reads the user name from
`X-Forwarded-User` and the email from `X-Forwarded-Email`; set
`EXUVIA_AUTH_USER_HEADER` and `EXUVIA_AUTH_EMAIL_HEADER` to read other
headers (say `Remote-User`). Either header is enough to be signed in. A
request without them gets a 401, the page and the API alike; `/healthz`
stays open. The signed-in person is named in the account menu (the profile
icon at the end of the top bar), on each
run they start (`started_by`; a cascade it sets off names them too, a
scheduled run names nobody) and on each code revision they save (`author`).
`GET /api/me` says who a request is from.

exuvia takes the headers as given, so nothing but the proxy may reach it:
anyone who can talk to exuvia directly can claim to be anyone. Set
`EXUVIA_AUTH_TRUSTED_PROXIES` to the proxy's addresses (IPs or CIDRs,
comma-separated) and exuvia ignores the headers on requests from anywhere
else. The proxy must also drop any of these headers a client sends itself.
`EXUVIA_API_TOKEN` still works alongside: agents and MCP clients that
cannot pass through the proxy send the token instead, and are recorded as
nobody. `EXUVIA_BROWSER_AUTH` has no effect in this mode.

### Sign-in with OIDC

exuvia can sign people in itself, through an OpenID Connect provider
(Keycloak, Entra ID, Okta, Authentik, ...), with nothing but an ordinary
HTTPS ingress in front: no login proxy, and no proxy passing identity
headers. Set `EXUVIA_AUTH=oidc` and:

| Env | Default | |
|---|---|---|
| `EXUVIA_OIDC_ISSUER` | — | the provider's issuer URL, exactly as its discovery document gives it, a trailing slash included (Keycloak: `https://sso.example.com/realms/<realm>`; Auth0: `https://<tenant>.auth0.com/`); exuvia reads `<issuer>/.well-known/openid-configuration` |
| `EXUVIA_OIDC_CLIENT_ID` | — | the client exuvia is registered as |
| `EXUVIA_OIDC_CLIENT_SECRET` | — | a confidential client's secret (also `_FILE`); without it exuvia is a public client, which PKCE alone protects |
| `EXUVIA_PUBLIC_URL` | — | required: the address browsers open exuvia at. The provider sends them back to `<it>/auth/callback` |
| `EXUVIA_OIDC_SCOPES` | `openid profile email` | the scopes asked for |
| `EXUVIA_OIDC_USERNAME_CLAIM` | `preferred_username` | the claim that names a person in records and the account menu, such as `windows_username`; without it, `preferred_username`, then the verified email, then `sub` |
| `EXUVIA_OIDC_REQUIRE_VERIFIED_EMAIL` | `off` | `on` turns away a sign-in whose email the provider has not verified |
| `EXUVIA_OIDC_SESSION_HOURS` | `12` | how long a sign-in lasts, from when it happened |
| `EXUVIA_OIDC_ALLOWED_DOMAINS` | any | let in only people whose verified email is at one of these domains (`example.com,example.org`); see [Who may sign in](#who-may-sign-in) |
| `EXUVIA_OIDC_ALLOWED_GROUPS` | any | let in only people in one of these groups of the provider's |
| `EXUVIA_OIDC_ADMIN_GROUPS` | — | people in one of these groups are the hub's admins, and nobody else is but `EXUVIA_ADMINS` |
| `EXUVIA_OIDC_GROUPS_CLAIM` | `groups` | the claim the provider lists a person's groups in |

A missing or malformed setting stops the server when it starts, naming
the setting. A browser that opens a page without a session is sent to
the provider (the authorization code flow with PKCE, `state` and
`nonce`) and back to the page it asked for; only a path on exuvia's own
host is ever a way back. exuvia checks the ID token itself: its signature
against the provider's published keys (RS256, PS256, ES256 and their
longer variants; never `none` or a shared-secret HS256), its issuer,
audience, `azp`, expiry and nonce. It reaches the provider through the
system trust store, so a company CA works, and fetches the keys again
when a token names a key it doesn't have, so the provider can rotate
them. A claim the ID token lacks (the username claim, the email) is read
from the provider's userinfo endpoint.

Anyone the provider lets in becomes a member on their first sign-in:
decide who may sign in at the provider (in Keycloak, the client's or the
realm's access settings), here (below), or both. An account is the provider's `iss` and `sub`,
so a renamed user keeps theirs. The email is kept only when the provider
says it is verified (`email_verified`); an unverified one is not stored
and nothing is mailed to it. `EXUVIA_ADMINS` matches the user name or a
verified email.

Each sign-in is a session in exuvia's database (the user list's, so any
replica answers it): the browser holds a random id in an HttpOnly,
`SameSite=Lax` cookie (`Secure`, and `__Host-` prefixed, when
`EXUVIA_PUBLIC_URL` is https), and exuvia keeps only its hash. It lasts
`EXUVIA_OIDC_SESSION_HOURS` whatever happens meanwhile; disabling a user
ends theirs at once. **Sign out**, in the account menu, ends the session
and the provider's own (its `end_session_endpoint`, with `id_token_hint`,
`client_id` and `post_logout_redirect_uri`), then shows
`/auth/signed-out`, which stays put, with a **Sign in again** button. A
page that loses its session asks the person to sign in again, as behind a
proxy. With several replicas, another replica can take up to a minute to
notice a sign-out, as with a disabled user.

API and MCP calls are never redirected: without valid credentials they
get a 401 (JSON). Everything that is not a browser's session keeps
working beside it: agent tokens (`exv_...`, "Agent tokens" below; MCP at
`<hub>/mcp`), `EXUVIA_API_TOKEN` (as a bearer token, or a browser's
`/?token=`), data API keys, share links and render passes. On a hub with
app addresses (`EXUVIA_APPS_DOMAIN`), an app's own host is signed in
through the hub: a browser there without a session gets a cookie of that
host's and goes to the hub, which signs it in if need be and hands it a
one-time code for that one host, which only the browser holding that
cookie can use; signing out of the hub signs the app's host out too.

#### Who may sign in

A provider often signs in more people than a hub is for: every employee,
or, with Google, anyone with a Google account. Three settings narrow it.
Unset, they change nothing.

- `EXUVIA_OIDC_ALLOWED_DOMAINS=example.com` lets in people whose email is
  at that domain. It must match exactly (`eu.example.com` is another
  domain), and the provider must say the email is verified.
- `EXUVIA_OIDC_ALLOWED_GROUPS=data-team,finance` lets in people in at least
  one of those groups.
- `EXUVIA_OIDC_ADMIN_GROUPS=exuvia-admins` makes the people in those groups
  the hub's admins. Each sign-in sets the role again, over what an admin
  chose under **Users**: someone who left the group is a member from their
  next sign-in. `EXUVIA_ADMINS` stay admins whatever their groups, so the
  hub has a way back in when a group is renamed.

Every rule that is set must pass, for the people in `EXUVIA_ADMINS` too. Who
is turned away is told which rule it was, and the [audit
log](hub.md#audit-log) has it. Groups are matched as the provider sends
them, letter for letter, from the ID token or else the userinfo endpoint. A
person whose sign-in has no such claim is in no group.

The rules are applied when someone signs in. To shut a person out before
their session ends (`EXUVIA_OIDC_SESSION_HOURS`), or to stop agent tokens
and data API keys they made, which work without signing in, disable them
under **Users**: removing them at the provider alone does not. The groups
decide who gets into the hub and who runs it, not which projects they can
open: that is [sharing](hub.md#sharing-projects) and the hub's own groups.

How the provider sends groups:

- **Keycloak**: in the client's dedicated scope, **Add mapper → By
  configuration → Group Membership**, token claim name `groups`. With **Full
  group path** on, a group is `/finance`, the slash included.
- **Okta**: in the app's **Sign On** tab, a groups claim named `groups`, with
  a filter for the groups to send; some setups also need the `groups` scope
  in `EXUVIA_OIDC_SCOPES`.
- **Entra ID**: **Token configuration → Add groups claim** sends each group's
  object id, so list the ids. It leaves the claim out for someone in more
  than 200 groups; choose **Groups assigned to the application**, or define
  app roles and set `EXUVIA_OIDC_GROUPS_CLAIM=roles`. Entra does not say
  whether an email is verified, so `EXUVIA_OIDC_ALLOWED_DOMAINS` turns
  everyone away there: use groups, and a single-tenant issuer.
- **Auth0**: an Action that sets a claim with a name of your own, such as
  `https://example.com/groups`; name it in `EXUVIA_OIDC_GROUPS_CLAIM`.
- **Google** sends no groups: use `EXUVIA_OIDC_ALLOWED_DOMAINS`.

**Keycloak.** In the realm, create a client:

- Client ID `exuvia`, OpenID Connect, **Standard flow** on (and direct
  access grants off). **Client authentication** on for a confidential
  client (copy the secret from its Credentials tab into
  `EXUVIA_OIDC_CLIENT_SECRET`), or off for a public one.
- **Valid redirect URIs**: `https://exuvia.example.com/auth/callback`.
  **Valid post logout redirect URIs**:
  `https://exuvia.example.com/auth/signed-out`. **Web origins**:
  `https://exuvia.example.com`. Under Advanced, **Proof Key for Code
  Exchange Code Challenge Method**: `S256`.
- For a username claim of your own, such as a `windows_username` user
  attribute: in **Realm settings → User profile** add the attribute (or
  allow unmanaged attributes), then in the client's dedicated scope
  (**Client scopes → exuvia-dedicated → Add mapper → By configuration →
  User Attribute**) map the user attribute `windows_username` to the
  token claim `windows_username`, with **Add to ID token** on, and set
  `EXUVIA_OIDC_USERNAME_CLAIM=windows_username`. Let only admins edit
  the attribute (in the user profile, its edit permission; or unmanaged
  attributes that only administrators can write): whoever can set the
  claim can take a link made for that value, or a name in
  `EXUVIA_ADMINS`. The same goes for `preferred_username`, so leave
  **Edit username** off in the realm.

Then `EXUVIA_OIDC_ISSUER=https://sso.example.com/realms/<realm>`,
`EXUVIA_OIDC_CLIENT_ID=exuvia` and
`EXUVIA_PUBLIC_URL=https://exuvia.example.com`.

**SAML and SCIM.** exuvia speaks OIDC, not SAML: put a provider that speaks
both, such as Keycloak, in between. It has no SCIM: an account is made at the
person's first sign-in, and an admin disables it under **Users**.

**Moving from a sign-in proxy.** A new OIDC account never joins an
existing user by email: an admin links it beforehand. A link names a
user and the value a claim will have on their first OIDC sign-in; that
sign-in consumes it and becomes that user, with their projects, sharing,
runs, revisions and agent tokens. The first OIDC sign-in that matches no
link is a new user. Make the links while still on the proxy, then switch:

```bash
# Which users would be linked: each user who signed in through the proxy and
# never with OIDC, to the claim with the value the proxy's user header gave.
exuvia users link-oidc /srv/hub --claim windows_username --strip-domain
# The same, written.
exuvia users link-oidc /srv/hub --claim windows_username --strip-domain --apply
```

It is a dry run unless `--apply`, and lists who it leaves out and why
(already on OIDC, already linked, or two users who would get the same
value). `--from name` or `--from email` takes the user's name or email
instead of the header's value, and `--strip-domain` drops a `DOMAIN\`
prefix or an `@REALM` suffix; values match in any case. It reads the
hub's `.exuvia/hub.db`, or the shared `EXUVIA_DB` under
`EXUVIA_DB_SCOPE` (a project's folder for `exuvia serve`). An admin links
one person through the API: `POST /api/users/{id}/links` with
`{"claim": "preferred_username", "value": "jdoe"}`, `GET
/api/users/links` lists the links not used yet, and `DELETE
/api/users/{id}/links?claim=...&value=...` removes one. A sign-in that
links of two different users match is turned away until an admin removes
one. Link on a claim the provider controls, such as the user name, not
on an email it doesn't verify. Hub exports carry the links with the user
list.

### Agent tokens

Signed-in people connect their own agents with a token of
their own, so nobody has to handle the shared `EXUVIA_API_TOKEN`. In the
account menu (the profile icon in the top bar) on a hub, **Connect an
agent** asks which agent it is for (Claude Code, Codex, Antigravity, any
other client's JSON, or a prompt for any agent), makes the token, named after
that agent unless you say otherwise, and lists the steps for it with the
token already in them. The last step says **Connected** once an agent has
reached the hub with the token. Agents connect to the hub's own MCP
endpoint, `<hub>/mcp`, so most need nothing installed. Where a step does run
exuvia's command line (`uvx exuvia@latest …`: Codex's credential store,
Antigravity's setup), the dialog has a step before it that installs
[uv](https://docs.astral.sh/uv/) on macOS, Linux or Windows; exuvia itself
is never installed by hand. The token (`exv_...`) is
sent as `Authorization: Bearer` (with `exuvia mcp --url`, through
`EXUVIA_API_TOKEN` in its environment), and signs the agent in as the person
who made it, whatever its address: runs and revisions name them, an admin's token is an admin and a
member's is a member, and disabling the person shuts out their tokens too.
It is shown once (exuvia keeps only a hash), and the same dialog lists each
person's tokens, with when each was last used, and revokes them. A request
made with a token cannot make or revoke tokens, so a leaked one cannot mint
more. Scripts use the routes behind it: `GET`/`POST /api/me/tokens` and
`DELETE /api/me/tokens/{id}`, signed in via OIDC or the proxy. If the agents
reach exuvia through the sign-in proxy, the proxy has to pass their requests
through to exuvia untouched, since exuvia checks the token itself: at least
the MCP endpoints, `/mcp` and `/p/<project>/mcp` (oauth2-proxy:
`--skip-auth-route='^/mcp/?$' --skip-auth-route='^/p/[^/]+/mcp/?$'`; or an
ingress rule that routes those paths around the auth step), and for scripts
and `exuvia mcp --url`, requests that carry an `Authorization: Bearer`
header. That is safe: exuvia turns away a request to those paths without a
valid token (401), whatever the proxy did. Behind such a proxy, a client
that the proxy stops gets the proxy's answer (a redirect to sign in, or its
own 401), not exuvia's. A hub that nobody signs in to keeps the
**Connect agent** button in its top bar, for the shared token. Hub exports carry the tokens' hashes with the user
list, so tokens keep working after an import.

### Users and admins

Everyone who signs in is recorded in a user list on
their first request, with no approval step: the sign-in proxy, or the OIDC
provider and [the hub's rules for it](#who-may-sign-in), already
decide who gets in. Each user has a stable id, the name and email their
latest sign-in gave, a role (`admin` or `member`), whether they are
disabled, and when they were first and last seen. Runs and revisions link to
that id as well as the name (`started_by_user`, `author_user`), so a renamed
person keeps their history. A user can have several *identities*, one per
way of signing in (the headers, OIDC); a new header identity whose email
an existing user already has joins that user, so adding a sign-in method
later does not split anyone in two. A new OIDC identity joins a user only
through a link an admin made (see "Sign-in with OIDC"), never by email, so
two users can share an email.

`EXUVIA_ADMINS` (user names or emails, comma-separated) names the first
admins. They are admins whenever they sign in, and nobody can demote or
disable them through exuvia, so the hub always has a way back in. On a
hub, an admin finds **Users** on the admin page (`/admin`: **Admin** in
the hub's left nav, or in the account menu), which is also where they reach
projects that aren't theirs (see "What an admin sees" under
[Sharing projects](hub.md#sharing-projects)); on
`exuvia serve` it is **Users…** in the account menu. There, everyone who has signed in is listed, and an admin
can make others admins or members and disable or re-enable them. A
disabled user gets a 403 even though the proxy or the OIDC provider lets
them through (and their OIDC sessions end), which locks them out of exuvia
without touching the company sign-in. Nobody can
demote or disable themselves. A caller with the API token counts as an
admin for the user routes (`GET /api/users`, `PATCH /api/users/{id}`), so a
script can manage users too.

The list belongs to the server, not to a project: a hub keeps one list for
all its projects, in `.exuvia/hub.db` under the hub's directory (hub exports
carry it, and an import restores it with roles and disabled users), or in
the shared `EXUVIA_DB` under `EXUVIA_DB_SCOPE` when one is set. `exuvia
serve` keeps it in the project's database. Each server remembers a sign-in
for a minute, so with several replicas on one database a disabled user can
take up to a minute to be turned away by the others. Without `EXUVIA_AUTH`,
there is no user list.

### Hosting exuvia in another app

An app can give its own users exuvia:
one hub per person (or per team) behind the app's sign-in, on an address of
the app's, with the app's proxy setting `X-Forwarded-User` /
`X-Forwarded-Email` (`EXUVIA_AUTH=headers`). The hub's own UI is then the
app's workflow UI, and these settings let the host decide what exuvia
otherwise decides itself (`exuvia/hosting.py`):

- `EXUVIA_SHARING=off`: no sharing, though people sign in. Every project is
  everyone's who gets in, as on a hub nobody signs in to, and the Share
  button, share links and access requests are gone. For a hub that holds one
  person's projects, with nobody to share with.
- `EXUVIA_TOKENS=off`: nobody makes credentials of their own: no agent
  tokens (**Connect an agent** leaves the account menu) and no data API keys,
  and the ones made before stop working. For a host whose proxy lets no
  request through without its sign-in, so a token would never reach exuvia.
  The host can still offer MCP of its own in front of the hub.
- `EXUVIA_HOME_URL` and `EXUVIA_HOME_LABEL` (default: the URL's host name):
  a link back to the app at the start of the top bar's right-hand side, on
  every page.
- `EXUVIA_ACTIONS`: links the app adds to each project's top bar, beside
  Share, as JSON: `[{"label": "Post to the feed", "url":
  "https://app.example.com/w/{project}/post?params={params}", "description":
  "Post this run"}]` (at most 4; `description` is the tooltip). `{project}`
  is the project's id and `{params}` the run parameters in view that differ
  from their defaults, as a JSON object, each URL-encoded. The link opens the
  app's page in place of the workbench; exuvia sends the app nothing itself.
- `EXUVIA_LOCKED_PROJECTS`: projects whose code is managed outside the hub,
  as JSON from project id to where the code comes from: `{"etl": "git:
  acme/pipelines, folder etl"}`, or `{"etl": {"source": "...", "run_confirm":
  "Runs here write the production warehouse."}}` (`exuvia/locks.py`). For a
  project a deploy keeps in line with a repository by applying it as a
  template (`PUT /api/projects/{id}/template`), where an edit on the hub would
  be overwritten. The hub then refuses every change to its code and settings
  (nodes, helpers, documents, views, parameters, stages, schedules, packages,
  variables, node state, tags, restores, rename, delete, its group), for
  everyone, owners, admins and the operator's token included, over HTTP, the
  agent's tools and MCP, with a 403 that says where the code comes from. Its
  workbench says the same in place of the editing controls, and its agent is
  offered only the tools that read and run. Reading, runs, backfills,
  publishing, queries and views work as before; with `run_confirm` the
  workbench asks, with that text, before every run it starts. Only the
  template route changes the code.
- `EXUVIA_PROJECT_IDS=generated`: the server picks each new project's id
  (its name in lower case with dashes, then a random part), so New project
  and Make a copy ask for a name only. `POST /api/projects` and `POST
  /api/projects/{project}/fork` take no `id` then, on any hub; a proxy that
  keeps ids of its own fills one in, and the dialogs open whatever id the
  answer names.

- `EXUVIA_HOST_CONFIG`: an inline JSON object (or path to a JSON file,
  `schema_version: 1`) that lets the host brand the hub and pin its own views
  and operations links into the hub shell without wrapping exuvia in another
  frontend:
  - `brand`: `{"name", "mark_url", "footer_notice"}` — sets the wordmark and
    page title, an optional custom logo URL (http(s) or root-relative `/...`),
    and a short muted notice at the bottom of the left nav.
  - `nav`: up to 12 pinned left-nav entries (`{"id", "label", "href", "icon"?,
    "description"?, "admin_only"?, "match_prefix"?}`) shown under **Home** and
    indexed in `Ctrl+K` / `⌘K`. Point `href` at `/p/<project>/?app=<view>&frame=hub`
    to open a project's view inside the hub's own chrome instead of full-bleed.
  - `admin_links`: up to 16 links (`{"id", "label", "href", "icon"?,
    "description"?, "group"?}`) shown in the **Admin** sidebar, on the Admin
    overview page, and in `Ctrl+K` / `⌘K` for admins.
  - `home`, `actions`, and `account_links`: optional fallbacks for
    `EXUVIA_HOME_URL`/`EXUVIA_HOME_LABEL`, `EXUVIA_ACTIONS`, and
    `EXUVIA_ACCOUNT_LINKS` (the dedicated environment variables take precedence
    when set).

`GET /api/me` carries the host settings (`host`), which is how the UI knows;
the admin page lists them under **Hosting app**. A value that is not what it
should be stops the server as it starts, with the reason.

A tab nobody is using lets go of the server, so a host that stops a person's
hub when it is idle can: once a tab has been hidden for a minute, or has had
no input for ten, its project page and app pages close their event stream and
stop refreshing (`ui/src/awake.ts`). Clicking, typing or scrolling in a
view counts as input. Any input, or the tab coming back into view,
reconnects and catches up. This is on for every hub.

## Admin-configured integrations (OAuth 2.0)

Hub admins can configure OAuth 2.0 providers under **Admin → Integrations**
(`/api/admin/integrations`, `exuvia/integrations.py`) so project editors can
connect an account directly from **Data → Connections & OAuth** (alongside
Public data catalogs) and let project nodes fetch data on their behalf:

- **OAuth 2.0 (`mode: "oauth"`):** Configure Authorize URL, Token URL, Client
  ID, optional Client Secret (encrypted with the hub keyring), Scopes, PKCE
  (S256), and an optional Account info URL. Clicking **Connect** opens the
  provider's login page in a popup; Exuvia exchanges the authorization code
  server-side at `/api/integrations/{id}/callback`, stores the access and
  refresh tokens encrypted per project, and transparently refreshes expiring
  tokens before node runs. Pending OAuth states are stored in the hub database
  so multi-replica hubs handle callbacks cleanly. For non-OAuth or custom
  provider logins, keep credentials in a host gateway linked via
  `EXUVIA_ACTIONS` and verify runs with hub-signed run identity assertions
  below.
- **Installable integration plugins (manifests & RFC 7591):** Hub admins can
  install reusable integration plugins from the list under **Admin →
  Integrations → Available to install** (`GET /api/admin/integrations/plugins`,
  `POST /api/admin/integrations/install`): **Install** where the hub registers
  itself with the provider, **Set up** where you register an app with the
  provider first and enter its client ID. **Load** on the same page takes the
  manifest of any other plugin, from a URL or as JSON, and shows what it does
  before it is installed (`POST /api/admin/integrations/preview`); **New**
  takes a provider's addresses by hand. **Manage** beside an installed
  integration shows its callback URL and the projects connected to it, and has
  **Edit**, **Delete**, **Install a copy** (a second one, with an ID of its own,
  for another account or other scopes) and **Copy manifest**, which shares it
  (`GET /api/admin/integrations/{id}/manifest`, without `client_id` and
  `client_secret`). A manifest is a secret-free JSON object with
  `schema_version: 1`, `id`, `name`, `env_var`, and `config` (including optional
  non-secret companion variables in `config.env`, `config.spec` /
  `config.spec_url`, `config.setup_notes`, `config.agent_setup` for copy-pasteable
  browser-automation setup instructions with `{callback_url}` / `{hub_url}` /
  `{name}` / `{scopes}` placeholders, `config.packages`, and an optional
  RFC 7591 `config.registration_url`). When `config.registration_url` is set and
  no `client_id` is supplied, Exuvia automatically registers an OAuth client for
  the hub's callback URL on install. Exuvia bundles read-only **Moomoo**
  (`exuvia/plugins/moomoo.json`, OAuth 2.1 + PKCE with automatic RFC 7591
  registration, `MOOMOO_ACCESS_TOKEN` + `MOOMOO_API`) and **Google BigQuery**
  (`exuvia/plugins/bigquery.json`, OAuth 2.0 + PKCE, `BIGQUERY_ACCESS_TOKEN`,
  paired with `bigquery_public` in **Data → Connections & OAuth**) and
  [**Google Sheets**](data-sources.md#google-sheets) (`GOOGLE_SHEETS_ACCESS_TOKEN`)
  plugins ([setting up Google sign-in](data-sources.md#set-up-google-sign-in)) and
  a [**Charles Schwab**](data-sources.md#charles-schwab) one (`exuvia/plugins/schwab.json`,
  `SCHWAB_ACCESS_TOKEN` + `SCHWAB_API`), and discovers third-party Python packages exposing `exuvia.integrations`
  (manifests), `exuvia.catalogs` (data catalog manifests), or
  `exuvia.connectors` (SQL `-- attach:` connectors) entry points.
- **What is not installed is shown too:** a project's
  [Data sources](data-sources.md#find-a-source-or-a-dataset) page lists the
  plugins this hub could install and has not, by name and description only, so
  editors know what to ask for (`GET /api/projects/{id}/integrations/available`).
  An admin gets **Set up** there. Plugins come from the package, from entry
  points and from `EXUVIA_PLUGINS`, which replaces one of the same `id`.
- **Host-provided integrations (`EXUVIA_INTEGRATIONS`):** A host app running
  Exuvia hubs for its users can also declare OAuth 2.0 integrations in the
  `EXUVIA_INTEGRATIONS` environment variable as a JSON array of
  `{"id", "name", "env_var", "config", "description"?, "client_secret"?}`
  objects (with optional `${EXUVIA_*}` expansion in `client_secret`, optional
  `config.env` non-secret companion variables exposed alongside the token when
  connected, optional `config.refresh_skew` in seconds, and optional
  `config.spec` inline OpenAPI / JSON descriptor or `config.spec_url` fetched on
  demand by the read-only `describe_integration` agent/MCP tool (`project`
  optional on a hub) and `GET /api/integrations/{id}/spec` or
  `GET /api/projects/{project}/integrations/{id}/spec`). Host-provided
  integrations appear in every project's **Data → Connections & OAuth** panel
  (marked read-only in Admin) so project editors connect their own accounts per
  project without manual Admin setup per hub.
- **Encrypted per-project secrets and expiry handling.** Stored tokens are
  sealed with the hub keyring, exposed to the project's nodes and schedules as
  `os.environ[<env_var>]`, automatically redacted as `***` in logs and errors,
  excluded from project exports and forks, and removed when disconnected or
  when the project is deleted. Before manual and scheduled runs, Exuvia
  attempts to refresh expiring OAuth connections and records any refresh error
  in the connection status. If a credential is expired and cannot be renewed,
  its variable is withheld from the run environment while keeping its name
  reserved so lower-priority group or hub variables cannot silently substitute
  another account; unrelated nodes continue to run and editors see a
  **Reconnect** action in **Data → Connections & OAuth**.

## Connecting external services: delegated schedules and run identity

When a node needs to call a private external API on a user's behalf (an OAuth
provider, an internal gateway, a brokerage), storing a personal API token in a
project secret would expose it to every editor of the project. Instead, a host
can keep provider credentials in its own gateway (linked from Exuvia's top bar
with `EXUVIA_ACTIONS`, where the user finishes OAuth or any custom web sign-in
flow) and verify each running node attempt with short-lived hub-signed
assertions (`exuvia/run_identity.py`, `exuvia/delegation.py`):

- **Enable run identity (opt-in).** Set `EXUVIA_RUN_IDENTITY_AUDIENCES` to a
  comma-separated list of service audiences (for example
  `https://gateway.example.com`). Optional: `EXUVIA_RUN_IDENTITY_ISSUER`
  (defaults to `EXUVIA_PUBLIC_URL` or `exuvia`), `EXUVIA_RUN_IDENTITY_TTL`
  (seconds, default `300`, 1–3600), and `EXUVIA_RUN_IDENTITY_KEY` /
  `EXUVIA_RUN_IDENTITY_KEY_FILE` (one or more ECDSA P-256 PEM private keys;
  when unset, a mode-0600 keypair is created once in `.exuvia/run-identity.pem`).
- **Node API and stable project instance IDs.** Inside a Python node, call
  `token = exuvia.identity_token("https://gateway.example.com")` and send it to
  the gateway (`Authorization: Bearer <token>`). The hub mints a fresh ES256
  JWT per attempt carrying trusted hub state (`sub`, `user`, `project`,
  `project_instance`, `node`, `run_id`, `attempt`, `trigger`, `delegated`,
  `authorized_by_user`, `iss`, `aud`, `iat`, `nbf`, `exp`, `jti`). Each project
  instance has an opaque, hub-managed `project_instance` ID stored in the hub
  database (outside editable files and archives) and exposed in authenticated
  project metadata (`GET /p/{project}/api/project`, `/api/projects`,
  `/p/{project}/api/access`, never to share-link-only callers). It stays stable
  across restarts, evictions, display-name changes and replicas, while newly
  created, forked, imported, or deleted-and-recreated projects always receive a
  fresh ID. **Backup restores:** restoring a hub export (`POST /api/hub/import`
  or `Hub.restore`) assigns a fresh `project_instance` to each restored project,
  so external services keyed by `(iss, sub, project_instance)` will treat
  restored projects as new instances and require users to re-confirm or
  re-link their external grants.
- **Verifying proofs (offline JWKS or live attempt check).** External services
  verify tokens offline using the hub's public JWKS (`GET /.well-known/jwks.json`
  or `GET /api/identity/jwks`, or `exuvia.run_identity.verify_token`), or online
  via `POST /api/identity/verify` (`{"token", "audience"}`). Passing
  `"check_active": true` performs a fail-closed live hub check backed by the
  shared hub database (`EXUVIA_DB`) so multi-replica hubs verify attempts even
  on a replica that has not loaded the project in memory. It confirms the same
  run attempt is currently running, has not completed, been cancelled, or been
  superseded by a retry, and that the subject still has edit access. For a
  scheduled run, the original approval must still be active. Revoking and
  re-granting approval does not revive an earlier attempt. Reject expired,
  altered, inactive, or wrong-audience tokens, and derive the user and project
  strictly from verified claims.
- **User-confirmed project identity handoff (`EXUVIA_ACTIONS`, hub mode).**
  Alongside ordinary link actions, a hub admin can register a handoff action in
  `EXUVIA_ACTIONS` with a `handoff` object (`{"callback", "audience",
  "action"?, "origin"?, "ttl"?}` where `callback` shares the action URL's fixed
  origin). Handoff is available in hub mode (`exuvia hub`) only. Clicking the
  action opens a confirmation dialog showing the destination, signed-in user,
  project (`project` and `project_instance`), and requested action. Only after
  explicit confirmation (`POST /api/projects/{project}/actions/handoff` with
  `confirmed: true`) does Exuvia mint a short-lived, single-use handoff code
  bound to the audience, fixed destination origin/callback, browser transaction
  nonce (`tx`), stable hub `sub`, and `project_instance`. The external service
  redeems it server-to-server at `POST /api/identity/handoff/redeem`, which
  atomically consumes the code and rechecks live user status, project instance,
  and edit access, returning `(iss, aud, sub, user, project, project_instance,
  action, tx)` so grants correlate with signed run identities while keeping hub
  session cookies and provider tokens strictly isolated per origin.
- **Delegated schedules and output visibility policy.** Ordinary cron schedules
  run with no signed-in caller. In **Settings → Schedule** (or
  `POST /api/nodes/{name}/schedule/authorization`), a signed-in editor can
  explicitly authorize one scheduled node to run with their identity. Exuvia
  shows who authorized it, what changed since approval and who can see saved
  outputs, including hub admins.

  **Only authorize projects whose editors you trust.** Approval stays with the
  scheduled node across changes to its code, dependencies, project settings
  and environment variables. Any editor can change what the node does with
  your connected account. **Manage → Revoke** removes the identity and leaves
  the schedule running. Disabling the account or removing its edit access
  also pauses delegated access. Copies and downstream nodes do not inherit it.

  When upgrading, review existing approvals. A schedule paused solely because
  files changed can use its approved identity again. Revoke unwanted approvals
  before upgrading.

  Set `EXUVIA_DELEGATED_OUTPUT_POLICY=private` (default
  `off`) to enforce a strict project-sharing boundary for delegated schedules:
  Exuvia refuses schedule authorization when the project is shared or sharing
  is disabled, rechecks visibility before executing and before saving/publishing
  a result (pausing with `policy_violation` and discarding unpublished
  in-flight output if access broadens), and **blocks wider sharing** (direct
  members, general access, ownership transfer, access request approvals, share
  links, moving to a shared group, or adding members/changing owner on a group
  holding the project) while a delegated run is active or while restricted
  delegated results or derived downstream state/posts exist — even after the
  schedule is revoked. To share the project later, revoke any active delegated
  schedules and clear the restricted results and derived state via **Settings →
  Schedule** (or `POST /api/delegation/clear-outputs`).
- **Executor isolation requirements.** Run-identity signing keys never leave
  the hub control plane and are never sent to executors. However, each attempt
  receives a short-lived assertion for the running user:
  - With the default local executor (`LocalExecutor`), node code runs as the
    hub's OS user (see [Execution model](execution-model.md)); do not run
    untrusted multi-tenant code on a shared local executor if another user's
    concurrent process could inspect `/proc`, shared temp directories, or the
    hub's `.exuvia/run-identity.pem`.
  - For untrusted or multi-user hubs, run nodes on an isolated remote executor
    (`EXUVIA_EXECUTOR_URL`, with `EXUVIA_EXECUTOR_TOKEN` over TLS) in separate
    containers/sandboxes with no filesystem access to the hub's `.exuvia/`
    directory and no shared process namespace between concurrent runs. To
    keep projects apart from each other too, see
    [Isolated projects](isolation.md).
  - Desktop runners (`runs_on`) never receive hub run-identity assertions.
  - See `examples/run_identity/` for a complete two-user example with a mock
    external gateway, live attempt verification, project-instance-scoped grants,
    and confirmed identity handoff.

### Secrets from files

Each setting that holds a secret can come from a file
instead: set `<NAME>_FILE` to its path, such as
`EXUVIA_API_TOKEN_FILE=/run/secrets/exuvia_api_token` for a Docker or Swarm
secret, or a file in a Kubernetes secret volume. Surrounding whitespace is
dropped. This works for `EXUVIA_API_TOKEN`, `EXUVIA_EXECUTOR_TOKEN`,
`EXUVIA_DB`, `EXUVIA_FAILURE_WEBHOOK`, `EXUVIA_SMTP_URL`, `EXUVIA_SMTP_USERNAME`,
`EXUVIA_SMTP_PASSWORD`, `EXUVIA_SECRETS_KEY`, `EXUVIA_OIDC_CLIENT_SECRET`,
`EXUVIA_BACKUP_TOKEN`, `ANTHROPIC_API_KEY`, `ANTHROPIC_AUTH_TOKEN`,
`OPENROUTER_API_KEY`, `PORTKEY_API_KEY`, `OPENAI_API_KEY`,
`AWS_ACCESS_KEY_ID`/`AWS_SECRET_ACCESS_KEY`/`AWS_SESSION_TOKEN`, and
`UV_INDEX_<NAME>_USERNAME`/`_PASSWORD` (see "Packages"). Setting both forms to
different values, or naming a missing or empty file, stops exuvia with an error.
(`EXUVIA_RUN_IDENTITY_KEY_FILE` is also read from a file; when both are set,
`EXUVIA_RUN_IDENTITY_KEY` wins.)

## Settings

| Env | Default | |
|---|---|---|
| `EXUVIA_EXECUTOR_URL` / `EXUVIA_EXECUTOR_TOKEN` | local pool | remote executor + its token |
| `EXUVIA_EXECUTOR_POOLS` | none | worker pools for [isolated projects](isolation.md), as JSON: `{"<pool>": {"url": "...", "token_file": "..."}}` (or `token`). With any, no node runs on the hub itself |
| `EXUVIA_EXECUTOR_POOL` | none | on an executor: the pool it is in. It then needs `EXUVIA_EXECUTOR_TOKEN`, and takes that pool's runs only |
| `EXUVIA_CONNECTION_FILES` | none | files with database logins that admins can bind a hub connection to, as JSON: `{"<name>": "/path/to/file"}` (see [Database logins from files](hub.md#database-logins-from-files)) |
| `EXUVIA_SCHEDULER` | `internal` | `external` = only `POST /api/schedule/tick` advances schedules |
| `EXUVIA_API_TOKEN` | off | shared-secret auth for the control plane API |
| `EXUVIA_AUTH` | `token` | `headers` = a sign-in proxy in front says who each request is from (see "Signed-in users from a proxy" above); `oidc` = exuvia signs people in through an OIDC provider (see "Sign-in with OIDC" above, with its `EXUVIA_OIDC_*` settings) |
| `EXUVIA_AUTH_USER_HEADER` / `EXUVIA_AUTH_EMAIL_HEADER` | `X-Forwarded-User` / `X-Forwarded-Email` | the headers that carry the user name and email with `EXUVIA_AUTH=headers` |
| `EXUVIA_AUTH_TRUSTED_PROXIES` | any peer | IPs or CIDRs (comma-separated) whose identity headers are trusted; others are ignored |
| `EXUVIA_ADMINS` | — | user names or emails (comma-separated) who are always admins of the user list, or `*` to make every signed-in user an admin on a single-tenant hub (see "Users and admins" above) |
| `EXUVIA_AUDIT_DAYS` | `365` | on a hub: how many days the [audit log](hub.md#audit-log) keeps an entry (`0`: for good) |
| `EXUVIA_AUDIT_STDOUT` | `off` | `on` = also print each audit log entry as a line of JSON on standard output, for a log collector |
| `EXUVIA_DEFAULT_ACCESS` | `view` | on a hub: what everyone signed in gets on a new project unless its creator picks otherwise (`private`, `view` or `edit`). Unset, a project nobody owns, or with no settings of its own, gets `edit`; set, it applies to those too (see "Sharing projects" under [Hub](hub.md)) |
| `EXUVIA_SHARING` | `on` | `off` = no sharing on a hub where people sign in: every project is everyone's (see "Hosting exuvia in another app" above) |
| `EXUVIA_TOKENS` | `on` | `off` = nobody makes agent tokens or data API keys, and those made before stop working |
| `EXUVIA_HOME_URL` / `EXUVIA_HOME_LABEL` | — | a link back to the app hosting exuvia, in every page's top bar |
| `EXUVIA_ACCOUNT_LINKS` | — | JSON list of host-supplied links appended to the top-right user profile menu (`label`, `url`, optional `description`) |
| `EXUVIA_ACTIONS` | — | JSON list of the hosting app's links on each project (`label`, `url` with `{project}` and `{params}`, `description`, optional `handoff` for user-confirmed project identity handoffs in hub mode) |
| `EXUVIA_HOST_CONFIG` | — | inline JSON object or path to a JSON file (`schema_version: 1`) configuring hub `brand`, pinned left-`nav` items, `admin_links`, and optional fallbacks for `home`, `actions`, and `account_links` |
| `EXUVIA_INTEGRATIONS` | — | JSON list of host-provided OAuth 2.0 integrations (`id`, `name`, `env_var`, `config`, optional `description`, `client_secret` with `${EXUVIA_*}` expansion) available in every project's **Data → Connections & OAuth** |
| `EXUVIA_PLUGINS` | — | JSON list of host-supplied installable integration plugin manifests (`schema_version: 1`) shown under **Admin → Integrations → Available to install** (overrides bundled or entry-point plugins with the same `id`, e.g. to route endpoints through a host egress gateway) |
| `EXUVIA_CATALOGS` | — | JSON list of host-wide data catalog plugin manifests (`schema_version: 1`, up to 50) shown in every project's **Data → Public data** or **Data → Connections & OAuth** (overrides bundled and `exuvia.catalogs` entry-point catalogs with the same `id`; see [Data sources](data-sources.md)) |
| `EXUVIA_RUN_IDENTITY_AUDIENCES` | off | comma-separated audiences for opt-in ES256-signed per-attempt run identity assertions (`exuvia.identity_token(audience)`); see "Connecting external services" above |
| `EXUVIA_RUN_IDENTITY_ISSUER` / `EXUVIA_RUN_IDENTITY_TTL` | `EXUVIA_PUBLIC_URL` or `exuvia` / `300` | JWT `iss` claim and lifetime in seconds (1–3600) for run identity assertions |
| `EXUVIA_RUN_IDENTITY_KEY` / `EXUVIA_RUN_IDENTITY_KEY_FILE` | `.exuvia/run-identity.pem` | ECDSA P-256 PEM private key(s) used to sign run identity assertions (first signs, all public keys published in `/.well-known/jwks.json`) |
| `EXUVIA_DELEGATED_OUTPUT_POLICY` | `off` | `private` = require private projects for delegated schedules and block wider sharing until restricted delegated results and derived state are cleared |
| `EXUVIA_LOCKED_PROJECTS` | — | JSON of project id to where its code comes from (or `{source, run_confirm}`): those projects' code and settings can't be changed on the hub, only run (see "Hosting exuvia in another app" above) |
| `EXUVIA_IMPORT_MAX_MB` / `EXUVIA_IMPORT_FULL_MAX_MB` | 100 / 4096 | the largest code export and full export a hub makes a project from (see "To another hub: export and import") |
| `EXUVIA_IMPORT_PRIVATE` | off | `1`: `from_export` may name a private address on a hub that needs a sign-in |
| `EXUVIA_PROJECT_IDS` | `chosen` | `generated` = the server picks new projects' ids; the dialogs ask for a name only |
| `EXUVIA_BROWSER_AUTH` | `token` | `open` = every page load gives the browser the auth cookie, so people never enter the token (private networks only; see "Auth" above) |
| `EXUVIA_CORS_ORIGINS` | — | origins (comma-separated, e.g. `https://app.example.com`) whose browser pages may call the API, for an app on another origin (see "Embedding / using it inside another app") |
| `EXUVIA_TEMPLATES_DIR` | — | on a hub: the folder of project templates, as `--templates` (see [Hub](hub.md)) |
| `EXUVIA_DEPLOYED` | off | `1` = a deployed server (the image sets it): the **?** menu says the server is updated by deploying a new image rather than giving an install command (see "Version and updates" above) |
| `EXUVIA_UPDATE_CHECK` | `on` | `off` = never ask PyPI whether a newer release is out |
| `<NAME>_FILE` | — | read a secret setting from a file, e.g. `EXUVIA_API_TOKEN_FILE=/run/secrets/exuvia_api_token` (see "Secrets from files" above) |
| `EXUVIA_SECRETS_KEY` | a key per project | the key (or `new,old` keys) that encrypts the projects' secrets; make one with `exuvia secrets-key` (see "Environment variables and secrets") |
| `EXUVIA_FAILURE_WEBHOOK` | off | URL that failed runs are POSTed to, for projects without their own `failure_webhook` |
| `EXUVIA_FAILURE_EMAIL` | off | addresses (comma-separated) that failed runs are emailed to, for projects without their own `failure_email`; needs `EXUVIA_SMTP_URL` |
| `EXUVIA_FAILURE_TRIGGERS` | `schedule,cascade` | which failed runs the env webhook and env email report (`all`, or any of `schedule`, `cascade`, `manual`, `backfill`, `live`, `cli`) |
| `EXUVIA_SMTP_URL` | off | the SMTP relay exuvia sends email through: `smtp://host[:port]`, `smtp+starttls://…` or `smtps://…`, with `user:password@` to log in (see "Email" above) |
| `EXUVIA_SMTP_USERNAME`, `EXUVIA_SMTP_PASSWORD` | — | the relay's login, as an alternative to putting it in `EXUVIA_SMTP_URL`; used as they are (no percent-encoding), each also as `_FILE` |
| `EXUVIA_MAIL_FROM` | — | the sender of exuvia's email (e.g. `exuvia <exuvia@example.com>`); needed with `EXUVIA_SMTP_URL` |
| `EXUVIA_MAIL_DOMAINS` | any | the domains (comma-separated) that nodes may email with `exuvia.email`, and a project's `failure_email` may name; other addresses are left out |
| `EXUVIA_RENDER_URL` | off | the headless Chrome that draws email pictures of views and charts and the agent's `screenshot_view`: `http://` for its DevTools port (`https://` through a TLS proxy), `ws://` or `wss://` for a CDP endpoint (see "Pictures of views: a headless browser" under [Email](node-email.md)) |
| `EXUVIA_RENDER_SOURCE_URL` | `EXUVIA_PUBLIC_URL` | where that browser finds this server, e.g. `http://hub:7420` beside it in compose |
| `EXUVIA_PUBLIC_URL` | — | where this server is reachable (e.g. `https://exuvia.example.com`), for links in failure webhooks and emails and in what the `/mcp` endpoints tell agents; on a hub with `EXUVIA_APPS_DOMAIN`, where its apps link back to the workbench |
| `EXUVIA_APPS_DOMAIN` | off | on a hub: the domain whose subdomains open views as apps (`apps.example.com` gives `https://<name>.apps.example.com/`); needs `EXUVIA_PUBLIC_URL` (see "Apps at addresses of their own" under [Hub](hub.md)) |
| `EXUVIA_EXTERNAL_LINK_DOMAINS` | off | ceiling of HTTPS domains that project owners may approve under **Settings → External links** for clickable outbound links from views (`<ExternalLink>` / `openExternal()`, opened in a new tab after confirmation): comma-separated hosts (`example.org`), `*.subdomain`, or `*` (projects still list specific domains); does not give views background network access or affect Python node egress (see [Approved external citations](views.md#approved-external-citations)) |
| `EXUVIA_MAX_PARALLEL` | 4 | concurrent node runs (control plane and executor) |
| `EXUVIA_HUB_WARM_RUNNERS` | `EXUVIA_MAX_PARALLEL` | on a hub: runners kept warm for all its projects together (about 55 MB each; see "Architecture: control plane + executors") |
| `EXUVIA_SOURCE_WARM_READERS` | 2 | on a hub with database connections: pre-warmed, single-use SQL source reader processes kept ready (`0` disables) |
| `EXUVIA_SOURCE_REUSE_SESSIONS` | off | set `1` to opt into per-project, credential-keyed PostgreSQL session reuse across source runs (resets with `ROLLBACK` and `DISCARD ALL`, discards on any error, timeout, cancel, revocation or rotation; see [Project grants for secrets and databases](hub.md#project-grants-for-secrets-and-databases)) |
| `EXUVIA_RUN_TIMEOUT` | 1800 | seconds before a node run is killed |
| `EXUVIA_RUN_MEMORY_MB` | no limit | MB of memory a run may use, with every process it starts, before it is stopped and fails; a node sets its own with `memory_mb`. DuckDB in the run then spills to disk at 70% of it, or at `EXUVIA_DUCKDB_MEMORY_LIMIT` if that is less. See [Memory and CPU limits](execution-model.md) |
| `EXUVIA_RUN_CPU_SECONDS` | no limit | seconds of CPU time a run may use, added up over its cores and processes, before it is stopped and fails; a node sets its own with `cpu_seconds` |
| `EXUVIA_DUCKDB_MEMORY_LIMIT` | DuckDB default | per-connection DuckDB `memory_limit` (e.g. `2GB`) for node runs, `key=`/`partition_by` commits, and hub queries; runs and commits spill to a temporary directory past this |
| `EXUVIA_DUCKDB_SPATIAL` | `on` | `off` disables automatic DuckDB `spatial` extension loading in read-only query sandboxes (see [HTTP API](http-api.md#binary-data-arrow-and-parquet)) |
| `EXUVIA_DUCKDB_EXTENSION_DIR` / `EXUVIA_DUCKDB_EXT_LOCK_DIR` | DuckDB default | directory for cached DuckDB extensions / lock directory when installing extensions across concurrent workers |
| `EXUVIA_VIEW_CACHE_MB` | 64 | MiB of in-memory view query cache (`0` disables) |
| `EXUVIA_PUBLIC_VIEW_CACHE` | off | `1` sends immutable public `Cache-Control` headers on `GET /api/views/{name}/query` for CDN edge origins (see [Static / edge publishing](publish-views.md)) |
| `EXUVIA_MAX_LOG_KB` | 1024 | log kept per run attempt: the first ¾ as it streams, the last ¼ when the attempt ends, the middle dropped (`0` = no cap); exuvia's own lines are kept whole |
| `EXUVIA_RUNNER_WAIT` | 3600 | seconds a run of a `runs_on` node waits for a runner to take it before it fails (see "Runners") |
| `EXUVIA_RUNNER_SILENCE` | 120 | seconds without a heartbeat after which a run a runner took fails |
| `EXUVIA_RUNNER_INPUT_MAX_KB` | 1024 | the most the JSON inputs of one run of a `runs_on` node may be together (see "Runners") |
| `EXUVIA_BUNDLE_MAX_MB` | 50 | max project size shipped to a remote executor |
| `EXUVIA_PUSH_MAX_MB` | 1024 | the largest upload a push node takes (see [Push nodes](push-nodes.md)) |
| `EXUVIA_FILE_MAX_MB` | 500 | the largest file a person may add to a folder of files (see [Files](files.md)); proxies in front of the hub (e.g. nginx, Cloud Run's 32 MiB HTTP/1 cap) enforce their own body-size limits, and any remote executor needs the same value when raised |
| `EXUVIA_AGENT_PACKAGES` | `ask` | what the agent may do with packages: `ask` (requests wait for a person to approve them), `install`, or `off` (see "Packages") |
| `EXUVIA_PACKAGES_CONCURRENCY` | 2 | package installs that run at once (a hub starting with many projects to install) |
| `EXUVIA_PACKAGES_TIMEOUT` | 900 | seconds before a package install is stopped |
| `EXUVIA_NPM_CDN` | `https://esm.sh` | where the npm packages views import are fetched from: an esm.sh, such as one you host (see "npm packages for views") |
| `UV_INDEX`, `UV_INDEX_<NAME>_USERNAME` / `_PASSWORD` | PyPI only | a package index for every project, and its credentials (see "Packages") |
| `HTTPS_PROXY` / `NO_PROXY` | direct | the proxy that package installs, exuvia's other outbound HTTPS and nodes' own requests go through, and the hosts reached without it (see "Package installs on an isolated network" and "Nodes that can't reach their data" above) |
| `EXUVIA_EXECUTOR_DIR` | temp | executor scratch space |
| `EXUVIA_CHUNK_TTL_DAYS` | 7 | days an executor keeps a partitioned input's file that no run has used |
| `EXUVIA_DESTINATIONS` | — | JSON object of the destinations nodes may `publish` to, by name, for every project on the server; `${NAME}` in it reads the server's `EXUVIA_*` variables (see [Publishing](publishing.md)) |
| `EXUVIA_COMPACT_AFTER` | 30 | files a partitioned output may have beyond one per year before each year's files are merged into one (see "Storage") |
| `EXUVIA_BACKUP_REMOTE`, `EXUVIA_BACKUP_TOKEN` (`_FILE`), `EXUVIA_BACKUP_DELAY`, `EXUVIA_BACKUP_WORK`, `EXUVIA_BACKUP_MANAGE_URL` | off / `300` / `.exuvia/backup` | automatic hub code backup to git (see [Admin → Backup to git](execution-model.md#or-the-hub-backs-itself-up-admin--backup-to-git)) |
| `EXUVIA_BACKUP_S3` | off | `s3://bucket/prefix`: the hub exports itself there on a schedule (see [Backups in a bucket](#backups-in-a-bucket)) |
| `EXUVIA_BACKUP_S3_HOURS` | 1 | hours between two of those backups |
| `EXUVIA_BACKUP_S3_KEEP_DAYS` | 30 | days of which the first backup is kept, besides every one of the last 24 hours (`0`: every backup is kept) |
| `EXUVIA_BACKUP_S3_CLASS` | the bucket's default | the storage class of the backups kept for days, such as `GLACIER_IR` |
| `EXUVIA_MIRRORS`, `EXUVIA_MIRROR_REMOTE`, `EXUVIA_MIRROR_MANAGE_URL` | `on` / — | per-user code mirrors from the account menu (see [The history in git](execution-model.md#the-history-in-git-exuvia-mirror-for-code-backups)) |
| `EXUVIA_PROVIDER` | auto | `anthropic`, `openrouter`, `portkey`, or `openai` (any OpenAI-compatible server) |
| `EXUVIA_MODEL` | per provider | agent model (see [The agent](agent.md)) |
| `EXUVIA_EFFORT` | `medium` | Claude effort level |
| `EXUVIA_BASE_URL` | OpenRouter | base URL for the `openai` provider (Ollama, vLLM, LiteLLM, …) |
| `EXUVIA_NODE_LLM_BASE_URL` | off | an OpenAI-compatible base URL that nodes' `llm.complete` and `llm.run_tools` call without a key, when a node has no key of its own: a gateway that adds the key itself. Passed to node processes as it is (see "A model from a node") |
| `EXUVIA_NODE_LLM_MODEL` | — | the model a node's call gets on `EXUVIA_NODE_LLM_BASE_URL` when it names none with `model=` |
| `PORTKEY_BASE_URL` | `https://api.portkey.ai/v1` | a self-hosted Portkey gateway, for the `portkey` provider |
| `PORTKEY_CONFIG` / `PORTKEY_PROVIDER` / `PORTKEY_VIRTUAL_KEY` | — | sent as `x-portkey-config`, `x-portkey-provider` and `x-portkey-virtual-key` (see "The agent") |
| `PORTKEY_USER_ID` | `uid` | which id of the person signed in each Portkey call carries as `_user` in `x-portkey-metadata`: `uid` (their id in the user list), `email` or `name` (see "The agent") |
| `PORTKEY_SERVICE_USER` | — | the `_user` of Portkey calls made with nobody signed in (a local server, the API token); unset, they carry no user |
| `PORTKEY_METADATA` | — | JSON object of string tags every Portkey call carries, such as `{"app": "exuvia", "environment": "prod"}` |
| `EXUVIA_AGENT_MCP` | `on` | `off`: the agent uses no outside MCP servers, and `/api/me/mcp` answers 404 (see "The agent") |
| `EXUVIA_AGENT_MCP_PRIVATE` | off | `1`: the agent's MCP servers may be on private addresses on a server that needs a sign-in or a token |
| `EXUVIA_DATA_KEY_CONCURRENCY` | 4 | data API queries and node reads one key may have running at once; more answer 429 (`0`: no limit) |
| `EXUVIA_DATA_WORKERS` | 2 × cores, at least 16 | threads the data API's queries and reads run on, apart from the rest of the hub's |
| `EXUVIA_DATA_QUERY_TIMEOUT` | 60 | seconds a data API query may run before it is stopped (as Arrow: until its first rows; `0`: no limit) |
| `EXUVIA_DATA_RESULT_CACHE_MB` | 64 | MiB of JSON query answers the hub keeps in memory, the least recently used dropped first (`0`: none). An answer is kept while nothing it read has changed, for at most 5 seconds, and only if it took 10 ms or more and is at most 2 MiB |
| `EXUVIA_DATA_CACHE_SECONDS` | 0 | seconds a browser or proxy may use a data API answer without asking the hub again (`Cache-Control: public, max-age=N, stale-while-revalidate=N`: an answer is then at most about 2 × N seconds old). `0`: `no-cache`, every use is checked with the answer's ETag first |
| `EXUVIA_DB` | per-project SQLite | where run history, schedules, sessions and code revisions live: `sqlite:///<path>` or `postgresql://…` |
| `EXUVIA_DB_SCOPE` | — | prefix for project scopes in a shared `EXUVIA_DB` (e.g. a user id) |
| `EXUVIA_ARTIFACT_STORE` | local disk | `s3://bucket/prefix`: keep node outputs in an S3-compatible bucket, keyed `<prefix>/<project>/<node>/<sha>.<ext>` |
| `EXUVIA_S3_ENDPOINT` | AWS | e.g. `https://<account>.r2.cloudflarestorage.com`, `https://storage.googleapis.com`, or a MinIO URL |
| `EXUVIA_S3_REGION` | `AWS_REGION`, then botocore's region (`AWS_DEFAULT_REGION`, the profile's), then `us-east-1` | signing region (`auto` for R2 and GCS) |
| `EXUVIA_S3_ADDRESSING` | `path` | `virtual` puts the bucket in the host name |
| `EXUVIA_S3_SIGNING` | `hub` | `proxy`: `EXUVIA_S3_ENDPOINT` is a signing proxy that holds the bucket's credentials, and the hub sends its requests unsigned (see [Storage](storage.md)) |
| `EXUVIA_STORAGE_SHOW_URIS` | `project` | who sees copyable S3 prefixes and object URIs on a project's Storage page: `project` (signed-in project members, never share links), `admin` (hub admins/operator only), or `off` |
| `EXUVIA_URL` | — | default `--url` for CLI commands (`exuvia push`, `exuvia tool`, `exuvia setup`) |
| `EXUVIA_CREDENTIAL_STORE` / `EXUVIA_CREDENTIAL_DIR` | auto | CLI credential backend (`wincred`, `keychain`, `secret-tool`, or `file`) and directory for `file` storage |
| `EXUVIA_RUNNER_HOME` | `~/.exuvia-runner` | state directory for desktop `exuvia runner` approvals |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_SESSION_TOKEN`, `AWS_PROFILE`, web identity, the container endpoint, instance metadata | — | bucket credentials, found by botocore's standard chain and refreshed while the hub runs (see [Storage](storage.md)); requests are SigV4-signed |

## Outputs in an existing bucket

`EXUVIA_ARTIFACT_STORE` does not need a bucket of its own. exuvia only reads
and writes objects under the prefix in the URL, with GetObject, HeadObject,
PutObject, DeleteObject and ListObjectsV2. It never reads or changes bucket
settings (lifecycle rules, policies, CORS, versioning). Its only bulk delete
runs when a project is deleted, and it removes `<prefix>/<project>/`. Two rules
keep it away from everything else in the bucket:

- **Always give a prefix**, e.g. `s3://shared-bucket/exuvia`. With a bare
  `s3://shared-bucket`, project folders sit at the bucket root, and deleting
  a project named `logs` deletes whatever else is under `logs/`.
- **One prefix per deployment**, e.g. `s3://shared-bucket/exuvia-prod` and
  `s3://shared-bucket/exuvia-staging`. Object keys use the project id and not
  `EXUVIA_DB_SCOPE`, so two hubs on the same prefix that both have a project
  `demo` overwrite each other's outputs, and deleting `demo` on one deletes
  the other's outputs too.

Credentials can then be limited to the prefix: [Storage](storage.md)
has an IAM policy that allows exactly the calls exuvia makes there.

## Backups in a bucket

With `EXUVIA_BACKUP_S3=s3://my-backups/hub-prod` a hub exports itself to an
S3-compatible bucket every hour, as `exuvia-hub-<UTC time>.tar.gz`. Each one
is what `GET /api/hub/export` downloads: every project with its code, run
history, schedules and chats, and the user list, sharing and groups. The
[backup to git](execution-model.md#or-the-hub-backs-itself-up-admin--backup-to-git)
holds only code.

The bucket is reached as the one for outputs is: the same `EXUVIA_S3_*`
settings and the same credentials ([Storage](storage.md) says where they are
found, and has an IAM policy to copy with this bucket and prefix in it). Node
processes then start without those credentials, as with
`EXUVIA_ARTIFACT_STORE`. Give each hub a prefix of its own, which is not a
folder under the prefix of the outputs: deleting a project deletes the folder
of its name there.

**What is not in it**

- Outputs that are already in `EXUVIA_ARTIFACT_STORE`: the restored hub reads
  them from there. Without that setting every output is in every backup, which
  S3 takes only up to 5 GiB, and the hub needs room for one in its temporary
  folder.
- Run history, chats and people when `EXUVIA_DB` is a Postgres: back that
  database up itself.

**Keep the bucket private.** Without `EXUVIA_SECRETS_KEY` each backup carries
the keys that open the secrets in it. With it, they stay encrypted and the key
is not in the backup, so keep a copy of it somewhere else: a restored hub
needs the same one.

**How long they are kept.** Every backup of the last 24 hours, and the first
one of each of the `EXUVIA_BACKUP_S3_KEEP_DAYS` (30) most recent days that have
one; `0` keeps them all. Old ones are deleted only after a new one has been
uploaded, and nothing else in the bucket is touched. Credentials that may not
delete are fine: the backups are made, and the admin page says that the old
ones stay.

**A cheaper storage class.** `EXUVIA_BACKUP_S3_CLASS` is for the one backup a
day that is kept for days. The rest stay in the bucket's default class,
because a cheaper class bills an object for a minimum time however soon it is
deleted: a day of hourly backups in Glacier would be billed for 90 days each.
Set `EXUVIA_BACKUP_S3_KEEP_DAYS` to at least that time; keeping them for less
costs the same.

| Class | Billed for at least | To restore one |
|---|---|---|
| `STANDARD_IA` | 30 days | at once |
| `GLACIER_IR` | 90 days | at once |
| `GLACIER` (Flexible Retrieval) | 90 days | `aws s3api restore-object` first, then wait minutes to hours |
| `DEEP_ARCHIVE` | 180 days | the same, and wait up to two days |

`GLACIER_IR` is the one to start with: it can be read at once when a hub is
lost. These are AWS's names and terms; other stores have their own (R2 has
`STANDARD_IA`), and one the store does not know fails the backup with its
answer.

**When one fails** the hub tries again after 5, 10, 20, 40, then every 60
minutes. Admin → Export and import shows why, lists every backup in the bucket
with a download, and has "Back up now". A host that stops idle hubs sees
`backing_up` in `GET /api/hub/state` while one is made; one that was missed
while the hub was stopped is made when it starts.

**To restore a hub**, start an empty one with the same settings (the same
`EXUVIA_SECRETS_KEY` above all). It sees the same bucket, and makes no backup
while it has no projects. Then, in Admin → Export and import, download a backup
and import it, or:

```bash
curl -H "Authorization: Bearer $EXUVIA_API_TOKEN" https://hub.example.com/api/admin/s3-backup
curl -H "Authorization: Bearer $EXUVIA_API_TOKEN" -o hub.tar.gz \
  https://hub.example.com/api/admin/s3-backup/exuvia-hub-20270102T150000Z.tar.gz
curl -H "Authorization: Bearer $EXUVIA_API_TOKEN" --data-binary @hub.tar.gz \
  https://hub.example.com/api/hub/import
```

An import replaces the projects of the same name, and the user list and
sharing. Try one on a spare hub before you need it, without
`EXUVIA_BACKUP_S3`, so that it adds no backups of its own.

| API (admins) | |
|---|---|
| `GET /api/admin/s3-backup` | where they go, how the last one went, when the next is due and every one in the bucket |
| `POST /api/admin/s3-backup/run` | back up now (`{"wait": true}` answers how it went) |
| `GET /api/admin/s3-backup/<name>` | download one |
