# Site spec: givet

> **2026-10-03 — superseded in part (Odoo 18 theme).** The shop's redesign
> invalidated this spec's selectors and its pagination plan; the scraper
> returned 0 products, silently, from at least 2026-08-21. Current markup:
> tiles are `div.oe_product`; title + href `h2.o_wsale_products_item_title a`;
> ribbon `span.o_ribbons`; the orderability signal is the
> `button[aria-label="Ajouter au panier"]` inside `div.o_wsale_product_btn`
> (the wishlist heart is on every tile); the `gj-in_stock-flag` badge is gone.
> **`?ppg=` is now ignored** — 20 tiles a page, paginated by `/page/N`, next
> page read off the `ul.pagination` hrefs (the last page renders "Suivant"
> without an href). 2026-10-03: Pokémon 3 pages / 55, One Piece 2 pages / 22,
> so **5 requests/run** (was 2). Product URLs are now
> `/shop/<category-slug>/<slug>-<id>`; the trailing id is still the
> `product.template` id, so ids are unchanged. An empty first page now raises.
> Everything below is the original recon and describes the old theme.

- **Base URL:** `https://www.givet-jouer.com`
- **Listing URL(s):**
  - `https://www.givet-jouer.com/shop/category/jeux-de-cartes-a-collectionner-pokemon-20?ppg=100` — Pokémon parent category (aggregates **all** Pokémon sub-categories: EV, ME, "divers", etc. — confirmed by product-name diversity in the fixture). 34 products, 1 request.
  - `https://www.givet-jouer.com/shop/category/jeux-de-cartes-a-collectionner-one-piece-313?ppg=100` — One Piece parent category (aggregates all OP set sub-categories). 14 products, 1 request.
- **Rendering:** server-rendered HTML (Odoo 17/18 website_sale eCommerce module — visible via `data-main-object="product.template(...)"`, `/web/image/product.template/...` asset paths, and standard Odoo shop markup). No JS execution needed; every field used below is present in the raw HTML.
- **robots.txt / rate limits:** `https://www.givet-jouer.com/robots.txt` is `User-agent: *` with no `Disallow` lines at all (only a `Sitemap:` pointer and an empty "custom" comment block). No crawl-delay. `/shop/category/...` is unrestricted. The project's shared `HttpClient` default throttle is sufficient and polite.
- **Games covered & how distinguished:** each listing URL is already single-game (the Odoo category path selects it), so set `game_hint = Game.POKEMON` / `Game.ONE_PIECE` per listing — no keyword ambiguity, no cross-game listing is used.

## Pagination

Odoo's shop category pages default to 20 products/page with a `.../page/N` path suffix and a `pagination` widget (confirmed: the Pokémon category has `page/2` by default with 20 + 14 = 34 products). However, Odoo honors a `?ppg=<n>` query param (products-per-page override) — **use it to avoid pagination entirely**:

- `?ppg=100` (or higher — tested up to `ppg=500` with no error and no cap enforced below that) returns **all** products in the category on a single page, and the `products_pager` / `pagination` block disappears entirely from the HTML when everything fits on one page.
- **Stop condition:** none needed — with `ppg=100` there is only ever 1 page for both categories at current catalogue sizes (34 and 14 products respectively, both ≪ 100).
- If a category ever exceeds 100 products, the implementer should raise `ppg` further (tested working up to 500) rather than adding pagination logic, since a single generous `ppg` value is simpler and still 1 request. Only add real `.../page/N` pagination if the catalogue grows past the practical `ppg` ceiling (not observed — no signs of a hard cap under 500).

## Request budget

