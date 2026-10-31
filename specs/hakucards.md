# Site spec: hakucards

- **Base URL:** https://hakucards.fr
- **Listing URL(s):** `https://hakucards.fr/products.json?limit=250` (store-wide, one page)
- **Rendering:** JSON API (Shopify `/products.json`) — no HTML scraping needed
- **robots.txt / rate limits:** Standard Shopify/Cloudflare robots.txt (see below); no
  explicit crawl-delay. `/products.json` is not disallowed. No anti-bot challenge observed
  on a handful of polite, spaced requests (plain `curl` + browser UA got clean 200s
  throughout recon) — but per project convention **every Shopify site sets
  `impersonate = "chrome"`** regardless (enforced by `tests/test_throttle_groups.py`),
  so implement it that way even though this recon saw no 403/429.
  robots.txt is Shopify's current templated file; notable line: `Sitemap:
  https://hakucards.fr/sitemap.xml`. It also carries Shopify's new agentic-commerce
  boilerplate (a UCP/MCP endpoint, a `shop.app/SKILL.md` recommendation) — irrelevant to
  this scraper, which reads the plain public JSON API like any other Shopify store.
- **Games covered & how distinguished:** Single dedicated TCG pre-order shop. Every one of
  the 10 live products' **titles** say "Pokémon" or "One Piece" explicitly (no rival-game
  products seen). `product_type` and `tags` are **empty on every product** (verified across
  all 10), so game must be derived from the **title text**, not from structured fields —
  same situation as `monpokestore` but without even a tags fallback. Since the store-wide
  feed already covers both games (no split-by-collection fetch needed), `category` is set
  to a plain game label (`"Pokémon"` / `"One Piece"`) derived from the title, mirroring
  `sites/monpokestore.py`'s convention — this also feeds the core keyword gate
  (`filters.is_target`/`detect_game` read `name + category`), belt-and-braces given the
  title already names the game outright.

## CRITICAL: the store is intermittently, deliberately closed (password gate)

**This is a normal, recurring, expected state for this site, not a breakage or a bot
block.** The owner manually re-enables Shopify's merchant password gate whenever he has no
stock to sell, and re-opens the storefront when new stock lands. The scraper **must** treat
the closed state as "no products right now" and yield nothing quietly — **never raise**.

- **Verified live today (2026-09-05): the store is currently OPEN.** `GET
  https://hakucards.fr/` → `200`, real homepage HTML (183,250 bytes), with working
  `/collections/pokemon` and `/collections/one-piece` links and real product content.
  `GET /products.json?limit=250` → `200 application/json` with the live catalogue (10
  products). This directly contradicts the *previous* recon session (2026-09-03), which is
  exactly the point — the state flips.
- **From the previous (2026-09-03) recon, while the gate was up** (not re-verified today,
  since re-triggering the closed state is neither possible nor desirable — trust that
  report per project policy):
  - Every storefront HTML path (including `/`) served an **identical 91,272-byte splash
    page** — the Shopify "Opening soon" / password-entry template.
  - `/products.json` and `/collections.json` both answered **HTTP 401 with an empty body**
    (no JSON, nothing to parse).
  - No 200-with-splash-body case was reported on the JSON endpoints — the dangerous
    "silently looks like success" case did **not** occur there; the 401 status itself is
    the tell for those two endpoints. The **HTML** splash, by contrast, *is* a 200 you must
    not mistake for a normal storefront page if the implementation ever falls back to HTML
    (it should not — this scraper is JSON-only).
