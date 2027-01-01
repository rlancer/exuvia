# Architecture: control plane + executors

![The UI and API talk to the control plane (exuvia serve): graph, freshness, scheduler, run history, agent and the artifacts in .exuvia/. Through the Executor interface it runs nodes on a LocalExecutor (default, a warm subprocess pool) or a RemoteExecutor, which sends them over HTTP to exuvia executor, a stateless container.](https://exuvia.run/diagrams/architecture.svg)

The **control plane** is the only stateful part. **Executors** run one node
at a time and return a content-addressed artifact; they hold no project state.

- **Local (default):** a pool of pre-warmed, single-use subprocesses on the
  same machine (`EXUVIA_MAX_PARALLEL`, 4, per project). A hub keeps one
  pool for all its projects (`EXUVIA_HUB_WARM_RUNNERS`, by default
  `EXUVIA_MAX_PARALLEL`), warmed as it starts: a warm runner holds nothing
  of a project until it is handed a run, and each is about 55 MB, so a hub
  of many projects keeps a few warm, not a few per project. A run that finds
  none warm starts its own, about a second slower; raise the setting for
  hubs whose projects often run in bursts (many schedules due in the same
  minute).
- **Remote:** `exuvia executor` is a plain HTTP service — the same image runs
  on Cloudflare Containers, Fly, Cloud Run, Kubernetes, or a box under a desk.
  Point a control plane at it with `--executor URL` / `EXUVIA_EXECUTOR_URL`.
  Every request flows control plane → executor (project zip, upstream
  artifacts in; logs and artifact out), so a laptop can drive a cloud
  executor without being reachable from it. Project bundles are hash-verified
  and cached on the executor, so unchanged code is not re-sent. So are the
  files of a [partitioned](partitioned-nodes.md)
  input: a run sends only the ones the executor lacks, and the executor drops
  a file no run has used for `EXUVIA_CHUNK_TTL_DAYS` (default 7). exuvia
  doesn't start or stop executors as load changes: scaling them is up to the
  platform they run on.

Executor protocol (bearer `EXUVIA_EXECUTOR_TOKEN`):

| Route | |
|---|---|
| `HEAD/GET/PUT /v1/bundles/{hash}` | check, fetch, or upload a cached project version (zip, verified against the hash) |
| `PUT /v1/runs/{id}/inputs/{dep}` | upload an upstream artifact |
| `PUT /v1/runs/{id}/input-files/{file_id}`, `POST .../failed` | stream an on-demand upstream folder/source file to the executor, or report it unavailable |
| `POST /v1/chunks/missing`, `PUT /v1/chunks/{hash}` | which files of a partitioned input it lacks / upload one (verified against the hash, kept across runs) |
| `POST /v1/runs/{id}` | run; NDJSON response: `{"type":"log"}`, `{"type":"progress"}` and on-demand `{"type":"file"}` lines, then one `{"type":"result"}` |
| `GET /v1/runs/{id}/output` | download the artifact (control plane re-verifies its hash) |
| `GET /v1/runs/{id}/files/{name}` | download a file the node [attached](nodes.md) (verified the same way) |
| `GET /v1/runs/{id}/saved/{name}` | download rows or state saved mid-run by [`exuvia.save`](partitioned-nodes.md) |
| `POST /v1/runs/{id}/cancel`, `DELETE /v1/runs/{id}` | cancel / clean up |
| `GET /healthz` | liveness, and the [worker pool](isolation.md) it is in |

A request for a pool names it in `X-Exuvia-Pool`; an executor in another pool, or in
none, answers 409.
