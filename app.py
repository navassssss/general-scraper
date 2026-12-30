#!/usr/bin/env python3
"""Small local web app for the general scraper.

Run:  python app.py   then open http://127.0.0.1:5000
"""
from __future__ import annotations

import os
import uuid
from collections import OrderedDict

import hmac
import re
import secrets
import threading
import time

from flask import Flask, Response, abort, redirect, render_template, request
from markupsafe import Markup, escape

from scraper import Scraper, ScrapeConfig, to_csv, to_json

app = Flask(__name__)
RESULTS: "OrderedDict[str, dict]" = OrderedDict()   # last few runs, kept in memory
MAX_KEPT = 10
LINK_RE = re.compile(r"\[([^\]\n]+)\]\((https?://[^)\s]+)\)")
# Limits for the web form, so one click can't start a huge crawl.
UI_MAX_PAGES = int(os.environ.get("SCRAPER_UI_MAX_PAGES", "100"))
UI_MAX_DEPTH = int(os.environ.get("SCRAPER_UI_MAX_DEPTH", "3"))
ALLOW_PRIVATE = os.environ.get("SCRAPER_ALLOW_PRIVATE") == "1"
# Password protection. Set SCRAPER_PASSWORD when the app is on the internet.
USERNAME = os.environ.get("SCRAPER_USERNAME", "admin")
PASSWORD = os.environ.get("SCRAPER_PASSWORD", "")
ON_SERVER = bool(os.environ.get("RENDER") or os.environ.get("SCRAPER_REQUIRE_PASSWORD"))


@app.before_request
def require_password():
    if not PASSWORD:
        if ON_SERVER:
            return Response("Set SCRAPER_PASSWORD in the host's environment settings to use this app.",
                            status=503, mimetype="text/plain")
        return None  # running on your own computer without a password
    auth = request.authorization
    if auth and hmac.compare_digest(auth.username or "", USERNAME) and \
            hmac.compare_digest(auth.password or "", PASSWORD):
        return None
    return Response("Sign in to use the scraper.", status=401,
                    headers={"WWW-Authenticate": 'Basic realm="General Scraper"'})


def _int(form, name, default, lo, hi):
    try:
        return max(lo, min(hi, int(form.get(name, default))))
    except (TypeError, ValueError):
        return default


SETTINGS: "OrderedDict[str, dict]" = OrderedDict()   # the form used for each kept run


@app.template_filter("linkify")
def linkify(text, run_id):
    """Turn [label](url) in the main text into links that scrape that page here."""
    out, pos = [], 0
    for m in LINK_RE.finditer(text or ""):
        out.append(escape(text[pos:m.start()]))
        label, url = m.group(1), m.group(2)
        here = scrape_url(url, run_id)
        out.append(Markup('<a class="scrape-link" href="{}" data-url="{}">{}</a>').format(here, url, label))
        pos = m.end()
    out.append(escape((text or "")[pos:]))
    return Markup("").join(out)


@app.template_filter("reader")
def reader(blocks, run_id):
    """Render content blocks as readable HTML: headings, paragraphs, lists, quotes."""
    out, in_list = [], False
    for b in blocks or []:
        kind = b.get("type")
        if kind == "item" and not in_list:
            out.append(Markup('<ul class="r-list">'))
            in_list = True
        elif kind != "item" and in_list:
            out.append(Markup("</ul>"))
            in_list = False
        body = linkify(b.get("text", ""), run_id)
        if kind == "heading":
            level = min(max(int(b.get("level", 2)), 1), 6)
            out.append(Markup('<div class="r-h r-h{}" role="heading" aria-level="{}">{}</div>').format(level, level + 2, body))
        elif kind == "item":
            numbered = bool(re.match(r"\d+[.)] ", b.get("text", "")))
            out.append(Markup('<li{}>{}</li>').format(Markup(' class="num"') if numbered else "", body))
        elif kind == "quote":
            out.append(Markup("<blockquote>{}</blockquote>").format(body))
        elif kind == "code":
            out.append(Markup("<pre>{}</pre>").format(body))
        else:
            out.append(Markup("<p>{}</p>").format(body))
    if in_list:
        out.append(Markup("</ul>"))
    return Markup("").join(out)


