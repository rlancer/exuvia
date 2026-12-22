"""SQL cut into tokens by DuckDB's own tokenizer, each with its text.

``duckdb.tokenize`` gives where each token starts, counted in bytes of the
SQL's UTF-8: cutting the string itself there is wrong after the first letter
that is not ASCII. Everything that looks at a statement's tokens reads them
here."""

from __future__ import annotations

from typing import Any, NamedTuple


class Token(NamedTuple):
    kind: Any  # a duckdb.token_type
    text: str  # without the space after it
    start: int  # where it begins in the SQL, in characters

    @property
    def name(self) -> str | None:
        """The name it is, unquoted; None for anything that can't be one. A
        name that is also a keyword of DuckDB counts."""
        import duckdb

        if self.kind not in (duckdb.token_type.identifier, duckdb.token_type.keyword):
            return None
        if len(self.text) >= 2 and self.text[0] == self.text[-1] == '"':
            return self.text[1:-1].replace('""', '"')
        return self.text


def tokenize(sql: str) -> list[Token]:
    """The tokens of ``sql``, comments included. Raises duckdb.Error where
    DuckDB can't read it."""
    import duckdb

    raw = sql.encode("utf-8")
    found = duckdb.tokenize(sql)
    out: list[Token] = []
    start = len(raw[: found[0][0]].decode("utf-8")) if found else 0
    for i, (pos, kind) in enumerate(found):
        stop = found[i + 1][0] if i + 1 < len(found) else len(raw)
        text = raw[pos:stop].decode("utf-8")
        out.append(Token(kind, text.strip(), start))
        start += len(text)
    return out
