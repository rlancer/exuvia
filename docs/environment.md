# Environment variables and secrets

API keys, tokens and settings your nodes read go in the project's
**Environment** (on the **Settings** page, the gear in the top bar, where **Manage
variables** opens the dialog), not in the code. Every node gets them in `os.environ`:

```python
import os

import exuvia


@exuvia.node(schedule="0 18 * * 1-5")
def rates():
    import requests

    key = os.environ["FRED_API_KEY"]
    ...
```

- **Secret or plain.** A variable is secret unless you untick **Secret**.
  Once a secret is saved its value is never shown again, to you, to anyone
  the project is shared with or to the agent: the workbench, the API and the
  agent's `list_env` tool give its name only. To change it, type a new value.
  A plain variable (a region, a base URL) shows its value to anyone who can
  open the project. Tick **Don't let agents propose changes** on a plain
  variable to lock it so only a person can change it (`request_env` proposals
  are refused).
- **Secrets stay out of run logs.** Wherever a secret's value shows up in
  what a node prints, or in a run's error, it is replaced with `***` before
  the log is saved, streamed or read by the agent. A multi-line secret (a PEM
  key) is masked line by line. A value shorter than 4 characters is not
  looked for, a secret a node transforms (encodes, slices) is not
  recognized, and a node's output is never masked, so don't print a secret
  or return it.
- **Where they apply.** Every run started after a change, on the local
  executor or a remote one (they travel with each run; a `.env` never
  reaches a remote executor). A project's variable wins over the server's
  variable of the same name, and over the project's `.env`. Changing one
  doesn't make nodes stale: run the nodes that read it to use the new value.
- **A model key for a node.** The server's `ANTHROPIC_API_KEY` and other
  model keys are the agent's, and no node gets them (see "Execution model"). A
  node that calls a model itself reads the key from a variable set here,
  which can hold the same key.
- **Shared by a group.** On a hub, a project in a group also gets the
  group's variables (see [Groups](hub.md#groups-shared-access-and-secrets)). When a
  name is set in more than one place, the project's own variable wins, then
  the group's, then the hub's, then the server's environment. The
  Environment dialog lists what the group gives, read-only and marked with
  the group's name (and *overridden* where the project sets the same name),
  and `GET /api/env` returns them as `inherited`, beside the project's own
  `variables`.