- **Implementation requirement:** treat a non-2xx (in particular `401`) or a non-JSON /
  non-`{"products": [...]}`-shaped body from `/products.json` as "closed right now" and
  yield nothing — do not raise, do not treat it as a scraper failure. `scraper/shopify.py`'s
  `iter_collection_products` guards a **200** that isn't real JSON (its `JSONDecodeError`
  and non-dict guards), but it does **not** guard the HTTP layer at all: `scraper.get()`
  calls `resp.raise_for_status()` (`scraper/http.py`), so a 401 raises **before**
  `iter_collection_products` ever sees a body — its guards never fire for this site's
  closed state. **This site plugin must add its own try/except around the fetch that
  `iter_collection_products`/`scraper.get` does not provide.**
  - **Verified exact exception type to catch, given `impersonate = "chrome"` is used (per
    the project convention for every Shopify site — see gotchas):** the underlying client
    is `curl_cffi`, not `requests`, so the raised exception is
    `curl_cffi.requests.exceptions.HTTPError`, **not** `requests.exceptions.HTTPError`.
    Confirmed live against this exact host (`curl_cffi.requests.Session(impersonate=
    "chrome").get(...)` against a 404 path on hakucards.fr, then `.raise_for_status()`):
    the exception exposes `.response.status_code`, so the closed-store case is
    distinguishable by checking `err.response.status_code == 401` specifically — don't
    swallow every HTTP error uncritically (a persistent 403/500 unrelated to the password
    gate should still surface as a real failure, not silently read as "no stock").
  - Concretely: wrap the single `/products.json` request (or the loop from
    `iter_collection_products`) in `try: ... except curl_cffi.requests.exceptions.HTTPError
    as e: if e.response is not None and e.response.status_code == 401: log at INFO
    ("hakucards is currently closed (password gate) — 0 products") and return/yield
    nothing; else: re-raise` — so a genuine, unrelated failure still reaches the runner's
    per-site exception handler (and eventually the ops alarm via
    `ALARM_MIN_FAILING_HOURS`), while the routine, owner-driven closed state does
    not count against it.
  - If a future change swaps away from `impersonate = "chrome"` for this site, re-verify
    which exception class actually gets raised — `requests.exceptions.HTTPError` also
    exposes `.response.status_code`, so the *shape* of the check carries over, but the
    `except` clause's class must match whichever client is actually in use.

## Pagination

Single store-wide endpoint: `GET /products.json?limit=250`. Verified `page=2` on today's
catalogue returns `{"products": []}` — confirms the whole 10-product catalogue fits on page
1 at the max Shopify page size (250). **Stop condition:** page returns 0 products, or (as a
belt-and-braces cap, matching every other Shopify site in this repo) a fixed page-count
ceiling from `scraper.shopify.iter_collection_products`. In practice, given the catalogue
size (10 products today, and this is a small dedicated pre-order shop, not a general
retailer), it is very unlikely to ever need a second page — but the guarded pagination loop
handles it for free if the catalogue grows.

## Request budget

- **Listings to fetch per run:** 1 — the store-wide `/products.json?limit=250`. Verified it
  already contains **all 10 live products, both games** (1 Pokémon + 9 One Piece); no
  per-collection split is needed or beneficial.
