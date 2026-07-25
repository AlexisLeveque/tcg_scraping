# Site spec: sortileges

- **Base URL:** https://www.sortileges.fr
- **Listing URL(s):**
  - Pokémon: `https://www.sortileges.fr/shop/category/cartes-pokemon-417?ppg=500`
  - One Piece: `https://www.sortileges.fr/shop/category/cartes-one-piece-421?ppg=500`
- **Rendering:** server-rendered HTML (Odoo 17/18 eCommerce, `server: Odoo.sh`). No JS
  required — verified product names/prices are present in the raw `curl` output.
- **robots.txt / rate limits:** `https://www.sortileges.fr/robots.txt` only disallows
  nothing relevant (`Allow: /social_instagram/`, points to `sitemap.xml`); `/shop/*` is
  unrestricted. No explicit crawl-delay. Be polite anyway — this spec's whole point is a
  2-request-per-run plan.
- **Games covered & how distinguished:** the site has one dedicated Odoo *category* per
  game under "Cartes" (TCG hub, category id 414): Pokémon = category **417**
  (slug `cartes-pokemon-417`), One Piece = category **421** (slug
  `cartes-one-piece-421`). Each listing URL is already filtered to one game, so set
  `game_hint` per request (see skeleton) — no per-product game detection needed from
  the scraper itself.

## Pagination

Odoo's default grid page size on this store is 18 (`data-ppg="18"` in the grid
`<section>`), with pager links of the form
`/shop/category/<slug>/page/<n>` when a category exceeds one page (confirmed against
the 118-product "Cartes" hub, which paginates into 5 pages of 18 at the default size).

**However, the page size is overridable via the `ppg` query param** (confirmed: `?ppg=100`
returned 100 products, `?ppg=1000` returned all 118 "Cartes" products on a single page
with an empty pager — i.e. no server-side cap was hit up to 1000). Using `?ppg=500` (well
above the current Pokémon/One Piece catalogue size, with generous headroom for growth) on
each per-game category collapses pagination to **one request per game, no loop needed in
the common case**.

For robustness (in case `ppg` is ever capped or the catalogue grows past 500), the
scraper should still implement the standard "follow the pager" fallback: after fetching a
page, check for `ul.pagination li.page-item a[title="Suivant"]` (or any
`/page/<n>` link not yet visited) and continue if present, mirroring `ultrajeux.py`'s
"stop when there is no next-page link" pattern. In practice this loop will never execute
today (0 One Piece products, 6 Pokémon products, both far under `ppg=500`).

## Request budget

- **Listings to fetch per run:** 2 — the Pokémon category (417) and the One Piece
  category (421), each already game-filtered by the site itself.
- **Max page size used:** `?ppg=500` (verified working with no server-side cap found up
  to 1000; 500 gives large headroom over the current catalogue sizes of 6 and 0).
- **Estimated requests per run:** **2** (1 per game × 1 page each, since `ppg=500` fits
  the whole current catalogue on a single page for both categories). No discovery
  request is needed — the category IDs/slugs are static and given directly above.
- **Redundant listings dropped:** considered scraping the "Cartes" hub (category 414,
  118 products across all TCGs) instead of/alongside the two per-game categories, but
  it would require client-side filtering by name/category to separate Pokémon and One
  Piece from Magic/Yu-Gi-Oh/Lorcana/etc., and is strictly redundant with the two
  dedicated per-game category pages (products appear in both the hub and their game
  category). Fetching the two per-game listings directly is the minimal covering set
  and skips that extra parsing. Also considered a `/shop?search=pokemon` /
  `?search=one+piece` full-site search as an alternative single-endpoint approach, but
  it is not game-scoped (would need the same name-based filtering as the hub) and
  offers no request-count advantage over the two direct category URLs.
- **Dedup note:** not applicable here — no URLs are dynamically discovered from a nav
  page; both category URLs are hardcoded constants (their ids/slugs are stable Odoo
  category identifiers). If pagination ever kicks in (catalogue growth beyond `ppg=500`),
  `/page/N` links are unique per page and need no dedup either.

## Product container

