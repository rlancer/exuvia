"""Versioned source files of any type, safe preview extractors, and original downloads (#737).

Every file produced by a Python node (``exuvia.attach_file`` / ``exuvia.file``)
or uploaded by an authorized push publisher (``POST /api/nodes/{name}/files``)
is stored byte-for-byte untouched under ``.exuvia/artifacts/<node>/files/``
and recorded in the project store's ``source_files`` table with an opaque
versioned ID (``exf_<16hex>``).

Security & correctness invariants:
- Exact original bytes, filename, media type, size and SHA-256 are preserved
  independently of any preview or conversion.
- Preview extraction happens server-side in pure Python with zero execution of
  embedded scripts, macros, active HTML, SVG scripts, PDF JavaScript, or XML
  external entities (XXE).
- Every reference resolves strictly to its recorded version. Missing (404),
  expired (410), or unauthorized (403) versions fail explicitly and NEVER
  silently substitute the latest version.
- Unknown formats or corrupt files cleanly return a ``fallback`` preview with
  metadata and authorized original download.
"""

from __future__ import annotations

import base64
import csv
import email
import email.policy
import hashlib
import html as html_lib
import io
import json
import mimetypes
import posixpath
import re
import struct
import uuid
import xml.etree.ElementTree as ET
import zipfile
import zlib
from pathlib import Path
from typing import Any

STORED_NAME = re.compile(r"[0-9a-f]{16}(\.[a-z0-9]{1,16})?")  # write_bytes_to_dir: the start of the sha256, and an extension
MAX_SOURCE_FILE_BYTES = 100 * 1024 * 1024  # 100 MB per attached file
MAX_PREVIEW_TEXT_CHARS = 250_000
MAX_PREVIEW_ROWS = 500
MAX_PREVIEW_COLS = 100
MAX_PREVIEW_SHEETS = 25
MAX_PREVIEW_PAGES = 200
MAX_PREVIEW_SLIDES = 200
MAX_XML_BYTES = 20 * 1024 * 1024

