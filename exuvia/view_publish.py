"""Static / edge publisher for Exuvia views (#638, #639).

Compiles an unmodified Exuvia view into a portable static directory (`dist/`)
with:

* Pre-bundled ESM JavaScript built once against the lightweight standalone
  ``exuvia`` edge SDK shim (``exuvia/edge_view/sdk.ts``) — no 1.5 MB iframe
  runtime, no browser-side Sucrase compiler, and unused builtins like
  ``vega-embed`` and ``apache-arrow`` tree-shaken away.
* Content-addressed data artifacts under ``data/<hash>.<ext>`` plus a
  ``manifest.json`` covering read nodes, JSON outputs, docs, pre-materialized
  static ``useQuery(...)`` SQL literals, and exported ``useParams`` combinations.
* Minimal cold-load bytes and request waterfall: inline CSS, SVG favicon,
  inlined manifest and tiny artifacts, ``<link rel="preload">`` hints for
  external data files, and compact columnar JSON when ``apache-arrow`` is not
  needed.
* The ``og:`` and ``twitter:`` tags a link's card is made from (#662): the
  view's title and description, and the picture ``card`` in ``view.json`` names
  when ``public_url`` says where the bundle will be served.
* Data-only refreshes (``data_only=True``) that only write updated
  content-addressed data files, ``manifest.json``, the inlined manifest and the
  title and card in ``index.html`` without rebuilding JS.
* Dynamic ``useQuery(sql)`` detection (#639) supporting client-side DuckDB-WASM
  over content-addressed Parquet files and/or an edge-cached origin fallback
  via ``GET /api/views/{name}/query?v=<outputs_fingerprint>&sql=...``.
* Optional zero-dependency Node.js 22 static server target (``server=True``)
  with pre-compressed Brotli/Gzip and ``immutable`` headers for Cloud Run
  ``--no-build --base-image=nodejs22``.
"""

from __future__ import annotations

import base64
import dataclasses
import datetime
import decimal
import gzip
import hashlib
import html
import json
import math
import os
import re
import shutil
import struct
import subprocess
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote, urlsplit

from . import outputs
from .geojson import is_geometry_type, wkb_to_geojson
from .npm import RUNTIME as RUNTIME_BUILTINS, bare_imports, package_of
from .outputs import output_parts
from .project import VIEW_ASSETS, VIEW_MANIFEST, Project, View, doc_name, doc_path, is_asset
from .workspace import Workspace, params_key

EDGE_DIR = Path(__file__).parent / "edge_view"
DEFAULT_INLINE_LIMIT = 16 * 1024  # 16 KiB
MANIFEST_START = "<!--EXUVIA_MANIFEST_START-->"
MANIFEST_END = "<!--EXUVIA_MANIFEST_END-->"
PRELOAD_START = "<!--EXUVIA_PRELOAD_START-->"
PRELOAD_END = "<!--EXUVIA_PRELOAD_END-->"
ABOUT_START = "<!--EXUVIA_ABOUT_START-->"
ABOUT_END = "<!--EXUVIA_ABOUT_END-->"

# Matches ui/src/views/host.ts BASE_CSS plus tiny corner chrome styles.
EDGE_BASE_CSS = (
    ":root{--bg:#f6f5f1;--panel:#fff;--panel-2:#f0eee8;--line:#e2dfd6;--text:#1b1c1f;--muted:#6c6a63;--faint:#9a978d;"
    "--accent:#3b6fd8;--fresh:#2f8f5b;--stale:#c98a12;--failed:#c4413a;--running:#3b6fd8;"
    '--mono:"JetBrains Mono","Cascadia Code",ui-monospace,SFMono-Regular,Consolas,monospace;'
    '--sans:"Inter",ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif;color-scheme:light}'
    ":root[data-theme=dark]{--bg:#111214;--panel:#17181b;--panel-2:#1d1f23;--line:#2a2c31;--text:#e9e7e1;--muted:#9b998f;"
    "--faint:#6d6b64;--accent:#6f9bff;--fresh:#4cc38a;--stale:#f2b84b;--failed:#ef6b62;--running:#6f9bff;color-scheme:dark}"
    "*{box-sizing:border-box}html,body{margin:0}"
    "body{background:var(--bg);color:var(--text);font:13px/1.45 var(--sans);-webkit-font-smoothing:antialiased}"
    "body .vega-embed{display:block}"
    "a{color:var(--accent)}:where(a.exv-link,span.exv-link){text-underline-offset:2px}"
    ".exv-error{margin:16px;padding:10px 12px;border:1px solid var(--failed);border-radius:6px;color:var(--text)}"
    ".exv-error pre{margin:6px 0 0;font:12px/1.45 var(--mono);white-space:pre-wrap}"
    ".exv-edge-chrome{position:fixed;right:14px;bottom:14px;z-index:9999;display:flex;flex-direction:column;align-items:flex-end;gap:8px}"
    ".exv-edge-bar{display:flex;gap:6px;opacity:.75;transition:opacity 150ms}"
    ".exv-edge-chrome:hover .exv-edge-bar,.exv-edge-chrome:focus-within .exv-edge-bar{opacity:1}"
    ".exv-edge-btn{appearance:none;border:1px solid var(--line);background:var(--panel);color:var(--text);"
    "border-radius:999px;padding:6px 10px;font:500 12px/1 var(--sans);cursor:pointer;box-shadow:0 2px 8px rgba(0,0,0,.18)}"
    ".exv-edge-btn:hover{border-color:var(--accent)}"
    ".exv-edge-panel{background:var(--panel);border:1px solid var(--line);border-radius:10px;padding:10px 12px;"
    "min-width:220px;box-shadow:0 6px 24px rgba(0,0,0,.25);display:flex;flex-direction:column;gap:8px}"
    ".exv-edge-panel-head{display:flex;justify-content:space-between;align-items:center;font-weight:600;font-size:12px}"
    ".exv-edge-close{appearance:none;border:none;background:transparent;color:var(--muted);cursor:pointer;font-size:15px;line-height:1}"
    ".exv-edge-field{display:flex;flex-direction:column;gap:4px;font-size:11px;color:var(--muted)}"
    ".exv-edge-field select{background:var(--panel-2);color:var(--text);border:1px solid var(--line);border-radius:6px;padding:5px 7px;font:12px var(--sans)}"
)

# Inline minimal SVG favicon (no extra HTTP request or /favicon.ico 404).
EDGE_FAVICON_DATA_URI = (
    "data:image/svg+xml,"
    "%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E"
    "%3Crect width='32' height='32' rx='8' fill='%2317181b'/%3E"
    "%3Ccircle cx='10' cy='11' r='3' fill='%236f9bff'/%3E"
    "%3Ccircle cx='22' cy='11' r='3' fill='%234cc38a'/%3E"
    "%3Ccircle cx='16' cy='22' r='3' fill='%23f2b84b'/%3E"
    "%3Cpath d='M12 13l3 7M20 13l-3 7' stroke='%23e9e7e1' stroke-width='1.8' stroke-linecap='round'/%3E"
    "%3C/svg%3E"
)

# Tiny pre-paint theme script (sets dark/light before CSS renders).
THEME_BOOT_SCRIPT = (
    "(function(){try{var p=new URLSearchParams(location.search).get('theme');"
    "var s=p||localStorage.getItem('exuvia-theme');"
    "var d=s?s==='dark':matchMedia('(prefers-color-scheme:dark)').matches;"
    "var r=document.documentElement;r.dataset.theme=d?'dark':'light';r.style.colorScheme=d?'dark':'light';"
    "}catch(e){}})();"
)

# Retry loading the app bundle when it transiently 404s right after a deploy (#731).
SCRIPT_RETRY_ONERROR = (
    "var u=this.getAttribute('src'),w=[500,1500,3000,5000],i=0;"
    "(function r(){if(i>=w.length)return;setTimeout(function(){"
    "var n=document.createElement('script');n.type='module';n.src=u+'?r='+(++i);"
    "n.onerror=r;document.body.appendChild(n)},w[i])})()"
)

