from __future__ import annotations

import json
from typing import Literal, TypedDict

from . import _native


class CssAsset(TypedDict):
    path: str
    source: str


class Diagnostic(TypedDict):
    kind: str
    severity: str
    message: str
    file: str | None
    line: int | None
    column: int | None


class BundleResult(TypedDict):
    ok: bool
    code: str
    css: list[CssAsset]
    line_map: dict[str, list[str | int]]
    sourcemap: str | None
    warnings: list[Diagnostic]
    errors: list[Diagnostic]


def version() -> str:
    """Version of the exuvia-rolldown Python package."""
    return _native.version()


def rolldown_version() -> str:
    """Version of the pinned Rolldown Rust crate compiled into this wheel."""
    return _native.rolldown_version()


def bundle_view(
    entry: str,
    files: dict[str, str],
    *,
    builtins: list[str] | None = None,
    npm_entries: dict[str, str] | None = None,
    npm_modules: dict[str, str] | None = None,
    aliases: dict[str, str] | None = None,
    asset_urls: dict[str, str] | None = None,
    format: Literal["cjs", "esm", "iife"] = "cjs",
    sourcemap: bool = True,
    minify: bool = False,
    define: dict[str, str] | None = None,
) -> BundleResult:
    """Bundle an in-memory view graph with Rolldown (zero Node.js, zero OS FS reads)."""
    raw = _native.bundle_view_json(
        entry=entry,
        files=files,
        builtins=builtins,
        npm_entries=npm_entries,
        npm_modules=npm_modules,
        aliases=aliases,
        asset_urls=asset_urls,
        format=format,
        sourcemap=sourcemap,
        minify=minify,
        define=define,
    )
    return json.loads(raw)


def bundle_npm_package(
    entry_id: str,
    npm_modules: dict[str, str],
    *,
    builtins: list[str] | None = None,
    npm_entries: dict[str, str] | None = None,
    format: Literal["cjs", "esm", "iife"] = "cjs",
    minify: bool = False,
    define: dict[str, str] | None = None,
) -> BundleResult:
    """Pre-compile an esm.sh npm module graph into a single CJS/ESM module.

    Uses ``entry_id`` directly as Rolldown's entry so esm.sh's own ``export *``
    and ``export { default }`` re-exports are preserved verbatim.
    """
    raw = _native.bundle_npm_package_json(
        entry_id=entry_id,
        npm_modules=npm_modules,
        builtins=builtins,
        npm_entries=npm_entries,
        format=format,
        minify=minify,
        define=define,
    )
    return json.loads(raw)


__all__ = [
    "BundleResult",
    "CssAsset",
    "Diagnostic",
    "bundle_npm_package",
    "bundle_view",
    "rolldown_version",
    "version",
]
