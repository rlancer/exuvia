"""Every value today's encoder writes, compared with each other writer's."""

from __future__ import annotations

import json

import exuvia
import pandas as pd

# DuckDB expressions: each type once, and the values that are awkward in JSON.
VALUES = [
    "null", "true", "42::bigint", "(-9223372036854775808)::bigint", "18446744073709551615::ubigint",
    "170141183460469231731687303715884105727::hugeint", "1.5::double", "0.1::float", "-0.0::double",
    "1e-7::double", "1e-5::double", "1e16::double", "1e300::double", "5e-324::double", "'nan'::double",
    "'-inf'::float", "123.450::decimal(10,3)", "0.0000001::decimal(10,7)", "0::decimal(10,8)",
    "12345678901234567890123456789.123::decimal(38,3)", "'héllo ☃ \"q\" \\n / </script>'",
    "chr(1) || chr(10) || chr(127) || chr(8232)", "'a'::enum('a','b')", "date '2024-01-02'", "'-infinity'::date",
    "timestamp '2024-01-02 03:04:05'", "timestamp '2024-01-02 03:04:05.12'", "'infinity'::timestamp",
    "timestamp_ns '2024-01-02 03:04:05.123456789'", "timestamptz '2024-07-02 03:04:05.5+00'",
    "timestamptz '1850-01-01 00:00:00+00'", "time '03:04:05.25'", "'03:04:05+02'::timetz",
    "interval '1 day 2 hours 3.5 seconds'", "'\\xAA\\x00ab'::blob", "'ab'::blob",
    "'550e8400-e29b-41d4-a716-446655440000'::uuid", "'0101'::bit", "'{\"a\":1}'::json", "[1, 2, null]",
    "[[1.5, 'nan'::double]]", "{'a': 1, 'b': [timestamp '2024-01-01'], 'c': 'x'}",
    "{'t': timestamptz '1850-01-01 00:00:00+00'}", "map(['k'], [date '2024-01-01'])", "map([1, 2], ['a', 'b'])",
    "'ab'::blob::variant", "(interval '1 day')::variant", "map([true], [1])", "map([timestamp '2024-01-01 01:02:03'], [1])", "map([1.5], [1])",
]


@exuvia.node()
def check_values() -> pd.DataFrame:
    from exuvia.outputs import encode_json, query_json
    from lib.encoders import EXACT, RAW, encode_written, installed, json_table_duckdb, same
    from lib.payloads import PAYLOADS, answer, connect, sql

    def attempt(encode, content):
        try:
            return encode(content)
        except Exception as e:  # noqa: BLE001 - a refusal is a result here
            return f"raises {type(e).__name__}"

    con = connect()
    out = []

    def compare(form: str, name: str, case: str, got, want: bytes) -> None:
        if got == want:
            verdict = "same bytes"
        elif isinstance(got, bytes) and same(json.loads(got), json.loads(want)):
            verdict = "same values"
        else:
            verdict = "DIFFERENT" if isinstance(got, bytes) else "raises"
        out.append({
            "form": form, "encoder": name, "case": case, "verdict": verdict,
            "today": want.decode()[:200], "got": (got.decode() if isinstance(got, bytes) else got)[:200],
        })

    for expr in VALUES:
        content = query_json(con, f"select {expr} as v", 10, raw=True)
        cell = {"rows": content["rows"]}
        for name, encode in installed(RAW).items():
            compare("raw", name, expr, attempt(encode, cell), encode_json(cell))
        for name, encode in installed(EXACT).items():
            compare("exact", name, expr, attempt(encode, content), encode_json(content))
        written = json_table_duckdb(con.sql(f"select {expr} as v"), True, 10)
        compare("exact", "duckdb_sql", expr, attempt(encode_written, written), encode_json(content))
    for payload, (_, n) in PAYLOADS.items():
        content = answer(con, payload)
        want = encode_json(content)
        for name, encode in installed(EXACT).items():
            compare("exact", name, payload, attempt(encode, content), want)
        written = json_table_duckdb(con.sql(sql(payload)), True, n)
        compare("exact", "duckdb_sql", payload, attempt(encode_written, written), want)
    return pd.DataFrame(out)
