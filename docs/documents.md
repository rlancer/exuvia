# Documents: the project's README and its plan

A project keeps its own Markdown for people, beside its code: a
`README.md` next to `exuvia.json` (what the project is for, who owns it, its
data sources, which views to open first) and any number of files under
`docs/` (the working plan, a decision log, open caveats, research notes,
in folders if you like: `docs/research/notes.md`). They are the project's
plan and history in one place, which teammates and agents read and update,
instead of a file on someone's laptop that drifts from the graph.

To search PDFs and other files with a project, see
[Document search and RAG](document-search.md).

| File | For | Changes |
|---|---|---|
| `README.md` | people: what the project is, where to start | rarely |
| `docs/*.md` | people: the plan, decisions, caveats | often |
| `AGENTS.md` | the agent: conventions and instructions, appended to its system prompt (see "The agent") | as needed |

- **In the workbench** they have a mode of their own, **Docs**, beside
  Graph, Views and Data in the project's bar (`#docs`, `#docs/plan`): the list
  (the README first, then `docs/` by path) and the one picked beside it,
  the README until you pick another. **Read** renders it with the same
  Markdown and maths as node docstrings (tables, task lists, `$…$`),
  **Edit** is its Markdown in an editor (Ctrl/⌘S saves), **History** its
  saved versions. **+** makes a new one: name it (`plan`,
  `research/notes`, or `README`) and it opens on Edit; the first save
  creates the file. A project with none offers **Write a README**. They
  are in the side panel's **Code** tab too (the README first, before
  `package.json` and `pyproject.toml`, with `docs/` after the views), with the
  same **+**. A viewer of a shared project reads them and can't edit.
- **The README comes first in the Notebook layout**, above the first stage,
  and the hub's home page shows its first paragraph under the name of a
  project without a [description](hub.md#describing-and-tagging-a-project).
- **Links to the graph:** `[[node:risk_model]]`, `[[view:status_board]]` and
  `[[doc:plan]]` in a document open that node (selected, in the inspector),
  view or document; `[[node:risk_model|the risk model]]` shows other words.
  A link that names nothing reads as plain text and says so on hover, and
  a save reports it (`broken_links`), so a plan can name a node before it
  is built.
- **Versioned like code:** every save is a revision, a deletion too, with
  who saved it; a tag holds them, any version can be restored (from the
  document's History tab, or `restore_doc`), the code `.zip` includes them,
  and `exuvia mirror` writes them at the same paths, so a mirror on GitHub
  renders the README.
- **The agent** reads and writes them with `list_docs`, `read_doc`,
  `write_doc`, `edit_doc` (exact string replacement, to tick off a step or
  add a decision without resending the file), `delete_doc` and
  `restore_doc`. Its guide holds the README (or, over 6000 characters, its
  first paragraph) and lists the documents under `docs/`, and tells it to
  read the plan before a change and keep it current.
- Each is a `.md` file of at most 512 KB, under `docs/` (letters, digits,
  `_`, `-` and `.`; no hidden files, nothing outside the folder) or the
  `README.md` at the root. An edit made on disk shows up at once, recorded as
  one made on disk: `docs/` is watched like the code folders, and the
  README, `AGENTS.md` and `exuvia.json` at the root are watched too.
