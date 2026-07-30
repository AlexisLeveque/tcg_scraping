# Site spec: kairyu

- **Base URL:** https://kairyu.fr
- **Listing URL(s):** `https://kairyu.fr/collections/frjap-scelle/products.json?limit=250`
  and `https://kairyu.fr/collections/precommandes/products.json?limit=250` (pre-order membership)
- **Rendering:** JSON API (Shopify storefront `products.json` — no HTML scraping needed)
- **robots.txt / rate limits:** Standard Shopify robots.txt; `/collections/*/products.json`
  is not disallowed (only admin/cart/checkout/account/AJAX-internals are). No explicit
  crawl-delay. robots.txt even documents an agentic/UCP discovery flow, but that's for
  transacting agents, not relevant to read-only scraping. Be polite regardless (this repo's
  shared `self.get` already rate-limits).
- **Games covered & how distinguished:** Site sells **Pokémon only** for the games this
  project targets — confirmed via `/search?q=one+piece&type=product` → "Aucun résultat" (0
  hits) and zero `vendor: "One Piece"` products anywhere in the sealed catalogue. The
  catalogue's `vendor` field is `Pokémon` (223/252), `Naruto Kayou` (16/252, out of scope),
  or `Lorcana` (13/252, out of scope) — central `config.KEYWORDS`/game filters will drop the
  non-Pokémon vendors naturally, no site-side filtering needed. **No One Piece coverage —
  call this out to the owner as a scope note**, not a blocker.

## Pagination
`GET /collections/frjap-scelle/products.json?limit=250&page=N`. Shopify's per-page cap is
250 (`limit=250` already at the max). Stop when a page returns fewer than 250 products
(standard Shopify convention, matches `scraper.shopify.iter_collection_products`). The
fixture's page 1 returned exactly 250; page 2 returned 2 more (verified live) — **252
products total**, so page 3 is empty and the loop stops there.

## Request budget
- **Listings to fetch per run:** 2 — the Shopify collection `frjap-scelle`
  ("FR/JP sealed" — despite the name it actually holds French, Japanese *and* Chinese
  sealed product, i.e. the whole sealed-product catalogue: Displays, ETB, Boosters/Blisters,
  Coffrets, Pokébox/Tins, Artset boosters).
- **Max page size used:** `limit=250` — Shopify's hard cap (`scraper.shopify.PAGE_SIZE`
  already uses this constant).
- **Estimated requests per run:** **3** — `frjap-scelle` page 1 (250 products) + page 2
  (4 products, page size < 250 → stop), plus `precommandes` (10 products, 1 page) for the
  pre-order membership set (see Availability mapping). No discovery request needed (both
  collection handles are static constants, not discovered from a nav page).
  Note `collections.json` reports `products_count: 631` for `frjap-scelle`; that figure
  counts unpublished products. `products.json` serves 250 + 4 and then an empty page, which
  is the whole published set — verified live 2026-07-28.
- **Redundant listings dropped:**
  - `display`, `etb`, `boosters-blister`, `pokebox-tins` are **fully-contained subsets** of
    `frjap-scelle` (verified: every handle in `display`, `boosters-blister`,
    `pokebox-tins` — 80/80, 36/36, 20/20 — appears in `frjap-scelle`; `etb` 27/33 and
    `coffret-1` 67/68 overlap, with the few extras being one-off "ultimate premium"/duplicate
    listings not worth a dedicated request). Scraping them separately would only add
    requests for zero new coverage.
  - `artset` and `collector` have some handles outside `frjap-scelle` (artset boosters
    variants, and mostly PSA-graded single cards) — these are single-card grading/collector
    items, not sealed pre-order product, and out of scope for "new releases / pre-orders".
    Dropped.
  - `news` (recently-added items) is **not** a sealed-product feed — sampled and found to be
    almost entirely graded PSA singles and raw single cards, with only 9/250 items
    overlapping `frjap-scelle`. Not useful for catching pre-order hype and would cost a full
    2-request pagination (250+ items) for near-zero new sealed-product coverage. Dropped.
  - `accessoires-1`, `classeur`, `protection-souple`, `toploader` are sleeves/toploaders/
    binders — zero overlap with sealed product, and off-topic for Pokémon booster/box
    pre-orders. Dropped.
