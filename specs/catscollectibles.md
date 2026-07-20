# Site spec: catscollectibles

- **Base URL:** https://www.catscollectiblestcg.com
- **Listing URL(s):** `https://www.catscollectiblestcg.com/products.json?limit=250&page=N` (whole-catalog Shopify JSON API, root-level — **not** scoped under `/collections/<handle>/`)
- **Rendering:** JSON API (Shopify `products.json`)
- **robots.txt / rate limits:** No `Disallow` on `/products.json`. The file does carry a courtesy header asking agents to prefer the store's UCP/MCP endpoint for "catalog, cart, and checkout" over general scraping (`https://www.catscollectiblestcg.com/.well-known/ucp`), but this is a preference note, not a `Disallow` rule — flagging for the owner's awareness, not a technical blocker. No explicit crawl-delay. `/cart.js`, `/recommendations/products`, `/admin`, `/services`, `/sf_*` are disallowed but unused by this scraper.
- **Games covered & how distinguished:** The whole catalogue is **multi-TCG**, not Pokémon/One Piece only — see "Redundant listings dropped" below for the exact breakdown (Pokémon 204, One Piece 55, plus Yu-Gi-Oh, Magic, Weiss Schwarz, Union Arena, Dragon Ball, Disney/Lorcana, Riftbound, Naruto/Kayou, figures, stickers, accessories, etc., out of 353 total). Game is distinguished by Shopify **`tags`** (e.g. `"Pokemon"`, `"Pokemon tcg"`, `"One Piece"`, `"One Piece TCG"`), **not** reliably by the product title — see gotcha #1, this is the single most important detail in this spec.

## Pagination

`GET {base_url}/products.json?limit=250&page=N`, `N` starting at 1. Shopify's hard cap for `limit` is 250 (confirmed: page 1 returned exactly 250). Stop when a page returns **fewer than 250** products — page 2 returned 103, so the catalogue is exactly 353 products across 2 pages and page 3 need not be requested. No page-3 request was made in this recon (the 103-item page 2 is proof enough of the last page).

## Request budget