SAFE_JS_INT_MAX = (1 << 53) - 1
SAFE_JS_INT_MIN = -SAFE_JS_INT_MAX


class PublishViewError(RuntimeError):
    """Raised when a view cannot be published."""


@dataclasses.dataclass
class DynamicQuerySite:
    file: str
    line: int
    call: str
    snippet: str


@dataclasses.dataclass
class ViewAnalysis:
    static_queries: list[str]
    dynamic_queries: list[DynamicQuerySite]
    uses_arrow: bool
    uses_vega: bool
    bare_imports: set[str]
    external_packages: set[str]
    used_tables: set[str] = dataclasses.field(default_factory=set)
    used_json: set[str] = dataclasses.field(default_factory=set)
    dynamic_data_calls: bool = False


# -- JS/TS lexical scanner for static & dynamic useQuery/query calls ----------


def _normalize_sql(sql: str) -> str:
    return re.sub(r"\s+", " ", sql).strip()


def _decode_js_string(raw: str) -> str:
    """Decode a JS single-quoted, double-quoted, or plain template string body."""
    out: list[str] = []
    i = 0
    n = len(raw)
    escapes = {"n": "\n", "r": "\r", "t": "\t", "b": "\b", "f": "\f", "v": "\v", "\\": "\\", "'": "'", '"': '"', "`": "`"}
    while i < n:
        ch = raw[i]
        if ch == "\\" and i + 1 < n:
            nxt = raw[i + 1]
            if nxt in escapes:
                out.append(escapes[nxt])
                i += 2
            elif nxt == "\n":
                i += 2
            elif nxt == "\r":
                i += 3 if i + 2 < n and raw[i + 2] == "\n" else 2
            elif nxt == "x" and i + 3 < n:
                try:
                    out.append(chr(int(raw[i + 2 : i + 4], 16)))
                    i += 4
                except ValueError:
                    out.append(nxt)
                    i += 2
            elif nxt == "u":
                if i + 2 < n and raw[i + 2] == "{":
                    end = raw.find("}", i + 3)
                    if end > 0:
                        try:
                            out.append(chr(int(raw[i + 3 : end], 16)))
                            i = end + 1
                            continue
                        except ValueError:
                            pass
                elif i + 5 < n:
                    try:
                        out.append(chr(int(raw[i + 2 : i + 6], 16)))
                        i += 6
                        continue
                    except ValueError:
                        pass
                out.append(nxt)
                i += 2
            else:
                out.append(nxt)
                i += 2
        else:
            out.append(ch)
            i += 1
    return "".join(out)


def _tokenize_js(source: str) -> list[tuple[str, str, int]]:
    """Lightweight JS/TS tokenizer yielding ``(kind, value, line)`` tokens.

    Kinds: ``ident``, ``string``, ``template``, ``template_dynamic``, ``punct``.
    Comments are discarded while preserving accurate 1-based line numbers.
    """
    tokens: list[tuple[str, str, int]] = []
    i = 0
    n = len(source)
    line = 1
    while i < n:
        ch = source[i]
        if ch in " \t\r":
            i += 1
            continue
        if ch == "\n":
            line += 1
            i += 1
            continue
        # Line comment
        if ch == "/" and i + 1 < n and source[i + 1] == "/":
            end = source.find("\n", i + 2)
            if end < 0:
                break
            i = end
            continue
        # Block comment
        if ch == "/" and i + 1 < n and source[i + 1] == "*":
            end = source.find("*/", i + 2)
            if end < 0:
                break
            line += source.count("\n", i, end + 2)
            i = end + 2
            continue
        # Single or double quoted string
        if ch in ("'", '"'):
            quote = ch
            start_line = line
            j = i + 1
            while j < n:
                c = source[j]
                if c == "\\":
                    if j + 1 < n and source[j + 1] == "\n":
                        line += 1
                    j += 2
                    continue
                if c == quote:
                    break
                if c == "\n":
                    line += 1
                j += 1
            body = source[i + 1 : j]
            tokens.append(("string", _decode_js_string(body), start_line))
            i = j + 1
            continue
        # Template literal
        if ch == "`":
            start_line = line
            j = i + 1
            has_expr = False
            depth = 0
            while j < n:
                c = source[j]
                if c == "\\":
                    if j + 1 < n and source[j + 1] == "\n":
                        line += 1
                    j += 2
                    continue
                if depth == 0:
                    if c == "`":
                        break
                    if c == "$" and j + 1 < n and source[j + 1] == "{":
                        has_expr = True
                        depth = 1
                        j += 2
                        continue
                else:
                    if c == "{":
                        depth += 1
                    elif c == "}":
                        depth -= 1
                    elif c in ("'", '"'):
                        # Skip string inside ${...}
                        q = c
                        j += 1
                        while j < n:
                            sc = source[j]
                            if sc == "\\":
                                j += 2
                                continue
                            if sc == "\n":
                                line += 1
                            if sc == q:
                                break
                            j += 1
                if c == "\n":
                    line += 1
                j += 1
            body = source[i + 1 : j]
            if has_expr:
                tokens.append(("template_dynamic", body, start_line))
            else:
                tokens.append(("template", _decode_js_string(body), start_line))
            i = j + 1
            continue
        # Identifier
        if ch.isalpha() or ch in ("_", "$"):
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] in ("_", "$")):
                j += 1
            tokens.append(("ident", source[i:j], line))
            i = j
            continue
        # Number (skip cleanly so digits don't confuse punctuation)
        if ch.isdigit():
            j = i + 1
            while j < n and (source[j].isalnum() or source[j] in (".", "_")):
                j += 1
            tokens.append(("number", source[i:j], line))
            i = j
            continue
        tokens.append(("punct", ch, line))
        i += 1
    return tokens


def _eval_static_expr(tokens: list[tuple[str, str, int]], consts: dict[str, str]) -> str | None:
    """Evaluate a simple static string expression (literal, const ident, or ``+`` concatenation)."""
    if not tokens:
        return None
    # Strip outer parens
    while (
        len(tokens) >= 2
        and tokens[0][0] == "punct"
        and tokens[0][1] == "("
        and tokens[-1][0] == "punct"
        and tokens[-1][1] == ")"
    ):
        # Verify matching paren closes at the end
        depth = 0
        matched_end = True
        for k, (kind, val, _) in enumerate(tokens):
            if kind == "punct" and val == "(":
                depth += 1
            elif kind == "punct" and val == ")":
                depth -= 1
                if depth == 0 and k != len(tokens) - 1:
                    matched_end = False
                    break
        if matched_end:
            tokens = tokens[1:-1]
        else:
            break
    if not tokens:
        return None
    parts: list[str] = []
    expect_term = True
    for kind, val, _ in tokens:
        if expect_term:
            if kind in ("string", "template"):
                parts.append(val)
            elif kind == "ident" and val in consts:
                parts.append(consts[val])
            else:
                return None
            expect_term = False
        else:
            if kind == "punct" and val == "+":
                expect_term = True
            else:
                return None
    return "".join(parts) if not expect_term else None


def _snippet_of(tokens: list[tuple[str, str, int]]) -> str:
    pieces = []
    for kind, val, _ in tokens[:16]:
        if kind == "template_dynamic":
            pieces.append(f"`{val[:60]}`")
        elif kind in ("string", "template"):
            pieces.append(repr(val[:60]))
        else:
            pieces.append(val)
    text = " ".join(pieces)
    return text[:120] + ("…" if len(text) > 120 else "")


