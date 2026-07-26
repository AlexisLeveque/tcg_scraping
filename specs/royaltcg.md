# Site spec: royaltcg

- **Base URL:** https://www.royaltcg.shop
- **Listing URL(s):**
  - `https://www.royaltcg.shop/onepiece` (+ `?page=2`, `?page=3`, ... — see Pagination)
  - `https://www.royaltcg.shop/pokemon` (single page in the fixture, but paginate the
    same way defensively)
- **Rendering:** server-rendered HTML (Wix Stores "product gallery" widget, SSR'd —
  product names/prices/availability are present in the raw `curl` response; no JS
  execution needed).
- **robots.txt / rate limits:** `robots.txt` allows `/` for `User-agent: *` (only
  `?lightbox=` disallowed, irrelevant here), blocks `PetalBot` entirely, and sets
  `Crawl-delay: 10` for `dotbot`/`AhrefsBot` only (not applicable to us, but signals the
  owner cares about scraping load — stay minimal). No explicit rate-limit headers
  observed. Site is hosted on Wix's CDN (`server: Pepyaka`, Fastly caching) — pages are
  cached (`x-cache-status: HIT`, `age: 141410` seen on the homepage), so repeated fetches
  of the same listing are cheap for the origin.
- **Games covered & how distinguished:** the site has one dedicated category page per
  game — `/onepiece` and `/pokemon` — so per-listing tagging (not per-class
  `game_hint`, since this one scraper covers two listing URLs) is straightforward: tag
  every product from `/onepiece` as `Game.ONE_PIECE` and every product from `/pokemon`
  as `Game.POKEMON` directly in `fetch()`, rather than relying on name/category
  detection. Verified other category pages (`/displays`, `/starters`, `/collector`) only
  contain One Piece items that are a **strict subset** of `/onepiece`'s 63 products
  (checked by comparing `data-slug` sets) — they are cross-tag filters of the same
  catalogue, not additional coverage, so they must **not** also be scraped (see Request
  budget).

## Pagination

Each category page is a Wix gallery capped at **35 products per page** (confirmed: page
1 of `/onepiece` returns exactly 35 `[data-hook="product-item-root"]` blocks; passing
`?limit=100` has no effect — page size is fixed by the site owner's widget config, not
adjustable via URL). Next page is `<listing_url>?page=N` (1-indexed, `page=1` is the
default/omittable). The page itself embeds the real total and a "next" hint:

- `soup.select_one('[data-hook="product-list-pagination-link-seo-link"]')` — an `<a
  href="…?page=2">` present only when a next page exists; **absent on the last page**
  (confirmed: present on `/onepiece` page 1, absent on `/onepiece?page=2`, absent on the
  single-page `/pokemon`). Use its absence as the stop condition.
- A `"totalCount":NN` integer also appears in the page's embedded JSON (e.g.
  `"totalCount":63` on every `/onepiece` page) — useful as a sanity check / alternate
  stop condition (`fetched_so_far >= totalCount`), but the SEO pagination link is simpler
  and doesn't require JSON-scraping the whole blob.

Verified: `/onepiece` page 1 = 35 products, page 2 = 28 products, 35+28 = 63 =
`totalCount`; no page 3 link on page 2. `/pokemon` = 4 products, 1 page, no pagination
link.

## Request budget

- **Listings to fetch per run:** 2 category pages — `/onepiece` and `/pokemon` — each
  paginated to exhaustion. This is the minimal covering set: every other category page
  checked (`/displays`, `/starters`, `/collector`) is a strict subset of `/onepiece`'s
  products (same `data-slug`s), so scraping them too would be pure duplicate work.
- **Max page size used:** fixed at 35/page by the Wix widget; no query param increases
  it (tested `?limit=100`, no effect). Not tunable — this is the real cap.
