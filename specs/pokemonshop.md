# Site spec: pokemonshop

- **Base URL:** https://www.pokemonshop.fr
- **Listing URL(s):** `https://www.pokemonshop.fr/products.json?limit=250&page=1` (site-wide
  Shopify JSON API — no HTML listing needed)
- **Rendering:** JSON API (Shopify `products.json`)
- **robots.txt / rate limits:** No crawl-delay directive. `robots.txt` explicitly documents
  this as a "Shopify storefront" and disallows only private/transactional paths
  (`/admin`, `/cart`, `/checkout`, `/account`, filter/sort crawl traps) — `/products.json`
  and `/collections/*/products.json` are not disallowed. No special rate-limit header
  observed; use the shared session's default politeness.
- **Games covered & how distinguished:** Pokémon (`vendor: "The Pokemon Company"`,
  `product_type` in {Display, Coffret, Tripack, Booster, Pokébox, Duopack, ...}) plus
  **Yu-Gi-Oh** (`product_type` in {Yugioh, yugioh}) sold on the same catalogue. **No One
  Piece products found** — of 242 live products, `product_type` breakdown is: Display 28,
  Coffret 89, Tripack 18, Booster 18, Yugioh 51+1, Pokébox 20, Duopack 7, Accessoires 7,
  Jeux 2, Console 1 — no One Piece category or title anywhere. This is a Pokémon (+
  Yu-Gi-Oh) specialist store. The scraper should still yield every product (no in-scraper
  filtering per the contract); the central `config.KEYWORDS`/game-detection will keep only
  Pokémon items (Yu-Gi-Oh titles won't match Pokémon/One Piece keywords and are dropped
  centrally — no `game_hint` needed since the catalogue is mixed, not single-game).

## Pagination
Standard Shopify `products.json` pagination: `?limit=250&page=N`, loop while a page
returns exactly `limit` products, stop on the first page returning fewer than `limit`
(or an empty list). Verified: `page=1` with `limit=250` (also tried `limit=300`, which
Shopify caps back down) returns all **242** products; `page=2` returns `0`. So the whole
catalogue fits in **one page, one request**. No `Link`/pagination header was present in
the response (Shopify JSON API doesn't send one) — the stop condition is purely
"page returned fewer than `limit`".

## Request budget
- **Listings to fetch per run:** 1 — the site-wide `/products.json?limit=250` feed.
- **Max page size used:** `limit=250` (Shopify's hard cap; confirmed a `limit=300` request
  still returns the same 242 products, i.e. 250 is the real ceiling).
- **Estimated requests per run:** **1** (242 products < 250 page size, so pagination never
  needs a second page under current catalogue size). Add a generous `MAX_PAGES` guard (e.g.
  3, mirroring `sites/vcollect.py`) purely as headroom if the catalogue grows past 250 —
  it will not fire today.
- **Redundant listings dropped:** The `/collections/nouveautes/products.json` feed (216
  products, "Nouveautés" collection) and `/collections/tous-nos-produits/products.json`
  (242 products retrievable via JSON, though `collections.json` reports a stale
  `products_count: 336` that includes items the storefront JSON no longer exposes) were
  both considered and dropped: every product either feed returns is already present in the
  site-wide `/products.json` (242 products, confirmed superset — `nouveautes` is exactly
  the "new" subset, `tous-nos-produits` is the same full set). Fetching them in addition
  would only duplicate work. No per-set collections (e.g. `boosters-duopack-tripack`,
  `coffrets-2`, `displays-2`) are needed either, for the same reason.
- **Dedup note:** Not applicable — no URLs are discovered dynamically from a nav/category
  page here; the single JSON feed enumerates every product directly by id/handle.

## Product container
Not HTML — the JSON response is `{"products": [...]}`. Each element of `products` is one
item. **242 products** in the single fixture page.

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `str(product["id"])` | `"10565959647498"` | Shopify's numeric product id — stable & unique. |
| name          | `product["title"]` | `"Pokémon ME05 display Nuit Noire ME5 Fr"` | |
| url           | `f"{base_url}/products/{product['handle']}"` | `"https://www.pokemonshop.fr/products/pokemon-me05-display-nuit-noire-me5-fr"` | `self.absolute("/products/" + handle)` also works. |
| price         | `product["variants"][0]["price"]` | `"219.90"` | **Raw string has no currency symbol or comma** — format as `f"{price} €"` (e.g. `"219.90 €"`) to match this project's convention (see `sites/vcollect.py`'s `_cheapest_price`). Always present as a numeric string when the product exists — there is no "coming soon, no price" placeholder on this site; even not-yet-orderable items already show a price. |
| release       | none available | `None` | No release-date field/text anywhere (checked `body_html` of an in-stock ME05 item and several others — no "Sortie le…"/date wording found). Leave `release=None`. |
| availability  | derived (see below) | `IN_STOCK` / `OUT_OF_STOCK` / `PREORDER` / `COMING_SOON` | |
| image_url     | `product["images"][0]["src"]` | `"https://cdn.shopify.com/s/files/1/0655/9344/2570/files/displayme05nuitnoire_1.png?v=1783947340"` | Guard: `images` list can in principle be empty (not observed on live data, but check before indexing). |
| category      | `product["product_type"]` | `"Display"` | Bare type, no game prefix — but `vendor` also carries `"The Pokemon Company"` / a Yu-Gi-Oh publisher name if you want a richer category string. Titles already say "Pokémon"/"Yu-Gi-Oh" so central keyword filtering works fine without injecting the game name (unlike `vcollect`, where titles never say "Pokémon"). |

