# Hand a brief to a Claude Code cloud session

Push a brief to a hub. A node starts one Claude Code cloud session for it, the
session pushes its answer back, and the last node accepts the answer only if
it belongs to the current brief.

```text
brief ─┬─ session ···> cloud session ···> answer ─┐
       └──────────────────────────────────────────┴─ decision
```

This is for your own Claude account on your own hub. The session uses your
plan's allowance, so don't offer it to other people as a shared service. See
[Anthropic's terms](https://code.claude.com/docs/en/legal-and-compliance).
The API that starts the session is
[experimental](https://platform.claude.com/docs/en/api/claude-code/routines-fire)
and may change. To run agents on people's own machines instead, see the
[local Codex example](../cli_agents/README.md).

**Not yet tried with a real cloud session.** The graph, the request and its errors
are tested against a local stand-in for the API, written from its documentation.
Watch the first run closely.

## Set it up

You need a [hub](../../docs/hub.md) the internet can reach over https, with
this folder as a project.

1. **Let the session push.** In the project, open **Share → Data publishers**
   and make a token for the `answer` node only. The session can then push
   that node and read nothing.
2. **Give the session network access.** At
   [claude.ai/code](https://claude.ai/code), make a cloud environment. Set
   **Network access** to **Limited** and add the hub's domain under **Allowed
   domains**. Under **Network secrets**, add the publisher token as a Bearer
   secret for the hub's domain. The session's requests to the hub then carry
   the token, and the session never sees it. Don't put the token under
   **Environment variables**, which anyone using the environment can read.
3. **Create the task.** At
   [claude.ai/code/routines](https://claude.ai/code/routines), make a task
   with that environment and any small repository. Paste [prompt.md](prompt.md)
   as its prompt, with your hub and project in the address. Choose **API** as
   the trigger, and copy the fire URL and the token, which is shown once.
4. **Let the hub start it.** In the project's environment variables, add
   `ROUTINE_FIRE_URL` and `ROUTINE_FIRE_TOKEN`, the token as a secret.

## Run it

```bash
EXUVIA_API_TOKEN=... uv run exuvia push brief examples/cloud_session/brief.json --url https://HUB/p/PROJECT
```

`session` succeeds as soon as the cloud session exists. Its output is the
link, so open that to watch. `decision` runs again when the answer arrives.

- **`decision` fails while it waits.** A new brief runs it at once, before
  there is an answer. The first time it says that `answer` has not been
  pushed yet, and later that the answer is for another brief. It clears when
  the session pushes. If you have failure alerts on, expect one per brief.
- **The hub can't follow the session.** The API reports no status or result
  and can't cancel. A session that stops without pushing leaves `decision`
  failed, and its link is where you find out why.
- **Pushing the same brief again starts nothing.**

## Before you run `session` again

Every request that gets through starts another session, and the API has no
way to recognize a repeat. So the node has `retries=0`, and its error says
whether a session may have started. After a timeout, look at
[claude.ai/code](https://claude.ai/code) first. **Run stale**, **Run all** and
`exuvia run` all run a failed `session` again, and so does changing its code.
If two sessions do run for one brief, both answers carry its hash, and the
later one stands.

## Change what comes back

The hash of the brief goes out with it and must come back with the answer.
[cloud.py](lib/cloud.py) checks that and the answer's shape, because a push
node's `schema` covers tables and not JSON. To ask for other fields, change
`FIELDS` there and the list in [prompt.md](prompt.md) together.

Anyone who can push a brief can prompt your session. The API marks the brief
as untrusted data and the prompt repeats it, but keep the environment's
access narrow, and treat the answer as text someone else wrote.
