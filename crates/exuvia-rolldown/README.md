# exuvia-rolldown

In-process [Rolldown](https://rolldown.rs) bundler bindings for Python (PyO3 `abi3-py311`), built for [Exuvia](https://github.com/rlancer/exuvia) views.

Bundles TypeScript, TSX, JSX, JavaScript, JSON, SVG, CSS, and esm.sh npm modules completely in memory — zero Node.js, zero subprocesses, and zero OS filesystem reads during bundling.

## Usage

```python
import exuvia_rolldown

res = exuvia_rolldown.bundle_view(
    entry="App.tsx",
    files={
        "App.tsx": 'import { label } from "./lib";\nexport default () => <b>{label(1)}</b>;\n',
        "lib/index.ts": "export const label = (n: number) => `#${n}`;\n",
    },
    builtins=["react", "react/jsx-runtime", "exuvia"],
)
assert res["ok"]
print(res["code"])
```

## Development

```bash
cd crates/exuvia-rolldown
uvx maturin build --release
uv run --with pytest pytest tests/
```

## Versioning & Release

`exuvia-rolldown` is published as a companion package from `rlancer/exuvia` via `.github/workflows/publish-rolldown.yml` on `rolldown-v*` git tags (for example `rolldown-v0.1.0`). The pinned Rolldown crate version is reported by `exuvia_rolldown.rolldown_version()`.
