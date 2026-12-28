# Files: work with documents from your computer

Drop files on the workbench and they are in the project: PDFs, spreadsheets,
Word documents, pictures, anything. They are kept in a **folder**, which is a
node like any other, so a table, a search or an answer built on it knows
exactly which files it read, and is stale when they change.

## Add files

Drop files or whole folders anywhere on the workbench, or press **Add files**
on an empty project, on a folder's page, or beside the agent's prompt. A
dialog says what will happen before anything is sent:

- **New**: the folder has no such file.
- **New version**: a file of that name is there with other contents. The new
  one takes its place and the old one stays as an earlier version. Pick
  **Keep both** to add it under a name of its own.
- **Already here**: the folder has a file with exactly these contents, under
  this name or another. It is not sent.

Two files of one name in the same drop, from two folders inside the one you
dropped, are both kept: the second becomes `README (2).md`.

**Run what reads this folder**, ticked to begin with, brings up to date what
is built on it. All the files of one drop are one change: one new version of
the folder, and one run of what follows.

A folder dropped whole goes to the project's folder of that name, or offers its
name for a new one. If you stop the upload a new folder was made for, the empty
folder goes too.

Files dropped on the agent's panel are added first, and the prompt then names
them, so the next thing you type can be a question about them.

In a project whose code is managed elsewhere (`EXUVIA_LOCKED_PROJECTS`, [Deploying](deploying.md)), an editor can still
add files to the folders it has and take them out, but not make a new folder.

One file may be up to 500 MB (`EXUVIA_FILE_MAX_MB`) and a folder holds up to
5,000. Any proxy or gateway in front of the hub must allow bodies that large
(for example nginx's `client_max_body_size`, or Cloud Run's 32 MiB HTTP/1
request-body cap). If you raise `EXUVIA_FILE_MAX_MB`, set it on any remote
executor too.

## What to do with them

After a drop, exuvia offers what the files are good for. The list comes back
after each choice, until you close it:

- **Use a spreadsheet as a table.** Pick the sheet, see its first rows and the
  type of each column, and give it a name. That makes a node, so SQL, views and
  other nodes read it by that name; a new version of the file is the table's
  new rows. CSV, TSV and Excel (`.xlsx`, `.xlsm`) files.
- **Make them searchable.** That makes a node with the text of every file, a
  row a page, and a search box on the folder's page that finds the page a
  phrase is on.
- **Pull out key fields.** With the [agent](agent.md) on: it is asked to read
  the documents and propose the fields.

A PDF with no text in it is most likely a scan: pictures of pages. It is
marked **no text**, and a search won't find what it says. exuvia does not read
the words in pictures itself; a node can, with the package or model you choose.

## A folder's page

Folders are at the top of the **Data** tab, under **Files**. A folder's page
lists its files with their length, size and version, what reads the folder,
and what was taken out. A file's page shows what is in it and every version it
has had; a PDF's own pages open in a new tab.

- **Take out of the folder** makes a new version of the folder without the
  file. The file is kept for the earlier runs that read it, and listed under
  **Taken out**.
- **Delete for good** deletes the file and all its versions from storage now,
  for earlier runs too. It can't be undone. What reads the folder runs again
  without it. Outputs already made from the file (its text, for one) keep
  their old versions until [retention](storage.md#output-retention-and-expiration)
  removes them. If your bucket has soft delete or object versioning turned on
  (Google Cloud Storage turns on a 7-day soft-delete policy by default), the
  cloud provider still retains a deleted copy until that policy expires; turn
  them off on the bucket if immediate erasure is a compliance requirement. Only
  a person can do this: the agent has no tool for it, and a hub notes it in its
  audit log.

## In a node

A folder is a node with `files=True` and no code of its own:

```python
import exuvia


@exuvia.node(files=True)
def contracts():
    """Supplier contracts, as signed."""
```

Its table has a row for each file: `name`, `type` (`pdf`), `media_type`,
`size`, `version`, `pages`, `has_text` (false for a scan), `sha256`, `file_id`
and `added_at`. A node that takes the folder as an input can open its files:

| Call | Gives |
| --- | --- |
| `exuvia.read_table(contracts, "rates.xlsx", sheet="2027")` | a spreadsheet, as a pandas DataFrame |
| `exuvia.read_pages(file_id)` | a document's text: `[{"page": 1, "text": "..."}]` |
| `exuvia.read_file(file_id)` | its bytes |
| `exuvia.open_file(file_id)` | its bytes, as an open file |

Only the files a node opens are copied to where it runs, so reading one file of
a large folder on a remote executor moves one file.

### Read only what is new

Adding one contract to three hundred should read one. Partition the node by the
file's name and take the files from `exuvia.changed_files`:

```python
import exuvia
import pandas as pd


@exuvia.node(partition_by="name")
def clauses(contracts):
    """The text of every contract, one row a page."""
    rows = []
    for f in exuvia.changed_files(contracts):  # added or changed since the last run
        for page in exuvia.read_pages(f.file_id):
            rows.append({"name": f.name, "page": page["page"], "text": page["text"]})
    return pd.DataFrame(rows) if rows else None
```

The rows of the other files stay as they are, and those of files taken out are
dropped. When the node's code changes, every file is read again;
`changed_files(contracts, redo_on_code_change=False)` keeps the old rows, for
work that costs money to repeat. See [Partitioned nodes](partitioned-nodes.md).

## Where they are kept

The bytes are stored once per project, by their SHA-256, in
`.exuvia/artifacts/.files/`, or in the project's object storage when it has one
([Storage](storage.md)). Adding the same file to two folders of a project, or
again after taking it out, takes no more space. Two projects each keep their
own copy, so deleting a file from one never touches another.

Files are data, not code: they are not in the project's download, its
`exuvia-export.json` or its git repository.

For files a program sends, use [`exuvia.push_file`](push-nodes.md#uploading-versioned-source-files)
or the routes under `/api/folders` ([HTTP API](http-api.md)).
