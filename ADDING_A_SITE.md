# Adding a new site

This is the full contract for writing a site scraper. The core engine in
`scraper/` handles HTTP, keyword/game filtering, dedup, change detection, and
Discord/console notifications. **You only write `fetch()`.**

Reference example: [`sites/ultrajeux.py`](sites/ultrajeux.py) — copy it.

## Steps

1. **Create `sites/<yoursite>.py`.** Copy `ultrajeux.py` as a starting point.
2. **Subclass `BaseScraper` and decorate with `@register`:**
   ```python
   from scraper.base import BaseScraper
   from scraper.models import Product, Availability
   from scraper.registry import register

   @register
   class MySite(BaseScraper):
       name = "mysite"                     # unique, lowercase, stable
       base_url = "https://www.mysite.com"

       def fetch(self):
           html = self.get(f"{self.base_url}/precommandes")
           soup = self.soup(html)
           for block in soup.select("div.product"):
               yield Product(
                   id=...,                  # stable & unique within this site
                   name=...,
                   url=self.absolute(href), # resolves relative links
                   price=...,               # raw string, or None if no price yet
                   release=...,             # raw date/availability text, or None
                   availability=Availability.PREORDER,  # best guess; see below
               )
   ```
3. **Enable it** by adding `"mysite"` to `SITES` in [`config.py`](config.py).
4. **Add a test** (optional but recommended): save a page to `fixtures/mysite.html`
   and assert your parser produces the expected products offline. See
   `tests/test_ultrajeux.py`.

## The `Product` fields

| field          | required | notes |
|----------------|----------|-------|
| `id`           | ✅       | Stable & unique within the site (e.g. the product id from its URL). This is the dedup key. |
| `name`         | ✅       | Product title. |
| `url`          | ✅       | Absolute link — use `self.absolute(href)`. |
| `price`        | —        | Raw string e.g. `"29,90 €"`. `None` (or "coming soon" wording) = no price yet. |
| `release`      | —        | Raw release/date text as shown. |
| `availability` | —        | One of `Availability.{COMING_SOON, PREORDER, IN_STOCK, OUT_OF_STOCK, UNKNOWN}`. Drives pre-order/restock events. |
| `category`     | —        | Helps game detection and shows in the embed. |
| `image_url`    | —        | Optional. |
| `game`         | —        | Usually leave default — the engine detects it from name/category. Set `game_hint` on the class if the whole site is one game. |

## If the site is on Shopify or WooCommerce, use the shared helper

Most sites belong to one of two families, and each has a module that already owns the
fiddly half. Use it — it is where the safety guards live (a page cap, so an endpoint
that ignores `?page` can't spin requests forever; a non-JSON guard, because a WAF
challenge served with HTTP 200 is not an empty catalogue; a non-array guard, because a
JSON *error object* decodes fine and then crashes the parser).

- **Shopify** (`scraper/shopify.py`) — `iter_collection_products(self, handle)` to
  paginate `/products.json`, `parse_common_fields(p, self.base_url)` for the shared
  fields. If the store splits products into variants (Shrink/No-shrink, colours,
  characters), price it with `cheapest_orderable_price(variants)` and take
  orderability as `any(v["available"] for v in variants)` — never `variants[0]`, which
  is routinely the dearer *or* the sold-out one.
- **WooCommerce Store API** (`scraper/woocommerce.py`) — `iter_products(self, LIST_URL)`
  to paginate `/wp-json/wc/store/v1/products`, `parse_common_fields(item, self)` for the
  shared fields, `format_price` for the minor-units conversion. Pass `strict=True` if
  the site sets `absence_means_unavailable` (a truncated read would then mark the
  shortfall sold out, so it must fail loudly instead), and `allow_empty=False` for a
  listing that is never legitimately empty.

Keep in your site file only what genuinely differs: which listings cover the catalogue,
the availability mapping (every shop signals a pre-order differently), and the game
attribution.

## If the site is on Shopify, tag it

