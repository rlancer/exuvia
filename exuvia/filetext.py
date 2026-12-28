"""What is in a file, for a node and for the workbench's preview of one.

``read_table`` reads a spreadsheet (CSV, TSV, Excel) as a table with typed
columns: behind :func:`exuvia.read_table`, and behind the preview shown before
a sheet is made a table, so the two are the same. ``pages`` gives any
document's text a page at a time: behind :func:`exuvia.read_pages`.
``inspect`` is what a folder keeps of a file as it is uploaded: how many pages
it has, and whether it holds any text (a scan has none).
"""

from __future__ import annotations

import datetime as dt
import io
import os
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any

from .source_files import (
    _clean_pdf_page_text, _decode_text_bytes, _parse_eml, _parse_msg, _preview_docx, _preview_pptx, _strip_html_to_text,
)

DELIMITED = (".csv", ".tsv")
EXCEL = (".xlsx", ".xlsm")
SPREADSHEETS = (*DELIMITED, *EXCEL)
_TEXT_TYPES = (".md", ".markdown", ".txt", ".json", ".log", ".yaml", ".yml", ".xml", ".sql", ".py", ".ini", ".toml", ".rst")
# Reading every page of a long PDF to say how many it has is not worth the wait of an upload.
INSPECT_PAGES = 20
INSPECT_MAX_BYTES = 60 * 1024 * 1024
_ALL = 1 << 40


class UnreadableFile(ValueError):
    """The file can't be read as what was asked of it, in words for the person."""


def is_spreadsheet(filename: str) -> bool:
    return Path(filename).suffix.lower() in SPREADSHEETS


# -- spreadsheets ---------------------------------------------------------------

def sheets(path: Path, filename: str) -> list[str]:
    """The names of an Excel workbook's sheets; none for a CSV, which is one table."""
    if Path(filename).suffix.lower() not in EXCEL:
        return []
    book = _workbook(path)
    try:
        return [ws.title for ws in book.worksheets]
    finally:
        book.close()


def _workbook(path: Path) -> Any:
    import openpyxl

    try:
        # From an open file: openpyxl judges a path by its extension.
        return openpyxl.load_workbook(io.BytesIO(Path(path).read_bytes()), read_only=True, data_only=True)
    except Exception as e:
        raise UnreadableFile(f"this is not an Excel workbook that can be read ({type(e).__name__})") from e


def read_table(path: Path, filename: str, sheet: str | None = None, *, limit: int | None = None) -> Any:
    """The table in a spreadsheet, as a pandas DataFrame. Its first row that
    is not empty names the columns; empty rows and columns are left out, and a
    column whose cells are of different kinds is text. ``limit``: only that
    many rows."""
    ext = Path(filename).suffix.lower()
    if ext in DELIMITED:
        if sheet:
            raise UnreadableFile(f"{filename} has no sheets: leave `sheet` out")
        return _read_delimited(Path(path), limit)
    if ext not in EXCEL:
        if ext == ".xls":
            raise UnreadableFile(f"{filename} is in the old Excel format: save it as .xlsx and add that")
        raise UnreadableFile(f"{filename} is not a spreadsheet: a table is read from .csv, .tsv, .xlsx or .xlsm")
    book = _workbook(Path(path))
    try:
        names = [ws.title for ws in book.worksheets]
        if not names:
            raise UnreadableFile(f"{filename} has no sheets")
        if sheet is not None and sheet not in names:
            raise UnreadableFile(f"{filename} has no sheet named {sheet!r}: it has {', '.join(names)}")
        rows = book[sheet or names[0]].iter_rows(values_only=True)
        return _frame(rows, limit)
    finally:
        book.close()


def _frame(rows: Any, limit: int | None) -> Any:
    import pandas as pd

    head: tuple[Any, ...] | None = None
    body: list[tuple[Any, ...]] = []
    for row in rows:
        if all(v is None or v == "" for v in row):
            continue
        if head is None:
            head = tuple(row)
            continue
        body.append(tuple(row))
        if limit is not None and len(body) >= limit:
            break
    if head is None:
        return pd.DataFrame()
    width = max([len(head), *(len(r) for r in body)])
    columns: dict[str, Any] = {}
    for i in range(width):
        cells = [r[i] if i < len(r) and r[i] != "" else None for r in body]
        title = head[i] if i < len(head) else None
        named = title is not None and str(title).strip()
        if not named and all(c is None for c in cells):
            continue
        base = " ".join(str(title).split()) if named else f"column_{i + 1}"
        name, n = base, 2
        while name in columns:
            name, n = f"{base}_{n}", n + 1
        columns[name] = _typed(cells)
    return pd.DataFrame(columns)


def _typed(cells: list[Any]) -> Any:
    """A column of one kind: numbers, dates, true or false, or else text."""
    import pandas as pd

    kinds = {type(c) for c in cells if c is not None}
    if kinds and kinds <= {bool}:
        return pd.array(cells, dtype="boolean")
    if kinds and kinds <= {int}:
        with suppress(OverflowError):
            return pd.array(cells, dtype="Int64")
    if kinds and kinds <= {int, float}:
        return pd.array([None if c is None else float(c) for c in cells], dtype="Float64")
    if kinds and kinds <= {dt.datetime, dt.date}:
        # Microseconds: Excel holds dates a nanosecond clock can't.
        return pd.Series(
            [None if c is None else c if isinstance(c, dt.datetime) else dt.datetime.combine(c, dt.time()) for c in cells],
            dtype="datetime64[us]",
        ).array
    return pd.array([None if c is None else _said(c) for c in cells], dtype="string")


