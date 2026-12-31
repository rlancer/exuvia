"""Build one Cloudflare demo and its read-only workbench from a finished run."""

from collections import deque
import gzip
import hashlib
import json
import os
import re
import sys
import tempfile
from pathlib import Path

import exuvia_rolldown
import httpx
import pyarrow as pa

from exuvia.project import is_asset
from exuvia.view_bundle import RUNTIME_BUILTINS
from exuvia.view_publish import _atomic_write_bytes, publish_view
from exuvia.workbench_publish import publish_workbench
from exuvia.workspace import Workspace

_ASSET_REF_RE = re.compile(r"(?:assets|data)/[A-Za-z0-9._-]+")
_SIBLING_ASSET_RE = re.compile(
    r"""["'(]\./([A-Za-z0-9._-]+\.(?:js|mjs|css|wasm|woff2?|ttf|otf|png|jpe?g|webp|avif|gif|svg|mp3|glb))(?=[?"')])"""
)


def compile_demo(folder: Path, entry: str, files: list[str]) -> str:
    """Compile the demo to ESM. Leave React, the SDK and asset hashing to the edge linker."""
    sources = {}
    external = []
    for name in files:
        if is_asset(name) or name.endswith(".css"):
            external.append(f"./{name}")
        else:
            sources[name] = (folder / name).read_text(encoding="utf-8")
    result = exuvia_rolldown.bundle_view(
        entry, sources, builtins=[*RUNTIME_BUILTINS, *external], format="esm", sourcemap=False,
    )
    if not result["ok"]:
        raise ValueError(f"{folder}: {result['errors']}")
    # Rolldown resolves external relative imports against its virtual view:///
    # entry. The edge linker reads this module beside the original files.
    code = result["code"]
    for spec in external:
        virtual = os.path.normpath("view:///" + spec)
        code = code.replace(json.dumps(virtual), json.dumps(spec))
    return code


# Demos the site serves at an address of their own (site/slop/wrangler.jsonc).
OWN_ADDRESS = {"slopdex": "https://slop.exuvia.run"}


# Outputs a demo's workbench shows no table of. Kalshi's Developer Agreement limits
# sharing its API data: its market list and prices stay out, and the page reads neither.
WITHHELD = {"inflation-forecast": ("kalshi_markets", "kalshi_prices")}
LEFT_OUT = "Kalshi limits sharing its market data, so this table is not published. Run the project to see it."


def address(slug: str, site: str) -> str:
    return OWN_ADDRESS.get(slug) or f"{site.rstrip('/')}/demos/{slug}"


def public_url(slug: str) -> str | None:
    site = os.environ.get("SITE_URL")
    return f"{address(slug, site)}/" if site else None


def _valid_asset_rel(rel: str) -> bool:
    parts = rel.split("/")
    if len(parts) != 2 or parts[0] not in ("assets", "data"):
        return False
    name = parts[1]
    return bool(name) and "." in name and not name.startswith(".") and ".." not in name


def _extract_asset_refs(text: str, *, in_assets: bool = False) -> list[str]:
    found: list[str] = []
    seen: set[str] = set()
    for match in _ASSET_REF_RE.findall(text):
        if _valid_asset_rel(match) and match not in seen:
            seen.add(match)
            found.append(match)
    if in_assets:
        for name in _SIBLING_ASSET_RE.findall(text):
            rel = f"assets/{name}"
            if _valid_asset_rel(rel) and rel not in seen:
                seen.add(rel)
                found.append(rel)
    return found


def _carry_forward_tree(
    client: httpx.Client,
    local_dir: Path,
    live_base_url: str,
    manifest_name: str,
    *,
    max_files: int,
) -> list[str]:
    """Copy hashed ``assets/*`` and ``data/*`` referenced by the currently-live
    page into ``local_dir`` when missing from the new build (#731)."""
    root = local_dir.resolve()
    if not root.is_dir():
        return []
    live = live_base_url.rstrip("/")
    try:
        page = client.get(f"{live}/")
    except httpx.HTTPError:
        return []
    if page.status_code != 200:
        return []

    seeds = [page.text]
    try:
        meta = client.get(f"{live}/{manifest_name}")
        if meta.status_code == 200:
            seeds.append(meta.text)
    except httpx.HTTPError:
        pass

    queue: deque[str] = deque()
    seen: set[str] = set()
    for seed in seeds:
        for rel in _extract_asset_refs(seed, in_assets=False):
            if rel not in seen:
                seen.add(rel)
                queue.append(rel)

    carried: list[str] = []
    while queue and len(carried) < max_files:
        rel = queue.popleft()
        dest = (root / rel).resolve()
        if root not in dest.parents or dest.exists():
            continue
        try:
            resp = client.get(f"{live}/{rel}")
        except httpx.HTTPError:
            continue
        if resp.status_code != 200:
            continue
        ctype = resp.headers.get("content-type", "").split(";", 1)[0].strip().lower()
        if ctype == "text/html":
            continue
        _atomic_write_bytes(dest, resp.content)
        carried.append(rel)
        if rel.endswith((".js", ".mjs", ".css")):
            text = resp.content.decode("utf-8", errors="ignore")
            for nested in _extract_asset_refs(text, in_assets=rel.startswith("assets/")):
                if nested not in seen:
                    seen.add(nested)
                    queue.append(nested)
    return carried


