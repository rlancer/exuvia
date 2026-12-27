"""GitHub's GraphQL API, with what it cost counted."""

from __future__ import annotations

import json
import os
import threading
import time
from datetime import datetime

import httpx

URL = "https://api.github.com/graphql"
SEARCH = "https://api.github.com/search/"


class Throttled(Exception):
    """GitHub kept asking to slow down. Not a RuntimeError, which means one query was too much."""


class GitHub:
    def __init__(self, reserve: int = 0) -> None:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if not token:
            raise RuntimeError("Set GITHUB_TOKEN to a GitHub token. One with no permissions can read public repositories.")
        self.http = httpx.Client(headers={"Authorization": f"Bearer {token}", "User-Agent": "slopdex"}, timeout=60)
        self.lock = threading.Lock()
        self.calls = self.points = 0
        self.left: int | None = None
        self.next_search = 0.0
        self.reserve = reserve
        self.resume = 0.0  # no query before this time
        self.rest_resume = 0.0
        self.rest_left: int | None = None

    def query(self, query: str, **variables) -> dict:
        """The answer's data. What GitHub could not resolve in it is null.

        A query that asks for `rateLimit { resetAt }` too makes this wait for
        the next hour's points when only ``reserve`` are left, so that a long
        run leaves some for whoever else uses the token.
        """
        problem, tries, waits = "", 0, 0
        while tries < 4:
            time.sleep(max(0.0, self.resume - time.time()))
            try:
                r = self.http.post(URL, json={"query": query, "variables": variables})
            except httpx.TransportError as e:
                problem, tries = repr(e), tries + 1
                print(f"Asking again: {problem}", flush=True)
                time.sleep(2**tries)
                continue
            body = r.json() if "json" in r.headers.get("content-type", "") else {}
            data = body.get("data")
            if r.status_code == 200 and data:
                rate = data.pop("rateLimit", None) or {}
                with self.lock:
                    self.calls += 1
                    self.points += rate.get("cost", 0)
                    self.left = rate.get("remaining", self.left)
                    if rate.get("resetAt") and rate["remaining"] < self.reserve:
                        self.wait(datetime.fromisoformat(rate["resetAt"].replace("Z", "+00:00")).timestamp() + 5 - time.time(), f"{rate['remaining']} points left")
                return data
            problem = f"{r.status_code}: {body.get('errors') or body.get('message') or r.text[:200]}"
            if r.status_code == 401:
                break
            if r.status_code in (403, 429) or "RATE_LIMIT" in problem:
                waits += 1
                if waits > 12:
                    raise Throttled(problem)
                seconds = float(r.headers.get("retry-after", 0)) or 60 * min(waits, 5)
                if r.headers.get("x-ratelimit-remaining") == "0":
                    seconds = max(seconds, int(r.headers.get("x-ratelimit-reset", 0)) - time.time() + 5)
                with self.lock:
                    self.wait(seconds, problem)
                continue
            tries += 1
            if tries >= 3 and r.status_code >= 500:
                break  # GitHub gives up on a query that takes it too long: ask for less
            time.sleep(2**tries)
        raise RuntimeError(f"GitHub did not answer: {problem}")

    def wait(self, seconds: float, why: str) -> None:
        """No query from any thread for this long."""
        if time.time() + seconds > self.resume + 1:
            self.resume = time.time() + seconds
            print(f"Waiting {seconds:.0f} s for GitHub: {why[:160]}", flush=True)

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
            seconds = float(r.headers.get("retry-after", 0)) or (60 * (attempt + 1) if r.status_code in (403, 429) else 5)
            print(f"Waiting {seconds:.0f} s for GitHub's search: {problem[:160]}", flush=True)
            self.next_search += seconds
        raise RuntimeError(f"GitHub did not answer the search {q!r}: {problem}")

    def thousandth_star(self, repo: str) -> str | None:
        """When a repository got its 1,000th star, of the stars it still has.

        REST has a limit of its own, which the repository's other workflows
        use too: the last 200 calls of an hour are theirs.
        """
        for attempt in range(4):
            time.sleep(max(0.0, self.rest_resume - time.time()))
            try:
                r = self.http.get(f"https://api.github.com/repos/{repo}/stargazers", params={"per_page": 100, "page": 10}, headers={"Accept": "application/vnd.github.star+json"})
            except httpx.TransportError:
                time.sleep(2**attempt)
                continue
            left, reset = int(r.headers.get("x-ratelimit-remaining", 1000)), int(r.headers.get("x-ratelimit-reset", 0)) - time.time() + 5
            self.rest_left = left
            if left < 200 and reset > 0:
                self.rest_resume = time.time() + reset
                print(f"Waiting {reset:.0f} s for GitHub's REST limit: {left} of {r.headers.get('x-ratelimit-limit')} calls left", flush=True)
            if r.status_code == 200:
                stars = r.json()
                return stars[99]["starred_at"] if len(stars) == 100 else None
            print(f"{repo}: {r.status_code} for its 1,000th star: {r.text[:120]}", flush=True)
            if r.status_code not in (403, 429, 500, 502, 503):
                return None
            time.sleep(float(r.headers.get("retry-after", 0)) or 30 * (attempt + 1))
        return None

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
        return {"calls": self.calls, "points": self.points, "points_left": self.left, "rest_left": self.rest_left}