def _said(cell: Any) -> str:
    if isinstance(cell, dt.datetime) and cell.time() == dt.time():
        return cell.date().isoformat()
    if isinstance(cell, float) and cell.is_integer() and abs(cell) < 1e15:
        return str(int(cell))
    return str(cell)


def _read_delimited(path: Path, limit: int | None) -> Any:
    import duckdb

    copy: str | None = None
    con = duckdb.connect()
    try:
        source = str(path)
        if not _is_utf8(path):  # saved by Excel in the computer's own encoding
            text, _ = _decode_text_bytes(path.read_bytes())
            fd, copy = tempfile.mkstemp(prefix="exuvia-csv-", suffix=".csv")
            with os.fdopen(fd, "w", encoding="utf-8", newline="") as f:
                f.write(text)
            source = copy
        # Every row is looked at to tell a column's type, so a stray word in row 90,000 makes it text, not an error.
        rel = con.read_csv(source, sample_size=-1)
        return (rel.limit(limit) if limit is not None else rel).df()
    except duckdb.Error as e:
        raise UnreadableFile(f"this can't be read as a table: {str(e).splitlines()[0]}") from e
    finally:
        con.close()
        if copy:
            with suppress(OSError):
                os.unlink(copy)


def _is_utf8(path: Path) -> bool:
    import codecs

    decoder = codecs.getincrementaldecoder("utf-8")()
    with open(path, "rb") as f:
        try:
            while chunk := f.read(1 << 20):
                decoder.decode(chunk)
            decoder.decode(b"", True)
        except UnicodeDecodeError:
            return False
    return True


# -- text -----------------------------------------------------------------------

def _pdf_pages(path: Path, most: int | None = None) -> tuple[list[str], int]:
    import pypdf

    try:
        reader = pypdf.PdfReader(str(path), strict=False)
        if reader.is_encrypted and not reader.decrypt(""):
            raise UnreadableFile("this PDF is password-protected")
        total = len(reader.pages)
    except UnreadableFile:
        raise
    except Exception as e:
        raise UnreadableFile(f"this PDF can't be read ({type(e).__name__})") from e
    out = []
    for i in range(total if most is None else min(total, most)):
        try:
            page = reader.pages[i]
            text, unreadable = _clean_pdf_page_text(page.extract_text() or "", page)
        except Exception:  # noqa: BLE001 - one damaged page must not lose the others
            text, unreadable = "", True
        out.append("" if unreadable else text)
    return out, total


def pages(path: Path, filename: str, media_type: str = "") -> list[dict[str, Any]]:
    """A document's text, ``[{"page": 1, "text": ...}]``: the pages of a PDF,
    the slides of a deck, the sheets of a workbook, and one page for anything
    else that has text. A page without text has ``""``; a picture, or a type
    that is not read, gives no pages."""
    path = Path(path)
    ext = Path(filename).suffix.lower()
    if ext == ".pdf" or media_type == "application/pdf":
        texts, _ = _pdf_pages(path)
    elif ext in EXCEL:
        texts = []
        for name in sheets(path, filename):
            df = read_table(path, filename, name)
            texts.append(f"{name}\n{df.to_csv(index=False, sep=chr(9))}" if len(df.columns) else "")
    elif ext == ".docx":
        texts = [_words(_read(_preview_docx, path, filename, max_chars=_ALL)["blocks"])]
    elif ext == ".pptx":
        texts = ["\n".join([s["title"], *s["blocks"]]).strip() for s in _read(_preview_pptx, path, filename, max_slides=_ALL)["slides"]]
    elif ext in (".eml", ".msg"):
        mail = _read(_parse_eml if ext == ".eml" else _parse_msg, path, filename)[0]
        head = mail["headers"]
        lines = [f"{k.title()}: {head[k]}" for k in ("from", "to", "date", "subject") if head.get(k)]
        texts = ["\n".join([*lines, "", mail["body"]]).strip()]
    elif ext in (".html", ".htm") or media_type == "text/html":
        texts = [_strip_html_to_text(_decode_text_bytes(path.read_bytes())[0])]
    elif ext in _TEXT_TYPES or ext in DELIMITED or media_type.startswith("text/") or media_type == "application/json":
        texts = [_decode_text_bytes(path.read_bytes())[0]]
    else:
        return []
    return [{"page": n, "text": t} for n, t in enumerate(texts, 1)]


def _read(how: Any, path: Path, filename: str, **kw: Any) -> Any:
    try:
        return how(path.read_bytes(), **kw)
    except Exception as e:
        raise UnreadableFile(f"{filename} can't be read ({type(e).__name__})") from e


def _words(blocks: list[dict[str, Any]]) -> str:
    out = []
    for b in blocks:
        out.append("\n".join("\t".join(r) for r in b["rows"]) if b["type"] == "table" else b["text"])
    return "\n\n".join(out)


def inspect(path: Path, filename: str, media_type: str) -> dict[str, Any]:
    """``{"pages", "has_text"}`` of a file being uploaded; None for what is
    not known (a type without pages, a file too big or damaged to look into)."""
    found: dict[str, Any] = {"pages": None, "has_text": None}
    if media_type.startswith("image/"):
        return {**found, "has_text": False}
    if Path(filename).suffix.lower() != ".pdf" or Path(path).stat().st_size > INSPECT_MAX_BYTES:
        return found
    with suppress(UnreadableFile):
        texts, total = _pdf_pages(Path(path), INSPECT_PAGES)
        found["pages"] = total
        # A scan can carry a stamp or a page number: a few characters a page are not its text.
        found["has_text"] = sum(len(t) for t in texts) >= 20 * max(1, len(texts)) or (total <= 1 and any(len(t) >= 3 for t in texts))
    return found
