"""Attach: what a SQL node can read besides other nodes' outputs.

A SQL node's header attaches any database DuckDB can attach, read-only,
under a name of the node's choosing, before its SQL runs::

    -- attach: crm = postgres:dbname=crm host=db user=reader password=${CRM_PASSWORD}
    -- attach: shop = data/shop.duckdb
    -- attach: wh = 'warehouse' (TYPE iceberg, ENDPOINT 'https://catalog.example.com')
    -- attach: lake = lobster
    select c.name, sum(o.amount) from crm.public.customers c join shop.orders o using (id) group by 1

The value after ``=`` is one of:

- **A DuckDB attach target**, as ``ATTACH`` takes it: a path or URL, a
  ``postgres:``, ``mysql:``, ``sqlite:``, ``ducklake:`` or ``md:`` string,
  optionally quoted, optionally followed by ``ATTACH``'s options in
  parentheses. ``READ_ONLY`` is added unless the options say ``READ_ONLY``
  or ``READ_WRITE`` themselves. DuckDB loads the extension a type needs.
- **A connector**: a module of ``exuvia.connectors`` (``lobster``) or of the
  project's ``lib/`` (``lib.minio_lake``) that defines ``CONNECTOR``, a
  :class:`Connector` whose ``attach(con, alias)`` attaches it. For a source
  that needs code to set up (secrets, settings, several statements).

``${NAME}`` in a target or its options is filled in from the run's
environment when the node runs: the project's variable or secret ``NAME``
(see envvars.py), or any other variable there, so passwords stay out of
node files. Only the project's secrets are masked in a run's log and errors.

A node can still write ``ATTACH`` statements before its query, as DuckDB
allows (so read-only is a default, not a guard: the node's SQL can attach
the same database again ``READ_WRITE``): the header adds read-only by
default, secrets, connectors, and
keeps the names out of the node's upstream nodes. Either way, the tables of
an attached database are never read as other nodes' outputs, even when a
table has a node's name.
"""

from __future__ import annotations

import importlib
import importlib.metadata
import os
import re
from typing import Any

_ALIAS = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_CONNECTOR = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|lib(\.[A-Za-z_][A-Za-z0-9_]*)+")
_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
# DuckDB's own databases: an alias can't take their names.
_RESERVED = {"memory", "system", "temp", "main", "information_schema", "pg_catalog"}
# `ATTACH ... AS name` written in a node's SQL.
ATTACH_STATEMENT = re.compile(
    r"\battach\s+(?:database\s+)?(?:if\s+not\s+exists\s+)?(?:'(?:[^']|'')*'|\S+)\s+as\s+(?:\"([^\"]+)\"|([A-Za-z_][A-Za-z0-9_]*))",
    re.I,
)


class AttachError(RuntimeError):
    """A source could not be attached."""


class Connector:
    """A source a SQL node attaches by name (``-- attach: lake = lobster``).
    Subclass it, implement ``attach``, and define an instance as
    ``CONNECTOR`` in the module.

    ``attach`` may also take ``sql``, the node's SQL, to fetch only what it
    names. A connector with a ``browse(manifest, *, schema, table, limit,
    env)`` method answers the Data sources page itself, with what
    ``catalogs.browse_catalog`` returns; without one, its attached database is
    asked for its schemas and tables."""

    def attach(self, con: Any, alias: str) -> None:
        """Attach the source to the DuckDB connection ``con`` as ``alias``, read-only."""
        raise NotImplementedError


def parse(value: str) -> tuple[str, str]:
    """``(alias, source)`` from an ``attach`` header value, ``<alias> = <source>``."""
    alias, eq, source = str(value).partition("=")
    alias, source = alias.strip(), source.strip()
    if not eq or not _ALIAS.fullmatch(alias) or not source:
        raise ValueError(
            "`attach` is `<name> = <source>`: a name for the database, then what DuckDB attaches "
            f"(`crm = postgres:dbname=crm host=db`) or a connector (`lake = lobster`), not {value!r}."
        )
    if alias.lower() in _RESERVED:
        raise ValueError(f"`attach`: {alias} is one of DuckDB's own databases; name it something else.")
    return alias, source


def is_connector(source: str) -> bool:
    return bool(_CONNECTOR.fullmatch(source))


def aliases_in_sql(text: str) -> set[str]:
    """The names a node's own ``ATTACH ... AS <name>`` statements give."""
    return {(m.group(1) or m.group(2)).lower() for m in ATTACH_STATEMENT.finditer(text)}


def _substitute(text: str, env: dict[str, str] | None, quote: bool) -> str:
    env = os.environ if env is None else env

    def value(m: re.Match[str]) -> str:
        name = m.group(1)
        if name not in env:
            raise AttachError(f"${{{name}}} is not set: add it to the project's variables or secrets")
        return env[name].replace("'", "''") if quote else env[name]

    return _VAR.sub(value, text)


def _split(source: str) -> tuple[str, str]:
    """A target and its options: ``'wh' (TYPE iceberg)`` → ``("wh", "TYPE iceberg")``."""
    if source.startswith("'"):
        m = re.match(r"'((?:[^']|'')*)'\s*(.*)$", source, re.S)
        if not m:
            raise ValueError(f"`attach`: the quoted target has no closing quote: {source!r}")
        target, rest = m.group(1).replace("''", "'"), m.group(2).strip()
    else:
        cut = source.find(" (")
        target, rest = (source, "") if cut < 0 else (source[:cut].strip(), source[cut:].strip())
    if rest and not (rest.startswith("(") and rest.endswith(")")):
        raise ValueError(f"`attach`: after the target come ATTACH's options in parentheses, not {rest!r}")
    return target, rest[1:-1].strip() if rest else ""


