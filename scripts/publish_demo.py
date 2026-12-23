"""Build one Cloudflare demo and its read-only workbench from a finished run."""

import json
import os
import sys
import tempfile
from pathlib import Path

import exuvia_rolldown

from exuvia.project import is_asset
from exuvia.view_bundle import RUNTIME_BUILTINS
from exuvia.view_publish import publish_view
from exuvia.workbench_publish import publish_workbench
from exuvia.workspace import Workspace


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


def public_url(slug: str) -> str | None:
    site = os.environ.get("SITE_URL")
    return f"{site}/demos/{slug}/" if site else None


def publish(root: Path, name: str, out: Path) -> None:
    workbench = out / "workbench"
    publish_workbench(root, workbench)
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
    publish(Path(sys.argv[1]).resolve(), sys.argv[2], Path(sys.argv[3]))
