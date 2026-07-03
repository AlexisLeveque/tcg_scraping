# Site spec: ludisphere

- **Base URL:** `https://ludisphere.fr`
- **Listing URL(s):**
  - `https://ludisphere.fr/collections/precommandes-1` — all active pre-orders across all TCG games (26 items, 2 pages). This is the primary source for new pre-orders.
  - `https://ludisphere.fr/collections/one-piece-card-game-precommande` — full One Piece catalogue including released products (53 items, 3 pages). Scrape this to catch PREORDER → IN_STOCK transitions.
- **Rendering:** server-rendered HTML — product blocks are present in the raw HTTP response. No JS execution required. A clean **Shopify JSON API** is also available (see Implementation notes) and is the recommended implementation path.
- **robots.txt / rate limits:** Shopify-generated `robots.txt`. The two collection listing URLs above are allowed. Disallowed paths include `/collections/all`, `/collections/*sort_by*`, `/collections/*filter*`, `/search`, and internal admin routes. No `Crawl-delay` for the generic `*` user-agent. One request at a time with the default `HttpClient` throttle is sufficient.
- **Games covered & how distinguished:**
  - **One Piece**: dedicated collection `one-piece-card-game-precommande`. Products tagged with `"One Piece"` in the JSON API. Name-based engine detection also picks them up from the mixed precommandes listing.
  - **Pokémon TCG**: **not sold on this site**. The only Pokemon-labelled items are Ultra Pro portfolio accessories in a liquidation clearance collection (`pokemon-jcc-liquidation-stock`). No boosters, displays, or sealed products. Keyword filtering in the engine will produce zero hits for Pokémon TCG from this site.

## Pagination

**HTML listing pages:** URL pattern `?page=N` (N starting at 1; omitting it gives page 1).

- Page 2: `/collections/precommandes-1?page=2`
- **Stop condition:** `soup.select_one('a[aria-label="Page suivante"]')` returns `None` — the "Page suivante" arrow link is absent on the last page.
- Default page size: 24 products. Page 2 of precommandes-1 has 2 products; no page 3.
- The One Piece collection spans 3 pages (24 + 24 + 5 = 53 products).

**JSON API (recommended):** `/collections/<handle>/products.json?limit=250&page=N`

- `limit=250` fits all products of the collections above on page 1 or 2 at most.
- **Stop condition:** response body `products` array is empty (`len(products) == 0`).
- Confirmed: page 2 of One Piece JSON returns 0 products with `limit=250`.

## Product container

**HTML selector:** `div.product-card-wrapper`  (24 products per page in the fixture)

Note: the page also contains `div.article-card-wrapper.card-wrapper` elements (blog teasers) at the bottom. The class `product-card-wrapper` distinguishes real product cards; `div.card-wrapper` without the `product-card-wrapper` class picks up blog tiles and must be avoided.

## Field mapping

### HTML approach

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id` | `re.search(r'/products/([^/?#]+)', href).group(1)` | `"one-piece-card-game-premium-card-collect..."` | URL slug from the product `href`; stable per Shopify conventions. Selector for href: `b.select_one('h3.card__heading a').get('href','')` |
| `name` | `b.select_one('h3.card__heading a').get_text(strip=True)` | `"One Piece Card Game – Premium Card Collection: Best Selection Vol. 6"` | One `h3.card__heading` per card |
| `url` | `b.select_one('h3.card__heading a').get('href','')` via `self.absolute()` | `"https://ludisphere.fr/products/one-piece-card-game-premium-card-collection-best-selection-vol-6"` | href is root-relative (`/products/...`) |
| `price` | `b.select_one('span.custom-price-final') or b.select_one('span.price-item--regular')` → `.get_text(strip=True)` | `"109,90 €"` | `custom-price-final` holds the sale price on discounted items; `price-item--regular` holds the regular price. Check `custom-price-final` first. Both are absent only for truly priceless items (none observed). |
| `release` | not present on listing pages | `None` | Release dates are not shown on collection listing pages. Leave as `None`. |
| `availability` | derived — see Availability mapping | `PREORDER` | Use `div.price` class and `div.card__badge span.badge` |
| `image_url` | `b.select_one('div.card__media img').get('src','')` via `self.absolute()` | `"https://ludisphere.fr/cdn/shop/files/riftbound_display_Armes_Spirituelles.jpg?v=1782754528&width=292"` | src is protocol-relative (`//ludisphere.fr/...`); `self.absolute()` resolves it to `https://`. The `?v=...&width=292` query string is harmless — keep it. |
| `category` | not on listing pages | `""` | Leave empty; the engine detects One Piece from the product name. |

### JSON API approach (recommended)

Endpoint: `GET https://ludisphere.fr/collections/<handle>/products.json?limit=250&page=N`

Response shape:
```json
{
  "products": [
    {
      "id": 10572806390093,
      "title": "One Piece Card Game – Premium Card Collection: Best Selection Vol. 6",
      "handle": "one-piece-card-game-premium-card-collection-best-selection-vol-6",
      "body_html": "...",
      "vendor": "Bandai",
      "product_type": "JCC/JCE",
      "tags": ["One Piece", "precommande", "réel", "tcg"],
      "variants": [{"price": "37.50", "available": false, ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/..."}]
    }
  ]
}
```

