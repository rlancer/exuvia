# Review a decision with three local Codex sessions

Push a brief once. Two independent Codex CLI sessions propose a plan and
identify risks in parallel. A third reads the original task and both answers
and recommends a first step and a stopping condition.

```text
       ┌─ proposal ─┐
brief ─┼─ risks ────┼─ decision
       └────────────┘
```

## Try it in a terminal

Use a recent [Codex CLI](https://developers.openai.com/codex/cli/) on your
PATH and sign in with ChatGPT on the same computer and OS account that runs
Exuvia. From the repository root, run the following commands.

```bash
codex login status  # if needed, run codex login and choose ChatGPT
uv run python examples/cli_agents/demo.py
uv run python examples/cli_agents/demo.py "We have two days to test demand for a bike repair pop-up. What should we try?"
```

The first command that runs the demo uses [brief.json](brief.json). Each
new task normally starts three sessions and prints all three answers.
Exuvia reuses fresh results when you repeat the same task. The demo pushes
with the automatic cascade held, then requests `decision` and waits for its
dependencies. Each agent has a five-minute timeout. A failed review stops
the decision step.

The CLI runs locally and sends the prompt to OpenAI. Your ChatGPT plan's
Codex usage limits and any additional credits apply. The example checks for
a ChatGPT login, removes API key overrides, and requires ChatGPT auth for
`codex exec`. If the session has expired, run `codex login` again. If
`--ignore-user-config` is unrecognized, update Codex CLI.

## Watch the graph run

As an alternative to `demo.py`, start the workbench in one terminal.

```bash
uv run exuvia serve examples/cli_agents
```

Open [the workbench](http://127.0.0.1:7420), then push a changed brief
from a second terminal. Edit the `task` string in the file to try a new
question.

```bash
uv run exuvia push brief examples/cli_agents/brief.json --url http://127.0.0.1:7420
```

This push automatically runs downstream nodes. Select a node's **Data**
tab to read its answer. Run history and outputs persist under `.exuvia/`.
Use one brief at a time. Stop the server before using the standalone demo
on the same project.

## Run the reviewers on people's desktops

On a hub, each review can run on the desktop of someone signed in to Codex,
with their own login, while the graph and its history stay on the hub. In
[proposal.py](nodes/proposal.py) and [risks.py](nodes/risks.py), change the
decorator:

```python
@exuvia.node(timeout=300, runs_on="reviewer")
```

Then each reviewer starts a runner with their own agent token from the
workbench's account menu, and approves the code when it asks:

```bash
EXUVIA_API_TOKEN=... uv run exuvia runner --url https://exuvia.example.com --label reviewer
```

A runner takes one run at a time, so two runners share the two reviews and
one does both in turn. `decision` still runs where the hub runs its nodes:
give it `runs_on` too if Codex isn't signed in there. `demo.py` needs no
server, so it can't hand runs to a runner: push the brief to the hub instead.

Approving covers the code and not the brief. Anyone who can push a brief
can prompt Codex on a reviewer's machine, which is why the helper keeps the
shell tool off and the sandbox read-only. See
[Runners](../../docs/push-nodes.md#runners-nodes-that-run-on-someones-desktop).

## Customize the roles

Edit the prompts in [proposal.py](nodes/proposal.py), [risks.py](nodes/risks.py)
and [decision.py](nodes/decision.py). [The CLI helper](lib/agents.py) passes
input on stdin and reads only the final message. Sessions start in separate
temporary directories with read-only sandboxing and the shell tool disabled.
They work from the supplied text and cannot collaborate through a shared
checkout.

Use this example on a trusted personal machine with the local executor.
Anyone who can push a brief can use your Codex allowance. Only submit
material you can send to the provider and retain in the project.
