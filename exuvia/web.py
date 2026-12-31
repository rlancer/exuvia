"""Web research from node code: a search, a page reader, and a check that a
quote is on the page it is said to come from.

    from exuvia import llm, web

    reader = web.Reader()
    run = llm.run_tools(question, tools={**reader.tools(), "submit": submit}, finish="submit", parallel=4)
    reader.check(url, quote)     # did the page the model read say that?

``search()`` asks the model endpoint the node already has (OpenRouter's web
plugin, or Claude's web search on Anthropic's API), so it needs no key of its
own. Another search service is a function away: ``Reader(search=mine)``.
``Reader`` fetches pages itself, from where the node runs, as plain HTTP: a
page that needs a browser to show its text, or that turns robots away, does
not open, and it says so.
"""

from __future__ import annotations

import re
import socket
import tempfile
import threading
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable
from urllib.parse import urljoin, urlsplit

from . import llm
from .nethttp import client_options, is_private, loopback

USER_AGENT = "Mozilla/5.0 (compatible; exuvia-reader; +https://exuvia.run)"
MAX_BYTES = 20 * 1024 * 1024
MAX_REDIRECTS = 5
PAGE_CHARS = 6000  # of a page in one answer of open_page
AROUND = 700  # characters each side of what open_page was asked to find
PASSAGES = 3  # and how many places it shows for each phrase
SEARCH_MAX = 25


class PageError(ValueError):
    """A page that could not be opened, or read as text."""


# -- search ---------------------------------------------------------------------
def search(
    query: str, results: int = 5, *, domains: Iterable[str] | None = None, model: str | None = None, timeout: float = 60
) -> list[dict[str, str]]:
    """Search the web: ``[{"url", "title", "excerpt"}, ...]``, best first.

    It goes through the node's own model endpoint (see ``llm.complete``):
    OpenRouter's web plugin, or Claude's web search on Anthropic's API. Both
    charge per search (well under a cent to a cent), counted by
    ``llm.limit()`` and ``llm.spent()`` with the tokens; Anthropic doesn't say
    what one cost. ``domains`` keeps results to those sites
    (``["oag.ca.gov"]``). ``model`` is the model that carries the search,
    where the default is a dear one; it writes nothing you get. On Anthropic
    an excerpt is what that model quoted of the page, and is empty for a page
    it did not quote.

    Raises ``LLMError`` when the search fails, or when the endpoint is
    neither of the two."""
    query = " ".join(str(query).split())
    if not query:
        raise ValueError("web.search: the query is empty")
    if isinstance(results, bool) or not isinstance(results, int) or not 1 <= results <= SEARCH_MAX:
        raise ValueError(f"web.search: results is from 1 to {SEARCH_MAX}, not {results!r}")
    sites = [domains] if isinstance(domains, str) else list(domains or [])
    endpoint = llm._node_endpoint(model)
    meter = llm._meter()
    if endpoint.provider == "anthropic":
        ask = _anthropic_search
    elif endpoint.provider == "openrouter":
        ask = _openrouter_search
    else:
        raise llm.LLMError(
            "web.search needs OpenRouter or Anthropic's API: this node's model endpoint has no web search that exuvia knows. "
            "Call a search service of your own, and pass it to web.Reader(search=...)"
        )
    meter.check(endpoint.provider)
    return ask(endpoint, query, results, sites, timeout, meter)[:results]


def _openrouter_search(
    endpoint: llm.Endpoint, query: str, results: int, sites: list[str], timeout: float, meter: Any
) -> list[dict[str, str]]:
    openai = llm.openai_sdk()

    plugin: dict[str, Any] = {"id": "web", "engine": "exa", "max_results": results}
    if sites:
        plugin["include_domains"] = sites
    client = openai.OpenAI(api_key=endpoint.api_key, base_url=endpoint.base_url,
                           default_headers={**endpoint.headers, **llm.call_headers(endpoint.provider)} or None)
    try:
        # The results come beside the model's answer, whatever it says: let it say next to nothing.
        response = client.chat.completions.create(
            model=endpoint.model, messages=[{"role": "user", "content": query}], max_tokens=16,
            extra_body={"plugins": [plugin]}, timeout=timeout,
        )
    except openai.APITimeoutError as e:
        raise llm.LLMError(f"the search did not answer within {timeout:g}s") from e
    except openai.APIError as e:
        raise llm.LLMError(llm._api_error("web search", e)) from e
    meter.add(llm._node_usage(llm._openai_usage(getattr(response, "usage", None))))
    found: list[dict[str, str]] = []
    if response.choices:
        llm._openai_citations(response.choices[0].message, found)
    return found