def analyze_view_sources(sources: dict[str, str]) -> ViewAnalysis:
    """Analyze a view's source files for static/dynamic ``useQuery`` / ``query``
    calls and bare package imports."""
    static_queries: list[str] = []
    seen_static: set[str] = set()
    dynamic_queries: list[DynamicQuerySite] = []
    used_tables: set[str] = set()
    used_json: set[str] = set()
    dynamic_data_calls = False

    imports = bare_imports(sources)
    pkgs = {package_of(spec) for spec in imports}
    uses_arrow = "apache-arrow" in pkgs
    uses_vega = bool({"vega-embed", "vega", "vega-lite"} & pkgs)
    external_packages = {p for p in pkgs if p not in RUNTIME_BUILTINS}

    for rel, text in sorted(sources.items()):
        if not rel.endswith((".tsx", ".ts", ".jsx", ".js")):
            continue
        tokens = _tokenize_js(text)
        n = len(tokens)

        # Pass 1: collect local `const NAME = <static string>` declarations.
        consts: dict[str, str] = {}
        for i in range(n - 3):
            if tokens[i][0] == "ident" and tokens[i][1] == "const" and tokens[i + 1][0] == "ident":
                name = tokens[i + 1][1]
                # Allow optional type annotation `: string` before `=`
                eq = i + 2
                if eq < n and tokens[eq] == ("punct", ":", tokens[eq][2]):
                    while eq < n and not (tokens[eq][0] == "punct" and tokens[eq][1] in ("=", ";", "\n")):
                        eq += 1
                if eq < n and tokens[eq][0] == "punct" and tokens[eq][1] == "=":
                    # Collect rhs until `;` or start of next statement
                    rhs: list[tuple[str, str, int]] = []
                    j = eq + 1
                    while j < n:
                        tk = tokens[j]
                        if tk[0] == "punct" and tk[1] in (";", ",", "}", ")"):
                            break
                        if tk[0] == "ident" and tk[1] in ("const", "let", "var", "function", "export", "import", "return"):
                            break
                        rhs.append(tk)
                        j += 1
                    val = _eval_static_expr(rhs, consts)
                    if val is not None:
                        consts[name] = val

        # Pass 2: find `useQuery`, `query`, `useTable`, `table`, `useJson`, `json`, `download` calls.
        query_names = {"useQuery", "query"}
        table_names = {"useTable", "table"}
        json_names = {"useJson", "json"}
        download_names = {"download"}
        namespace_names: set[str] = set()
        for m in re.finditer(r"""import\s*\{([^}]+)\}\s*from\s*["']exuvia["']""", text):
            for spec in m.group(1).split(","):
                parts = [p.strip() for p in re.split(r"\bas\b", spec) if p.strip()]
                if len(parts) == 2:
                    if parts[0] in ("useQuery", "query"):
                        query_names.add(parts[1])
                    elif parts[0] in ("useTable", "table"):
                        table_names.add(parts[1])
                    elif parts[0] in ("useJson", "json"):
                        json_names.add(parts[1])
                    elif parts[0] == "download":
                        download_names.add(parts[1])
        for m in re.finditer(r"""import\s*\*\s*as\s+([A-Za-z_$][\w$]*)\s+from\s*["']exuvia["']""", text):
            namespace_names.add(m.group(1))

        all_tracked = query_names | table_names | json_names | download_names
        for i in range(n - 1):
            kind, val, line = tokens[i]
            if kind != "ident" or val not in all_tracked:
                continue
            # Check previous token: skip function declarations (`function query(`),
            # method definitions, or unrelated property accesses (`db.query(`).
            if i > 0:
                pk, pv, _ = tokens[i - 1]
                if pk == "ident" and pv in ("function", "async"):
                    continue
                if pk == "punct" and pv == ".":
                    if not (i >= 2 and tokens[i - 2][0] == "ident" and tokens[i - 2][1] in namespace_names):
                        continue
            # Allow optional TS generic type args: `useQuery<Row>(...)`
            open_idx = i + 1
            if open_idx < n and tokens[open_idx][0] == "punct" and tokens[open_idx][1] == "<":
                depth = 1
                open_idx += 1
                while open_idx < n and depth > 0:
                    if tokens[open_idx][0] == "punct" and tokens[open_idx][1] == "<":
                        depth += 1
                    elif tokens[open_idx][0] == "punct" and tokens[open_idx][1] == ">":
                        depth -= 1
                    open_idx += 1
            if open_idx >= n or tokens[open_idx][0] != "punct" or tokens[open_idx][1] != "(":
                continue

            # Extract first argument tokens up to top-level `,` or matching `)`.
            arg_tokens: list[tuple[str, str, int]] = []
            depth = 1
            j = open_idx + 1
            while j < n and depth > 0:
                tk = tokens[j]
                if tk[0] == "punct" and tk[1] in ("(", "[", "{"):
                    depth += 1
                    arg_tokens.append(tk)
                elif tk[0] == "punct" and tk[1] in (")", "]", "}"):
                    depth -= 1
                    if depth > 0:
                        arg_tokens.append(tk)
                elif depth == 1 and tk[0] == "punct" and tk[1] == ",":
                    break
                else:
                    arg_tokens.append(tk)
                j += 1

            if not arg_tokens:
                continue
            static_arg = _eval_static_expr(arg_tokens, consts)
            if val in query_names:
                if static_arg is not None:
                    if static_arg not in seen_static:
                        seen_static.add(static_arg)
                        static_queries.append(static_arg)
                else:
                    dynamic_queries.append(
                        DynamicQuerySite(file=rel, line=line, call=val, snippet=_snippet_of(arg_tokens))
                    )
            elif val in table_names:
                if static_arg is not None:
                    used_tables.add(static_arg)
                else:
                    dynamic_data_calls = True
            elif val in json_names:
                if static_arg is not None:
                    used_json.add(static_arg)
                else:
                    dynamic_data_calls = True
            elif val in download_names:
                if static_arg is not None:
                    used_tables.add(static_arg)
                    used_json.add(static_arg)
                elif not (arg_tokens[0][0] == "punct" and arg_tokens[0][1] == "{"):
                    dynamic_data_calls = True

    return ViewAnalysis(
        static_queries=static_queries,
        dynamic_queries=dynamic_queries,
        uses_arrow=uses_arrow,
        uses_vega=uses_vega,
        bare_imports=imports,
        external_packages=external_packages,
        used_tables=used_tables,
        used_json=used_json,
        dynamic_data_calls=dynamic_data_calls,
    )


# -- Serialization helpers (compact columnar JSON, Arrow, Parquet) ------------


