# Packages

A project lists the packages its nodes import, beyond those exuvia comes
with, in the standard place: `[project] dependencies` in the project's
`pyproject.toml`. The packages travel with the project, so the same list
works on a laptop, in every project on a hub (each with its own list) and on
a remote executor, which installs from the copy in the bundle it receives.

```toml
[project]
name = "my-research"
version = "0"
requires-python = ">=3.11"
dependencies = ["scikit-learn==1.9.1", "acme-models>=2.3"]
```

**Adding a package in the workbench.** **Packages**, on the
**Settings** page (the gear in the top bar), lists the project's packages and what is installed for
them; **Manage packages** opens the dialog that adds packages
(`scikit-learn`, `acme-models>=2`) and removes them, edits `pyproject.toml`
directly, and shows the install's status and log. `pyproject.toml` in the
side panel's **Code** tab opens the same dialog. A package added without a
version is pinned to the exact version installed, so the project stays
reproducible. When a node fails on an import of something not installed,
its error offers the package (**Install scikit-learn** for `import
sklearn`): one click adds it, installs it and re-runs the node.

**From a terminal.** `exuvia init` writes a `pyproject.toml`, and `uv add
<package>` in the project folder adds to it, as does editing the list by
hand. exuvia picks the change up on the next run.

**The agent asks; a person approves.** The agent has `list_packages` and
`request_packages`. `list_packages` shows the project's list and its install;
with `environment: true` it also lists every package installed where nodes
import from, with its version, so the agent can check before it asks. On a
node that fails for want of a package it asks for
it, and the request waits on a card in the built-in agent's chat and under Packages on the Settings page (a count on
the gear), with the agent's reason, for someone to install or dismiss it. Set `EXUVIA_AGENT_PACKAGES=install` to
let the agent add packages itself, or `off` to keep it from asking. MCP
clients get the same tools and the same rule.

**Installed ahead of time.** A change to the list starts its install in the
background right away, and a hub checks every project's list when it
starts, so a project restored from an export or moved to a new exuvia
version is ready before anyone runs it. A run that starts during an install
waits for it. An install that fails (a package that doesn't exist, a
registry that refuses the credentials) shows uv's explanation in the panel,
and runs fail at once with the same error until the list changes or
someone retries. Every change to `pyproject.toml` is kept as a code
revision.

**Installed once, kept across restarts and upgrades.** An install is named
after what it holds: the packages and versions the list resolved to, the
index each came from, the Python version and the platform. So:

- A restart reuses it without resolving anything.
- When the list or exuvia's version changes, the list is resolved again
  (seconds, nothing installed), preferring the versions installed before.
  If that gives the same packages, which is usual after an exuvia upgrade,
  the install is reused. Only packages that changed, a new Python, or a new
  NumPy major version (compiled packages are built against it) install
  again.
- On a hub, projects whose lists resolve to the same packages share one
  install, kept in the hub's `.exuvia/packages/` beside the projects. A
  project on its own keeps its installs in its own `.exuvia/packages/`.
- uv's download cache sits in the hub's `.exuvia/packages/.uv-cache/`, on
  the hub's volume, so an install that does run after a restart copies files
  instead of downloading and building them again. A `UV_CACHE_DIR` set on
  the server wins. Deleting the cache is safe; it fills again as needed.
- An install no project uses any more is removed, at the earliest an hour
  after it was made. Hub exports leave installs out; a restored project
  installs from its `pyproject.toml`.

**They sit on top of exuvia's own packages.** Nodes keep using the pandas,
pyarrow and DuckDB that exuvia runs with, so the project's list is resolved
against those versions, and packages exuvia already has are not installed
again. A package that needs, say, `pandas<2` is refused with uv's
explanation and leaves `pyproject.toml` as it was. exuvia does not read
`uv.lock`; pins in the list are what make an install repeatable.

