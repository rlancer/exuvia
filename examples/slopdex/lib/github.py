"""GitHub's GraphQL API, with what it cost counted."""

from __future__ import annotations

import json
import os
import threading
import time

import httpx

URL = "https://api.github.com/graphql"
SEARCH = "https://api.github.com/search/"


class GitHub:
    def __init__(self) -> None:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if not token:
            raise RuntimeError("Set GITHUB_TOKEN to a GitHub token. One with no permissions can read public repositories.")
        self.http = httpx.Client(headers={"Authorization": f"Bearer {token}", "User-Agent": "slopdex"}, timeout=60)
        self.lock = threading.Lock()
        self.calls = self.points = 0
        self.left: int | None = None
        self.next_search = 0.0

    def query(self, query: str, **variables) -> dict:
        """The answer's data. What GitHub could not resolve in it is null."""
        problem = ""
        for attempt in range(4):
            try:
                r = self.http.post(URL, json={"query": query, "variables": variables})
            except httpx.TransportError as e:
                problem = repr(e)
                time.sleep(2**attempt)
                continue
            body = r.json() if "json" in r.headers.get("content-type", "") else {}
            data = body.get("data")
            if r.status_code == 200 and data:
                rate = data.pop("rateLimit", None) or {}
                with self.lock:
                    self.calls += 1
                    self.points += rate.get("cost", 0)
                    self.left = rate.get("remaining", self.left)
                return data
            problem = f"{r.status_code}: {body.get('errors') or body.get('message') or r.text[:200]}"
            if r.status_code == 401:
                break
            time.sleep(int(r.headers.get("retry-after", 0)) or 2**attempt)
        raise RuntimeError(f"GitHub did not answer: {problem}")

    def search(self, what: str, q: str, results: int = 1) -> dict:
        """REST search, the only one that finds commits: ``total_count``, ``incomplete_results`` and ``items``.

        GitHub allows 30 a minute and turns away whoever keeps asking, so this
        takes its time. Search from one node only: two at once are too many.
        """
        problem = ""
        for attempt in range(6):
            time.sleep(max(0.0, self.next_search - time.monotonic()))
            self.next_search = time.monotonic() + 2.2
            try:
                r = self.http.get(SEARCH + what, params={"q": q, "per_page": results})
            except httpx.TransportError as e:
                problem = repr(e)
                continue
            if r.status_code == 200:
                self.calls += 1
                return r.json()
            problem = f"{r.status_code}: {r.text[:200]}"
            if r.status_code in (401, 422):
                break
            # A 403 or 429 says to slow down: at least a minute, longer each time.
            self.next_search += float(r.headers.get("retry-after", 0)) or (60 * (attempt + 1) if r.status_code in (403, 429) else 5)
        raise RuntimeError(f"GitHub did not answer the search {q!r}: {problem}")

    def counts(self, searches: dict[str, tuple[str, str]], per_call: int = 10) -> dict[str, int]:
        """How many results each search has: ``{name: ("REPOSITORY" or "USER", query)}``, several to a call."""
        found: dict[str, int] = {}
        names = list(searches)
        for i in range(0, len(names), per_call):
            some = names[i : i + per_call]
            fields = {"REPOSITORY": "repositoryCount", "USER": "userCount"}
            parts = [f"s{j}: search(type: {searches[n][0]}, query: {json.dumps(searches[n][1])}, first: 1) {{ {fields[searches[n][0]]} }}" for j, n in enumerate(some)]
            data = self.query("query { rateLimit { cost remaining } " + " ".join(parts) + " }")
            for j, n in enumerate(some):
                found[n] = data[f"s{j}"][fields[searches[n][0]]]
        return found

    @property
    def usage(self) -> dict:
        return {"calls": self.calls, "points": self.points, "points_left": self.left}
