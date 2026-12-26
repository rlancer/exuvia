# Dynamic UI: asking a view, and changing it without breaking it

Status: **items 1 to 3 of the roadmap are built, the rest is a proposal**
(December 2026). "Decisions for
the owner" lists what has to be settled first. Code references are to
`6c3aef9`.

## The aim

Someone publishes a dashboard. Someone else, who may only read it, wants to
ask it a question ("why did March drop?"), or wants it a little different
("split this by region"). Today they can do neither. They should be able to:

1. ask, and get an answer with a chart or a table in it, not only text;
2. change what they see, for themselves, at once;
3. keep that as a view of their own, or suggest it to the people who own the
   dashboard, who accept it or don't.

At no point can they change the dashboard others see, or run code on the hub.

## What there is today

| | Viewer | Editor |
|---|---|---|
| Ask the agent about a view | No: the Agent tab is hidden and `POST /agent` answers 403 | Yes, in the workbench only |
| See a chart or table in the answer | n/a | No: replies are Markdown |
| Try a change to a view | Only by copying the whole project, which arrives with no outputs, no secrets and paused schedules | Every edit is live for everyone as it is saved |
| Keep a variant | In their copy | As a new view in the project |
| Propose a change | Ask for edit access | n/a |

Two audiences sit outside the table. **App-only readers** see approved outputs
of one app, perhaps filtered per person, and never its code. **Share-link
visitors** may not be signed in at all.

## The gaps

**In what the agent can show**

1. **An answer is text** (until item 1 of the roadmap). The chat draws Markdown and one line per tool call.
   `query_data` rows, a chart, `screenshot_view` pictures: the model sees
   them, the person does not.
2. **The agent does not know what you are looking at** (until item 2). A message carries the
   selected node (`AgentReq.selected`) and nothing else: not the open view, its
   parameters, or what is filtered or selected inside it.
3. **It cannot ask with anything but prose** (until item 3). No choices to click, and its
   requests (a variable, a package, a secret) wait on the Settings page, away
   from the conversation that raised them.
4. **A view shown as an app has no chat** (until item 2, for editors). `AppView.tsx` has Tools and nothing
   more, and that is where a dashboard's readers are.
5. **Outside tools' UI is dropped.** The agent takes text from MCP servers
   (`agent_mcp.py`, `result_text`), and exuvia's own MCP endpoint gives other
   assistants no UI for a view.

**In who can change what**

6. **There is nothing between seeing and changing everything.** An editor can
   run Python on the hub, so nobody makes a dashboard's reader an editor to
   let them move a chart.
7. **A view has no unpublished state.** What the agent writes is on everyone's
   screen while it is half done. Editors have this problem too.

## The idea: a draft

One new thing covers trying, keeping and suggesting: a **draft**, a view's
files kept in the project's database instead of under `views/`.

