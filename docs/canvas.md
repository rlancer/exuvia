# The canvas: stages, views and activity

The graph is the interface, so the canvas says more than which node feeds
which. As a graph grows past what fits on a screen, three things keep it
readable: stages, the views drawn with the nodes they read, and Activity.

A project with nothing in it opens on one question, "What do you want to
build?": describe it and the agent builds it, or start yourself with a
Python or SQL step, a data source, or **Add files** (or drop files directly
onto the page). The canvas takes over with the first node.

**Stages.** A stage is one step of the graph (ingest, features, models,
reports), drawn as a labelled region around its nodes with their states
along its top. Fold a stage and it becomes one card that stands for all its
nodes: coloured by the one that most needs attention, with the count in
each state, and the edges in and out of it rerouted to the card. A
forty-node graph folds into a handful of steps you can read at a glance;
open the one you're working on. The canvas's controls fold or open every
stage at once, and the browser remembers which are folded, per project.

Stages live in `exuvia.json`, not in the node files, so arranging nodes in
stages never changes a node's code and never makes an output stale:

```json
{
  "stages": {
    "ingest": {"title": "Ingest", "description": "The tickers and their daily closes", "nodes": ["universe", "prices"]},
    "features": {"title": "Features", "nodes": ["returns", "rolling_vol"]},
    "reports": ["sector_summary"]
  }
}
```

- A stage's name is snake_case; `title` (the label, default the name) and
  `description` are optional, and a list of nodes alone is the short form.
  Stages are drawn in the order written.
- A node is in at most one stage. A node named by two is in the first, and
  the second reports it (`problem`). Nodes a stage names that do not exist
  are listed as `missing` and otherwise ignored; nodes in no stage are drawn
  on their own.
- The agent has `set_stage` (a stage's whole list of nodes; a node moves out
  of any other stage) and `delete_stage` (the nodes stay). Over HTTP:
  `GET /api/stages`, `PUT /api/stages/{name}` with
  `{"nodes", "title", "description"}`, `DELETE /api/stages/{name}`.
  `GET /api/project` lists `stages`, and each node's `stage`.

**Views on the canvas.** Each view is a card under the nodes it reads, with
a dashed edge from each: what the view shows, and whether it is current
(`ready`, `missing`, `stale` or `error`). Click it to open the view. A view
whose manifest sets `canvas` is drawn as the view itself, rendered live in
a card of that size, so the graph carries its own overview: a status board,
the latest numbers, a chart of what the pipeline produces. It behaves as it
does in Views mode: it only reads, it refreshes its live nodes when the
canvas shows it, and its header opens it in Views. A control on the canvas
hides the plain view cards; pinned views always show.

**Lineage.** Select a node and the canvas lights up what flows into it and
everything it flows on to, views included, and dims the rest: what a change
to it touches, and where its data comes from.

**Activity.** A panel over the canvas says what the graph is doing now: the
nodes running (and for how long) and queued, those that failed and why,
what the schedule runs next and what finished in the last hour. A row brings
its node into view, opening its stage if it is folded. It is open by default
on a graph of more than eight nodes on a wide screen; closed, it is one
button that counts what is running and what failed.

**Contents.** A button at the canvas's top left opens its table of contents:
the stages, each foldable, over their nodes, in the notebook's reading order.
A node brings it into view (opening its stage if it is folded) and selects
it; a stage fits its frame or card in the view. The canvas remembers per
project whether it is open.

## Notebook: the same graph, read top to bottom

Graph mode has two layouts, switched in the project's bar: **Canvas** draws
the graph, **Notebook** reads it as a document, top to bottom. It is the
same graph and the same selection: pick a cell and the inspector shows that
node; switch layouts and the node stays selected and in view. The browser
remembers the layout per project, and `#notebook/<node>` is the address of a
node's cell.

- **The README** (see "Documents") comes first, when the project has one,
  in a card with **Open** to its page, and first in the contents.
- **Sections** are the stages, in the order written: each a heading with
  its description and how many of its nodes are in each state. Nodes in no
  stage come in an untitled section, placed by what they read.
- **Each node is a cell**: its state, what it is for (its docstring or
  description, rendered as Markdown: see "Nodes"), what it reads (each a
  link to that cell), its code (folded;
  a click opens it in the inspector's editor), its output's rows under its
  chart when it has one (the Data tab's table: every row, filtered, sorted
  or queried the same way, with the column insights), and Run.
- **Views** come right after the last node they read: a pinned view
  (`canvas` in its view.json) rendered live, as on the canvas; any other
  view a line that opens it.
- **Reading order is not run order.** A node still runs when what it reads
  changes, wherever its cell is; there is no "run everything above". The
  order follows four rules: a node comes after what it reads; within a stage
  its nodes keep the stage's order, and a stage that reads a later one comes
  after it; chains of nodes in no stage are followed depth first, so
  `prices → returns → rolling_vol` read together instead of interleaving with
  unrelated branches; and a new node goes after its last upstream (or where
  its stage lists it) without moving any other.
- **Contents** run down the notebook's left edge: the stages, each
  foldable, over their nodes and views, with the entry being read marked as
  you scroll. A click goes to that cell (and selects a node). They fold to a
  rail with one button; the browser remembers which, and on a notebook
  wider than 1000px they start open. Where the notebook is narrower than
  600px they open over it and close after a pick.
- **Folding.** The README, every cell and every pinned view has a chevron
  that folds it to its head; a folded cell loads nothing (no output, no
  live view). A stage folds to its title. **Fold all** over the page folds
  every cell and the README, so the graph reads as a list; **Unfold all**
  opens everything, stages too. Going to a cell (from the contents, the
  canvas, the inspector or a "reads" link) opens it. The browser keeps what
  is folded, per project, and the contents show folded entries dimmed.
- Cells load as they scroll into view, each output's rows with them.
  A viewer of a shared project reads the notebook without Run and Edit.

## The command menu: Ctrl+K

Ctrl+K (⌘K on a Mac) opens a search box over the workbench from anywhere,
even while typing in an editor. Type part of a name and press Enter to go
to a node, a view, a document or a shared helper, or to do what the bars
and the side panel do: New node, Run stale, Run all, run the node picked,
Packages, Environment variables, Data sources, Share, Rename project, Make a
copy (on a hub), the theme, the notebook or canvas, Views, Data, Docs,
Timeline, Code history, Settings, Schedule, Storage, Download code, Show/Hide
the side panel, and each tab of the side panel. Nodes are found by their description and tags as well, with
their state's dot beside them. With the agent on, the last line sends what
was typed to the agent as a message. **Search** in the app bar, beside
Help, opens it too and shows the shortcut (on a narrow window it is the
icon alone), as does the Help menu.