| Product field | JSON path | Sample value | Notes |
|---------------|-----------|--------------|-------|
| `id` | `str(product['id'])` | `"10572806390093"` | Numeric Shopify ID; globally unique and immutable |
| `name` | `product['title']` | `"One Piece Card Game – Premium Card Collection: Best Selection Vol. 6"` | |
| `url` | `f"{self.base_url}/products/{product['handle']}"` | `"https://ludisphere.fr/products/one-piece-card-game-premium-card-collection-best-selection-vol-6"` | |
| `price` | `product['variants'][0]['price'] + " €"` | `"37.50 €"` | Price is a decimal string (e.g. `"37.50"`); append `" €"`. Guard with `if product.get('variants')`. |
| `release` | not in API | `None` | Not included in the Shopify storefront products API |
| `availability` | derived from `tags` and `variants[0]['available']` — see Availability mapping | `PREORDER` | |
| `image_url` | `product['images'][0]['src']` | `"https://cdn.shopify.com/s/files/1/0789/4207/7261/files/premium-card-collection-best-selection-vol-6-one-piece-card-game.jpg?v=..."` | Guard with `if product.get('images')` |
| `category` | `product.get('product_type', '')` | `"JCC/JCE"` | All TCG products have `product_type = "JCC/JCE"` on this site |

## Availability mapping

### HTML approach

Extract two pieces of information from each `div.product-card-wrapper` block:

1. **Badge text**: `b.select_one('div.card__badge span.badge')` → text (or empty string if absent)
2. **Sold-out class**: `'price--sold-out' in b.select_one('div.price').get('class', [])`

| Condition | Availability |
|-----------|-------------|
| `price--sold-out` in `div.price` classes (regardless of badge) | `OUT_OF_STOCK` |
| Badge text == `"Précommande"` AND no sold-out class | `PREORDER` |
| No badge AND no sold-out class | `IN_STOCK` |

Observed on the fixture (`fixtures/ludisphere.html`, 24 products):
- 20 × PREORDER (badge = "Précommande", no `price--sold-out`)
- 4 × OUT_OF_STOCK (badge = "Précommande" + `price--sold-out` — preorder quota filled)
- 0 × IN_STOCK on the precommandes page (expected; released products move to category pages)

```python
@staticmethod
def _availability_html(badge_text: str, sold_out: bool) -> Availability:
    if sold_out:
        return Availability.OUT_OF_STOCK
    if badge_text == "Précommande":
        return Availability.PREORDER
    return Availability.IN_STOCK
```

### JSON API approach

Use `tags` and `variants[0]['available']`:

| Condition | Availability |
|-----------|-------------|
| `"precommande"` in `tags` AND `variants[0]['available'] == True` | `PREORDER` |
| `"precommande"` in `tags` AND `variants[0]['available'] == False` | `OUT_OF_STOCK` (pre-order quota filled) |
| `"precommande"` not in `tags` AND `available == True` | `IN_STOCK` |
| `"precommande"` not in `tags` AND `available == False` | `OUT_OF_STOCK` |

```python
@staticmethod
def _availability_json(tags: list[str], available: bool) -> Availability:
    is_preorder = "precommande" in tags
    if is_preorder and available:
        return Availability.PREORDER
    if is_preorder and not available:
        return Availability.OUT_OF_STOCK
    if available:
        return Availability.IN_STOCK
    return Availability.OUT_OF_STOCK
```

Note: The site uses a third-party Shopify preorder app ("SD PreOrder"). The app controls the "Précommande" badge and button independently of Shopify's native `available` inventory flag. The `available: true` in the JSON means the preorder app has pre-order slots open; `available: false` means the preorder quota is exhausted or the product is not yet open.

A pre-order that is sold out / not yet open therefore maps to `OUT_OF_STOCK` (not `COMING_SOON` — it may already have a price and have been orderable). When its slots re-open (`OUT_OF_STOCK → PREORDER`), `scraper/diff.py` fires `PREORDER_OPEN` — the engine treats `OUT_OF_STOCK` as one of the pre-PREORDER states for that event, so the "Précommande ouverte" alert still fires here.

## Implementation notes / gotchas

1. **Pokémon TCG not sold here.** The site sells Magic: The Gathering, One Piece, Star Wars Unlimited, Dragon Ball Super, Final Fantasy TCG, and Riftbound (League of Legends). The only Pokémon SKUs are Ultra Pro portfolio accessories in a clearance collection. Do not add a Pokémon listing URL — the engine's keyword filter will produce zero relevant hits. Only `one-piece-card-game-precommande` and `precommandes-1` are needed.

2. **JSON API vs HTML — recommended: JSON API.** The Shopify `products.json` endpoint is a stable, documented, first-class API. It avoids all HTML parsing fragility. The fixture (`fixtures/ludisphere.html`) is the HTML of the precommandes collection page, saved for reference and HTML-approach selector validation. If the JSON approach is used, the implementation tests will need a separate JSON fixture (e.g. `fixtures/ludisphere_api.json`) generated by fetching the JSON endpoint.

