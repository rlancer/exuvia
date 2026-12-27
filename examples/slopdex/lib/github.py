"""GitHub's GraphQL API, with what it cost counted."""

from __future__ import annotations

import os
import threading
import time

import httpx

URL = "https://api.github.com/graphql"


class GitHub:
    def __init__(self) -> None:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if not token:
            raise RuntimeError("Set GITHUB_TOKEN to a GitHub token. One with no permissions can read public repositories.")
        self.http = httpx.Client(headers={"Authorization": f"Bearer {token}", "User-Agent": "slopdex"}, timeout=60)
        self.lock = threading.Lock()
        self.calls = self.points = 0
        self.left: int | None = None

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

    @property
    def usage(self) -> dict:
        return {"calls": self.calls, "points": self.points, "points_left": self.left}