Selector: `div.oe_product` (within `section#o_wsale_products_grid`) — **6 products** in
the Pokémon fixture (`fixtures/sortileges.html`, category 417). The One Piece category
(421) currently has **0 products** (`"Aucun produit défini dans cette catégorie."`) — the
scraper must handle an empty grid gracefully (yield nothing, not an error).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | regex on the product link `href`, last `-<digits>` before `?` | `"79405"` | `href="/shop/boostchaosascendant-pokemon-booster-me04-chaos-ascendant-79405?category=417"`; regex `r"-(\d+)(?:\?\|$)"` on the path. This is Odoo's `product_template_id`, also present in a hidden `<input name="product_template_id">` in the same block if a more explicit source is preferred. |
| name          | `h6.o_wsale_products_item_title a` `.get_text(strip=True)` | `"Pokémon - Booster ME04 Chaos Ascendant"` | |
| url           | same `a`, attr `href` | `/shop/boostchaosascendant-pokemon-booster-me04-chaos-ascendant-79405?category=417` | use `self.absolute(href)` |
| price         | `div.product_price span.h6` `.get_text(" ", strip=True)` | `"6,60 €"` | includes the currency sign (nested `span.oe_currency_value` + trailing `€` text). No "no price yet" wording observed anywhere in the current catalogue (see gotchas) — treat an absent `div.product_price` as no price. |
| release       | *(no dedicated field on the listing)* | `None` | Odoo listing cards carry no release-date text; leave `release=None`. (Product detail pages were also checked — no server-rendered availability/date text either, see gotchas.) |
| availability  | derived (see mapping below) | see below | **Cannot be reliably split into COMING_SOON vs PREORDER from this site today** — see the Availability mapping section for why, and the required caveat. |
| image_url     | `img` inside the block, attr `src` | `/web/image/product.template/79405/image_512/...` | use `self.absolute(src)` |
| category      | not present per-card; derive from which listing URL was fetched | `"Pokémon"` / `"One Piece"` | set from the source listing (or just rely on `game_hint`, see skeleton) |

## Availability mapping

This is the one real gap in this site's recon, and it must be called out clearly.

- The static (server-rendered, no-JS) HTML for both the listing grid and individual
  product pages carries **no availability signal at all** in the current catalogue:
  - The listing's out-of-stock ribbon markup exists (`span.o_ribbon`) but is `d-none`
    (hidden) on **every single one of the 118 products** checked across the whole
    "Cartes" hub, with no product showing ribbon text — either the theme's OOS ribbon
    isn't enabled on this store, or (more likely) this store simply **unpublishes**
    items once they're not sellable, so anything appearing in a category listing is, by
    construction, intended to be currently orderable.
  - The product detail page's `<div id="product_unavailable" class="d-none">Pas
    disponible à la vente</div>` and `<div class="availability_messages
    o_not_editable"></div>` are both empty/hidden in the static HTML — they are filled
    in by client-side JS/Odoo "owl" components at page-load time, not present in the
    `requests`-fetched HTML.
  - No `itemprop="availability"` / schema.org `InStock`/`OutOfStock`/`PreOrder`
    microdata is emitted anywhere.
  - Across the entire current "Cartes" catalogue (118 products, all TCGs) there is
    **zero** pre-order wording ("précommande", "bientôt", "sortie le", etc.) in any
    product name — this store currently lists **no pre-orders at all** for any card
    game, so there is no live example to validate a COMING_SOON→PREORDER split
    against.

- **Correction (post-review): there *is* one per-product signal — the quick add-to-cart
  link.** The recon above concluded no stock signal exists; that was wrong. The listing's
  `a.a-submit` ("Panier") link is rendered from Odoo's
  `product.template._website_show_quick_add()`, which `website_sale_stock` makes False when
  the item is out of stock and out-of-stock ordering is disabled. It is present on **4 of
  the 6** catalogue products and absent on the other two (78495 "Bundle 6 Boosters", 78445
  "Coffret Dresseur d'Élite ME03") — both priced and published, so the absence is a real
  per-product state, not a rendering quirk. Note the surrounding
  `div.o_wsale_product_btn` wrapper is **not** a substitute: it only holds the hidden ids
  and is present on all 6.

- **Mapping in use** (`sites/sortileges.py`):
  - Ribbon (`span.o_ribbon`) text matching rupture/épuisé/indisponible → `OUT_OF_STOCK`;
    matching précommande/preorder → `PREORDER`. Currently never populated on this store,
    kept so the mapping degrades safely if it ever is.
  - Name containing "précommande" → `PREORDER`.
  - No price (`div.product_price` absent) → `COMING_SOON`.
  - Priced **with** `a.a-submit` → `IN_STOCK`; priced **without** it → `OUT_OF_STOCK`.
  - The `OUT_OF_STOCK` branch is an inference from Odoo's `_website_show_quick_add`
    semantics, not from any wording on the page. If it turns out to mean something else on
    this store, the visible symptom is those products never alerting; `UNKNOWN` is the
    conservative alternative (it still alerts, but stays out of the curated deal channels
    and can never fire `BACK_IN_STOCK`).
  - No case distinguishes an open pre-order from `IN_STOCK` yet — see the ⚠️ note below.
- "Aucun produit défini dans cette catégorie." → no products in that category at all
  (currently true for One Piece, category 421) — not a per-product state, just an empty
  grid; yield nothing.

**Orderability signal (state which field decides it):** the presence of `a.a-submit` in the
product block (see the correction above). The weaker proxy is "is the product
published/listed at all", which
this scraper effectively uses by construction (only listed products are ever seen).

