"""Classify repository changes for CI and run focused example-view checks.

Used by ``.github/workflows/ci.yml`` (on both pull requests and pushes to
``main``) and locally by contributors/agents to keep isolated example-view
edits fast without weakening CI for shared code, mixed changes, unknown
examples, or unreleased package changes.

Subcommands:
    python3 scripts/ci_scope.py classify ...   # stdlib only; no venv needed
    python3 scripts/ci_scope.py codeql ...     # stdlib only; no venv needed
    uv run python scripts/ci_scope.py compile <example/view> [...]
    uv run python scripts/ci_scope.py check [--base origin/main]
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

REPO = Path(__file__).resolve().parent.parent

# Must stay aligned with .github/workflows/release.yml so a push to main
# with unreleased package changes never takes the fast path before tagging.
PACKAGE_PATHSPECS: tuple[str, ...] = (
    "exuvia",
    "ui",
    "pyproject.toml",
    "uv.lock",
    "Dockerfile",
    ".dockerignore",
    "LICENSE",
    ":!ui/**/*.test.*",
    ":!ui/**/__tests__/**",
)

# Examples whose view-only edits have known, self-contained test coverage.
# Examples without a mapping (such as markets, quakes, or newly added ones)
# fall back to full CI.
EXAMPLE_VIEW_TESTS: dict[str, tuple[str, ...]] = {
    "alpaca": ("tests/test_alpaca.py",),
    "climate_warming": (
        "tests/test_geo.py",
        "tests/test_view_publish.py::test_every_demo_on_the_site_has_a_card",
    ),
    "inflation_forecast": (
        "tests/test_example_inflation_forecast.py",
        "tests/test_view_publish.py::test_every_demo_on_the_site_has_a_card",
    ),
    "kalshi": ("tests/test_example_kalshi.py",),
    "nyc_taxi": (
        "tests/test_geo.py",
        "tests/test_view_publish.py::test_every_demo_on_the_site_has_a_card",
    ),
    "privacy_laws": (
        "tests/test_example_privacy_laws.py",
        "tests/test_view_publish.py::test_every_demo_on_the_site_has_a_card",
    ),
    "satellites": (
        "tests/test_example_satellites.py",
        "tests/test_view_publish.py::test_every_demo_on_the_site_has_a_card",
    ),
    "sec_research": ("tests/test_example_sec_research.py",),
    "slopdex": (
        "tests/test_example_slopdex.py",
        "tests/test_view_publish.py::test_every_demo_on_the_site_has_a_card",
    ),
    "world_soccer": (
        "tests/test_example_soccer.py",
        "tests/test_view_publish.py::test_every_demo_on_the_site_has_a_card",
    ),
}

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
_ZERO_SHA = "0" * 40


CODEQL_LANGUAGES: tuple[str, ...] = (
    "actions",
    "javascript-typescript",
    "python",
    "rust",
)

_JS_TS_SUFFIXES: tuple[str, ...] = (
    ".js",
    ".jsx",
    ".mjs",
    ".cjs",
    ".ts",
    ".tsx",
    ".mts",
    ".cts",
    ".astro",
    ".html",
    ".htm",
    ".vue",
    ".svelte",
)
_JS_TS_FILENAMES: frozenset[str] = frozenset(
    {
        "package.json",
        "package-lock.json",
        "bun.lock",
        "bun.lockb",
        "pnpm-lock.yaml",
        "yarn.lock",
        "tsconfig.json",
        "jsconfig.json",
    }
)
_PYTHON_SUFFIXES: tuple[str, ...] = (".py", ".pyi", ".pyw")
_PYTHON_FILENAMES: frozenset[str] = frozenset({"pyproject.toml", "uv.lock", "setup.py", "setup.cfg"})
_RUST_FILENAMES: frozenset[str] = frozenset({"cargo.toml", "cargo.lock", "rust-toolchain", "rust-toolchain.toml"})


@dataclass(frozen=True)
class Scope:
    mode: Literal["full", "docs", "example-view"]
    examples: tuple[str, ...] = ()
    views: tuple[str, ...] = ()
    tests: tuple[str, ...] = ()
    reason: str = ""


@dataclass(frozen=True)
class CodeqlScope:
    languages: tuple[str, ...] = ()
    reason: str = ""


def _normalize_path(path: str) -> str:
    norm = path.strip().replace("\\", "/")
    while norm.startswith("./"):
        norm = norm[2:]
    return norm


def codeql_languages_for_path(path: str) -> tuple[str, ...]:
    """Return the CodeQL languages relevant to a single repository path."""
    norm = _normalize_path(path)
    if not norm:
        return ()
    lower = norm.lower()
    name = lower.rsplit("/", 1)[-1]
    langs: list[str] = []

    if (lower.startswith(".github/workflows/") and lower.endswith((".yml", ".yaml"))) or lower.startswith(
        ".github/actions/"
    ):
        langs.append("actions")

    if (
        lower.endswith(_JS_TS_SUFFIXES)
        or name in _JS_TS_FILENAMES
        or (name.startswith(("tsconfig.", "jsconfig.")) and name.endswith(".json"))
    ):
        langs.append("javascript-typescript")

    if (
        lower.endswith(_PYTHON_SUFFIXES)
        or name in _PYTHON_FILENAMES
        or (name.startswith("requirements") and name.endswith(".txt"))
    ):
        langs.append("python")

    if lower.endswith(".rs") or name in _RUST_FILENAMES or lower.startswith(".cargo/") or "/.cargo/" in lower:
        langs.append("rust")

    return tuple(langs)


def classify_codeql_paths(paths: Iterable[str]) -> CodeqlScope:
    """Return the CodeQL languages touched by ``paths``."""
    cleaned = sorted({_normalize_path(p) for p in paths if _normalize_path(p)})
    if not cleaned:
        return CodeqlScope(languages=(), reason="No changed files detected: skipping CodeQL.")

    found: set[str] = set()
    for p in cleaned:
        found.update(codeql_languages_for_path(p))

    ordered = tuple(lang for lang in CODEQL_LANGUAGES if lang in found)
    if not ordered:
        return CodeqlScope(
            languages=(),
            reason=f"No CodeQL-scanned languages changed across {len(cleaned)} file(s): skipping CodeQL.",
        )
    return CodeqlScope(
        languages=ordered,
        reason=f"Running CodeQL for {', '.join(ordered)} ({len(cleaned)} changed file(s)).",
    )


def is_docs_only_path(path: str) -> bool:
    norm = _normalize_path(path)
    return norm.startswith(("site/", "video/")) or norm == ".github/workflows/deploy-site.yml" or norm.endswith(".md")


def parse_example_view_path(path: str) -> tuple[str, str] | None:
    """Return ``(example, view)`` when ``path`` is inside ``examples/<ex>/views/<view>/...``."""
    norm = _normalize_path(path)
    parts = norm.split("/")
    if len(parts) < 5 or parts[0] != "examples" or parts[2] != "views":
        return None
    example, view = parts[1], parts[3]
    if not _SAFE_SEGMENT.match(example) or not _SAFE_SEGMENT.match(view):
        return None
    if any(p in ("", ".", "..") for p in parts[4:]):
        return None
    return example, view


def _test_file_part(target: str) -> str:
    return target.split("::", 1)[0]


def classify_paths(
    paths: Iterable[str],
    *,
    repo_root: Path = REPO,
    unreleased_package_changes: Sequence[str] = (),
) -> Scope:
    """Classify a set of changed repository paths into ``docs``, ``example-view``, or ``full``."""
    if unreleased_package_changes:
        sample = ", ".join(unreleased_package_changes[:3])
        extra = f" (+{len(unreleased_package_changes) - 3} more)" if len(unreleased_package_changes) > 3 else ""
        return Scope(
            mode="full",
            reason=f"Unreleased package changes since last release tag ({sample}{extra}): running full CI.",
        )

    cleaned = sorted({_normalize_path(p) for p in paths if _normalize_path(p)})
    if not cleaned:
        return Scope(mode="full", reason="No changed files detected: running full CI.")

    if all(is_docs_only_path(p) for p in cleaned):
        return Scope(
            mode="docs",
            reason="Only the site, its deploy workflow, videos, and Markdown changed: running docs tests only.",
        )

    parsed: list[tuple[str, str]] = []
    non_view: list[str] = []
    for p in cleaned:
        item = parse_example_view_path(p)
        if item is None:
            non_view.append(p)
        else:
            parsed.append(item)

    if non_view:
        sample = ", ".join(non_view[:3])
        extra = f" (+{len(non_view) - 3} more)" if len(non_view) > 3 else ""
        return Scope(
            mode="full",
            reason=f"Shared or non-view paths changed ({sample}{extra}): running full CI.",
        )

    examples = tuple(sorted({ex for ex, _ in parsed}))
    views = tuple(sorted({f"{ex}/{v}" for ex, v in parsed}))

    unmapped = [ex for ex in examples if ex not in EXAMPLE_VIEW_TESTS]
    if unmapped:
        return Scope(
            mode="full",
            reason=f"No focused view test mapping for example(s) {', '.join(unmapped)}: running full CI.",
        )

    for view_ref in views:
        ex, view = view_ref.split("/", 1)
        view_dir = repo_root / "examples" / ex / "views" / view
        if not (view_dir / "view.json").is_file():
            return Scope(
                mode="full",
                reason=f"View manifest missing for examples/{ex}/views/{view}: running full CI.",
            )

    tests: list[str] = []
    for ex in examples:
        for target in EXAMPLE_VIEW_TESTS[ex]:
            if not (repo_root / _test_file_part(target)).is_file():
                return Scope(
                    mode="full",
                    reason=f"Mapped test file missing ({target}): running full CI.",
                )
            if target not in tests:
                tests.append(target)

    return Scope(
        mode="example-view",
        examples=examples,
        views=views,
        tests=tuple(tests),
        reason=(
            f"Isolated example view edit ({', '.join(views)}): "
            f"compiling changed view(s) and running {', '.join(tests)}."
        ),
    )


def _git(*args: str, repo_root: Path = REPO, check: bool = True) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=repo_root,
        check=check,
        capture_output=True,
        text=True,
    )


def git_range_paths(before: str, after: str, *, repo_root: Path = REPO) -> list[str] | None:
    """Return changed files between ``before`` and ``after``, or ``None`` if unsafe/unknown."""
    before, after = before.strip(), after.strip()
    if not before or not after or before == _ZERO_SHA:
        return None
    anc = _git("merge-base", "--is-ancestor", before, after, repo_root=repo_root, check=False)
    if anc.returncode != 0:
        return None
    diff = _git("diff", "--name-only", before, after, repo_root=repo_root, check=False)
    if diff.returncode != 0:
        return None
    return [line.strip() for line in diff.stdout.splitlines() if line.strip()]


def unreleased_package_files(sha: str, *, repo_root: Path = REPO) -> list[str] | None:
    """Return package files changed since the latest ``v*`` tag, or ``None`` if tags are unavailable."""
    tags = _git("tag", "--list", "v[0-9]*", "--sort=-v:refname", repo_root=repo_root, check=False)
    if tags.returncode != 0:
        return None
    lines = [line.strip() for line in tags.stdout.splitlines() if line.strip()]
    if not lines:
        return None
    last = lines[0]
    already = _git("merge-base", "--is-ancestor", sha, last, repo_root=repo_root, check=False)
    if already.returncode == 0:
        return []
    diff = _git("diff", "--name-only", last, sha, "--", *PACKAGE_PATHSPECS, repo_root=repo_root, check=False)
    if diff.returncode != 0:
        return None
    return [line.strip() for line in diff.stdout.splitlines() if line.strip()]


def local_changed_paths(base: str = "origin/main", *, repo_root: Path = REPO) -> list[str]:
    """Return committed (since ``base``), staged, unstaged, and untracked repo paths."""
    paths: set[str] = set()
    for cmd in (
        ("diff", "--name-only", f"{base}...HEAD"),
        ("diff", "--name-only", "--cached"),
        ("diff", "--name-only"),
        ("ls-files", "--others", "--exclude-standard"),
    ):
        res = _git(*cmd, repo_root=repo_root, check=False)
        if res.returncode == 0:
            paths.update(line.strip() for line in res.stdout.splitlines() if line.strip())
    return sorted(paths)


def compile_example_views(views: Sequence[str], *, repo_root: Path = REPO) -> list[str]:
    """Compile each ``<example>/<view>`` with Exuvia's view bundler. Raises RuntimeError on failure."""
    if str(repo_root) not in sys.path:
        sys.path.insert(0, str(repo_root))
    from exuvia.npm import NpmError, declared as declared_npm
    from exuvia.project import Project
    from exuvia.view_bundle import bundle_view_sources, check_view_compile

    results: list[str] = []
    for view_ref in views:
        if "/" not in view_ref:
            raise RuntimeError(f"Expected <example>/<view>, got {view_ref!r}")
        example, view_name = view_ref.split("/", 1)
        project = Project(repo_root / "examples" / example)
        graph = project.load()
        view = graph.views.get(view_name)
        if view is None:
            raise RuntimeError(f"View {view_name!r} not found in examples/{example}")
        if view.parse_error:
            raise RuntimeError(f"Invalid view.json for examples/{example}/views/{view_name}: {view.parse_error}")
        files = {rel: project.read_view_file(view_name, rel) for rel in view.files}
        if view.entry not in files:
            raise RuntimeError(f"Entry {view.entry!r} missing in examples/{example}/views/{view_name}")

        try:
            declared = sorted(declared_npm(project.root))
        except NpmError as exc:
            raise RuntimeError(f"Invalid package.json in examples/{example}: {exc}") from exc

        if declared:
            err = check_view_compile(view.entry, files, declared=declared)
            if err:
                raise RuntimeError(f"Compile failed for examples/{example}/views/{view_name}: {err}")
            results.append(f"ok: examples/{example}/views/{view_name} (entry={view.entry}, check_view_compile)")
            continue

        bundled = bundle_view_sources(view.entry, files)
        if not bundled["ok"]:
            raise RuntimeError(f"Compile failed for examples/{example}/views/{view_name}: {bundled['error']}")
        css_warnings = bundled.get("css_warnings") or []
        if css_warnings:
            raise RuntimeError(
                f"Missing CSS asset(s) in examples/{example}/views/{view_name}: {'; '.join(css_warnings)}"
            )
        results.append(
            f"ok: examples/{example}/views/{view_name} "
            f"(entry={view.entry}, {len(bundled['code'])} bytes JS, {len(bundled['css'])} CSS)"
        )
    return results