- **Dedup note:** not applicable here — the single listing URL is a hard-coded constant,
  not discovered from a nav/menu page, so there is no dynamic-URL dedup concern.

## Product container
This is a **Shopify JSON API**, not HTML — there is no CSS "container" to select. Each
element of the top-level `products` array in the JSON response is one product. Use the
shared helper `scraper.shopify.iter_collection_products(self, "frjap-scelle")` to paginate
and yield raw product dicts (it already implements the pagination/guard logic above), and
`scraper.shopify.parse_common_fields(p, self.base_url)` to pull the common fields.

Fixture: `fixtures/kairyu.json` — page 1 of `frjap-scelle/products.json?limit=250`
(250 products; validated against the live site's 252-product total across 2 pages).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `product["id"]` (numeric Shopify product id) | `8535481647439` | Stable & unique; use directly — no regex needed (`parse_common_fields` does this). |
| name          | `product["title"]` | `"[SCELLE] Booster sous Blister EV03 - Flammes Obsidiennes [FR]"` | |
| url           | `f"{base_url}/products/{product['handle']}"` | `https://kairyu.fr/products/precoscelle-booster-sous-blister-ev03-flammes-obsidiennes-fr` | `parse_common_fields` builds this; no `self.absolute()` needed since it's already an absolute f-string, but using `self.absolute()` on the handle path is equally fine. |
| price         | cheapest **orderable** variant's `price` (`None` if none is orderable — do **not** fall back to `variants[0]`, which can quote a price the buyer cannot order) | `"8.90 €"` | See "multi-variant" gotcha below — do **not** blindly use `variants[0]`, ~36% of products (90/252) have multiple option variants with different price/availability. Follow `sites/monpokestore.py`'s `_cheapest_price` pattern. |
| release       | regex over `product["body_html"]`: `Date de sortie\s*:</span>\s*([^<]+)` | `"08/2023"` | Present on most products (both `precoscelle-` and plain `scelle-` items); `None` if the regex doesn't match — don't fail the product over it. |
| availability  | `precommandes` membership + variant `available` (see mapping below) | `PREORDER` | **Not** the handle prefix — see the warning in Availability mapping. |
| image_url     | `product["images"][0]["src"]` | `https://cdn.shopify.com/s/files/1/0589/6126/4811/files/060623-7.png?v=1686081639` | `None` if `images` is empty. `parse_common_fields` handles this. |
| category      | `product["vendor"] + " " + product["product_type"]` | `"Pokémon Français"` | **Vendor (the game) + product_type (the language), and nothing else — see gotcha 3b.** The vendor is what gets set-coded titles past `filters.is_target`; the `tags` (`"Displays"`, `"ETB"`, `"Coffrets"`, `"Pokebox - Tins"`, `"Artset"`) must be left out, because a type word here overrides the accurate title for the deal-type rules. |

## Availability mapping
> ⚠️ **Corrected during implementation.** This section originally read pre-order state off
> the `precoscelle-` handle prefix. That is wrong: a Shopify handle is a permanent slug,
> frozen at creation and never rewritten when the product ships. Measured 2026-07-28, all
> 11 `precoscelle-` products have release dates **2–3 years in the past** (`08/2023` …
> `11/2024`), all 11 now carry a `[SCELLE]` title rather than `[PRECO]`, and **none of them
> is in the shop's live `precommandes` collection** — while all 10 products that *are* in
> it have plain `scelle-` handles. Reading the prefix labelled 11 long-shipped products
> `PREORDER`/`COMING_SOON` and every genuine pre-order `IN_STOCK`/`OUT_OF_STOCK`, i.e.
> exactly inverted, on the one signal this project exists to catch early.

Pre-order state comes from **membership of the shop's own `precommandes` collection**
(`/collections/precommandes/products.json?limit=250`, 10 products, 1 request), crossed with
Shopify's `available` boolean per variant (product-level: **any** variant available ⇒
orderable):