- **Shared by the whole hub, or granted per project.** A hub's admins can set
  variables every project on the hub gets (see
  [Variables for every project](hub.md#variables-for-every-project)), listed
  under **From the hub** (`inherited` with `source: "hub"`). They can also
  register named secrets (including multi-line keys loaded from files) and
  database logins under **Admin → Secrets** and **Admin → Databases** and
  approve projects one at a time (see
  [Project grants for secrets and databases](hub.md#project-grants-for-secrets-and-databases));
  approved grants appear in the Environment dialog too.
- **Who can change them.** Anyone who can edit the project. Viewers of a
  shared project can read the names and the plain values (`GET /api/env`,
  `list_env`), never a secret.
- **What a project cannot set.** exuvia's own settings, which nodes never
  get (`EXUVIA_*`, `PORTKEY_*`, package index credentials
  `UV_INDEX_<NAME>_USERNAME` / `_PASSWORD`), and the variables that decide
  how a run starts (`PATH`, `PYTHONPATH`, `PYTHONHOME`, `PYTHONSAFEPATH`,
  `PYTHONUSERBASE`, `VIRTUAL_ENV`). A name is letters, digits and
  underscores; a value is up to 32,768 characters; a project holds up to 200.
- **Several lines are fine.** A PEM key, a certificate chain or a service
  account's JSON goes in as it is: paste it, or load the file with **Or
  load it from a file**. When a value is saved its line endings become
  `\n` (a key pasted or loaded from Windows works) and surrounding
  whitespace and blank lines are dropped; a value of several lines then
  ends with exactly one newline, as PEM parsers and OpenSSH expect. JSON
  escapes such as `\n` inside a string are left as they are.
- **Where they are kept.** In the project's records database (see
  [Records](records.md)): `.exuvia/exuvia.db`,
  or the shared `EXUVIA_DB` on a hub, each project with its own. The code
  download never includes them.

## Encryption

Secrets are encrypted before they are saved, and decrypted only to start a
run: the database, its backups and a Postgres dump hold
`enc:v1:<key id>:<token>`, never a value. Plain variables are stored as
they are. The encryption is Fernet (AES-128 in CBC mode with an
HMAC-SHA256, from the `cryptography` package).

**The key.** With nothing set up, exuvia makes a key for each project the
first time it saves a secret, in `.exuvia/secrets.key` (readable only by
its owner), apart from the database. That keeps secrets out of a shared
`EXUVIA_DB` and out of database dumps, but anyone who has the project's
folder has its key too, and a hub's exports carry each project's key so
that a restore keeps its secrets.

For real protection, give the server its own key, kept outside the data
(a Docker or Kubernetes secret, a secret manager):

```bash
exuvia secrets-key              # prints a new key
EXUVIA_SECRETS_KEY=<that key>   # or EXUVIA_SECRETS_KEY_FILE=/run/secrets/exuvia_secrets_key
```

With `EXUVIA_SECRETS_KEY` set, every project's secrets are encrypted with
it, no key file is made, and a hub's export holds only encrypted values:
it needs the same key to be read. A malformed key stops exuvia at start.
Remote executors never need the key, since a run arrives with its values
decrypted (over the executor's authenticated connection).

**Changing keys.** List several keys, comma-separated, newest first:
`EXUVIA_SECRETS_KEY=<new>,<old>`. The first encrypts and all of them
decrypt; when a project loads, its secrets are encrypted again with the
first, after which the old key can go. Setting `EXUVIA_SECRETS_KEY` on a
server whose projects have their own key files works the same way: the
files still decrypt, and each project's secrets move to the server's key
when it loads. Secrets saved before encryption existed are encrypted the
same way, on load.

**A lost key.** A secret no key on the server can decrypt is never
guessed at: the workbench marks it *Can't be decrypted*, the API and
`list_env` give it `readable: false`, and runs go without it, with a line
at the top of their log saying so. Put the key back (`EXUVIA_SECRETS_KEY`,
or the project's `.exuvia/secrets.key`), or enter the value again.

**Secret managers.** exuvia doesn't call Vault or a cloud's secret manager
itself. Have its agent write the value to a file: the server's own settings
read one ([Secrets from files](deploying.md#secrets-from-files)), and so do
[database logins](hub.md#database-logins-from-files). A project's own
variables are entered here.

## When the agent needs a key

The agent (the built-in one, or yours over MCP) can see which variables
exist, and writes nodes that read them by name. It never sees or sends a
secret's value, and it has no tool to set one. When a node needs a key that
isn't set, it calls `request_secret` with the name and why, and you enter
the value yourself:

- **In the built-in agent's chat.** It asks on a card with a field for the
  value, which is stored encrypted and is no part of the conversation.
- **In the workbench.** The request waits under **Environment** on the
  **Settings** page (a count on the gear, and a banner with
  **Set it** and **Dismiss**), and the agent
  passes on a link that opens the dialog on it: `<project>/#env=FRED_API_KEY`.
- **Through your MCP client.** Over `exuvia mcp --url`, a client that
  supports MCP's URL elicitation asks you directly whether to open that
  link. The value is typed in the workbench, never in the client, which is
  what URL elicitation is for. Both the 2025-11-25 protocol
  (`elicitation/create`) and the 2026-07-28 one (an `input_required`
  result) work. Clients without it, and the built-in `/mcp` endpoint
  (stateless, so it can't ask the client anything), get the link and the
  terminal command in the tool's answer instead.
- **From your own terminal,** with `exuvia env set` (below).

Setting the variable, from anywhere, answers the request. A request lives
in the server's memory: a restart drops it, and the agent asks again.

## When the agent wants a setting changed

A plain variable is often a switch a node reads, and a switch is often a
safety gate (`AUTO_PUBLISH_ENABLED`, say, that lets a node publish
publicly). The agent can read it with `list_env` but never sets it: it
calls `request_env` with the name, the new value and why, and you approve
or decline it:

- **In the built-in agent's chat.** The proposal is a card there, with the
  value now, the one proposed, the reason, **Approve** and **Decline**.
  [The agent goes on](agent.md) once you have approved.
- **In the workbench.** The proposal waits under **Environment** on the
  **Settings** page, and in the Environment dialog, with the
  value now, the value proposed and the reason, and **Approve** and
  **Decline**. Nothing changes until you approve. The agent passes on the
  link to it (`<project>/#env=AUTO_PUBLISH_ENABLED`), and over
  `exuvia mcp --url` a client with URL elicitation asks you whether to open
  it, as for a secret. Approving sets the project's own plain variable to
  the value you were shown: if the agent proposed another one in between,
  nothing is set and you look again. A value the project gets from its
  group or the hub is replaced by the project's own.
- **On a project folder** (`exuvia mcp` with no workbench), the agent
  gives you the command, `exuvia env set NAME --plain`, and the value to
  type.

The agent calls `request_env` again with the same value to learn the
answer: `pending`, `approved` (or `set`, when it already has the value) or
`declined`, which it is told not to ask again unless you tell it to. A
secret is refused (a value proposed here is shown and kept in the clear;
`request_secret` is for those), and a plain variable locked with **Don't let
agents propose changes** is refused too. A proposal, like a request, lives in
the server's memory.

## From a terminal: `exuvia env`

```bash
exuvia env set FRED_API_KEY --url https://exuvia.example.com/p/research   # asks for it, not shown
exuvia env set SIGNING_KEY --from-file signing.pem                         # the project in this folder
exuvia env set REGION --plain --stdin <<< eu-west-1
exuvia env list --url https://exuvia.example.com/p/research
exuvia env rm OLD_KEY
```

- **The value is never an argument,** where your shell's history and `ps`
  would keep it: `exuvia env set NAME=value` is refused. It is asked for
  without being shown, or read from `--from-file` (a PEM key, which a
  one-line prompt can't take) or `--stdin`. With no terminal to ask on and
  neither of those, it refuses, so a script or an agent driving the
  command can't send one by accident.
- **`--url`** is a running exuvia: an `exuvia serve`, or a hub project at
  `<hub>/p/<project>`. The request carries `EXUVIA_API_TOKEN` (or
  `_FILE`): the server's token, or your own agent token, which acts as you.
  Only HTTPS is used for another machine; plain `http` is for this one
  (`localhost`), unless you pass `--allow-http` for a private network.
- **Without `--url`** it opens the project folder (default `.`) the way
  the server does, reading `EXUVIA_SECRETS_KEY` from the environment or the
  project's `.env`. It is safe while a server runs the same project: it
  changes the variables and nothing else, and the server uses them on the
  next run.
- `list` shows names and plain values, never a secret, and the requests
  waiting to be set. For a hub project it also lists what its group and the
  hub give.
- **`--group <id>`** works on a hub group's variables instead: `--url` is
  then the hub's address (`exuvia env set SHARED_TOKEN --url
  https://exuvia.example.com --group g1a2b3c4d5e6`). The group's id is on
  its page in the hub and in `/api/groups`.
- **`--hub`** works on the hub's own variables, which every project on it
  gets: `--url` is the hub's address (`exuvia env set LLM_GATEWAY_KEY --url
  https://exuvia.example.com --hub`). Only an admin's agent token or the
  hub's API token can change them.

A `.env` in the project folder still works for `exuvia serve`, which reads
it at start.