- **Listings to fetch per run:** 1 — the whole-catalog root `products.json` (not a `/collections/<handle>/products.json`). No per-game or per-language split is used.
- **Max page size used:** `limit=250` — Shopify's real hard cap (verified: page 1 returned exactly 250 rows).
- **Estimated requests per run:** **2** — page 1 (`limit=250&page=1` → 250 products) + page 2 (`limit=250&page=2` → 103 products, `< 250` → stop). Arithmetic: 353 total products ÷ 250/page → `ceil(353/250) = 2` pages = 2 requests.
- **Redundant listings dropped:** Considered per-game/per-language collections instead (the store's `/collections.json` lists 56 real collections, including 5 Pokémon splits — `pokemon-english`, `pokemon-japanese`, `chinese-pokemon`, `pokemon-korean`, `pokemon-spanish` — and 3 One Piece splits — `one-piece-english`, `one-peice-japanese` [sic], `one-piece-chinese`). Fetching those would cost **at least 8 requests/run** (one per collection, likely more once each paginates) just to reassemble what a single `products.json` call already returns in 2 — strictly worse, and fragile (guessed handles like `pokemon`, `one-piece`, `preorders` all resolve to HTTP 200 with an **empty** `products` array rather than 404, so a wrong handle fails silently). Also considered `/collections/all/products.json` (Shopify's implicit "everything" collection) as an alternative to the root `products.json` — it returns the same 353 products but in a **different page-1/page-2 split** (only 186/250 ids overlap with the root endpoint's page 1); since the root `products.json?limit=250` endpoint was already confirmed working before this recon started, stick with it rather than switching to an equivalent-cost alternative with a different (and unverified-stable) sort order.
- **Dedup note:** No dynamically-discovered URLs are involved (the two page requests are a fixed, static pattern), so there is nothing to `dict.fromkeys()`-style dedupe by URL. As a defensive habit (matching `sites/outpost.py`), accumulate parsed products by `id` in a `dict` across the two pages before yielding, in case Shopify's default sort ever shifts an item across the page-1/page-2 boundary mid-pagination (a live catalogue can reorder between two sequential requests) — cheap insurance, not something observed as a real problem in this fixture (353 unique ids, zero collisions across the two saved pages).

## Product container

Not HTML — each page's JSON body is `{"products": [ {...}, {...}, ... ]}`. 250 products in `fixtures/catscollectibles_products_page1.json`, 103 in `fixtures/catscollectibles_products_page2.json` (353 total, all unique `id`s, verified).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `str(product["id"])` | `"15098783990130"` | Shopify's numeric product id — stable & unique. |
| name          | `product["title"].strip()` | `"*Pre-Order* ONE PIECE × ROUND 1 Promo 1 Pack"` | |
| url           | `f"{base_url}/products/{product['handle']}"` | `"https://www.catscollectiblestcg.com/products/pre-order-one-piece-round-1-promo-1-pack"` | Canonical form; no `self.absolute()` needed since it's built directly, but using it is harmless. |
| price         | `f"{variants[0]['price']} USD"` | `"84.99 USD"` | Store is USD; no "no price yet" wording observed — every product in the fixture has a numeric `variants[0]["price"]`. See currency gotcha below. |
| release       | regex over `body_html` (best-effort, see gotcha #3) | `"Approx. August 03"` | Freeform prose, not a structured field — usually `None`. |
| availability  | derived from title marker + `variants[0]["available"]` | `PREORDER` | See mapping below — this is the whole point of this site. |
| image_url     | `product["images"][0]["src"]` if present | `"https://cdn.shopify.com/s/files/.../CopyofProduct_855f2b92....png?v=1783681828"` | |
| category      | `", ".join(filter(None, [product.get("product_type", ""), *product.get("tags", [])]))` | `"Trading Cards, One Piece, One Piece TCG"` | **Must include tags — see gotcha #1.** |

Extraction verified against the two saved fixture pages with a standalone parser (353/353 products parsed without error); sample outputs above are the real extracted values, not guesses.

## Availability mapping

Title marker regex: `re.compile(r"pre-?order", re.I)` matched against `product["title"]` (catches `*Pre-order*`, `*Pre-Order*`, `*PREORDER*` — the three observed forms, asterisks and hyphen both optional).

- Title matches the pre-order marker, `variants[0]["available"] == False` → `Availability.COMING_SOON` (pre-order pending) — e.g. *"\*Pre-order\* Naruto - Special Collector Box Ninja Age"* (`available: false`, price `114.99`, `body_html` says "Releases: Approx. August 03").
- Title matches the pre-order marker, `variants[0]["available"] == True` → `Availability.PREORDER` (pre-order open) — e.g. *"\*PREORDER\* LORCANA Disney Booster box : Attack of the Vine (JAPANESE)"* (`available: true`, price `114.99`).
- No pre-order marker in title, `available == True` → `Availability.IN_STOCK` — e.g. *"ONE PIECE Gakuen Vol.10"* has no marker but `available: false` → `OUT_OF_STOCK` (see next line); a genuinely in-stock example is any of the 295 variants with `available: true` and no title marker.
- No pre-order marker in title, `available == False` → `Availability.OUT_OF_STOCK` — e.g. *"ONE PIECE Gakuen Vol.10"* (`available: false`, no title marker — an ordinary sold-out item, not a pre-order).

**Orderability signal (state which field decides it):** `variants[0]["available"]` (bool). There is no `Preorder` **tag** on this store (checked: zero tags contain "pre"/"order" across all 353 products) — the *only* pre-order signal is the literal `*Pre-order*`/`*PREORDER*` marker Cat's Collectibles puts in the product **title**, combined with `available` for the pending↔open split. Confirmed against 3 real examples in the fixture: 2 titled pre-orders sit at `available: false` (COMING_SOON) and 1 sits at `available: true` (PREORDER) — both branches are represented in the saved fixture.

> ⚠️ Reserve `PREORDER` for pre-orders you can actually order right now (see the framework-wide warning in `ADDING_A_SITE.md`/this template) — do not use the presence of a real numeric price as the orderability signal on this site, since **every** product here (pending pre-orders included) already carries a real price. `available` is the only signal that flips.

## Implementation notes / gotchas

1. **`category` MUST fold in `tags`, not just `product_type` — this is the critical detail for this site.** Product titles frequently do **not** contain the word "Pokemon" or "One Piece" at all (e.g. `"3 Pack Bundle (Spanish)"`, `"Terapagos UPC (Spanish)"`, `"Night Wanderer Booster Box"`, `"OP12 - Legacy of the Master"`, `"Monkey D Luffy ST21-014 Weekly Shonen Jump 2025 Promo"`) — the game is only known via `tags` (`"Pokemon"`, `"Pokemon tcg"`, `"One Piece"`, `"One Piece TCG"`). `scraper/filters.py`'s `is_target()` / `detect_game()` only look at `f"{product.name} {product.category}"` — **`Product` has no `tags` field**, so if `category` is set to `product_type` alone (the pattern used in `sites/outpost.py`), the central keyword filter only catches **64/353 (18%)** of products. Measured directly against both fixture pages: with `category = ", ".join([product_type, *tags])`, **259/353** products match `KEYWORDS = ["one piece", "pokemon"]` — exactly the 204 Pokémon-tagged + 55 One-Piece-tagged total, i.e. **100% coverage** of both games' tagged products. Get this wrong and the scraper will silently miss 81% of Pokémon products and 36% of One Piece products (they'll be fetched, parsed, and yielded, then dropped by the *central* filter with no error — the classic silent-miss failure mode).
2. **Set `language_hint = "en"`.** This is a US/English store; most product titles carry no explicit language tag. `scraper.filters.is_french()` defaults untagged text to "French" (the heuristic is tuned for French retailers), which would wrongly route every untagged English product as French and let it slip into the French-only curated deal channels (`DEAL_ALERT_RULES` / watchlist `language: "fr"` gate). Mirrors `sites/japondemande.py`'s `language_hint = "jp"` for the same reason, just the opposite language. (Products explicitly tagged `(Japanese)`, `(Spanish)`, `(Chinese)`, `(Korean)` in the title will still read correctly via the name-based heuristic since those are explicit non-English/non-French tags either way — `language_hint` only changes the *default* for untagged items.)
3. **Resolved: currency is USD, and `scraper/deals.py` gained a USD bucket for it.** Recon found `parse_price()` special-cased only `"chf"`, so a `"114.99 USD"` string fell into the `"EUR"` bucket and was judged against a EUR-calibrated 🔥 threshold *and rendered with a `€` sign*. This site's landing added the missing bucket: `parse_price()` now recognises `"usd"`/`"$"`, `format_price()` renders `$5.00`, and `config` carries `GREAT_DEAL_THRESHOLD["USD"] = 5.0` / `GREAT_DEAL_MIN["USD"] = 3.0` — deliberately below the 6.4 EUR figure because US retail boosters are cheaper at MSRP, so 6.4 there would flag ordinary pricing. No FX: each item is still judged against its own market. **Remaining caveat:** rules that compare a bare amount against a cap (`scraper/watchlist.py`'s `max_price`) still do so 1:1 across currencies, so a `max 65` watchlist rule matches a $64.99 item — documented in that module, not fixed. The curated **type-based** deal channels are unaffected either way: `is_deal_alert()` requires `is_french_product()`, which `language_hint = "en"` makes `False` for every product from this site.
4. **Resolved: the shared `scraper.shopify.iter_collection_products()` helper was extended rather than duplicated.** Recon flagged that it hardcoded `{base_url}/collections/{handle}/products.json` while this site is scraped from the **root** `{base_url}/products.json`, and left the choice to the implementer: hand-roll a local loop, or add a "no handle" root mode. Code review chose the latter — `handle` is now optional (`handle=None` → root catalogue), so this site's guards (the `MAX_PAGES` bound, the `JSONDecodeError` guard, and the non-object-JSON guard added at the same time) stay in the one place every Shopify site gets them from. `sites/catscollectibles.py` just iterates `iter_collection_products(self)`.
5. **`release` is unreliable freeform prose — expect `None` most of the time.** `body_html` sometimes has a clean `"Release Date: Saturday, July 18, 2026"` line and sometimes has a sentence like `"...released at the Mega Festa 2026 in South Korea!"` where the same word appears mid-sentence. A regex anchored on a literal colon — `re.compile(r"Release\s*(?:s|d)?\s*(?:date)?\s*:\s*([^<\n]{3,60})", re.I)` — was tested against both fixture pages and matches cleanly on only **5/353** products (all correct, no garbage) versus a looser regex that pulled in nonsense substrings like `"d at the Mega Festa 2026..."`. Use the strict, colon-anchored version and accept that `release` will be `None` for the great majority of products, including some real pre-orders — that's fine per the `Product` contract (optional field), don't over-invest here.
6. **Multi-variant products (12/353, e.g. size variants "Slim"/"Jumbo", or the 3-tier "CatCrate") only reflect `variants[0]`**, matching the existing `sites/outpost.py` / `sites/japondemande.py` precedent. A variant-level partial state (one size sold out, another in stock) collapses to whatever `variants[0]` happens to be — accepted as a known simplification, not something to special-case.
7. **This is a genuinely multi-TCG storefront** (Yu-Gi-Oh, Magic, Weiss Schwarz, Union Arena, Dragon Ball, Disney/Lorcana, Riftbound, Naruto/Kayou promos, plus figures/stickers/accessories/VIP raffle-style items) — per the contract, the scraper should **not** pre-filter by game/type; yield everything with a valid `id`+`variants[0]` and let the central `KEYWORDS`/`GAME_KEYWORDS` filter (which works correctly once gotcha #1 is applied) do the narrowing.
8. No "coming soon, no price yet" wording exists anywhere in this catalogue (checked titles for "coming soon"/"announc*" — zero matches) — every product, pre-orders included, always has a real numeric price. Don't treat a present price as an in-stock/orderable signal on this site (see the ⚠️ warning above).

## Suggested skeleton

```python
"""Cat's Collectibles pre-sale scraper.

Shopify storefront; the whole-catalog root `products.json` API (not a
`/collections/<handle>/products.json`) gives full Pokémon + One Piece coverage
in 2 requests/run — see specs/catscollectibles.md "Request budget" for why the
per-game/per-language collections (8+ requests) were rejected.
"""

from __future__ import annotations

import json
import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

PREORDER_RE = re.compile(r"pre-?order", re.I)
RELEASE_RE = re.compile(r"Release\s*(?:s|d)?\s*(?:date)?\s*:\s*([^<\n]{3,60})", re.I)

PAGE_SIZE = 250
MAX_PAGES = 20  # generous headroom; catalogue is 2 pages today


@register
class CatsCollectibles(BaseScraper):
    name = "catscollectibles"
    base_url = "https://www.catscollectiblestcg.com"

    # US/English store; untagged names would otherwise default to "French" via
    # scraper.filters.is_french and wrongly qualify for the French-only deal
    # channels — see spec gotcha #2.
    language_hint = "en"

    def fetch(self) -> Iterable[Product]:
        by_id: dict[str, Product] = {}
        for page in range(1, MAX_PAGES + 1):
            url = f"{self.base_url}/products.json?limit={PAGE_SIZE}&page={page}"
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                logger.warning("[%s] non-JSON response for %s", self.name, url)
                break
            products = data.get("products", [])
            for p in products:
                product = self._parse_product(p)
                if product is not None:
                    by_id[product.id] = product
            if len(products) < PAGE_SIZE:
                break
        yield from by_id.values()

    def _parse_product(self, p: dict) -> Product | None:
        product_id = str(p.get("id", ""))
        variants = p.get("variants") or []
        if not product_id or not variants:
            return None
        v = variants[0]
        raw_price = v.get("price")
        price = f"{raw_price} USD" if raw_price else None
        available = bool(v.get("available"))
        name = p.get("title", "").strip()

        # See spec gotcha #1: tags, not just product_type, carry the game.
        tags = p.get("tags") or []
        category = ", ".join(filter(None, [p.get("product_type", ""), *tags]))

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1).strip() if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images else None

        return Product(
            id=product_id,
            name=name,
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(name, available),
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _availability(name: str, available: bool) -> Availability:
        is_preorder = bool(PREORDER_RE.search(name))
        if is_preorder:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "catscollectibles" to SITES in config.py
- [ ] Write sites/catscollectibles.py per field mapping above
- [ ] **Set `category` to include `tags`, not just `product_type`** (gotcha #1) — verify by asserting the parser matches `config.KEYWORDS` on a Pokémon/One Piece product whose *title* has neither word (e.g. `"Terapagos UPC (Spanish)"` or `"OP12 - Legacy of the Master"`)
- [ ] Set `language_hint = "en"` on the scraper class (gotcha #2)
- [ ] Add tests/test_catscollectibles.py asserting parse of fixtures/catscollectibles_products_page1.json and fixtures/catscollectibles_products_page2.json (read as bytes/JSON, not HTML)
- [ ] Verify: `.venv/bin/python run.py --site catscollectibles --dry-run`
- [ ] Confirm pre-order states are split: title has the pre-order marker + `available: false` -> COMING_SOON, title has the marker + `available: true` -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count matches the Request budget: exactly 2 requests (`products.json?limit=250&page=1` then `&page=2`), no per-collection or per-language fetches
- [ ] Note (no fix required here) the USD-vs-EUR currency mismatch in the generic per-booster deal flag (gotcha #3) — flag to the owner if it produces a visibly wrong 🔥 on this site later