def check(value: str) -> tuple[str, str]:
    """An ``attach`` header value, checked: ``(alias, source)``."""
    alias, source = parse(value)
    if not is_connector(source):
        _split(source)
    return alias, source


def statement(alias: str, source: str, env: dict[str, str] | None = None) -> str:
    """The ``ATTACH`` statement for a target source, its variables filled in."""
    target, options = _split(source)
    target = _substitute(target, env, quote=False)
    options = _substitute(options, env, quote=True)
    words = {w.upper() for w in re.findall(r"[A-Za-z_]+", options)}
    if not words & {"READ_ONLY", "READ_WRITE"}:
        options = f"{options}, READ_ONLY" if options else "READ_ONLY"
    literal = "'" + target.replace("'", "''") + "'"
    return f'ATTACH {literal} AS "{alias}" ({options})'


CONNECTOR_ENTRY_POINT_GROUP = "exuvia.connectors"


def load(name: str, project_root: Any = None) -> Connector:
    """The connector a source names. A ``lib.`` module is imported from the
    project, which must be on ``sys.path``; a bare name looks up
    ``exuvia.connectors.<name>``, installed ``exuvia.connectors`` package
    entry points, and data catalog plugins (:mod:`exuvia.catalogs`)."""
    if "." in name:
        module = importlib.import_module(name)
        found = getattr(module, "CONNECTOR", None)
        if found is None or not callable(getattr(found, "attach", None)):
            raise AttachError(f"{module.__name__} is not a connector: it defines no CONNECTOR with an attach() method")
        return found
    # Project-local or host/bundled catalog manifests take precedence when defined
    # with connector options or declarative tables, falling back to Python connectors.
    from . import catalogs

    cat_conn = catalogs.load_connector(name, project_root=project_root)
    if cat_conn is not None:
        return cat_conn
    try:
        module = importlib.import_module(f"exuvia.connectors.{name}")
    except ModuleNotFoundError as exc:
        if exc.name not in (f"exuvia.connectors.{name}", "exuvia.connectors"):
            raise
        eps = [ep for ep in importlib.metadata.entry_points(group=CONNECTOR_ENTRY_POINT_GROUP) if ep.name == name]
        if not eps:
            raise AttachError(
                f"there is no data catalog or connector named {name!r} "
                f"(a project's own catalog is {catalogs.PROJECT_CATALOGS_DIR}/{name}.json)"
            ) from None
        loaded = eps[0].load()
        if isinstance(loaded, type) and issubclass(loaded, Connector):
            found = loaded()
        elif callable(getattr(loaded, "attach", None)):
            found = loaded
        else:
            found = getattr(loaded, "CONNECTOR", None)
        if found is None or not callable(getattr(found, "attach", None)):
            raise AttachError(
                f"connector entry point {name!r} does not provide a Connector instance or CONNECTOR with an attach() method"
            ) from None
        return found
    found = getattr(module, "CONNECTOR", None)
    if found is None or not callable(getattr(found, "attach", None)):
        raise AttachError(f"{module.__name__} is not a connector: it defines no CONNECTOR with an attach() method")
    return found


class Attached:
    """The sources attached to one DuckDB connection, by alias."""

    def __init__(self, con: Any, log: Any = None, project_root: Any = None) -> None:
        self.con = con
        self.sources: dict[str, str] = {}
        self.connectors: dict[str, Connector | None] = {}
        self.log = log
        self.project_root = project_root

    def attach(self, alias: str, source: str, *, sql: str | None = None) -> Connector | None:
        """Attach ``source`` as ``alias`` (once). The connector, for a
        connector source; None for a DuckDB target."""
        if alias in self.sources:
            if self.sources[alias] != source:
                raise AttachError(
                    f"`{alias}` is attached twice in this run, to different sources: "
                    f"{self.sources[alias]!r} and {source!r}. Give one of them another name."
                )
            return self.connectors[alias]
        connector = None
        try:
            if is_connector(source):
                connector = load(source, project_root=self.project_root)
                if sql is not None:
                    try:
                        connector.attach(self.con, alias, sql=sql)  # type: ignore[call-arg]
                    except TypeError:
                        connector.attach(self.con, alias)
                else:
                    connector.attach(self.con, alias)
            else:
                self.con.execute(statement(alias, source))
        except AttachError:
            raise
        except Exception as e:
            raise AttachError(f"could not attach {alias}: {type(e).__name__}: {e}") from e
        self.sources[alias], self.connectors[alias] = source, connector
        if self.log:
            rows = self.con.execute("select type from duckdb_databases() where database_name = ?", [alias]).fetchall()
            self.log(f"exuvia: attached {alias} ({rows[0][0] if rows else 'unknown'})")
        return connector

    def catalog_type(self, alias: str) -> str:
        rows = self.con.execute("select type from duckdb_databases() where database_name = ?", [alias]).fetchall()
        return str(rows[0][0]).lower() if rows else ""
