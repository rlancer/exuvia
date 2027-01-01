# Downloads

Anything you can see in the workbench you can save as a file. Every table
offers four formats in the menu: **CSV**, **Excel** (`.xlsx`: typed cells, a
frozen header row; text that starts with `=` stays text, never a formula),
**Parquet** (typed columns, for pandas, DuckDB or Spark; written like a
stored output, with zstd: see "Storage") and **JSON** (an array of rows); the
HTTP export API also supports `geojson` (`.geojson`) for tables with a
geometry column. A JSON output downloads as `.json`.

- **A node's output**, every row, not just what the table shows: the
  download button in the node's header and under its Data tab. For a node
  with several outputs, each one on its own, or all of them as the stored
  `.zip`.
- **A past run's output:** the Runs tab, on any successful run.
- **A SQL result:** the button beside "Run query" saves the whole result.
- **What a view reads**, for the parameters it shows: the button in the
  view's header. A view can add its own buttons with `download()` (see
  "Rendering a view").
- **Code, as a .zip:** the whole project (**Download code** in the project's
  menu, the chevron beside its name, or the button beside the Code tab's filter), one node with the `lib/`
  helpers it imports (the node's header), or one view (the view's header).
  The archive holds the nodes, helpers, views, project actions (`actions/`) and
  documents (`docs/`) with `exuvia.json`, `pyproject.toml`, `uv.lock`,
  `package.json`, `AGENTS.md`, `README.md`, `.gitignore` and
  `.python-version` when present; never `.env`, run history or outputs. The
  whole project's also holds `exuvia-export.json`, which makes it an export
  another hub can make a project from (see "To another hub: export and
  import").

The same routes serve scripts:

```bash
curl -OJ 'http://127.0.0.1:7420/api/nodes/prices/export?format=parquet'
curl -OJ 'http://127.0.0.1:7420/api/code/archive'
curl -OJ http://127.0.0.1:7420/api/query/export \
  -H 'Content-Type: application/json' \
  -d '{"sql": "select * from prices where close > 100", "format": "xlsx"}'
```

The file is named after the node and the run's parameter values
(`prices-2026-11-20.csv`); `filename` (without the extension) names it
otherwise. CSV and JSON stream as they are written, so a big table never sits
in memory. One Excel sheet holds 1,048,575 rows: a bigger table is refused
(413), so download it as CSV or Parquet. Lists, structs and maps become JSON
text in CSV and Excel cells. A viewer of a shared project can download
everything they can read.
