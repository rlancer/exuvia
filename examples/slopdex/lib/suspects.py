"""Which projects look like bait for malware, judged by what their install page does.

Many stars and no forks are not enough: research code and small tools look
like that too. It takes a page that hides where it sends its visitor, and an
address researchers reported or the same files under many accounts.
"""

from __future__ import annotations

import re
from urllib.parse import urlparse

LABEL = "Suspected malware"
# Reported in December 2026: https://intel.threadlinqs.com/threat/TL-2026-7618
REPORTED = {"file-installer.cc"}
SAME_KIT = {"file-hosting.icu"}  # not in a report we know of, on the same install page
MANY = 20  # accounts with the same files

FIELDS = """{
  owner { login }
  readme: object(expression: "HEAD:README.md") { ... on Blob { text } }
  page: object(expression: "HEAD:index.html") { ... on Blob { text } }
  page_docs: object(expression: "HEAD:docs/index.html") { ... on Blob { text } }
  page_branch: object(expression: "gh-pages:index.html") { ... on Blob { text } }
  tree: object(expression: "HEAD:") { ... on Tree { entries { name } } }
}"""


def _text(n: dict, key: str) -> str:
    return (n[key] or {}).get("text") or ""


def _hosts(text: str) -> set[str]:
    return {h for u in re.findall(r"https?://[^\s\"'`<>\\)]+", text) if (h := _host(u))}


def _host(url: str) -> str:
    try:
        return (urlparse(url).hostname or "").lower()
    except ValueError:
        return ""


def hidden_hosts(html: str) -> set[str]:
    """Hosts of the addresses a page spells as character codes: 104,116,116,112 is http."""
    found = set()
    for codes in re.findall(r"[\"'\[]((?:\d{1,3},\s*){8,}\d{1,3})[\"'\]]", html):
        found |= _hosts("".join(chr(int(c)) for c in codes.split(",")))
    return found


def look(n: dict) -> dict:
    """What decides, of one repository. Nothing of its text is kept."""
    html = _text(n, "page") or _text(n, "page_docs") or _text(n, "page_branch")
    names = sorted(e["name"] for e in (n["tree"] or {}).get("entries") or [])
    return {
        "owner": n["owner"]["login"].lower(),
        "files": "|".join(names),
        "own_page": f"{n['owner']['login']}.github.io".lower() in _text(n, "readme").lower(),
        "hosts": sorted(hidden_hosts(html) | (_hosts(html) & (REPORTED | SAME_KIT))),
        # Code that writes the page from scrambled text, and no address in sight.
        "scrambled": bool(re.search(r"atob\(|fromCharCode|eval\(|new Function\(", html)) and not _hosts(html),
    }


def reasons(looks: dict[str, dict]) -> dict[str, str]:
    """Why each project is suspected, for those that are."""
    owners: dict[str, set[str]] = {}
    for seen in looks.values():
        owners.setdefault(seen["files"], set()).add(seen["owner"])
    why = {}
    for repo, seen in looks.items():
        same = len(owners[seen["files"]])
        if reported := REPORTED & set(seen["hosts"]):
            why[repo] = f"Its install page hides an address reported for malware ({min(reported)})"
        elif kit := SAME_KIT & set(seen["hosts"]):
            why[repo] = f"Its install page is of the same kit as those of a reported malware campaign ({min(kit)})"
        elif seen["scrambled"] and seen["own_page"] and seen["files"] and same >= MANY:
            why[repo] = f"Its install page is scrambled, and {same} accounts have a project with the same files"
    return why