Only single-variant products were observed (`len(product["variants"]) == 1` for all 242
items in the fixture) — no Shrink/No-shrink split like `vcollect`. The implementation
nonetheless reads orderability and price across **all** variants
(`any(v["available"] ...)` + cheapest orderable price, as `vcollect` does): if the shop
ever splits an item, `variants[0]` alone would report a sold-out first variant as
`OUT_OF_STOCK` while a second one is buyable, and `config.NOTIFY_ONLY_ORDERABLE` would
then silently drop every alert for it — the expensive direction of error for a buy alert.

Pagination, the response guards (`JSONDecodeError`, non-object body, page cap) and the
site-agnostic field extraction come from the shared `scraper/shopify.py`
(`iter_collection_products` / `parse_common_fields`) rather than being hand-rolled — that
also enforces the `"0.00"` placeholder-price rule (a placeholder must read as *no price*,
or `diff` fires a bogus `PRICE_APPEARED` at 0 € and a spurious drop when the real price
lands). The code sketch further down predates that helper; prefer the helper.

## Availability mapping
This site has **no distinct wording** for "announced, not yet orderable" vs "sold out" —
Shopify's `variants[0]["available"]` boolean is the only structural signal, confirmed by
loading the live product page for an `available:false` item: the add-to-cart button
carries the `disabled` attribute (Shopify theme boilerplate strings "Ajouter au panier" /
"Épuisé" are present in *every* product page's JS regardless of state, so they are **not**
a usable per-product signal — only the JSON `available` flag / the rendered `disabled`
attribute are).

However, **11 of 242 products carry an explicit "Préco"/"Précommande" marker in their
title** (e.g. `"Yu-Gi-Oh! Display x 24 Boosters Les Origines Du Chaos FR Préco"`,
`"Pokémon Coffret ME2.5 Collection Premium Poster Héros Transcendants x2 Fr Préco"`), which
gives a genuine second axis to split the two pre-order states apart, instead of collapsing
everything into one bucket the way a same-signal site would have to:

- Title matches `pr[ée]co(?:mmande)?` (case-insensitive) **and** `available: false`
  -> `Availability.COMING_SOON` (announced pre-order, not yet orderable — all 11 observed
  "Préco"-tagged items are currently in this state).
- Title matches the pre-order regex **and** `available: true`
  -> `Availability.PREORDER` (pre-order open — not exercised by any live row in the
  fixture today, but the well-formed, forward-looking case; write it anyway).
- Title does **not** match the pre-order regex **and** `available: true`
  -> `Availability.IN_STOCK` (52 of 242 in the fixture).
- Title does **not** match the pre-order regex **and** `available: false`
  -> `Availability.OUT_OF_STOCK` (179 of 242 in the fixture — includes several older,
  already-released sets like "Chaos Ascendant"/"Evolutions Prismatiques" items simply out
  of stock, which is why these must **not** be collapsed into `COMING_SOON`: doing so would
  wrongly fire `PREORDER_OPEN` instead of `BACK_IN_STOCK` when they restock).

**Orderability signal (state which field decides it):** `product["variants"][0]["available"]`
(Shopify boolean) — combined with a title regex `pr[ée]co(?:mmande)?` to split the
not-available bucket into COMING_SOON (pre-order pending) vs OUT_OF_STOCK (released item,
currently out of stock), and the available bucket into PREORDER (open, title says
Préco/Précommande) vs IN_STOCK (open, ordinary release).

> ⚠️ Do **not** collapse all `available:false` rows into `COMING_SOON` the way a site with
> zero distinguishing signal has to (see `sites/vcollect.py`'s documented limitation) —
> this site's title marker gives you a real way to tell "not yet released" apart from
> "already released, currently out of stock", and collapsing them would produce wrong
> `PREORDER_OPEN` events on ordinary restocks.

## Implementation notes / gotchas
- **No One Piece products on this site.** It is a Pokémon-and-Yu-Gi-Oh specialist. Do not
  set `game_hint = Game.POKEMON` — the catalogue is genuinely mixed (Yu-Gi-Oh titles will
  simply fail the central Pokémon/One Piece keyword match and be dropped, which is the
  correct outcome without any scraper-side filtering).
- **Price has no currency string.** `variants[0]["price"]` is a bare decimal string
  (`"219.90"`), not `"219,90 €"` like the HTML-scraped sites. Format it consistently
  (`f"{price} €"`) so downstream deal/price-drop comparisons see the expected shape — check
  `scraper/deals.py`'s price parser handles a plain `"219.90 €"` string fine (it should,
  since this is just the vcollect-style format already used elsewhere).