- in `precommandes` **and** at least one variant `available: true`
  -> `Availability.PREORDER` (pre-order open)
- in `precommandes` **and** no variant `available: true`
  -> `Availability.COMING_SOON` (announced, not yet orderable)
- not in `precommandes` **and** at least one variant `available: true` -> `IN_STOCK`
- not in `precommandes` **and** no variant `available: true` -> `OUT_OF_STOCK`

All 10 `precommandes` products are also in `frjap-scelle`, so the extra request buys
*membership*, not products — it adds no coverage and cannot double-emit.

**Orderability signal (state which field decides it):** Shopify variant `available`
(boolean, per variant; product-level = `any(v["available"] for v in variants)`).

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A product in
> `precommandes` with every variant `available: false` is announced but not yet orderable
> and must be `COMING_SOON`; only the flip to `available: true` moves it to `PREORDER`,
> which is the transition `PREORDER_OPEN` depends on (see `scraper/diff.py`). A real price
> is present regardless of `available`, so price must **not** be used as the orderability
> signal here.

## Implementation notes / gotchas
1. **Use the shared `scraper.shopify` helper — don't hand-roll pagination.** This project
   already has `iter_collection_products()` (bounded pagination, JSON-decode/shape guards)
   and `parse_common_fields()` (id/title/url/price/available/image/category extraction with
   its own guards) built exactly for this. Only the availability mapping (handle-prefix
   rule above) and the release-date regex are site-specific; everything else should reuse
   the shared code, mirroring `sites/monpokestore.py`.
2. **Multi-variant products (90/252, ~36%).** Many products are split into "option"
   variants — e.g. `[ARTSET] Boosters - EB04 - Voltage Eclatant [FR]` has variants
   `Artset` (119.90 €, available), `Pikachu`/`Celebi`/`Astronelle`/`Zarude` (29.90 € each,
   not available). `parse_common_fields`'s default (`variants[0]`) would work here by
   luck (the "main"/full-box option happens to be first in this sample) but is not
   guaranteed — follow `sites/monpokestore.py`'s `_cheapest_price(variants, available)`
   helper (cheapest **orderable** variant, or cheapest overall if none orderable) rather
   than trusting `variants[0]` blindly. See the memory note
   `shopify-variants-not-always-first` — same category of risk as `vcollect`.
3. **`product_type` is a language label, not a TCG category.** Values seen: `"Français"`,
   `"Japonais"`, `"Chinois"` — this is useful for `Product.language` (map
   Français→`"fr"`, Japonais→`"jp"`, Chinois→`"cn"`), but doesn't tell you Display vs. ETB
   vs. Booster.
3b. **`category` must carry `vendor`, and must NOT carry `tags`.** *(Corrected during
   implementation — this supersedes the "consider surfacing `tags`" suggestion in the field
   table and the sketch below.)* Two findings, both measured:
   - **Without the vendor, the site tracks 12 products instead of 223.** `filters.is_target`
     gates on name + category, and only **10 of the 221** Pokémon-vendor products name the
     game in their title — the rest are set-coded (`Display EB12 - Tempête Argentée`). So
     gotcha 5's "central filters will drop the non-Pokémon vendors naturally" is only half
     true: they also dropped nearly the whole *Pokémon* catalogue. `vendor` is the right
     source (not a blanket `"Pokémon"` string, and not `game_hint`, which applies to every
     product alike and so cannot distinguish the three vendors in this one collection).
   - **`tags` mis-type products.** `Displays` is a navigation bucket: of the 80 products
     carrying it, 6 are Bundles and 1 a pre-release Kit. Since `scraper/deals.py` and
     `scraper/deal_alert.py` both type a product from name + category, appending it gave a
     6-booster bundle the 36-booster display default and routed `Bundle Pokemon EV03.5 -
     151` (159,90 €) into the curated deal channel as a 4,44 €/booster "display". The titles
     are fully descriptive (`Display`, `Coffret`, `Elite Trainer Box`, `Pokebox`, `Tripack`,
     `Duopack`), so the tags add no signal the name lacks — only the risk of contradicting
     it. See `sites/displayz.py`, which documents both halves of this rule.