LINKS: "OrderedDict[str, tuple[str, str]]" = OrderedDict()   # token -> (url, run_id)
LINK_TOKENS: dict[tuple[str, str], str] = {}                   # (url, run_id) -> token
MAX_LINKS = 50_000


@app.template_filter("token")
def token_of(url, run_id):
    return scrape_url(url, run_id).rsplit("/", 1)[-1]


@app.template_filter("scrape_url")
def scrape_url(url, run_id):
    """A private address that scrapes this URL here with the given run's settings.

    The address is a random code, so the browser's address bar and history never
    show which page was scraped.
    """
    key = (url, run_id or "")
    token = LINK_TOKENS.get(key)
    if token is None:
        token = secrets.token_urlsafe(9)
        LINKS[token] = key
        LINK_TOKENS[key] = token
        while len(LINKS) > MAX_LINKS:
            _, old_key = LINKS.popitem(last=False)
            LINK_TOKENS.pop(old_key, None)
    return "/go/" + token


@app.template_filter("host")
def host(url):
    from urllib.parse import urlparse
    return urlparse(url or "").netloc.removeprefix("www.")


@app.template_filter("path")
def path_of(url):
    from urllib.parse import urlparse
    u = urlparse(url or "")
    return (u.path or "/") + (("?" + u.query) if u.query else "")


def make_config(form):
    url = (form.get("url") or "").strip()
    if url and not url.startswith(("http://", "https://")):
        url = "https://" + url
    if not url:
        return None
    fields = [line.strip() for line in (form.get("fields") or "").splitlines() if line.strip()]
    try:
        delay = max(0.5, float(form.get("delay") or 1.0))
    except ValueError:
        delay = 1.0
    return ScrapeConfig(
        start_url=url,
        max_depth=_int(form, "depth", 0, 0, UI_MAX_DEPTH),
        max_pages=_int(form, "max_pages", 10, 1, UI_MAX_PAGES),
        delay=delay,
        same_domain=not form.get("any_domain"),
        follow_selector=(form.get("follow") or "").strip() or None,
        url_contains=(form.get("url_contains") or "").strip() or None,
        item_selector=(form.get("item") or "").strip() or None,
        fields=fields,
        contact=(form.get("contact") or "").strip() or None,
        allow_private=ALLOW_PRIVATE,
    )


def keep(result, form):
    run_id = uuid.uuid4().hex[:12]
    RESULTS[run_id] = result
    SETTINGS[run_id] = dict(form)
    while len(RESULTS) > MAX_KEPT:
        old_id, _ = RESULTS.popitem(last=False)
        SETTINGS.pop(old_id, None)
    return run_id


def run_scrape(form):
    cfg = make_config(form)
    if cfg is None:
        return None, None, "Enter a URL."
    log = []
    result = Scraper(cfg, log=log.append).run()
    result["log"] = log
    return result, keep(result, form), None


def _page(form=None, result=None, run_id=None, error=None, status=200):
    return render_template("index.html", form=form or {}, result=result, run_id=run_id, error=error,
                           ui_max_pages=UI_MAX_PAGES, ui_max_depth=UI_MAX_DEPTH), status


@app.after_request
def private_headers(resp):
    # Don't tell other sites where visitors came from, and keep the app out of search engines.
    resp.headers["Referrer-Policy"] = "no-referrer"
    resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    if resp.mimetype == "text/html":
        resp.headers["Cache-Control"] = "no-store"
    return resp


@app.route("/", methods=["GET", "POST"])
def index():
    if request.method == "POST":
        form = request.form.to_dict()
        result, run_id, error = run_scrape(form)
        if error:
            return _page(form=form, error=error, status=400)
        return redirect(f"/r/{run_id}", code=303)
    return _page()


@app.route("/r/<run_id>")
def show(run_id):
    result = RESULTS.get(run_id)
    if result is None:
        return _page(error="Those results have expired. Scrape the page again.", status=404)
    return _page(form=SETTINGS.get(run_id, {}), result=result, run_id=run_id)


PREFETCH: "OrderedDict[str, dict]" = OrderedDict()   # token -> {"done": Event, "run_id": str|None}
PREFETCH_LOCK = threading.Lock()
MAX_PREFETCH = 200


