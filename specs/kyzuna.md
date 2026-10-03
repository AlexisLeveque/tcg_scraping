# Site spec: kyzuna

- **Base URL:** `https://kyzuna.store`
- **Listing URL(s):**
  - `https://kyzuna.store/boutique?preorder=1` — all active pre-orders (all games; engine filters to Pokémon/One Piece by keyword)
  - `https://kyzuna.store/boutique/pokemon` — all Pokémon products (catches IN_STOCK transitions)
  - `https://kyzuna.store/boutique/one-piece` — all One Piece products (catches IN_STOCK transitions)
- **Rendering:** server-rendered HTML — all product blocks are present in the raw HTTP response, no JS execution required.
- **robots.txt / rate limits:** `Disallow: /api/` (only the internal search/reviews JSON endpoints — not the catalogue listings). `/boutique/` and `/produit/` are fully allowed. No `Crawl-delay` directive. Be polite: one page at a time, default `HttpClient` throttle is sufficient.
- **Games covered & how distinguished:** Game is NOT labelled per card on listing pages. The engine detects Pokémon/One Piece from the product name (the engine's keyword filter handles this). Individual category URLs (`/boutique/pokemon`, `/boutique/one-piece`) guarantee the game and allow setting `game_hint` per listing loop if desired.

## Pagination

URL pattern: append `&p=N` (N starting at 1 is optional; omitting it gives page 1).

Examples:
- Preorders page 2: `https://kyzuna.store/boutique?preorder=1&p=2`
- Pokémon page 2: `https://kyzuna.store/boutique?page=boutique&cat=pokemon&p=2` (the "next" link provides the exact URL)

**Stop condition:** `soup.find('a', string=re.compile(r'Suiv'))` returns `None` — there is no "Suiv. »" (next) link.

- When only 1 page exists the `<!-- Pagination -->` comment is rendered with no child elements; the "Suiv." check handles this correctly.
- The server does NOT return 404 for out-of-range page numbers — it silently returns page 1 again. Use the "Suiv." check, not response size or HTTP status.
- The safest pagination loop: start from the listing URL, after parsing each page check for the "Suiv." link and follow its `href` (do not reconstruct the URL — the next link already carries the correct params).

## Product container

Selector: `div.grid-cols-2 > div`

The product grid `<div class="grid grid-cols-2 … gap-3 …">` is the only `div.grid-cols-2` element on listing pages. Its direct `div` children are exactly the product cards. 15 products on the pre-order fixture; 24 per page on the Pokémon category page.

Note: the Tailwind classes on the card element itself (`bg-dark-900/50`, `hover:border-kyzuna-600/30`, etc.) contain `/` and `:` which are not usable in CSS selectors. Selecting via the grid parent avoids this entirely.

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---|---|---|---|
| `id` | `re.search(r'/produit/([^/?#]+)', href).group(1)` | `"display-pokemon-rivalites-destinees-fr"` | URL slug from the product href; stable and unique per product |
| `name` | `block.select_one('h3').get_text(strip=True)` | `"Display - Pokémon - Rivalités Destinées FR"` | Single `h3` per card |
| `url` | `block.select_one('a[href*="/produit/"]')['href']` | `"https://kyzuna.store/produit/display-pokemon-rivalites-destinees-fr"` | Already absolute; `self.absolute()` is safe to apply anyway |
| `price` | `block.select_one('span.font-display.font-bold.text-white').get_text(strip=True)` | `"216.00 CHF"` | **Must use `font-display` class** — without it the "Derniers" badge span (also `font-bold text-white`) collides. Returns `None` if the span is absent (no known case yet, but guard). |
| `release` | N/A — not present on listing pages | `None` | Release date ("Sortie prévue le 01.07.2026") exists only on individual product pages (`/produit/<slug>`). Leave as `None` from the listing; see Implementation notes if you want to backfill. |
| `availability` | derived from badge texts (see mapping below) | `PREORDER` | |
| `image_url` | `block.select_one('img[src*="/img/products/"]')['src']` | `"https://kyzuna.store/img/products/display-pokemon-rivalites-destinees-fr.webp?w=320"` | `?w=320` is the thumb variant. Strip the query string for the canonical image if desired. |
| `category` | not available on listing pages | `""` | Available on product detail pages as `a.text-kyzuna-400` (e.g. "Display"). Leave empty from listings; game detection handles routing. |

### Badge extraction (used for availability)

```python
badge_div = block.select_one('div.absolute.top-2')
badges = [sp.get_text(strip=True) for sp in badge_div.select('span')] if badge_div else []
```

Observed badge combinations:

| Badges | Sample text | Colour |
|---|---|---|
| Preorder open | `["Précommande"]` | amber |
| Preorder, last units | `["Précommande", "Derniers"]` | amber + red |
| Preorder, sold out | `["Précommande", "Rupture"]` | amber + dark grey |
| Out of stock, not preorder | `["Rupture"]` | dark grey |
| In stock, no note | `[]` | (none) |

## Availability mapping

- `"Rupture"` in badges → `Availability.OUT_OF_STOCK` (covers both "Rupture" alone and "Précommande" + "Rupture")
- `"Précommande"` in badges (and no "Rupture") → `Availability.PREORDER`
- Empty badge list or only `"Derniers"` → `Availability.IN_STOCK`

In code:

```python
if "Rupture" in badges:
    availability = Availability.OUT_OF_STOCK
elif "Précommande" in badges:
    availability = Availability.PREORDER
else:
    availability = Availability.IN_STOCK
```

## Implementation notes / gotchas

1. **Price "dès" prefix.** Products with multiple variants show a `<span class="text-[10px] text-dark-500">dès</span>` ("from") before the price span. The `span.font-display.font-bold.text-white` selector skips this prefix span entirely and returns only the numeric price string (e.g. `"21.90 CHF"`). No special handling needed.

2. **Products with variant options.** Some cards have an "N options" link instead of an "Add to cart" button. The ID and all other fields extract identically — no special case needed. The price is the lowest variant price.

3. **Out-of-stock image greyscale.** Cards with "Rupture" badge render the `<img>` with `class="… opacity-40 grayscale …"`. The `img[src*="/img/products/"]` selector still works — just note the image URL is the same; the visual treatment is CSS-only.

4. **Release date requires N+1 requests.** The listing pages do not expose release dates. A product detail page (`/produit/<slug>`) shows `<span class="text-sm text-amber-300">Sortie prévue le <strong>DD.MM.YYYY</strong></span>`. If release dates become required, add an optional detail-page fetch; for now leave `release=None`.

5. **Category not on listing pages.** Each product detail page exposes category via `a.text-kyzuna-400` (e.g. "Display", "ETB"). On listing pages it is absent. The engine detects Pokémon/One Piece from names, so `category=""` is fine.

6. **Encoding.** The page is UTF-8. French accented characters (é, è, ê, à, etc.) appear correctly in raw HTML. `html.parser` handles them fine; no `charset` tricks needed.

7. **No anti-bot / Cloudflare detected.** The site serves full HTML with a standard Firefox User-Agent and no challenge page or CAPTCHA was observed. No cookie jar required.

8. **`/api/` is disallowed in robots.txt.** The internal endpoints (`/api/search`, `/api/google-reviews.php`) are off-limits and not needed — all product data is in the server-rendered HTML.

9. **Pagination URL consistency.** Page 1 uses a pretty URL (`/boutique/pokemon`) but the "Suiv." link uses the query-param form (`?page=boutique&cat=pokemon&p=2`). Always follow the href from the next-page link directly rather than constructing the URL manually.

10. **Swiss Francs.** Prices are in CHF (e.g. `"30.00 CHF"`), not euros. The `price` field is stored as a raw string, so no conversion is needed — but note this in user-facing output.

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

SLUG_RE = re.compile(r'/produit/([^/?#]+)')


@register
class Kyzuna(BaseScraper):
    name = "kyzuna"
    base_url = "https://kyzuna.store"

    _list_urls = [
        "https://kyzuna.store/boutique?preorder=1",
        "https://kyzuna.store/boutique/pokemon",
        "https://kyzuna.store/boutique/one-piece",
    ]

    def fetch(self) -> Iterable[Product]:
        for list_url in self._list_urls:
            yield from self._scrape_listing(list_url)

    def _scrape_listing(self, list_url: str) -> Iterable[Product]:
        url = list_url
        while url:
            html = self.get(url)
            soup = self.soup(html)

            grid = soup.select_one("div.grid-cols-2")
            if not grid:
                break
            for block in grid.select(":scope > div"):
                product = self._parse_block(block)
                if product:
                    yield product

            next_a = soup.find("a", string=re.compile(r"Suiv"))
            url = next_a["href"] if next_a else None

    def _parse_block(self, block) -> Product | None:
        href_tag = block.select_one('a[href*="/produit/"]')
        if not href_tag:
            return None
        href = href_tag.get("href", "")
        m = SLUG_RE.search(href)
        if not m:
            return None
        product_id = m.group(1)

        name_tag = block.select_one("h3")
        if not name_tag:
            return None
        name = name_tag.get_text(strip=True)

        price_tag = block.select_one("span.font-display.font-bold.text-white")
        price = price_tag.get_text(strip=True) if price_tag else None

        img_tag = block.select_one('img[src*="/img/products/"]')
        image_url = img_tag["src"] if img_tag else None

        badge_div = block.select_one("div.absolute.top-2")
        badges = [sp.get_text(strip=True) for sp in badge_div.select("span")] if badge_div else []
        availability = self._availability(badges)

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            price=price,
            release=None,  # not on listing pages
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _availability(badges: list[str]) -> Availability:
        if "Rupture" in badges:
            return Availability.OUT_OF_STOCK
        if "Précommande" in badges:
            return Availability.PREORDER
        return Availability.IN_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"kyzuna"` to `SITES` in `config.py`
- [ ] Write `sites/kyzuna.py` per field mapping above (skeleton above is near-complete)
- [ ] Add `tests/test_kyzuna.py` asserting parse of `fixtures/kyzuna.html` — expect 15 products, verify slugs, prices, and availability of entries 14 and 15 (both `OUT_OF_STOCK`)
- [ ] Verify: `.venv/bin/python run.py --site kyzuna --dry-run`
- [ ] Confirm CHF prices appear correctly in Discord embeds (the currency label is unusual compared to UltraJeux's euros)

## Update 2026-10-03 — game per listing, excluded classes, page cap

- **"The engine detects Pokémon/One Piece from names, so `category=""` is fine" no
  longer holds.** Around 2026-10-01 the shop retitled its products without the game
  ("ETB - Chaos Ascendant FR", "ME05 Nuit Noire - Bundle", "Display - OP-17"), and 14
  sealed products were fetched and dropped by `is_target`. `category` now carries the
  listing's game — `"Pokémon"` for `/boutique/pokemon`, `"One Piece"` for
  `/boutique/one-piece`, empty for the mixed-game `?preorder=1` listing (which is
  fetched first, so the per-game copy is the one the runner keeps).
- **Excess.** Sleeves, magazines, single promo cards (`carte(s) promo(tionnelles)`,
  `promotional card`, a `P-NNN` number), DON!! cards and Ichiban Kuji tickets are dropped
  by `sites/kyzuna.py:is_excluded` on whole title tokens.
- **Not hidden stock.** The same day ~100 products vanished from the listings. The
  listings still show sold-out products with a "Rupture" badge (9 of 20 Pokémon cards on
  2026-10-03), so those were deleted, not hidden: `absence_means_unavailable` stays off.
- **Page cap.** The "Suiv." walk is bounded by `MAX_PAGES = 10`.

Dry-run 2026-10-03: `fetched 27, 25 tracked` (was 36 / 16), 3 requests/run (unchanged).