3c. **Half displays.** The site sells `Demi Display` (18 boosters). The name contains
   "display", so it took the 36-booster default — half the true per-booster price, which is
   what the 🔥 flag is computed from — and passed the curated channel's full-display cap.
   Handled by a `"demi display"` row ahead of `"display"` in `config.DEAL_PACK_DEFAULTS`
   (the existing mini-tin/tin precedent) plus `_PARTIAL_TYPE_PHRASES` in
   `scraper/deal_alert.py`.
4. **Site scope: Pokémon only, no One Piece.** Confirmed via a site search returning zero
   results and zero `vendor: "One Piece"` products in the sealed catalogue. This is a
   legitimate finding, not a scraping gap — flag it to the owner so expectations are set
   (the scraper will simply never emit One Piece products from this site).
5. **The collection is polluted with non-target vendors** (`Naruto Kayou`, `Lorcana`) —
   left in scope for `fetch()` to yield (don't filter site-side per `ADDING_A_SITE.md`);
   central `config.KEYWORDS`/game-detection will drop them, same as any other site with a
   mixed catalogue (see `sites/monpokestore.py`'s docstring on the same pattern).
6. **`release` regex may not match every product** — some older/simpler listings might
   phrase the date differently or omit it. Treat a non-match as `release=None`, don't error.
7. Standard Shopify quirks apply here too (per `scraper/shopify.py`'s own docstring):
   guard against non-JSON responses and non-dict JSON shapes — already handled by
   `iter_collection_products`, no need to reimplement.

## Suggested skeleton
```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.deals import parse_price
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, parse_common_fields

_COLLECTION = "frjap-scelle"
_RELEASE_RE = re.compile(r"Date de sortie\s*:</span>\s*([^<]+)")

_LANGUAGE_MAP = {"Français": "fr", "Japonais": "jp", "Chinois": "cn"}


def _cheapest_price(variants: list[dict], available: bool) -> str | None:
    # mirror sites/monpokestore.py's _cheapest_price: cheapest orderable
    # variant, or cheapest overall if none is orderable.
    ...


@register
class Kairyu(BaseScraper):
    name = "kairyu"
    base_url = "https://kairyu.fr"

    def fetch(self) -> Iterable[Product]:
        for p in iter_collection_products(self, _COLLECTION):
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        f = parse_common_fields(p, self.base_url)
        if f is None:
            return None
        handle = p.get("handle") or ""
        variants = p.get("variants") or []
        available = any(bool(v.get("available")) for v in variants)
        price = _cheapest_price(variants, available) or f.price
        m = _RELEASE_RE.search(f.body_html)
        release = m.group(1).strip() if m else None
        is_preco = handle.startswith("precoscelle-")
        if is_preco:
            availability = Availability.PREORDER if available else Availability.COMING_SOON
        else:
            availability = Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
        return Product(
            id=f.id,
            name=f.title,
            url=f.url,
            price=price,
            release=release,
            availability=availability,
            image_url=f.image_url,
            # See gotcha 3b: vendor (the game) + product_type (the language),
            # and NOT the tags. This line differs from what was first sketched.
            category=f"{p.get('vendor') or ''} {f.category}".strip(),
            language=_LANGUAGE_MAP.get(f.category),
        )
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "kairyu" to SITES in config.py
- [ ] Write sites/kairyu.py per field mapping above
- [ ] Add tests/test_kairyu.py asserting parse of fixtures/kairyu.json
- [ ] Verify: `.venv/bin/python run.py --site kairyu --dry-run`
- [ ] Confirm pre-order states are split: `precoscelle-` handle + no variant available ->
      COMING_SOON, `precoscelle-` handle + any variant available -> PREORDER (so the
      COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count matches the Request budget (3 requests: page 1 +
      page 2 of the single `frjap-scelle` collection, `limit=250` — the Shopify max page
      size, no duplicate/redundant listings scraped)
- [ ] Confirm the multi-variant pricing helper (cheapest orderable variant) is used instead
      of trusting `variants[0]`
