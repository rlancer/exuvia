# Editable tables: rows people fill in

Labels, review status, notes, corrections to a model's numbers: small tables
that people keep by hand and the rest of the graph reads. Declare the columns
in a node, and the workbench gives it an editor. What is entered is that
node's output, so SQL, Python and views read it by name, each run keeps the
version it read, and what is built on it runs again when it changes.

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
wrong. The state beside the name says where your edits are:

- **Saved, applied in a moment**: they are stored, and will be in the table
  everything reads shortly. Edits made close together are applied together.
- **Applied**: SQL, Python and views read them.
- **Saved, not applied**: something went wrong between the two, and the page
  says what. Nothing is lost, and the last version applied is still read.
  exuvia tries again by itself, and **Try again** does so now.

If someone else changed the row since you opened it, yours isn't saved over
theirs: both are shown, and you choose.

**Paste rows** takes rows from a spreadsheet or a CSV, with a first line that
names the columns. It shows what is new, changed and wrong first, and saves
all of them or none. An empty cell leaves what is there alone.

**History** has every save, with who made it and each value before and after.
**Undo** puts a save's rows back; it asks for later changes to the same rows to
be undone first.

Editors of the project can change rows, in a project whose code is
[locked](deploying.md) too; viewers can read them and their history. An
agent's token can't enter rows. Applying runs what reads the table, as any new
output does.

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
`/api/tables`.