- **Listings to fetch per run:** 2 — the Pokémon parent category and the One Piece parent category, each with `?ppg=100`. This is the minimal covering set: each parent category page already aggregates every sub-category (set/expansion) for that game in one response, so no per-set sub-category requests are needed.
- **Max page size used:** `ppg=100` (tested working up to `ppg=500` with no visible cap or error; `100` comfortably covers both categories' current sizes of 34 and 14 with headroom for catalogue growth).
- **Estimated requests per run:** **2** = 1 (Pokémon category, `ppg=100`, 1 page) + 1 (One Piece category, `ppg=100`, 1 page). No discovery request needed — both category URLs are static, hand-picked from the one-time recon of `/shop` and hardcoded in the scraper.
- **Redundant listings dropped:**
  - Per-set sub-categories (e.g. `jeux-de-cartes-a-collectionner-pokemon-ev-ev10-rivalites-destinees-200`, `...-one-piece-op16-...-362`) — verified these are **strict subsets** of their parent category page's product list (the parent page already contains every sub-category's products; see the diverse EV/ME/OP10–16 names extracted from the single parent-category fetch). Fetching them individually would be pure duplication for zero extra coverage.
  - The site-wide `Précommandes` tag filter (`/shop?tags=4&ppg=200`) — this spans **all games** (Star Wars, Lorcana, MTG, ERA, Rise TCG, Yu-Gi-Oh, Riftbound — 59 items, **zero** Pokémon/One Piece items at recon time). It is not part of the per-run request plan; it was fetched **once, for recon only**, to prove the availability-signal mechanism (ribbon + cart button) since no live Pokémon/One Piece item currently carries it. Do not add it as a 3rd per-run request — it would pull in irrelevant games and the mechanism it demonstrates already applies uniformly within the two per-game category pages themselves.
  - `/shop` (the full, all-categories catalogue) — never used; it's a strict superset of every other TCG on the site and would need keyword-based re-filtering client-side, defeating the point of category-scoped listings.
- **Dedup note:** not applicable — both listing URLs are hardcoded, not discovered from a nav page, so no href-dedup step is needed.

## Product container

Selector: `td.oe_product` (34 products in `fixtures/givet.html`, 14 in `fixtures/givet_one_piece.html`)

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | regex `-(\d+)(?:\?\|$)` on the `href` of `a[itemprop=name]` | `"7604"` | Odoo `product.template` id, also visible in the image path (`/web/image/product.template/7604/...`) — stable and unique within the site. |
| `name`        | `td.oe_product a[itemprop=name]` `.get_text(strip=True)` | `"Pokémon : Coffret Premium Mega-Amphinobi-Ex (8 boosters)"` | |
| `url`         | `td.oe_product a[itemprop=name]` attr `href` | `"/shop/pokprejui26-pokemon-coffret-premium-mega-amphinobi-ex-8-boosters-7604?category=20"` | Use `self.absolute()`; the `?category=N` query string is harmless to keep (Odoo ignores/re-derives it). |
| `price`       | `span.oe_currency_value` `.get_text(strip=True)` | `"53,99"` | No "no price yet" example was observed in either fixture (every product had a numeric price) — treat a missing `span.oe_currency_value` as no-price (`None`) defensively; see Availability mapping. |
| `release`     | *(not available in listing HTML)* | `None` | No release-date text appears on the category-listing tiles (title, price, stock flag, ribbon only). Leave `release=None`; do not add a per-product detail-page fetch just to get it (would blow the request budget for marginal value). |
| `availability`| derived from `span.o_ribbon` text + presence of `a[aria-label=Panier]` | `IN_STOCK` / `PREORDER` / `COMING_SOON` / `OUT_OF_STOCK` | See Availability mapping below — this is the whole point of the site. |
| `image_url`   | `img` inside `a.oe_product_image_link`, attr `src` | `"/web/image/product.template/7604/image_512/%5BPOKPREJUI26%5D...?unique=7839b50"` | Use `self.absolute()`. |
| `category`    | not per-product in the tile; use `game_hint`/the listing's own game | `"Pokémon"` / `"One Piece"` | Each listing URL is already single-game; set the `Product.category` to a fixed string per listing (e.g. `"Pokémon"` for the Pokémon fetch) or leave default and rely on `game_hint`. |

## Availability mapping

The site shows **two independent signals** per product tile, both derived without any extra request:

1. **`span.o_ribbon`** — a badge shown over the product image. Observed values: `"Précommande"` (pre-order tag), `"Nouveauté"` (new arrival), `"Cadeau offert"` (free gift bundle), or empty (no badge).
2. **`a[aria-label="Panier"]`** — the cart/"add to cart" icon button in the tile's action row. **This is only rendered when the product is actually orderable right now.** When absent, only the wishlist heart button (`button.o_add_wishlist`) remains — confirmed on 3 items in `fixtures/givet_preorder_tag.html` (ribbon `"Précommande"`, no cart button, real price shown) vs. 51 items with ribbon `"Précommande"` **and** a cart button (orderable pre-order).

Mapping (checked in this order):