def _anthropic_search(
    endpoint: llm.Endpoint, query: str, results: int, sites: list[str], timeout: float, meter: Any
) -> list[dict[str, str]]:
    import anthropic

    tool: dict[str, Any] = {"type": "web_search_20250305", "name": "web_search", "max_uses": 1}
    if sites:
        tool["allowed_domains"] = sites
    ask = (f"Search the web for exactly this, once: {query}\n\nThen list the pages you found, one line each, "
           "with the sentence of the page that says most about it.")
    try:
        message = anthropic.Anthropic().messages.create(
            model=endpoint.model, max_tokens=3000, messages=[{"role": "user", "content": ask}],
            tools=[tool], timeout=timeout,  # type: ignore[list-item]
        )
    except anthropic.APITimeoutError as e:
        raise llm.LLMError(f"the search did not answer within {timeout:g}s") from e
    except anthropic.APIError as e:
        raise llm.LLMError(llm._api_error("web search", e)) from e
    meter.add(llm._node_usage(llm._anthropic_usage(getattr(message, "usage", None))))
    found: list[dict[str, str]] = []
    failed = ""
    for block in message.content:
        if block.type != "web_search_tool_result":
            continue
        if not isinstance(block.content, list):  # an error, in a reply that is otherwise fine
            failed = str(getattr(block.content, "error_code", "") or "unknown")
            continue
        for r in block.content:
            llm._cite(found, r.url, r.title, "")
    if failed and not found:
        raise llm.LLMError(f"the web search failed: {failed}")
    listed = {f["url"] for f in found}
    quoted: list[dict[str, str]] = []
    llm._anthropic_citations(message.content, quoted)
    for q in quoted:
        if q["url"] in listed:
            llm._cite(found, q["url"], q["title"], q["excerpt"])
    return found


# -- pages ----------------------------------------------------------------------
@dataclass
class Check:
    """What :meth:`Reader.check` found. ``found`` is None when the page did not open: neither yes nor no."""

    found: bool | None
    passage: str = ""  # the page's own words around the quote
    error: str = ""  # why the page did not open

    @property
    def status(self) -> str:
        return {True: "on the page", False: "not on the page", None: "page did not open"}[self.found]


