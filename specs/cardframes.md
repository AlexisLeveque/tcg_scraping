# Site spec: cardframes

- **Base URL:** `https://cardframes.de`
- **Listing URL(s):** `https://cardframes.de/products.json?limit=250&page=N` (N = 1, 2, …) —
  the **whole store catalogue**, not a per-game collection. Chosen deliberately over the
  `pokemon`/`pokemon-tcg`/`one-piece` collections (see Request budget) — it is both the
  fewest requests and the only option with proven full coverage.
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed by `robots.txt`
  referencing `https://17c522-ec.myshopify.com/sitemap.xml` and by a working
  `products.json` response. No JS execution, no HTML scraping needed.
- **robots.txt / rate limits:** Standard Shopify-generated robots.txt (`Sitemap:
  https://cardframes.de/sitemap.xml`), `Crawl-delay: 10` only for `AhrefsBot`/`MJ12bot`
  (not `User-agent: *`). Disallows `/cart`, `/checkout`, `/account`, `/search`, sort/filter
  query traps — none of which this scraper touches. `products.json` is not disallowed.
  Small store (328 products total) — the whole catalogue costs 2 requests.
- **Games covered & how distinguished:** Single mixed-TCG catalogue (Pokémon, One Piece,
  Yu-Gi-Oh, Magic, sports cards, Riftbound, memorabilia, storage/accessories all in one
  store). Game is **not** reliably carried by `product_type` (e.g. One Piece displays are
  typed `"TCG Sealed"` or `""`) — it must come from the product **title**, which
  consistently says "Pokémon" or "One Piece" (confirmed: every title-matched product in
  the fixture says so; `product_type` never disambiguates on its own). This is fine
  because the core engine's `detect_game` reads `f"{name} {category}"` — the name alone
  carries the game every time. No `game_hint` (mixed-game site).

## Pagination

`GET /products.json?limit=250&page=N`, `N` starting at 1. `250` is Shopify's hard cap.
**Stop condition:** the `products` array comes back empty (or, as observed, shorter than
`limit`). Verified empirically: page 1 → 250 products, page 2 → 78 products, page 3 → 0
(confirms page 2 is the last; total catalogue = 328 products).

## Request budget