def _write_github_output(path: Path, scope: Scope) -> None:
    def _clean(value: str) -> str:
        return " ".join(value.splitlines()).strip()

    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"mode={_clean(scope.mode)}\n")
        fh.write(f"examples={_clean(' '.join(scope.examples))}\n")
        fh.write(f"views={_clean(' '.join(scope.views))}\n")
        fh.write(f"tests={_clean(' '.join(scope.tests))}\n")
        fh.write(f"reason={_clean(scope.reason)}\n")


def _find_chrome() -> str | None:
    configured = os.environ.get("EXUVIA_TEST_CHROME", "").strip()
    if configured:
        return configured
    for cand in ("google-chrome", "chromium", "chromium-browser", "/usr/bin/google-chrome"):
        found = shutil.which(cand) or (cand if Path(cand).is_file() else None)
        if found:
            return found
    return None


def _cmd_classify(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve() if args.repo_root else REPO
    unreleased: list[str] = []
    if args.check_unreleased_from:
        found = unreleased_package_files(args.check_unreleased_from, repo_root=repo_root)
        if found is None:
            scope = Scope(
                mode="full",
                reason="Could not determine unreleased package changes from git tags: running full CI.",
            )
            print(scope.reason)
            if args.github_output:
                _write_github_output(Path(args.github_output), scope)
            return 0
        unreleased = found

    paths: list[str]
    if args.git_range:
        before, sep, after = args.git_range.partition("..")
        if not sep:
            scope = Scope(mode="full", reason=f"Invalid git range {args.git_range!r}: running full CI.")
            print(scope.reason)
            if args.github_output:
                _write_github_output(Path(args.github_output), scope)
            return 0
        ranged = git_range_paths(before, after, repo_root=repo_root)
        if ranged is None:
            scope = Scope(
                mode="full",
                reason=f"Could not diff git range {before[:8]}..{after[:8]}: running full CI.",
            )
            print(scope.reason)
            if args.github_output:
                _write_github_output(Path(args.github_output), scope)
            return 0
        paths = ranged
    elif args.pr_files_stdin:
        paths = [line.strip() for line in sys.stdin if line.strip()]
    elif args.local:
        paths = local_changed_paths(args.base, repo_root=repo_root)
    else:
        paths = list(args.files)

    scope = classify_paths(paths, repo_root=repo_root, unreleased_package_changes=unreleased)
    print(f"mode={scope.mode}")
    if scope.examples:
        print(f"examples={' '.join(scope.examples)}")
    if scope.views:
        print(f"views={' '.join(scope.views)}")
    if scope.tests:
        print(f"tests={' '.join(scope.tests)}")
    print(scope.reason)
    if args.github_output:
        _write_github_output(Path(args.github_output), scope)
    return 0


def _cmd_compile(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve() if args.repo_root else REPO
    try:
        lines = compile_example_views(args.views, repo_root=repo_root)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    for line in lines:
        print(line)
    return 0


def _cmd_check(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve() if args.repo_root else REPO
    paths = list(args.files) if args.files else local_changed_paths(args.base, repo_root=repo_root)
    scope = classify_paths(paths, repo_root=repo_root)
    print(scope.reason)

    if scope.mode == "full":
        print(
            "Run the full local suite (see AGENTS.md: ruff + pytest -n 4, plus ui/ or site/ builds as needed).",
            file=sys.stderr,
        )
        return 2

    if scope.mode == "docs":
        cmd = [
            sys.executable,
            "-m",
            "pytest",
            "-q",
            "-p",
            "no:cacheprovider",
            "tests/test_docs.py",
            "tests/test_doc_links.py",
        ]
        return subprocess.run(cmd, cwd=repo_root).returncode

    try:
        for line in compile_example_views(scope.views, repo_root=repo_root):
            print(line)
    except RuntimeError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1

    env = dict(os.environ)
    chrome = _find_chrome()
    if chrome:
        env.setdefault("EXUVIA_TEST_CHROME", chrome)
    if not chrome or not (repo_root / "exuvia" / "static" / "index.html").is_file():
        print(
            "note: rendered browser checks need EXUVIA_TEST_CHROME and built UI "
            "(python scripts/dev.py ui-build); compile and unit tests will still run.",
            file=sys.stderr,
        )

    cmd = [
        sys.executable,
        "-m",
        "pytest",
        "-q",
        "-rs",
        "-p",
        "no:cacheprovider",
        *scope.tests,
    ]
    return subprocess.run(cmd, cwd=repo_root, env=env).returncode


def _write_codeql_github_output(path: Path, scope: CodeqlScope) -> None:
    def _clean(value: str) -> str:
        return " ".join(value.splitlines()).strip()

    with path.open("a", encoding="utf-8") as fh:
        fh.write(f"languages={json.dumps(list(scope.languages))}\n")
        fh.write(f"has_languages={'true' if scope.languages else 'false'}\n")
        fh.write(f"reason={_clean(scope.reason)}\n")


def _cmd_codeql(args: argparse.Namespace) -> int:
    repo_root = Path(args.repo_root).resolve() if args.repo_root else REPO
    scope: CodeqlScope

    if args.all:
        scope = CodeqlScope(
            languages=CODEQL_LANGUAGES,
            reason=f"Running CodeQL for all languages: {', '.join(CODEQL_LANGUAGES)}.",
        )
    elif args.languages is not None:
        requested = [item.strip().lower() for item in args.languages.split(",") if item.strip()]
        unknown = [item for item in requested if item not in CODEQL_LANGUAGES]
        if unknown:
            print(
                f"error: unknown CodeQL language(s): {', '.join(unknown)} "
                f"(expected subset of {', '.join(CODEQL_LANGUAGES)})",
                file=sys.stderr,
            )
            return 2
        ordered = tuple(lang for lang in CODEQL_LANGUAGES if lang in requested)
        scope = CodeqlScope(
            languages=ordered,
            reason=(
                f"Running CodeQL for requested language(s): {', '.join(ordered)}."
                if ordered
                else "No CodeQL languages requested: skipping CodeQL."
            ),
        )
    elif args.git_range:
        before, sep, after = args.git_range.partition("..")
        if not sep:
            scope = CodeqlScope(
                languages=CODEQL_LANGUAGES,
                reason=f"Invalid git range {args.git_range!r}: running CodeQL for all languages.",
            )
        else:
            ranged = git_range_paths(before, after, repo_root=repo_root)
            if ranged is None:
                scope = CodeqlScope(
                    languages=CODEQL_LANGUAGES,
                    reason=f"Could not diff git range {before[:8]}..{after[:8]}: running CodeQL for all languages.",
                )
            else:
                scope = classify_codeql_paths(ranged)
    elif args.pr_files_stdin:
        paths = [line.strip() for line in sys.stdin if line.strip()]
        scope = classify_codeql_paths(paths)
    elif args.local:
        scope = classify_codeql_paths(local_changed_paths(args.base, repo_root=repo_root))
    else:
        scope = classify_codeql_paths(args.files)

    print(f"languages={json.dumps(list(scope.languages))}")
    print(f"has_languages={'true' if scope.languages else 'false'}")
    print(scope.reason)
    if args.github_output:
        _write_codeql_github_output(Path(args.github_output), scope)
    return 0


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="CI change scope classifier and focused example-view checker.")
    parser.add_argument("--repo-root", default=None, help=argparse.SUPPRESS)
    sub = parser.add_subparsers(dest="command", required=True)

    p_cls = sub.add_parser("classify", help="Classify changed files into full, docs, or example-view.")
    src = p_cls.add_mutually_exclusive_group(required=True)
    src.add_argument("--pr-files-stdin", action="store_true", help="Read changed file paths from stdin.")
    src.add_argument("--git-range", help="Diff BASE..HEAD in git.")
    src.add_argument("--local", action="store_true", help="Inspect local branch + working tree changes.")
    src.add_argument("--files", nargs="+", help="Explicit list of changed file paths.")
    p_cls.add_argument("--base", default="origin/main", help="Base ref for --local (default: origin/main).")
    p_cls.add_argument(
        "--check-unreleased-from",
        metavar="SHA",
        help="Force full CI if package files changed since the latest v* tag up to SHA.",
    )
    p_cls.add_argument("--github-output", help="Append GitHub Actions outputs to this file.")
    p_cls.set_defaults(func=_cmd_classify)

    p_cql = sub.add_parser("codeql", help="Select CodeQL languages relevant to changed files.")
    cql_src = p_cql.add_mutually_exclusive_group(required=True)
    cql_src.add_argument("--all", action="store_true", help="Select all configured CodeQL languages.")
    cql_src.add_argument("--languages", help="Comma-separated subset of CodeQL languages to run.")
    cql_src.add_argument("--pr-files-stdin", action="store_true", help="Read changed file paths from stdin.")
    cql_src.add_argument("--git-range", help="Diff BASE..HEAD in git.")
    cql_src.add_argument("--local", action="store_true", help="Inspect local branch + working tree changes.")
    cql_src.add_argument("--files", nargs="+", help="Explicit list of changed file paths.")
    p_cql.add_argument("--base", default="origin/main", help="Base ref for --local (default: origin/main).")
    p_cql.add_argument("--github-output", help="Append GitHub Actions outputs to this file.")
    p_cql.set_defaults(func=_cmd_codeql)

    p_cmp = sub.add_parser("compile", help="Compile one or more <example>/<view> targets.")
    p_cmp.add_argument("views", nargs="+", help="One or more <example>/<view> names.")
    p_cmp.set_defaults(func=_cmd_compile)

    p_chk = sub.add_parser("check", help="Run focused local checks for docs-only or example-view-only changes.")
    p_chk.add_argument("--base", default="origin/main", help="Base ref for local diff (default: origin/main).")
    p_chk.add_argument("--files", nargs="*", help="Explicit changed file paths instead of git diff.")
    p_chk.set_defaults(func=_cmd_check)

    args = parser.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main())
