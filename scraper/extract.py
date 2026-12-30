"""Turn one HTML page into structured data."""
from __future__ import annotations

import re
from urllib.parse import urljoin, urldefrag, urlparse

from bs4 import BeautifulSoup

# Tags that never hold the page's main reading text.
NOISE_TAGS = ["script", "style", "noscript", "template", "svg", "iframe",
              "nav", "header", "footer", "aside", "form"]

BLOCK_TAGS = ["p", "div", "section", "article", "li", "ul", "ol", "tr", "table", "br",
              "h1", "h2", "h3", "h4", "h5", "h6", "blockquote", "pre", "dd", "dt", "figcaption"]

# Signs that the whole page is a bot check (a "Just a moment..." or "verify you are
# human" page). The scraper stops at these pages; it never tries to solve or get
# around them.
CHALLENGE_MARKERS = [
    "cf-challenge", "cf_chl_", "/cdn-cgi/challenge-platform", "verify you are human",
    "are you a robot", "checking your browser", "px-captcha", "captcha-delivery.com",
    "please enable js and disable any ad blocker", "attention required! | cloudflare",
]
# A CAPTCHA widget, often just on a contact or comment form inside a normal page.
WIDGET_MARKERS = ["g-recaptcha", "h-captcha", "hcaptcha.com", "cf-turnstile",
                  "challenges.cloudflare.com/turnstile"]
# Below this many words, a page with a challenge marker or a password box is
# treated as the check or the sign-in page itself, not a page that merely holds one.
THIN_PAGE_WORDS = 150


def parse_field_spec(spec: str) -> tuple[str, str, str | None]:
    """Parse "name=css selector@attr" into (name, selector, attr).

    The "@attr" part is optional; without it the element's text is taken.
    A spec with no "name=" uses the selector itself as the name.
    """
    name, sep, rest = spec.partition("=")
    if not sep:
        name, rest = spec, spec
    attr = None
    if "@" in rest:
        rest, attr = rest.rsplit("@", 1)
        attr = attr.strip() or None
    return name.strip(), rest.strip(), attr


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", text or "").strip()


def _value(el, attr, base_url):
    if attr is None:
        return _clean(el.get_text(" "))
    val = el.get(attr)
    if isinstance(val, list):
        val = " ".join(val)
    if val and attr in ("href", "src", "action", "data-src"):
        val = urljoin(base_url, val)
    return val


def _visible_words(soup: BeautifulSoup) -> int:
    body = soup.body or soup
    texts = [t for t in body.find_all(string=True)
             if t.parent.name not in ("script", "style", "noscript", "template")]
    return len(" ".join(texts).split())


def detect_blockers(html: str, soup: BeautifulSoup) -> tuple[str | None, list[str]]:
    """Return (reason to skip or None, notes about the page)."""
    lowered = html.lower()
    words = _visible_words(soup)
    title = _clean(soup.title.get_text()).lower() if soup.title else ""
    notes = []
    challenge = any(m in lowered for m in CHALLENGE_MARKERS) or title.startswith("just a moment")
    widget = any(m in lowered for m in WIDGET_MARKERS)
    if (challenge or widget) and words < THIN_PAGE_WORDS:
        return "bot check or CAPTCHA", notes
    if challenge or widget:
        notes.append("page contains a CAPTCHA widget (not filled in)")
    if soup.find("input", attrs={"type": "password"}):
        if words < THIN_PAGE_WORDS:
            return "sign-in page", notes
        notes.append("page contains a sign-in form (not used)")
    return None, notes


def _container(soup: BeautifulSoup):
    """The part of the page that holds its main content."""
    main = soup.find("main") or soup.find(attrs={"role": "main"})
    if main:
        return main
    articles = soup.find_all("article")
    if len(articles) == 1:
        return articles[0]
    return soup.body or soup


def _inline_links(container, link_base: str) -> None:
    """Replace each link with "[label](absolute url)" so it survives get_text()."""
    for a in container.find_all("a", href=True):
        href = urldefrag(urljoin(link_base, a["href"]))[0]
        label = _clean(a.get_text(" ")).replace("[", "(").replace("]", ")")
        if not label:
            img = a.find("img", alt=True)
            label = _clean(img["alt"]) if img else ""
        if not label or not href.startswith(("http://", "https://")):
            continue
        href = href.replace(" ", "%20").replace("(", "%28").replace(")", "%29")
        a.replace_with(f" [{label}]({href}) ")


HEADINGS = {"h1": 1, "h2": 2, "h3": 3, "h4": 4, "h5": 5, "h6": 6}
_MARK = re.compile("\x01([a-z0-9]+)\x02")


