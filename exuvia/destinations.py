"""Destinations: tables outside exuvia that a node's output is published to.

A node names one with ``publish="<destination>:<table>"``::

    @exuvia.node(partition_by="date", key=["date", "series_id"], publish="lake:options.yields")

and the destination itself, with its credentials, is set up by name in the
project's ``exuvia.json`` or in the server's environment, never in node code:

    # exuvia.json: ${NAME} is one of the project's variables or secrets
    {"destinations": {"lake": {"kind": "iceberg", "uri": "https://catalog.example.com",
                               "warehouse": "main", "token": "${LAKE_TOKEN}"}}}

    # the server's environment (a hub's, for every project on it): ${NAME}
    # only reads EXUVIA_* variables, which node processes never get
    EXUVIA_DESTINATIONS='{"lake": {"kind": "iceberg", "uri": "...", "token": "${EXUVIA_LAKE_TOKEN}"}}'

A project's own destination wins over the server's of the same name. A
server destination may list the ``projects`` that may publish to it.

Publishing runs on the control plane after a run's output is stored (see
``publishing.py``): a partitioned output sends only the partitions whose
rows changed since they were last published, each replacing the same
partition in the table, in one commit; any other output replaces the whole
table. Kinds:

* ``iceberg``: an Iceberg catalog through pyiceberg (``pip install
  'exuvia[iceberg]'``): every other setting is a catalog property
  (``uri``, ``warehouse``, ``token``, ``s3.endpoint``, ``type`` ...), so
  REST catalogs (R2 Data Catalog, Lakekeeper, Polaris), SQL catalogs and the
  rest work alike; ``catalog`` is the catalog's name (default: the
  destination's), which a SQL catalog keeps with each table. The table is
  ``<namespace>.<table>``.
* ``postgres``: a Postgres database (``pip install 'exuvia[postgres]'``),
  ``url`` a ``postgresql://`` URL. The table is ``<schema>.<table>`` or
  ``<table>`` (in ``public``).
* ``clickhouse``: a ClickHouse database (``pip install
  'exuvia[clickhouse]'``), ``url`` an ``https://user:password@host:8443/database``
  URL. The table is ``<database>.<table>`` or ``<table>`` (in the URL's
  database). ClickHouse has no transaction over several partitions, so the
  rows are prepared in a table of their own and each partition is then
  replaced whole, one after the other.
"""

from __future__ import annotations

import json
import os
import re
import uuid
import warnings
from typing import TYPE_CHECKING, Any, Callable, Iterable, Protocol

from . import clickhouse

if TYPE_CHECKING:
    import pyarrow as pa

KINDS = ("iceberg", "postgres", "clickhouse")
NAME = re.compile(r"[A-Za-z][A-Za-z0-9_-]{0,63}")
_PART = r"[A-Za-z_][A-Za-z0-9_]{0,127}"
TABLE = re.compile(rf"{_PART}(?:\.{_PART}){{0,2}}")
_VAR = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")
# Settings that are exuvia's, not the adapter's.
OWN_SETTINGS = ("kind", "projects")
ENV = "EXUVIA_DESTINATIONS"


class DestinationError(RuntimeError):
    """A destination that isn't set up, or a table it can't write."""


def check_target(value: Any) -> str:
    """``publish``: ``"<destination>:<table>"``, e.g. ``"lake:options.ohlc"``."""
    text = value.strip() if isinstance(value, str) else value
    if isinstance(text, str) and ":" in text:
        dest, table = text.split(":", 1)
        if NAME.fullmatch(dest) and TABLE.fullmatch(table):
            return f"{dest}:{table}"
    raise ValueError(
        "`publish` names a destination and a table in it, \"<destination>:<table>\", e.g. \"lake:options.ohlc\": "
        "the destination as the project's or the server's settings name it (letters, digits, `_` and `-`), "
        f"the table as dot-separated names. Not {value!r}."
    )


def split_target(target: str) -> tuple[str, str]:
    dest, table = target.split(":", 1)
    return dest, table


