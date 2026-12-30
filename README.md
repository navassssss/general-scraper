# General Scraper

A polite, general-purpose web scraper. Give it a URL and it pulls out the page's
title, description, main text, headings, links, images and tables. You can also
tell it exactly what to grab with CSS selectors, follow "next page" links, and
save everything as JSON or CSV.

It comes two ways:

- **A small web page** you run on your own computer (URL box, options, results, download buttons).
- **A command-line tool** for scripts and bigger jobs.

## What it will and won't do

- Reads each site's `robots.txt` and skips anything it disallows, including the `Crawl-delay`.
  If `robots.txt` can't be read (network error, or the site returns 401/403 for it), it doesn't crawl that site.
- Waits between requests to the same site (1 second by default, never less than 0.5).
- Sends an honest user agent: `GeneralScraper/1.0 (+polite personal scraper; respects robots.txt)`.
  Add your own contact with `--contact` so site owners can reach you.
- Stops on a site that answers 429 (too many requests).
- Skips sign-in pages, paywalls (401/402/403), and CAPTCHA or "verify you are human" pages.
  It never tries to get past them.
- Stays on the start site unless you allow other sites. Stops at `--max-pages` (20 by default).
- Refuses localhost and private-network addresses unless you pass `--allow-private`.
- Reads only the HTML a server sends. Pages that build their content with JavaScript
  may come back mostly empty.

Check a site's terms of use before you scrape it, and only collect what you're allowed to.

## Install

Needs Python 3.9 or newer.

```bash
cd general-scraper
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
```

## Use the web page

```bash
python app.py
```

Then open http://127.0.0.1:5000 in your browser. Fill in the URL, press **Scrape**,
and use the **JSON** or **CSV** links to download. "Custom extraction" holds the
selector options described below.

Each scraped page gets its own card with tabs:

- **Text**: the main content laid out for reading, with its headings, paragraphs, lists and quotes in page order. Its links stay in place. Tap one to scrape that page right there with the same settings; the small arrow opens the original page.
- **Page bar**: when a page has page numbers or Next and Previous links, the Text tab shows them as buttons above and below the text. While you read, the app loads just the next page in the background, so it opens at once when you tap Next. That background load still follows robots.txt and the wait between requests.
- **Read all pages as one**: on a page with a Next link, this button shows the first page straight away, then follows Next page by page in the background (up to 10, 20 or 30 pages), adding each page to the bottom as it arrives. If you close the page, loading stops after about 90 seconds. With "Hide parts that repeat on every page" ticked (the default), anything already shown on an earlier page, like menus, page-number lines and footers, is left out of the later pages. The result is one long read, with a marker where each page starts and a Pages tab to jump between them. It stops at the last page, at the limit, or if a page can't be read, and tells you which. It uses the same scraper, so robots.txt and the wait between requests still apply. The JSON and CSV downloads hold every page.
- **Links**: every link in the order it appears on the page, with a search box and an All / This site / Other sites switch. Tap a link to scrape it here, or use its buttons to copy the address or open the original page.
- **Images**, **Tables**, **Headings**, and **Items** or **Fields** when you set selectors.

The page works on phones: the page bar sits at the bottom of the screen there, tables
turn into cards, and the text size buttons (A− and A+) are remembered. The theme button
in the top bar switches between Auto (follows your device), Light and Dark.

Privacy: the browser tab always reads "General Scraper", and the address bar only ever
shows a random code (like `/r/3f9c1a2b7d4e` or `/go/Xa81...`), never the address or title
of a page you scraped, so your browser history doesn't list them either. The app also
tells browsers not to send it as a referrer and asks search engines not to index it.
Results and those codes live only in the app's memory, so they're gone after the app
restarts (on Render's free plan, that's after 15 minutes with no visitors).

Malayalam text is shown in Noto Sans Malayalam, which the app serves itself (no outside
font service), under the SIL Open Font License in `static/fonts/NotoSansMalayalam-OFL.txt`.

In the JSON, `text` is the plain main text, `blocks` is the same content as a list of
`heading`, `paragraph`, `item`, `quote` and `code` blocks, `pagination` holds the page
numbers and the next and previous page addresses, and `text_with_links` has each
link written as `[link text](URL)`.

The web page only listens on your own computer. To change its limits:
`SCRAPER_UI_MAX_PAGES` (default 100), `SCRAPER_UI_MAX_DEPTH` (default 3), `PORT` (default 5000).

## Host it on Render (free)

