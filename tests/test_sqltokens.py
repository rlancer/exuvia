"""SQL cut into tokens where DuckDB says, whatever letters it holds."""

import duckdb
import pytest

from exuvia.runner import _without_trailing_terminators
from exuvia.sqltokens import tokenize

SQL = """-- caf\u00e9
select '\u65e5\u672c' as "na\u00efve ""x\"\"", \U0001f695, t.a /* \u00e9 */ from "T" ;  -- fin"""


def test_each_token_has_its_own_text_and_place():
    tokens = tokenize(SQL)
    assert [t.text for t in tokens if t.kind != duckdb.token_type.comment] == [
        "select", "'\u65e5\u672c'", "as", '"na\u00efve ""x"""', ",", "\U0001f695", ",", "t", ".", "a", "from", '"T"', ";",
    ]
    assert all(SQL[t.start:].startswith(t.text) for t in tokens)
    assert [t.name for t in tokens if t.name] == ["select", "as", 'na\u00efve "x"', "\U0001f695", "t", "a", "from", "T"]
    assert tokenize("") == []


@pytest.mark.parametrize("word", ["plain", "\u00e9\u00e9\u00e9\u00e9\u00e9", "\u65e5\u672c\u8a9e", "\U0001f695"])
def test_what_follows_the_last_statement_is_cut_off_and_no_more(word):
    sql = f"select '{word}' as x from t"
    assert _without_trailing_terminators(f"{sql}; ; -- {word}\n").rstrip() == sql
    assert _without_trailing_terminators(sql) == sql