def _json_scalar(value: Any, *, duck_type: str = "", arrow_type: Any = None) -> Any:
    """Convert a PyArrow scalar Python value into JSON matching ``views/sdk.ts``."""
    if value is None:
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        if SAFE_JS_INT_MIN <= value <= SAFE_JS_INT_MAX:
            return value
        return str(value)
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return value
    if isinstance(value, decimal.Decimal):
        if not value.is_finite():
            return None
        text = format(value, "f")
        num = float(text)
        # Preserve exact representation matching ui/src/numbers.ts
        scale = -value.as_tuple().exponent if isinstance(value.as_tuple().exponent, int) else 0
        if scale <= 0:
            iv = int(value)
            return iv if SAFE_JS_INT_MIN <= iv <= SAFE_JS_INT_MAX else str(iv)
        return num if f"{num:.{scale}f}" == text else text
    if isinstance(value, datetime.datetime):
        if value.tzinfo is not None:
            utc = value.astimezone(datetime.timezone.utc)
            return utc.strftime("%Y-%m-%dT%H:%M:%S.") + f"{utc.microsecond // 1000:03d}Z"
        return value.strftime("%Y-%m-%dT%H:%M:%S.") + f"{value.microsecond // 1000:03d}"
    if isinstance(value, datetime.date):
        return value.isoformat()
    if isinstance(value, (bytes, bytearray, memoryview)):
        raw = bytes(value)
        if is_geometry_type(duck_type):
            try:
                return wkb_to_geojson(raw)
            except Exception:  # noqa: BLE001 - fall back to base64 if bytes are not WKB
                pass
        return base64.b64encode(raw).decode("ascii")
    if isinstance(value, list):
        return [_json_scalar(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _json_scalar(v) for k, v in value.items()}
    return value


def arrow_stream_to_columnar(arrow_bytes: bytes) -> dict[str, Any]:
    """Decode an Arrow IPC stream into compact columnar JSON matching ``EdgeTable``."""
    import pyarrow.ipc as pa_ipc

    reader = pa_ipc.open_stream(arrow_bytes)
    table = reader.read_all()
    meta_types: dict[str, str] = {}
    raw_meta = (table.schema.metadata or {}).get(b"exuvia")
    if raw_meta:
        try:
            parsed = json.loads(raw_meta.decode("utf-8"))
            for col in parsed.get("columns") or []:
                if isinstance(col, dict) and col.get("name") and col.get("type"):
                    meta_types[str(col["name"])] = str(col["type"])
        except (ValueError, UnicodeDecodeError):
            pass

    fields: list[list[str]] = []
    columns: list[list[Any]] = []
    for i, field in enumerate(table.schema):
        dtype = meta_types.get(field.name) or str(field.type)
        fields.append([field.name, dtype])
        col_py = table.column(i).to_pylist()
        columns.append([_json_scalar(v, duck_type=dtype, arrow_type=field.type) for v in col_py])

    return {"format": "columnar", "f": fields, "c": columns, "n": table.num_rows}


def _compact_json_bytes(obj: Any) -> bytes:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode("utf-8")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _write_content_addressed(data_dir: Path, payload: bytes, ext: str) -> tuple[str, Path, bool]:
    """Write ``payload`` to ``data/<sha256[:16]><ext>`` if absent. Returns ``(rel_path, full_path, created)``."""
    digest = hashlib.sha256(payload).hexdigest()[:16]
    name = f"{digest}{ext}"
    target = data_dir / name
    rel = f"data/{name}"
    if target.is_file() and target.stat().st_size == len(payload):
        return rel, target, False
    _atomic_write_bytes(target, payload)
    return rel, target, True


def _export_parquet_artifact(
    ws: Workspace,
    run: dict[str, Any],
    part: str | None,
    data_dir: Path,
) -> tuple[str, int]:
    """Write a single content-addressed Parquet file for DuckDB-WASM Range reads."""
    if part is not None:
        found = ws.part_source(run, part, allow_direct_s3=False)
        if not found or not found[0] or not Path(found[0]).is_file():
            raise PublishViewError(f"Parquet part {part!r} is not materialized on disk.")
        raw = Path(found[0]).read_bytes()
        rel, _, _ = _write_content_addressed(data_dir, raw, ".parquet")
        return rel, len(raw)

    files = ws.table_files(run)
    if not files:
        raise PublishViewError(f"Node {run.get('node')} has no Parquet files.")
    if len(files) == 1 and Path(files[0]).is_file():
        raw = Path(files[0]).read_bytes()
        rel, _, _ = _write_content_addressed(data_dir, raw, ".parquet")
        return rel, len(raw)

    # Partitioned output: coalesce chunks into a single portable Parquet file.
    import duckdb

    with tempfile.NamedTemporaryFile(suffix=".parquet", delete=False) as tf:
        tmp_pq = Path(tf.name)
    try:
        con = duckdb.connect()
        try:
            lits = ", ".join("'" + f.replace("'", "''") + "'" for f in files)
            dst = str(tmp_pq).replace("'", "''")
            con.execute(
                f"COPY (SELECT * FROM read_parquet([{lits}], union_by_name=true)) "
                f"TO '{dst}' (FORMAT PARQUET, COMPRESSION ZSTD)"
            )
        finally:
            con.close()
        raw = tmp_pq.read_bytes()
    finally:
        tmp_pq.unlink(missing_ok=True)
    rel, _, _ = _write_content_addressed(data_dir, raw, ".parquet")
    return rel, len(raw)


def _no_rows() -> bytes:
    import pyarrow as pa

    sink = pa.BufferOutputStream()
    pa.ipc.new_stream(sink, pa.schema([])).close()
    return sink.getvalue().to_pybytes()


def _store_table_artifact(
    arrow_bytes: bytes,
    table_format: str,
    inline_limit: int,
    data_dir: Path,
    written_files: list[Path],
) -> dict[str, Any]:
    if table_format == "arrow":
        import pyarrow.ipc as pa_ipc

        num_rows = pa_ipc.open_stream(arrow_bytes).read_all().num_rows
        if inline_limit > 0 and len(arrow_bytes) <= inline_limit:
            return {
                "format": "arrow",
                "inlineBase64": base64.b64encode(arrow_bytes).decode("ascii"),
                "rows": num_rows,
                "bytes": len(arrow_bytes),
            }
        rel, full, _ = _write_content_addressed(data_dir, arrow_bytes, ".arrow")
        written_files.append(full)
        return {"format": "arrow", "path": rel, "rows": num_rows, "bytes": len(arrow_bytes)}

    col_obj = arrow_stream_to_columnar(arrow_bytes)
    col_bytes = _compact_json_bytes(col_obj)
    if inline_limit > 0 and len(col_bytes) <= inline_limit:
        return {"format": "columnar", "inline": col_obj, "rows": col_obj["n"], "bytes": len(col_bytes)}
    rel, full, _ = _write_content_addressed(data_dir, col_bytes, ".col.json")
    written_files.append(full)
    return {"format": "columnar", "path": rel, "rows": col_obj["n"], "bytes": len(col_bytes)}


def _store_json_artifact(
    value: Any,
    inline_limit: int,
    data_dir: Path,
    written_files: list[Path],
) -> dict[str, Any]:
    raw = _compact_json_bytes(value)
    if inline_limit > 0 and len(raw) <= inline_limit:
        return {"format": "json", "inline": value, "bytes": len(raw)}
    rel, full, _ = _write_content_addressed(data_dir, raw, ".json")
    written_files.append(full)
    return {"format": "json", "path": rel, "bytes": len(raw)}


# -- Node.js / esbuild resolution & bundling ----------------------------------


def _find_node() -> str:
    node = shutil.which("node")
    if not node:
        raise PublishViewError(
            "Node.js (`node`) is required to bundle a view with `exuvia publish-view`. "
            "Install Node.js 20+ or use `--data-only` to refresh data artifacts without rebuilding JS."
        )
    return node


def _lock_file(lock_path: Path):
    """Cross-process exclusive file lock context manager (POSIX flock / Windows msvcrt)."""
    import contextlib

    @contextlib.contextmanager
    def _mgr():
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with open(lock_path, "a+b") as fh:
            if os.name == "nt":
                import errno
                import msvcrt
                import time

                # msvcrt.LK_LOCK gives up after ~10s with EDEADLK under multi-process
                # contention (#946). Poll LK_NBLCK at byte 0 like POSIX blocking flock.
                while True:
                    fh.seek(0)
                    try:
                        msvcrt.locking(fh.fileno(), msvcrt.LK_NBLCK, 1)
                        break
                    except OSError as exc:
                        if exc.errno not in (errno.EACCES, errno.EDEADLK):
                            raise
                        time.sleep(0.05)
                try:
                    yield
                finally:
                    fh.seek(0)
                    msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl

                fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
                try:
                    yield
                finally:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)

    return _mgr()