class Reader:
    """Searches and opens pages, and remembers every page it opened, so that
    what a model says of one can be checked against what it was shown.

    ``tools()`` gives the two functions to hand to ``llm.run_tools``. One
    reader per question keeps the pages behind each answer apart; it is safe
    to use from several threads (``run_tools(parallel=...)``).

    ``search`` is a function to search with instead of :func:`search`: it
    takes a query and returns a list of ``{"url", "title", "excerpt"}``.
    ``domains`` and ``model`` are passed to :func:`search`. Pages on this
    machine or a private network are refused, since a model picks the
    addresses; ``private=True`` allows them."""

    def __init__(
        self, *, search: Callable[[str], Any] | None = None, domains: Iterable[str] | None = None, model: str | None = None,
        private: bool = False, timeout: float = 30,
    ):
        self.pages: dict[str, str] = {}  # address -> the page's text
        self.errors: dict[str, str] = {}  # address -> why it did not open
        self.searches: list[str] = []
        self._search, self._domains, self._model = search, [domains] if isinstance(domains, str) else list(domains or []), model
        self._private, self._timeout = private, timeout
        self._lock = threading.Lock()
        self._fetching: dict[str, threading.Lock] = {}

    def tools(self) -> dict[str, Any]:
        """``{"search": ..., "open_page": ...}`` for ``llm.run_tools(tools=...)``."""
        return {"search": self.search, "open_page": self.open_page}

    def search(self, query: str) -> Any:
        """Search the web. Returns up to 5 pages: url, title and an excerpt. Open a page before relying on what its excerpt says."""
        with self._lock:
            self.searches.append(query)
        if self._search is not None:
            return self._search(query)
        found = search(query, domains=self._domains or None, model=self._model)
        return [{**r, "excerpt": r["excerpt"][:1200]} for r in found]

    def open_page(self, url: str, find: list[str] | None = None, start: int = 0) -> str:
        """Open a web page or PDF and read its text. With find, returns the passages around each of those words or phrases; without it, the text from character start on."""
        text = self.text(url)
        if not find:
            start = max(0, min(int(start), len(text)))
            end = min(len(text), start + PAGE_CHARS)
            more = f"; more with start={end}" if end < len(text) else ""
            return f"[characters {start} to {end} of {len(text)}{more}]\n{text[start:end]}"
        flat, parts = text.lower(), [f"[{len(text)} characters]"]
        for phrase in [find] if isinstance(find, str) else find[:8]:
            words = str(phrase).split()
            at = [m.start() for m in re.finditer(r"\s+".join(map(re.escape, words)).lower(), flat)] if words else []
            if not at:
                parts.append(f"[{phrase}] is not on the page")
            shown = -1
            for i in at[:PASSAGES]:
                if i < shown:  # already in the passage before
                    continue
                shown = min(len(text), i + AROUND)
                parts.append(f"[{phrase}, at {i}] ...{text[max(0, i - AROUND):shown]}...")
            if len(at) > PASSAGES:
                parts.append(f"[{phrase}] is on the page {len(at)} times; the first {PASSAGES} are above")
        return "\n\n".join(parts)

    def text(self, url: str) -> str:
        """The whole text of the page at ``url``, fetched once. Raises :class:`PageError` when it does not open."""
        url = str(url).strip().split("#", 1)[0]
        with self._lock:
            one = self._fetching.setdefault(url, threading.Lock())
        with one:  # two calls for one page fetch it once
            if url in self.pages:
                return self.pages[url]
            if url in self.errors:
                raise PageError(self.errors[url])
            try:
                text = fetch(url, private=self._private, timeout=self._timeout)
            except PageError as e:
                self.errors[url] = str(e)
                raise
            self.pages[url] = text
            return text

    def check(self, url: str, quote: str, *, around: int = 600) -> Check:
        """Whether ``quote`` is on the page at ``url`` (as the reader saw it,
        or opened now), whatever the case, the spacing and the kind of quote
        marks and dashes. A quote that leaves words out with ``...`` is found
        when its parts are there in order. An empty quote is not."""
        try:
            text = self.text(url)
        except PageError as e:
            return Check(None, error=str(e))
        span = find_quote(text, quote)
        if span is None:
            return Check(False)
        return Check(True, passage=text[max(0, span[0] - around):span[1] + around])


def find_quote(text: str, quote: str) -> tuple[int, int] | None:
    """Where ``quote`` is in ``text`` (start, end), compared as
    :meth:`Reader.check` says; None when it is not there."""
    parts = [f" {p} " for p in (_plain(p)[0] for p in re.split(r"\.{3,}|…|\[\s*\.*\s*\]", str(quote))) if p]
    if not parts:
        return None
    flat, where = _plain(text)
    flat = f" {flat} "  # so a part, with a space at each end, matches whole words: 60 days is not in 160 days
    # From each place the first part is found: the others have to follow it, not too far off.
    begin = flat.find(parts[0])
    while begin >= 0:
        end = begin + len(parts[0])
        for part in parts[1:]:
            i = flat.find(part, end - 1, end + 5000)
            if i < 0:
                break
            end = i + len(part)
        else:
            return where[begin], where[end - 3] + 1
        begin = flat.find(parts[0], begin + 1)
    return None


def _plain(text: str) -> tuple[str, list[int]]:
    """``text`` with only its letters and digits, lower case and one space
    between words, and where each of those characters was in it."""
    out: list[str] = []
    where: list[int] = []
    gap = False
    for i, ch in enumerate(text):
        if ch == "\u00ad":  # a soft hyphen inside a word
            continue
        kept = [c for c in (ch if ch.isascii() else unicodedata.normalize("NFKC", ch)).lower() if c.isalnum()]
        if not kept:
            gap = True
            continue
        if gap and out:
            out.append(" ")
            where.append(i)
        gap = False
        out.extend(kept)
        where.extend([i] * len(kept))
    return "".join(out), where


