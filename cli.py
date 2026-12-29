#!/usr/bin/env python3
"""Command-line entry point for the general scraper.

Examples:
  python cli.py https://quotes.toscrape.com/
  python cli.py https://books.toscrape.com/ --depth 1 --max-pages 10 -o books.json
  python cli.py https://quotes.toscrape.com/ --item "div.quote" \
      --field "quote=span.text" --field "author=small.author" \
      --follow "li.next a" --depth 3 --csv quotes.csv
"""
from __future__ import annotations

import argparse
import sys

from scraper import Scraper, ScrapeConfig, to_csv, to_json


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Polite general-purpose web scraper.")
    ap.add_argument("url", help="start URL (http or https)")
    ap.add_argument("--depth", type=int, default=0, help="link depth to follow (0 = only this page)")
    ap.add_argument("--max-pages", type=int, default=20, help="stop after this many pages (default 20)")
    ap.add_argument("--delay", type=float, default=1.0, help="seconds between requests to a site (min 0.5)")
    ap.add_argument("--timeout", type=float, default=45.0, help="seconds to wait for a page (default 45)")
    ap.add_argument("--any-domain", action="store_true", help="also follow links to other sites")
    ap.add_argument("--follow", metavar="CSS", help="only follow links matching this CSS selector, e.g. 'li.next a'")
    ap.add_argument("--url-contains", metavar="TEXT", help="only follow links whose URL contains TEXT")
    ap.add_argument("--item", metavar="CSS", help="one record per element matching this selector")
    ap.add_argument("--field", action="append", default=[], metavar="NAME=CSS[@attr]",
                    help="custom field; repeatable. '@href' or '@src' takes an attribute")
    ap.add_argument("--contact", help="contact URL or email to add to the user agent")
    ap.add_argument("--allow-private", action="store_true", help="allow localhost/private network URLs")
    ap.add_argument("--include-html", action="store_true", help="keep raw HTML in the JSON")
    ap.add_argument("-o", "--json", metavar="FILE", help="write JSON here (default: print to screen)")
    ap.add_argument("--csv", metavar="FILE", help="also write a CSV file")
    ap.add_argument("-q", "--quiet", action="store_true", help="don't print progress")
    args = ap.parse_args(argv)

    cfg = ScrapeConfig(
        start_url=args.url, max_depth=args.depth, max_pages=args.max_pages,
        delay=args.delay, timeout=args.timeout, same_domain=not args.any_domain, follow_selector=args.follow,
        url_contains=args.url_contains, fields=args.field, item_selector=args.item,
        contact=args.contact, allow_private=args.allow_private, include_html=args.include_html,
    )
    log = (lambda *_: None) if args.quiet else (lambda m: print(m, file=sys.stderr))
    result = Scraper(cfg, log=log).run()

    if args.json:
        with open(args.json, "w", encoding="utf-8") as f:
            f.write(to_json(result))
        log(f"Saved JSON: {args.json}")
    if args.csv:
        with open(args.csv, "w", encoding="utf-8", newline="") as f:
            f.write(to_csv(result))
        log(f"Saved CSV: {args.csv}")
    if not args.json and not args.csv:
        print(to_json(result))
    log(f"Done: {result['page_count']} pages scraped, {len(result['skipped'])} skipped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
