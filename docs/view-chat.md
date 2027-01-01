# A chat inside a view

A [view](views.md) can have a chat with the project's [agent](agent.md) that
is part of its own page: a question box in a dashboard, a "What changed?"
button beside a chart, an assistant down the side. You draw it. `useAgent()`
gives the view the messages and a way to ask, and nothing of the workbench
comes with it.

The chat only reads. It answers from the project's outputs, code and runs,
writes its own SQL to find an answer, and draws tables and charts. It cannot
change the project or run a node, whoever is looking, an editor included.

## Adding one

List `"ask"` in `actions` in the view.json:

```json
{ "reads": ["costs"], "actions": ["ask"] }
```

Then draw it in the view:

```tsx
import { useState } from "react";
import { AgentAnswer, useAgent, useAgentContext } from "exuvia";

export function Assistant({ region }: { region: string }) {
  const chat = useAgent();
  const [text, setText] = useState("");
  useAgentContext({ region }); // what is picked in the view, so "this" means it
  if (!chat.available) return null;
  return (
    <aside>
      {chat.messages.map((m) => <AgentAnswer key={m.id} message={m} />)}
      {chat.busy && <p role="status">{chat.step ?? "Thinking"}…</p>}
      <form onSubmit={(e) => { e.preventDefault(); setText(""); void chat.ask(text); }}>
        <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Ask about these costs" />
        {chat.busy
          ? <button type="button" onClick={() => void chat.stop()}>Stop</button>
          : <button disabled={!text.trim()}>Ask</button>}
      </form>
    </aside>
  );
}
```

A button can ask a question of its own, and `ask` resolves with the whole
answer, for a view that wants no conversation on screen:

```tsx
<button onClick={async () => setNote((await ask("In one sentence, what changed since last month?")).text)}>
  What changed?
</button>
```

## What the SDK has

| | |
|---|---|
| `useAgent()` | `{available, messages, busy, step, ask, stop, reset, request, requested}`, kept up to date as the answer is written |
| `available` | whether this person can ask here, now: the view lists `ask`, they may chat, and the server has a model. `useSession().actions.ask` is the same. Show nothing, or say so, where it is false |
| `messages` | what was asked and answered, oldest first (below) |
| `busy`, `step` | an answer is on its way; what the agent is doing in a few words ("querying the data"), or null while it thinks or writes |
| `ask(text)` | asks, and resolves with the agent's message once it is whole. Also a plain function: `import { ask } from "exuvia"` |
| `stop()`, `reset()` | stop the answer, keeping what came; begin a new conversation. Plain functions: `stopAgent()`, `resetAgent()` |
| `request`, `requested` | for a viewer the project's owner has not let chat: `request()` opens exuvia's own dialog, where they can ask the owner for it, and is null where there is nothing to ask for; `requested` is true once they have |
| `<AgentAnswer message={m} />` | a message in the view's colours: its Markdown, charts and tables. `tableRows` (20) is how many rows of a table show at first, and `colors` the colours of a chart's categories; it takes `className` and `style` |

A message is `{id, role, text, parts, status, error}`:

- `role` is `user` or `agent`, and `text` its words, as Markdown.
- `parts` has the words and the figures in order, to draw them yourself:
  `{type: "text", text}` or `{type: "figure", figure}`. A figure is `{id, title,
  chart, columns, rows, sql, truncated, error}`: `chart` is a Vega-Lite spec
  without its data, or null for a table, and `rows` are plain objects.
- `status` is `working`, `done`, `stopped` or `failed`. A question that could
  not be asked is a `failed` message too, with the reason in `error`, so one
  place shows both. `ask` itself throws only for an empty question, or while
  another is being answered.

An answer's text, tables and charts take their colours from the page's theme
variables (`--accent`, `--panel`, `--panel-2`, `--line`, `--text`, `--muted`,
plus `--mono` for inline code and `--failed` for errors). A view with colours
of its own sets those on the element around it, and passes `colors` for charts
of several things:

```css
.page { --accent: #e58a5b; --panel: #281d18; --panel-2: #35271f; --line: #46342a; --text: #f4e9dd; --muted: #b9a38f; }
```

The agent is told which view it is in, the run parameters the view shows and
what [`useAgentContext`](views.md#rendering-a-view) says. What it should know
of the data goes in the project's `AGENTS.md`, as for any chat.

A view with a chat of its own, shown as an app, has no **Ask** button of
exuvia's over it. So a view that viewers open should also offer them the
request:

```tsx
if (chat.request) return <button onClick={chat.request}>Ask for the assistant</button>;
if (chat.requested) return <p>You asked for the assistant. Reload once the owner has said yes.</p>;
if (!chat.available) return null;
```

## Who can use it

An editor of the project, and a viewer where its owner turned on **Chat with
the agent** in the Share dialog
([What viewers can do](hub.md#sharing-projects)). Not someone who came by a
share link, nor someone given a single published app. Each question spends the
server's model account.

- **It only reads.** The server gives such a chat the read-only tools and
  refuses every other at each call, for an editor and the owner too, and it
  reaches none of the person's own MCP servers. A view's code writes the
  questions and reads the answers, so it gets no more than that.
- **A person asks.** `ask` needs a click, or Enter in a form: a view cannot
  ask as it opens or on a timer.
- **One conversation,** for as long as the view is open. The view never sees
  the person's other chats. They find this one under Recent chats in the
  workbench and can go on with it there; the view can't pick it up again
  after that.
- **What it can say.** Anything the project holds that a viewer may read, not
  only the nodes in the view's `reads`.