def _substitute(value: Any, env: dict[str, str], where: str, allowed: Callable[[str], bool]) -> Any:
    if isinstance(value, dict):
        return {k: _substitute(v, env, where, allowed) for k, v in value.items()}
    if isinstance(value, list):
        return [_substitute(v, env, where, allowed) for v in value]
    if not isinstance(value, str):
        return value

    def fill(m: re.Match[str]) -> str:
        name = m.group(1)
        if not allowed(name):
            raise DestinationError(
                f"{where}: ${{{name}}} can't be read there. A server's destinations read only EXUVIA_* variables, "
                "which node processes never get, so the credentials stay out of node code"
            )
        if name not in env:
            raise DestinationError(f"{where}: ${{{name}}} is not set")
        return env[name]

    return _VAR.sub(fill, value)


def _check_spec(name: str, spec: Any, where: str) -> dict[str, Any]:
    if not NAME.fullmatch(str(name)):
        raise DestinationError(f"{where}: {name!r} is not a destination name (letters, digits, `_` and `-`)")
    if not isinstance(spec, dict):
        raise DestinationError(f"{where}: destination {name} must be an object with a `kind`")
    kind = spec.get("kind")
    if kind not in KINDS:
        raise DestinationError(f"{where}: destination {name} has kind {kind!r}; the kinds are {', '.join(KINDS)}")
    return spec


def server_destinations() -> dict[str, dict[str, Any]]:
    """The server's destinations (EXUVIA_DESTINATIONS), unexpanded."""
    raw = os.environ.get(ENV, "").strip()
    if not raw:
        return {}
    try:
        data = json.loads(raw)
    except ValueError as e:
        raise DestinationError(f"{ENV} is not JSON: {e}") from e
    if not isinstance(data, dict):
        raise DestinationError(f"{ENV} must be a JSON object of destinations by name")
    return {str(k): _check_spec(str(k), v, ENV) for k, v in data.items()}


