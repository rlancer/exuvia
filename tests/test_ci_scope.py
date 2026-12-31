"""Tests for CI change scope classification and focused example-view checks (#802)."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest
import yaml

from scripts import ci_scope

REPO = Path(__file__).resolve().parent.parent


def test_isolated_alpaca_view_edit_uses_focused_mode() -> None:
    scope = ci_scope.classify_paths(["examples/alpaca/views/performance/App.tsx"])
    assert scope.mode == "example-view"
    assert scope.examples == ("alpaca",)
    assert scope.views == ("alpaca/performance",)
    assert scope.tests == ("tests/test_alpaca.py",)


def test_isolated_kalshi_view_edit_uses_focused_mode() -> None:
    scope = ci_scope.classify_paths(["examples/kalshi/views/odds/App.tsx"])
    assert scope.mode == "example-view"
    assert scope.examples == ("kalshi",)
    assert scope.views == ("kalshi/odds",)
    assert scope.tests == ("tests/test_example_kalshi.py",)


def test_multiple_mapped_example_views_deduplicate_tests() -> None:
    scope = ci_scope.classify_paths(
        [
            "examples/climate_warming/views/living_planet/App.tsx",
            "examples/climate_warming/views/warming_explorer/styles.css",
            "examples/nyc_taxi/views/taxi_map/App.tsx",
        ]
    )
    assert scope.mode == "example-view"
    assert scope.examples == ("climate_warming", "nyc_taxi")
    assert scope.views == (
        "climate_warming/living_planet",
        "climate_warming/warming_explorer",
        "nyc_taxi/taxi_map",
    )
    assert scope.tests == (
        "tests/test_geo.py",
        "tests/test_view_publish.py::test_every_demo_on_the_site_has_a_card",
    )


def test_docs_and_site_only_paths_use_docs_mode() -> None:
    scope = ci_scope.classify_paths(
        [
            "site/src/pages/index.astro",
            "video/help/kalshi/video.mjs",
            "docs/views.md",
            "README.md",
            ".github/workflows/deploy-site.yml",
        ]
    )
    assert scope.mode == "docs"
    assert scope.views == ()
    assert scope.tests == ()


@pytest.mark.parametrize(
    "paths",
    [
        [],
        ["examples/markets/views/vol_board/App.tsx"],
        ["examples/quakes/views/earthquakes/App.tsx"],
        ["examples/unknown_demo/views/main/App.tsx"],
        ["examples/alpaca/views/performance/App.tsx", "exuvia/server.py"],
        ["examples/alpaca/views/performance/App.tsx", "ui/src/App.tsx"],
        ["examples/alpaca/views/performance/App.tsx", "examples/alpaca/nodes/backtest.py"],
        ["examples/alpaca/views/performance/App.tsx", "tests/test_alpaca.py"],
        ["examples/alpaca/views/performance/App.tsx", "examples/alpaca/README.md"],
        ["examples/alpaca/views/performance/App.tsx", "examples/markets/views/vol_board/App.tsx"],
        ["examples/alpaca/views/nonexistent/App.tsx"],
        ["examples/alpaca/views/performance/../../nodes/backtest.py"],
    ],
)
def test_mixed_shared_or_unknown_changes_retain_full_ci(paths: list[str]) -> None:
    scope = ci_scope.classify_paths(paths)
    assert scope.mode == "full", (paths, scope)


def test_unreleased_package_changes_force_full_ci() -> None:
    scope = ci_scope.classify_paths(
        ["examples/alpaca/views/performance/App.tsx"],
        unreleased_package_changes=["exuvia/views.py"],
    )
    assert scope.mode == "full"
    assert "Unreleased package changes" in scope.reason


def test_classify_cli_writes_github_output_and_handles_invalid_git_range(tmp_path: Path) -> None:
    out = tmp_path / "github_output.txt"
    rc = ci_scope.main(
        [
            "classify",
            "--files",
            "examples/alpaca/views/performance/App.tsx",
            "--github-output",
            str(out),
        ]
    )
    assert rc == 0
    lines = dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines())
    assert lines["mode"] == "example-view"
    assert lines["examples"] == "alpaca"
    assert lines["views"] == "alpaca/performance"
    assert lines["tests"] == "tests/test_alpaca.py"

    # Zero SHA (e.g. initial push) safely falls back to full CI.
    zero_out = tmp_path / "zero_output.txt"
    rc = ci_scope.main(
        [
            "classify",
            "--git-range",
            f"{'0' * 40}..HEAD",
            "--github-output",
            str(zero_out),
        ]
    )
    assert rc == 0
    zero_lines = dict(line.split("=", 1) for line in zero_out.read_text(encoding="utf-8").splitlines())
    assert zero_lines["mode"] == "full"


def test_git_range_and_unreleased_guard_in_temp_repo(tmp_path: Path) -> None:
    def git(*args: str) -> str:
        return subprocess.run(
            ["git", *args],
            cwd=tmp_path,
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()

    git("init", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.com")

    (tmp_path / "exuvia").mkdir()
    (tmp_path / "exuvia" / "mod.py").write_text("x = 1\n", encoding="utf-8")
    view_dir = tmp_path / "examples" / "alpaca" / "views" / "performance"
    view_dir.mkdir(parents=True)
    (view_dir / "view.json").write_text(json.dumps({"title": "Perf", "entry": "App.tsx"}), encoding="utf-8")
    (view_dir / "App.tsx").write_text("export default function App() { return <div/>; }\n", encoding="utf-8")
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_alpaca.py").write_text("def test_ok(): pass\n", encoding="utf-8")

    git("add", ".")
    git("commit", "-m", "initial")
    git("tag", "v0.1.0")
    base = git("rev-parse", "HEAD")

    # Example-view-only commit after a released tag -> focused mode.
    (view_dir / "App.tsx").write_text("export default function App() { return <main/>; }\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "view tweak")
    view_sha = git("rev-parse", "HEAD")

    assert ci_scope.git_range_paths(base, view_sha, repo_root=tmp_path) == [
        "examples/alpaca/views/performance/App.tsx"
    ]
    assert ci_scope.unreleased_package_files(view_sha, repo_root=tmp_path) == []

    # Now add a package commit (simulating an unreleased commit whose CI was cancelled),
    # followed by another example-view-only commit: unreleased guard must force full CI.
    (tmp_path / "exuvia" / "mod.py").write_text("x = 2\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "package change")
    pkg_sha = git("rev-parse", "HEAD")

    (view_dir / "App.tsx").write_text("export default function App() { return <section/>; }\n", encoding="utf-8")
    git("add", ".")
    git("commit", "-m", "second view tweak")
    second_view_sha = git("rev-parse", "HEAD")

    unreleased = ci_scope.unreleased_package_files(second_view_sha, repo_root=tmp_path)
    assert unreleased == ["exuvia/mod.py"]
    ranged = ci_scope.git_range_paths(pkg_sha, second_view_sha, repo_root=tmp_path)
    assert ranged == ["examples/alpaca/views/performance/App.tsx"]
    scope = ci_scope.classify_paths(ranged, repo_root=tmp_path, unreleased_package_changes=unreleased)
    assert scope.mode == "full"


def test_compile_example_views_succeeds_and_catches_errors(tmp_path: Path) -> None:
    lines = ci_scope.compile_example_views(["alpaca/performance"])
    assert len(lines) == 1 and lines[0].startswith("ok: examples/alpaca/views/performance")

    # Broken TSX fails compilation.
    ex_root = tmp_path / "examples" / "demo"
    view_dir = ex_root / "views" / "broken"
    view_dir.mkdir(parents=True)
    (ex_root / "exuvia.json").write_text(json.dumps({"name": "demo"}), encoding="utf-8")
    (view_dir / "view.json").write_text(json.dumps({"title": "Broken", "entry": "App.tsx"}), encoding="utf-8")
    (view_dir / "App.tsx").write_text("export default function App() { const x = ; }\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="Compile failed"):
        ci_scope.compile_example_views(["demo/broken"], repo_root=tmp_path)

    # Missing CSS asset fails compilation.
    (view_dir / "App.tsx").write_text('import "./styles.css";\nexport default () => <div/>;\n', encoding="utf-8")
    (view_dir / "styles.css").write_text('.x { background: url("missing.png"); }\n', encoding="utf-8")
    with pytest.raises(RuntimeError, match="Missing CSS asset"):
        ci_scope.compile_example_views(["demo/broken"], repo_root=tmp_path)


def test_ci_workflow_preserves_required_checks_and_release_package_pathspecs() -> None:
    ci = yaml.safe_load((REPO / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))
    on_cfg = ci[True] if True in ci else ci["on"]
    jobs = ci["jobs"]

    # Branch protection requires both of these exact check names.
    assert jobs["test"]["name"] == "Python tests + UI build"
    assert jobs["container"]["name"] == "Executor image + remote run"

    # Push paths-ignore stays aligned with docs-only scope.
    assert "video/**" in on_cfg["push"]["paths-ignore"]

    # Lint must not share the uv.lock cache key with pytest/ui jobs.
    lint_uv = next(s for s in jobs["lint"]["steps"] if s.get("uses", "").startswith("astral-sh/setup-uv@"))
    assert lint_uv["with"]["enable-cache"] is False

    # Detect code changes runs on both pull_request and push to main.
    assert "if" not in jobs["changes"]
    assert "example-views" in jobs
    assert "example-views" in jobs["test"]["needs"]

    # Release package pathspecs stay aligned between scripts/ci_scope.py and release.yml.
    release_text = (REPO / ".github" / "workflows" / "release.yml").read_text(encoding="utf-8")
    for spec in ci_scope.PACKAGE_PATHSPECS:
        assert spec in release_text, spec


@pytest.mark.parametrize(
    ("paths", "expected"),
    [
        (["docs/views.md", "README.md", "site/public/og/demo.png", "examples/slopdex/views/a/styles.css"], ()),
        (["examples/slopdex/views/this_year_in_slop/App.tsx", "examples/slopdex/views/this_year_in_slop/styles.css"], ("javascript-typescript",)),
        (["site/src/pages/index.astro"], ("javascript-typescript",)),
        (["ui/package.json", "ui/bun.lock"], ("javascript-typescript",)),
        (["exuvia/server.py", "tests/test_server.py"], ("python",)),
        (["pyproject.toml"], ("python",)),
        (["crates/exuvia-rolldown/src/lib.rs"], ("rust",)),
        (["crates/exuvia-rolldown/Cargo.toml"], ("rust",)),
        (["crates/exuvia-rolldown/README.md"], ()),
        (["crates/exuvia-rolldown/tests/test_exuvia_rolldown.py"], ("python",)),
        ([".github/workflows/ci.yml"], ("actions",)),
        (
            ["exuvia/server.py", "ui/src/App.tsx", ".github/workflows/codeql.yml"],
            ("actions", "javascript-typescript", "python"),
        ),
        (
            ["crates/exuvia-rolldown/Cargo.lock", "exuvia/views.py", "site/src/lib/examples.ts", ".github/workflows/publish-rolldown.yml"],
            ("actions", "javascript-typescript", "python", "rust"),
        ),
    ],
)
def test_codeql_language_classification(paths: list[str], expected: tuple[str, ...]) -> None:
    scope = ci_scope.classify_codeql_paths(paths)
    assert scope.languages == expected


def test_codeql_cli_outputs_and_fallbacks(tmp_path: Path) -> None:
    # Scoped file list skips untouched languages (including rust).
    out = tmp_path / "out_ts.txt"
    rc = ci_scope.main(
        [
            "codeql",
            "--files",
            "examples/slopdex/views/this_year_in_slop/App.tsx",
            "examples/slopdex/views/this_year_in_slop/styles.css",
            "--github-output",
            str(out),
        ]
    )
    assert rc == 0
    lines = dict(line.split("=", 1) for line in out.read_text(encoding="utf-8").splitlines())
    assert json.loads(lines["languages"]) == ["javascript-typescript"]
    assert lines["has_languages"] == "true"

    # Docs-only change skips CodeQL completely.
    docs_out = tmp_path / "out_docs.txt"
    rc = ci_scope.main(["codeql", "--files", "docs/views.md", "--github-output", str(docs_out)])
    assert rc == 0
    docs_lines = dict(line.split("=", 1) for line in docs_out.read_text(encoding="utf-8").splitlines())
    assert json.loads(docs_lines["languages"]) == []
    assert docs_lines["has_languages"] == "false"

    # Zero SHA / unresolvable git range falls back safely to all languages.
    zero_out = tmp_path / "out_zero.txt"
    rc = ci_scope.main(["codeql", "--git-range", f"{'0' * 40}..HEAD", "--github-output", str(zero_out)])
    assert rc == 0
    zero_lines = dict(line.split("=", 1) for line in zero_out.read_text(encoding="utf-8").splitlines())
    assert json.loads(zero_lines["languages"]) == list(ci_scope.CODEQL_LANGUAGES)
    assert zero_lines["has_languages"] == "true"

    # --all and --languages work for schedule / workflow_dispatch.
    all_out = tmp_path / "out_all.txt"
    assert ci_scope.main(["codeql", "--all", "--github-output", str(all_out)]) == 0
    all_lines = dict(line.split("=", 1) for line in all_out.read_text(encoding="utf-8").splitlines())
    assert json.loads(all_lines["languages"]) == list(ci_scope.CODEQL_LANGUAGES)

    subset_out = tmp_path / "out_subset.txt"
    assert ci_scope.main(["codeql", "--languages", "rust, python", "--github-output", str(subset_out)]) == 0
    subset_lines = dict(line.split("=", 1) for line in subset_out.read_text(encoding="utf-8").splitlines())
    assert json.loads(subset_lines["languages"]) == ["python", "rust"]

    assert ci_scope.main(["codeql", "--languages", "cobol"]) == 2


def test_codeql_workflow_structure() -> None:
    wf_path = REPO / ".github" / "workflows" / "codeql.yml"
    wf = yaml.safe_load(wf_path.read_text(encoding="utf-8"))
    on_cfg = wf[True] if True in wf else wf["on"]

    assert "pull_request" in on_cfg
    assert "push" in on_cfg
    assert "schedule" in on_cfg
    assert "workflow_dispatch" in on_cfg

    jobs = wf["jobs"]
    assert "changes" in jobs and "analyze" in jobs
    assert jobs["analyze"]["needs"] == "changes"
    assert jobs["analyze"]["permissions"]["security-events"] == "write"

    # Every action step uses a 40-char pinned commit SHA.
    for job in jobs.values():
        for step in job["steps"]:
            uses = step.get("uses")
            if uses:
                _, ref = uses.split("@", 1)
                assert len(ref) == 40 and all(c in "0123456789abcdef" for c in ref), uses

    # `0` is falsy in GitHub Actions expressions (`cond && 0 || 1` is always `1`),
    # so the truthy branch must be `1` for non-push events and `0` after `||`.
    checkout = jobs["changes"]["steps"][0]
    assert checkout["with"]["fetch-depth"] == "${{ github.event_name != 'push' && 1 || 0 }}"