- **Max page size used:** `limit=250` (Shopify's documented cap). One page covers today's
  entire 10-product catalogue with room for the store to grow to 250 products before a
  second page is ever needed.
- **Estimated requests per run:** **1** (plus, if closed, still just 1 — a 401 on that same
  single request, not a retry storm). This ties the leanest budgets in this repo
  (`hitndrop`, `tradingcardsxxx` at 2/run) and beats them, because this store's whole
  catalogue is small enough to skip even the collection split those two use.
- **Redundant listings dropped:** `/collections/pokemon/products.json` (1 product) and
  `/collections/one-piece/products.json` (9 products) were fetched during recon to confirm
  coverage — together they are exactly the same 10 products as the store-wide feed (verified
  by title), so fetching them in addition would be 2 wasted requests/run for zero new
  coverage. `/collections/scelle/products.json` (8 of the 9 One Piece products — it excludes
  the non-"Précommande"-titled "Display OP16") and `/collections/singles/products.json`
  (0 products today) were also checked and are redundant/empty subsets. None of the four
  collection endpoints is kept.
- **Dedup note:** not applicable — a single store-wide JSON request needs no
  discovered-URL dedup (contrast with a site that discovers per-category links from a nav
  page).

## Product container

Each element of the top-level `products` array in the JSON response is one product.
10 products in the fixture (`fixtures/hakucards.json`, pretty-printed copy of
`/products.json?limit=250` fetched 2026-09-05).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `product["id"]` (int, stringified) | `"15800187978076"` | stable Shopify product id |
| name          | `product["title"].strip()` | `"Pokémon TCG - ETB 30 Ans (Précommande)"` | |
| url           | `f"{base_url}/products/{product['handle']}"` | `https://hakucards.fr/products/pokemon-tcg-etb-30-ans-precommande` | use `self.absolute()` or build directly; `handle` is already a clean slug |
| price         | cheapest **orderable** variant's `price`, via `scraper.shopify.cheapest_orderable_price(variants)` | `"75.00 €"` | every sampled product is single-variant ("Default Title") today, but still go through the shared helper — never `variants[0]` (see `sites/monpokestore.py`) |
| release       | none found | `None` | `body_html` mentions "la sortie" (the release) in prose but no parseable date on any sampled product; leave `release=None` |
| availability  | derived from variant `available` + title pre-order marker | `COMING_SOON` (8/10 today) | see mapping below |
| image_url     | `product["images"][0]["src"]` if present | `https://cdn.shopify.com/s/files/1/1043/9340/8860/files/ETB-30-ans-Pokemon.png?v=1788528290` | |
| category      | game label derived from title (`"Pokémon"` / `"One Piece"` / `""`) | `"Pokémon"` | see `_GAME_TAGS`-style helper in `sites/monpokestore.py`, adapted to read the **title** instead of (empty) `tags` |

## Availability mapping

Every one of the 10 live products has a single variant; `available` is that variant's
Shopify `available` boolean (use `scraper.shopify.cheapest_orderable_price` / the
`any(v["available"] for v in variants)` pattern from `monpokestore.py` if the store ever
adds multi-variant products). The **pre-order tell is the title**, not a tag: 8 of 10 titles
carry the literal string "(Précommande)"; the 2 that don't ("Premium Card Collection …
ONE PIECE DAY'26 …" and "One Piece TCG - Display OP16 - Time of The Battle") have no
pre-order wording anywhere (title or `body_html`) and no `tags` (empty on every product).

- `available == False` **and** title contains "précommande"/"precommande" (case/accent
  insensitive — use `filters.normalize`) → `Availability.COMING_SOON` (pre-order pending;
  this is **8 of the 10 products today** — every "(Précommande)"-titled item currently
  shows `available: false`, i.e. right now the *entire visible pre-order slate* is
  pending, not yet orderable)
- `available == True` **and** title contains "précommande"/"precommande" →
  `Availability.PREORDER` (pre-order open — **not observed live today**; no sampled
  product had `available: true`, so this branch is the honest, unexercised symmetric
  counterpart, same situation `tradingcardsxxx.py`'s spec documented for its `COMING_SOON`
  branch, mirrored here)
- `available == True` **and** no pre-order wording in the title → `Availability.IN_STOCK`
  (not observed live today — no sampled product is both available and non-pre-order-titled)
- `available == False` **and** no pre-order wording in the title →
  `Availability.OUT_OF_STOCK` — **2 of 10 products today**: "Premium Card Collection …
  ONE PIECE DAY'26 …" (45,00 €, no pre-order marker, description talks about a past/future
  promo event but sets no date) and "Display OP16 - Time of The Battle" (190,00 €, empty
  `body_html`, looks like a stale/discontinued listing). Neither offers a stronger signal
  than "not marked as a pre-order and not currently buyable", so `OUT_OF_STOCK` is the
  honest read rather than guessing `COMING_SOON`.

**Orderability signal (state which field decides it):** the Shopify variant `available`
boolean — never inferred from price alone (every product here, pending or not, already
carries a firm price per the site's own pre-order policy: *"Le prix affiché est ferme : il
ne changera pas d'ici la sortie"*). The title's "(Précommande)" substring decides *only*
whether a false/true `available` should read as COMING_SOON/PREORDER (pre-order branch) or
OUT_OF_STOCK/IN_STOCK (ordinary branch) — it is never itself the availability.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** All 8
> "(Précommande)"-titled products currently have `available: false` — every single one is
> `COMING_SOON`, none is `PREORDER`, despite every one of them already showing a firm price.
> A real price is not evidence of orderability on this store — the site's own stated policy
> is to display the locked-in price *before* the item is orderable. Classifying any of
> today's 8 pending items as `PREORDER` up front would mean the `COMING_SOON → PREORDER`
> transition (and the `PREORDER_OPEN` Discord alert) never fires when the owner actually
> opens it for orders — exactly the failure mode this project's own guardrail warns about.

## Implementation notes / gotchas

- **The closed/password-gate state is the headline gotcha for this site — see the CRITICAL
  section above.** Do not treat a 401 on `/products.json` as a scraper error; treat it as
  "0 products, try again next run". This will recur regularly (the owner opens/closes the
  storefront as stock arrives and sells out), so alarms should not fire on it, and state
  should not record a false stockout — the state file simply carries forward last-seen
  products from the last run.
- **Reuse `scraper/shopify.py`, don't re-derive it.** Use `iter_collection_products` (no
  `handle` argument reads the root `/products.json`), `parse_common_fields`, and
  `cheapest_orderable_price` per this project's stated convention for Shopify sites — the
  guarded pagination loop (page cap, non-JSON guard, non-array guard) already exists there
  and should not be duplicated in the site plugin.
