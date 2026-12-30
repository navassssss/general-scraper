"""Polite crawler: robots.txt, rate limits, honest user agent, no sign-in or bot-check bypass."""
from __future__ import annotations

import ipaddress
import socket
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from urllib.parse import urljoin, urlparse, urldefrag
from urllib.robotparser import RobotFileParser

import requests
from bs4 import BeautifulSoup, UnicodeDammit

from .extract import extract

VERSION = "1.0.0"
# When each site was last asked for a page, shared by every Scraper in this process.
_LAST_HIT: dict[str, float] = {}
_HOST_LOCK = threading.Lock()

DEFAULT_AGENT = f"GeneralScraper/{VERSION} (+polite personal scraper; respects robots.txt)"


@dataclass
class ScrapeConfig:
    start_url: str
    max_depth: int = 0              # 0 = only the start page
    max_pages: int = 20
    delay: float = 1.0              # seconds between requests to the same site (minimum 0.5)
    same_domain: bool = True        # only follow links on the start URL's host
    follow_selector: str | None = None   # only follow links matching this CSS selector
    url_contains: str | None = None      # only follow links whose URL contains this text
    fields: list[str] = field(default_factory=list)   # "name=css@attr" specs
    item_selector: str | None = None      # repeat fields for each matching element
    user_agent: str = DEFAULT_AGENT
    contact: str | None = None      # optional contact (URL or email) added to the user agent
    timeout: float = 45.0           # seconds to wait for a page to answer
    connect_timeout: float = 10.0   # seconds to wait for the connection itself
    retries: int = 1                # extra tries after a timeout or dropped connection
    max_bytes: int = 5_000_000
    allow_private: bool = False     # allow localhost / private network addresses
    include_html: bool = False


class RobotsCache:
    """Fetches and caches robots.txt per site."""

    def __init__(self, session: requests.Session, agent: str, timeout):
        self.session, self.agent, self.timeout = session, agent, timeout
        self._cache: dict[str, RobotFileParser] = {}
        self.errors: dict[str, str] = {}   # site -> why robots.txt couldn't be read

    def _parser(self, url: str) -> RobotFileParser:
        p = urlparse(url)
        root = f"{p.scheme}://{p.netloc}"
        if root in self._cache:
            return self._cache[root]
        rp = RobotFileParser()
        robots_url = root + "/robots.txt"
        rp.set_url(robots_url)
        try:
            try:
                resp = self.session.get(robots_url, timeout=self.timeout)
            except (requests.Timeout, requests.ConnectionError):
                time.sleep(2)
                resp = self.session.get(robots_url, timeout=self.timeout)
            if resp.status_code in (401, 403):
                rp.disallow_all = True          # site keeps robots.txt private: treat as "no"
            elif resp.status_code >= 400:
                rp.allow_all = True             # no robots.txt: crawling is allowed
            else:
                rp.parse(resp.text.splitlines())
        except requests.RequestException as exc:
            rp.disallow_all = True              # can't check the rules: don't crawl
            self.errors[root] = _friendly_error(exc)
        self._cache[root] = rp
        return rp

    def allowed(self, url: str) -> bool:
        return self._parser(url).can_fetch(self.agent, url)

    def crawl_delay(self, url: str) -> float | None:
        rp = self._parser(url)
        try:
            d = rp.crawl_delay(self.agent)
        except AttributeError:
            d = None
        return float(d) if d else None


def _is_private_host(host: str) -> bool:
    try:
        infos = socket.getaddrinfo(host, None)
    except socket.gaierror:
        return False
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_reserved:
            return True
    return False


def _friendly_error(exc: Exception) -> str:
    if isinstance(exc, requests.exceptions.SSLError):
        return "the site's security certificate couldn't be checked"
    if isinstance(exc, requests.ConnectTimeout):
        return "couldn't connect to the site in time"
    if isinstance(exc, requests.ReadTimeout):
        return ("the site didn't answer in time; it may be slow right now, or it may hold back "
                "requests from servers like this one")
    if isinstance(exc, requests.ConnectionError):
        return "couldn't reach the site (it may be down, or the address may be wrong)"
    if isinstance(exc, requests.TooManyRedirects):
        return "the site redirected too many times"
    return str(exc)