def _blocks(soup: BeautifulSoup, link_base: str | None) -> list[dict]:
    """Main content as ordered blocks: headings, paragraphs, list items, quotes."""
    for tag in soup(NOISE_TAGS):
        tag.decompose()
    container = _container(soup)
    if link_base is not None:
        _inline_links(container, link_base)
    else:  # keep link texts apart, so "1 2 3" doesn't become "123"
        for a in container.find_all("a"):
            a.insert_before(" ")
            a.insert_after(" ")
    for br in container.find_all("br"):
        br.replace_with("\x03")      # line break inside a paragraph
    # Number the items of ordered lists, as the page shows them.
    for ol in container.find_all("ol"):
        start = int(ol.get("start", 1)) if str(ol.get("start", "1")).isdigit() else 1
        for i, li in enumerate(ol.find_all("li", recursive=False)):
            li.insert(0, f"{start + i}. ")
    # Mark where each block starts, so every line knows what kind of block it is.
    for el in container.find_all([t for t in BLOCK_TAGS if t != "br"]):
        el.insert_before(f"\n\x01{el.name}\x02")
        el.insert_after("\n")
    for el in container.find_all(["td", "th", "button", "label"]):
        el.insert_after(" ")
    blocks = []
    for line in container.get_text().split("\n"):
        marks = _MARK.findall(line)
        text = _clean(_MARK.sub("", line))
        text = re.sub(r" ([,.;:!?%])(?=\s|$)", r"\1", text)          # no space before punctuation
        text = re.sub(r"\s*\x03\s*", "\n", text).strip("\n ")       # kept line breaks
        if not text:
            continue
        tag = marks[-1] if marks else "p"
        if tag in HEADINGS:
            blocks.append({"type": "heading", "level": HEADINGS[tag], "text": text})
        elif tag == "li":
            blocks.append({"type": "item", "text": text})
        elif tag == "blockquote":
            blocks.append({"type": "quote", "text": text})
        elif tag == "pre":
            blocks.append({"type": "code", "text": text})
        else:
            blocks.append({"type": "paragraph", "text": text})
    return blocks


def main_text(soup: BeautifulSoup, link_base: str | None = None) -> str:
    """Best-effort main reading text of the page, one block per line.

    With link_base, each link in the text is written as [link text](absolute URL).
    """
    return "\n".join(b["text"] for b in _blocks(soup, link_base))


def content_blocks(html: str, link_base: str) -> list[dict]:
    return _blocks(BeautifulSoup(html, "lxml"), link_base)


NEXT_WORDS = {"next", "next page", "next »", "next ›", "next >", "next>>", "»", "›", ">", ">>", "→",
              "older", "older posts", "older entries", "more", "load more", "continue"}
PREV_WORDS = {"prev", "previous", "previous page", "« previous", "‹ previous", "< prev", "«", "‹", "<",
              "<<", "←", "newer", "newer posts", "newer entries"}
_NUM = re.compile(r"^\d{1,4}$")


def _same_site(url: str, base: str) -> bool:
    return urlparse(url).netloc == urlparse(base).netloc


def _word(el) -> str:
    text = _clean(el.get_text(" ")).lower()
    return text or _clean(el.get("aria-label", "") or el.get("title", "")).lower()


def pagination(soup: BeautifulSoup, url: str) -> dict:
    """Find the page's page-number links (1 2 3 … Next) and its next and previous pages.

    Returns {"pages": [{"label", "url", "current"}...] in page order, "next": url or None,
    "prev": url or None}. Only links on the same site count.
    """
    def absolute(a):
        href = urldefrag(urljoin(url, a.get("href", "")))[0]
        return href if href.startswith(("http://", "https://")) and _same_site(href, url) else None

    # The element that holds the most page-number links is the page bar.
    counts: dict[int, tuple] = {}
    for a in soup.find_all("a", href=True):
        if not _NUM.match(_clean(a.get_text(" "))) or not absolute(a):
            continue
        for parent in a.parents:
            if parent.name in ("nav", "ul", "ol", "div", "p", "section", "td", "span"):
                n = sum(1 for x in parent.find_all("a", href=True) if _NUM.match(_clean(x.get_text(" "))))
                if n >= 2:
                    counts[id(parent)] = (n, parent)
                    break
    bar = max(counts.values(), key=lambda t: t[0])[1] if counts else None

    pages, current = [], None
    if bar is not None:
        for el in bar.find_all(["a", "span", "strong", "em", "b", "li"]):
            if el.name == "li" or el.find(["a", "span", "strong", "em", "b"]):
                continue  # use the innermost element
            label = _clean(el.get_text(" "))
            if not _NUM.match(label):
                continue
            href = absolute(el) if el.name == "a" else None
            if el.name == "a" and href is None:
                continue  # a number link to another site isn't part of this page bar
            is_current = (href is None or href == urldefrag(url)[0]
                          or el.get("aria-current") in ("page", "true")
                          or any(c in " ".join(el.get("class", [])).lower() for c in ("current", "active", "selected"))
                          or any(c in " ".join((el.parent.get("class") or [])).lower() for c in ("current", "active")))
            if pages and pages[-1]["label"] == label:
                continue
            pages.append({"label": label, "url": href, "current": bool(is_current)})
            if is_current and current is None:
                current = len(pages) - 1

    def by_rel(rel):
        for tag in soup.find_all(["link", "a"], href=True):
            rels = [r.lower() for r in (tag.get("rel") or [])]
            if rel in rels:
                h = absolute(tag)
                if h:
                    return h
        return None

    def by_words(words):
        scope = [bar] if bar is not None else []
        scope.append(soup)
        for root in scope:
            for a in root.find_all("a", href=True):
                if _word(a) in words:
                    h = absolute(a)
                    if h and h != urldefrag(url)[0]:
                        return h
        return None

    nxt = by_rel("next") or by_words(NEXT_WORDS)
    prev = by_rel("prev") or by_rel("previous") or by_words(PREV_WORDS)
    if current is not None:
        if nxt is None and current + 1 < len(pages):
            nxt = pages[current + 1]["url"]
        if prev is None and current > 0:
            prev = pages[current - 1]["url"]
    return {"pages": pages, "next": nxt, "prev": prev}


