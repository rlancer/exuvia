"""exuvia.web: searching, opening pages, and checking a quote against the page."""

import http.server
import json
import subprocess
import sys
import threading
import types

import pytest

import exuvia
from exuvia import llm, web

HTML = """<!doctype html><html><head><title>T</title><style>p {color: red}</style><!-- <p>hidden note</p> --></head>
<body><h1>Section 4</h1><p>The &ldquo;controller&rdquo; shall have <b>60</b>&nbsp;days to cure
the violation.</p><script>var x = "scripted";</script><p>%s</p><p>This Act takes effect July&nbsp;1, 2024.</p></body></html>""" % (
    "Filler sentence. " * 900)


@pytest.fixture
def site():
    hits = []

    class Handler(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            hits.append((self.path, self.headers["User-Agent"]))
            path = self.path
            if path.startswith("/to/"):
                self.send_response(302)
                self.send_header("Location", {"/to/page": "/page", "/to/loop": "/to/loop", "/to/file": "file:///etc/passwd"}[path])
                self.end_headers()
                return
            kinds = {"/page": ("text/html; charset=utf-8", HTML.encode()), "/latin": ("text/html", b"<html><p>caf\xe9"),
                     "/pdf": ("application/pdf", pdf("Thresholds: 35,000 consumers")), "/bad.pdf": ("application/pdf", b"%PDF-1.4 no"),
                     "/image": ("image/png", b"\x89PNG"), "/empty": ("text/html", b"<html><script>app()</script></html>"),
                     "/big": ("text/plain", b"x" * 3000)}
            kind, body = kinds.get(path, ("text/plain", b"no"))
            self.send_response(200 if path in kinds else 404)
            self.send_header("Content-Type", kind)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield types.SimpleNamespace(url=f"http://127.0.0.1:{server.server_port}", hits=hits)
    server.shutdown()
    server.server_close()


def pdf(text: str) -> bytes:
    stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>", b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(stream), stream), b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    out, at = b"%PDF-1.4\n", []
    for i, o in enumerate(objects, 1):
        at.append(len(out))
        out += b"%d 0 obj\n%s\nendobj\n" % (i, o)
    xref = b"xref\n0 6\n0000000000 65535 f \n" + b"".join(b"%010d 00000 n \n" % a for a in at)
    return out + xref + b"trailer << /Size 6 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF" % len(out)


def test_a_page_is_read_as_text_once_and_a_quote_is_checked_against_it(site):
    r = web.Reader(private=True)
    text = r.text(site.url + "/page")
    assert "scripted" not in text and "color" not in text and "hidden note" not in text
    said = r.check(site.url + "/page#s4", 'the "controller" shall have 60 days to  CURE the violation')
    assert said.found and said.status == "on the page" and "Section 4" in said.passage
    assert r.check(site.url + "/page", "shall have 30 days to cure").status == "not on the page"
    assert r.check(site.url + "/page", "").found is False
    gone = r.check(site.url + "/none", "anything")
    assert gone.found is None and gone.status == "page did not open" and "404" in gone.error
    assert r.check(site.url + "/none", "anything").found is None
    assert [p for p, _ in site.hits] == ["/page", "/none"]  # once each, the failure too
    assert "exuvia-reader" in site.hits[0][1]
    assert list(r.pages) == [site.url + "/page"] and list(r.errors) == [site.url + "/none"]


@pytest.mark.parametrize("quote, there", [
    ("days to cure", True),
    ("60 days … takes effect July 1, 2024", True),
    ("takes effect July 1, 2024 ... 60 days", False),  # in the other order
    ("[...] 60 days to cure [...]", True),
    ("...", False),
    ("160 days", False),
])
def test_find_quote(quote, there):
    text = "Has 60 days to cure; later, 60 days\u2014as amended\u2014and it takes ef\u00adfect July\u00a01, 2024."
    span = web.find_quote(text, quote)
    assert (span is not None) is there


def test_a_quote_has_to_match_whole_words():
    assert web.find_quote("within 160 days", "60 days") is None
    assert web.find_quote("within 60 days", "60 day") is None
    assert web.find_quote("(60 days)", "60 days") == (1, 8)


def test_open_page_reads_on_and_finds(site):
    r = web.Reader(private=True)
    url = site.url + "/page"
    first = r.open_page(url)
    n = len(r.pages[url])
    assert first.startswith(f"[characters 0 to 6000 of {n}; more with start=6000]")
    assert f"[characters {n - 10} to {n} of {n}]" in r.open_page(url, start=n - 10)
    found = r.open_page(url, find=["takes  effect", "sunset", "Filler"])
    assert "This Act takes effect July 1, 2024" in found and "[sunset] is not on the page" in found
    assert "is on the page 900 times; the first 3 are above" in found
    tools = {k: llm._tool(k, v) for k, v in r.tools().items()}  # a model can be given them
    assert set(tools) == {"search", "open_page"} and tools["open_page"].wire()["input_schema"]["required"] == ["url"]


def test_other_kinds_of_page(site, monkeypatch):
    r = web.Reader(private=True)
    assert r.check(site.url + "/pdf", "35,000 consumers").found
    assert "café" in r.text(site.url + "/latin")
    assert r.check(site.url + "/to/page", "60 days").found
    monkeypatch.setattr(web, "MAX_BYTES", 2000)
    for path, said in (("/bad.pdf", "PDF"), ("/image", "image/png"), ("/empty", "has no text"), ("/to/loop", "too many times"),
                       ("/to/file", "not a web address"), ("/big", "larger than")):
        with pytest.raises(web.PageError, match=said):
            r.text(site.url + path)
    for url in ("ftp://example.com/x", "example.com", "http://", "http://[bad"):
        with pytest.raises(web.PageError):
            r.text(url)


def test_a_model_cannot_open_pages_of_this_machine_or_network(site, monkeypatch):
    r = web.Reader()
    for url in (site.url + "/page", "http://localhost/x", "http://a.localhost/", "http://10.1.2.3/", "http://169.254.169.254/latest",
                "http://[::1]/", "http://[::ffff:127.0.0.1]/"):
        with pytest.raises(web.PageError, match="this machine or a private address"):
            r.text(url)
    # A public name for a private address, seen before the call; and one that turns into it for the connection.
    real = web.socket.getaddrinfo
    answers: list[str] = []

    def lookup(host, *a, **kw):
        return [(2, 1, 6, "", (answers.pop(0), 0))] if host == "rebind.example" else real(host, *a, **kw)

    monkeypatch.setattr(web.socket, "getaddrinfo", lookup)
    for v in ("HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.delenv(v, raising=False)
    for answers[:] in (["127.0.0.1"], ["93.184.216.34", "127.0.0.1"]):
        with pytest.raises(web.PageError, match="is at a private address"):
            web.fetch(site.url.replace("127.0.0.1", "rebind.example") + "/page")
    assert site.hits == []


# -- search -----------------------------------------------------------------------
@pytest.fixture
def openrouter(monkeypatch):
    """OpenRouter as the endpoint; ``.sent`` is what was asked of it, ``.reply`` what it says."""
    import openai

    monkeypatch.setattr(llm, "_repl_meter", llm._Meter())
    monkeypatch.setattr(llm, "resolve_endpoint", lambda: llm.Endpoint("openrouter", "m/default", api_key="k", base_url="http://x"))
    cite = {"url": "https://a.gov/1", "title": "One", "content": "about one"}
    message = types.SimpleNamespace(content="", annotations=[{"type": "url_citation", "url_citation": c} for c in (
        cite, {"url": "https://a.gov/2", "title": "Two", "content": "x" * 3000}, cite)])
    usage = types.SimpleNamespace(prompt_tokens=900, completion_tokens=3, prompt_tokens_details=None, cost=0.0071)
    state = types.SimpleNamespace(sent=[], usage=usage)

    class Client:
        def __init__(self, **kw):
            self.chat = types.SimpleNamespace(completions=self)

        def create(self, **kw):
            state.sent.append(kw)
            return types.SimpleNamespace(choices=[types.SimpleNamespace(message=message, finish_reason="length")], usage=usage)

    monkeypatch.setattr(openai, "OpenAI", Client)
    return state


def test_search_on_openrouter_returns_the_pages_and_counts_their_cost(openrouter):
    found = web.search("privacy  act", 2, domains=["a.gov"], model="m/cheap")
    assert found[0] == {"url": "https://a.gov/1", "title": "One", "excerpt": "about one"} and len(found) == 2
    sent = openrouter.sent[0]
    assert sent["model"] == "m/cheap" and sent["messages"][0]["content"] == "privacy act"
    assert sent["extra_body"]["plugins"] == [{"id": "web", "engine": "exa", "max_results": 2, "include_domains": ["a.gov"]}]
    assert llm.spent()["cost"] == pytest.approx(0.0071)
    llm.limit(cost=0.005)
    with pytest.raises(llm.LimitReached):
        web.search("again")
    assert len(openrouter.sent) == 1


def test_a_reader_searches_with_its_settings_or_ones_own_function(openrouter):
    r = web.Reader(domains="a.gov", model="m/x")
    found = r.search("q")
    assert len(found[1]["excerpt"]) == 1200 and r.searches == ["q"]
    assert openrouter.sent[0]["model"] == "m/x" and openrouter.sent[0]["extra_body"]["plugins"][0]["include_domains"] == ["a.gov"]
    mine = web.Reader(search=lambda q: [{"url": "u", "title": q, "excerpt": ""}])
    assert mine.search("q2")[0]["title"] == "q2" and len(openrouter.sent) == 1


def test_search_says_what_it_needs(monkeypatch):
    for bad in ({"query": " "}, {"query": "q", "results": 0}, {"query": "q", "results": 99}, {"query": "q", "results": True}):
        with pytest.raises(ValueError):
            web.search(**bad)
    monkeypatch.setattr(llm, "resolve_endpoint", lambda: llm.Endpoint("openai", "m", api_key="k", base_url="http://x"))
    with pytest.raises(llm.LLMError, match=r"web.Reader\(search=...\)"):
        web.search("q")


@pytest.mark.parametrize("error", [None, "max_uses_exceeded"])
def test_search_on_anthropic(monkeypatch, error):
    import anthropic

    ns = types.SimpleNamespace
    results = [ns(url="https://a.gov/1", title="One"), ns(url="https://b.gov/2", title="Two")]
    cited = ns(url="https://b.gov/2", title="Two", cited_text="said so")
    message = ns(stop_reason="end_turn", usage=ns(input_tokens=5, output_tokens=5), content=[
        ns(type="web_search_tool_result", content=ns(error_code=error) if error else results),
        ns(type="text", text="", citations=None if error else [cited])])
    sent = {}
    client = ns(messages=ns(create=lambda **kw: sent.update(kw) or message))
    monkeypatch.setattr(anthropic, "Anthropic", lambda: client)
    monkeypatch.setattr(llm, "_repl_meter", llm._Meter())
    monkeypatch.setattr(llm, "resolve_endpoint", lambda: llm.Endpoint("anthropic", "claude", api_key="k"))
    if error:
        with pytest.raises(llm.LLMError, match=error):
            web.search("q")
        return
    assert web.search("q", domains=["a.gov"]) == [
        {"url": "https://a.gov/1", "title": "One", "excerpt": ""}, {"url": "https://b.gov/2", "title": "Two", "excerpt": "said so"}]
    assert sent["tools"][0]["allowed_domains"] == ["a.gov"] and json.dumps(sent["tools"])
    assert exuvia._runtime is None


def test_a_thread_that_is_loading_httpx_does_not_break_a_model_call():
    """#1006, in a process where nothing has loaded httpx yet, and loading it takes a while."""
    script = """
import importlib.abc, sys, threading, time

class Slow(importlib.abc.MetaPathFinder):
    def find_spec(self, name, path=None, target=None):
        if name.startswith("httpx."):
            halfway.set()
            time.sleep(0.05)

halfway = threading.Event()
from exuvia import llm
import openai
assert "httpx" not in sys.modules
sys.meta_path.insert(0, Slow())
threading.Thread(target=lambda: __import__("httpx")).start()
assert halfway.wait(30)
llm.openai_sdk().OpenAI(api_key="x", base_url="http://127.0.0.1:9")
"""
    done = subprocess.run([sys.executable, "-c", script], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