_SAFE_EXT = re.compile(r"^\.[A-Za-z0-9]{1,12}$")
_SAFE_FILENAME_CHARS = re.compile(r"[\x00-\x1f\x7f/\\]+")
_DOCTYPE_RE = re.compile(rb"<!(?:DOCTYPE|ENTITY)\b[^>]*>", re.IGNORECASE)
_SCRIPT_STYLE_RE = re.compile(r"<(script|style)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_CELL_REF_RE = re.compile(r"^([A-Z]+)(\d+)$")

_SAFE_RASTER_IMAGES = frozenset({
    "image/png",
    "image/jpeg",
    "image/webp",
    "image/gif",
    "image/bmp",
    "image/avif",
})


class SourceFileError(ValueError):
    """Invalid source file input or request."""


class SourceFileNotFoundError(LookupError):
    """The referenced source file version (or its bytes) is missing."""


class SourceFileExpiredError(LookupError):
    """The referenced source file version was expired by retention."""


class SourceFileForbiddenError(PermissionError):
    """Caller or view is not authorized to access this source file version."""


def new_file_id() -> str:
    return f"exf_{uuid.uuid4().hex[:16]}"


def clean_filename(raw: str | None, default: str = "file.bin") -> str:
    if not raw or not isinstance(raw, str):
        return default
    # Strip any directory components and control characters while keeping user-visible filename intact.
    base = posixpath.basename(raw.replace("\\", "/")).strip()
    base = _SAFE_FILENAME_CHARS.sub("_", base).strip(". ")
    if not base:
        return default
    return base[:240]


def guess_media_type(filename: str, explicit: str | None = None) -> str:
    if explicit and isinstance(explicit, str):
        ct = explicit.split(";", 1)[0].strip().lower()
        if ct and "/" in ct and ct != "application/octet-stream":
            return ct
    ext = Path(filename).suffix.lower()
    overrides = {
        ".md": "text/markdown",
        ".markdown": "text/markdown",
        ".csv": "text/csv",
        ".tsv": "text/tab-separated-values",
        ".json": "application/json",
        ".pdf": "application/pdf",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
        ".eml": "message/rfc822",
        ".msg": "application/vnd.ms-outlook",
        ".png": "image/png",
        ".jpg": "image/jpeg",
        ".jpeg": "image/jpeg",
        ".webp": "image/webp",
        ".gif": "image/gif",
        ".bmp": "image/bmp",
        ".avif": "image/avif",
        ".svg": "image/svg+xml",
        ".txt": "text/plain",
        ".log": "text/plain",
    }
    if ext in overrides:
        return overrides[ext]
    guessed, _ = mimetypes.guess_type(filename)
    return (guessed or (explicit.split(";", 1)[0].strip().lower() if explicit else "") or "application/octet-stream")


def safe_storage_ext(filename: str) -> str:
    ext = Path(filename).suffix.lower()
    return ext if _SAFE_EXT.match(ext) else ".bin"


def storage_rel_path(node: str, sha256: str, filename: str) -> str:
    return f".exuvia/artifacts/{node}/files/{sha256[:16]}{safe_storage_ext(filename)}"


def sent_file(sf: Any) -> tuple[str, str]:
    """The stored name and sha256 of a file attached on another machine (an
    executor, a runner), from what it says of it. ``SourceFileError`` when that
    is not what ``write_bytes_to_dir`` describes one as."""
    if isinstance(sf, dict):
        name, digest = sf.get("local_name"), sf.get("sha256")
        if (
            isinstance(name, str) and STORED_NAME.fullmatch(name)
            and isinstance(digest, str) and re.fullmatch(r"[0-9a-f]{64}", digest) and digest[:16] == name[:16]
            and isinstance(sf.get("id"), str) and re.fullmatch(r"exf_[0-9a-f]{16}", sf["id"])
            and isinstance(sf.get("filename"), str) and isinstance(sf.get("media_type"), str)
            and isinstance(sf.get("size"), int)
        ):
            return name, digest
    raise SourceFileError("the answer does not describe an attached file")


def write_bytes_to_dir(
    base_dir: Path,
    raw: bytes,
    *,
    filename: str,
    media_type: str | None = None,
    source_key: str | None = None,
    file_id: str | None = None,
) -> tuple[Path, dict[str, Any]]:
    """Write ``raw`` bytes untouched into ``base_dir / <sha16><ext>`` and
    return ``(written_path, descriptor)``."""
    if not isinstance(raw, (bytes, bytearray, memoryview)):
        raise SourceFileError("file content must be bytes")
    data = bytes(raw)
    if len(data) > MAX_SOURCE_FILE_BYTES:
        raise SourceFileError(f"file exceeds maximum size ({MAX_SOURCE_FILE_BYTES // (1 << 20)} MB)")
    fname = clean_filename(filename)
    mtype = guess_media_type(fname, media_type)
    digest = hashlib.sha256(data).hexdigest()
    ext = safe_storage_ext(fname)
    fid = file_id or new_file_id()
    base_dir.mkdir(parents=True, exist_ok=True)
    dest = base_dir / f"{digest[:16]}{ext}"
    if not dest.is_file():
        tmp = base_dir / f".{fid}.tmp"
        tmp.write_bytes(data)
        tmp.replace(dest)
    meta = {
        "$exuvia_file": fid,
        "id": fid,
        "filename": fname,
        "media_type": mtype,
        "size": len(data),
        "sha256": digest,
        "source_key": source_key,
        "local_name": dest.name,
    }
    return dest, meta


def public_meta(rec: dict[str, Any]) -> dict[str, Any]:
    """Client-safe metadata for a recorded versioned source file."""
    return {
        "$exuvia_file": rec["id"],
        "id": rec["id"],
        "node": rec["node"],
        "run_id": rec["run_id"],
        "params_key": rec.get("params_key") or "",
        "source_key": rec.get("source_key"),
        "filename": rec["filename"],
        "media_type": rec["media_type"],
        "size": rec["size"],
        "sha256": rec["sha256"],
        "created_at": rec.get("created_at"),
    }


def resolve_authorized_file(
    ws: Any,
    file_id: str,
    *,
    view: str | None = None,
    approved_reads: frozenset[str] | None = None,
    resolved_policy: Any = None,
) -> tuple[dict[str, Any], Path]:
    """Resolve ``file_id`` strictly to its recorded version and verify access.

    Raises:
    - ``SourceFileNotFoundError`` (404) if the version or its stored bytes are missing.
    - ``SourceFileExpiredError`` (410) if the file or its owning run was expired.
    - ``SourceFileForbiddenError`` (403) if ``view`` does not read ``node``, or
      (for app-scoped readers) ``node`` is not approved, the file is not from
      the current output run of ``node``, or the app data policy denies it.
    """
    rec = ws.store.source_file(file_id)
    if rec is None:
        raise SourceFileNotFoundError(f"source file version {file_id!r} was not found")
    if rec.get("expired_at") is not None:
        raise SourceFileExpiredError(f"source file version {file_id!r} has expired and is no longer available")
    run = ws.store.run(rec["run_id"])
    if run is not None and run.get("expired_at") is not None:
        raise SourceFileExpiredError(f"source file version {file_id!r} (run {rec['run_id']}) has expired")

    node = rec["node"]
    if view is not None:
        try:
            ws.view_node(view, node)
        except KeyError as e:
            raise SourceFileNotFoundError(f"no view {view}") from e
        except PermissionError as e:
            raise SourceFileForbiddenError(str(e)) from e
        if approved_reads is not None:
            if node not in approved_reads:
                raise SourceFileForbiddenError(
                    f"source files from node {node} are not approved for app-scoped readers of view {view}"
                )
            cur = ws.store.last_success(node, rec.get("params_key") or "")
            if cur is None or cur["id"] != rec["run_id"]:
                raise SourceFileForbiddenError(
                    f"source file version {file_id!r} is not part of the current approved output of {node}"
                )
        if resolved_policy is not None:
            from .app_policy import policy_output_contains_value

            rule = resolved_policy.rule_for(node)
            if rule is None:
                raise SourceFileForbiddenError(
                    f"source files from node {node} are not accessible under this app's data policy"
                )
            if rule.mode == "aggregate":
                raise SourceFileForbiddenError(
                    f"source files from node {node} are not available for aggregate-only access"
                )
            if not rule.is_unrestricted_all:
                run_params = (run.get("params") or {}) if run is not None else {}
                if not policy_output_contains_value(ws, resolved_policy, node, file_id, params=run_params):
                    raise SourceFileForbiddenError(
                        f"source file version {file_id!r} is not referenced in your authorized rows of {node}"
                    )

    local_str = ws._local_file(rec["rel_path"])
    local = Path(local_str) if local_str else None
    if local is None or not local.is_file():
        raise SourceFileNotFoundError(f"stored bytes for source file version {file_id!r} are missing")
    return rec, local


# ---------------------------------------------------------------------------
# Safe pure-Python preview extractors (zero script/macro/XXE execution)
# ---------------------------------------------------------------------------

def _safe_xml_root(raw: bytes) -> ET.Element:
    if len(raw) > MAX_XML_BYTES:
        raise ValueError("XML part exceeds preview size limit")
    if _DOCTYPE_RE.search(raw):
        raise ValueError("XML DOCTYPE/ENTITY declarations are not allowed in previews")
    return ET.fromstring(raw)


def _strip_html_to_text(raw_html: str) -> str:
    cleaned = _SCRIPT_STYLE_RE.sub("", raw_html)
    cleaned = re.sub(r"<(?:br|p|div|li|tr|h[1-6])\b[^>]*>", "\n", cleaned, flags=re.IGNORECASE)
    cleaned = _TAG_RE.sub("", cleaned)
    cleaned = html_lib.unescape(cleaned)
    lines = [ln.rstrip() for ln in cleaned.splitlines()]
    # Collapse consecutive blank lines
    out: list[str] = []
    blank = False
    for ln in lines:
        if not ln.strip():
            if not blank and out:
                out.append("")
            blank = True
        else:
            out.append(ln)
            blank = False
    return "\n".join(out).strip()


def _col_letters(index_zero: int) -> str:
    n = index_zero + 1
    chars: list[str] = []
    while n > 0:
        n, rem = divmod(n - 1, 26)
        chars.append(chr(65 + rem))
    return "".join(reversed(chars))


def _col_index(letters: str) -> int:
    idx = 0
    for ch in letters.upper():
        idx = idx * 26 + (ord(ch) - 64)
    return idx - 1


def _decode_text_bytes(raw: bytes) -> tuple[str, str]:
    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return raw.decode(enc), enc
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", errors="replace"), "utf-8"


def _preview_text(raw: bytes, filename: str, media_type: str) -> dict[str, Any]:
    text, enc = _decode_text_bytes(raw)
    truncated = len(text) > MAX_PREVIEW_TEXT_CHARS
    if truncated:
        text = text[:MAX_PREVIEW_TEXT_CHARS]
    ext = Path(filename).suffix.lower()
    fmt = "plain"
    if ext in (".md", ".markdown") or media_type == "text/markdown":
        fmt = "markdown"
    elif ext == ".json" or media_type == "application/json":
        fmt = "json"
        try:
            parsed = json.loads(text)
            text = json.dumps(parsed, indent=2, ensure_ascii=False)
            if len(text) > MAX_PREVIEW_TEXT_CHARS:
                text = text[:MAX_PREVIEW_TEXT_CHARS]
                truncated = True
        except ValueError:
            pass
    lines = text.splitlines()
    headings: list[dict[str, Any]] = []
    if fmt == "markdown":
        for i, ln in enumerate(lines, 1):
            m = re.match(r"^(#{1,6})\s+(.+?)\s*#*$", ln)
            if m:
                headings.append({"line": i, "level": len(m.group(1)), "text": m.group(2)})
    return {
        "kind": "text",
        "format": fmt,
        "encoding": enc,
        "text": text,
        "lines": lines[:5000],
        "line_count": len(lines),
        "headings": headings,
        "truncated": truncated,
    }


def _preview_csv(raw: bytes, filename: str, media_type: str) -> dict[str, Any]:
    text, enc = _decode_text_bytes(raw)
    delim = "\t" if (Path(filename).suffix.lower() == ".tsv" or media_type == "text/tab-separated-values") else ","
    reader = csv.reader(io.StringIO(text), delimiter=delim)
    rows: list[list[str]] = []
    max_cols = 0
    truncated_rows = False
    for r in reader:
        if len(rows) >= MAX_PREVIEW_ROWS:
            truncated_rows = True
            break
        clipped = r[:MAX_PREVIEW_COLS]
        max_cols = max(max_cols, len(clipped))
        rows.append(clipped)
    for r in rows:
        if len(r) < max_cols:
            r.extend([""] * (max_cols - len(r)))
    columns = [_col_letters(i) for i in range(max_cols)]
    return {
        "kind": "spreadsheet",
        "format": "tsv" if delim == "\t" else "csv",
        "encoding": enc,
        "sheets": [
            {
                "name": filename,
                "columns": columns,
                "rows": rows,
                "row_count": len(rows),
                "col_count": max_cols,
                "truncated": truncated_rows,
            }
        ],
    }


def _preview_xlsx(raw: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        names = set(zf.namelist())
        if "xl/workbook.xml" not in names:
            raise ValueError("not a valid XLSX workbook (missing xl/workbook.xml)")

        # Shared strings table
        shared_strings: list[str] = []
        if "xl/sharedStrings.xml" in names:
            ss_root = _safe_xml_root(zf.read("xl/sharedStrings.xml"))
            for si in ss_root:
                if si.tag.endswith("}si") or si.tag == "si":
                    parts = [el.text or "" for el in si.iter() if el.tag.endswith("}t") or el.tag == "t"]
                    shared_strings.append("".join(parts))

        # Workbook relationships: rId -> target path
        rels: dict[str, str] = {}
        if "xl/_rels/workbook.xml.rels" in names:
            rel_root = _safe_xml_root(zf.read("xl/_rels/workbook.xml.rels"))
            for rel in rel_root:
                rid = rel.attrib.get("Id")
                target = rel.attrib.get("Target")
                if rid and target:
                    t = target.lstrip("/")
                    if not t.startswith("xl/"):
                        t = posixpath.normpath(f"xl/{t}")
                    rels[rid] = t

        wb_root = _safe_xml_root(zf.read("xl/workbook.xml"))
        sheet_defs: list[tuple[str, str]] = []
        for el in wb_root.iter():
            if el.tag.endswith("}sheet") or el.tag == "sheet":
                sname = el.attrib.get("name") or f"Sheet{len(sheet_defs) + 1}"
                rid = next((v for k, v in el.attrib.items() if k.endswith("}id") or k == "r:id"), None)
                target = rels.get(rid or "") or f"xl/worksheets/sheet{len(sheet_defs) + 1}.xml"
                if target in names:
                    sheet_defs.append((sname, target))
        if not sheet_defs:
            for nm in sorted(n for n in names if n.startswith("xl/worksheets/sheet") and n.endswith(".xml")):
                sheet_defs.append((Path(nm).stem, nm))

        sheets: list[dict[str, Any]] = []
        for sname, spath in sheet_defs[:MAX_PREVIEW_SHEETS]:
            sroot = _safe_xml_root(zf.read(spath))
            grid: dict[int, dict[int, str]] = {}
            max_r = 0
            max_c = 0
            truncated = False
            for row_el in sroot.iter():
                if not (row_el.tag.endswith("}row") or row_el.tag == "row"):
                    continue
                r_num = int(row_el.attrib.get("r", len(grid) + 1))
                if r_num > MAX_PREVIEW_ROWS:
                    truncated = True
                    continue
                max_r = max(max_r, r_num)
                row_map = grid.setdefault(r_num, {})
                fallback_col = 0
                for c_el in row_el:
                    if not (c_el.tag.endswith("}c") or c_el.tag == "c"):
                        continue
                    ref = c_el.attrib.get("r", "")
                    m = _CELL_REF_RE.match(ref)
                    c_idx = _col_index(m.group(1)) if m else fallback_col
                    fallback_col = c_idx + 1
                    if c_idx >= MAX_PREVIEW_COLS:
                        continue
                    max_c = max(max_c, c_idx + 1)
                    ctype = c_el.attrib.get("t", "")
                    val = ""
                    if ctype == "inlineStr":
                        val = "".join(el.text or "" for el in c_el.iter() if el.tag.endswith("}t") or el.tag == "t")
                    else:
                        v_el = next((ch for ch in c_el if ch.tag.endswith("}v") or ch.tag == "v"), None)
                        raw_v = (v_el.text or "") if v_el is not None else ""
                        if ctype == "s":
                            try:
                                val = shared_strings[int(raw_v)]
                            except (ValueError, IndexError):
                                val = raw_v
                        elif ctype == "b":
                            val = "TRUE" if raw_v == "1" else "FALSE"
                        else:
                            val = raw_v
                    row_map[c_idx] = val
            rows_out: list[list[str]] = []
            for r_i in range(1, max_r + 1):
                rm = grid.get(r_i, {})
                rows_out.append([rm.get(c_i, "") for c_i in range(max_c)])
            sheets.append({
                "name": sname,
                "columns": [_col_letters(i) for i in range(max_c)],
                "rows": rows_out,
                "row_count": len(rows_out),
                "col_count": max_c,
                "truncated": truncated,
            })
        return {"kind": "spreadsheet", "format": "xlsx", "sheets": sheets}


def _preview_docx(raw: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        if "word/document.xml" not in zf.namelist():
            raise ValueError("not a valid DOCX file (missing word/document.xml)")
        root = _safe_xml_root(zf.read("word/document.xml"))
    body = next((el for el in root if el.tag.endswith("}body") or el.tag == "body"), root)
    blocks: list[dict[str, Any]] = []
    headings: list[dict[str, Any]] = []
    total_chars = 0
    for child in body:
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            style = ""
            for el in child.iter():
                if el.tag.endswith("}pStyle") or el.tag == "pStyle":
                    style = next((v for k, v in el.attrib.items() if k.endswith("}val") or k == "val"), "")
                    break
            text = "".join(el.text or "" for el in child.iter() if el.tag.endswith("}t") or el.tag == "t").strip()
            if not text:
                continue
            bid = f"b-{len(blocks) + 1}"
            m = re.match(r"^Heading(\d)$", style, re.IGNORECASE)
            if m:
                lvl = int(m.group(1))
                blocks.append({"id": bid, "type": "heading", "level": lvl, "text": text})
                headings.append({"id": bid, "level": lvl, "text": text})
            else:
                blocks.append({"id": bid, "type": "paragraph", "text": text})
            total_chars += len(text)
        elif tag == "tbl":
            trows: list[list[str]] = []
            for tr in child:
                if tr.tag.rsplit("}", 1)[-1] != "tr":
                    continue
                cells: list[str] = []
                for tc in tr:
                    if tc.tag.rsplit("}", 1)[-1] != "tc":
                        continue
                    ctext = "".join(el.text or "" for el in tc.iter() if el.tag.endswith("}t") or el.tag == "t").strip()
                    cells.append(ctext)
                if cells:
                    trows.append(cells)
            if trows:
                blocks.append({"id": f"b-{len(blocks) + 1}", "type": "table", "rows": trows[:200]})
        if total_chars >= MAX_PREVIEW_TEXT_CHARS:
            break
    return {"kind": "word", "blocks": blocks, "headings": headings}


def _preview_pptx(raw: bytes) -> dict[str, Any]:
    with zipfile.ZipFile(io.BytesIO(raw)) as zf:
        slide_paths = [
            n for n in zf.namelist()
            if re.match(r"^ppt/slides/slide(\d+)\.xml$", n)
        ]
        if not slide_paths:
            raise ValueError("not a valid PPTX deck (no slides found)")
        slide_paths.sort(key=lambda p: int(re.search(r"slide(\d+)\.xml$", p).group(1)))  # type: ignore[union-attr]
        slides: list[dict[str, Any]] = []
        for idx, spath in enumerate(slide_paths[:MAX_PREVIEW_SLIDES], 1):
            root = _safe_xml_root(zf.read(spath))
            title = ""
            blocks: list[str] = []
            for sp in root.iter():
                if sp.tag.rsplit("}", 1)[-1] != "sp":
                    continue
                is_title = False
                for ph in sp.iter():
                    if ph.tag.rsplit("}", 1)[-1] == "ph":
                        ptype = ph.attrib.get("type", "")
                        if ptype in ("title", "ctrTitle", "subTitle"):
                            is_title = True
                paras: list[str] = []
                for p in sp.iter():
                    if p.tag.rsplit("}", 1)[-1] == "p":
                        t = "".join(el.text or "" for el in p.iter() if el.tag.rsplit("}", 1)[-1] == "t").strip()
                        if t:
                            paras.append(t)
                if paras:
                    if is_title and not title:
                        title = paras[0]
                        blocks.extend(paras[1:])
                    else:
                        blocks.extend(paras)
            if not title and blocks:
                title = blocks[0]
            slides.append({"slide": idx, "title": title, "blocks": blocks})
        return {"kind": "presentation", "slide_count": len(slide_paths), "slides": slides}


# -- Safe PDF text/page extractor (pure Python, zero JS execution) -----------

def _unescape_pdf_literal(raw: bytes) -> str:
    out = bytearray()
    i = 0
    n = len(raw)
    while i < n:
        b = raw[i]
        if b == 92 and i + 1 < n:  # backslash
            nxt = raw[i + 1]
            esc = {ord("n"): 10, ord("r"): 13, ord("t"): 9, ord("b"): 8, ord("f"): 12, ord("("): 40, ord(")"): 41, ord("\\"): 92}
            if nxt in esc:
                out.append(esc[nxt])
                i += 2
            elif 48 <= nxt <= 55:  # octal
                oct_digits = bytes([nxt])
                j = i + 2
                while j < n and len(oct_digits) < 3 and 48 <= raw[j] <= 55:
                    oct_digits += bytes([raw[j]])
                    j += 1
                out.append(int(oct_digits, 8) & 0xFF)
                i = j
            elif nxt in (10, 13):
                i += 2
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(b)
            i += 1
    if out.startswith(b"\xfe\xff"):
        return out[2:].decode("utf-16-be", errors="replace")
    return out.decode("latin-1", errors="replace")


def _extract_pdf_stream_text(stream_bytes: bytes) -> str:
    # Pull text tokens inside BT ... ET blocks (Tj, TJ, ', ")
    chunks: list[str] = []
    for bt in re.finditer(rb"\bBT\b(.*?)\bET\b", stream_bytes, flags=re.DOTALL):
        block = bt.group(1)
        pos = 0
        blen = len(block)
        block_parts: list[str] = []
        while pos < blen:
            ch = block[pos:pos + 1]
            if ch == b"(":
                # Balanced PDF literal string
                depth = 1
                j = pos + 1
                while j < blen and depth > 0:
                    if block[j] == 92:
                        j += 2
                        continue
                    if block[j] == 40:
                        depth += 1
                    elif block[j] == 41:
                        depth -= 1
                    j += 1
                block_parts.append(_unescape_pdf_literal(block[pos + 1:j - 1]))
                pos = j
            elif ch == b"<" and block[pos:pos + 2] != b"<<":
                end = block.find(b">", pos + 1)
                if end == -1:
                    break
                hex_str = re.sub(rb"\s+", b"", block[pos + 1:end])
                if len(hex_str) % 2 == 1:
                    hex_str += b"0"
                try:
                    decoded = bytes.fromhex(hex_str.decode("ascii"))
                    if decoded.startswith(b"\xfe\xff"):
                        block_parts.append(decoded[2:].decode("utf-16-be", errors="replace"))
                    else:
                        block_parts.append(decoded.decode("latin-1", errors="replace"))
                except ValueError:
                    pass
                pos = end + 1
            elif block[pos:pos + 2] in (b"T*", b"Td", b"TD"):
                if block_parts and not block_parts[-1].endswith("\n"):
                    block_parts.append("\n")
                pos += 2
            else:
                pos += 1
        joined = "".join(block_parts).strip()
        if joined:
            chunks.append(joined)
    return "\n".join(chunks).strip()


def _pdf_filters(header: bytes) -> list[str]:
    """Extract ordered PDF stream filter names from an object's dictionary."""
    arr = re.search(rb"/Filter\s*\[(.*?)\]", header, flags=re.DOTALL)
    if arr:
        return [m.decode("ascii", errors="ignore") for m in re.findall(rb"/([A-Za-z0-9]+)", arr.group(1))]
    one = re.search(rb"/Filter\s*/([A-Za-z0-9]+)", header)
    if one:
        return [one.group(1).decode("ascii", errors="ignore")]
    return []


def _decode_pdf_ascii85(data: bytes) -> bytes:
    chunk = data.strip()
    if chunk.startswith(b"<~"):
        chunk = chunk[2:]
    end = chunk.find(b"~>")
    if end != -1:
        chunk = chunk[:end]
    cleaned = re.sub(rb"\s+", b"", chunk)
    if not cleaned:
        return b""
    return base64.a85decode(cleaned, adobe=False)


def _decode_pdf_asciihex(data: bytes) -> bytes:
    end = data.find(b">")
    if end != -1:
        data = data[:end]
    cleaned = re.sub(rb"\s+", b"", data)
    if not cleaned:
        return b""
    if len(cleaned) % 2 == 1:
        cleaned += b"0"
    return bytes.fromhex(cleaned.decode("ascii"))


def _decode_pdf_flate(data: bytes) -> bytes:
    for candidate, wbits in (
        (data, zlib.MAX_WBITS),
        (data.rstrip(b"\r\n"), zlib.MAX_WBITS),
        (data, -zlib.MAX_WBITS),
        (data.rstrip(b"\r\n"), -zlib.MAX_WBITS),
    ):
        try:
            return zlib.decompress(candidate, wbits)
        except zlib.error:
            continue
    return b""


def _decode_pdf_runlength(data: bytes) -> bytes:
    out = bytearray()
    i = 0
    n = len(data)
    while i < n:
        length = data[i]
        i += 1
        if length == 128:
            break
        if length < 128:
            count = length + 1
            out.extend(data[i:i + count])
            i += count
        else:
            count = 257 - length
            if i >= n:
                break
            out.extend(bytes([data[i]]) * count)
            i += 1
    return bytes(out)


def _apply_pdf_filters(data: bytes, filters: list[str]) -> bytes:
    """Apply PDF stream filters in exact declared order."""
    cur = data
    for name in filters:
        if name in ("ASCII85Decode", "A85"):
            try:
                cur = _decode_pdf_ascii85(cur)
            except ValueError:
                return b""
        elif name in ("ASCIIHexDecode", "AHx"):
            try:
                cur = _decode_pdf_asciihex(cur)
            except ValueError:
                return b""
        elif name in ("FlateDecode", "Fl"):
            cur = _decode_pdf_flate(cur)
            if not cur:
                return b""
        elif name in ("RunLengthDecode", "RL"):
            cur = _decode_pdf_runlength(cur)
        else:
            return b""
    return cur


def _preview_pdf(raw: bytes) -> dict[str, Any]:
    if not raw.startswith(b"%PDF-"):
        raise ValueError("not a valid PDF file (missing %PDF- header)")
    # Parse indirect objects: `<num> <gen> obj ... endobj`
    objects: dict[int, bytes] = {}
    for m in re.finditer(rb"(\d+)\s+\d+\s+obj\b(.*?)\bendobj\b", raw, flags=re.DOTALL):
        objects[int(m.group(1))] = m.group(2)

    def _resolve_length(header: bytes) -> int | None:
        m_ref = re.search(rb"/Length\s+(\d+)\s+\d+\s+R\b", header)
        if m_ref:
            ref_body = objects.get(int(m_ref.group(1)), b"").strip()
            if ref_body.isdigit():
                return int(ref_body)
            return None
        m_int = re.search(rb"/Length\s+(\d+)\b", header)
        return int(m_int.group(1)) if m_int else None

    def _stream_of(obj_num: int) -> bytes:
        body = objects.get(obj_num, b"")
        sm = re.search(rb"\bstream(?:\r\n|\n)", body)
        if not sm:
            return b""
        header = body[:sm.start()]
        start = sm.end()
        data: bytes | None = None
        declared_len = _resolve_length(header)
        if declared_len is not None and start + declared_len <= len(body):
            tail = body[start + declared_len:]
            if re.match(rb"(?:\r\n|\r|\n|\s)*endstream\b", tail):
                data = body[start:start + declared_len]
        if data is None:
            end_pos = body.find(b"endstream", start)
            if end_pos == -1:
                return b""
            data = body[start:end_pos]
            if data.endswith(b"\r\n"):
                data = data[:-2]
            elif data.endswith((b"\n", b"\r")):
                data = data[:-1]
        filters = _pdf_filters(header)
        return _apply_pdf_filters(data, filters) if filters else data

    # Find Page objects in document order (respecting /Pages /Kids when present).
    page_nums: list[int] = []
    pages_roots = [
        num for num, body in objects.items()
        if re.search(rb"/Type\s*/Pages\b", body) and b"/Parent" not in body
    ]

    def _walk_pages(obj_num: int, seen: set[int]) -> None:
        if obj_num in seen or len(page_nums) >= MAX_PREVIEW_PAGES:
            return
        seen.add(obj_num)
        body = objects.get(obj_num, b"")
        if re.search(rb"/Type\s*/Page\b(?!s)", body):
            page_nums.append(obj_num)
            return
        km = re.search(rb"/Kids\s*\[(.*?)\]", body, flags=re.DOTALL)
        if km:
            for ref in re.findall(rb"(\d+)\s+\d+\s+R", km.group(1)):
                _walk_pages(int(ref), seen)

    for root_num in pages_roots:
        _walk_pages(root_num, set())
    if not page_nums:
        page_nums = [
            num for num, body in sorted(objects.items())
            if re.search(rb"/Type\s*/Page\b(?!s)", body)
        ]

    pages: list[dict[str, Any]] = []
    for idx, pnum in enumerate(page_nums[:MAX_PREVIEW_PAGES], 1):
        pbody = objects.get(pnum, b"")
        content_refs: list[int] = []
        cm_arr = re.search(rb"/Contents\s*\[(.*?)\]", pbody, flags=re.DOTALL)
        if cm_arr:
            content_refs = [int(r) for r in re.findall(rb"(\d+)\s+\d+\s+R", cm_arr.group(1))]
        else:
            cm_one = re.search(rb"/Contents\s+(\d+)\s+\d+\s+R", pbody)
            if cm_one:
                content_refs = [int(cm_one.group(1))]
        texts = [_extract_pdf_stream_text(_stream_of(ref)) for ref in content_refs]
        page_text = "\n".join(t for t in texts if t).strip()
        pages.append({"page": idx, "text": page_text})

    if not pages:
        # Fallback: scan all streams if PDF uses compressed object streams
        all_texts = []
        for num in sorted(objects):
            st = _stream_of(num)
            if st and b"BT" in st:
                t = _extract_pdf_stream_text(st)
                if t:
                    all_texts.append(t)
        if all_texts:
            pages = [{"page": i, "text": t} for i, t in enumerate(all_texts[:MAX_PREVIEW_PAGES], 1)]
        else:
            pages = [{"page": 1, "text": ""}]

    return {"kind": "pdf", "page_count": len(pages), "pages": pages}


# -- Email (.eml and Outlook .msg) extractors with nested attachments --------

def _parse_eml(raw: bytes) -> tuple[dict[str, Any], dict[str, tuple[dict[str, Any], bytes]]]:
    msg = email.message_from_bytes(raw, policy=email.policy.default)
    headers = {
        "from": str(msg.get("from") or ""),
        "to": str(msg.get("to") or ""),
        "cc": str(msg.get("cc") or ""),
        "date": str(msg.get("date") or ""),
        "subject": str(msg.get("subject") or ""),
    }
    plain_parts: list[str] = []
    html_parts: list[str] = []
    attachments: list[dict[str, Any]] = []
    att_blobs: dict[str, tuple[dict[str, Any], bytes]] = {}

    for part in msg.walk():
        if part.is_multipart():
            continue
        disp = (part.get_content_disposition() or "").lower()
        fname = part.get_filename()
        ctype = (part.get_content_type() or "application/octet-stream").lower()
        payload = part.get_payload(decode=True)
        if payload is None:
            continue
        if disp == "attachment" or fname:
            att_id = f"att-{len(attachments)}"
            cname = clean_filename(fname, default=f"attachment-{len(attachments)}.bin")
            mtype = guess_media_type(cname, ctype)
            meta = {
                "id": att_id,
                "filename": cname,
                "media_type": mtype,
                "size": len(payload),
                "sha256": hashlib.sha256(payload).hexdigest(),
            }
            attachments.append(meta)
            att_blobs[att_id] = (meta, payload)
        elif ctype == "text/plain":
            charset = part.get_content_charset() or "utf-8"
            plain_parts.append(payload.decode(charset, errors="replace"))
        elif ctype == "text/html":
            charset = part.get_content_charset() or "utf-8"
            html_parts.append(payload.decode(charset, errors="replace"))

    body = "\n\n".join(p.strip() for p in plain_parts if p.strip())
    if not body and html_parts:
        body = _strip_html_to_text("\n".join(html_parts))
    if len(body) > MAX_PREVIEW_TEXT_CHARS:
        body = body[:MAX_PREVIEW_TEXT_CHARS]
    preview = {
        "kind": "email",
        "format": "eml",
        "headers": headers,
        "body": body,
        "attachments": attachments,
    }
    return preview, att_blobs


# Minimal pure-Python OLE2 / Compound File Binary (CFB) reader for Outlook .msg
_CFB_SIG = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"


def _read_cfb_streams(raw: bytes) -> dict[str, bytes]:
    """Read all directory streams from an OLE2 CFB container (e.g. Outlook .msg)."""
    if len(raw) < 512 or raw[:8] != _CFB_SIG:
        raise ValueError("not a valid OLE2/MSG file")
    sector_shift = struct.unpack_from("<H", raw, 30)[0]
    mini_sector_shift = struct.unpack_from("<H", raw, 32)[0]
    sector_size = 1 << sector_shift
    mini_sector_size = 1 << mini_sector_shift
    first_dir_sector = struct.unpack_from("<I", raw, 48)[0]
    mini_cutoff = struct.unpack_from("<I", raw, 56)[0]
    first_mini_fat = struct.unpack_from("<I", raw, 60)[0]
    num_mini_fat = struct.unpack_from("<I", raw, 64)[0]
    difat = list(struct.unpack_from("<109I", raw, 76))

    def sector_bytes(sec: int) -> bytes:
        off = 512 + sec * sector_size
        return raw[off:off + sector_size]

    # Build FAT
    fat: list[int] = []
    for fsec in difat:
        if fsec >= 0xFFFFFFFC:
            continue
        sb = sector_bytes(fsec)
        fat.extend(struct.unpack(f"<{len(sb) // 4}I", sb))

    def read_chain(start: int, size: int | None = None) -> bytes:
        out = bytearray()
        cur = start
        seen: set[int] = set()
        while cur < 0xFFFFFFFC and cur not in seen and len(out) < MAX_SOURCE_FILE_BYTES:
            seen.add(cur)
            out.extend(sector_bytes(cur))
            if cur >= len(fat):
                break
            cur = fat[cur]
        return bytes(out[:size] if size is not None else out)

    # Read directory entries (128 bytes each)
    dir_raw = read_chain(first_dir_sector)
    entries: list[dict[str, Any]] = []
    for off in range(0, len(dir_raw) - 127, 128):
        name_len = struct.unpack_from("<H", dir_raw, off + 64)[0]
        obj_type = dir_raw[off + 66]
        left = struct.unpack_from("<I", dir_raw, off + 68)[0]
        right = struct.unpack_from("<I", dir_raw, off + 72)[0]
        child = struct.unpack_from("<I", dir_raw, off + 76)[0]
        start_sec = struct.unpack_from("<I", dir_raw, off + 116)[0]
        stream_size = struct.unpack_from("<Q", dir_raw, off + 120)[0]
        if sector_size == 512:
            stream_size &= 0xFFFFFFFF
        name = dir_raw[off:off + max(0, name_len - 2)].decode("utf-16-le", errors="replace") if name_len >= 2 else ""
        entries.append({
            "name": name, "type": obj_type, "left": left, "right": right, "child": child,
            "start": start_sec, "size": stream_size,
        })

    if not entries:
        return {}

    # Mini-FAT and mini-stream (from Root Entry)
    mini_stream = read_chain(entries[0]["start"], entries[0]["size"]) if entries[0]["size"] else b""
    mini_fat: list[int] = []
    if num_mini_fat and first_mini_fat < 0xFFFFFFFC:
        mf_raw = read_chain(first_mini_fat)
        mini_fat = list(struct.unpack(f"<{len(mf_raw) // 4}I", mf_raw))

    def read_mini(start: int, size: int) -> bytes:
        out = bytearray()
        cur = start
        seen: set[int] = set()
        while cur < 0xFFFFFFFC and cur not in seen and len(out) < size:
            seen.add(cur)
            off = cur * mini_sector_size
            out.extend(mini_stream[off:off + mini_sector_size])
            if cur >= len(mini_fat):
                break
            cur = mini_fat[cur]
        return bytes(out[:size])

    streams: dict[str, bytes] = {}

    def walk(idx: int, prefix: str, seen: set[int]) -> None:
        if idx >= len(entries) or idx in seen:
            return
        seen.add(idx)
        e = entries[idx]
        walk(e["left"], prefix, seen)
        walk(e["right"], prefix, seen)
        full = f"{prefix}/{e['name']}" if prefix else e["name"]
        if e["type"] == 2:  # stream
            if e["size"] < mini_cutoff and mini_stream:
                streams[full] = read_mini(e["start"], e["size"])
            else:
                streams[full] = read_chain(e["start"], e["size"])
        elif e["type"] in (1, 5):  # storage / root
            sub = full if e["type"] == 1 else ""
            walk(e["child"], sub, seen)

    walk(entries[0]["child"], "", set())
    return streams


def _msg_prop_text(streams: dict[str, bytes], prefix: str, prop_hex: str) -> str:
    p = f"{prefix}/" if prefix else ""
    uni = streams.get(f"{p}__substg1.0_{prop_hex}001F")
    if uni is not None:
        return uni.decode("utf-16-le", errors="replace").rstrip("\x00")
    ansi = streams.get(f"{p}__substg1.0_{prop_hex}001E")
    if ansi is not None:
        return ansi.decode("cp1252", errors="replace").rstrip("\x00")
    return ""


def _parse_msg(raw: bytes) -> tuple[dict[str, Any], dict[str, tuple[dict[str, Any], bytes]]]:
    streams = _read_cfb_streams(raw)
    headers = {
        "from": _msg_prop_text(streams, "", "0C1A") or _msg_prop_text(streams, "", "0C1F"),
        "to": _msg_prop_text(streams, "", "0E04"),
        "cc": _msg_prop_text(streams, "", "0E03"),
        "date": "",
        "subject": _msg_prop_text(streams, "", "0037"),
    }
    body = _msg_prop_text(streams, "", "1000")
    if not body:
        html_raw = _msg_prop_text(streams, "", "1013")
        if not html_raw and "__substg1.0_10130102" in streams:
            html_raw = streams["__substg1.0_10130102"].decode("utf-8", errors="replace")
        if html_raw:
            body = _strip_html_to_text(html_raw)
    if len(body) > MAX_PREVIEW_TEXT_CHARS:
        body = body[:MAX_PREVIEW_TEXT_CHARS]

    # Collect nested __attach_version1.0_#XXXXXXXX storages
    att_prefixes = sorted({
        k.split("/", 1)[0]
        for k in streams
        if k.startswith("__attach_version1.0_#") and "/" in k
    })
    attachments: list[dict[str, Any]] = []
    att_blobs: dict[str, tuple[dict[str, Any], bytes]] = {}
    for ap in att_prefixes:
        payload = streams.get(f"{ap}/__substg1.0_37010102")
        if payload is None:
            continue
        fname = _msg_prop_text(streams, ap, "3707") or _msg_prop_text(streams, ap, "3704")
        ctype = _msg_prop_text(streams, ap, "370E")
        att_id = f"att-{len(attachments)}"
        cname = clean_filename(fname, default=f"attachment-{len(attachments)}.bin")
        mtype = guess_media_type(cname, ctype)
        meta = {
            "id": att_id,
            "filename": cname,
            "media_type": mtype,
            "size": len(payload),
            "sha256": hashlib.sha256(payload).hexdigest(),
        }
        attachments.append(meta)
        att_blobs[att_id] = (meta, payload)

    preview = {
        "kind": "email",
        "format": "msg",
        "headers": headers,
        "body": body,
        "attachments": attachments,
    }
    return preview, att_blobs


def _preview_image(raw: bytes, media_type: str) -> dict[str, Any]:
    width = None
    height = None
    try:
        from PIL import Image

        with Image.open(io.BytesIO(raw)) as im:
            width, height = im.size
    except (ImportError, OSError, ValueError):
        pass
    return {"kind": "image", "media_type": media_type, "width": width, "height": height}


def extract_preview(raw: bytes, filename: str, media_type: str) -> dict[str, Any]:
    """Generate a safe, structured preview payload from raw bytes without
    modifying the original file or executing active document content."""
    mtype = guess_media_type(filename, media_type)
    ext = Path(filename).suffix.lower()
    try:
        if mtype == "application/pdf" or ext == ".pdf":
            return _preview_pdf(raw)
        if mtype == "application/vnd.openxmlformats-officedocument.wordprocessingml.document" or ext == ".docx":
            return _preview_docx(raw)
        if mtype == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet" or ext == ".xlsx":
            return _preview_xlsx(raw)
        if mtype in ("text/csv", "text/tab-separated-values") or ext in (".csv", ".tsv"):
            return _preview_csv(raw, filename, mtype)
        if mtype == "application/vnd.openxmlformats-officedocument.presentationml.presentation" or ext == ".pptx":
            return _preview_pptx(raw)
        if mtype == "message/rfc822" or ext == ".eml":
            preview, _ = _parse_eml(raw)
            return preview
        if mtype == "application/vnd.ms-outlook" or ext == ".msg":
            preview, _ = _parse_msg(raw)
            return preview
        if mtype in _SAFE_RASTER_IMAGES:
            return _preview_image(raw, mtype)
        if mtype == "image/svg+xml" or ext == ".svg":
            # Never render active SVG directly; show source text safely instead.
            return _preview_text(raw, filename, "text/plain")
        if (
            mtype.startswith("text/")
            or mtype in ("application/json", "application/xml", "application/x-yaml")
            or ext in (".md", ".markdown", ".txt", ".json", ".log", ".yaml", ".yml", ".xml", ".sql", ".py", ".ini", ".toml")
        ):
            return _preview_text(raw, filename, mtype)
    except Exception:  # noqa: BLE001 — untrusted/corrupt files must degrade gracefully to fallback metadata
        return {"kind": "fallback", "reason": "preview unavailable"}
    return {"kind": "fallback", "reason": None}


def extract_attachment(raw: bytes, filename: str, media_type: str, att_id: str) -> tuple[dict[str, Any], bytes]:
    """Extract one nested attachment from an EML or MSG file by ``att_id``."""
    mtype = guess_media_type(filename, media_type)
    ext = Path(filename).suffix.lower()
    if mtype == "message/rfc822" or ext == ".eml":
        _, blobs = _parse_eml(raw)
    elif mtype == "application/vnd.ms-outlook" or ext == ".msg":
        _, blobs = _parse_msg(raw)
    else:
        raise SourceFileNotFoundError("this file format does not have nested attachments")
    found = blobs.get(att_id)
    if found is None:
        raise SourceFileNotFoundError(f"attachment {att_id!r} was not found")
    return found