def _scrape_link(token):
    """Scrape the page a result link points to: just that page, with the earlier
    run's extraction settings (selectors, delay) but no further crawling."""
    url, from_run = LINKS[token]
    form = dict(SETTINGS.get(from_run, {}))
    form.update({"url": url, "depth": "0", "max_pages": "1"})
    return form, run_scrape(form)


@app.route("/prefetch/<token>", methods=["POST"])
def prefetch(token):
    """Load the next page in the background so it opens at once when tapped.

    Only one load runs per link. It goes through the same scraper, so robots.txt and
    the wait between requests to the site still apply.
    """
    if token not in LINKS:
        return {"ready": False}, 404
    with PREFETCH_LOCK:
        job = PREFETCH.get(token)
        if job is None:
            job = PREFETCH[token] = {"done": threading.Event(), "run_id": None}
            while len(PREFETCH) > MAX_PREFETCH:
                PREFETCH.popitem(last=False)

            def work():
                try:
                    _, (result, run_id, error) = _scrape_link(token)
                    if not error and result and result.get("page_count"):
                        job["run_id"] = run_id
                finally:
                    job["done"].set()

            threading.Thread(target=work, daemon=True).start()
    job["done"].wait(timeout=120)
    return {"ready": bool(job["run_id"])}


@app.route("/go/<token>")
def go(token):
    """A link clicked in the results: scrape just that page, with the earlier run's
    extraction settings (selectors, delay) but no further crawling."""
    if token not in LINKS:
        return _page(error="That link has expired. Paste its address above to scrape it.", status=404)
    job = PREFETCH.get(token)
    if job is not None:  # loaded (or loading) in the background already
        job["done"].wait(timeout=120)
        if job["run_id"] in RESULTS:
            return redirect(f"/r/{job['run_id']}", code=303)
    form, (result, run_id, error) = _scrape_link(token)
    if error:
        return _page(form=form, error=error, status=400)
    return redirect(f"/r/{run_id}", code=303)


def _block_key(text):
    """Text of a block without links' addresses, spacing or case, for comparing pages."""
    text = LINK_RE.sub(lambda m: m.group(1), text or "")
    return " ".join(text.lower().split())


def drop_repeats(page, seen_keys):
    """Remove from this page's blocks anything already shown on an earlier page, such as
    menus, page-number lines, footers and the repeated title. Keeps the page's own text.
    Adds this page's blocks to seen_keys. Returns how many blocks were removed."""
    blocks = page.get("blocks") or []
    kept, removed = [], 0
    for b in blocks:
        key = _block_key(b.get("text"))
        if key and key in seen_keys:
            removed += 1
            continue
        kept.append(b)
    if kept or not blocks:          # never empty a page completely
        page["blocks"] = kept
    else:
        removed = 0
    seen_keys.update(_block_key(b.get("text")) for b in blocks)
    page["repeats_removed"] = removed
    return removed


READ_ALL_MAX = int(os.environ.get("SCRAPER_READ_ALL_MAX", "30"))
READ_ALL_IDLE = 90       # stop loading if nobody has looked at the page for this long
READ_ALL_SECONDS = 900   # never spend longer than this on one "read all"
JOBS: dict[str, dict] = {}   # run_id of a "read all" result -> {"last_poll": time}


def _read_all_worker(run_id, result, scraper, nxt, seen, limit, seen_keys):
    """Fetch the following pages one at a time and add each to the result as it arrives.

    Goes through the same scraper, so robots.txt and the wait between requests to
    the site still apply.
    """
    started = time.monotonic()
    pages = result["pages"]
    stop = "last page reached"
    try:
        while True:
            if not nxt:
                break
            if len(pages) >= limit:
                stop = f"stopped at the {limit}-page limit"
                break
            if nxt in seen:
                stop = "the next page pointed back to a page already read"
                break
            now = time.monotonic()
            if now - JOBS.get(run_id, {}).get("last_poll", now) > READ_ALL_IDLE:
                stop = "stopped because the page was closed"
                break
            if now - started > READ_ALL_SECONDS:
                stop = "stopped to stay within the time limit"
                break
            seen.add(nxt)
            page = scraper.fetch(nxt)
            page.pop("_html_for_links", None)
            if "skipped" in page or "error" in page:
                result["skipped"].append(page)
                stop = "a page couldn't be read"
                break
            page["depth"] = len(pages)
            if result.get("drop_repeats"):
                result["repeats_removed"] += drop_repeats(page, seen_keys)
            seen.add(page["url"])
            nxt = (page.get("pagination") or {}).get("next")
            pages.append(page)
            result["page_count"] = len(pages)
            if result.get("item_count") is not None:
                result["item_count"] += len(page.get("items", []))
    except Exception as exc:  # keep what was loaded, and say why it stopped
        stop = f"stopped after an error ({exc.__class__.__name__})"
    result["stop_reason"] = stop
    result["more"] = bool(nxt) and stop != "last page reached"
    result["loading"] = False
    JOBS.pop(run_id, None)


