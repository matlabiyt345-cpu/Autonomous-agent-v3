"""web_fetch / web_search with an SSRF guard (no private/loopback/metadata addresses)."""
from __future__ import annotations

import ipaddress
import re
import socket
from html.parser import HTMLParser
from typing import Any, Dict, List
from urllib.parse import parse_qs, unquote, urljoin, urlparse

import requests

from .registry import tool

UA = "Mozilla/5.0 (compatible; AutonomousAgent/2.0)"
MAX_BYTES = 2_000_000


def check_url(url: str) -> str:
    """Return '' if safe to fetch, else the reason."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        return "only http(s) URLs are allowed"
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80), proto=socket.IPPROTO_TCP)
    except socket.gaierror:
        return f"cannot resolve host {u.hostname}"
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            return f"blocked address {ip} (private/internal hosts are not allowed)"
    return ""


class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "head", "nav", "footer", "form"}
    BLOCK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6", "pre", "section", "article", "table"}

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out: List[str] = []
        self.skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        elif tag in self.BLOCK:
            self.out.append("\n")
        if tag == "a" and not self.skip:
            href = dict(attrs).get("href")
            if href and href.startswith("http"):
                self.out.append(" ")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if not self.skip:
            self.out.append(data)


def html_to_text(html: str) -> str:
    p = _Text()
    p.feed(html)
    text = "".join(p.out)
    text = re.sub(r"[ \t\r\f\v]+", " ", text)
    return re.sub(r"\n\s*\n+", "\n\n", text).strip()


def _get(url: str, params=None, method="GET", data=None) -> requests.Response:
    for _ in range(4):                                  # manual redirects so each hop is re-validated
        bad = check_url(url)
        if bad:
            raise ValueError(bad)
        r = requests.request(method, url, params=params, data=data, headers={"User-Agent": UA}, timeout=20,
                             allow_redirects=False, stream=True)
        if r.is_redirect and r.headers.get("location"):
            url, params, method, data = urljoin(url, r.headers["location"]), None, "GET", None
            continue
        return r
    raise ValueError("too many redirects")


@tool("web_fetch", "Fetch a URL and return readable text (HTML stripped). For docs, issues, APIs.",
      {"url": ("str", True, "http(s) URL"), "max_chars": ("int", False, "default 12000")}, read_only=True)
def web_fetch(st, url: str, max_chars: int = 12000) -> Dict[str, Any]:
    try:
        r = _get(url)
        body = b""
        for chunk in r.iter_content(65536):
            body += chunk
            if len(body) > MAX_BYTES:
                break
        text = body.decode(r.encoding or "utf-8", errors="replace")
        ctype = r.headers.get("content-type", "")
        if "html" in ctype or text.lstrip().lower().startswith(("<!doctype", "<html")):
            text = html_to_text(text)
        max_chars = max(500, min(max_chars, 40000))
        return {"ok": r.status_code < 400, "status": r.status_code, "content": text[:max_chars] +
                ("\n...[truncated]" if len(text) > max_chars else "")}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}


@tool("web_search", "Search the web (DuckDuckGo). Returns titles, URLs, snippets.",
      {"query": ("str", True, ""), "max_results": ("int", False, "default 6")}, read_only=True)
def web_search(st, query: str, max_results: int = 6) -> Dict[str, Any]:
    try:
        r = _get("https://html.duckduckgo.com/html/", method="POST", data={"q": query})
        html = r.content.decode("utf-8", errors="replace")
        results = []
        for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)', html, re.S):
            href, title, rest = m.group(1), re.sub(r"<[^>]+>", "", m.group(2)), m.group(3)
            if "uddg=" in href:
                href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
            sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', rest, re.S)
            snippet = re.sub(r"<[^>]+>", "", sn.group(1)).strip() if sn else ""
            results.append({"title": title.strip(), "url": href, "snippet": snippet[:300]})
            if len(results) >= max(1, min(max_results, 10)):
                break
        if not results:
            return {"ok": False, "error": "no results (search endpoint may be rate-limiting); try web_fetch on a known URL"}
        return {"ok": True, "results": results}
    except Exception as exc:
        return {"ok": False, "error": str(exc)}