def tables(soup: BeautifulSoup, limit: int = 20) -> list[dict]:
    out = []
    for table in soup.find_all("table")[:limit]:
        rows = []
        for tr in table.find_all("tr"):
            cells = [_clean(c.get_text(" ")) for c in tr.find_all(["th", "td"])]
            if any(cells):
                rows.append(cells)
        if not rows:
            continue
        headers = rows[0] if table.find("th") else None
        out.append({"headers": headers, "rows": rows[1:] if headers else rows})
    return out


def extract(html: str, url: str, fields: list[str] | None = None,
            item_selector: str | None = None) -> dict:
    """Extract title, text, links, images, tables and any custom fields."""
    soup = BeautifulSoup(html, "lxml")
    result: dict = {"url": url}

    blocked, notes = detect_blockers(html, soup)
    if notes:
        result["notes"] = notes
    if blocked:
        result["skipped"] = blocked
        result["title"] = _clean(soup.title.get_text()) if soup.title else ""
        return result

    result["title"] = _clean(soup.title.get_text()) if soup.title else ""
    desc = soup.find("meta", attrs={"name": "description"}) or soup.find("meta", attrs={"property": "og:description"})
    result["description"] = _clean(desc.get("content", "")) if desc else ""
    lang = soup.html.get("lang") if soup.html else None
    result["language"] = lang or ""
    result["headings"] = [
        {"level": int(h.name[1]), "text": _clean(h.get_text(" "))}
        for h in soup.find_all(["h1", "h2", "h3"]) if _clean(h.get_text(" "))
    ]

    links, seen = [], set()
    for a in soup.find_all("a", href=True):
        href = urldefrag(urljoin(url, a["href"]))[0]
        if not href.startswith(("http://", "https://")) or href in seen:
            continue
        seen.add(href)
        links.append({"url": href, "text": _clean(a.get_text(" "))})
    result["links"] = links
    result["pagination"] = pagination(soup, url)

    images, seen = [], set()
    for img in soup.find_all("img"):
        src = img.get("src") or img.get("data-src")
        if not src:
            continue
        src = urljoin(url, src)
        if src in seen:
            continue
        seen.add(src)
        images.append({"url": src, "alt": _clean(img.get("alt", ""))})
    result["images"] = images

    result["tables"] = tables(soup)

    specs = [parse_field_spec(f) for f in (fields or []) if f.strip()]
    if item_selector:
        items = []
        for node in soup.select(item_selector):
            row = {}
            for name, sel, attr in specs:
                els = node.select(sel) if sel and sel != "." else [node]
                vals = [_value(el, attr, url) for el in els]
                # one match -> plain value, several -> list, none -> None
                row[name] = vals[0] if len(vals) == 1 else (vals or None)
            if not specs:
                row["text"] = _clean(node.get_text(" "))
            items.append(row)
        result["items"] = items
    elif specs:
        result["fields"] = {
            name: [_value(el, attr, url) for el in soup.select(sel)]
            for name, sel, attr in specs
        }

    # main_text removes noise tags, so it runs last.
    result["text"] = main_text(soup)
    result["blocks"] = content_blocks(html, url)
    result["text_with_links"] = "\n".join(b["text"] for b in result["blocks"])
    result["word_count"] = len(result["text"].split())
    return result