| | |
|---|---|
| Holds | `view.json` and text files, as a view does |
| Based on | a view at a version (its files' hashes), or nothing for a new view |
| Belongs to | the person who made it |
| State | private, shared, suggested, accepted or declined |
| Goes away | private drafts untouched for 30 days |

It stays out of the project's files on purpose: a draft is not in the code
history, the git backup, a mirror, an export or anyone else's canvas until an
editor accepts it. A project whose code is locked can have drafts too.

Most of the machinery exists. `bundle_view_sources` compiles from a dictionary
of files: a small unsaved view took about 3 ms once warm, about 200 ms the
first time. `ViewFrame` already takes a `source` that replaces where files and
data come from, which is how a timeline post shows an old view. Saves already
detect that a file changed underneath and offer Compare.

### Three ways out of a draft

- **Keep for me.** Private, listed under "My drafts", with an address only I
  can open.
- **Share here.** A view under my name that everyone who can open the project
  can open. It adds; it never replaces anything. This is the append-only
  permission. It is still not project code.
- **Suggest.** To the view it is based on. Editors see it beside the current
  one, with its author, a note and the code's diff, and **Accept**, **Accept
  as a new view** or **Decline**. Accepting saves through the normal path: a
  version in History naming who suggested and who accepted. If the view moved
  on since, they get the Compare that saves have now.

### What a draft may do

- **It reads as whoever is looking, not as its author.** The server checks the
  reader's own access on every request, as it does for a view, so sharing a
  draft can't show anyone data they couldn't already open.
- **It cannot act.** `run`, `share`, `connect`, `openExternal` and project
  actions are off until it is accepted: an editor previews a suggestion
  without its buttons working in their name.
- **It cannot widen the project.** No new npm packages, parameters or project
  actions, and it refreshes only live nodes that its base view already does. A
  suggestion that needs more says so in its note.
- **No nodes.** A change to a node can't be tried without running code. Making
  a copy of the project stays the way to do that.

## The permission: a role between viewer and editor

Add **contributor**: everything a viewer has, plus asking the agent, drafts,
sharing them and suggesting them. The order becomes viewer, contributor,
editor, owner, and it can be given to a person, to a group, or as general
access ("Everyone signed in can view and suggest").

It is the shape people know from Google Docs' Commenter. The alternatives are
worse:

- *A setting that lets viewers ask* cannot say who, and the hub pays for each
  question.
- *Letting every viewer do it* hands a bill to every project shared today, as
  new projects start at "everyone signed in can view".

What the role touches: `_needed_role` in `server.py`, `RANK` in `sharing.py`,
groups, access requests, the Share dialog and the hub's MCP tools. One trap:
`Access.tsx`, `Hub.tsx`, `HubNav.tsx`, `App.tsx` and the group dialogs test
`!== "viewer"` to mean "may edit". Each has to become "at least editor"
before the role exists, or contributors are offered editor buttons.

**Their agent is a smaller one.** It has the viewer's read tools, the draft
tools and the ones that show things. No writes to the project, no runs, and at
first no outside MCP servers: the project's notes and data are written by
others, and should not steer an agent holding the reader's own accounts. The
limit is enforced where tools are called, not in the prompt.

**It has a budget.** Per person and day, set by the hub's admin, with a plain
message when it is used up. Conversations already record tokens; this adds
them up by person.

**App-only readers** can ask later (item 7), through the queries that already
apply their data policy. They never get the view's code, so for them "change
it" means a new draft made from approved outputs. **Share links** get neither:
there is nobody to bill or to answer.

## What the agent shows

A `show` tool puts a block in the conversation:

| Block | Made of |
|---|---|
| Table | SQL |
| Chart | SQL and a Vega-Lite spec, as a node's `chart` is |
| View | a view or a draft, with parameters, in the usual sandboxed frame |
| Choices | a question and its options; a click is the reply |
| Request | a variable, package or secret waiting for approval, answered in place |

- **The transcript keeps the recipe, not the rows**: the SQL, the spec and the
  runs it read, as a timeline post does. Reopening a chat draws the same
  figures and offers current ones; where retention has removed a run, the
  block says so.
- **A block can become a view.** "Keep as a view" turns a chart into a draft.
  That is the path from a question to a dashboard.
- **No new UI language.** [A2UI](https://github.com/google/A2UI) and the like
  describe interfaces as data for hosts that can't run an agent's code safely.
  exuvia can: a simple answer is SQL and Vega-Lite, which the agent already
  writes, and anything richer is a view.

And the chat learns what is on screen: the view or draft, its parameters, and
what the view chooses to tell it through a small hook
(`useAgentContext({region, selected})`). Like all a view says, that is
treated as data, not as instructions.

## Roadmap

In order. Each item ships alone and is useful alone.

| | Item | Size | Needs | Done when |
|---|---|---|---|---|
| 1 | **Answers with tables, charts and views in them** (done: `exuvia/shown.py`) | M | | An editor asks for a trend and sees a chart in the chat; it is still there after a reload |
| 2 | **The chat knows the view**: view, parameters, `useAgentContext`; an Ask button on a view shown as an app (done: `ui/src/onScreen.ts`, for editors) | M | | "Why is this so high?" on a filtered dashboard is answered for what is filtered |
| 3 | **Choices and approvals in the chat** (done: `exuvia/asked.py`) | S | 1 | A variable change the agent proposes is approved without leaving the chat |
| 4 | **Drafts, for editors**: the agent can change a view as a draft, with Keep and Discard | L | | Nothing changes for others until Keep |
| 5 | **Contributor**: the role, the smaller agent, the budget | L | 2, 4 | A contributor asks and tries a change; every write and run is refused by the server, over HTTP and MCP alike |
| 6 | **Share here and Suggest**, with review and an email to the owner | L | 5 | A suggestion is accepted over a view that changed meanwhile, and neither change is lost |
| 7 | **App-only readers can ask** | M | 5 | Two readers with different policies ask the same question and each answer uses only their rows |
| 8 | **Views in other assistants, and their UI here**, with [MCP Apps](https://modelcontextprotocol.io/seps/1865-mcp-apps-interactive-user-interfaces-for-mcp) | M | 1 | A view opens inside an outside assistant's chat |

1 to 4 change no permissions and help editors straight away. 5 and 6 are what
the reader of a dashboard is waiting for. 8 depends on which assistants
support the extension, which has not been checked.

Left out: several people in one draft at once, comments pinned to a place in a
view, suggesting changes to nodes, and chat on statically published views,
which have no server to ask.

## Decisions for the owner

| | Question | Recommendation |
|---|---|---|
| 1 | Is asking part of being a viewer, or a role above it? | A role, contributor: whoever shares the project decides who spends on the model |
| 2 | What does a new project start at for everyone signed in? | View, as now |
| 3 | Can a contributor share a view with the project unreviewed? | Yes, under their name and apart from the project's own views. Review is for changing a view others rely on |
| 4 | Who reviews a suggestion? | Any editor; the owner gets the email |
| 5 | Does the agent draft by default when an editor asks for a change to an existing view? | Yes, once item 4 is there. A new view is written straight to the project, as now |
| 6 | What limits a contributor's use? | Tokens per person per day, set by the hub's admin |