- **Estimated requests per run:** `/onepiece` needs 2 pages (63 products ÷ 35/page,
  rounded up) + `/pokemon` needs 1 page (4 products) = **3 requests/run**. (If the
  catalogue grows, `/onepiece` will occasionally need a 3rd page — plan for "paginate
  until no next-page link", not a hardcoded page count.)
- **Redundant listings dropped:** `/displays`, `/starters`, `/collector`, and any other
  per-type category page — all verified to be subsets of `/onepiece`. Do not scrape
  them; they only add duplicate fetches for zero extra coverage.
- **Dedup note:** not applicable here — pagination is a straightforward numbered
  sequence from a single listing URL per game, not dynamically-discovered per-product
  hrefs, so there is no href-dedup step needed (unlike sites that discover category URLs
  from a nav page).

## Product container

Selector: `div[data-hook="product-item-root"]` (35 products on `/onepiece` page 1 in
the fixture, 28 on page 2, 4 on `/pokemon`).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `data-slug` attribute on the container itself, OR the last path segment of the product-page URL | `one-piece-five-elder-promo-plamat-jap` | Both are identical and stable; prefer `data-slug` (already on the block, no need to parse the href). |
| name          | `[data-hook="product-item-name"]` (get_text(strip=True)) | `"One Piece - Empty Throne Imu Promo + Playmat  JAP"` | Raw whitespace can be doubled inside the name (e.g. two spaces before "JAP") — `strip=True` on `get_text` collapses leading/trailing but not internal; leave internal whitespace as-is, it's cosmetic. |
| url           | `a[data-hook="product-item-container"]` attr `href` | `https://www.royaltcg.shop/product-page/one-piece-five-elder-promo-plamat-jap` | Already absolute (Wix SSR emits full URLs); `self.absolute()` is still safe to call (no-op on an absolute URL). |
| price         | `[data-hook="product-item-price-to-pay"]` (get_text(strip=True), or its `data-wix-price` attribute — identical) | `"139,00 €"` | Always present with a numeric value in every block sampled, even for `COMING_SOON` items (the site shows the eventual price up front). No "no price yet" wording was observed in this fixture — if a future product lacks this element, treat as `None`. |
| release       | not present as a separate field | `None` | The site has no distinct release-date element in the listing; some names embed a hint (e.g. `"…Sortie Décembre"`) but there's no structured field. Leave `release=None` unless parsed from the name (optional, not required). |
| availability  | derived from the add-to-cart button (see mapping below) | `PREORDER` / `COMING_SOON` / `OUT_OF_STOCK` / `IN_STOCK` | button lives at `[data-hook="product-item-add-to-cart-button"]` inside the block |
| image_url     | `img` (first `<img>` inside the block) attr `src` | `https://static.wixstatic.com/media/c934d3_40af…~mv2.png/v1/fill/w_49,h_49,al_c,q_85,…` | This is a **49x49 thumbnail** (Wix resizes via the `w_49,h_49` URL segment). A larger image can be obtained by swapping those params (e.g. `w_500,h_500`) but that's cosmetic — not required for the `Product` field, note as a nice-to-have. |
| category      | not present per-item; derive from which listing URL was fetched | `"One Piece"` / `"Pokémon"` | Set directly in `fetch()` based on the source listing (see Games section), not scraped per-block. |

## Availability mapping

The add-to-cart button (`[data-hook="product-item-add-to-cart-button"]`) carries both
`aria-label` text and `aria-disabled`/`disabled` state — read both:

- `aria-label="Bientot en précommande"` (button **disabled**, class includes
  `--isDisabled`) → `Availability.COMING_SOON` — announced pre-order, not yet
  orderable. Confirmed: 23 of 35 blocks on `/onepiece` page 1 in this state, all with
  `disabled=""` / `aria-disabled="true"`.
- `aria-label="Rupture de stock"` (button **disabled**) → `Availability.OUT_OF_STOCK` —
  confirmed distinct wording from the pre-order case on `/pokemon` (2 of 4 items:
  `"Pokemon - Display scellée 10x Bundle Nuit Noire - Neuf"`,
  `"Pokemon - Heros Transcendants Display - x10 Bundles ME 2.5"`, both `449,00€`/`499,00€`
  with `aria-disabled="true"`). Not seen on the `/onepiece` fixture but confirmed live on
  `/pokemon`.
- `aria-label="Ajouter au panier"` (button **enabled**, class includes `--isInStock`,
  `aria-disabled="false"`) → orderable now. **The site does not structurally distinguish
  "pre-order just opened" from "genuinely in stock"** at the listing level — both render
  the identical enabled "Ajouter au panier" button (confirmed: one product,
  `"Display One Piece - OP13 - Carrying on his will - US"`, appears **twice** in the
  catalogue with two different slugs — once enabled/plain-named, once disabled with a
  `"Précommande "` name prefix — i.e. the site itself just swaps a product from
  disabled-with-prefix to enabled-without-prefix when a pre-order opens or releases,
  with no separate machine-readable flag). Use this heuristic to split the two
  `Availability` values from name/category text:
  - name or category contains "précommande" / "preorder" / "pre-order" (accent/case
    insensitive) → `Availability.PREORDER` (still an open pre-order, just re-branded).
  - otherwise → `Availability.IN_STOCK` (default — assume genuinely released/in stock).

**Orderability signal (state which field decides it):** the add-to-cart button's
`aria-disabled` attribute (`"true"`/`"false"`) is the ground truth for
orderable-vs-not; its `aria-label` text then disambiguates *why* (coming-soon
pre-order vs. sold-out) when disabled, and the name/category heuristic above only
refines *which* orderable state (`PREORDER` vs `IN_STOCK`) — it never overrides
disabled → not-orderable.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A pre-order
> that's merely announced (`aria-disabled="true"`, `aria-label="Bientot en
> précommande"`) is `COMING_SOON`, **not** `PREORDER` — even though it already shows a
> real numeric price. Only an **enabled** add-to-cart button is a candidate for
> `PREORDER`/`IN_STOCK`. Do not classify a disabled button as `PREORDER` just because the
> product name says "précommande" — always gate on `aria-disabled` first.

## Implementation notes / gotchas

- **No per-product page fetches needed.** A richer JSON blob exists on individual
  product pages (`"inventory":{"status":"out_of_stock","quantity":0},"preOrderInfo":…`
  plus a full `schema.org/Product` JSON-LD block with `"availability":"…OutOfStock"`),
  which *would* give a clean, unambiguous availability signal — but fetching all 63+
  product pages every 5 minutes blows the request budget for no real gain, since the
  listing-page button state already gives 3 of the 4 `Availability` values reliably (only
  `PREORDER` vs `IN_STOCK` is a heuristic). Do not add per-product fetches unless the
  heuristic proves too noisy in practice.
- **Duplicate/renamed listings.** As noted above, the same physical product can appear
  as two separate catalogue entries (different slugs) across its lifecycle — a
  `"Précommande …"`-prefixed disabled entry, and later a plain-named enabled entry. These
  are **different `id`s** to the scraper (different slugs) and will show up as two
  separate `NEW` events over time, not a single tracked product transitioning. This is a
  site-side quirk, not a scraper bug — document it, don't try to merge them (no reliable
  key to merge on beyond fuzzy name matching, which risks false merges).
