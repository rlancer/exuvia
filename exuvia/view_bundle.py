"""Server-side view bundler backed by ``exuvia-rolldown`` (in-process Rolldown).

Compiles a view's TypeScript / TSX / JSX / JS / JSON / SVG / CSS / data-URL
assets into a single CommonJS chunk plus extracted CSS and a view-only line
map for runtime stack traces — with zero Node.js and zero browser-side
transpilation (replacing Sucrase in ``ui/src/views/loader.ts``).

Two-tier caching keeps interactive view edits fast (~2–4 ms) even when a view
imports large npm packages such as ``recharts`` or ``lucide-react``:

* **Tier 1 (npm packages):** each JS package fetched from esm.sh is compiled
  once with ``exuvia_rolldown.bundle_npm_package`` (using the esm.sh entry
  stub directly so ``export *`` and ``export { default }`` are preserved) and
  cached atomically under ``<npm.store>/compiled/``.
* **Tier 2 (view files):** the view's own files are bundled with runtime
  builtins and Tier-1 npm packages marked external, producing a tiny CJS
  bundle, view-only ``line_map``, and CSS list (with relative ``url(...)``
  assets inlined as ``data:`` URLs).
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import quote

import exuvia_rolldown

from .npm import ASSETS as NPM_ASSETS, Npm, bare_imports, package_of
from .project import is_asset

# Every bare specifier the views iframe runtime provides (BUILTINS in ui/src/views/runtime.tsx).
RUNTIME_BUILTINS: tuple[str, ...] = (
    "react",
    "react/jsx-runtime",
    "react-dom",
    "react-dom/client",
    "apache-arrow",
    "vega-embed",
    "exuvia",
)

_CODE_EXTS = (".tsx", ".ts", ".jsx", ".js")
_RESOLVE_EXTS = (*_CODE_EXTS, ".json", ".css", ".svg")
_CSS_URL = re.compile(r"""/\*[\s\S]*?\*/|url\(\s*(?:(["'])([\s\S]*?)\1|([^\s"')]+))\s*\)""", re.IGNORECASE)
_EXTERNAL_URL = re.compile(r"^(?:[a-z][a-z0-9+.-]*:|/|#)", re.IGNORECASE)
_MISSING_PKG_RE = re.compile(r'^Cannot import "([^"]+)"(?: from [^:]+)?: (\S+) is not in the project\'s package\.json')


def _svg_data_url(source: str) -> str:
    return "data:image/svg+xml;charset=utf-8," + quote(source, safe="-_.!~*'()")


def _normalize_view_path(from_file: str, spec: str) -> str | None:
    parts: list[str] = []
    slash = from_file.rfind("/")
    if slash >= 0:
        for p in from_file[:slash].split("/"):
            if p and p != ".":
                parts.append(p)
    for p in spec.split("/"):
        if not p or p == ".":
            continue
        if p == "..":
            if not parts:
                return None
            parts.pop()
        else:
            parts.append(p)
    return "/".join(parts)


def _resolve_view_file(from_file: str, spec: str, files: dict[str, str]) -> str | None:
    if not spec.startswith(("./", "../")):
        return None
    base = _normalize_view_path(from_file, spec)
    if base is None:
        return None
    if base and base in files:
        return base
    for ext in _RESOLVE_EXTS:
        cand = base + ext
        if cand in files:
            return cand
    for ext in _CODE_EXTS:
        cand = f"{base}/index{ext}" if base else f"index{ext}"
        if cand in files:
            return cand
    return None


def inline_css_urls(path: str, css: str, files: dict[str, str]) -> tuple[str, list[str]]:
    """Rewrite relative ``url(...)`` references in view CSS ``path`` to ``data:`` URLs.

    Leaves comments, absolute URLs, ``data:`` URLs, root-relative paths, and
    ``#fragment`` refs untouched. Returns ``(rewritten_css, warnings)`` where
    each warning names a missing relative asset.
    """
    warnings: list[str] = []

    def repl(m: re.Match[str]) -> str:
        whole = m.group(0)
        spec = m.group(2) if m.group(2) is not None else m.group(3)
        if not spec or _EXTERNAL_URL.match(spec):
            return whole
        name = re.split(r"[?#]", spec, maxsplit=1)[0]
        rel = name if name.startswith(".") else f"./{name}"
        target = _resolve_view_file(path, rel, files)
        if target and is_asset(target):
            return f'url("{files[target]}")'
        if target and target.endswith(".svg"):
            return f'url("{_svg_data_url(files[target])}")'
        warnings.append(f'url("{spec}") in {path} names no picture or font of this view.')
        return whole

    return _CSS_URL.sub(repl, css), warnings


def _compile_npm_one(
    entry_id: str,
    modules: dict[str, str],
    entries: dict[str, str],
    cache_dir: Path | None,
) -> tuple[str | None, list[dict[str, str]], str | None]:
    """Compile one esm.sh JS package entry to CJS, reading/writing ``cache_dir`` when given."""
    cache_file: Path | None = None
    if cache_dir is not None:
        h = hashlib.sha256()
        h.update(exuvia_rolldown.rolldown_version().encode())
        h.update(b"\0")
        h.update(entry_id.encode())
        for mod_id in sorted(modules):
            h.update(b"\0")
            h.update(mod_id.encode())
            h.update(b"\0")
            h.update(hashlib.sha256(modules[mod_id].encode("utf-8")).digest())
        cache_file = cache_dir / f"{h.hexdigest()}.json"
        if cache_file.is_file():
            try:
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and isinstance(cached.get("code"), str):
                    return cached["code"], list(cached.get("css") or []), None
            except (OSError, ValueError):
                pass

    res = exuvia_rolldown.bundle_npm_package(
        entry_id=entry_id,
        npm_modules=modules,
        builtins=list(RUNTIME_BUILTINS),
        npm_entries=entries,
        format="cjs",
        minify=False,
        define={"import.meta.url": json.dumps(f"https://cdn.invalid{entry_id}")},
    )
    if not res["ok"]:
        msg = res["errors"][0]["message"] if res["errors"] else f"Failed to compile {entry_id}"
        return None, [], msg

    code = res["code"]
    css = list(res["css"])
    if cache_file is not None:
        try:
            cache_dir.mkdir(parents=True, exist_ok=True)
            fd, tmp = tempfile.mkstemp(dir=cache_dir, prefix=".pkg-")
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"code": code, "css": css}, fh)
            os.replace(tmp, cache_file)
        except OSError:
            pass
    return code, css, None


def _normalize_compile_error(
    err: dict[str, Any],
    packages: dict[str, Any] | None,
) -> dict[str, Any]:
    """Turn a Rolldown diagnostic into Exuvia's ``{message, file, line}`` format."""
    msg = str(err.get("message") or "Compile failed")
    file = err.get("file")
    line = err.get("line")
    pkgs = packages or {}
    pkg_errors: dict[str, str] = pkgs.get("errors") or {}
    declared: list[str] = pkgs.get("declared") or []
    pkg_top_error: str | None = pkgs.get("error")

    m = _MISSING_PKG_RE.match(msg)
    if m:
        spec, name = m.group(1), m.group(2)
        if spec in pkg_errors:
            msg = pkg_errors[spec]
        elif pkg_top_error or name in declared:
            why = pkg_top_error or f"the modules of {name} were not loaded"
            msg = f'Cannot import "{spec}": {why}.'
        else:
            msg = (
                f'Cannot import "{spec}": {name} is not in the project\'s package.json. '
                f"Add it under Packages (npm, for views); without it, a view can import its own files and: "
                f"{', '.join(RUNTIME_BUILTINS)}."
            )
    return {
        "message": msg,
        "file": file if isinstance(file, str) and file else None,
        "line": int(line) if isinstance(line, int) and line > 0 else None,
    }


def bundle_view_sources(
    entry: str,
    files: dict[str, str],
    *,
    packages: dict[str, Any] | None = None,
    npm: Npm | None = None,
) -> dict[str, Any]:
    """Compile a view's files (and optional esm.sh ``packages``) for the iframe runtime.

    Returns ``{ok, code, css, css_warnings, line_map, npm, error}``. Never
    raises on user syntax or import errors — those are returned with ``ok=False``
    and structured ``error: {message, file, line}``.
    """
    pkgs = packages or {"declared": [], "entries": {}, "modules": {}, "errors": {}}
    entries: dict[str, str] = pkgs.get("entries") or {}
    modules: dict[str, str] = pkgs.get("modules") or {}
    pkg_errors: dict[str, str] = dict(pkgs.get("errors") or {})

    cache_dir = (npm.store / "compiled") if npm is not None else None
    compiled_npm: dict[str, str] = {}
    npm_css_by_spec: dict[str, list[dict[str, str]]] = {}
    css_npm_entries: dict[str, str] = {}
    css_npm_modules: dict[str, str] = {}

    for spec, entry_id in entries.items():
        clean = entry_id.split("?", 1)[0]
        if clean.endswith(NPM_ASSETS):
            css_npm_entries[spec] = entry_id
            if entry_id in modules:
                css_npm_modules[entry_id] = modules[entry_id]
            continue
        code, extra_css, err_msg = _compile_npm_one(entry_id, modules, entries, cache_dir)
        if err_msg is not None:
            pkg_errors[spec] = f"{entry_id}: {err_msg}"
        elif code is not None:
            compiled_npm[spec] = code
            if extra_css:
                npm_css_by_spec[spec] = extra_css

    effective_pkgs = {**pkgs, "errors": pkg_errors}
    external_builtins = [*RUNTIME_BUILTINS, *compiled_npm.keys()]

    res = exuvia_rolldown.bundle_view(
        entry=entry,
        files=files,
        builtins=external_builtins,
        npm_entries=css_npm_entries,
        npm_modules=css_npm_modules,
        format="cjs",
        sourcemap=True,
        minify=False,
        define={"import.meta.url": json.dumps(f"view:///{entry}")},
    )

    if not res["ok"]:
        first = res["errors"][0] if res["errors"] else {"message": "Failed to compile view."}
        return {
            "ok": False,
            "code": "",
            "css": [],
            "css_warnings": [],
            "line_map": {},
            "npm": {},
            "error": _normalize_compile_error(first, effective_pkgs),
        }

    final_css: list[dict[str, str]] = []
    seen_css: set[str] = set()
    css_warnings: list[str] = []

    for extra_list in npm_css_by_spec.values():
        for item in extra_list:
            if item["path"] not in seen_css:
                seen_css.add(item["path"])
                final_css.append({"path": item["path"], "source": item["source"]})

    for item in res["css"]:
        path = item["path"]
        if path in seen_css:
            continue
        seen_css.add(path)
        src = item["source"]
        if not path.startswith("/"):
            src, warns = inline_css_urls(path, src, files)
            css_warnings.extend(warns)
        final_css.append({"path": path, "source": src})

    return {
        "ok": True,
        "code": res["code"],
        "css": final_css,
        "css_warnings": css_warnings,
        "line_map": res["line_map"],
        "npm": compiled_npm,
        "error": None,
    }


def check_view_compile(
    entry: str,
    files: dict[str, str],
    *,
    declared: list[str] | tuple[str, ...] = (),
) -> dict[str, Any] | None:
    """Fast offline compile check (~3 ms): returns ``{message, file, line}`` on
    syntax/import error, or ``None`` when the view compiles cleanly.

    Any bare import whose package is in ``declared`` (``package.json``) is
    treated as external so this check never blocks on network fetches.
    """
    declared_set = set(declared)
    extra_external = [spec for spec in bare_imports(files) if package_of(spec) in declared_set]
    res = exuvia_rolldown.bundle_view(
        entry=entry,
        files=files,
        builtins=[*RUNTIME_BUILTINS, *extra_external],
        format="cjs",
        sourcemap=False,
        minify=False,
        define={"import.meta.url": json.dumps(f"view:///{entry}")},
    )
    if res["ok"]:
        return None
    first = res["errors"][0] if res["errors"] else {"message": "Failed to compile view."}
    return _normalize_compile_error(first, {"declared": list(declared), "errors": {}})