> ⚠️ **Re-check this mapping the day this store actually lists a pre-order.** Because the
> current catalogue has zero pre-order items, this spec **cannot** validate a genuine
> COMING_SOON→PREORDER transition against real HTML — the standard risk (collapsing a
> pending pre-order into `PREORDER` so `PREORDER_OPEN` never fires) could not be tested
> here. When Sortilèges lists its next Pokémon/One Piece pre-order, `curl` that specific
> product page and category card again and look for: a changed ribbon, a disabled/
> different add-to-cart button, or new wording near the price — then update this file's
> mapping and `sites/sortileges.py` accordingly. Until then, treat every priced listing
> here as best-effort `IN_STOCK`/`UNKNOWN`, **not** `PREORDER`.

## Implementation notes / gotchas

- **No pre-order signal today** — see the whole Availability section above; this is the
  single biggest gap for this site and must not be papered over with a guessed
  `PREORDER` value.
- **One Piece category is currently empty** (0 products). The scraper must not error on
  an empty grid — `soup.select("div.oe_product")` simply returns `[]`, `fetch()` yields
  nothing for that listing, which is fine and expected.
- **`ppg` query param controls page size** and is not documented anywhere on the site
  itself — it was found by testing (`?ppg=100`, `?ppg=1000` both worked, uncapped up to
  at least 1000). If a future run ever shows unexpectedly few products on this listing,
  check whether `ppg` started being capped server-side and fall back to the `/page/N`
  pagination loop described above.
- **Product id**: use the trailing numeric id in the URL slug (`product_template_id`),
  *not* Odoo's separate `product_id` (the specific variant id, also present as a hidden
  input) — the URL/template id is what's stable across variant changes and is what
  `?category=` links use.
- **Encoding**: response is UTF-8 (`content-type: text/html; charset=utf-8` in headers);
  no special handling needed (unlike UltraJeux's ISO-8859-1).
- **Session cookie**: the server sets a `session_id` cookie on first request; irrelevant
  for `requests`-based scraping since each `self.get()` call is stateless from the
  scraper's point of view (the shared `HttpClient` session will just carry it along,
  harmlessly).
- Small catalogue overall: only 118 products across *all* TCGs on this store at recon
  time. This site is a low-volume source; the 2-request/run budget reflects that it is
  simply a small shop, not an optimization shortcut around a big catalogue.

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"-(\d+)(?:\?|$)")


@register
class Sortileges(BaseScraper):
    name = "sortileges"
    base_url = "https://www.sortileges.fr"

    _listings = [
        ("https://www.sortileges.fr/shop/category/cartes-pokemon-417?ppg=500", Game.POKEMON),
        ("https://www.sortileges.fr/shop/category/cartes-one-piece-421?ppg=500", Game.ONE_PIECE),
    ]

    def fetch(self) -> Iterable[Product]:
        for list_url, game in self._listings:
            yield from self._scrape_listing(list_url, game)

    def _scrape_listing(self, list_url: str, game: Game) -> Iterable[Product]:
        url = list_url
        while url:
            html = self.get(url)
            soup = self.soup(html)
            blocks = soup.select("div.oe_product")
            for block in blocks:
                product = self._parse_block(block, game)
                if product is not None:
                    yield product
            # Fallback pagination, only exercised if ppg=500 is ever exceeded.
            next_link = soup.select_one('ul.pagination a[title="Suivant"]')
            url = self.absolute(next_link["href"]) if next_link else None

    def _parse_block(self, block, game: Game) -> Product | None:
        a = block.select_one("h6.o_wsale_products_item_title a")
        if not a:
            return None
        href = a.get("href", "")
        m = PRODUCT_ID_RE.search(href.split("?")[0])
        if not m:
            return None
        product_id = m.group(1)

        price_el = block.select_one("div.product_price span.h6")
        price = price_el.get_text(" ", strip=True) if price_el else None

        img = block.select_one("img")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        return Product(
            id=product_id,
            name=a.get_text(strip=True),
            url=self.absolute(href),
            game=game,
            category="Pokémon" if game == Game.POKEMON else "One Piece",
            price=price,
            availability=Availability.IN_STOCK if price else Availability.COMING_SOON,
            image_url=image_url,
        )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "sortileges" to SITES in config.py
- [ ] Write sites/sortileges.py per field mapping above
- [ ] Add tests/test_sortileges.py asserting parse of fixtures/sortileges.html (6
      Pokémon products; also add/regen a `fixtures/sortileges_one_piece.html`-style
      fixture, or a small inline empty-grid HTML snippet, to cover the empty-category
      case for category 421)
- [ ] Verify: `.venv/bin/python run.py --site sortileges --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON,
      open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires
      PREORDER_OPEN) — **flagged as currently unverifiable on this site** (no live
      pre-order item exists to test against); use the best-effort IN_STOCK/COMING_SOON/
      UNKNOWN mapping above and revisit per the ⚠️ note once a real pre-order appears.
- [ ] Confirm the per-run request count matches the Request budget (2 requests: one per
      game category, `ppg=500`, no duplicate/redundant fetches, no dynamically
      discovered URLs to dedupe)
