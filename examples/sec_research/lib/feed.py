"""EDGAR, the SEC's own archive: which 10-Ks a company filed, and the filing itself.

The SEC asks a program to say who runs it, with an address to write to, and
to stay under ten requests a second. Set SEC_CONTACT to yours.
"""

from __future__ import annotations

import gzip
import json
import os
import threading
import time
import urllib.error
import urllib.request

PER_SECOND = 7
lock, next_at = threading.Lock(), 0.0


def get(url: str) -> bytes:
    global next_at
    contact = os.environ.get("SEC_CONTACT", "").strip()
    if not contact:
        raise RuntimeError("Set SEC_CONTACT in this project's variables to an email address: the SEC asks who is downloading.")
    request = urllib.request.Request(url, headers={"User-Agent": f"exuvia-example {contact}", "Accept-Encoding": "gzip"})
    for attempt in range(5):
        with lock:
            at = next_at = max(next_at + 1 / PER_SECOND, time.monotonic())
        time.sleep(max(0, at - time.monotonic()))
        try:
            with urllib.request.urlopen(request, timeout=60) as r:
                body = r.read()
                return gzip.decompress(body) if r.headers.get("Content-Encoding") == "gzip" else body
        except (urllib.error.URLError, TimeoutError, ConnectionError) as e:
            if attempt == 4 or (isinstance(e, urllib.error.HTTPError) and e.code not in (429, 500, 502, 503, 504)):
                raise
            time.sleep(2**attempt)
    raise AssertionError


def ten_ks(cik: int, since: str) -> list[dict[str, str]]:
    """The 10-Ks a company filed from ``since`` on, amendments left out."""
    base = "https://data.sec.gov/submissions/"
    filed = json.loads(get(f"{base}CIK{cik:010d}.json"))["filings"]
    # A bank files thousands of documents a year, so its list goes on in more files.
    pages = [filed["recent"], *(json.loads(get(base + f["name"])) for f in filed["files"] if f["filingTo"] >= since)]
    return [
        {
            "accession": page["accessionNumber"][n],
            "filed_date": page["filingDate"][n],
            "period_end": page["reportDate"][n],
            "url": f"https://www.sec.gov/Archives/edgar/data/{cik}/{page['accessionNumber'][n].replace('-', '')}/{page['primaryDocument'][n]}",
        }
        for page in pages
        for n, form in enumerate(page["form"])
        if form == "10-K" and page["filingDate"][n] >= since
    ]


def ten_k(url: str) -> str:
    """The HTML of a filing's main document."""
    return get(url).decode("utf-8", "replace")