- **No release-date field at all.** Unlike `vcollect` (which has a characteristics-table
  release row in `body_html`), no product body here carries a parseable release date.
  Leave `Product.release = None` for every item; the PREORDER/COMING_SOON split relies
  entirely on the title regex + `available`, not on a date.
- **The "Préco" title marker is stale/inconsistent for older Yu-Gi-Oh listings** — five
  very old Yu-Gi-Oh sets (`"Serviteurs du Pharaon"`, `"Métal Raiders"`, etc., years past
  their release) still carry `"Précommande"` in their title despite being long-released;
  they are all `available: false`. Under the mapping above they land as `COMING_SOON`
  rather than `OUT_OF_STOCK` — a mislabel inherited from the store's own stale title, not a
  scraper bug. This only affects Yu-Gi-Oh items (dropped by central game filtering anyway),
  so it has no practical effect on Pokémon alerting, but is worth a one-line comment in the
  scraper so a future reader doesn't mistake it for a parsing bug.
- **`collections.json`'s `products_count` overstates what `/products.json` exposes**
  (`tous-nos-produits` reports 336 vs the 242 actually returned by the JSON feed,
  `nouveautes` reports 285 vs 216 actual) — likely includes draft/unpublished/hidden
  variants not present in the public storefront JSON. Don't be alarmed if your product
  count doesn't match the collection-count numbers; trust what `/products.json` actually
  returns.
- No pagination headers (`Link`) are sent by Shopify's JSON API — pagination is purely
  "did this page come back full", as documented above.
- Standard Shopify anti-bot posture: served through Cloudflare (`cf-ray` header present)
  but no challenge/CAPTCHA encountered with a plain `requests` GET + browser UA during
  recon; no special headers needed beyond the shared session's default UA.

## Suggested skeleton
```python
"""PokemonShop scraper — Shopify products.json JSON API, no HTML scraping.

The whole catalogue (242 products) fits in a single limit=250 page of the
site-wide /products.json feed: 1 request/run. No One Piece products exist on
this site (Pokémon + Yu-Gi-Oh only) — Yu-Gi-Oh items are yielded like anything
else and dropped by the central game/keyword filter, per the no-in-scraper-
filtering contract.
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

PAGE_SIZE = 250
MAX_PAGES = 3  # headroom; today's 242-product catalogue needs just 1

# "Préco"/"Précommande" in the title is this site's only signal that a listing
# is a pre-order rather than an ordinary release — see specs/pokemonshop.md.
PRECO_RE = re.compile(r"pr[ée]co(?:mmande)?", re.IGNORECASE)


@register
class PokemonShop(BaseScraper):
    name = "pokemonshop"
    base_url = "https://www.pokemonshop.fr"

    def fetch(self) -> Iterable[Product]:
        for page in range(1, MAX_PAGES + 1):
            url = f"{self.base_url}/products.json?limit={PAGE_SIZE}&page={page}"
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                logger.warning("[%s] non-JSON response for %s; stopping", self.name, url)
                return
            products = data.get("products", [])
            for p in products:
                product = self._parse_product(p)
                if product is not None:
                    yield product
            if len(products) < PAGE_SIZE:
                return
        logger.warning("[%s] hit the %d-page cap; results may be truncated", self.name, MAX_PAGES)

    def _parse_product(self, p: dict) -> Product | None:
        product_id = str(p.get("id") or "")
        handle = p.get("handle")
        name = (p.get("title") or "").strip()
        variants = p.get("variants") or []
        if not product_id or not handle or not name or not variants:
            return None

        variant = variants[0]
        available = bool(variant.get("available"))
        price = variant.get("price")
        price_str = f"{price} €" if price is not None else None

        images = p.get("images") or []
        image_url = images[0].get("src") if images else None

        return Product(
            id=product_id,
            name=name,
            url=f"{self.base_url}/products/{handle}",
            price=price_str,
            release=None,
            availability=self._availability(name, available),
            image_url=image_url,
            category=(p.get("product_type") or "").strip(),
        )

    @staticmethod
    def _availability(name: str, available: bool) -> Availability:
        is_preorder_listing = bool(PRECO_RE.search(name))
        if is_preorder_listing:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "pokemonshop" to SITES in config.py
- [ ] Write sites/pokemonshop.py per field mapping above
- [ ] Add tests/test_pokemonshop.py asserting parse of fixtures/pokemonshop.json
- [ ] Verify: `.venv/bin/python run.py --site pokemonshop --dry-run`
- [ ] Confirm pre-order states are split: title matches the Préco/Précommande regex +
      `available:false` -> COMING_SOON, same regex + `available:true` -> PREORDER (so the
      COMING_SOON -> PREORDER flip fires PREORDER_OPEN); non-matching titles use
      IN_STOCK/OUT_OF_STOCK instead so ordinary restocks fire BACK_IN_STOCK, not
      PREORDER_OPEN
- [ ] Confirm the per-run request count matches the Request budget: 1 request/run
      (`limit=250` site-wide `/products.json`, no per-collection duplicate fetches)
