# JSON encoding benchmarks

An Exuvia project that times the JSON writers a data answer could use
(`exuvia.outputs.encode_json`), on answers shaped like real ones, and checks
each one's output against today's. Nothing in `exuvia/` is changed: the
workbench it measures picks its encoder from a request header, inside the
benchmark's own process.

## Run it

```bash
uv run --with orjson --with msgspec --with ujson --with python-rapidjson exuvia run benchmarks/json_encoding
uv run exuvia serve benchmarks/json_encoding
```

A library that is not installed is left out. Each step takes about a minute or
less, one after another so that they do not disturb each other's clock. Run
parameters: `repeats`, `big_rows`, `requests`.

## What it compares

| Writer | |
|---|---|
| `pydantic_core` | today's `encode_json` |
| `orjson` | the `encode_json` before it |
| `msgspec`, `stdlib`, `ujson`, `rapidjson` | the library, with the columns it would write differently (by DuckDB type: time zones, intervals, blobs, maps, small decimals) put through `json_value` first |
| `duckdb_sql` | DuckDB writes each row as JSON text, so no value becomes a Python object; column types it does not cover go the `stdlib` way |
| `before` | `json_value` over every value, then `json.dumps`: what the first native encoder replaced |

| Column in `summary` | |
|---|---|
| `alone_ms` | the library's call by itself, where it can write the answer at all |
| `function_ms` | the whole function, a drop-in for `encode_json` |
| `fetch_and_function_ms` | with DuckDB's fetch of the rows before it |
| `request_p50_ms`, `request_p95_ms` | `POST /api/query` to a running workbench, over loopback |
| `differences` | cases in `check_values` whose value is not today's |

A JSON answer of a table stops at 5,000 rows (`outputs.JSON_MAX`), so the
100,000-row answer is timed at the encoder only: no request returns it as JSON.

## Measured

When orjson was still `encode_json`; pydantic_core then took its place.

Windows 11, Intel N95 (4 cores), 16 GB, balanced power plan, other programs
open; CPython 3.14.0, DuckDB 2.0.1, orjson 3.13.0, msgspec 0.23.0,
pydantic_core 2.50.4, ujson 6.1.0, python-rapidjson 1.26. Medians in ms (7 runs
of the function, 35 for the 200-row page, 3 for 100,000 rows; 15 requests).
The encoder timings on CPython 3.12.11 rank the main writers the same way
except on `time_zone_5k`, where they are close together.

The whole function (`function_ms`):

| Answer | Size | orjson | msgspec | pydantic_core | ujson | rapidjson | stdlib | before |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 200 rows, mixed columns | 19 KB | 0.17 | 0.11 | 0.28 | 0.87 | 0.77 | 1.13 | 1.47 |
| 5,000 rows, mixed | 469 KB | 2.6 | 1.5 | 5.8 | 18.2 | 15.4 | 21.2 | 30.1 |
| 5,000 rows, 40 numeric columns | 3.0 MB | 6.3 | 12.1 | 15.5 | 24.6 | 113 | 95.1 | 152 |
| 5,000 rows, text, non-ASCII | 1.8 MB | 1.6 | 3.2 | 4.2 | 10.5 | 13.5 | 19.1 | 27.2 |
| 5,000 rows, NaN, nulls, decimals, nested | 719 KB | 5.3 | 7.5 | 13.2 | 33.3 | 29.9 | 41.5 | 48.0 |
| 5,000 rows, time zone columns | 451 KB | 15.5 | 18.6 | 19.3 | 22.7 | 22.8 | 25.6 | 29.3 |
| JSON output, 20,000 records | 2.3 MB | 5.1 | 9.2 | 16.6 | 22.4 | 40.6 | 53.0 | 140 |
| 100,000 rows, mixed | 9.3 MB | 52 | 39 | 108 | 416 | 301 | 440 | 676 |

A request (`request_p50_ms`):

| Answer | orjson | msgspec | pydantic_core | ujson | rapidjson | stdlib | before | duckdb_sql |
|---|---:|---:|---:|---:|---:|---:|---:|---:|
| 200 rows, mixed | 15.4 | 14.2 | 16.6 | 16.1 | 14.7 | 15.9 | 16.4 | 17.8 |
| 5,000 rows, mixed | 46.0 | 45.9 | 50.0 | 62.1 | 58.5 | 66.0 | 73.5 | 24.7 |
| 5,000 rows, 40 numeric | 52.7 | 59.0 | 59.0 | 76.3 | 148 | 147 | 192 | 61.7 |
| 5,000 rows, text | 36.0 | 39.2 | 37.8 | 48.2 | 53.3 | 50.9 | 61.4 | 53.5 |
| 5,000 rows, NaN, decimals, nested | 80.9 | 82.6 | 90.9 | 115 | 112 | 120 | 125 | 116 |
| 5,000 rows, mixed, 8 clients: requests/s | 25.0 | 24.8 | 21.2 | 17.6 | 18.5 | 16.1 | 13.3 | 74.6 |

Differences of a millisecond or two between requests are noise. Most of a large
answer's time is DuckDB's `fetchall` making Python objects, not the encoder.

Peak memory added while writing the 100,000 rows (a 9.3 MB answer): orjson
1.4 MB, msgspec 7.1, stdlib 10.7, pydantic_core 11.0, rapidjson 11.0, ujson
31.7, before 42.3.

Output against today's, over 50 DuckDB expressions and the six table answers:

| Writer | |
|---|---|
| orjson | the same bytes everywhere |
| msgspec | `1e16` where today writes `1e+16`: the same number |
| stdlib | `1e-07` and `1e-05` where today writes `1e-7` and `0.00001`: the same numbers |
| ujson | `1e-5` where today writes `0.00001`: the same number |
| rapidjson | as stdlib, and a blob inside a VARIANT comes out as text |
| duckdb_sql | large floats spelled differently; an infinite date or timestamp as `"infinity"`, not the clamped date |

The libraries' own calls, without the columns put through Python first, differ
more: `check_values`, `form = 'raw'`, lists each case.