class Scraper:
    def __init__(self, config: ScrapeConfig, log=print):
        self.cfg = config
        self.log = log
        agent = config.user_agent
        if config.contact:
            agent = f"{agent} contact: {config.contact}"
        self.agent = agent
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": agent,
            "Accept": "text/html,application/xhtml+xml;q=0.9,*/*;q=0.5",
            "Accept-Language": "en;q=0.9,*;q=0.5",
        })
        self.robots = RobotsCache(self.session, agent, (config.connect_timeout, config.timeout))
        self._stopped_hosts: set[str] = set()

    # ---- politeness -------------------------------------------------------
    def _wait_turn(self, url: str) -> None:
        """Wait our turn for this site. The wait is shared by every scrape in this
        process (the web page's background loading included), so several runs at
        once still keep to one request per delay for each site."""
        host = urlparse(url).netloc
        delay = max(self.cfg.delay, 0.5)
        robots_delay = self.robots.crawl_delay(url)
        if robots_delay:
            delay = max(delay, robots_delay)
        while True:
            with _HOST_LOCK:
                last = _LAST_HIT.get(host)
                now = time.monotonic()
                wait = 0 if last is None else delay - (now - last)
                if wait <= 0:
                    _LAST_HIT[host] = now
                    return
            time.sleep(wait)

    def _check_url(self, url: str) -> str | None:
        p = urlparse(url)
        if p.scheme not in ("http", "https") or not p.hostname:
            return "not an http(s) URL"
        if not self.cfg.allow_private and _is_private_host(p.hostname):
            return "private or local network address (use --allow-private to permit)"
        if p.netloc in self._stopped_hosts:
            return "site asked us to slow down or refused access; stopped crawling it"
        if not self.robots.allowed(url):
            root = f"{p.scheme}://{p.netloc}"
            if root in self.robots.errors:
                return f"couldn't read the site's robots.txt, so it wasn't scraped: {self.robots.errors[root]}"
            return "disallowed by robots.txt"
        return None

    # ---- fetching ---------------------------------------------------------
    def fetch(self, url: str) -> dict:
        reason = self._check_url(url)
        if reason:
            return {"url": url, "skipped": reason}
        self._wait_turn(url)
        resp = None
        for attempt in range(self.cfg.retries + 1):
            try:
                resp = self.session.get(url, timeout=(self.cfg.connect_timeout, self.cfg.timeout),
                                        stream=True, allow_redirects=True)
                break
            except (requests.Timeout, requests.ConnectionError) as exc:
                if attempt < self.cfg.retries:
                    self.log(f"  -> {_friendly_error(exc)}; trying once more")
                    time.sleep(max(self.cfg.delay, 2) * (attempt + 1))
                    continue
                return {"url": url, "error": _friendly_error(exc)}
            except requests.RequestException as exc:
                return {"url": url, "error": _friendly_error(exc)}

        host = urlparse(url).netloc
        if resp.status_code == 429:
            self._stopped_hosts.add(host)
            resp.close()
            return {"url": url, "status": 429, "skipped": "rate limited by the site (429); stopped crawling it"}
        if resp.status_code in (401, 402, 403, 407, 451):
            resp.close()
            return {"url": url, "status": resp.status_code,
                    "skipped": "site requires sign-in, payment or refused access"}
        if resp.status_code >= 400:
            resp.close()
            return {"url": url, "status": resp.status_code, "error": f"HTTP {resp.status_code}"}

        # Redirect to another URL: check the final one against robots.txt too.
        final_url = resp.url
        if final_url != url:
            reason = self._check_url(final_url)
            if reason:
                resp.close()
                return {"url": url, "final_url": final_url, "skipped": f"redirect target: {reason}"}

        ctype = resp.headers.get("Content-Type", "")
        if "html" not in ctype and "xml" not in ctype:
            resp.close()
            return {"url": url, "status": resp.status_code, "content_type": ctype,
                    "skipped": "not an HTML page"}

        chunks, size = [], 0
        for chunk in resp.iter_content(65536):
            size += len(chunk)
            if size > self.cfg.max_bytes:
                resp.close()
                return {"url": url, "skipped": f"page larger than {self.cfg.max_bytes} bytes"}
            chunks.append(chunk)
        raw = b"".join(chunks)
        if "charset=" in ctype.lower():
            html = raw.decode(resp.encoding or "utf-8", errors="replace")
        else:  # no charset in the header: let the page's <meta charset> or byte sniffing decide
            html = UnicodeDammit(raw, is_html=True).unicode_markup or raw.decode("utf-8", errors="replace")

        data = extract(html, final_url, self.cfg.fields, self.cfg.item_selector)
        data["status"] = resp.status_code
        if final_url != url:
            data["requested_url"] = url
        if self.cfg.include_html:
            data["html"] = html
        data["_html_for_links"] = html
        return data

    # ---- crawling ---------------------------------------------------------
    def _next_links(self, page: dict) -> list[str]:
        html = page.pop("_html_for_links", None)
        if html is None or "skipped" in page:
            return []
        base = page.get("url")
        if self.cfg.follow_selector:
            soup = BeautifulSoup(html, "lxml")
            urls = []
            for el in soup.select(self.cfg.follow_selector):
                a = el if el.name == "a" else el.find("a", href=True)
                if a is not None and a.get("href"):
                    urls.append(urldefrag(urljoin(base, a["href"]))[0])
        else:
            urls = [l["url"] for l in page.get("links", [])]
        start_host = urlparse(self.cfg.start_url).netloc
        out = []
        for u in urls:
            if self.cfg.same_domain and urlparse(u).netloc != start_host:
                continue
            if self.cfg.url_contains and self.cfg.url_contains not in u:
                continue
            out.append(u)
        return out

    def run(self) -> dict:
        cfg = self.cfg
        started = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        queue = deque([(urldefrag(cfg.start_url)[0], 0)])
        seen = {queue[0][0]}
        pages, skipped = [], []
        while queue and len(pages) < cfg.max_pages:
            url, depth = queue.popleft()
            self.log(f"[depth {depth}] {url}")
            page = self.fetch(url)
            page["depth"] = depth
            links = self._next_links(page)
            page.pop("_html_for_links", None)
            if "skipped" in page or "error" in page:
                self.log(f"  -> skipped: {page.get('skipped') or page.get('error')}")
                skipped.append(page)
                continue
            pages.append(page)
            if depth < cfg.max_depth:
                for link in links:
                    if link not in seen:
                        seen.add(link)
                        queue.append((link, depth + 1))
        return {
            "start_url": cfg.start_url,
            "started_at": started,
            "finished_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
            "user_agent": self.agent,
            "settings": {
                "max_depth": cfg.max_depth, "max_pages": cfg.max_pages, "delay": cfg.delay,
                "same_domain": cfg.same_domain, "follow_selector": cfg.follow_selector,
                "url_contains": cfg.url_contains, "fields": cfg.fields,
                "item_selector": cfg.item_selector,
            },
            "page_count": len(pages),
            "item_count": (sum(len(p.get("items", [])) for p in pages) if cfg.item_selector else None),
            "pages": pages,
            "skipped": skipped,
        }