def project_destinations(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    """The project's own destinations (exuvia.json ``destinations``), unexpanded."""
    data = config.get("destinations") or {}
    if not isinstance(data, dict):
        raise DestinationError("exuvia.json: `destinations` must be an object of destinations by name")
    return {str(k): _check_spec(str(k), v, "exuvia.json") for k, v in data.items()}


def describe(config: dict[str, Any], name: str, project_id: str) -> dict[str, Any] | None:
    """Where destination ``name`` is set up and its kind, without any of its
    settings (they may hold credentials). None when it isn't."""
    try:
        own = project_destinations(config)
    except DestinationError:
        own = {}
    if name in own:
        return {"name": name, "kind": own[name]["kind"], "from": "project"}
    try:
        server = server_destinations()
    except DestinationError:
        server = {}
    spec = server.get(name)
    if spec is None or not _allows(spec, project_id):
        return None
    return {"name": name, "kind": spec["kind"], "from": "server"}


def _allows(spec: dict[str, Any], project_id: str) -> bool:
    projects = spec.get("projects")
    return projects is None or (isinstance(projects, list) and project_id in [str(p) for p in projects])


def resolve(config: dict[str, Any], name: str, project_id: str, project_env: dict[str, str]) -> dict[str, Any]:
    """Destination ``name``'s settings, with ``${NAME}`` filled in: from the
    project's variables for its own, from the server's EXUVIA_* variables for
    the server's. DestinationError when it isn't set up for this project."""
    own = project_destinations(config)
    if name in own:
        return _substitute(own[name], project_env, f"exuvia.json destination {name}", lambda _n: True)
    server = server_destinations()
    spec = server.get(name)
    if spec is None:
        known = sorted(set(own) | {n for n, s in server.items() if _allows(s, project_id)})
        hint = f" (set up: {', '.join(known)})" if known else ""
        raise DestinationError(
            f"no destination named {name}{hint}: add it to `destinations` in exuvia.json, "
            f"or to the server's {ENV}"
        )
    if not _allows(spec, project_id):
        raise DestinationError(f"the server's destination {name} is not open to this project (its `projects`)")
    return _substitute(spec, dict(os.environ), f"{ENV} destination {name}", lambda n: n.startswith("EXUVIA_"))


# -- adapters -------------------------------------------------------------------
class Destination(Protocol):
    def publish(
        self, table: str, schema: "pa.Schema", column: str | None, values: list[str] | None,
        batches: Iterable["pa.Table"],
    ) -> str | None:
        """In one commit: with ``values`` None, replace all of ``table`` with
        ``batches``; otherwise delete its rows whose ``column``, as text, is
        one of ``values``, then add ``batches``. Creates the table (from
        ``schema``, partitioned by ``column``) when it is missing, and adds
        the columns ``schema`` has and it lacks. Returns the destination's
        id for the commit."""
        ...


def open_destination(name: str, spec: dict[str, Any]) -> Destination:
    kind = spec["kind"]
    settings = {k: v for k, v in spec.items() if k not in OWN_SETTINGS}
    if kind == "iceberg":
        return IcebergDestination(name, settings)
    if kind == "postgres":
        return PostgresDestination(name, settings)
    if kind == "clickhouse":
        return ClickHouseDestination(name, settings)
    raise DestinationError(f"destination {name}: unknown kind {kind!r}")


def normalize(schema: "pa.Schema") -> "pa.Schema":
    """``schema`` with the types a table format holds: timestamps and times
    in microseconds, unsigned integers as signed ones wide enough, dictionary
    columns as their values, null-typed columns as text."""
    import pyarrow as pa

    def fix(t: pa.DataType) -> pa.DataType:
        if pa.types.is_timestamp(t) and t.unit in ("ns", "s", "ms"):
            return pa.timestamp("us", tz=t.tz)
        if pa.types.is_time(t):
            return pa.time64("us")
        if pa.types.is_uint8(t) or pa.types.is_uint16(t):
            return pa.int32()
        if pa.types.is_uint32(t) or pa.types.is_uint64(t):
            return pa.int64()
        if pa.types.is_dictionary(t):
            return fix(t.value_type)
        if pa.types.is_null(t):
            return pa.string()
        if pa.types.is_large_string(t) or pa.types.is_string_view(t):
            return pa.string()
        if pa.types.is_large_binary(t):
            return pa.binary()
        if pa.types.is_date64(t):
            return pa.date32()
        if pa.types.is_list(t) or pa.types.is_large_list(t):
            return pa.list_(fix(t.value_type))
        if pa.types.is_struct(t):
            return pa.struct([pa.field(f.name, fix(f.type), True) for f in t])
        return t

    return pa.schema([pa.field(f.name, fix(f.type), True) for f in schema])


def conform(batch: "pa.Table", schema: "pa.Schema") -> "pa.Table":
    """``batch`` cast to ``schema`` (normalized), with a null column for each
    field it lacks, in ``schema``'s order."""
    import pyarrow as pa

    cols = []
    for f in schema:
        if f.name in batch.column_names:
            col = batch.column(f.name)
            if pa.types.is_dictionary(col.type):
                col = col.cast(col.type.value_type)
            cols.append(col.cast(f.type) if col.type != f.type else col)
        else:
            cols.append(pa.nulls(batch.num_rows, f.type))
    return pa.Table.from_arrays(cols, schema=schema)


class IcebergDestination:
    """An Iceberg catalog, through pyiceberg."""

    def __init__(self, name: str, settings: dict[str, Any]):
        self.name = name
        # The catalog's own name: a SQL catalog keeps it with every table, so a
        # catalog shared with other engines is opened under the name they use.
        self.catalog_name = str(settings.get("catalog") or name)
        self.settings = {
            k: v if isinstance(v, str) else json.dumps(v) for k, v in settings.items() if k != "catalog"
        }

    def _catalog(self) -> Any:
        try:
            from pyiceberg.catalog import load_catalog
        except ImportError as e:
            raise DestinationError(
                f"destination {self.name} is an Iceberg catalog, which needs pyiceberg: pip install 'exuvia[iceberg]'"
            ) from e
        return load_catalog(self.catalog_name, **self.settings)

    @staticmethod
    def _identifier(table: str) -> tuple[str, ...]:
        parts = tuple(table.split("."))
        if len(parts) < 2:
            raise DestinationError(f"an Iceberg table is <namespace>.<table>, not {table!r}")
        return parts

    def publish(
        self, table: str, schema: "pa.Schema", column: str | None, values: list[str] | None,
        batches: Iterable["pa.Table"],
    ) -> str | None:
        import pyarrow as pa
        from pyiceberg.exceptions import NoSuchTableError, TableAlreadyExistsError
        from pyiceberg.expressions import AlwaysTrue, In

        ident = self._identifier(table)
        cat = self._catalog()
        schema = normalize(schema)
        try:
            tbl = cat.load_table(ident)
        except NoSuchTableError:
            cat.create_namespace_if_not_exists(ident[:-1])
            # A plain create, then the partition spec: a staged create (one
            # commit for both) is not offered by every REST catalog.
            try:
                tbl = cat.create_table(ident, schema=schema)
            except TableAlreadyExistsError:  # another publish created it meanwhile
                tbl = cat.load_table(ident)
        if column and tbl.current_snapshot() is None and not _partitioned_by(tbl, column):
            # A table with no rows yet (just created, or its spec never got
            # there): partition it like the node.
            with tbl.update_spec() as spec:
                spec.add_identity(column)
            tbl = cat.load_table(ident)
        have = {f.name for f in tbl.schema().fields}
        if any(f.name not in have for f in schema):
            with tbl.update_schema() as update:
                update.union_by_name(schema)
            tbl = cat.load_table(ident)
        if column and column not in {f.name for f in tbl.schema().fields}:
            raise DestinationError(f"{table} has no column {column}, so its partitions can't be replaced")
        # A column the table requires (as tables other engines made often
        # do) is sent as required, so pyiceberg accepts it, once every row
        # has a value in it.
        required = {f.name for f in tbl.schema().fields if f.required}
        lacking = sorted(required - set(schema.names))
        if lacking:
            raise DestinationError(f"{table} requires {', '.join(lacking)}, which the output has no column for")
        write_schema = pa.schema([f.with_nullable(False) if f.name in required else f for f in schema])
        # pyiceberg writes a batch into the table's own types (a number into a
        # wider column) and leaves the columns a batch lacks null.
        with warnings.catch_warnings(), tbl.transaction() as tx:
            warnings.filterwarnings("ignore", "Delete operation did not match any records")
            if values is None:
                tx.delete(AlwaysTrue())
            elif values:
                field = tbl.schema().find_field(column)
                tx.delete(In(column, [_iceberg_literal(v, field.field_type) for v in values]))
            for batch in batches:
                if batch.num_rows:
                    rows = conform(batch, schema)
                    for name in required:
                        if name in rows.column_names and rows.column(name).null_count:
                            raise DestinationError(f"{table} requires a value in {name}, and some rows have none")
                    tx.append(rows.cast(write_schema) if required else rows)
        tbl = cat.load_table(ident)
        snap = tbl.current_snapshot()
        return str(snap.snapshot_id) if snap is not None else None


def _partitioned_by(tbl: Any, column: str) -> bool:
    """Whether an Iceberg table's current spec partitions by ``column``'s value."""
    field = tbl.schema().find_field(column)
    return any(p.source_id == field.field_id for p in tbl.spec().fields)


def _iceberg_literal(value: str, field_type: Any) -> Any:
    """A partition value, as DuckDB writes it as text, in the form pyiceberg
    reads for the column's type."""
    from pyiceberg.types import TimestampType, TimestamptzType

    if isinstance(field_type, (TimestampType, TimestamptzType)) and " " in value:
        return value.replace(" ", "T", 1)
    return value


# Arrow types -> Postgres column types.
def _pg_type(t: "pa.DataType") -> str:
    import pyarrow as pa

    if pa.types.is_boolean(t):
        return "boolean"
    if pa.types.is_int8(t) or pa.types.is_int16(t):
        return "smallint"
    if pa.types.is_int32(t):
        return "integer"
    if pa.types.is_integer(t):
        return "bigint"
    if pa.types.is_float16(t) or pa.types.is_float32(t):
        return "real"
    if pa.types.is_floating(t):
        return "double precision"
    if pa.types.is_decimal(t):
        return f"numeric({t.precision}, {t.scale})"
    if pa.types.is_date(t):
        return "date"
    if pa.types.is_timestamp(t):
        return "timestamptz" if t.tz else "timestamp"
    if pa.types.is_time(t):
        return "time"
    if pa.types.is_duration(t):
        return "interval"
    if pa.types.is_binary(t) or pa.types.is_large_binary(t) or pa.types.is_fixed_size_binary(t):
        return "bytea"
    if pa.types.is_nested(t):
        return "jsonb"
    return "text"


def _pg_ident(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


class PostgresDestination:
    """A Postgres database, through psycopg."""

    def __init__(self, name: str, settings: dict[str, Any]):
        self.name = name
        url = settings.get("url")
        if not isinstance(url, str) or not url.startswith(("postgresql://", "postgres://")):
            raise DestinationError(f"destination {name}: a postgres destination needs `url`, a postgresql:// URL")
        self.url = url

    def publish(
        self, table: str, schema: "pa.Schema", column: str | None, values: list[str] | None,
        batches: Iterable["pa.Table"],
    ) -> str | None:
        try:
            import psycopg
        except ImportError as e:
            raise DestinationError(
                f"destination {self.name} is a Postgres database, which needs psycopg: pip install 'exuvia[postgres]'"
            ) from e
        import pyarrow as pa

        parts = table.split(".")
        if len(parts) > 2:
            raise DestinationError(f"a Postgres table is <schema>.<table> or <table>, not {table!r}")
        sch, name = (parts[0], parts[1]) if len(parts) == 2 else ("public", parts[0])
        qualified = f"{_pg_ident(sch)}.{_pg_ident(name)}"
        schema = normalize(schema)
        with psycopg.connect(self.url) as conn:  # one transaction, committed when the block ends
            conn.execute(f"create schema if not exists {_pg_ident(sch)}")
            have = {
                r[0] for r in conn.execute(
                    "select column_name from information_schema.columns where table_schema=%s and table_name=%s",
                    (sch, name),
                ).fetchall()
            }
            if not have:
                cols = ", ".join(f"{_pg_ident(f.name)} {_pg_type(f.type)}" for f in schema)
                conn.execute(f"create table if not exists {qualified} ({cols})")
                if column:
                    conn.execute(
                        f"create index if not exists {_pg_ident(name + '_' + column)} on {qualified} ({_pg_ident(column)})"
                    )
            else:
                for f in schema:
                    if f.name not in have:
                        conn.execute(f"alter table {qualified} add column {_pg_ident(f.name)} {_pg_type(f.type)}")
            if values is None:
                conn.execute(f"delete from {qualified}")
            elif values:
                conn.execute(f"delete from {qualified} where {_pg_ident(column or '')}::text = any(%s)", (values,))
            if not len(schema):  # only partitions to drop: nothing to write
                (xid,) = conn.execute("select txid_current()::text").fetchone()  # type: ignore[misc]
                return str(xid)
            names = ", ".join(_pg_ident(f.name) for f in schema)
            nested = {i for i, f in enumerate(schema) if pa.types.is_nested(f.type)}
            with conn.cursor() as cur, cur.copy(f"copy {qualified} ({names}) from stdin") as copy:
                for batch in batches:
                    for row in conform(batch, schema).to_pylist():
                        vals = list(row.values())
                        for i in nested:
                            if vals[i] is not None:
                                vals[i] = json.dumps(vals[i], default=str)
                        copy.write_row(vals)
            (xid,) = conn.execute("select txid_current()::text").fetchone()  # type: ignore[misc]
        return str(xid)


def _ch_required(kind: str) -> str:
    """A ClickHouse type without the null."""
    return kind[len("Nullable("):-1] if kind.startswith("Nullable(") else kind


# Arrow types -> ClickHouse column types. Only plain values can be null there.
def _ch_type(t: "pa.DataType") -> str:
    import pyarrow as pa

    if pa.types.is_list(t):
        return f"Array({_ch_type(t.value_type)})"
    if pa.types.is_map(t):
        return f"Map({_ch_required(_ch_type(t.key_type))}, {_ch_type(t.item_type)})"
    if pa.types.is_struct(t):
        return f"Tuple({', '.join(f'{clickhouse.ident(f.name)} {_ch_type(f.type)}' for f in t)})"
    if pa.types.is_boolean(t):
        plain = "Bool"
    elif pa.types.is_integer(t):
        plain = f"Int{t.bit_width}"
    elif pa.types.is_floating(t):
        plain = "Float64" if t.bit_width == 64 else "Float32"
    elif pa.types.is_decimal(t):
        plain = f"Decimal({t.precision}, {t.scale})"
    elif pa.types.is_date(t):
        plain = "Date32"
    elif pa.types.is_timestamp(t):
        plain = "DateTime64(6, 'UTC')"
    else:
        plain = "String"
    return f"Nullable({plain})"


# A table exuvia prepares rows in: `<table>__exuvia_<id>`.
_CH_STAGING = "__exuvia_"


class ClickHouseDestination:
    """A ClickHouse database, through clickhouse-connect."""

    def __init__(self, name: str, settings: dict[str, Any]):
        self.name = name
        self.url = settings.get("url")
        try:
            clickhouse.parse(self.url if isinstance(self.url, str) else "")
        except ValueError as e:
            raise DestinationError(f"destination {name} needs `url`. {e}") from None

    def publish(
        self, table: str, schema: "pa.Schema", column: str | None, values: list[str] | None,
        batches: Iterable["pa.Table"],
    ) -> str | None:
        parts = table.split(".")
        if len(parts) > 2:
            raise DestinationError(f"a ClickHouse table is <database>.<table> or <table>, not {table!r}")
        try:
            client = clickhouse.connect(str(self.url), clickhouse.WRITE_WAIT_S, {
                # The rows as sent: no batch dropped for looking like the last
                # one, none queued, none refused for its number of partitions.
                "insert_deduplicate": 0, "async_insert": 0, "max_partitions_per_insert_block": 0,
                "date_time_overflow_behavior": "throw",  # rather than wrap around
                "allow_nullable_key": 1, "max_query_size": 100_000_000,
                # Behind one address there can be several replicas (ClickHouse Cloud).
                "select_sequential_consistency": 1,
                # What is dropped is a copy, or a partition this node wrote.
                "max_table_size_to_drop": 0, "max_partition_size_to_drop": 0,
            })
        except ImportError as e:
            raise DestinationError(
                f"destination {self.name} is a ClickHouse database, which needs clickhouse-connect: "
                "pip install 'exuvia[clickhouse]'"
            ) from e
        try:
            database = parts[0] if len(parts) == 2 else str(client.command("select currentDatabase()"))
            return self._publish(client, database, parts[-1], normalize(schema), column, values, batches)
        finally:
            client.close()

    @staticmethod
    def _table(client: Any, database: str, name: str) -> dict[str, Any] | None:
        rows = client.query(
            "select engine, partition_key, sorting_key, primary_key, storage_policy from system.tables "
            f"where database = {clickhouse.text(database)} and name = {clickhouse.text(name)}"
        ).named_results()
        return next(iter(rows), None)

    def _publish(
        self, client: Any, database: str, name: str, schema: "pa.Schema", column: str | None,
        values: list[str] | None, batches: Iterable["pa.Table"],
    ) -> str | None:
        target = f"{clickhouse.ident(database)}.{clickhouse.ident(name)}"
        types = {f.name: _ch_type(f.type) for f in schema}
        info = self._table(client, database, name)
        if info is None:
            if not types:  # only partitions to drop, of a table that is gone
                return None
            if not client.command(f"select count() from system.databases where name = {clickhouse.text(database)}"):
                client.command(f"create database if not exists {clickhouse.ident(database)}")
            made = {**types, column: _ch_required(types[column])} if column else types
            by = column if column and not made[column].startswith("Float") else None  # not a partition key there
            client.command(
                f"create table if not exists {target} "
                f"({', '.join(f'{clickhouse.ident(c)} {t}' for c, t in made.items())}) engine = MergeTree "
                + (f"partition by {clickhouse.ident(by)} " if by else "") + "order by tuple()"
            )
            info = self._table(client, database, name)
        if info is None or not info["engine"].endswith("MergeTree"):
            raise DestinationError(
                f"{database}.{name} is a {(info or {}).get('engine')} table: only a MergeTree table (of any kind) "
                "can have its partitions replaced"
            )

        def columns() -> dict[str, tuple[str, str]]:
            return {c: (t, how) for c, t, how in client.query(
                "select name, type, default_kind from system.columns "
                f"where database = {clickhouse.text(database)} and table = {clickhouse.text(name)} order by position"
            ).result_rows}

        have = columns()
        if lacking := [c for c in types if c not in have]:
            client.command(f"alter table {target} " + ", ".join(
                f"add column if not exists {clickhouse.ident(c)} {types[c]}" for c in lacking))
            have = columns()
        if column and column not in have:
            raise DestinationError(f"{database}.{name} has no column {column}, so its partitions can't be replaced")

        # Copies of this table a killed publish left behind.
        for (old,) in client.query(
            f"select name from system.tables where database = {clickhouse.text(database)} "
            f"and match(name, {clickhouse.text('^' + re.escape(name + _CH_STAGING) + '[0-9a-f]{12}$')}) "
            "and metadata_modification_time < now() - interval 1 day"
        ).result_rows:
            client.command(f"drop table if exists {clickhouse.ident(database)}.{clickhouse.ident(old)}")

        staging = f"{clickhouse.ident(database)}.{clickhouse.ident(name + _CH_STAGING + uuid.uuid4().hex[:12])}"
        client.command(
            f"create table {staging} as {target} engine = MergeTree "
            + (f"partition by {info['partition_key']} " if info["partition_key"] else "")
            + f"order by ({info['sorting_key']}) "
            + (f"primary key ({info['primary_key']}) " if info["primary_key"] else "")
            + f"settings storage_policy = {clickhouse.text(info['storage_policy'])}, allow_nullable_key = 1"
        )
        try:
            ready = self._insert(client, staging, schema, types, {c: t for c, (t, _how) in have.items()}, batches)

            def held(where: str = "1") -> set[str]:
                return {p for (p,) in client.query(
                    f"select distinct _partition_id from {target} where {where}").result_rows}

            if values is None:
                old = held()
            else:
                gone = _ch_in(column or "", have[column or ""][0], values)
                old = held(gone)
                # Rows of other values in the partitions to replace, where the
                # table is not partitioned as the node is: they go along.
                touched = sorted(old | self._partitions(client, staging))
                if touched:
                    kept = ", ".join(clickhouse.ident(c) for c, (_t, how) in have.items() if how in ("", "DEFAULT"))
                    ready += client.command(
                        f"insert into {staging} ({kept}) select {kept} from {target} "
                        f"where _partition_id in ({', '.join(map(clickhouse.text, touched))}) and not {gone}"
                    ).written_rows
            # A partition not seen here is dropped from the table below, so
            # never go on from a replica that lags behind what was written.
            if (seen := int(client.command(f"select count() from {staging}"))) != ready:
                raise RuntimeError(f"{ready} rows were prepared and the server shows {seen}: nothing was replaced")
            new = self._partitions(client, staging)
            changes = [f"replace partition id {clickhouse.text(p)} from {staging}" for p in sorted(new)]
            changes += [f"drop partition id {clickhouse.text(p)}" for p in sorted(old - new)]
            commit = None
            for i in range(0, len(changes), 500):
                done = client.command(f"alter table {target} " + ", ".join(changes[i:i + 500]))
                commit = done.query_id()
            return commit
        finally:
            client.command(f"drop table if exists {staging}")

    @staticmethod
    def _partitions(client: Any, table: str) -> set[str]:
        return {p for (p,) in client.query(f"select distinct _partition_id from {table}").result_rows}

    @staticmethod
    def _insert(
        client: Any, staging: str, schema: "pa.Schema", types: dict[str, str], have: dict[str, str],
        batches: Iterable["pa.Table"],
    ) -> int:
        """Send ``batches``; returns their number of rows. A value the table's own type can't hold, a null
        in a column without them included, fails rather than being changed."""
        import pyarrow as pa

        def plain(t: pa.DataType) -> pa.DataType:  # what _ch_type stores as text, as text
            if pa.types.is_time(t) or pa.types.is_duration(t) or pa.types.is_interval(t):
                return pa.string()
            return pa.float32() if pa.types.is_float16(t) else t

        sent = pa.schema([pa.field(f.name, plain(f.type), True) for f in schema])
        names = {c: clickhouse.ident(c) for c in types}
        cast = [n if types[c] == have[c] else f"accurateCast({n}, {clickhouse.text(have[c])})" for c, n in names.items()]
        structure = ", ".join(f"{n} {types[c]}" for c, n in names.items())
        sql = (f"insert into {staging} ({', '.join(names.values())}) select {', '.join(cast)} "
               f"from input({clickhouse.text(structure)}) format ArrowStream")
        rows = 0
        for batch in batches:
            if batch.num_rows:
                sink = pa.BufferOutputStream()
                with pa.ipc.new_stream(sink, sent, options=pa.ipc.IpcWriteOptions(compression="lz4")) as out:
                    out.write_table(conform(batch, sent))
                client.command(sql, data=sink.getvalue().to_pybytes())
                rows += batch.num_rows
        return rows


def _ch_in(column: str, kind: str, values: list[str]) -> str:
    """Whether a row's ``column`` is one of ``values``, partition values as
    DuckDB writes them as text. Never null."""
    base = clickhouse.base_type(kind)
    listed = f"arrayJoin([{', '.join(map(clickhouse.text, values))}])"
    if base.startswith("DateTime"):
        field = f"toDateTime64({clickhouse.ident(column)}, 6, 'UTC')"
        wanted = f"parseDateTime64BestEffort({listed}, 6, 'UTC')"
    else:
        field, wanted = clickhouse.ident(column), f"CAST({listed} AS {base})"
    return f"ifNull({field} in (select {wanted}), 0)"