- **Encoding:** pages are UTF-8 (`content-type: text/html; charset=UTF-8` seen in
  headers) — no special handling needed, unlike UltraJeux's ISO-8859-1.
- **Wix CDN caching:** responses may be served from Fastly/Wix edge cache (`x-cache-status:
  HIT`, sometimes very stale `age`). This is generally fine (freshness is "eventually
  consistent" within Wix's own cache windows) but means a just-flipped availability might
  lag by some seconds/minutes behind the live site — acceptable for a 5-minute cron.
- **Thumbnails only.** The `img.src` captured from the listing is a 49x49 Wix-resized
  thumbnail; fine for `Product.image_url` but not a full-res image.
- Two French wordings to hardcode exactly: `"Bientot en précommande"` (note: no accent on
  "Bientot" as rendered by the site) and `"Rupture de stock"`.

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

PREORDER_WORD_RE = re.compile(r"pr[ée]commande|pre-?order", re.IGNORECASE)


@register
class RoyalTcg(BaseScraper):
    name = "royaltcg"
    base_url = "https://www.royaltcg.shop"

    # (listing path, game, category label) — the minimal covering set; do NOT
    # also scrape /displays, /starters, /collector: verified subsets of /onepiece.
    _listings = [
        ("/onepiece", Game.ONE_PIECE, "One Piece"),
        ("/pokemon", Game.POKEMON, "Pokémon"),
    ]

    def fetch(self) -> Iterable[Product]:
        for path, game, category in self._listings:
            yield from self._scrape_listing(path, game, category)

    def _scrape_listing(self, path, game, category) -> Iterable[Product]:
        page = 1
        while True:
            suffix = "" if page == 1 else f"?page={page}"
            html = self.get(f"{self.base_url}{path}{suffix}")
            soup = self.soup(html)
            blocks = soup.select('[data-hook="product-item-root"]')
            if not blocks:
                break
            for block in blocks:
                product = self._parse_block(block, game, category)
                if product is not None:
                    yield product
            if not soup.select_one('[data-hook="product-list-pagination-link-seo-link"]'):
                break
            page += 1

    def _parse_block(self, block, game, category) -> Product | None:
        slug = block.get("data-slug")
        link = block.select_one('a[data-hook="product-item-container"]')
        if not slug or not link:
            return None
        name_tag = block.select_one('[data-hook="product-item-name"]')
        name = name_tag.get_text(strip=True) if name_tag else ""
        price_tag = block.select_one('[data-hook="product-item-price-to-pay"]')
        price = price_tag.get_text(strip=True) if price_tag else None
        img = block.select_one("img")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        btn = block.select_one('[data-hook="product-item-add-to-cart-button"]')
        availability = self._availability(btn, name, category)

        return Product(
            id=slug,
            name=name,
            url=self.absolute(link["href"]),
            game=game,
            category=category,
            price=price,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _availability(btn, name, category) -> Availability:
        if btn is None:
            return Availability.UNKNOWN
        disabled = (btn.get("aria-disabled") or "").lower() == "true"
        label = (btn.get("aria-label") or "").strip()
        if disabled:
            if "précommande" in label.lower() or "precommande" in label.lower():
                return Availability.COMING_SOON
            if "rupture" in label.lower():
                return Availability.OUT_OF_STOCK
            return Availability.UNKNOWN
        # Enabled → orderable now; disambiguate PREORDER vs IN_STOCK by wording.
        if PREORDER_WORD_RE.search(name) or PREORDER_WORD_RE.search(category or ""):
            return Availability.PREORDER
        return Availability.IN_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "royaltcg" to SITES in config.py
- [ ] Write sites/royaltcg.py per field mapping above
- [ ] Add tests/test_royaltcg.py asserting parse of fixtures/royaltcg.html
- [ ] Verify: `.venv/bin/python run.py --site royaltcg --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON,
      open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count matches the Request budget (max page size used,
      no duplicate/redundant fetches, discovered URLs deduped)
