# Storage: every output kept, as Parquet

A project is its own small data lake. Every run of every node stores what it
returned as a Parquet file, beside a record of the code and the inputs that
made it, on the project's disk or in a bucket of yours, and all of it can be
read with SQL: from the workbench, by the agent, from your own apps, or by
anything that reads Parquet. There is nothing to set up first: no table
format to pick, no catalog to run, no query engine to host, and no job that
copies results somewhere they can be queried.

**What is kept**

- **Every output, as a file named by its content.** A run writes its result
  to `.exuvia/artifacts/<node>/<digest>.parquet` (a JSON value as `.json`,
  several outputs as one `.zip` with a member each). The name is a hash of
  the bytes, so a file never changes once written, and a run that returns
  the same rows in the same order writes the same file: nothing new is
  stored, and nothing downstream runs again (see "Execution model").
- **Nothing is overwritten, and every output is kept unless you say
  otherwise.** A new run's output is a new file beside the last, and every
  earlier one stays readable: `?run_id=` on `GET /api/nodes/{name}/data`
  and `/export`, a run's Download in the Runs tab, or the file itself
  (below). Outputs go only when their project is deleted, or when its
  owner or a hub admin sets a retention policy and applies it, which
  expires earlier outputs and never the current one (see [Output retention
  and expiration](#output-retention-and-expiration)).
- **Each output knows its code.** A run records the hash of the code it ran
  and the outputs it read, and every saved version of the code is kept
  under the same hash, so any number in any output can be traced to the
  file that made it (see "Execution model").
- **One output per run date.** A node that reads a run parameter keeps one
  output per value, and `<node>__runs` reads all of them as one table, with
  a column per parameter (see "Run parameters and replays").
- **A history that grows each run.** A partitioned node keeps one output
  that each run adds to, a day (or any value) at a time: a run replaces the
  partitions it returns and keeps the rest, or, with `merge=True`, updates
  and inserts rows by key. Rows identical to what is stored write nothing
  (see "Partitioned nodes").
- **No row twice.** A `key` is checked on every output before it is stored,
  across the whole history of a partitioned node; a run that would store a
  duplicate fails and the previous output stays (see "Keys").
- **Compacted as it grows.** Each file costs a reader a little, so once a
  partitioned output has more than `EXUVIA_COMPACT_AFTER` (default 30)
  files beyond one per year, each year's files are merged into one.
  Compaction moves rows between files and nothing else: the output keeps
  its id, nothing goes stale, and every earlier version of the file list
  stays in the records, so an earlier run's output still reads as it was.

**The files.** Tables are written as current Parquet: format version 2.6,
v2 data pages, zstd compression, page indexes (readers skip pages they
don't need) and page checksums. pyarrow, pandas and DuckDB read them as
they are, and so does DuckDB-Wasm in a browser. Paths are stored
relative to the project, so a project folder can be moved or restored with
its outputs. A push node's uploads and a runner's outputs land here like
any other run's.

**Sort by what you filter on.** Exuvia stores a DataFrame's rows in the
order the node returns them. Readers skip the row groups and pages whose
min and max can't match a filter, which works only when the rows they
want sit together. So return the frame sorted by the column most queries
filter on, usually the date (`df.sort_values("date")`). On 5 million rows
in a test, a filter on one day ran 7 times faster against a sorted file
than an unsorted one, and the sorted file was 30% smaller.

**Where they live.** By default, in the project's `.exuvia/` folder. Set
`EXUVIA_ARTIFACT_STORE=s3://bucket/prefix` and an S3-compatible bucket (AWS
S3, Cloudflare R2, MinIO, ...) becomes the durable copy: each output is
uploaded when its run finishes, under
`<prefix>/<project>/<node>/<digest>.<ext>`, queries stream Parquet directly
from the bucket into DuckDB's in-memory cache, and uploaded local scratch
copies are swept automatically after 15 minutes idle. The bucket can be one you
already use: [Outputs in an existing bucket](deploying.md#outputs-in-an-existing-bucket)
says what exuvia touches in it and how to limit its credentials to its
prefix, and the [Settings](deploying.md#settings) table under Deploying
lists the `EXUVIA_S3_*` settings. Downloads are checked: an output is read
in ranged GETs of at most 8 MiB, four at a time, each answer must be
exactly the range asked for, and the file must hash to the digest in its
name, or the download fails and leaves nothing behind. A part whose
connection drops, or that the store answers with a 5xx, is asked for up
to twice more first. The small rows beside the files (runs,
schedules, code versions, conversations) go to SQLite or Postgres: see
"Records".

**The bucket's credentials.** exuvia finds them the way the AWS CLI and
boto3 do, with botocore's standard chain, in this order:
`AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` / `AWS_SESSION_TOKEN`; the
profile in `AWS_PROFILE` (or `default`) in the shared `~/.aws/credentials`
and `~/.aws/config` files, including its `credential_process`, SSO
(IAM Identity Center) or assume-role settings; web identity, `AWS_ROLE_ARN`
with `AWS_WEB_IDENTITY_TOKEN_FILE`, which EKS sets for IRSA; the container
endpoint, which ECS sets for a task role and EKS for Pod Identity; and EC2
instance metadata (IMDSv2) for an instance profile.

- **Refreshed while the hub runs.** The chain runs when the bucket is first
  used, not at start. Temporary credentials (a role, web identity, the
  container endpoint, instance metadata, SSO) are fetched again before they
  expire, and every request is signed with the keys of that moment, so a
  hub runs for weeks on credentials that last an hour. If S3 refuses a
  request's keys anyway (`ExpiredToken`, `InvalidToken`,
  `TokenRefreshRequired`, `InvalidAccessKeyId`), the chain runs again and
  the request is sent once more with what it finds.
- **None found.** A hub with a bucket and no credentials anywhere runs, but
  each upload fails with `no AWS credentials found for the artifact store`,
  naming where botocore looked; the outputs stay on local disk, a hub export
  carries them, and the project uploads them when it next loads (after a
  restart, say) with credentials in place. Off EC2, the
  instance metadata step waits up to `AWS_METADATA_SERVICE_TIMEOUT`
  (1 second) for an answer; `AWS_EC2_METADATA_DISABLED=true` skips it.
- **Region.** `EXUVIA_S3_REGION`, then `AWS_REGION`, then botocore's
  (`AWS_DEFAULT_REGION`, the profile's `region`), then `us-east-1`.
- **Other S3-compatible stores** (R2, Google Cloud Storage, MinIO, ...) usually
  take an access key and secret in `AWS_ACCESS_KEY_ID` and
  `AWS_SECRET_ACCESS_KEY`, with `EXUVIA_S3_ENDPOINT` set (`https://storage.googleapis.com`
  for GCS with a service account HMAC key) and, for R2 and GCS,
  `EXUVIA_S3_REGION=auto`.
- **A signing proxy that holds the credentials.** With
  `EXUVIA_S3_SIGNING=proxy`, `EXUVIA_S3_ENDPOINT` is a proxy of yours that
  keeps the bucket's credentials, limits requests to the prefix and signs
  each one before passing it on to S3. The hub then has no AWS credentials
  and never looks for any. It sends every request with its
  `x-amz-content-sha256` (the payload hash the proxy signs over) and
  `x-amz-date`, and no `Authorization`. A refusal is the proxy's answer: the
  hub does not retry it. The mode needs `EXUVIA_S3_ENDPOINT`; without it the
  hub stops on the first use of the store rather than send unsigned requests
  to AWS. This keeps the credentials out of the hub's process altogether, and
  so out of node code under the local executor too.

The admin page's Storage section says which source the credentials came
from (botocore's name for it, never a key).

**Scope them to the prefix.** exuvia makes five calls, all on objects
under its prefix: PutObject (one request per output, never multipart),
HeadObject and ranged GetObject to download, DeleteObject, and
ListObjectsV2 under `<prefix>/<project>/` when a project is deleted. It
never reads or changes the bucket's settings. So this policy, for
`EXUVIA_ARTIFACT_STORE=s3://shared-bucket/exuvia`, is all it needs
(`s3:GetObject` covers HEAD as well as GET):

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": ["s3:GetObject", "s3:PutObject", "s3:DeleteObject"],
      "Resource": "arn:aws:s3:::shared-bucket/exuvia/*"
    },
    {
      "Effect": "Allow",
      "Action": "s3:ListBucket",
      "Resource": "arn:aws:s3:::shared-bucket",
      "Condition": {"StringLike": {"s3:prefix": "exuvia/*"}}
    }
  ]
}
```

Attach it to the role the hub runs as (the IRSA or Pod Identity role, the
ECS task role, the instance profile) or to the IAM user whose keys it is
given. A bucket encrypted with a KMS key of your own also needs
`kms:GenerateDataKey` and `kms:Decrypt` on that key. With the list
permission limited to the prefix, S3 answers a HEAD for an object that is
not there with 403 rather than 404; exuvia reports either as an output it
could not download. [Outputs in an existing bucket](deploying.md#outputs-in-an-existing-bucket)
says how to share a bucket safely.

**Kept from node code.** With a bucket configured (`EXUVIA_ARTIFACT_STORE`, or
`EXUVIA_BACKUP_S3` for the hub's [backups](deploying.md#backups-in-a-bucket)), a node's process starts
without any variable that leads to the hub's credentials: the keys
(`AWS_ACCESS_KEY_ID`, `AWS_SECRET_ACCESS_KEY`, `AWS_SESSION_TOKEN`,
`AWS_SECURITY_TOKEN`, `AWS_CREDENTIAL_EXPIRATION`), the profile and its
files (`AWS_PROFILE`, `AWS_DEFAULT_PROFILE`, `AWS_SHARED_CREDENTIALS_FILE`,
`AWS_CONFIG_FILE`, `AWS_CREDENTIAL_FILE`, `BOTO_CONFIG`), web identity
(`AWS_ROLE_ARN`, `AWS_ROLE_SESSION_NAME`, `AWS_WEB_IDENTITY_TOKEN_FILE`) and
the container endpoint (`AWS_CONTAINER_CREDENTIALS_RELATIVE_URI`,
`AWS_CONTAINER_CREDENTIALS_FULL_URI`, `AWS_CONTAINER_AUTHORIZATION_TOKEN`,
`AWS_CONTAINER_AUTHORIZATION_TOKEN_FILE`), each with its `_FILE` form.
Region settings stay. A node that needs AWS access of its own gets it as a
project, group or hub variable, which a run sets on top. Without a bucket
none of these are exuvia's, and nodes keep them.

That hides the variables, not what they point at. With the local executor,
node code runs as the hub's OS user (see "Execution model"), so it can read
whatever that user can: `~/.aws`, the token file a variable named, and the
instance metadata and container endpoints, which answer anything on the
machine or in the pod that asks. What keeps a node from the bucket's
credentials is a boundary they don't cross:

- **Run nodes on a separate executor** (`EXUVIA_EXECUTOR_URL`, see
  "Architecture"). The hub alone reads and writes the bucket; an executor
  is sent its inputs and hands back its output over HTTP, so give its
  machine, task or pod none of the hub's credentials.
- **On EKS**, bind the IRSA or Pod Identity role to the hub's service
  account only, and run executors under another. Keep the nodes' instance
  role out of reach of pods: IMDSv2 with a hop limit of 1
  (`HttpPutResponseHopLimit`) stops a container from fetching it.
- **On ECS**, give the task role to the hub's task only.
- **On Docker Swarm**, deploy `deploy/swarm-executor.yaml` beside
  `swarm.yaml` ([Compose, Swarm and Kubernetes](deploying.md#compose-swarm-and-kubernetes)):
  nodes run in an `executor` service, and a Swarm secret reaches only the
  services that list it, so give the bucket's keys (or an IAM Roles Anywhere
  workload certificate and private key) to the hub alone. On EC2, the instance
  profile is the one credential a secret can't fence off; the file's comments
  and [Compose, Swarm and Kubernetes](deploying.md#compose-swarm-and-kubernetes)
  cover both the hop limit and IAM Roles Anywhere.
- **On EC2 with nodes in containers**, set the same hop limit of 1, so
  only processes on the host itself, not in a container, reach the
  instance profile.

**Reading it**

| From | How |
|---|---|
| The workbench | A node's Data tab and its notebook cell: every row, filtered with SQL or in words, sorted, queried; Download as CSV, Excel, Parquet or JSON (see "Nodes" and "Downloads") |
| SQL | `query_data` (the agent's, and over MCP) and `POST /api/query`: DuckDB over every node's current output, each a table named after its node, with `<node>__runs` for every parameter set that has run |
| Views | `useTable` and `useQuery` read outputs into your own React UI (see "Views") |
| Your own apps | [Data API](hub.md#data-api-read-only-keys-for-your-own-apps) keys: read-only, one SQL query across the projects a key reads, JSON or Arrow |
| Any Parquet reader | `GET /api/artifacts/{node}/{artifact_id}.parquet`: the stored file, immutable and cacheable, with `Range` requests for readers that fetch only the footer and the columns they need. A partitioned output's files are listed by `GET /api/nodes/{name}/partitions` (see [Binary data](http-api.md#binary-data-arrow-and-parquet)) |

**Storage**, on the workbench's **Settings** page (`#settings`), sums up what the
project keeps on disk; **Open storage** (`#storage`) shows it all: `.exuvia/`
by what is in it (outputs, uploaded folder files under `.files/<sha256>`, rows
kept from unfinished runs via `exuvia.save`, the records database, packages,
caches) beside the project's own files; every node's outputs,
the current one and those kept from earlier runs, with rows and Parquet
compression; the Parquet files' rows, row groups and codecs from their
footers; each partitioned output's files against its compaction limit and
the chunks compaction or corrections replaced; and how many runs, code
versions and conversations the records hold. It reads the disk, the
records and the Parquet footers, never an output's rows.
`GET /api/storage` is the same as JSON, and `POST /api/storage/verify` checks
that every referenced S3 object is present in `EXUVIA_ARTIFACT_STORE`.

**What it is not.** exuvia is the only writer: outputs are made by runs
and pushes, not by other engines writing into a table, and other tools read
the files rather than a table format with a catalog (Iceberg, Delta). To
keep a table in a lake or warehouse up to date from a node, publish to it
(see [Publishing](publishing.md)).
Nothing is ever removed automatically by default, so a node that runs often
grows; Storage shows by how much. For large external catalog reads that
should not be copied into Exuvia's Parquet store, add `-- store: view` to a
SQL node to save only a 200-row preview sample and push downstream filters
straight to the source (see [Bypassing storage for big data](data-sources.md#bypassing-storage-for-big-data)).

## Output retention and expiration

By default, every project keeps all historical outputs forever. Project
owners and hub admins can configure an explicit retention policy under
**Storage** (`#storage`) or via `GET`/`PUT /api/storage/retention`:

- **Policy settings.** Set `keep_versions` (number of superseded versions to
  keep per node and parameter set) and/or `max_age_days` (maximum age for
  superseded outputs), with optional per-node overrides.
- **Protected outputs.** Retention never expires the current output for any
  parameter set, outputs pinned by timeline posts, runs currently in flight,
  or content-addressed files (artifacts, multi-output parts, partition
  chunks, versioned source files) still referenced by a protected run.
- **Preview before applying.** `POST /api/storage/retention/preview` (or
  **Preview expiration** in Storage) reports the exact superseded runs,
  bytes, and files eligible to expire without deleting anything.
  `POST /api/storage/retention/apply` (or **Apply retention**) expires those
  runs, reclaims local and object-store files, invalidates DuckDB and
  in-memory caches, and records an entry in `retention_audits` without
  retaining the expired payload.
- **410 Gone for expired versions.** Requests for an expired output or
  source file return HTTP `410 Gone` (distinct from `404 Not Found`) so
  callers and views know the version existed and was retired.
- **Limits.** Expiration applies only to superseded outputs stored in this
  project. Downstream derived outputs computed earlier, external exports,
  and off-site backups or object-store versioned replicas are not deleted.

