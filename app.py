#!/usr/bin/env python3
"""Small local web app for the general scraper.

Run:  python app.py   then open http://127.0.0.1:5000
"""
from __future__ import annotations

import os
import uuid
from collections import OrderedDict

import hmac

from flask import Flask, Response, abort, render_template, request

from scraper import Scraper, ScrapeConfig, to_csv, to_json

app = Flask(__name__)
RESULTS: "OrderedDict[str, dict]" = OrderedDict()   # last few runs, kept in memory
MAX_KEPT = 10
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


def _int(name, default, lo, hi):
    try:
        return max(lo, min(hi, int(request.form.get(name, default))))
    except ValueError:
        return default


@app.route("/", methods=["GET", "POST"])
def index():
    form = request.form if request.method == "POST" else {}
    result, run_id, error = None, None, None
    if request.method == "POST":
        url = (form.get("url") or "").strip()
        if not url.startswith(("http://", "https://")):
            url = "https://" + url if url else ""
        if not url:
            error = "Enter a URL."
        else:
            fields = [line.strip() for line in (form.get("fields") or "").splitlines() if line.strip()]
            try:
                delay = max(0.5, float(form.get("delay") or 1.0))
            except ValueError:
                delay = 1.0
            cfg = ScrapeConfig(
                start_url=url,
                max_depth=_int("depth", 0, 0, UI_MAX_DEPTH),
                max_pages=_int("max_pages", 10, 1, UI_MAX_PAGES),
                delay=delay,
                same_domain=not form.get("any_domain"),
                follow_selector=(form.get("follow") or "").strip() or None,
                url_contains=(form.get("url_contains") or "").strip() or None,
                item_selector=(form.get("item") or "").strip() or None,
                fields=fields,
                contact=(form.get("contact") or "").strip() or None,
                allow_private=ALLOW_PRIVATE,
            )
            log = []
            result = Scraper(cfg, log=log.append).run()
            result["log"] = log
            run_id = uuid.uuid4().hex[:12]
            RESULTS[run_id] = result
            while len(RESULTS) > MAX_KEPT:
                RESULTS.popitem(last=False)
    return render_template("index.html", form=form, result=result, run_id=run_id, error=error,
                           ui_max_pages=UI_MAX_PAGES, ui_max_depth=UI_MAX_DEPTH)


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
