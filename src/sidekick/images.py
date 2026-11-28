"""カードのURLから og:image を取る。Claude(API)は通さないのでトークンは増えない。

LLMや検索結果由来のURLにサーバーからアクセスするため、内部ネットワーク宛て(SSRF)は拒否する。
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import urllib.error
import urllib.request
from html.parser import HTMLParser
from urllib.parse import urljoin, urlparse

MAX_BYTES = 400_000
TIMEOUT_SEC = 4
UA = "Mozilla/5.0 (compatible; SidekickPersonal/0.1)"
_cache: dict[str, str | None] = {}


def _safe_url(url: str) -> bool:
    p = urlparse(url)
    if p.scheme not in ("http", "https") or not p.hostname:
        return False
    if p.port not in (None, 80, 443):
        return False
    try:
        infos = socket.getaddrinfo(p.hostname, None)
    except OSError:
        return False
    return bool(infos) and all(ipaddress.ip_address(i[4][0]).is_global for i in infos)


class _SafeRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _safe_url(newurl):
            raise urllib.error.URLError("unsafe redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


class _OgParser(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.image: str | None = None

    def handle_starttag(self, tag, attrs):
        if tag != "meta" or self.image:
            return
        a = {k: v for k, v in attrs if v is not None}
        if a.get("property") in ("og:image", "og:image:url") or a.get("name") == "twitter:image":
            self.image = a.get("content")


def _fetch_sync(url: str) -> str | None:
    if not _safe_url(url):
        return None
    opener = urllib.request.build_opener(_SafeRedirect)
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "text/html"})
    with opener.open(req, timeout=TIMEOUT_SEC) as r:
        if "html" not in (r.headers.get("Content-Type") or ""):
            return None
        raw = r.read(MAX_BYTES)
        base = r.geturl()
    parser = _OgParser()
    parser.feed(raw.decode("utf-8", errors="ignore"))
    if not parser.image:
        return None
    img = urljoin(base, parser.image)
    return img if urlparse(img).scheme in ("http", "https") else None


async def og_image(url: str | None) -> str | None:
    if not url:
        return None
    if url in _cache:
        return _cache[url]
    try:
        img = await asyncio.wait_for(asyncio.to_thread(_fetch_sync, url), TIMEOUT_SEC + 1)
    except Exception:  # 画像は付加情報。失敗しても何もしない
        img = None
    if len(_cache) > 200:
        _cache.clear()
    _cache[url] = img
    return img