Set `throttle_group = "shopify"` on the class (next to `base_url`). Shopify rate-limits
**per client IP across every store**, so the per-host throttle isn't enough once sites are
scraped in parallel — eight workers on eight different Shopify hosts still read as one
client bursting, and the edge answers `429` for all of them. The group puts every Shopify
site behind one shared 1 req/s clock. Anything that uses `scraper/shopify.py` or fetches
`/products.json` needs it; untagged, it silently spends the group's budget without
honouring it. Retailers on their own infrastructure leave it unset.

## If the site 403s no matter what you send

First rule out the ordinary causes (a wrong path, a missing `Referer`, an IP block). Then
check the one that no header can fix — a CDN fingerprinting the **TLS handshake**:

```bash
curl -s -o /dev/null -w '%{http_code}\n' "$URL"                 # 200?
.venv/bin/python -c "import requests;print(requests.get('$URL',timeout=20).status_code)"   # 403?
```

Same URL, same IP, seconds apart, curl 200 / `requests` 403 is the signature: the block is
decided from the handshake, before a single header is read, so no User-Agent or header set
will lift it. Set `impersonate = "chrome"` on the class and the site is fetched through
`curl_cffi` with a real browser fingerprint (in `requirements.txt`, so it is always
installed). Use it only on the sites that need it — every other site should stay on plain
`requests`. **Every Shopify site is one of them**: set both
`throttle_group = "shopify"` and `impersonate = "chrome"`, which
`tests/test_throttle_groups.py` enforces in CI.

If plain curl is refused too (a JS challenge, "Just a moment…", a proof-of-work page), go up
a rung rather than giving up: headless Chromium through `scraper/render.py` (see
`sites/play_in.py`), then a hardened browser, or solving the challenge in Python when it is
pure computation. Bypassing an anti-bot wall is in scope when it is not too complex — see
"Scraping philosophy" in `CLAUDE.md`. What never changes is the load: a bypass is a way in,
not a licence to fetch more.

If **curl, `requests` and headless Chromium are all refused** *and* a normal desktop
browser on the box's own network is refused too, it is an IP-level ban, and nothing
client-side will reach it. (If that desktop browser gets in, it is client detection —
headless gets flagged too — and the hardened-browser rung is the next thing to try; that
was uchotaku's case.) The only levers are cadence ones:
`SITE_MIN_INTERVAL` (how often the site is fetched) and `SITE_ACTIVE_HOURS` (which days
and hours it is fetched at all) in `config.py` — see `philibert`, which uses both.

**Before trusting any of the above, mind how you measured it.** Probing a hostile edge in
loops manufactures the very block you are diagnosing, and then every subsequent reading is
contaminated — this produced two wrong conclusions on 2026-07-28 (see the Shopify note in
`CLAUDE.md`). Use single requests spaced minutes apart, and if you have already swept a
host, wait hours before believing the next result.

## What you do NOT do

- ❌ No keyword filtering — `config.KEYWORDS` / `EXCLUDE_KEYWORDS` are applied centrally.
- ❌ No dedup / state — handled by `scraper/state.py`.
- ❌ No Discord / console code — handled by `scraper/notify/`.
- ❌ No `requests` setup — fetch via `self.get(url)`, or `self.get_json(url)` for a JSON API
  (shared client, retries, per-host throttle).
- ❌ **Never call `self.http.get*()` directly.** Only the `self.get` / `self.get_json` helpers
  apply your `impersonate` and `throttle_group`; the client underneath defaults both to
  `None`. The bypass looks correct and still fetches with urllib3's TLS fingerprint outside
  the shared clock — `onepiece-cards` shipped exactly that and was the only Shopify site
  rate-limited on 2026-07-29 while twenty peers were fine. CI now fails on it.
- ❌ No module-level mutable state — your `fetch()` runs on a **worker thread** (sites are
  scraped in parallel, see CLAUDE.md → "Parallel runs"). Module-level tables are fine as
  long as they're read-only constants; a cache or counter that `fetch()` writes to is not.

## Develop & test loop

```bash
.venv/bin/python run.py --list                    # confirm your site registered
.venv/bin/python run.py --site mysite --dry-run   # scrape + print events, no writes
.venv/bin/python -m pytest tests/test_mysite.py   # offline parser test
```

`--dry-run` never writes state and never sends Discord — iterate on it freely.
When the output looks right, drop `--dry-run` for a real run.