def _find_node_modules_dirs(need_arrow: bool, need_vega: bool) -> list[Path]:
    """Locate a ``node_modules`` folder containing ``esbuild``, ``react``, and ``react-dom``."""
    required = ["esbuild", "react", "react-dom"]
    if need_arrow:
        required.append("apache-arrow")
    if need_vega:
        required.append("vega-embed")

    # 1. Explicit override or repo dev checkout (never mutated by publish_view).
    static_candidates: list[Path] = []
    env_dir = os.environ.get("EXUVIA_EDGE_NODE_MODULES")
    if env_dir:
        static_candidates.append(Path(env_dir).expanduser().resolve())
    repo_ui = Path(__file__).resolve().parent.parent / "ui" / "node_modules"
    static_candidates.append(repo_ui)
    for nm in static_candidates:
        if nm.is_dir() and all((nm / pkg).exists() for pkg in required):
            return [nm]

    # 2. Profile-isolated user cache dir (each feature profile is installed once under an
    # exclusive file lock and never mutated afterwards, so parallel workers never collide).
    profile = "-".join(["base", *(["arrow"] if need_arrow else []), *(["vega"] if need_vega else [])])
    cache_root = Path(os.environ.get("XDG_CACHE_HOME") or (Path.home() / ".cache")) / "exuvia" / "publish-view" / profile
    cache_nm = cache_root / "node_modules"
    sentinel = cache_root / ".installed.json"
    if sentinel.is_file() and cache_nm.is_dir() and all((cache_nm / pkg).exists() for pkg in required):
        return [cache_nm]

    with _lock_file(cache_root / ".install.lock"):
        if sentinel.is_file() and cache_nm.is_dir() and all((cache_nm / pkg).exists() for pkg in required):
            return [cache_nm]
        npm = shutil.which("bun") or shutil.which("npm")
        if not npm:
            raise PublishViewError(
                f"Could not find node_modules with {', '.join(required)} "
                f"(checked {', '.join(str(c) for c in (*static_candidates, cache_nm))}) "
                "and neither `bun` nor `npm` is installed to bootstrap them."
            )
        cache_root.mkdir(parents=True, exist_ok=True)
        pkg_json = cache_root / "package.json"
        if not pkg_json.is_file():
            pkg_json.write_text('{"name":"exuvia-edge-builder","private":true}\n', encoding="utf-8")
        pkgs = ["esbuild@^0.25", "react@^19", "react-dom@^19"]
        if need_arrow:
            pkgs.append("apache-arrow@^21")
        if need_vega:
            pkgs.extend(["vega@^6", "vega-lite@^6", "vega-embed@^7"])
        cmd = [npm, "add", *pkgs] if Path(npm).name == "bun" else [npm, "install", "--no-audit", "--no-fund", *pkgs]
        res = subprocess.run(cmd, cwd=cache_root, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            raise PublishViewError(f"Failed to install view bundler dependencies ({' '.join(cmd)}):\n{res.stderr or res.stdout}")
        _atomic_write_bytes(sentinel, _compact_json_bytes({"required": required}))
        return [cache_nm]


def _bundle_view(
    *,
    view_dir: Path,
    view_entry: str,
    out_assets_dir: Path,
    query_mode: str,
    include_arrow: bool,
    need_vega: bool,
    npm_packages: dict[str, Any] | None,
) -> dict[str, Any]:
    node = _find_node()
    nm_dirs = _find_node_modules_dirs(need_arrow=include_arrow, need_vega=need_vega)
    cfg = {
        "edgeDir": str(EDGE_DIR.resolve()),
        "viewDir": str(view_dir.resolve()),
        "viewEntry": view_entry,
        "outAssetsDir": str(out_assets_dir.resolve()),
        "nodeModulesDirs": [str(p) for p in nm_dirs],
        "queryMode": query_mode,
        "includeArrow": include_arrow,
        "npmPackages": npm_packages or {},
        "assetSuffixes": list(VIEW_ASSETS),
    }
    with tempfile.NamedTemporaryFile("w", suffix=".json", encoding="utf-8", delete=False) as tf:
        json.dump(cfg, tf)
        cfg_path = Path(tf.name)
    try:
        proc = subprocess.run(
            [node, str(EDGE_DIR / "build.mjs"), str(cfg_path)],
            capture_output=True,
            text=True,
            check=False,
        )
    finally:
        cfg_path.unlink(missing_ok=True)
    if proc.returncode != 0:
        raise PublishViewError(f"esbuild failed bundling view:\n{proc.stderr or proc.stdout}")
    try:
        return json.loads(proc.stdout.strip().splitlines()[-1])
    except (IndexError, json.JSONDecodeError) as e:
        raise PublishViewError(f"Unexpected bundler output: {proc.stdout!r}") from e


# -- Pre-compression (.br + .gz sidecars) -------------------------------------


_COMPRESSIBLE_EXTS = {".html", ".js", ".mjs", ".css", ".json", ".arrow", ".svg"}


def _precompress_files(files: list[Path]) -> dict[str, dict[str, int]]:
    """Write ``.br`` (Brotli q11) and ``.gz`` (gzip level 9) sidecars for ``files``.
    Uses Node's built-in ``zlib`` for Brotli when ``node`` is available, and
    always writes ``.gz`` via Python stdlib."""
    targets = [p for p in files if p.is_file() and p.suffix.lower() in _COMPRESSIBLE_EXTS]
    stats: dict[str, dict[str, int]] = {}
    if not targets:
        return stats

    node = shutil.which("node")
    if node:
        script = (
            "const fs=require('node:fs'),zlib=require('node:zlib');"
            "const files=JSON.parse(process.argv[1]);"
            "const out={};"
            "for(const f of files){"
            "const raw=fs.readFileSync(f);"
            "const br=zlib.brotliCompressSync(raw,{params:{[zlib.constants.BROTLI_PARAM_QUALITY]:11}});"
            "const gz=zlib.gzipSync(raw,{level:9});"
            "fs.writeFileSync(f+'.br',br);fs.writeFileSync(f+'.gz',gz);"
            "out[f]={raw:raw.length,br:br.length,gz:gz.length};"
            "}"
            "process.stdout.write(JSON.stringify(out));"
        )
        proc = subprocess.run(
            [node, "-e", script, json.dumps([str(p) for p in targets])],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode == 0:
            try:
                return json.loads(proc.stdout)
            except json.JSONDecodeError:
                pass

    # Fallback: gzip-only via Python stdlib
    for p in targets:
        raw = p.read_bytes()
        gz = gzip.compress(raw, compresslevel=9)
        _atomic_write_bytes(Path(f"{p}.gz"), gz)
        stats[str(p)] = {"raw": len(raw), "gz": len(gz)}
    return stats


# -- HTML generation & data-only patching -------------------------------------


def _escape_script_json(obj: Any) -> str:
    """Serialize JSON safe to embed inside ``<script type="application/json">``."""
    raw = json.dumps(obj, separators=(",", ":"), ensure_ascii=False, allow_nan=False)
    return raw.replace("</", "<\\/").replace("\u2028", "\\u2028").replace("\u2029", "\\u2029")


def _build_preload_tags(manifest: dict[str, Any]) -> str:
    ps = (manifest.get("paramSets") or {}).get(manifest.get("defaultKey") or "") or {}
    paths: list[str] = []
    seen: set[str] = set()
    for group in (ps.get("queries") or {}, ps.get("tables") or {}, ps.get("json") or {}):
        for ref in group.values():
            p = ref.get("path") if isinstance(ref, dict) else None
            if p and p not in seen:
                seen.add(p)
                paths.append(p)
    tags = [f'<link rel="preload" as="fetch" crossorigin href="./{p}">' for p in paths]
    return "".join(tags)


def _public_address(url: str) -> str:
    """``--public-url`` as the bundle's own address, ending in a slash: its
    files are named relative to it."""
    try:
        parts = urlsplit(url.strip())
        parts.port  # noqa: B018 - raises ValueError when it is not a number
    except ValueError:
        parts = urlsplit("")
    if (
        parts.scheme not in ("http", "https")
        or not parts.hostname
        or not re.fullmatch(r"[\w.:\[\]-]+", parts.netloc)  # no user:password@
        or parts.query
        or parts.fragment
    ):
        raise PublishViewError(
            f"--public-url is the address the bundle will be served at, e.g. https://example.com/app/, not {url!r}."
        )
    path = quote(parts.path, safe="/%:@!$&'()*+,;=~").removesuffix("/index.html").rstrip("/")
    return f"{parts.scheme}://{parts.netloc}{path}/"


def _published_manifest(manifest_path: Path) -> dict[str, Any]:
    """The manifest of the bundle that is there; empty when none can be read."""
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return manifest if isinstance(manifest, dict) else {}


def _read_card(project: Project, view: View) -> tuple[bytes, dict[str, Any]] | None:
    """The picture ``card`` in ``view.json`` names: its bytes, and its name in
    the bundle, media type and size. None when the view names none."""
    if not view.card:
        return None
    from .mail import _image_size, _image_type

    where = f"{view.path}/{view.card}"
    try:
        path = project.view_file_path(view.name, view.card)
        data = path.read_bytes()
    except FileNotFoundError:
        raise PublishViewError(f'{where} does not exist ("card" in {view.path}/{VIEW_MANIFEST} names it).') from None
    except (OSError, ValueError) as e:
        raise PublishViewError(f'{where} ("card" in {view.path}/{VIEW_MANIFEST}) cannot be read: {e}') from e
    ext = {"image/png": ".png", "image/jpeg": ".jpg"}.get(_image_type(data) or "")
    try:
        width, height = (_image_size(data) if ext else None) or (0, 0)
    except struct.error:  # cut off in the middle of its header
        width = height = 0
    if not ext or not width or not height:
        raise PublishViewError(f'{where} ("card" in {view.path}/{VIEW_MANIFEST}) is not a PNG or JPEG picture.')
    # Named by what it is, so a JPEG called .png is served as the JPEG it is.
    name = f"card.{hashlib.sha256(data).hexdigest()[:16]}{ext}"
    return data, {
        "file": f"assets/{name}", "type": _image_type(data), "width": width, "height": height, "bytes": len(data),
    }


def _whatsapp_shows(card: dict[str, Any]) -> bool:
    """Whether the picture is within the tightest published limits of the big
    sites (developers.facebook.com/docs/whatsapp/link-previews)."""
    return card["bytes"] < 600_000 and card["width"] >= 300 and card["width"] <= 4 * card["height"]


def _write_card(assets_dir: Path, card: tuple[bytes, dict[str, Any]] | None) -> None:
    """Put the card's picture in the bundle."""
    if card:
        target = assets_dir / Path(card[1]["file"]).name
        if not target.is_file() or target.read_bytes() != card[0]:
            _atomic_write_bytes(target, card[0])


def _drop_old_cards(assets_dir: Path, card: tuple[bytes, dict[str, Any]] | None) -> None:
    """Remove the pictures of earlier publishes (``_read_card``'s names, not the bundler's)."""
    keep = Path(card[1]["file"]).name if card else None
    for p in assets_dir.glob("card.*"):
        if re.fullmatch(r"card\.[0-9a-f]{16}\.(png|jpg)", p.name) and p.name != keep:
            p.unlink(missing_ok=True)


def _about_tags(title: str, description: str, public_url: str | None, card: dict[str, Any] | None) -> str:
    """What the page says of itself: its title, and the tags chat apps and
    social sites make a link's card from. The picture is there only with
    ``public_url``: its address has to be absolute."""

    def meta(kind: str, name: str, value: Any) -> str:
        return f'<meta {kind}="{name}" content="{html.escape(str(value))}">'

    tags = [f"<title>{html.escape(title)}</title>"]
    if description:
        tags.append(meta("name", "description", description))
    if public_url:
        tags.append(f'<link rel="canonical" href="{html.escape(public_url)}">')
    tags += [meta("property", "og:type", "website"), meta("property", "og:title", title)]
    if description:
        tags.append(meta("property", "og:description", description))
    if public_url:
        tags.append(meta("property", "og:url", public_url))
    if public_url and card:
        tags += [
            meta("property", "og:image", public_url + card["file"]),
            meta("property", "og:image:type", card["type"]),
            meta("property", "og:image:width", card["width"]),
            meta("property", "og:image:height", card["height"]),
            meta("property", "og:image:alt", title),
        ]
    tags.append(meta("name", "twitter:card", "summary_large_image" if public_url and card else "summary"))
    return ABOUT_START + "\n".join(tags) + ABOUT_END


def _render_index_html(
    *,
    about: str,
    js_file: str,
    view_css: str,
    manifest: dict[str, Any],
) -> str:
    css = EDGE_BASE_CSS + ("\n" + view_css if view_css else "")
    css_safe = css.replace("</style", "<\\/style")
    preloads = _build_preload_tags(manifest)
    manifest_json = _escape_script_json(manifest)
    return (
        "<!doctype html>\n"
        '<html lang="en">\n'
        "<head>\n"
        '<meta charset="utf-8">\n'
        '<meta name="viewport" content="width=device-width,initial-scale=1">\n'
        f"{about}\n"
        f'<link rel="icon" href="{EDGE_FAVICON_DATA_URI}">\n'
        f"<script>{THEME_BOOT_SCRIPT}</script>\n"
        f'<link rel="modulepreload" href="./{js_file}">\n'
        f"{PRELOAD_START}{preloads}{PRELOAD_END}\n"
        f"<style>{css_safe}</style>\n"
        "</head>\n"
        "<body>\n"
        '<div id="root"></div>\n'
        f'{MANIFEST_START}<script id="__exuvia_manifest__" type="application/json">{manifest_json}</script>{MANIFEST_END}\n'
        f'<script type="module" src="./{js_file}" onerror="{SCRIPT_RETRY_ONERROR}"></script>\n'
        "</body>\n"
        "</html>\n"
    )


def _patch_index_html(index_path: Path, manifest: dict[str, Any], about: str) -> None:
    """Update only the inlined manifest, the preload tags and what the page
    says of itself inside an existing ``index.html``."""
    html = index_path.read_text(encoding="utf-8")
    if MANIFEST_START not in html or MANIFEST_END not in html:
        raise PublishViewError(
            f"{index_path} does not contain Exuvia manifest markers; run a full publish without --data-only first."
        )
    manifest_block = (
        f'{MANIFEST_START}<script id="__exuvia_manifest__" type="application/json">'
        f"{_escape_script_json(manifest)}</script>{MANIFEST_END}"
    )
    html = re.sub(
        re.escape(MANIFEST_START) + r".*?" + re.escape(MANIFEST_END),
        lambda _m: manifest_block,
        html,
        count=1,
        flags=re.DOTALL,
    )
    if PRELOAD_START in html and PRELOAD_END in html:
        preload_block = f"{PRELOAD_START}{_build_preload_tags(manifest)}{PRELOAD_END}"
        html = re.sub(
            re.escape(PRELOAD_START) + r".*?" + re.escape(PRELOAD_END),
            lambda _m: preload_block,
            html,
            count=1,
            flags=re.DOTALL,
        )
    # A page built before these tags were marked has its title and description alone.
    marked = re.escape(ABOUT_START) + r".*?" + re.escape(ABOUT_END)
    plain = r'<title>[^<]*</title>(?:\n<meta name="description" content="[^"]*">)?'
    html = re.sub(marked if ABOUT_START in html else plain, lambda _m: about, html, count=1, flags=re.DOTALL)
    _atomic_write_bytes(index_path, html.encode("utf-8"))


# -- Server target emitter (Cloud Run --no-build --base-image=nodejs22) -------


def _emit_server_files(out_dir: Path, view_name: str) -> None:
    server_src = (EDGE_DIR / "server.mjs").read_bytes()
    _atomic_write_bytes(out_dir / "server.mjs", server_src)
    pkg = {
        "name": f"exuvia-view-{re.sub(r'[^a-z0-9-]+', '-', view_name.lower()).strip('-') or 'app'}",
        "version": "1.0.0",
        "private": True,
        "type": "module",
        "main": "server.mjs",
        "engines": {"node": ">=20"},
        "scripts": {"start": "node server.mjs"},
    }
    _atomic_write_bytes(out_dir / "package.json", (json.dumps(pkg, indent=2) + "\n").encode("utf-8"))
    _atomic_write_bytes(out_dir / ".gcloudignore", b".git\n.gitignore\n*.log\n.DS_Store\n")


# -- Main publisher API -------------------------------------------------------


def _discover_param_sets(
    ws: Workspace,
    view_reads: list[str],
    base_params: dict[str, Any] | None,
    extra_param_sets: list[dict[str, Any]] | None,
    all_params: bool,
) -> tuple[str, list[tuple[str, dict[str, Any]]]]:
    """Build ordered ``[(key, resolved_params), ...]`` with the default set first."""
    default_resolved = ws.resolve_params(base_params)
    default_key = params_key(default_resolved) or "default"
    seen: dict[str, dict[str, Any]] = {default_key: default_resolved}

    for raw in extra_param_sets or []:
        resolved = ws.resolve_params({**default_resolved, **raw})
        k = params_key(resolved) or "default"
        seen.setdefault(k, resolved)

    if all_params:
        for node_name in view_reads:
            for row in ws.store.history(node_name, limit=200):
                raw_p = row.get("params")
                if isinstance(raw_p, str):
                    try:
                        raw_p = json.loads(raw_p)
                    except json.JSONDecodeError:
                        continue
                if isinstance(raw_p, dict):
                    try:
                        resolved = ws.resolve_params(raw_p)
                    except ValueError:
                        continue
                    k = params_key(resolved) or "default"
                    seen.setdefault(k, resolved)

    return default_key, list(seen.items())


def publish_view(
    project_or_ws: Path | str | Workspace,
    view_name: str,
    out_dir: Path | str,
    *,
    data_only: bool = False,
    server: bool = False,
    query_mode: str = "auto",
    origin_url: str | None = None,
    duckdb_url: str | None = None,
    public_url: str | None = None,
    table_format: str = "auto",
    inline_limit: int = DEFAULT_INLINE_LIMIT,
    params: dict[str, Any] | None = None,
    param_sets: list[dict[str, Any]] | None = None,
    all_params: bool = False,
    chrome: str | None = None,
    precompress: bool | None = None,
) -> dict[str, Any]:
    """Publish ``view_name`` from ``project_or_ws`` into ``out_dir``.

    Returns a summary dict with output paths, bundle/data byte sizes,
    detected query mode, and warnings. ``public_url`` is the address the
    bundle will be served at. ``chrome`` is ``minimal`` unless given. A
    ``data_only`` refresh keeps the addresses, query mode and chrome of the
    publish it refreshes where none are given: its JS was built for them.
    """
    if query_mode not in ("auto", "static", "duckdb-wasm", "origin", "hybrid"):
        raise PublishViewError(f"Unknown query_mode {query_mode!r}: choose auto, static, duckdb-wasm, origin or hybrid.")
    if table_format not in ("auto", "columnar", "arrow"):
        raise PublishViewError(f"Unknown format {table_format!r}: choose auto, columnar or arrow.")
    if chrome not in (None, "minimal", "none"):
        raise PublishViewError(f"Unknown chrome {chrome!r}: choose minimal or none.")

    own_ws = not isinstance(project_or_ws, Workspace)
    ws = project_or_ws if not own_ws else Workspace(Path(project_or_ws).resolve())
    view = ws.graph.views.get(view_name)
    if view is None:
        available = ", ".join(sorted(ws.graph.views)) or "(none)"
        raise PublishViewError(f"No view named {view_name!r} in {ws.project.name}. Available views: {available}")
    if view.parse_error:
        raise PublishViewError(f"View {view_name!r} has a manifest error: {view.parse_error}")

    out_root = Path(out_dir).resolve()
    # Auto-detect existing server layout on --data-only refreshes
    if data_only and not server and (out_root / "dist" / "manifest.json").is_file():
        server = True
    dist_dir = (out_root / "dist") if server else out_root
    assets_dir = dist_dir / "assets"
    data_dir = dist_dir / "data"
    manifest_path = dist_dir / "manifest.json"
    if public_url:
        public_url = _public_address(public_url)
    if data_only:
        before = _published_manifest(manifest_path)
        public_url = public_url or before.get("publicUrl")
        origin_url = origin_url or (before.get("origin") or {}).get("url")
        duckdb_url = duckdb_url or (before.get("duckdb") or {}).get("bundleUrl")
        chrome = chrome or before.get("chrome")
        if query_mode == "auto":
            query_mode = before.get("queryMode") or "auto"
    chrome = chrome or "minimal"
    card = _read_card(ws.project, view)  # before anything is written: a card that is not there stops the publish
    dist_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    # Read view sources and analyze imports + static/dynamic SQL
    sources: dict[str, str] = {}
    for rel in view.files:
        if is_asset(rel):
            continue  # the bundler copies the ones the view imports
        try:
            sources[rel] = ws.project.read_view_file(view_name, rel)
        except (KeyError, OSError, UnicodeDecodeError):
            continue
    analysis = analyze_view_sources(sources)

    # Resolve effective query mode (#639)
    warnings: list[str] = []
    eff_query_mode = query_mode
    if eff_query_mode == "auto":
        if not analysis.dynamic_queries:
            eff_query_mode = "static"
        elif origin_url:
            eff_query_mode = "origin"
        else:
            eff_query_mode = "duckdb-wasm"
    if eff_query_mode in ("origin", "hybrid") and not origin_url:
        raise PublishViewError(f"--query-mode {eff_query_mode} requires --origin-url.")
    if eff_query_mode == "static" and analysis.dynamic_queries:
        sites = ", ".join(f"{d.file}:{d.line}" for d in analysis.dynamic_queries[:5])
        warnings.append(
            f"Detected {len(analysis.dynamic_queries)} dynamic useQuery/query call(s) ({sites}) while query_mode=static; "
            "those queries will fail at runtime unless re-published with --query-mode duckdb-wasm or --origin-url."
        )

    if card and not public_url:
        warnings.append(
            f"Links to the page will show no picture: {view.path}/{view.card} is in the bundle, but its address has to "
            "be absolute. Give the address the bundle will be served at with --public-url."
        )
    elif card and not _whatsapp_shows(card[1]):
        warnings.append(
            f"{view.path}/{view.card} is {card[1]['width']}x{card[1]['height']} and {card[1]['bytes'] / 1024:.0f} KB: "
            "WhatsApp shows a link's picture only under 600 KB, at least 300 pixels wide and at most 4 times as wide as "
            "high. 1200x630 suits every site."
        )

    eff_format = "arrow" if (table_format == "arrow" or (table_format == "auto" and analysis.uses_arrow)) else "columnar"
    include_arrow = eff_format == "arrow" or analysis.uses_arrow
    need_parquet = eff_query_mode in ("duckdb-wasm", "hybrid")

    # Export data artifacts for every requested parameter set
    default_key, resolved_sets = _discover_param_sets(ws, view.reads, params, param_sets, all_params)
    manifest_param_sets: dict[str, dict[str, Any]] = {}
    written_data_files: list[Path] = []

    try:
        for pkey, resolved in resolved_sets:
            fp = outputs.outputs_fingerprint(ws, resolved, only=view.reads)
            ps_tables: dict[str, Any] = {}
            ps_json: dict[str, Any] = {}
            ps_queries: dict[str, Any] = {}
            ps_query_norm: dict[str, str] = {}
            ps_parquet: dict[str, str] = {}

            # 1. Export read nodes (tables, JSON, multi-outputs)
            # Only export raw table/JSON payloads that the view actually loads directly via
            # useTable/table/useJson/json/download (or all when dynamic node names are used),
            # so views that only query a large node via pre-materialized `useQuery(...)` never
            # bloat the manifest or preload unused raw tables on cold load.
            for node_name in view.reads:
                run = ws._output_run(node_name, resolved, None)
                if run is None or not run.get("artifact_id"):
                    raise PublishViewError(
                        f"Node {node_name!r} has no stored output for params {resolved}. "
                        f"Run `exuvia run {ws.project.root}` before publishing."
                    )
                kind = run.get("kind")
                if kind == "table":
                    if analysis.dynamic_data_calls or node_name in analysis.used_tables:
                        stream = ws.preview_arrow(node_name, limit=None, offset=0, params=resolved)
                        if stream is not None:
                            arrow_bytes = b"".join(stream)
                        elif run.get("rows") == 0:  # partitioned, and no run has had a row yet: not even its columns are known
                            arrow_bytes = _no_rows()
                        else:
                            raise PublishViewError(f"Could not read Arrow output for table node {node_name!r}.")
                        ps_tables[node_name] = _store_table_artifact(
                            arrow_bytes, eff_format, inline_limit, data_dir, written_data_files
                        )
                    if need_parquet:
                        pq_rel, _ = _export_parquet_artifact(ws, run, None, data_dir)
                        ps_parquet[node_name] = pq_rel
                elif kind == "json":
                    if analysis.dynamic_data_calls or node_name in analysis.used_json:
                        val = ws.preview(node_name, params=resolved).get("value")
                        ps_json[node_name] = _store_json_artifact(val, inline_limit, data_dir, written_data_files)
                elif kind == "multi":
                    for part in output_parts(run.get("schema")):
                        pname = part["name"]
                        full_key = f"{node_name}.{pname}"
                        if part["kind"] == "table":
                            if analysis.dynamic_data_calls or full_key in analysis.used_tables:
                                stream = ws.preview_arrow(node_name, limit=None, offset=0, params=resolved, part=pname)
                                if stream is None:
                                    raise PublishViewError(f"Could not read Arrow output for {full_key!r}.")
                                arrow_bytes = b"".join(stream)
                                ps_tables[full_key] = _store_table_artifact(
                                    arrow_bytes, eff_format, inline_limit, data_dir, written_data_files
                                )
                            if need_parquet:
                                pq_rel, _ = _export_parquet_artifact(ws, run, pname, data_dir)
                                ps_parquet[full_key] = pq_rel
                        elif part["kind"] == "json":
                            if analysis.dynamic_data_calls or full_key in analysis.used_json:
                                val = ws.preview(node_name, params=resolved, part=pname).get("value")
                                ps_json[full_key] = _store_json_artifact(val, inline_limit, data_dir, written_data_files)

            # 2. Pre-materialize every static useQuery(...) / query(...) SQL literal
            for sql in analysis.static_queries:
                try:
                    stream = ws.view_query_arrow(view_name, sql, params=resolved)
                    arrow_bytes = b"".join(stream)
                except Exception as e:
                    raise PublishViewError(f"Static SQL query failed for params {resolved}:\n{sql}\nError: {e}") from e
                ps_queries[sql] = _store_table_artifact(
                    arrow_bytes, eff_format, inline_limit, data_dir, written_data_files
                )
                ps_query_norm[_normalize_sql(sql)] = sql

            ps_entry: dict[str, Any] = {
                "key": pkey,
                "params": resolved,
                "fingerprint": fp,
                "tables": ps_tables,
                "json": ps_json,
                "queries": ps_queries,
            }
            if ps_query_norm:
                ps_entry["queryNorm"] = ps_query_norm
            if ps_parquet:
                ps_entry["parquet"] = ps_parquet
            manifest_param_sets[pkey] = ps_entry
    finally:
        if own_ws:
            outputs.invalidate_workspace(id(ws))

    # 3. Export view docs
    manifest_docs: dict[str, Any] = {}
    for d in view.docs:
        dpath = doc_path(d)
        short = doc_name(dpath)
        doc_obj = ws.read_doc(dpath)
        payload = {"name": short, "title": doc_obj.get("title") or short, "text": doc_obj.get("source") or ""}
        raw = _compact_json_bytes(payload)
        if inline_limit > 0 and len(raw) <= inline_limit:
            manifest_docs[short] = payload
        else:
            rel, full, _ = _write_content_addressed(data_dir, raw, ".json")
            written_data_files.append(full)
            manifest_docs[short] = {"path": rel}

    # Build ParamSpec list matching GET /api/project
    specs = [
        {
            "name": pname,
            "type": spec.get("type", "string"),
            "default": spec.get("default"),
            "description": spec.get("description", ""),
        }
        for pname, spec in ws.project.params.items()
    ]

    info = ws.view_info(view_name, resolved_sets[0][1])
    manifest: dict[str, Any] = {
        "version": 1,
        "project": ws.project.name,
        "view": {
            "name": view.name,
            "title": view.title or view.name,
            "description": view.description or "",
            "reads": list(view.reads),
            "docs": list(view.docs),
            "actions": list(view.actions),
            "hash": info["hash"],
        },
        "specs": specs,
        "defaultKey": default_key,
        "paramSets": manifest_param_sets,
        "docs": manifest_docs,
        "queryMode": eff_query_mode,
        "generatedAt": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "chrome": chrome,
    }
    if origin_url:
        manifest["origin"] = {"url": origin_url.rstrip("/"), "view": view.name}
    if duckdb_url:
        manifest["duckdb"] = {"bundleUrl": duckdb_url}
    if public_url:
        manifest["publicUrl"] = public_url

    # Write manifest.json atomically
    manifest_bytes = _compact_json_bytes(manifest)
    _atomic_write_bytes(manifest_path, manifest_bytes)

    index_path = dist_dir / "index.html"
    bundle_info: dict[str, Any] | None = None
    about = _about_tags(view.title or view.name, view.description or "", public_url, card[1] if card else None)
    _write_card(assets_dir, card)
    if data_only:
        if not index_path.is_file():
            raise PublishViewError(f"{index_path} does not exist; run a full publish before --data-only.")
        _patch_index_html(index_path, manifest, about)
    else:
        npm_pkgs: dict[str, Any] | None = None
        if analysis.external_packages:
            npm_pkgs = ws.view_packages(view_name)
            if npm_pkgs.get("errors"):
                errs = "; ".join(f"{k}: {v}" for k, v in npm_pkgs["errors"].items())
                raise PublishViewError(f"Failed to fetch project npm packages for view {view_name!r}: {errs}")
        bundle_info = _bundle_view(
            view_dir=ws.project.view_dir(view_name),
            view_entry=view.entry,
            out_assets_dir=assets_dir,
            query_mode=eff_query_mode,
            include_arrow=include_arrow,
            need_vega=analysis.uses_vega,
            npm_packages=npm_pkgs,
        )
        html = _render_index_html(
            about=about,
            js_file=bundle_info["jsFile"],
            view_css=bundle_info.get("cssText") or "",
            manifest=manifest,
        )
        _atomic_write_bytes(index_path, html.encode("utf-8"))
    _drop_old_cards(assets_dir, card)

    if server:
        _emit_server_files(out_root, view.name)

    do_precompress = precompress if precompress is not None else (
        server or (index_path.with_name("index.html.br")).is_file()
    )
    compression_stats: dict[str, dict[str, int]] = {}
    if do_precompress:
        to_compress: list[Path] = [index_path, manifest_path, *written_data_files]
        if bundle_info:
            to_compress.append(dist_dir / bundle_info["jsFile"])
        compression_stats = _precompress_files(to_compress)

    # Summarize total cold-load bytes for default param set
    js_path = (dist_dir / bundle_info["jsFile"]) if bundle_info else next(assets_dir.glob("app.*.js"), None)
    cold_files = [index_path]
    if js_path and js_path.is_file():
        cold_files.append(js_path)
    default_ps = manifest_param_sets[default_key]
    seen_cold: set[Path] = set(cold_files)
    for group in (default_ps["queries"], default_ps["tables"], default_ps["json"]):
        for ref in group.values():
            if ref.get("path"):
                p = dist_dir / ref["path"]
                if p.is_file() and p not in seen_cold:
                    seen_cold.add(p)
                    cold_files.append(p)

    cold_raw = sum(p.stat().st_size for p in cold_files if p.is_file())
    cold_br = sum(
        (Path(f"{p}.br").stat().st_size if Path(f"{p}.br").is_file() else p.stat().st_size)
        for p in cold_files
        if p.is_file()
    )

    return {
        "ok": True,
        "project": ws.project.name,
        "view": view.name,
        "out": str(out_root),
        "dist": str(dist_dir),
        "server": server,
        "data_only": data_only,
        "query_mode": eff_query_mode,
        "format": eff_format,
        "static_queries": len(analysis.static_queries),
        "dynamic_queries": [dataclasses.asdict(d) for d in analysis.dynamic_queries],
        "param_sets": len(manifest_param_sets),
        "default_param_key": default_key,
        "js_file": bundle_info["jsFile"] if bundle_info else (f"assets/{js_path.name}" if js_path else None),
        "js_bytes": bundle_info["jsBytes"] if bundle_info else (js_path.stat().st_size if js_path else 0),
        "index_bytes": index_path.stat().st_size,
        "manifest_bytes": len(manifest_bytes),
        "cold_load_requests": len(cold_files),
        "cold_load_raw_bytes": cold_raw,
        "cold_load_br_bytes": cold_br if do_precompress else None,
        "assets": bundle_info.get("assets", []) if bundle_info else [],
        "bundled_packages": bundle_info.get("bundledPackages", []) if bundle_info else [],
        "public_url": public_url,
        "card": {**card[1], "url": public_url + card[1]["file"] if public_url else None} if card else None,
        "precompressed": do_precompress,
        "warnings": warnings,
        "compression": {Path(k).name: v for k, v in compression_stats.items()},
    }