- **`product_type` and `tags` are empty on every product (10/10 sampled).** Game detection
  and the pre-order tell both have to come from the **title string**, unlike most other
  Shopify sites in this repo which lean on `tags` or `product_type`. Normalize with
  `filters.normalize` before substring-matching "pokemon"/"one piece"/"precommande" so
  accents (`Pokémon`, `précommande`) don't need to be spelled out twice.
- **This store is tiny and single-purpose** (10 products, all Pokémon/One Piece, mostly
  pre-orders) — expect the tracked-product count to track the fetched count almost 1:1.
  Estimated **tracked-product count today: 10 of 10** (100% — every product's title
  contains "Pokémon" or "One Piece" and nothing else needs excluding). This will fluctuate
  a lot run to run as the owner adds/sells out stock and opens/closes the gate — that
  volatility is expected and is the whole point of watching this site closely.
- Standard project convention applies even though no 403/429 was observed during recon:
  `throttle_group = "shopify"` (shared per-IP Shopify rate-limit clock across every
  Shopify site in the fleet) and `impersonate = "chrome"` (enforced by
  `tests/test_throttle_groups.py` for any site using `/products.json`).
- No `release` date is parseable from any sampled product's `body_html` — leave
  `Product.release = None` rather than inventing a regex against prose that only ever says
  "la sortie" without a date.


## AMENDMENT (owner decision, post-recon) — raise `SiteClosed`, don't yield nothing

Recon's *observations* above are authoritative and unchanged: the closed state is a
**401 with an empty body** on `/products.json`, and with `impersonate = "chrome"` the
raised exception is `curl_cffi.requests.exceptions.HTTPError` carrying
`.response.status_code`. (Independently reconfirmed offline against curl_cffi 0.15.0:
that class is **not** a subclass of `requests.HTTPError` — it descends from `OSError` —
so an `except requests.HTTPError` would never fire here.)

What changed is the **handling**. Recon's suggested `return` (yield nothing on a 401)
contradicts recon's own stated requirement two bullets above it — *"state should not
record a false stockout — the state file simply carries forward last-seen products"* —
and it is wrong for three independent reasons:

1. It reports a catalogue the shop never served. `status.update_state` folds the report
   in as a green `0 vus / 0 suivis` and refreshes `last_success` every five minutes, so a
   shop whose gate never lifts is indistinguishable from a healthy one, and from a
   scraper that silently stopped finding products.
2. It clobbers the site's recorded timing. `SiteReport.duration` defaults to `0.0` and
   `save_timings` only maps `error is not None` to `None`, so a closure writes a
   *successful* zero-second run over the real duration.
3. It becomes actively destructive the moment this site — or a copy of it — sets
   `absence_means_unavailable`: `runner.py:417` would read every previously-seen product
   as missing, rewrite it `OUT_OF_STOCK`, and alert **every product at once** as
   `BACK_IN_STOCK` on the re-open.

**So `fetch()` raises `scraper.base.SiteClosed` on the 401.** `runner._safe_run_one`
catches it ahead of the generic handler and keeps it out of `RunResult.reports` — the
same shape as the runner's throttle and active-hours skips, which is what "this run did
not happen" already looks like in this codebase:

- no state write (`_run_one` raised before its save block) ⇒ the previous snapshot is
  carried verbatim, no false stockout, no re-open flood
- no events ⇒ nothing reaches Discord
- no report ⇒ the recorded timing is left alone and no alarm can fire; a closure reads
  as a recovery on the alarm side
- the name goes to the board alone (`RunResult.closed`) ⇒ a 🔒 line, and any failure on
  record is cleared (amended 2026-10-31: keeping the last entry left a DNS outage red for
  as long as the shop stayed shut)