- No price found at all (`span.oe_currency_value` missing) → `Availability.COMING_SOON` (defensive fallback per project convention; not observed live on this site but keeps parity with other sites' "no price yet" handling)
- `span.o_ribbon` text == `"Précommande"` **and** `a[aria-label="Panier"]` present → `Availability.PREORDER` (pre-order **open** — orderable now, has a real price)
- `span.o_ribbon` text == `"Précommande"` **and** `a[aria-label="Panier"]` absent → `Availability.COMING_SOON` (pre-order **announced but not yet orderable** — has a real price but no way to add it to cart from the listing)
- ribbon is anything else (or empty) **and** cart button present → `Availability.IN_STOCK`
- ribbon is anything else (or empty) **and** cart button absent → `Availability.OUT_OF_STOCK`

**Orderability signal (state which field decides it):** presence/absence of `a[aria-label="Panier"]` (the shopping-cart icon button) inside the product tile's `div.o_wsale_product_btn`. This is independent of the separate `div.gj-in_stock-flag` "Disponible"/"Hors stock" badge, which was observed to be **unreliable as an orderability signal** — see gotcha below.

Evidence (from `fixtures/givet_preorder_tag.html`, the site-wide `?tags=4` pre-order filter — the only place a live "ribbon=Précommande" example exists at recon time, since no current Pokémon/One Piece item carries the tag):

```
Star Wars Unlimited : Cendres de l'Empire - Boîte Avant-Première FR | Précommande | cart=False | price=29,99  -> COMING_SOON
Yu-Gi-Oh! - Legendary Arc-V Decks FR                                | Précommande | cart=False | price=29,90  -> COMING_SOON
Riftbound : Origines - Premiers Pas FR                              | Précommande | cart=False | price=39,99  -> COMING_SOON
ERA : Saison 1 - Booster FR                                         | Précommande | cart=True  | price=...    -> PREORDER
Star Wars Unlimited - Game Mat : Cad Bane                           | Précommande | cart=True  | price=25,00  -> PREORDER
```

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A pre-order that's merely announced (no cart button, even though it has a price and a `"Précommande"` ribbon) is `COMING_SOON`, **not** `PREORDER`. The engine fires `PREORDER_OPEN` only on the `COMING_SOON → PREORDER` transition (`scraper/diff.py`); classifying every ribbon-"Précommande" item as `PREORDER` up front would mean the value never changes when the pre-order actually opens, so the alert never fires and the user is never told it became orderable.

## Implementation notes / gotchas

1. **No live Pokémon/One Piece "Précommande" example at recon time.** Both target-game category fixtures (`fixtures/givet.html`, `fixtures/givet_one_piece.html`) currently split only between `IN_STOCK` (cart button present, no/other ribbon) and `OUT_OF_STOCK` (no cart button, no ribbon — e.g. the older One Piece OP10/OP13/OP14/PRB02 sets and several sold-out Pokémon ETBs/displays). The `COMING_SOON`/`PREORDER` split is proven correct using the site-wide `?tags=4` sample (`fixtures/givet_preorder_tag.html`, other TCGs), which uses the identical Odoo theme/template — the mechanism is universal, it's just not currently exercised by a Pokémon/OP product. Write the mapping logic exactly as specified above (don't special-case it away just because the local fixtures don't show it) — it will apply the moment a Pokémon/OP pre-order with a `"Précommande"` ribbon appears.
2. **The `div.gj-in_stock-flag` badge ("Disponible"/"Hors stock") is a custom, cosmetic real-inventory display and is NOT a reliable orderability signal on its own.** Counter-example found live: "Rise TCG - Adorable : Boosters FR" shows `gj-in_stock-no` ("Hors stock") **but still has an active cart button** (Odoo's "continue selling when out of stock" is evidently enabled for it) — so relying on the stock-flag class alone would have misclassified an orderable item as unavailable. Always gate on the cart button, not this badge.
3. **The internal `Précommandes` tag (`tags=4` filter, used for the left-hand shop-filter checkboxes) and the visual `o_ribbon` badge are two independent Odoo fields.** A product can be tagged "Précommandes" in the backend filter taxonomy without showing the `"Précommande"` ribbon on its tile (e.g. "Rise TCG - Adorable" is tag-filterable under Précommandes but shows no ribbon and is classified `IN_STOCK` by the ribbon+cart rule above). This is intentional/acceptable: the ribbon+cart-button combination reflects exactly what a human buyer sees on the storefront (can I see a "this is a pre-order" badge, and can I click add-to-cart), which is what should drive the alert wording; the internal tag isn't visible per-tile in the listing HTML anyway (only as page-level checkbox state), so it can't be used as a per-product signal without an extra request.
4. **`id` extraction:** the trailing numeric segment in the product URL slug is the Odoo `product.template` id (confirmed matching the `/web/image/product.template/<id>/...` path for the same product) — use it, not the `product_id` hidden-input value in the "add to cart" form (that's the *variant* `product.product` id, e.g. `7600` vs. template `7604`, and can differ from the URL id).
5. **Encoding:** pages are UTF-8 (`<meta charset="utf-8">`, confirmed via response `Content-Type: text/html; charset=utf-8`). No ISO-8859-1 concerns like UltraJeux; `self.get` and fixture reads both work fine as UTF-8 text (`read_text()` is fine here, unlike UltraJeux's `read_bytes()` requirement).
6. **No anti-bot / Cloudflare challenge observed.** Plain `curl` with a Firefox UA fetched all pages cleanly, no CAPTCHA, no JS challenge, no rate-limit headers.
7. **The category pages are the *parent* category slugs** (`...-pokemon-20`, `...-one-piece-313`), not any of the many sub-category slugs enumerated on `/shop` (e.g. `...-pokemon-ev-241`, `...-one-piece-op16-...-362`) — using a sub-category slug would silently under-cover the game. Double-check the implementer copies the exact parent slugs from this spec.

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
class Givet(BaseScraper):
    name = "givet"
    base_url = "https://www.givet-jouer.com"

    # Each parent category page already aggregates every sub-category (set/
    # expansion) for that game — no per-set requests needed. ppg=100 puts the
    # whole category on one page (tested working up to ppg=500, no cap hit).
    _listings = [
        (
            "https://www.givet-jouer.com/shop/category/"
            "jeux-de-cartes-a-collectionner-pokemon-20?ppg=100",
            Game.POKEMON,
        ),
        (
            "https://www.givet-jouer.com/shop/category/"
            "jeux-de-cartes-a-collectionner-one-piece-313?ppg=100",
            Game.ONE_PIECE,
        ),
    ]

    def fetch(self) -> Iterable[Product]:
        for url, game in self._listings:
            html = self.get(url)
            soup = self.soup(html)
            for block in soup.select("td.oe_product"):
                product = self._parse_block(block, game)
                if product is not None:
                    yield product

    def _parse_block(self, block, game: Game) -> Product | None:
        title_tag = block.select_one("a[itemprop=name]")
        if not title_tag:
            return None
        href = title_tag.get("href", "")
        m = PRODUCT_ID_RE.search(href)
        if not m:
            return None
        product_id = m.group(1)
        name = title_tag.get_text(strip=True)

        price_tag = block.select_one("span.oe_currency_value")
        price = f"{price_tag.get_text(strip=True)} €" if price_tag else None

        ribbon_tag = block.select_one("span.o_ribbon")
        ribbon = ribbon_tag.get_text(strip=True) if ribbon_tag else ""
        cart_present = block.select_one('a[aria-label="Panier"]') is not None

        img_tag = block.select_one("img")
        image_url = (
            self.absolute(img_tag["src"])
            if img_tag and img_tag.get("src")
            else None
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            game=game,
            category="Pokémon" if game == Game.POKEMON else "One Piece",
            price=price,
            availability=self._availability(price, ribbon, cart_present),
            image_url=image_url,
        )

    @staticmethod
    def _availability(
        price: str | None, ribbon: str, cart_present: bool
    ) -> Availability:
        if not price:
            return Availability.COMING_SOON
        is_preorder = ribbon.strip().lower() == "précommande"
        if is_preorder:
            return Availability.PREORDER if cart_present else Availability.COMING_SOON
        return Availability.IN_STOCK if cart_present else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"givet"` to `SITES` in `config.py`
- [ ] Write `sites/givet.py` per the field mapping above
- [ ] Add `tests/test_givet.py` asserting parse of `fixtures/givet.html` (34 products) and `fixtures/givet_one_piece.html` (14 products); optionally also assert the availability logic against `fixtures/givet_preorder_tag.html` (the `Précommande`-ribbon PREORDER/COMING_SOON split proof — filter for `ribbon == "Précommande"` rows and confirm they split into `cart_present=True` → PREORDER, `cart_present=False` → COMING_SOON)
- [ ] Verify: `.venv/bin/python run.py --site givet --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable (ribbon `"Précommande"`, no cart button) -> COMING_SOON, open/orderable (ribbon `"Précommande"`, cart button present) -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count matches the Request budget: **2 requests** (1 Pokémon category + 1 One Piece category, both `ppg=100`, single page each) — no per-sub-category fetches, no `?tags=4` fetch in the runtime scraper (recon-only)