**When a package conflicts with exuvia's versions.** The conflict is often
a few levels down: `acme-grpc` needs `acme-proto==0.2.3`, which needs
`python-dateutil<3`, while exuvia runs `python-dateutil==4.0.0`. uv then
tries the package's older releases, and can stop at a different error in one
of them (a Git URL dependency, a build that fails). When that happens exuvia
resolves the list again without its own versions. If the newest releases
need other versions of exuvia's packages, the error shows that conflict
first (the `==` versions in it are exuvia's), then the error uv stopped at.
What to do about it:

- Pin a release of the package that works with exuvia's versions
  (`acme-grpc==1.8`), if there is one.
- Use an exuvia version that runs the version the package needs, or ask the
  package's maintainers to widen the requirement.
- If the requirement is narrower than it needs to be (the package works
  with the newer version), override it in the project's `pyproject.toml`.
  uv then takes exuvia's version and ignores what the package asked for:

  ```toml
  [tool.uv]
  override-dependencies = ["python-dateutil"]
  ```

  Nodes then import the package with a version it never asked for, so run
  them to check that it works.

**Private package indexes.** On a hub, set the index once for every project,
on the server:

```text
UV_INDEX=internal=https://pypi.example.com/simple
UV_INDEX_INTERNAL_USERNAME=deploy
UV_INDEX_INTERNAL_PASSWORD_FILE=/run/secrets/pypi_token
```

uv then looks for packages there, ahead of PyPI, so people add `acme-models`
by name and never see the URL or the credentials. `UV_INDEX_<NAME>_USERNAME`
and `_PASSWORD` (the index name in capitals) can each come from a file with
`_FILE`, for a Docker or Kubernetes secret. Any other uv setting works the
same way (`UV_DEFAULT_INDEX` to replace PyPI with a mirror, for one).

A single project can also name an index of its own in its `pyproject.toml`,
where uv reads it. `uv add --index internal=https://pypi.example.com/simple
acme-models` writes both parts:

```toml
[[tool.uv.index]]
name = "internal"
url = "https://pypi.example.com/simple"
explicit = true   # only the packages in tool.uv.sources come from it

[tool.uv.sources]
acme-models = { index = "internal" }
```

Its credentials go in the environment as above, or in the project's `.env`.
A remote executor installs the packages itself, so it needs the index
settings in its own environment. A hub with one builds no packages, since
that runs their code: add one that has no wheel by writing it in
`pyproject.toml`, and the executor builds it.

**The installer needs a route to the index.** uv runs on the server, in the
hub's container (or the executor's), not on the machine of whoever clicks
**Install**, so that container has to reach the index and every host that
serves its package files. Those are not always the same host: PyPI's index
is `pypi.org`, and its files come from `files.pythonhosted.org`. uv takes
`HTTPS_PROXY`, `HTTP_PROXY` and `NO_PROXY` from the server's environment, so
a hub with no direct route out installs through a proxy once those are set
on it. An install that fails with `error resolving DNS` or `failed to lookup
address information` never reached the index: run the check from inside the
running hub, as in
[Package installs on an isolated network](deploying.md#package-installs-on-an-isolated-network).

**Packages for every project.** A project's list is its own: projects that
resolve to different packages each get their own install (projects on a hub
whose lists resolve to the same set share one, above). What every project on a
server should have without waiting for an install (your team's internal
libraries, a standard stack, packages that need system libraries) belongs
in the image, listed in a `pyproject.toml` of its own and installed with
`uv pip install` (not `uv add` or `uv sync`): see
[Packages your nodes import](deploying.md#packages-your-nodes-import) under Deploying.

## npm packages for views

Views import npm packages the same way nodes import Python ones: the project
lists them in the standard place, `dependencies` in a `package.json` at its
root, and a view imports them by name.

```json
{
  "private": true,
  "dependencies": { "recharts": "3.11.1", "date-fns": "^4.1.0" }
}
```

```tsx
import { LineChart, Line, XAxis, YAxis } from "recharts";
import { format } from "date-fns";
```

Nothing is installed and no build step runs. When a view loads, the server
fetches the modules each package it imports is made of from an
[esm.sh](https://esm.sh) CDN, already built for the browser: one bundle per
package with its own dependencies inside, and with the packages every view
has (`react`, `react-dom`, `apache-arrow`, `vega-embed`) left out, so a
package and the view share one React. The page posts those modules into the
view's frame with its files, so the frame still fetches nothing and has no
network (see "Rendering a view"). A package therefore runs only inside that
sandbox, never on the server. One that fetches anything itself (map tiles,
web fonts, an API) will not work there.

- **Adding one.** The Packages dialog's **npm, for views** tab lists the
  packages, adds them (`recharts`, `date-fns@^4`, `@tanstack/react-table`)
  and removes them; clicking `package.json` in the side panel's **Code** tab
  opens that tab directly (or shows its text for viewers). Each is checked on
  the CDN first; one added without a version is pinned to its newest release,
  so the view shows the same thing tomorrow. A view that imports a package the
  list does not have fails with an error that offers to add it. Editing
  `package.json` by hand works too. The packages every view has can't be added:
  views always get the runtime's copy.
- **The agent** adds them itself with `add_view_packages`: they run only in
  the sandbox, so they need no approval. `EXUVIA_AGENT_PACKAGES=off` turns
  that off as well. `list_packages` lists them under `view_packages`.
- **Fetched once.** Fetched modules are kept in the project's `.exuvia/npm/`
  (on a hub, one `.exuvia/npm/` beside the projects, shared by them). A
  module whose address names an exact version never changes and is never
  fetched again; one named by a range (`^4.1.0`) is fetched again after an
  hour, and the copy kept is used while the CDN can't be reached. Exports,
  backups and code archives carry `package.json`, not the cache.
- **Your own CDN.** `EXUVIA_NPM_CDN` points at another esm.sh, such as one you
  host yourself. Every change to `package.json` is kept as a code revision.