**An empty catalogue (a 200 carrying zero products) raises `SiteClosed` too.** It is the
same fact reached by a different door — the owner unpublishing everything while
restocking, an edge/CDN cache, or a password-gate variant answering 200 rather than 401.
Deliberately *not* `allow_empty=False` (WooCommerce's flag for this), which raises
`ValueError` and would therefore alarm: for this shop "nothing for sale right now" is the
normal state the owner asked to keep silent.

**`absence_means_unavailable` stays False** (the default). The owner initially specified
`True` on the reasoning that a withdrawn product is genuinely not orderable, but the
recon fixture shows this shop *lists* its sold-out items — all 10 products carry
`available: false` and are still in the feed — so the variant flag already is the
sell-out signal and the `OUT_OF_STOCK` transition fires from it. Same call, same reason,
as `sites/ironshop.py`. Turning it on would make any catalogue shrink a mass stockout for
no gain.

**`strict=True` is passed anyway**, as cheap insurance rather than a requirement. That
parameter is new (mirrored from `scraper.woocommerce.iter_products`); without it the
helper silently returns a *partial* catalogue on a non-JSON page, a non-dict body, or the
page cap, and the run reports success over a fraction of the shop. `strict=True` raises
`ValueError` on all three — genuine breakage, which *should* alarm, unlike the 401.
This store's whole catalogue fits one page, so those paths should never fire.

Only a positively-identified 401 is quiet. A 403, 500 or timeout still propagates and
still alarms; a shop that is truly broken must go red rather than go silent.

## Suggested skeleton

```python
"""HakuCards — Shopify storefront JSON API, no HTML scraping.

Small, dedicated Pokémon/One Piece pre-order shop. Whole catalogue (10 products
today) fits on one page of the store-wide /products.json?limit=250 — 1
request/run, the leanest budget in this repo. The owner deliberately toggles
Shopify's password gate on/off with stock; a 401 there means "closed right
now", not a scraper failure — see specs/hakucards.md.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from curl_cffi.requests.exceptions import HTTPError as CurlHTTPError

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import cheapest_orderable_price, iter_collection_products, parse_common_fields

logger = logging.getLogger(__name__)


@register
class Hakucards(BaseScraper):
    name = "hakucards"
    base_url = "https://hakucards.fr"
    throttle_group = "shopify"
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        # iter_collection_products(self) with no handle reads the root
        # /products.json — the whole catalogue in one request. It guards a
        # 200 that isn't real JSON, but NOT the HTTP layer: self.get() calls
        # raise_for_status() (scraper/http.py), so when the owner has the
        # password gate up, this raises curl_cffi's HTTPError with a 401
        # before iter_collection_products ever sees a body. That is this
        # site's normal "no stock right now" state, not a scraper failure —
        # see specs/hakucards.md's CRITICAL section — so it must be caught
        # here, not left to propagate to the runner's per-site handler.
        try:
            raw_products = list(iter_collection_products(self))
        except CurlHTTPError as e:
            status = e.response.status_code if e.response is not None else None
            if status == 401:
                logger.info(
                    "[%s] closed right now (password gate, HTTP 401) — 0 products",
                    self.name,
                )
                return
            raise  # a different HTTP failure is a real problem; let it surface

        for raw in raw_products:
            product = self._parse_product(raw)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        common = parse_common_fields(p, self.base_url)
        if common is None:
            return None

        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)
        name_norm = normalize(common.title)
        is_preorder = "precommande" in name_norm

        if is_preorder:
            availability = Availability.PREORDER if available else Availability.COMING_SOON
        else:
            availability = Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

        if "pokemon" in name_norm and "one piece" not in name_norm:
            category = "Pokémon"
        elif "one piece" in name_norm:
            category = "One Piece"
        else:
            category = ""

        return Product(
            id=common.id,
            name=common.title,
            url=common.url,
            price=cheapest_orderable_price(variants),
            availability=availability,
            image_url=common.image_url,
            category=category,
        )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "hakucards" to SITES in config.py
- [ ] Write sites/hakucards.py per field mapping above
- [ ] Add tests/test_hakucards.py asserting parse of fixtures/hakucards.json (all 10
      products, including both non-"Précommande"-titled ones → OUT_OF_STOCK, and both
      games' `category` label)
- [ ] Verify: `.venv/bin/python run.py --site hakucards --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON,
      open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count matches the Request budget (1 request/run, no
      per-collection duplicate fetches)
- [ ] **Confirm a 401 on `/products.json` (password-gate closed) yields an empty product
      list without raising** — this is the site's single most important behavioural
      quirk. If possible, add a unit test simulating a 401/empty-body response and assert
      `fetch()` yields nothing rather than propagating an exception.
