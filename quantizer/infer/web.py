"""Web access for the model: a search, and a page reader that turns HTML into plain text."""

from __future__ import annotations

import html
import ipaddress
import json
import re
import socket
import urllib.error
import urllib.parse
import urllib.request
from html.parser import HTMLParser

from .. import __version__

UA = f"Mozilla/5.0 (compatible; EnkefalosIQ/{__version__}; local assistant)"
MAX_BYTES = 3_000_000
MAX_TEXT = 40_000


class WebError(Exception):
    pass


def _public(url: str) -> str:
    """Only http(s) to public addresses: the model must not reach this computer's own services."""
    u = urllib.parse.urlsplit(url.strip())
    if u.scheme not in ("http", "https") or not u.hostname:
        raise WebError("Only http and https addresses can be read.")
    try:
        infos = socket.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80))
    except socket.gaierror:
        raise WebError(f"Could not find {u.hostname}.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast or ip.is_unspecified:
            raise WebError(f"{u.hostname} is a local or private address. It cannot be read.")
    return url.strip()


class _NoLocalRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _public(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


_opener = urllib.request.build_opener(_NoLocalRedirects)


def _get(url: str, timeout: float = 20, data: bytes | None = None, headers: dict | None = None) -> tuple[bytes, str, str]:
    req = urllib.request.Request(url, data=data, headers={"User-Agent": UA, "Accept-Language": "en", **(headers or {})})
    try:
        with _opener.open(req, timeout=timeout) as r:
            body = r.read(MAX_BYTES + 1)
            return body[:MAX_BYTES], r.headers.get("Content-Type", ""), r.geturl()
    except urllib.error.HTTPError as e:
        raise WebError(f"The site answered {e.code} {e.reason}.")
    except urllib.error.URLError as e:
        raise WebError(f"Could not reach the site: {e.reason}.")
    except (TimeoutError, socket.timeout):
        raise WebError("The site took too long to answer.")


# ---- HTML to text --------------------------------------------------------------------------------------

class _Text(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg", "template", "iframe", "head", "nav", "footer", "form"}
    BLOCK = {"p", "div", "section", "article", "main", "br", "li", "tr", "table", "ul", "ol", "pre", "blockquote",
             "h1", "h2", "h3", "h4", "h5", "h6", "header", "figure", "dt", "dd"}

    def __init__(self, base: str):
        super().__init__(convert_charrefs=True)
        self.base, self.out, self.skip, self.title, self.in_title, self.href = base, [], 0, "", False, None
        self.pre = 0

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self.skip += 1
        if tag == "title":
            self.in_title = True
        if self.skip:
            return
        if tag in self.BLOCK:
            self.out.append("\n")
        if tag in ("h1", "h2", "h3", "h4"):
            self.out.append("#" * int(tag[1]) + " ")
        elif tag == "li":
            self.out.append("- ")
        elif tag == "pre":
            self.pre += 1
            self.out.append("```\n")
        elif tag == "a":
            href = dict(attrs).get("href")
            if href and not href.startswith(("javascript:", "#")):
                self.href = urllib.parse.urljoin(self.base, href)
                self.out.append("[")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self.skip:
            self.skip -= 1
        if tag == "title":
            self.in_title = False
        if self.skip:
            return
        if tag == "a" and self.href:
            self.out.append(f"]({self.href})")
            self.href = None
        elif tag == "pre" and self.pre:
            self.pre -= 1
            self.out.append("\n```\n")
        elif tag in self.BLOCK:
            self.out.append("\n")

    def handle_data(self, data):
        if self.in_title:
            self.title += data
        if self.skip:
            return
        self.out.append(data if self.pre else re.sub(r"\s+", " ", data))

    def text(self) -> str:
        t = "".join(self.out)
        t = re.sub(r"\[\s*\]\([^)]*\)", "", t)
        t = re.sub(r"[ \t]+\n", "\n", t)
        return re.sub(r"\n{3,}", "\n\n", t).strip()


def html_to_text(body: str, base: str) -> tuple[str, str]:
    p = _Text(base)
    p.feed(body)
    p.close()
    return p.title.strip(), p.text()


def fetch(url: str, start: int = 0) -> str:
    url = _public(url)
    body, ctype, final = _get(url)
    charset = re.search(r"charset=([\w-]+)", ctype)
    text = body.decode(charset.group(1) if charset else "utf-8", "replace")
    if "html" in ctype or text.lstrip()[:15].lower().startswith(("<!doctype", "<html")):
        title, text = html_to_text(text, final)
    elif "json" in ctype:
        title = ""
        try:
            text = json.dumps(json.loads(text), indent=1)[:MAX_TEXT * 2]
        except ValueError:
            pass
    elif ctype.startswith("text/") or not ctype:
        title = ""
    else:
        raise WebError(f"This page is {ctype.split(';')[0]}, not text.")
    start = max(0, int(start or 0))
    piece = text[start:start + MAX_TEXT]
    more = f"\n\n… {len(text) - start - MAX_TEXT} more characters. Read on with start={start + MAX_TEXT}." \
        if len(text) > start + MAX_TEXT else ""
    head = f"{title}\n{final}\n\n" if title else f"{final}\n\n"
    return head + piece + more


# ---- search -----------------------------------------------------------------------------------------

def search(query: str, settings: dict, count: int = 8) -> list[dict]:
    query = query.strip()
    if not query:
        raise WebError("The search is empty.")
    count = max(1, min(int(count or 8), 15))
    provider = settings.get("search_provider") or "duckduckgo"
    if provider == "brave" and settings.get("brave_key"):
        body, _, _ = _get("https://api.search.brave.com/res/v1/web/search?" + urllib.parse.urlencode({"q": query, "count": count}),
                          headers={"Accept": "application/json", "X-Subscription-Token": settings["brave_key"]})
        data = json.loads(body)
        return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": _strip(r.get("description", ""))}
                for r in data.get("web", {}).get("results", [])[:count]]
    if provider == "searxng" and settings.get("searxng_url"):
        base = settings["searxng_url"].rstrip("/")
        body, _, _ = _get(f"{base}/search?" + urllib.parse.urlencode({"q": query, "format": "json"}))
        data = json.loads(body)
        return [{"title": r.get("title", ""), "url": r.get("url", ""), "snippet": r.get("content", "")}
                for r in data.get("results", [])[:count]]
    return _duckduckgo(query, count)


def _strip(s: str) -> str:
    return html.unescape(re.sub(r"<[^>]+>", "", s or "")).strip()


def _duckduckgo(query: str, count: int) -> list[dict]:
    body, _, _ = _get("https://html.duckduckgo.com/html/", data=urllib.parse.urlencode({"q": query}).encode(),
                      headers={"Content-Type": "application/x-www-form-urlencoded"})
    page = body.decode("utf-8", "replace")
    out = []
    for m in re.finditer(r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>(.*?)(?=<a[^>]+class="result__a"|$)',
                         page, re.S):
        href = html.unescape(m.group(1))
        q = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)
        url = q.get("uddg", [href])[0]
        if url.startswith("//"):
            url = "https:" + url
        sn = re.search(r'class="result__snippet"[^>]*>(.*?)</a>', m.group(3), re.S)
        if "duckduckgo.com/y.js" in url:  # an advert
            continue
        out.append({"title": _strip(m.group(2)), "url": url, "snippet": _strip(sn.group(1)) if sn else ""})
        if len(out) >= count:
            break
    if not out:
        raise WebError("The search returned no results, or the search site refused it. Try again, or set another "
                       "search service in Settings.")
    return out