def fetch(url: str, *, private: bool = False, timeout: float = 30) -> str:
    """The text of one web page, PDF or text file. Raises :class:`PageError`."""
    import httpx

    _check_address(url, private)
    try:
        with httpx.Client(headers={"User-Agent": USER_AGENT}, timeout=min(timeout, 20), follow_redirects=False,
                          **client_options(url)) as client:
            if not private:
                _connect_checked(client)
            until = time.monotonic() + timeout
            for _ in range(MAX_REDIRECTS + 1):
                with client.stream("GET", url) as r:
                    if r.is_redirect:
                        url = urljoin(url, r.headers["location"])
                        _check_address(url, private)
                        continue
                    if r.status_code >= 400:
                        raise PageError(f"{url} did not open: HTTP {r.status_code}")
                    body = bytearray()
                    for chunk in r.iter_bytes():
                        body += chunk
                        if len(body) > MAX_BYTES:
                            raise PageError(f"{url} is larger than {MAX_BYTES // 2**20} MB")
                        if time.monotonic() > until:
                            raise PageError(f"{url} did not finish loading within {timeout:g}s")
                    return _text(url, bytes(body), r.headers.get("content-type", ""), r.charset_encoding)
            raise PageError(f"{url} redirects too many times")
    except httpx.InvalidURL as e:
        raise PageError(f"{url} is not a web address: {e}") from e
    except httpx.HTTPError as e:
        raise PageError(f"{url} did not open: {type(e).__name__}{f': {e}' if str(e) else ''}") from e


def _text(url: str, body: bytes, content_type: str, charset: str | None) -> str:
    from .filetext import UnreadableFile, pages
    from .source_files import _decode_text_bytes, _strip_html_to_text

    kind = content_type.split(";", 1)[0].strip().lower()
    if kind == "application/pdf" or body[:5] == b"%PDF-":
        with tempfile.TemporaryDirectory(prefix="exuvia-page-") as d:
            path = Path(d) / "page.pdf"
            path.write_bytes(body)
            try:
                text = "\n\n".join(p["text"] for p in pages(path, "page.pdf", "application/pdf"))
            except UnreadableFile as e:
                raise PageError(f"{url}: {e}") from e
    elif kind.startswith("text/") or kind in ("", "application/xhtml+xml", "application/xml", "application/json"):
        try:
            text = body.decode(charset) if charset else _decode_text_bytes(body)[0]
        except (LookupError, UnicodeDecodeError):
            text = _decode_text_bytes(body)[0]
        if "html" in kind or re.match(r"\s*<(?:!doctype|html)", text, re.IGNORECASE):
            text = _strip_html_to_text(re.sub(r"(?s)<!--.*?-->", " ", text))
    else:
        raise PageError(f"{url} is {kind}, not a page of text")
    text = "\n".join(line for line in (" ".join(ln.split()) for ln in text.splitlines()) if line)
    if not text:
        raise PageError(f"{url} has no text (a scan, or a page that a browser has to build)")
    return text


# -- which addresses may be opened -------------------------------------------------
def _check_address(url: str, private: bool) -> None:
    try:
        parts = urlsplit(url)
    except ValueError as e:
        raise PageError(f"{url} is not a web address: {e}") from e
    if parts.scheme not in ("http", "https") or not parts.hostname:
        raise PageError(f"{url} is not a web address (http or https)")
    host = parts.hostname
    if private:
        return
    if loopback(host) or host.lower().endswith(".localhost") or is_private(host):
        raise PageError(f"{host} is this machine or a private address (web.Reader(private=True) opens those)")
    try:
        _addresses(host)
    except OSError:
        pass  # an HTTP proxy may know the name; the connection says if not


def _addresses(host: str) -> list[str]:
    found = list(dict.fromkeys(str(i[4][0]) for i in socket.getaddrinfo(host, None, proto=socket.IPPROTO_TCP)))
    if any(is_private(a) for a in found):
        raise PageError(f"{host} is at a private address (web.Reader(private=True) opens those)")
    return found


class _CheckedBackend:
    """An httpcore network backend that connects to an address it has just
    checked, so the name can't mean another one by then. (agent_mcp has the
    async one; TLS still checks the host's name.)"""

    def __init__(self, inner: Any):
        self._inner = inner

    def connect_tcp(self, host: str, port: int, **kw: Any) -> Any:
        last: Exception | None = None
        for addr in _addresses(host.strip("[]")):
            try:
                return self._inner.connect_tcp(addr, port, **kw)
            except Exception as e:  # noqa: BLE001 - the next address may answer
                last = e
        raise last or OSError(f"{host} has no address")

    def __getattr__(self, name: str) -> Any:
        return getattr(self._inner, name)


def _connect_checked(client: Any) -> None:
    """Only direct connections: a proxy looks the name up itself."""
    for transport in (client._transport, *client._mounts.values()):
        pool = getattr(transport, "_pool", None)
        if type(pool).__name__ == "ConnectionPool":
            pool._network_backend = _CheckedBackend(pool._network_backend)