@app.route("/readall/<run_id>", methods=["POST"])
def read_all(run_id):
    """Show the first page at once, then load the following pages in the background."""
    base = RESULTS.get(run_id)
    if not base or not base.get("pages"):
        return _page(error="Those results have expired. Scrape the page again.", status=404)
    first = base["pages"][0]
    limit = _int(request.form, "limit", 20, 2, READ_ALL_MAX)
    form = dict(SETTINGS.get(run_id, {}))
    form.update({"url": first["url"], "depth": "0", "max_pages": "1"})
    cfg = make_config(form)
    nxt = (first.get("pagination") or {}).get("next")
    repeats = request.form.get("repeats", "drop") != "keep"
    seen_keys = {_block_key(b.get("text")) for b in (first.get("blocks") or [])}
    result = {
        "start_url": first["url"],
        "combined": True,
        "drop_repeats": repeats,
        "repeats_removed": 0,
        "loading": bool(nxt),
        "limit": limit,
        "stop_reason": "last page reached",
        "more": False,
        "page_count": 1,
        "item_count": (len(first.get("items", [])) if cfg.item_selector else None),
        "pages": [first],
        "skipped": [],
        "settings": base.get("settings", {}),
        "user_agent": base.get("user_agent"),
    }
    new_id = keep(result, form)
    if nxt:
        JOBS[new_id] = {"last_poll": time.monotonic()}
        seen = {first["url"], first.get("requested_url") or first["url"]}
        scraper = Scraper(cfg, log=lambda *_: None)
        threading.Thread(target=_read_all_worker, args=(new_id, result, scraper, nxt, seen, limit, seen_keys),
                         daemon=True).start()
    return redirect(f"/r/{new_id}", code=303)


@app.route("/parts/<run_id>")
def parts(run_id):
    """Pages of a "read all" that arrived after the first `after` pages, ready to add."""
    result = RESULTS.get(run_id)
    if result is None or not result.get("combined"):
        return {"error": "expired"}, 404
    if run_id in JOBS:
        JOBS[run_id]["last_poll"] = time.monotonic()
    try:
        after = max(0, int(request.args.get("after", 0)))
    except ValueError:
        after = 0
    pages = list(result["pages"])
    new = pages[after:]
    cv = app.jinja_env.get_template("_combined.html").module
    first_title = pages[0].get("title")
    return {
        "page_count": len(pages),
        "words": sum(p.get("word_count", 0) for p in pages),
        "loading": bool(result.get("loading")),
        "parts": "".join(str(cv.part(p, after + i + 1, first_title, run_id)) for i, p in enumerate(new)),
        "items": "".join(str(cv.page_item(p, after + i + 1)) for i, p in enumerate(new)),
        "text": "".join((p.get("text") or "") + "\n\n" for p in new),
        "status": str(cv.status(result, run_id)),
        "repeats_removed": result.get("repeats_removed", 0),
        "more": str(cv.more(result, run_id)),
    }


@app.route("/download/<run_id>.<fmt>")
def download(run_id, fmt):
    result = RESULTS.get(run_id)
    if result is None or fmt not in ("json", "csv"):
        abort(404)
    if fmt == "json":
        body, mime = to_json(result), "application/json"
    else:
        body, mime = to_csv(result), "text/csv"
    return Response(body, mimetype=mime,
                    headers={"Content-Disposition": f"attachment; filename=scrape-{run_id}.{fmt}"})


if __name__ == "__main__":
    # Bound to this computer only. Don't expose it on a public network.
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", "5000")), debug=False)
