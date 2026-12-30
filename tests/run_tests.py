#!/usr/bin/env python3
"""Offline tests: serve tests/site on localhost and scrape it.

Run from the project folder:  python tests/run_tests.py
"""
from __future__ import annotations

import functools
import os
import sys
import threading
import time
import unittest
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))

from scraper import Scraper, ScrapeConfig, to_csv  # noqa: E402

REQUESTS: list[tuple[float, str, str]] = []


class Handler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        REQUESTS.append((time.monotonic(), self.path, self.headers.get("User-Agent", "")))
        if self.path.startswith("/slow-down"):
            self.send_response(429)
            self.end_headers()
            return
        if self.path.startswith("/slow"):
            time.sleep(2)
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.end_headers()
            self.wfile.write(b"<html><title>slow</title></html>")
            return
        if self.path.startswith("/members"):
            self.send_response(401)
            self.end_headers()
            return
        super().do_GET()


def serve():
    handler = functools.partial(Handler, directory=os.path.join(HERE, "site"))
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


SRV, BASE = serve()
quiet = lambda *_: None  # noqa: E731


class ScraperTests(unittest.TestCase):
    def setUp(self):
        REQUESTS.clear()

    def test_single_page_extraction(self):
        r = Scraper(ScrapeConfig(BASE + "/", allow_private=True), log=quiet).run()
        p = r["pages"][0]
        self.assertEqual(p["title"], "Test Quotes - page 1")
        self.assertIn("Small steps", p["text"])
        self.assertNotIn("Footer text", p["text"])
        self.assertNotIn("var x", p["text"])
        self.assertEqual(p["tables"][0]["headers"], ["Author", "Quotes"])
        self.assertEqual(p["images"][0]["alt"], "Site logo")
        self.assertTrue(any(l["url"].endswith("/page/2/") for l in p["links"]))
        self.assertIn(f"[Next]({BASE}/page/2/)", p["text_with_links"])
        self.assertNotIn("[Next]", p["text"])
        self.assertEqual(p["blocks"][0], {"type": "heading", "level": 1, "text": "Quotes, page 1"})
        self.assertIn("habits work", p["text"])  # neighbouring links stay apart

    def test_blocks_keep_order_numbers_and_breaks(self):
        from scraper.extract import extract
        html = ('<html><body><article><h2>Chapters</h2><p>Hi<br>there, <a href="/x">you</a>.</p>'
                '<ol><li>One</li><li>Two</li></ol><p>Pages: <a href="/1">1</a><a href="/2">2</a></p>'
                '</article></body></html>')
        r = extract(html, "http://site.test/")
        self.assertEqual([b["type"] for b in r["blocks"]], ["heading", "paragraph", "item", "item", "paragraph"])
        self.assertEqual(r["blocks"][1]["text"], "Hi\nthere, [you](http://site.test/x).")
        self.assertEqual(r["blocks"][3]["text"], "2. Two")
        self.assertIn("Pages: 1 2", r["text"])

    def test_items_and_pagination(self):
        cfg = ScrapeConfig(BASE + "/", max_depth=5, allow_private=True, delay=0.5,
                           item_selector="div.quote",
                           fields=["quote=span.text", "author=small.author", "tags=div.tags"],
                           follow_selector="li.next a")
        r = Scraper(cfg, log=quiet).run()
        self.assertEqual(r["page_count"], 3)
        self.assertEqual(r["item_count"], 9)
        self.assertEqual(r["pages"][2]["items"][1]["author"], "Bo Sample")
        csv_text = to_csv(r)
        self.assertTrue(csv_text.startswith("page_url,quote,author,tags"))
        self.assertEqual(len(csv_text.strip().splitlines()), 10)

    def test_attribute_fields(self):
        cfg = ScrapeConfig(BASE + "/catalogue/", allow_private=True, item_selector="article.product_pod",
                           fields=["title=h3 a@title", "price=p.price_color", "link=h3 a@href"])
        items = Scraper(cfg, log=quiet).run()["pages"][0]["items"]
        self.assertEqual(items[0]["title"], "A Light in the Test")
        self.assertEqual(items[1]["price"], "£53.74")
        self.assertTrue(items[0]["link"].startswith(BASE))

    def test_robots_login_and_bot_check_are_skipped(self):
        cfg = ScrapeConfig(BASE + "/", max_depth=1, max_pages=50, allow_private=True, delay=0.5)
        r = Scraper(cfg, log=quiet).run()
        reasons = {s["url"].replace(BASE, ""): s.get("skipped") for s in r["skipped"]}
        self.assertEqual(reasons.get("/private/secret.html"), "disallowed by robots.txt")
        self.assertEqual(reasons.get("/login.html"), "sign-in page")
        self.assertEqual(reasons.get("/check.html"), "bot check or CAPTCHA")
        fetched = [path for _, path, _ in REQUESTS]
        self.assertNotIn("/private/secret.html", fetched)

    def test_full_page_with_captcha_widget_is_kept(self):
        r = Scraper(ScrapeConfig(BASE + "/article.html", allow_private=True), log=quiet).run()
        self.assertEqual(r["page_count"], 1)
        p = r["pages"][0]
        self.assertGreater(p["word_count"], 300)
        self.assertEqual(len(p["notes"]), 2)

    def test_pagination_detection(self):
        from scraper.extract import extract
        html = ('<html><body><article><p>Text</p></article><div class="pagination">'
                '<a href="/s?page=1">1</a><span class="current">2</span><a href="/s?page=3">3</a>'
                '<a href="/s?page=3">Next »</a><a href="http://other.test/9">9</a></div></body></html>')
        pg = extract(html, "http://site.test/s?page=2")["pagination"]
        self.assertEqual([x["label"] for x in pg["pages"]], ["1", "2", "3"])
        self.assertTrue(pg["pages"][1]["current"])
        self.assertEqual(pg["next"], "http://site.test/s?page=3")
        self.assertEqual(pg["prev"], "http://site.test/s?page=1")

    def test_wait_is_shared_between_scrapers(self):
        cfg = ScrapeConfig(BASE + "/", allow_private=True, delay=0.6)
        Scraper(cfg, log=quiet).fetch(BASE + "/index.html")
        Scraper(cfg, log=quiet).fetch(BASE + "/page/2/")
        hits = [t for t, path, _ in REQUESTS if path in ("/index.html", "/page/2/")]
        self.assertGreaterEqual(hits[1] - hits[0], 0.55)

    def test_rate_limit_and_user_agent(self):
        cfg = ScrapeConfig(BASE + "/", max_depth=5, allow_private=True, delay=0.5,
                           follow_selector="li.next a", contact="https://example.com/contact")
        Scraper(cfg, log=quiet).run()
        pages = [(t, ua) for t, path, ua in REQUESTS if path != "/robots.txt"]
        self.assertEqual(len(pages), 3)
        gaps = [b[0] - a[0] for a, b in zip(pages, pages[1:])]
        self.assertTrue(all(g >= 0.45 for g in gaps), gaps)
        self.assertTrue(pages[0][1].startswith("GeneralScraper/"))
        self.assertIn("contact: https://example.com/contact", pages[0][1])

    def test_429_and_401_stop(self):
        s = Scraper(ScrapeConfig(BASE + "/", allow_private=True), log=quiet)
        self.assertIn("429", s.fetch(BASE + "/slow-down")["skipped"])
        self.assertIn("stopped crawling", s.fetch(BASE + "/index.html")["skipped"])
        s2 = Scraper(ScrapeConfig(BASE + "/", allow_private=True), log=quiet)
        self.assertIn("sign-in", s2.fetch(BASE + "/members/")["skipped"])

    def test_slow_page_retries_then_explains(self):
        s = Scraper(ScrapeConfig(BASE + "/", allow_private=True, timeout=0.5, delay=0.5), log=quiet)
        r = s.fetch(BASE + "/slow")
        self.assertIn("didn't answer in time", r["error"])
        self.assertEqual(sum(1 for _, path, _ in REQUESTS if path == "/slow"), 2)

    def test_read_all_pages_as_one(self):
        os.environ["SCRAPER_ALLOW_PRIVATE"] = "1"
        import importlib
        import app as webapp
        importlib.reload(webapp)
        c = webapp.app.test_client()
        loc = c.post("/", data={"url": BASE + "/", "delay": "0.5"}).headers["Location"]
        rid = loc.rsplit("/", 1)[-1]
        r = c.post(f"/readall/{rid}", data={"limit": "20"})
        new_id = r.headers["Location"].rsplit("/", 1)[-1]
        combined = webapp.RESULTS[new_id]
        self.assertTrue(combined["combined"])
        self.assertEqual(combined["pages"][0]["url"], BASE + "/")   # page 1 shows at once
        first = c.get(f"/parts/{new_id}?after=0").get_json()
        self.assertEqual(first["page_count"], len(combined["pages"]))
        for _ in range(100):                                          # the rest arrive one by one
            if not combined["loading"]:
                break
            time.sleep(0.1)
        later = c.get(f"/parts/{new_id}?after=1").get_json()
        self.assertFalse(later["loading"])
        self.assertEqual(later["parts"].count('class="part"'), 2)
        self.assertIn('id="part-3"', later["parts"])
        # Parts that repeat on every page (here, the authors table) are hidden on later pages.
        self.assertGreater(combined["repeats_removed"], 0)
        texts = [b["text"] for b in combined["pages"][1]["blocks"]]
        self.assertNotIn("Author Quotes", texts)
        self.assertTrue(any("part 2" in t for t in texts))
        self.assertEqual(combined["page_count"], 3)
        self.assertEqual(combined["stop_reason"], "last page reached")
        self.assertIn("part 3", combined["pages"][2]["text"])

    def test_drop_repeats_keeps_new_text(self):
        import app as webapp
        seen = {webapp._block_key(t) for t in ["Menu", "[Next](http://x.test/2)", "Story starts"]}
        page = {"blocks": [{"type": "paragraph", "text": "Menu"},
                           {"type": "paragraph", "text": "Chapter two text"},
                           {"type": "paragraph", "text": "[Next](http://x.test/3)"}]}
        # A "Next" line counts as a repeat even though its link changes.
        self.assertEqual(webapp.drop_repeats(page, seen), 2)
        self.assertEqual([b["text"] for b in page["blocks"]], ["Chapter two text"])

    def test_private_addresses_blocked_by_default(self):
        r = Scraper(ScrapeConfig(BASE + "/"), log=quiet).run()
        self.assertEqual(r["page_count"], 0)
        self.assertIn("private or local", r["skipped"][0]["skipped"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
