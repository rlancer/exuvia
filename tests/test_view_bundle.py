"""Server-side Rolldown view bundling (exuvia/view_bundle.py), route, timeline
snapshot compilation, and immediate agent compile feedback."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

from fastapi.testclient import TestClient

from exuvia import npm
from exuvia.agent import Agent
from exuvia.npm import QUERY, Npm
from exuvia.server import create_app
from exuvia.view_bundle import bundle_view_sources, check_view_compile, inline_css_urls
from exuvia.workspace import Workspace


def _make_project(tmp_path: Path, *, deps: dict[str, str] | None = None) -> Path:
    root = tmp_path / "proj"
    (root / "nodes").mkdir(parents=True)
    (root / "views" / "board").mkdir(parents=True)
    (root / "exuvia.json").write_text(json.dumps({"name": "Bundle Test"}), encoding="utf-8")
    (root / "views" / "board" / "view.json").write_text(
        json.dumps({"title": "Board", "entry": "App.tsx", "reads": []}),
        encoding="utf-8",
    )
    (root / "views" / "board" / "App.tsx").write_text(
        "import { label } from './lib';\n"
        "import './style.css';\n"
        "export default function App() { return <div>{label}</div>; }\n",
        encoding="utf-8",
    )
    (root / "views" / "board" / "lib" / "index.ts").parent.mkdir(parents=True)
    (root / "views" / "board" / "lib" / "index.ts").write_text(
        "export const label: string = 'hello';\n",
        encoding="utf-8",
    )
    (root / "views" / "board" / "style.css").write_text(
        "div { color: red; }\n",
        encoding="utf-8",
    )
    if deps is not None:
        (root / "package.json").write_text(
            json.dumps({"name": "p", "dependencies": deps}),
            encoding="utf-8",
        )
    return root


def test_inline_css_urls_handles_assets_svg_relative_comments_and_missing():
    files = {
        "styles/app.css": "",
        "jost.woff2": "data:font/woff2;base64,AAAA",
        "icons/pin.svg": "<svg><circle/></svg>",
    }
    css = (
        "/* url(ignored.png) */\n"
        "@font-face { src: url('../jost.woff2?v=1#hash'); }\n"
        ".pin { background: url(../icons/pin.svg); }\n"
        ".ext { background: url(https://example.com/a.png), url(data:image/png;base64,AA), url(#grad); }\n"
        ".gone { background: url(missing.png); }\n"
    )
    out, warnings = inline_css_urls("styles/app.css", css, files)
    assert "/* url(ignored.png) */" in out
    assert 'url("data:font/woff2;base64,AAAA")' in out
    assert 'url("data:image/svg+xml;charset=utf-8,%3Csvg%3E%3Ccircle%2F%3E%3C%2Fsvg%3E")' in out
    assert "url(https://example.com/a.png)" in out
    assert "url(data:image/png;base64,AA)" in out
    assert "url(#grad)" in out
    assert warnings == ['url("missing.png") in styles/app.css names no picture or font of this view.']


def test_bundle_view_sources_multifile_assets_cycles_dynamic_and_linemap():
    files = {
        "App.tsx": (
            'import "./styles/main.css";\n'
            'import cfg from "./cfg.json";\n'
            'import logo from "./logo.svg";\n'
            'import pic from "./pic.png";\n'
            'import { a } from "./a";\n'
            'export async function loadSub() { return import("./sub"); }\n'
            'export default function App() { return <div>{cfg.title}-{a}-{logo}-{pic}</div>; }\n'
        ),
        "styles/main.css": '@font-face { src: url("../font.woff2"); }\n.miss { background: url("nope.png"); }\n',
        "font.woff2": "data:font/woff2;base64,BBBB",
        "cfg.json": '{"title": "Markets"}',
        "logo.svg": "<svg/>",
        "pic.png": "data:image/png;base64,CCCC",
        "a.ts": 'import { b } from "./b"; export const a = b + 1;\n',
        "b.ts": 'import { a } from "./a"; export const b = typeof a === "undefined" ? 1 : 2;\n',
        "sub.ts": "export const sub = 42;\n",
    }
    res = bundle_view_sources("App.tsx", files)
    assert res["ok"] is True
    assert res["error"] is None
    assert "exports.default" in res["code"]
    assert "sourceMappingURL" not in res["code"]
    assert len(res["css"]) == 1
    assert res["css"][0]["path"] == "styles/main.css"
    assert 'url("data:font/woff2;base64,BBBB")' in res["css"][0]["source"]
    assert res["css_warnings"] == ['url("nope.png") in styles/main.css names no picture or font of this view.']
    assert any(v[0] == "App.tsx" for v in res["line_map"].values())


def test_bundle_view_sources_diagnostics_and_confinement():
    # Syntax error reports view file and line.
    bad_syntax = bundle_view_sources("App.tsx", {"App.tsx": "export default function App() {\n  const x = ;\n}\n"})
    assert bad_syntax["ok"] is False
    assert bad_syntax["error"]["file"] == "App.tsx"
    assert bad_syntax["error"]["line"] == 2

    # Missing relative import.
    missing_rel = bundle_view_sources("App.tsx", {"App.tsx": 'import "./nope";\nexport default () => null;\n'})
    assert missing_rel["ok"] is False
    assert missing_rel["error"]["file"] == "App.tsx"
    assert "./nope" in missing_rel["error"]["message"]

    # Path escape outside view folder is rejected.
    escape = bundle_view_sources("App.tsx", {"App.tsx": 'import "../../secret";\nexport default () => null;\n'})
    assert escape["ok"] is False
    assert "../../secret" in escape["error"]["message"]

    # Undeclared npm package error matches ui/src/views/files.ts missingNpmPackage().
    missing_pkg = bundle_view_sources(
        "App.tsx",
        {"App.tsx": 'import { x } from "@scope/thing/sub";\nexport default () => x;\n'},
    )
    assert missing_pkg["ok"] is False
    assert missing_pkg["error"]["message"].startswith(
        'Cannot import "@scope/thing/sub": @scope/thing is not in the project\'s package.json.'
    )

    # Builtin subpath and node: scheme never suggest adding an npm package.
    for spec in ("react/jsx-dev-runtime", "node:fs"):
        bad_spec = bundle_view_sources("App.tsx", {"App.tsx": f'import x from "{spec}";\nexport default () => x;\n'})
        assert bad_spec["ok"] is False
        assert f'Cannot import "{spec}"' in bad_spec["error"]["message"]
        assert "package.json" not in bad_spec["error"]["message"]

    # Declared package with CDN error surfaces the CDN error.
    cdn_err = bundle_view_sources(
        "App.tsx",
        {"App.tsx": 'import x from "broken";\nexport default () => x;\n'},
        packages={
            "declared": ["broken"],
            "entries": {},
            "modules": {},
            "errors": {"broken": "broken could not be loaded from https://esm.sh: 404 Not Found"},
        },
    )
    assert cdn_err["ok"] is False
    assert "404 Not Found" in cdn_err["error"]["message"]


def test_two_tier_npm_precompilation_and_disk_cache(tmp_path, monkeypatch):
    stub = f"/chartlib@1.2.3?{QUERY}"
    bundle = "/chartlib@1.2.3/X-ZXh0/es2022/chartlib.bundle.mjs"
    helper = "/chartlib@1.2.3/X-ZXh0/es2022/helper.mjs"
    css_id = "/chartlib@1.2.3/dist/chart.css"
    cdn_files = {
        stub: f'export * from "{bundle}";\nexport {{ default }} from "{bundle}";\n',
        bundle: (
            'import { useState } from "react";\n'
            'import { twice } from "./helper.mjs";\n'
            "export function Chart() { return useState(twice(2)); }\n"
            "export default 7;\n"
        ),
        helper: "export const twice = (n) => n * 2;\n",
        css_id: ".chart { color: blue; }\n",
    }

    def fake_fetch(url: str) -> tuple[str, dict[str, str]]:
        path = url[len(npm.CDN):]
        return cdn_files[path], {}

    monkeypatch.setattr(npm, "_fetch", fake_fetch)
    root = _make_project(tmp_path, deps={"chartlib": "1.2.3"})
    npm_mgr = Npm(root)
    files = {
        "App.tsx": (
            'import "chartlib/dist/chart.css";\n'
            'import seven, { Chart } from "chartlib";\n'
            "export default function App() { return <div>{seven}-{Chart()}</div>; }\n"
        ),
    }
    pkgs = npm_mgr.modules({"chartlib", "chartlib/dist/chart.css"})
    res1 = bundle_view_sources("App.tsx", files, packages=pkgs, npm=npm_mgr)
    assert res1["ok"] is True
    assert "chartlib" in res1["npm"]
    assert "exports.default" in res1["npm"]["chartlib"]
    assert "Chart" in res1["npm"]["chartlib"]
    assert any(c["path"] == css_id and ".chart" in c["source"] for c in res1["css"])

    compiled_dir = npm_mgr.store / "compiled"
    cached_files = list(compiled_dir.glob("*.json"))
    assert len(cached_files) == 1

    # Second bundle hits the disk cache without re-running bundle_npm_package.
    import exuvia_rolldown

    calls = 0
    orig = exuvia_rolldown.bundle_npm_package

    def counting_bundle(*args, **kwargs):
        nonlocal calls
        calls += 1
        return orig(*args, **kwargs)

    monkeypatch.setattr(exuvia_rolldown, "bundle_npm_package", counting_bundle)
    res2 = bundle_view_sources("App.tsx", files, packages=pkgs, npm=npm_mgr)
    assert res2["ok"] is True
    assert res2["npm"] == res1["npm"]
    assert calls == 0


def test_bundle_route_skips_cache_on_transient_cdn_errors(tmp_path, monkeypatch):
    root = _make_project(tmp_path, deps={"chartlib": "1.2.3"})
    (root / "views" / "board" / "App.tsx").write_text(
        'import { Chart } from "chartlib";\nexport default Chart;\n',
        encoding="utf-8",
    )
    stub = f"/chartlib@1.2.3?{QUERY}"
    down = True

    def flaky_fetch(url: str) -> tuple[str, dict[str, str]]:
        if down:
            raise npm.NpmError(f"could not reach {npm.CDN}: down")
        if url.endswith(stub):
            return "export function Chart() { return null; }\n", {}
        raise npm.NpmError("404")

    monkeypatch.setattr(npm, "_fetch", flaky_fetch)
    with TestClient(create_app(root)) as client:
        r1 = client.get("/api/views/board/bundle")
        assert r1.status_code == 200
        assert r1.json()["ok"] is False
        assert "down" in r1.json()["error"]["message"]

        # Once the CDN recovers, a retry succeeds (transient failure was not cached).
        down = False
        r2 = client.get("/api/views/board/bundle")
        assert r2.status_code == 200
        assert r2.json()["ok"] is True
        assert "chartlib" in r2.json()["npm"]


def test_check_view_compile_and_agent_fast_compile_error(tmp_path):
    root = _make_project(tmp_path, deps={"recharts": "2.15.0"})
    # Declared package is treated as external offline (no network).
    assert (
        check_view_compile(
            "App.tsx",
            {"App.tsx": 'import { LineChart } from "recharts";\nexport default () => <LineChart />;\n'},
            declared=["recharts"],
        )
        is None
    )
    err = check_view_compile("App.tsx", {"App.tsx": "export default function App() { const x = ; }\n"})
    assert err is not None and err["file"] == "App.tsx"

    ws = Workspace(root)
    agent = Agent(ws)
    asyncio.run(agent._view_tool("read_view", {"name": "board"}, "http://test"))
    ok, text, _ = asyncio.run(
        agent._view_tool(
            "write_view_file",
            {"name": "board", "path": "App.tsx", "source": "export default function App() { const x = ; }\n"},
            "http://test",
        )
    )
    assert ok is True
    payload = json.loads(text)
    assert payload["compile_error"]["file"] == "App.tsx"
    assert payload["compile_error"]["line"] == 1

    ok2, text2, _ = asyncio.run(
        agent._view_tool(
            "write_view_file",
            {"name": "board", "path": "App.tsx", "source": "export default function App() { return <div>ok</div>; }\n"},
            "http://test",
        )
    )
    assert ok2 is True
    payload2 = json.loads(text2)
    assert "compile_error" not in payload2
