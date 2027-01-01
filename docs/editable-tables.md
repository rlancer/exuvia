# Editable tables: rows people fill in

Labels, review status, notes, corrections to a model's numbers: small tables
that people keep by hand and the rest of the graph reads. Declare the columns
in a node, and the workbench gives it an editor. What is entered is that
node's output, so SQL, Python and views read it by name, each run keeps the
version it read, and what is built on it runs again when it changes. The project behind
[the state privacy laws](https://exuvia.run/demos/privacy-laws/) corrects a model's answers this way.

```python
# nodes/theme_notes.py
import exuvia


@exuvia.node(
    key="theme_id",
    rows_from="themes",
    editable={
        "theme_id": "text",
        "status": {"choices": ["pending", "reviewed"], "default": "pending"},
        "note": "text",
        "exposure": {"type": "number", "override": True},
    },
)
def theme_notes():
    """What the desk thinks of each theme."""
```

The function has no body and is never run. The table is there to be read, with
no rows, as soon as the file is saved.

| setting | what it is |
|---|---|
| `editable` | the columns: `{name: type}`, `{name: [choices]}`, or `{name: {...}}` with the settings below. Up to 50 |
| `key` | the column or columns that identify a row, among those declared: `text`, `integer` or `date`. Required |
| `rows_from` | the node the rows are about, if there is one: `"themes"`, or `{"node": "themes", "show": ["name", "exposure"]}` to choose the columns shown beside what is entered. It needs the key's columns, under the same names |
| `apply` | `"auto"` (the default) applies edits a few seconds after the last one; `"manual"` waits for **Apply** |
| `agents` | `True` lets [agents](#agents) change the rows too. Without it only people can |

A column's settings:

| | |
|---|---|
| `type` | `text`, `integer`, `number`, `boolean`, `date` or `datetime` (kept in UTC) |
| `choices` | the values a `text` column takes |
| `default` | what a new row starts with |
| `required` | a row can't be saved without it |
| `override` | the value stands in place of the source's, see below |
| `help` | a line for the person filling it in |

`tags`, `cascade`, `chart` and `publish` work as on any node. There is no
`schedule`, `partition_by` or upstream node: nothing computes these rows.

## The editor

Open the table from the **Data** tab, or with **Open the table** on its node.
With `rows_from` there is a line for each row of that node, filled in or not;
**Not filled in** shows what is left to do. A row whose key the node no longer
has is kept, under **Not in themes**.

Click a value to change it. Enter or leaving the field saves it, Escape
doesn't. A value the table doesn't take stays where you typed it, with what is
wrong. A tick marks what was just saved, and **Undo**, on the row and above the
table, takes your last change back; press it again for the one before, or
Ctrl+Z (Cmd+Z). It covers what you changed since you opened the page, unless
somebody changed the row since: for anything else there is **History**.

The state beside the name says where your edits are:

- **Saved. Updating…**: they are stored, and are applied to the table a few
  seconds after the last one, together. Then what reads it runs.
- **Saved. Up to date**: SQL, Python and views read them, and what runs after
  the table (a node with `cascade=False` doesn't) has run.
- **Saved, but something that uses it couldn't update**: the rows are in use,
  and a node that follows from them failed, so what it feeds is older.
- **Saved, not applied yet**: the table waits for **Apply** (`apply="manual"`).
- **Saved, but not in use yet**: the rows couldn't be applied, and the page
  says why. Nothing is lost, and the last version applied is still read.
  exuvia tries again by itself, and **Try again** does so now.

If someone else changed the row since you opened it, yours isn't saved over
theirs: both are shown, and you choose.

**Paste rows** takes rows from a spreadsheet or a CSV — either with a first
line that names the columns, or without one to map cells in the table's own
column order. It shows what is new, changed and wrong first, and saves all of
them or none. An empty cell leaves what is there alone.

**History** has every save, with who made it and each value before and after.
**Undo** puts a save's rows back; it asks for later changes to the same rows to
be undone first.

Editors of the project can change rows, in a project whose code is
[locked](deploying.md) too, and so can the people
[given the table](#people-who-arent-editors). Viewers can read the rows and
their history. Agents can change rows only where the table's code
[lets them](#agents). Applying runs what reads the table, as any new output
does.

## Agents

Only people change a table's rows, unless its code says agents may too:

```python
@exuvia.node(key="theme_id", rows_from="themes", agents=True, editable={...})
```

The table's page then says **Agents can change rows too**. It holds for
[the workbench's agent](agent.md) and for an agent of your own, over
[MCP](mcp.md) or the [HTTP API](http-api.md) with a person's agent token.

- **They act for an editor.** An agent can do this for somebody who can edit
  the project, and for nobody else: not in a viewer's chat, not for somebody
  who was only given the table, not with a share link or a publisher's token,
  and not in a node's run.
- **What they can do** is what the editor of the table does: add rows, change
  and clear values, delete rows, undo any save, and apply. Nobody is asked to
  confirm it.
- **The same checks hold**: the values a column takes, a row that somebody
  changed in the meantime, a save that is whole or not at all, and the
  [limits](#limits-and-what-is-kept-where).
- **The history says so.** A save reads "an agent of Ada", and so does the row
  it changed. **Undo** takes it back as any other.
- **Tables with a data policy** stay closed to agents, whatever the code says:
  those an app's [data policy](hub.md#app-scoped-reader-access) filters by
  reader, or looks up its roles or entitlements in.

Whoever can change the project's code can set `agents`, and an agent that
writes code for an editor is one of them. It is told to do so only when asked.
In a project whose code is [locked](deploying.md) the setting comes with the
code, and nobody changes it on the hub.

The agent's tools are `read_rows` (the rows, or with `history` the saves) and
`edit_rows` (edits, `undo` and `apply`). On a server nobody signs in to, a
request to the HTTP API counts as the person's own: only the agent's tools are
known to be an agent there.

## People who aren't editors

On a hub where people sign in, a project's owner can give somebody a table to
fill in without sharing the project: **Share → Tables to fill in**, tick the
tables, name the person and press **Give**. They must have signed in to the hub
once. Giving another table later adds to those they have.

They get an email with the link, where the hub [sends email](deploying.md#email),
and find the table on their hub home page under **Tables to fill in**. It opens
by itself, at `/p/<project>/?table=<table>`, with the same editor.

| They can | They can't |
|---|---|
| see every row, the columns shown beside it from the node in `rows_from`, and that node's name | see any other node, table, view or document, the code or the graph, or which nodes read the table |
| add, change, delete and paste rows, and undo any save | download or query the table |
| see the table's history, with who made each change | see any other history of the project, or what was entered in columns since taken out of the table |
| start the runs that follow from what they enter, as any edit does | run anything else, or stop a run |

- **The source node is approved with the table.** If `rows_from` later names
  another node, they see only what was entered until the owner presses
  **Allow** in the Share dialog. A change to `show`, or a new column in the
  same node, needs no approval.
- **It is theirs alone.** Their agent's token, a share link or a run started
  for them can't use it.
- **Taking it back** works at once, from the menu beside their name. The rows
  they entered stay, under their name.
- **Tables with a data policy** can't be given: those whose own rows, or whose
  source's, an app's [data policy](hub.md#app-scoped-reader-access) filters by
  reader, and those a policy looks up its roles or entitlements in. If a policy
  comes later, the table closes for them until it is gone.

A viewer of the project who is given a table fills it in from the workbench.
Giving tables and taking them back is in the hub's
[audit log](hub.md#audit-log).

## In your own app

People can fill a table in without seeing the workbench: in a
[view](views.md), beside the charts that follow from it. Name the table in
`edits` in its `view.json`:

```json
{ "reads": ["book"], "edits": ["theme_notes"] }
```

`<EditableTable>` is the editor of the workbench's Data tab in the view's own
colours: a line for each row of the source, values saved as they are entered,
what is wrong beside the field, both versions when two people changed one row,
filters, adding a row, **Undo** and the history. It doesn't paste rows.

```tsx
import { EditableTable } from "exuvia";

<EditableTable table="theme_notes" columns={["name", "status", "note"]} labels={{ name: "Theme" }} />
```

`columns` picks and orders the columns, the source's and those entered;
`labels` are their names on screen; `pageSize` (50), `show` (`"missing"` to
start with what is left to do), `isBare` (without the line above the rows),
`className` and `style`.

`useEditable` is the same table for controls of your own:

```tsx
import { useEditable } from "exuvia";

export default function Review() {
  const notes = useEditable("theme_notes", { show: "missing" });
  if (notes.error) return <p>{notes.error}</p>;
  return notes.rows.map((row) => (
    <article key={String(row.key.theme_id)}>
      <h3>{String(row.source?.name)}</h3>
      {notes.canEdit && (
        <button
          onClick={async () => {
            const done = await notes.save(row, { status: "reviewed" });
            if (done.conflict) alert(`${done.row?.updated_by} changed it first`);
            else if (done.errors) alert(Object.values(done.errors).join(", "));
          }}
        >
          Reviewed
        </button>
      )}
    </article>
  ));
}
```

| | |
|---|---|
| `rows` | a page of rows: `key`, `source` (what the node in `rows_from` says of it, or null), `values` (what was entered; a column nobody filled in isn't there), `revision` (0: nothing entered), `updatedAt`, `updatedBy`, `byAgent` (an [agent](#agents) saved it for them), `problems` |
| `useEditable(table, {find, show, limit, offset})` | which rows: with these words, `"all"`, `"missing"`, `"entered"` or `"unmatched"`, 100 to a page (500 at most). `total` and `counts` say how many there are |
| `canEdit` | whether the person looking may change rows: hide what would |
| `save(row, values)` | change values of a row; `row` is one of `rows`, or a key (`{theme_id: "ai"}`) |
| `add(values)` | a new row, its key among the values; `conflict` when there is one already |
| `saveAll([{row, values}, …])` | several at once, each saved or refused by itself |
| `clear(row, columns)` | take values away: an override goes back to the source's |
| `remove(row)` | take away all that was entered for a row. Deleting more than one row at once makes the page ask first |
| `undoLast()`, `lastChange` | take back the last change made here, then the one before; what that is (`{revision, rows}`), or null: offer an Undo beside your own controls, which save at once |
| `updating` | an edit is on its way: being saved, applied, or used by what reads the table. Show it by a chart that is about to change |
| `history({row, before})`, `undo(revision)` | every save with who made it; put one back |
| `state`, `applyNow()` | `status` (`applied`, `publishing`, `waiting` or `failed`) and `behind`, as [in the editor](#the-editor); apply now, for `apply="manual"` |
| `columns`, `key`, `source`, `loading`, `error`, `saving`, `reload()` | how the table is declared, and where reading and saving are |

Each save answers `{ok, row}`, or `{ok: false}` with `errors` by column (`""`
for the row), or `conflict` and the `row` as somebody else left it: nothing of
theirs is written over, and saving again puts yours in its place.

- **Who can.** An editor of the project, or somebody
  [given the table](#people-who-arent-editors). Someone who
  has [only the app](hub.md#app-scoped-reader-access) needs the table as well.
  The server decides, whatever the view shows.
- **Saved under their name.** The page saves, for the person looking, once they
  have clicked or typed in the view: a view can't save anything as it opens.
  There is no question at each save.
- **What reads the table follows** a few seconds later, and the view's
  `useTable` and `useQuery` with it.
- In a timeline post, the agent's chat and a [published view](publish-views.md)
  the rows can't be changed, or shown this way: read the table with `useTable`
  there.

## Overrides

A column with `override` corrects a value the source already has. The editor
shows the source's value until somebody enters another, and the button beside
an entered one goes back to it. In the output, `<name>_is_set` tells the three
cases apart:

| | `exposure` | `exposure_is_set` |
|---|---|---|
| nothing entered | null | false |
| emptied on purpose | null | true |
| corrected | 12.5 | true |

```sql
-- nodes/book.sql
select t.theme_id, n.status,
       case when n.exposure_is_set then n.exposure else t.exposure end as exposure
from themes t left join theme_notes n using (theme_id)
```

Use a left join: a row nobody filled in isn't in `theme_notes`.

## Changing the declaration

The rows belong to the node's name, not to its code. Refreshing, cleaning up
old versions, changing the columns, even deleting the node's file, remove none
of them.

- **A new column** is empty in the rows there are, or has its default.
- **A column taken out** is out of the output. Its values are kept, and are
  back if the column is.
- **A change the rows don't fit** (a choice that is in use taken away, text
  made a number, another key) is not applied. The node shows which rows are
  wrong, and what reads it keeps the last good version, until the rows or the
  code are put right.
- **Another name** for the node starts an empty table. Under the old name the
  rows are still there.

## Limits, and what is kept where

A table holds up to 10,000 rows and 20 MB, one save changes up to 2,000 rows,
and a text value has up to 10,000 characters. For more, load a file
([Files](files.md)) or push ([Push nodes](push-nodes.md)).

Rows and their history are in the project's records database
([Storage](storage.md)), which a **full** export and a backup of the hub's
database have. A code export, a copy of a project and a git mirror have the
declaration and none of the rows.

Everything the editor does is in the [HTTP API](http-api.md), under
`/api/tables`. The tables a view names in `edits` are also under
`/api/views/{view}/tables`.
