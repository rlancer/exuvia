"""Links and guardrails across README.md, CONTRIBUTING.md, docs/*.md and site/.

- Raw GitHub links point at files that exist (no 404s on someone else's machine).
- Relative Markdown links between docs/*.md and CONTRIBUTING.md resolve to
  real files and real heading anchors.
- README.md stays compact (well under GitHub's 512 KiB render cutoff), links
  every docs/*.md page, uses absolute URLs so PyPI renders no broken links,
  and keeps its agent setup prompt in sync with docs/agent-setup.md, as the
  tutorial does.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
RAW = re.compile(r"https://raw\.githubusercontent\.com/rlancer/exuvia/main/([^\s'\"`)<>]*)")
GITHUB_BLOB = re.compile(r"https://github\.com/rlancer/exuvia/blob/main/([^\s'\"`)<>#]+)(?:#([^\s'\"`)<>]+))?")
MD_LINK = re.compile(r"\]\(([^)\s]+)\)")
FENCE = re.compile(r"^\s*(```|~~~)")
README_MAX_BYTES = 64 * 1024  # well under GitHub's 512 KiB render cutoff


def _slugify(heading: str) -> str:
    s = heading.replace("`", "").strip().lower()
    s = re.sub(r"[^\w -]", "", s, flags=re.UNICODE)
    return s.replace(" ", "-")


def _headings(path: Path) -> set[str]:
    slugs: set[str] = set()
    in_fence = False
    for line in path.read_text(encoding="utf-8").splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
        if in_fence:
            continue
        if m := re.match(r"^#{1,6} (.+?)\s*$", line):
            slugs.add(_slugify(m.group(1)))
    return slugs


def _prose_lines(path: Path) -> list[str]:
    out, in_fence = [], False
    for line in path.read_text(encoding="utf-8").splitlines():
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            out.append(line)
    return out


def doc_files() -> list[Path]:
    files = [
        REPO / "README.md",
        REPO / "CONTRIBUTING.md",
        REPO / "AGENTS.md",
        *sorted(p for p in (REPO / "docs").iterdir() if p.is_file() and p.suffix == ".md"),
        *sorted((REPO / "deploy").iterdir()),
    ]
    site = REPO / "site" / "src"
    if site.is_dir():
        files += [p for p in sorted(site.rglob("*")) if p.is_file()]
    return [p for p in files if p.is_file()]


def test_raw_links_name_files_in_the_repo() -> None:
    found, broken = 0, []
    for doc in doc_files():
        for path in RAW.findall(doc.read_text(encoding="utf-8", errors="replace")):
            found += 1
            path = path.rstrip(".,;:")
            if not path or path.endswith("/") or not (REPO / path).is_file():
                broken.append(f"{doc.relative_to(REPO)}: {path or '(repo root)'}")
    assert found, "expected raw links in the docs"
    assert not broken, "raw.githubusercontent.com serves files only:\n" + "\n".join(broken)


def test_markdown_doc_links_resolve() -> None:
    md_files = [
        REPO / "CONTRIBUTING.md",
        *sorted(p for p in (REPO / "docs").iterdir() if p.is_file() and p.suffix == ".md"),
    ]
    heading_cache = {p: _headings(p) for p in md_files}
    broken: list[str] = []
    for doc in md_files:
        for line in _prose_lines(doc):
            for href in MD_LINK.findall(line):
                if href.startswith(("http://", "https://", "mailto:")):
                    continue
                if href.startswith("#"):
                    if href[1:] not in heading_cache[doc]:
                        broken.append(f"{doc.relative_to(REPO)}: {href}")
                    continue
                if ".md" not in href:
                    continue
                rel, _, frag = href.partition("#")
                target = (doc.parent / rel).resolve()
                if not target.is_file():
                    broken.append(f"{doc.relative_to(REPO)}: {href} (missing file)")
                    continue
                if frag:
                    anchors = heading_cache.setdefault(target, _headings(target))
                    if frag not in anchors:
                        broken.append(f"{doc.relative_to(REPO)}: {href} (missing #{frag})")
    assert not broken, "broken internal doc links:\n" + "\n".join(broken)


def test_readme_stays_compact_and_in_sync() -> None:
    readme = REPO / "README.md"
    raw = readme.read_bytes()
    assert len(raw) <= README_MAX_BYTES, f"README.md is {len(raw):,} bytes (limit {README_MAX_BYTES:,}); put reference material in docs/"

    text = raw.decode("utf-8")
    # Every link in README.md must be absolute (so PyPI has no broken links) or an in-page anchor.
    readme_headings = _headings(readme)
    bad_links: list[str] = []
    for line in _prose_lines(readme):
        for href in MD_LINK.findall(line):
            if href.startswith(("http://", "https://", "mailto:")):
                continue
            if href.startswith("#") and href[1:] in readme_headings:
                continue
            bad_links.append(href)
    assert not bad_links, f"README.md has relative or broken links (PyPI cannot resolve relative links): {bad_links}"

    # Every GitHub blob link in README.md must point to a real file (and heading if anchored).
    bad_blobs: list[str] = []
    for path, frag in GITHUB_BLOB.findall(text):
        target = REPO / path
        if not target.is_file():
            bad_blobs.append(f"{path} (missing file)")
        elif frag and frag not in _headings(target):
            bad_blobs.append(f"{path}#{frag} (missing heading)")
    assert not bad_blobs, f"README.md has broken GitHub blob links: {bad_blobs}"

    # Every docs/*.md page is linked from README.md.
    doc_names = sorted(p.name for p in (REPO / "docs").iterdir() if p.is_file() and p.suffix == ".md")
    missing = [name for name in doc_names if f"/docs/{name}" not in text]
    assert not missing, f"docs/*.md pages not linked from README.md: {missing}"

    # The setup prompt in README.md matches docs/agent-setup.md word-for-word.
    readme_prompt = re.search(r"```text\n(.*?)\n```", text, re.S)
    doc_prompt = re.search(r"```text\n(.*?)\n```", (REPO / "docs" / "agent-setup.md").read_text(encoding="utf-8"), re.S)
    assert readme_prompt and doc_prompt and readme_prompt.group(1) == doc_prompt.group(1)

    # So does the one at the top of the tutorial.
    tutorial = (REPO / "site" / "src" / "docs" / "getting-started.md").read_text(encoding="utf-8")
    tutorial_prompt = re.search(r"```text\n(.*?)\n```", tutorial, re.S)
    assert tutorial_prompt and tutorial_prompt.group(1) == doc_prompt.group(1)