def carry_forward_assets(
    dist_demos: Path,
    base_url: str,
    slugs: list[str],
    *,
    timeout: float = 15.0,
    max_files_per_tree: int = 2000,
) -> dict[str, list[str]]:
    """Keep the previous live build's hashed demo and workbench assets alongside
    the new build for one deploy so in-flight HTML never 404s on its script or
    data files during a Cloudflare Workers Static Assets switch (#731)."""
    from concurrent.futures import ThreadPoolExecutor

    def _one(slug: str) -> tuple[str, list[str]]:
        with httpx.Client(
            follow_redirects=True,
            timeout=timeout,
            headers={"User-Agent": "exuvia-site-deploy"},
        ) as client:
            demo_dir, live = dist_demos / slug, address(slug, base_url)
            kept = _carry_forward_tree(
                client, demo_dir, live, "manifest.json", max_files=max_files_per_tree
            )
            wb_dir = demo_dir / "workbench"
            if wb_dir.is_dir():
                wb_kept = _carry_forward_tree(
                    client, wb_dir, f"{live}/workbench", "snapshot.json", max_files=max_files_per_tree
                )
                kept.extend(f"workbench/{rel}" for rel in wb_kept)
            return slug, sorted(kept)

    if len(slugs) <= 1:
        return dict(_one(slug) for slug in slugs)
    with ThreadPoolExecutor(max_workers=min(8, len(slugs))) as pool:
        return dict(pool.map(_one, slugs))


def withhold(workbench: Path, nodes: tuple[str, ...]) -> None:
    """Take these nodes' tables and their statistics out of a published workbench: each table is one row that says why."""
    path = workbench / "snapshot.json"
    snapshot = json.loads(path.read_text(encoding="utf-8"))
    entries = snapshot["entries"]
    if missing := [n for n in nodes if f"/nodes/{n}/data" not in entries]:
        raise ValueError(f"No published output to withhold: {', '.join(missing)}")
    table = pa.table({"left_out": [LEFT_OUT]})
    sink = pa.BufferOutputStream()
    with pa.ipc.new_stream(sink, table.schema) as writer:
        writer.write_table(table)
    note = gzip.compress(sink.getvalue().to_pybytes(), mtime=0)
    file = f"data/{hashlib.sha256(note).hexdigest()[:16]}.bin"
    (workbench / file).write_bytes(note)
    gone = set()
    for node in nodes:
        gone |= {entries.pop(key)["file"] for key in [f"/nodes/{node}/data", f"/nodes/{node}/stats"] if key in entries}
        entries[f"/nodes/{node}/data"] = {"file": file, "arrow": True}
    path.write_text(json.dumps(snapshot), encoding="utf-8")
    for name in gone - {entry["file"] for entry in entries.values()}:
        (workbench / name).unlink()


def publish(root: Path, name: str, out: Path) -> None:
    workbench = out / "workbench"
    publish_workbench(root, workbench)
    if nodes := WITHHELD.get(out.name):
        withhold(workbench, nodes)
    entries = json.loads((workbench / "snapshot.json").read_text(encoding="utf-8"))["entries"]
    ws = Workspace(root)
    for view_name in ws.graph.views:
        bundle = entries[f"/views/{view_name}/bundle"]["file"]
        result = json.loads((workbench / bundle).read_text(encoding="utf-8"))
        if not result["ok"] or not result["code"]:
            raise ValueError(f"{view_name}: {result['error']}")

    view = ws.graph.views[name]
    folder = ws.project.view_dir(name)
    code = compile_demo(folder, view.entry, view.files)
    # Keep the original file list for SQL and table discovery. Only the
    # standalone app's entry changes, never the source shown in the workbench.
    with tempfile.NamedTemporaryFile(dir=folder, suffix=".js", delete=False) as js:
        js.write(code.encode("utf-8"))
    try:
        view.entry = Path(js.name).name
        app = publish_view(
            ws, name, out, chrome="none", precompress=False,
            public_url=public_url(out.name),
        )
    finally:
        Path(js.name).unlink()
    print(f"{name}: Rolldown {exuvia_rolldown.rolldown_version()}, {app['js_file']} ({app['js_bytes']} bytes)")
    print(f"Verified workbench bundles: {', '.join(ws.graph.views)}")


if __name__ == "__main__":
    if len(sys.argv) >= 4 and sys.argv[1] == "--carry-forward":
        carried = carry_forward_assets(Path(sys.argv[2]).resolve(), sys.argv[3], sys.argv[4:])
        for slug, files in carried.items():
            if files:
                preview = ", ".join(files[:5]) + (f" (+{len(files) - 5} more)" if len(files) > 5 else "")
                print(f"{slug}: carried forward {len(files)} asset(s): {preview}")
            else:
                print(f"{slug}: no previous assets needed")
    else:
        publish(Path(sys.argv[1]).resolve(), sys.argv[2], Path(sys.argv[3]))
