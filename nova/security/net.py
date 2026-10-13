"""Safe web reading for research.

Nova reads web pages as *data* (never runs them). Protections:
  * Every URL - including every redirect hop - passes validate_url
    (https only, no IPs/localhost, no downloads, blocked domains...).
  * The host's DNS answer is checked: if a public name points at a private
    or local address (a trick to reach your router or PC), it's refused.
  * Only text/HTML/JSON responses; anything else (files, programs) is refused.
  * Size cap (1.5 MB) and timeouts, no cookies, no logins.
  * Text is extracted and scripts/styles are thrown away.
"""
from __future__ import annotations
import ipaddress
import re
import socket
from dataclasses import dataclass
from urllib.parse import urljoin, urlparse

from . import validators

MAX_BYTES = 1_500_000
TIMEOUT = 10.0
MAX_REDIRECTS = 4
ALLOWED_TYPES = ("text/html", "text/plain", "application/xhtml+xml", "application/json")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) NovaAssistant/0.3"


class FetchError(Exception):
    pass


@dataclass
class Page:
    url: str
    title: str
    text: str
    content_type: str


def host_resolves_publicly(host: str, resolver=socket.getaddrinfo) -> bool:
    try:
        infos = resolver(host, 443, proto=socket.IPPROTO_TCP)
    except OSError:
        raise FetchError(f"Couldn't find the website {host}.")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0].split("%")[0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved or ip.is_multicast \
                or ip.is_unspecified:
            return False
    return True


class SafeFetcher:
    def __init__(self, blocked_domains: list[str], client=None, resolver=socket.getaddrinfo):
        self.blocked = blocked_domains
        self.resolver = resolver
        self._client = client

    def _get_client(self):
        if self._client is None:
            import httpx
            self._client = httpx.Client(timeout=TIMEOUT, follow_redirects=False,
                                        headers={"User-Agent": USER_AGENT, "Accept-Language": "en"})
        return self._client

    def check(self, url: str) -> None:
        v = validators.validate_url(url, set(), self.blocked)
        if not v.allowed:
            raise FetchError(v.reason)
        host = urlparse(url).hostname or ""
        if not host_resolves_publicly(host, self.resolver):
            raise FetchError(f"{host} points to a private/local network address, so I won't read it.")

    def get(self, url: str, params: dict | None = None) -> tuple[str, str, str]:
        """Return (final_url, content_type, body_text)."""
        client = self._get_client()
        for _ in range(MAX_REDIRECTS + 1):
            self.check(url)
            with client.stream("GET", url, params=params) as r:
                params = None
                if r.status_code in (301, 302, 303, 307, 308):
                    loc = r.headers.get("location")
                    if not loc:
                        raise FetchError("The site sent a broken redirect.")
                    url = urljoin(url, loc)
                    continue
                if r.status_code >= 400:
                    raise FetchError(f"The site answered with error {r.status_code}.")
                ctype = r.headers.get("content-type", "").split(";")[0].strip().lower()
                if not ctype.startswith(ALLOWED_TYPES):
                    raise FetchError(f"That link is a {ctype or 'unknown'} file, not a web page, so I didn't open it.")
                body, size = [], 0
                for chunk in r.iter_bytes():
                    size += len(chunk)
                    if size > MAX_BYTES:
                        break
                    body.append(chunk)
                raw = b"".join(body)
                enc = r.encoding or "utf-8"
                return str(r.url) if hasattr(r, "url") else url, ctype, raw.decode(enc, errors="replace")
        raise FetchError("Too many redirects.")

    def page(self, url: str, max_chars: int = 5000) -> Page:
        final, ctype, body = self.get(url)
        if ctype == "application/json":
            return Page(final, final, body[:max_chars], ctype)
        title, text = html_to_text(body) if "html" in ctype else ("", body)
        return Page(final, title or final, text[:max_chars], ctype)


def html_to_text(html: str) -> tuple[str, str]:
    try:
        from bs4 import BeautifulSoup
    except ImportError:
        text = re.sub(r"<(script|style)[^>]*>.*?</\1>", " ", html, flags=re.S | re.I)
        text = re.sub(r"<[^>]+>", " ", text)
        return "", re.sub(r"\s+", " ", text).strip()
    soup = BeautifulSoup(html, "html.parser")
    title = soup.title.get_text(strip=True) if soup.title else ""
    for tag in soup(["script", "style", "noscript", "nav", "footer", "header", "form", "svg",
                     "iframe", "aside", "button", "input", "select", "template"]):
        tag.decompose()
    main = soup.find("main") or soup.find("article") or soup.body or soup
    lines = [re.sub(r"\s+", " ", l).strip() for l in main.get_text("\n").splitlines()]
    text = "\n".join(l for l in lines if len(l) >= 2)
    return title[:200], text