The repo has a `render.yaml` file, so Render sets most things up for you.

1. If the repo is private and you want it public: on GitHub open the repo,
   **Settings**, scroll to **Danger Zone**, **Change visibility**, **Public**.
2. Sign up at https://render.com (you can sign in with GitHub).
3. In Render, choose **New**, then **Blueprint**, and pick this repo.
   (For a public repo you can also paste its URL.)
4. Render asks for `SCRAPER_PASSWORD`. Type a password of your own and keep it somewhere safe.
5. Press **Apply** (or **Deploy Blueprint**) and wait for the build to finish.
6. Open the `.onrender.com` address Render shows. Sign in with user name `admin`
   and the password you chose.

Notes:
- The app won't run on Render without `SCRAPER_PASSWORD`, so strangers can't use it to send requests from your account.
- On the free plan the app sleeps after 15 minutes with no visitors and takes about a minute to wake.
- Change the user name with `SCRAPER_USERNAME`, and the page limit with `SCRAPER_UI_MAX_PAGES`, in the service's **Environment** settings.
- Each scrape runs while the page loads, so keep crawls small in the web page (the limit there is 50 pages).

## Use the command line

Scrape one page and print JSON:

```bash
python cli.py https://quotes.toscrape.com/
```

Crawl one level of links, save JSON and CSV:

```bash
python cli.py https://books.toscrape.com/ --depth 1 --max-pages 10 -o books.json --csv books.csv
```

One row per item, following "next" links through the pages:

```bash
python cli.py https://quotes.toscrape.com/ \
  --item "div.quote" \
  --field "quote=span.text" --field "author=small.author" --field "tags=div.tags a.tag" \
  --follow "li.next a" --depth 10 --csv quotes.csv
```

Take an attribute instead of text with `@`:

```bash
python cli.py https://books.toscrape.com/ \
  --item "article.product_pod" \
  --field "title=h3 a@title" --field "price=p.price_color" --field "link=h3 a@href" \
  --csv books.csv
```

### Options

| Option | What it does |
|---|---|
| `--depth N` | How many links deep to follow (0 = only the start page) |
| `--max-pages N` | Stop after N pages (default 20) |
| `--delay S` | Seconds between requests to a site (default 1, min 0.5) |
| `--follow CSS` | Only follow links matching this selector, e.g. `li.next a` |
| `--url-contains TEXT` | Only follow links whose URL contains TEXT |
| `--timeout S` | Seconds to wait for a page to answer (default 45). A slow or dropped page gets one more try |
| `--any-domain` | Also follow links to other sites |
| `--item CSS` | Make one record per matching element |
| `--field NAME=CSS[@attr]` | A value to collect; repeat for more fields |
| `--contact X` | Your URL or email, added to the user agent |
| `-o FILE` / `--csv FILE` | Save JSON / CSV |
| `--include-html` | Keep each page's raw HTML in the JSON |
| `--allow-private` | Allow localhost or private-network URLs |
| `-q` | No progress messages |

A field that matches several elements gives a list (joined with ` | ` in CSV).
Without `--item`, fields are collected for the whole page.

## Output

JSON holds the settings, every scraped page and every skipped page with the reason.
Each page has `url`, `status`, `depth`, `title`, `description`, `language`, `headings`,
`text`, `word_count`, `links`, `images`, `tables`, and `items` or `fields` if you asked for them.

CSV has one row per item when you use `--item`, otherwise one row per page.

See `sample-output/` for examples.

## Use it from Python

```python
from scraper import Scraper, ScrapeConfig, to_csv

cfg = ScrapeConfig("https://quotes.toscrape.com/", max_depth=3, follow_selector="li.next a",
                   item_selector="div.quote", fields=["quote=span.text", "author=small.author"])
result = Scraper(cfg).run()
open("quotes.csv", "w").write(to_csv(result))
```

## Tests

The tests run without the internet. They serve a small test site from `tests/site/`
on your own computer and check text extraction, item fields, pagination, robots.txt,
the wait between requests, the user agent, and that sign-in pages, CAPTCHA pages,
429 and 401 responses are skipped.

```bash
python tests/run_tests.py
```

## Files

- `scraper/core.py` crawler, robots.txt, waiting between requests, skip rules
- `scraper/extract.py` turns a page into data
- `scraper/export.py` JSON and CSV
- `cli.py` command line
- `app.py`, `templates/index.html` the web page
- `tests/` offline tests and test site
- `sample-output/` example results from the test site