3. **Duplicate products between collections.** A product can appear in both `precommandes-1` and `one-piece-card-game-precommande` (e.g. "One Piece Card Game – Premium Card Collection: Best Selection Vol. 6"). The core dedup layer uses `id` as the key, so duplicates are silently merged. No special handling needed in the scraper.

4. **No release date.** Neither the collection listing pages nor the JSON API expose a release/delivery date. The product description (`body_html`) sometimes mentions a date in prose form, but it is unstructured. Leave `release=None`.

5. **Image URL protocol-relative.** In the HTML, image `src` attributes start with `//ludisphere.fr/cdn/shop/...` (protocol-relative). `self.absolute()` resolves these to `https://` correctly. The JSON API returns full `https://` URLs from the CDN.

6. **Price format.** HTML: `"109,90 €"` (French decimal comma). JSON: `"109.90"` (decimal point, no currency symbol) — append `" €"` when building the `price` field from JSON data.

7. **Page size.** Shopify default HTML pagination is 24 products/page. The JSON API with `limit=250` fetches up to 250 products per page. Both collections (26 and 53 products) fit within two JSON API pages at most. For the HTML approach, paginate via the `a[aria-label="Page suivante"]` next-link.

8. **Encoding.** Pages are UTF-8. French accented characters appear correctly. `html.parser` handles them fine with no `charset` tricks.

9. **Anti-bot.** No Cloudflare or CAPTCHA challenge was observed. The site served full HTML with a standard Firefox User-Agent. No cookie jar required.

10. **robots.txt note on `/collections/all`.** The disallowed `/collections/all` URL is the generic "all products" dump. The specific collection URLs (`/collections/precommandes-1`, `/collections/one-piece-card-game-precommande`) are allowed.

11. **Blog article tiles.** Shopify themes sometimes render blog-post teasers inside collection pages using `div.article-card-wrapper.card-wrapper`. These share the `card-wrapper` class with product cards but lack the `product-card-wrapper` class. Always use `div.product-card-wrapper` as the container selector, not `div.card-wrapper`.

## Suggested skeleton

```python
from __future__ import annotations

import json
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register


@register
class Ludisphere(BaseScraper):
    name = "ludisphere"
    base_url = "https://ludisphere.fr"

    _collections = [
        "precommandes-1",               # all active pre-orders (all TCG games)
        "one-piece-card-game-precommande",  # One Piece catalogue (catches IN_STOCK transitions)
    ]

    def fetch(self) -> Iterable[Product]:
        for handle in self._collections:
            yield from self._scrape_collection(handle)

    def _scrape_collection(self, handle: str) -> Iterable[Product]:
        """Paginate through a Shopify collection JSON API and yield Products."""
        page = 1
        while True:
            url = (
                f"{self.base_url}/collections/{handle}"
                f"/products.json?limit=250&page={page}"
            )
            data = json.loads(self.get(url))
            products = data.get("products", [])
            if not products:
                break
            for p in products:
                product = self._parse_product(p)
                if product is not None:
                    yield product
            page += 1

    def _parse_product(self, p: dict) -> Product | None:
        product_id = str(p.get("id", ""))
        if not product_id:
            return None

        title = p.get("title", "").strip()
        handle = p.get("handle", "")
        url = f"{self.base_url}/products/{handle}"

        variants = p.get("variants", [])
        if not variants:
            return None
        v = variants[0]
        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))

        tags = p.get("tags", [])
        availability = self._availability(tags, available)

        images = p.get("images", [])
        image_url = images[0]["src"] if images else None

        category = p.get("product_type", "")

        return Product(
            id=product_id,
            name=title,
            url=url,
            price=price,
            release=None,   # not available in the listing API
            availability=availability,
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _availability(tags: list[str], available: bool) -> Availability:
        is_preorder = "precommande" in tags
        if is_preorder and available:
            return Availability.PREORDER
        if available:
            return Availability.IN_STOCK
        return Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Note: Pokemon TCG products are NOT sold on this site — only One Piece + other TCG games. Do not add a Pokémon listing URL.
- [ ] Add `"ludisphere"` to `SITES` in `config.py`
- [ ] Write `sites/ludisphere.py` per the JSON API field mapping and skeleton above
- [ ] For tests, fetch and save a JSON fixture: `curl -sL "https://ludisphere.fr/collections/one-piece-card-game-precommande/products.json?limit=250" -o fixtures/ludisphere_api.json`. The test should `json.loads(Path("fixtures/ludisphere_api.json").read_text())` and call `_parse_product()` directly.
- [ ] Alternatively, test with the HTML fixture `fixtures/ludisphere.html` if the HTML scraping path is chosen — see HTML field mapping above.
- [ ] `tests/test_ludisphere.py`: assert parse of the fixture yields products with correct availability (PREORDER for items with `precommande` tag and `available=true`; OUT_OF_STOCK for `available=false`).
- [ ] Verify: `.venv/bin/python run.py --site ludisphere --dry-run`
- [ ] Confirm One Piece products appear in the dry-run output (the engine's keyword filter should match "One Piece" in product names).
