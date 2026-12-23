"""Tests for exuvia_rolldown (runs in CI on every platform wheel)."""

from __future__ import annotations

import concurrent.futures
import json
import shutil
import subprocess

import pytest

import exuvia_rolldown

BUILTINS = [
    "react",
    "react/jsx-runtime",
    "react-dom",
    "react-dom/client",
    "apache-arrow",
    "vega-embed",
    "exuvia",
]

NODE = shutil.which("node")


def _run_node_cjs(code: str, check_js: str, extra_modules: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    assert NODE is not None
    extra_modules = extra_modules or {}
    harness = f"""
function esm(ns, def = ns) {{ return {{ ...ns, __esModule: true, default: def }}; }}
const React = {{
  createElement: (t, p, ...c) => ({{ t, p, c }}),
  useState: (v) => [v, () => {{}}],
  Fragment: "Fragment",
}};
const jsxRuntime = {{
  jsx: (t, p) => ({{ t, p }}),
  jsxs: (t, p) => ({{ t, p }}),
  Fragment: "Fragment",
}};
const vegaFn = Object.assign((el, spec) => ({{ el, spec }}), {{ embed: (el, spec) => ({{ el, spec }}) }});
const BUILTINS = {{
  react: esm(React, React),
  "react/jsx-runtime": esm(jsxRuntime),
  "react-dom": esm({{ createPortal: () => null }}, {{ createPortal: () => null }}),
  "react-dom/client": esm({{ createRoot: () => ({{ render: () => {{}} }}) }}),
  "apache-arrow": esm({{ tableFromIPC: () => "arrow" }}),
  "vega-embed": esm({{ ...vegaFn, embed: vegaFn }}, vegaFn),
  exuvia: esm({{ useTable: (n) => ({{ node: n }}) }}),
}};
const EXTRA = {json.dumps(extra_modules)};
const cache = new Map();
const req = (spec) => {{
  if (Object.prototype.hasOwnProperty.call(BUILTINS, spec)) return BUILTINS[spec];
  if (Object.prototype.hasOwnProperty.call(EXTRA, spec)) {{
    if (!cache.has(spec)) {{
      const m = {{ exports: {{}} }};
      cache.set(spec, m);
      new Function("require", "module", "exports", EXTRA[spec])(req, m, m.exports);
    }}
    return cache.get(spec).exports;
  }}
  throw new Error("Unexpected require: " + spec);
}};
const mod = {{ exports: {{}} }};
let offset = 0;
try {{ new Function('throw new Error("probe");\\n//# sourceURL=view:///__probe__')(); }}
catch (e) {{ const m = /__probe__:(\\d+)/.exec(e.stack || ''); if (m) offset = Number(m[1]) - 1; }}
const fn = new Function("require", "module", "exports", {json.dumps(code)} + "\\n//# sourceURL=view:///__bundle__.js");
fn(req, mod, mod.exports);
{check_js}
"""
    return subprocess.run([NODE, "-e", harness], capture_output=True, text=True, check=False)


def test_versions():
    assert exuvia_rolldown.version() == "0.1.0"
    assert exuvia_rolldown.rolldown_version() == "1.5.1"


def test_bundle_full_view_graph():
    res = exuvia_rolldown.bundle_view(
        entry="App.tsx",
        files={
            "App.tsx": (
                'import "./style.css";\n'
                'import data from "./data.json";\n'
                'import icon from "./icon.svg";\n'
                'import earth from "./img/earth.png";\n'
                'import { label } from "./lib";\n'
                'import { double } from "fake-pkg";\n'
                'import { useTable } from "exuvia";\n'
                'export default function App() {\n'
                '  const t = useTable("prices");\n'
                '  return <b>{label(double(data.a))}:{t.node}</b>;\n'
                '}\n'
                'export const meta = { icon, earth };\n'
            ),
            "lib/format.ts": "export const label = (n: number): string => `#${n}`;\n",
            "lib/index.ts": 'export * from "./format";\n',
            "style.css": "b { color: red; }\n",
            "data.json": '{"a": 21}',
            "icon.svg": "<svg/>",
            "img/earth.png": "data:image/png;base64,AAAA",
        },
        builtins=BUILTINS,
        npm_entries={"fake-pkg": "/fake-pkg@1.0.0/index.mjs"},
        npm_modules={
            "/fake-pkg@1.0.0/index.mjs": 'import { add } from "./math.mjs"; export const double = (x) => add(x, x);\n',
            "/fake-pkg@1.0.0/math.mjs": "export const add = (a, b) => a + b;\n",
        },
    )
    assert res["ok"], res["errors"]
    assert res["css"] == [{"path": "style.css", "source": "b { color: red; }\n"}]
    assert "sourceMappingURL=" not in res["code"]
    assert res["line_map"]
    if NODE:
        p = _run_node_cjs(res["code"], "console.log(JSON.stringify({ el: mod.exports.default(), meta: mod.exports.meta }));")
        assert p.returncode == 0, p.stderr
        out = json.loads(p.stdout)
        assert out["el"]["p"]["children"] == ["#42", ":", "prices"]
        assert out["meta"]["icon"] == "data:image/svg+xml;charset=utf-8,%3Csvg%2F%3E"
        assert out["meta"]["earth"] == "data:image/png;base64,AAAA"


def test_default_only_export_sets_exports_default():
    res = exuvia_rolldown.bundle_view(
        entry="App.tsx",
        files={"App.tsx": "export default function App() { return <span>ok</span>; }\n"},
        builtins=BUILTINS,
    )
    assert res["ok"], res["errors"]
    if NODE:
        p = _run_node_cjs(res["code"], "console.log(JSON.stringify(mod.exports.default()));")
        assert p.returncode == 0, p.stderr
        assert json.loads(p.stdout) == {"t": "span", "p": {"children": "ok"}}


def test_cyclic_imports_and_dynamic_import_inlined():
    res = exuvia_rolldown.bundle_view(
        entry="a.ts",
        files={
            "a.ts": 'import { b } from "./b";\nexport const a = 1;\nexport const fromB = () => b;\nexport async function lazy() { return (await import("./c")).c; }\n',
            "b.ts": 'import { a } from "./a";\nexport const b = 2;\nexport const fromA = () => a;\n',
            "c.ts": "export const c = 99;\n",
        },
        builtins=BUILTINS,
    )
    assert res["ok"], res["errors"]
    if NODE:
        p = _run_node_cjs(res["code"], "mod.exports.lazy().then(c => console.log(JSON.stringify([mod.exports.fromB(), c])));")
        assert p.returncode == 0, p.stderr
        assert json.loads(p.stdout) == [2, 99]


def test_syntax_error_reports_file_and_line():
    res = exuvia_rolldown.bundle_view(
        entry="App.tsx",
        files={"App.tsx": "export default function App() {\n  return <div>\n    <b>unclosed\n  </div>;\n}\n"},
        builtins=BUILTINS,
    )
    assert not res["ok"]
    assert res["errors"]
    err = res["errors"][0]
    assert err["file"] == "App.tsx"
    assert err["line"] == 4


@pytest.mark.parametrize(
    ("bad_src", "expected_substr"),
    [
        ('import x from "../secret.ts"; export default x;', "../secret.ts"),
        ('import x from "./missing"; export default x;', "./missing"),
        ('import x from "lodash"; export default x;', "lodash"),
        ('import fs from "node:fs"; export default fs;', "node:"),
        ('import x from "react/secret"; export default x;', "react/secret"),
    ],
)
def test_confinement_and_missing_imports(bad_src: str, expected_substr: str):
    res = exuvia_rolldown.bundle_view(
        entry="B.tsx",
        files={"B.tsx": bad_src},
        builtins=BUILTINS,
    )
    assert not res["ok"]
    assert res["errors"]
    err = res["errors"][0]
    assert err["file"] == "B.tsx"
    assert expected_substr in err["message"]


def test_line_map_skips_npm_frames_and_maps_view_lines():
    res = exuvia_rolldown.bundle_view(
        entry="App.tsx",
        files={
            "App.tsx": (
                'import { rate } from "./lib/rate";\n'
                'import { boom } from "bad-pkg";\n'
                "interface Row {\n  n: number;\n}\n"
                "export function viaHelper(r: Row) {\n  return rate(r.n);\n}\n"
                "export function viaNpm() {\n  return boom();\n}\n"
            ),
            "lib/rate.ts": (
                "export function rate(n: number): number {\n"
                "  const o = undefined as unknown as { k: number };\n"
                "  return o.k * n;\n"
                "}\n"
            ),
        },
        builtins=BUILTINS,
        npm_entries={"bad-pkg": "/bad-pkg@1/index.mjs"},
        npm_modules={"/bad-pkg@1/index.mjs": 'export function boom() {\n  throw new Error("boom");\n}\n'},
        sourcemap=True,
    )
    assert res["ok"], res["errors"]
    assert all("npm:" not in v[0] for v in res["line_map"].values())
    if NODE:
        p = _run_node_cjs(
            res["code"],
            f"""
const LM = {json.dumps(res["line_map"])};
function firstView(fn) {{
  try {{ fn(); }} catch (e) {{
    for (const m of e.stack.matchAll(/__bundle__\\.js:(\\d+):(\\d+)/g)) {{
      const hit = LM[String(Number(m[1]) - offset)];
      if (hit) return hit;
    }}
  }}
  return null;
}}
console.log(JSON.stringify({{
  helper: firstView(() => mod.exports.viaHelper({{ n: 2 }})),
  npm: firstView(() => mod.exports.viaNpm()),
}}));
""",
        )
        assert p.returncode == 0, p.stderr
        assert json.loads(p.stdout) == {"helper": ["lib/rate.ts", 3], "npm": ["App.tsx", 10]}


def test_two_tier_npm_package_precompilation_preserves_default_and_named():
    npm_modules = {
        "/demo@1.0.0/entry.mjs": 'export * from "./impl.mjs"; export { default } from "./impl.mjs";\n',
        "/demo@1.0.0/impl.mjs": 'import * as React from "react";\nexport const named = (x) => x + 1;\nexport default { kind: "demo", hasReact: typeof React.createElement === "function" };\n',
    }
    pkg_res = exuvia_rolldown.bundle_npm_package(
        entry_id="/demo@1.0.0/entry.mjs",
        npm_modules=npm_modules,
        builtins=BUILTINS,
    )
    assert pkg_res["ok"], pkg_res["errors"]

    view_res = exuvia_rolldown.bundle_view(
        entry="App.tsx",
        files={"App.tsx": 'import def, { named } from "demo";\nexport default () => ({ def, n: named(41) });\n'},
        builtins=[*BUILTINS, "demo"],
    )
    assert view_res["ok"], view_res["errors"]
    if NODE:
        p = _run_node_cjs(
            view_res["code"],
            "console.log(JSON.stringify(mod.exports.default()));",
            extra_modules={"demo": pkg_res["code"]},
        )
        assert p.returncode == 0, p.stderr
        assert json.loads(p.stdout) == {"def": {"kind": "demo", "hasReact": True}, "n": 42}


def test_aliases_asset_urls_and_define():
    res = exuvia_rolldown.bundle_view(
        entry="entry.tsx",
        files={
            "entry.tsx": 'import View from "__view__";\nexport default () => [View(), process.env.NODE_ENV, import.meta.url];\n',
            "view/App.tsx": 'import logo from "./logo.png";\nexport default () => logo;\n',
            "view/logo.png": "data:image/png;base64,IGNORED",
        },
        builtins=BUILTINS,
        aliases={"__view__": "view/App.tsx"},
        asset_urls={"view/logo.png": "./assets/logo.deadbeef.png"},
        define={
            "process.env.NODE_ENV": '"production"',
            "import.meta.url": '"https://cdn.invalid/entry.tsx"',
        },
    )
    assert res["ok"], res["errors"]
    if NODE:
        p = _run_node_cjs(res["code"], "console.log(JSON.stringify(mod.exports.default()));")
        assert p.returncode == 0, p.stderr
        assert json.loads(p.stdout) == [
            "./assets/logo.deadbeef.png",
            "production",
            "https://cdn.invalid/entry.tsx",
        ]


def test_concurrent_bundling():
    def one(i: int) -> bool:
        res = exuvia_rolldown.bundle_view(
            entry="App.tsx",
            files={"App.tsx": f"export default () => <div>{i}</div>;\n"},
            builtins=BUILTINS,
        )
        return res["ok"] and f"{i}" in res["code"]

    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as ex:
        assert all(ex.map(one, range(64)))