- **Listings to fetch per run:** 1 — the whole-store `/products.json` feed, paginated.
- **Max page size used:** `limit=250` (Shopify's real cap; page 1 returned exactly 250).
- **Estimated requests per run:** **2** = `ceil(328 / 250)` pages of the one listing. No
  discovery request needed — the URL pattern is static (`/products.json?limit=250&page=N`),
  hardcoded in the scraper.
- **Redundant listings dropped:**
  - `collections/pokemon` (36 items) and `collections/pokemon-tcg` (49 items) — checked:
    `pokemon` is a **strict subset** of `pokemon-tcg` (all 36 ids ⊆ the 49). Both are in
    turn a strict subset of the store-wide Pokémon set: cross-checking the full catalogue
    against a name/tag match for "pok" found **61** Pokémon-relevant products, 12 more than
    `pokemon-tcg` (mostly binders/accessories/tools tagged `Zubehör`, e.g. "Pokémon
    Tauschalbum …", "Karten Zentrierhilfe … für Pokémon"). Using either collection instead
    of the full catalogue would silently under-cover Pokémon. Dropped in favour of the
    store-wide feed, which is a superset at the **same or lower** request cost.
  - `collections/one-piece` (9 items) — checked byte-for-byte identical (by product id) to
    the store-wide One Piece set (name-matched "one piece": also 9). No coverage gap here,
    but using it instead of the full catalogue would still cost the same 1 request while
    missing all Pokémon coverage, so it is not used as a separate listing — the whole-store
    feed already contains it.
  - Net effect: **one listing (2 requests) replaces what would otherwise be 3 separate
    collection fetches (≥3 requests) and is provably more complete.**
- **Dedup note:** not applicable — the one listing URL is a static, hardcoded pattern
  (`/products.json?limit=250&page=N`), not discovered from a nav/category page, so there
  are no dynamically-collected hrefs to dedupe.

## Product container

Not applicable (JSON API). Iterate `data["products"]` — a flat list, 250 + 78 = 328 items
across the two fixture pages (saved combined as `fixtures/cardframes.json`, `{"products":
[...]}`, 328 entries).

## Field mapping

Endpoint: `GET https://cardframes.de/products.json?limit=250&page=N`

Response shape (abridged, one product):
```json
{
  "products": [
    {
      "id": 16458284007769,
      "title": "One Piece Card Game OP-19 We Can! Booster Display Japanisch",
      "handle": "one-piece-card-game-op-19-we-can-booster-display-japanisch",
      "body_html": "<p>🔔 <strong>Vorbestellung. Erscheinungstermin: 19.02.2027.</strong> ...<tr><td><strong>Erscheinungstermin</strong></td><td>19.02.2027</td></tr>...",
      "product_type": "TCG Sealed",
      "tags": ["Bandai", "Booster Display", "Display", "JAP", "Japanisch", "One Piece", "One Piece Card Game", "OP-19", "Sealed", "TCG", "Vorbestellung", "We Can"],
      "variants": [{"id": ..., "available": false, "price": "129.90", ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/1/0876/3103/6761/files/....jpg?v=...", ...}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"16458284007769"` | Numeric Shopify product id — stable, unique, immutable. |
| `name`        | `product["title"].strip()` | `"One Piece Card Game OP-19 We Can! Booster Display Japanisch"` | Always names the game (Pokémon/One Piece) explicitly. |
| `url`         | `f"{self.base_url}/products/{handle}"` | `"https://cardframes.de/products/one-piece-card-game-op-19-we-can-booster-display-japanisch"` | Already absolute; `handle` guard per `scraper/shopify.py`. |
| `price`       | cheapest **orderable** variant price (`scraper.shopify.cheapest_orderable_price`, falls back to lowest listed if none orderable) | `"129.90 €"` | Raw variant price is a bare decimal string (`"129.90"`), no currency — append `" €"`. No zero/placeholder prices observed anywhere in the 328-product fixture, so `price is None` in practice never fires here — still guard it (`parse_common_fields`-style) for safety. |
| `release`     | regex on `body_html`: `` Erscheinungstermin</strong></td>\s*<td>([^<]+)</td> `` | `"19.02.2027"` | Present on 24/328 products (mostly pre-orders / recently-announced items — exactly the set that matters most). Format is `DD.MM.YYYY`, but sometimes prose (`"voraussichtlich 2027"`, `"24.04.2026 (China Release)"`) — treat as a raw string, don't over-parse. Absent elsewhere → `None`. |
| `availability`| derived — see Availability mapping below | `COMING_SOON` | Uses `tags` (`"Vorbestellung"`) + variant `available`. |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0876/3103/6761/files/....jpg?v=1787669579"` | Already absolute Shopify CDN URL. 1 of 328 products has no image — guard for empty list. |
| `category`    | `product.get("product_type", "")` | `"TCG Sealed"` | Does **not** reliably carry the game (blank or generic on many One Piece/Pokémon items) — game detection relies on `name`, which always does. `category` is still useful for the pack-count/type consumer downstream and is passed through raw, unmodified. |

Validated against `fixtures/cardframes.json` (328 products, 2 pages) with a standalone
Python snippet mirroring the parsing logic above — see Availability mapping for the
per-bucket counts and sample ids extracted live from the fixture.

## Availability mapping

Tag-and-variant based, mirroring the pattern documented for other Shopify sites on this
project (e.g. `outpost`):

- `"Vorbestellung"` in `tags` **and** no variant `available == true` → `Availability.COMING_SOON`
  (announced pre-order, **not yet orderable**). Confirmed live examples (all currently
  `available: false`): One Piece **OP-19 We Can! Booster Display** (id `16458284007769`,
  price 129.90, release 19.02.2027), **EB-05 Extra Booster Display** (id `16458284138841`,
  release 30.10.2026), **OP-18 Booster Display** (id `16458283942233`, release 20.11.2026).
- `"Vorbestellung"` in `tags` **and** at least one variant `available == true` →
  `Availability.PREORDER` (pre-order **open**, orderable now). Confirmed live example (not
  Pokémon/One Piece, but the same site-wide tag/tell): Upper Deck **The Last Kingdom Hobby
  Box** (id `16525747454297`, `available: true`, price 139.99, release "15.02.2027,
  Herstellerangabe"). No Pokémon/One Piece item is currently in this state in the fixture —
  the mechanism (tag + `available`) is the same one already proven to flip correctly for
  three other One Piece pre-orders (`COMING_SOON`) and is the exact Shopify idiom this
  project already documents elsewhere.
- no `"Vorbestellung"` tag, `available == true` (any variant) → `Availability.IN_STOCK`.
  269/328 products in the fixture (e.g. Pokémon "2-Pack Blister August 2026 – Zarude Promo
  & Münze", id `16481579696473`, 15.99 €).
- no `"Vorbestellung"` tag, `available == false` (no variant orderable) →
  `Availability.OUT_OF_STOCK`. 44/328 products in the fixture — includes One Piece items
  whose pre-order window has closed and sold out (e.g. **OP-16 The Time of Battle Booster
  Display**, id `16360471527769`) and several sold-out Pokémon tins/displays.

Full-fixture bucket counts (`python3` sweep over all 328 products):
`IN_STOCK 269, OUT_OF_STOCK 44, PREORDER 11, COMING_SOON 4`.

**Orderability signal (decides pending → open):** Shopify's own per-variant `available`
boolean (`any(v["available"] for v in product["variants"])`) — the same field
`scraper/shopify.py`'s `cheapest_orderable_price`/multi-variant guidance already reads.
`"Vorbestellung"` is only the pre-order **classifier** tag; `available` is what decides
whether that pre-order is open yet.

> ⚠️ As documented project-wide: a pre-order tagged `Vorbestellung` with `available: false`
> is `COMING_SOON`, not `PREORDER`, even though it already has a real price (verified: all
> three live One Piece examples above have non-null prices while `available: false`). Only
> the `COMING_SOON → PREORDER` transition (when the site flips `available` to `true`) fires
> `PREORDER_OPEN`.

## Implementation notes / gotchas

- **Shopify — tag `throttle_group = "shopify"` and `impersonate = "chrome"`** on the class,
  per `ADDING_A_SITE.md` / `tests/test_throttle_groups.py`. Use `scraper/shopify.py`'s
  `iter_collection_products(self)` (no handle → whole-store `/products.json`) and
  `parse_common_fields` for the id/title/url/image/category extraction; only the
  availability mapping and the `release` regex are cardframes-specific.
- **Multi-variant products exist** (40/328) — configurable frame/slab accessories with many
  size/colour options, and a couple of Pokémon character-variant collectibles (e.g.
  "Premium-Poster-Kollektion Erhabene Helden" has 2 variants, both currently sold out). Use
  `cheapest_orderable_price(variants)` and `any(v["available"] for v in variants)` —
  **never `variants[0]`** — same rule as every other multi-variant Shopify site here. None
  of the currently `Vorbestellung`-tagged products in the fixture are multi-variant, but
  don't assume that stays true.
- **`category` (`product_type`) does not carry the game** on this store — it's generic
  (`"TCG Sealed"`, `"Sammelkarten"`, `"Zubehör"`, or blank) and is shared across Pokémon,
  One Piece, Yu-Gi-Oh, sports cards, etc. Game detection works only because the **title**
  always says "Pokémon" or "One Piece" explicitly — verified across all 61 Pokémon-titled
  and 9 One Piece-titled products in the fixture. Do not build a `category`→game mapping;
  none is needed and one would be wrong (per the `kairyu` lesson in CLAUDE.md).
  `product_type` is still worth passing through as `category` for the pack-count/type
  consumer, since it's the site's own free-text type label even if it doesn't name the
  game.
- **`release` regex must anchor on the spec-table row**, not the free-text mentions —
  "Erscheinungstermin" appears 2–4× per pre-order product's `body_html` (a bold prose
  sentence, an inline list item, and a `<table>` row), with slightly different surrounding
  markup each time. The `<table>` row form (`Erscheinungstermin</strong></td><td>DATE</td>`)
  is the only one that's structurally consistent across every sample checked (24/24) — use
  that one, not the prose form (which sometimes has no explicit date at all, e.g. "Wir
  werden kontingentiert beliefert…" with the date already consumed by an earlier sentence).
- **No zero-price / "coming soon" placeholder price string was observed** anywhere in the
  328-product fixture (unlike some Shopify stores that use `"0.00"` as an announced-item
  placeholder) — still guard for it the way `scraper/shopify.py`'s `parse_common_fields`
  does, in case a future announced item ships that way.
- Currency is EUR throughout (German shop, `cardframes.de`); prices are bare decimal
  strings (`"129.90"`) with no currency in the JSON — append `" €"` to match the project's
  raw-string convention (`"129,90 €"`-style project text uses commas, but this project's
  existing Shopify sites (e.g. `outpost`, `vcollect`) all use `"XX.XX €"` with a dot,
  matching Shopify's own decimal format — do the same here, don't reformat to a comma).

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import (
    CommonFields,
    cheapest_orderable_price,
    iter_collection_products,
    parse_common_fields,
)

RELEASE_RE = re.compile(r"Erscheinungstermin</strong></td>\s*<td>([^<]+)</td>")


@register
class CardFrames(BaseScraper):
    name = "cardframes"
    base_url = "https://cardframes.de"
    throttle_group = "shopify"
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        for p in iter_collection_products(self):  # no handle -> whole store
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        f = parse_common_fields(p, self.base_url)
        if f is None:
            return None

        variants = p.get("variants") or []
        price = cheapest_orderable_price(variants) or f.price
        orderable = any(v.get("available") for v in variants)
        tags = p.get("tags") or []
        preorder_tag = "Vorbestellung" in tags

        m = RELEASE_RE.search(f.body_html)
        release = m.group(1).strip() if m else None

        return Product(
            id=f.id,
            name=f.title,
            url=f.url,
            category=f.category,
            price=price,
            release=release,
            availability=self._availability(preorder_tag, orderable),
            image_url=f.image_url,
        )

    @staticmethod
    def _availability(preorder_tag: bool, orderable: bool) -> Availability:
        if preorder_tag:
            return Availability.PREORDER if orderable else Availability.COMING_SOON
        return Availability.IN_STOCK if orderable else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "cardframes" to SITES in config.py
- [ ] Write sites/cardframes.py per field mapping above (`throttle_group = "shopify"`,
      `impersonate = "chrome"`, use `scraper/shopify.py` helpers)
- [ ] Add tests/test_cardframes.py asserting parse of fixtures/cardframes.json (328
      products; assert Pokémon/One Piece products present, availability buckets match
      `IN_STOCK 269 / OUT_OF_STOCK 44 / PREORDER 11 / COMING_SOON 4`)
- [ ] Verify: `.venv/bin/python run.py --site cardframes --dry-run`
- [ ] Confirm pre-order states are split: `Vorbestellung` tag + `available:false` ->
      COMING_SOON, `Vorbestellung` tag + `available:true` -> PREORDER (so the
      COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count matches the Request budget (2 requests: whole-store
      `/products.json?limit=250` pages 1–2; no per-collection fetches, nothing discovered
      dynamically so nothing to dedupe)
