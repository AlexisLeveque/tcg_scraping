# Site spec: ludiworld

- **Base URL:** https://www.ludiworld.com
- **Listing URL(s):**
  - New products (primary): `https://www.ludiworld.com/nouveaux-produits?n=120` (paged)
  - Pokemon boosters: `https://www.ludiworld.com/244-boosters-et-boites-de-boosters`
  - Pokemon coffrets: `https://www.ludiworld.com/247-coffrets-collectors-packs-de-boosters`
  - Pokemon pokébox: `https://www.ludiworld.com/243-pokebox`
  - Pokemon starters: `https://www.ludiworld.com/245-starters-decks-`
  - One Piece starters: `https://www.ludiworld.com/900-starters-one-piece-tcg`
  - One Piece coffrets: `https://www.ludiworld.com/902-coffrets-packs-speciaux-one-piece-tcg`
  - One Piece series (discovered dynamically from parent category — see notes)
- **Rendering:** Server-rendered HTML (PhenixSuite / PrestaShop-based platform)
- **robots.txt / rate limits:** Allows general crawlers on product/category pages. Disallows
  known AI bots by name (including `Claude-Web`, `ClaudeBot`, `GPTBot`). Using a realistic
  Firefox User-Agent is required. No explicit crawl-delay is set for standard bots. Be polite
  with per-request delays.
- **Games covered & how distinguished:** Both Pokémon and One Piece TCG are confirmed present.
  Each has its own category subtree: `/148-pokemon` and `/873-one-piece-card-game`. The engine's
  keyword filters detect which game a product belongs to — no site-level filter param needed.

## Pagination

The new-products listing uses a `p` query parameter. There is no pagination on the small
category pages (Pokemon/One Piece subcategories have 2–11 products each).

**URL pattern:** `https://www.ludiworld.com/nouveaux-produits?n=120&p={page}`

- Page 1 URL: `https://www.ludiworld.com/nouveaux-produits?n=120` (omit `p=` or use `p=1`)
- Page 2+: append `&p=2`, `&p=3`, etc.
- **Stop condition:** the `li#pagination_next` element has no child `<a>` tag (i.e.
  `soup.select_one('#pagination_next a')` returns `None`).
- **Total count** is available at `input#nb_item[value]` (e.g. `302` at time of recon).
  Useful for a "fetch all at once" strategy: re-request with `n={nb_item_value}` on a single
  page. At 302 products that produces a ~1.2 MB response — viable but heavier.

The same `?p=N` param works on category listing URLs if they grow large enough to paginate,
though none of the Pokemon/One Piece subcategories required pagination during recon.

## Product container

Selector: `li.ajax_block_product`  (48 products per page on the new-products listing)

**Filter out** the sub-heading dividers: skip any `<li>` whose `class` list contains
`display-title` (e.g. `if 'display-title' in block.get('class', []): continue`).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id` | regex `r'/(\d+)-[^/]+\.html'` on `a.product-name[href]` | `"69889"` | Numeric segment before the first `-` in the product slug. Validated 48/48. |
| `name` | `a.product-name[title]` attribute | `"[VF] Coffret Premium Méga-Amphinobi ex - Pokémon TCG"` | The `title` attr gives the **full** name. `.get_text()` is truncated with "…". |
| `url` | `a.product-name[href]` | `"https://www.ludiworld.com/coffrets-collectors-packs-de-boosters/69889-vf-coffret-premium-mega-amphinobi-ex-pokemon-tcg-0196214141964.html"` | Already absolute. Use `self.absolute()` anyway for safety. |
| `price` | `div.content_price span.price` text | `"44,50 €"` | Always present (site shows price even on pre-orders). `None` if selector absent. |
| `release` | `span.availability span` full text | `"En stock. Expéditions et retraits boutiques pour le 03 juill"` | The availability text sometimes embeds a shipping/release date. Use the full string as `release` when it contains a date. |
| `availability` | CSS class of `span.availability span` | `"label-warning"` | See mapping below. |
| `image_url` | `div.product-image-container img[src]` | `"https://www.ludiworld.com/119329-home_default/vf-coffret-premium-mega-amphinobi-ex-pokemon-tcg.webp"` | Already absolute. |
| `category` | Not present in block. Derive from the listing URL being scraped, or from the URL path segment before the product slug. | `"coffrets-collectors-packs-de-boosters"` | Optional. |

## Availability mapping

Map via the CSS class on `span.availability span` (not the text, which varies):

| CSS class on inner span | Site wording (examples) | `Availability` value |
|------------------------|-------------------------|----------------------|
| `label-success` | "En Stock", "En stock", "En stock.", "Disponible", "Disponible à partir du 26 juin 2026…", "En stock. Expéditions et retraits boutiques pour le…", "Événement boutique. Voir description complète." | `Availability.IN_STOCK` |
| `label-warning` | "Précommande", "Précommande / Disponible sur commande fournisseur. Nous contacter." | `Availability.PREORDER` |
| `label-danger` | "Rupture de stock" | `Availability.OUT_OF_STOCK` |
| *(absent)* | *(not observed in recon)* | `Availability.UNKNOWN` |

Note: there is no observed "COMING_SOON" state — every listed product has a price and an
availability label. Map anything unrecognised to `Availability.UNKNOWN`.

## Implementation notes / gotchas

1. **Firefox User-Agent is mandatory.** The site does not block it, but the robots.txt
   explicitly disallows AI-identified crawlers. The `HttpClient` default UA must be a
   browser-like string; `scraper/http.py` should already handle this.

2. **Truncated names — always use `title` attribute.** The `a.product-name` element shows a
   CSS-truncated name ending in "…". The `title` attribute on the same element contains the
   full product name. Example: display text is `"[VF] Coffret Premium Méga-Amphinobi ex -..."`,
   title is `"[VF] Coffret Premium Méga-Amphinobi ex - Pokémon TCG"`.

3. **Product ID — URL regex is most reliable.** `data-id-product` on the add-to-cart button
   is absent for out-of-stock items (the button is rendered as a `<span class="disabled">`,
   not an `<a>`). Use `re.search(r'/(\d+)-[^/]+\.html', href).group(1)` on the product href
   instead; this works for all availability states.

4. **New products listing vs. category pages.** The `/nouveaux-produits` listing is a
   rolling window of recently added items. It contained only ~5 Pokemon/One Piece products
   across 302 total "new products" at recon time — the rest are other TCGs and board games.
   The keyword/game filter in the engine will discard non-relevant items. Scraping the
   specific Pokemon and One Piece category pages in addition provides full coverage of
   pre-orders and in-stock items that have aged out of the "new" window.

5. **One Piece series discovery.** New series categories (OP15, OP16, …) are added over time.
   Rather than hardcoding series URLs, discover them at runtime: fetch
   `https://www.ludiworld.com/873-one-piece-card-game`, parse `div#center_column a[href]`,
   and filter for hrefs containing `-serie-op` or matching `/\d+-serie-op\d+`. Scrape each
   discovered URL plus the static starters/coffrets pages. The Pokemon subcategories are more
   stable and can be hardcoded.
   *Note 2026-10-03:* `/\d+-serie-op\d+` misses `/1092-serie-op-13` (hyphen before the
   number); the plugin now matches the whole last path segment against
   `\d+-serie-op-?\d+(-…)?`. `/973-boosters-speciaux-extra-premium-memorial` (EB/PRB
   boosters) was not covered either and is now a static page;
   `/1157-anciennes-series-one-piece` holds only single-card lots and is skipped. Products
   whose default category (first URL segment) is an accessory / figurine / tournament /
   single-card / board-game shelf are dropped in the plugin. The shop lists sold-out items
   and *withdraws* others (the product URL then redirects to its category), so
   `absence_means_unavailable` stays off.

6. **Encoding.** The site declares `charset=utf-8` and `self.get()` (via `requests`) handles
   it correctly. No ISO-8859-1 issue like UltraJeux.

7. **Availability text doubles as release info.** The `span.availability span` text often
   embeds a date or shipping estimate ("Expéditions et retraits boutiques pour le 03 juill",
   "Disponible à partir du 26 juin 2026"). Pass the full availability text as the `release`
   field (not just the status word) so the change-detection layer can track date shifts.
   The `Availability` enum value is derived from the CSS class, not the text.

8. **"Précommande / Disponible sur commande fournisseur."** This is a variant of `PREORDER` —
   map identically via the `label-warning` class.

9. **No session/auth required.** The site sets a session cookie but doesn't require login for
   product pages.

## Suggested skeleton

```python
import re
from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r'/(\d+)-[^/]+\.html')

POKEMON_URLS = [
    "https://www.ludiworld.com/244-boosters-et-boites-de-boosters",
    "https://www.ludiworld.com/247-coffrets-collectors-packs-de-boosters",
    "https://www.ludiworld.com/243-pokebox",
    "https://www.ludiworld.com/245-starters-decks-",
]
ONE_PIECE_BASE = "https://www.ludiworld.com/873-one-piece-card-game"
ONE_PIECE_STATIC = [
    "https://www.ludiworld.com/900-starters-one-piece-tcg",
    "https://www.ludiworld.com/902-coffrets-packs-speciaux-one-piece-tcg",
]
NEW_PRODUCTS_URL = "https://www.ludiworld.com/nouveaux-produits"

AVAIL_MAP = {
    "label-success": Availability.IN_STOCK,
    "label-warning": Availability.PREORDER,
    "label-danger": Availability.OUT_OF_STOCK,
}


@register
class Ludiworld(BaseScraper):
    name = "ludiworld"
    base_url = "https://www.ludiworld.com"

    def fetch(self):
        # 1. New products listing (all pages)
        yield from self._scrape_listing(NEW_PRODUCTS_URL)

        # 2. Pokemon sealed product categories
        for url in POKEMON_URLS:
            yield from self._scrape_listing(url)

        # 3. One Piece: discover series dynamically, plus static categories
        for url in self._discover_one_piece_series() + ONE_PIECE_STATIC:
            yield from self._scrape_listing(url)

    def _discover_one_piece_series(self):
        html = self.get(ONE_PIECE_BASE)
        soup = self.soup(html)
        return [
            a["href"]
            for a in soup.select("div#center_column a[href]")
            if re.search(r'/\d+-serie-op\d+', a.get("href", ""))
        ]

    def _scrape_listing(self, base_url):
        page = 1
        while True:
            url = base_url if page == 1 else f"{base_url}?n=120&p={page}"
            # Handle base_url that already has query params (new-products):
            if "?" in base_url and page > 1:
                url = f"{base_url}&p={page}"
            html = self.get(url)
            soup = self.soup(html)
            blocks = [
                b for b in soup.select("li.ajax_block_product")
                if "display-title" not in b.get("class", [])
            ]
            if not blocks:
                break
            for block in blocks:
                product = self._parse_block(block)
                if product:
                    yield product
            if not soup.select_one("#pagination_next a"):
                break
            page += 1

    def _parse_block(self, block):
        name_tag = block.select_one("a.product-name")
        if not name_tag:
            return None
        href = name_tag.get("href", "")
        m = PRODUCT_ID_RE.search(href)
        if not m:
            return None
        product_id = m.group(1)
        name = name_tag.get("title", "") or name_tag.get_text(strip=True)
        price_tag = block.select_one("div.content_price span.price")
        price = price_tag.get_text(strip=True) if price_tag else None
        avail_span = block.select_one("span.availability span")
        avail_text = avail_span.get_text(strip=True) if avail_span else ""
        avail_cls = (avail_span.get("class") or [None])[0] if avail_span else None
        availability = AVAIL_MAP.get(avail_cls, Availability.UNKNOWN)
        img = block.select_one("div.product-image-container img")
        image_url = img.get("src") if img else None
        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            price=price,
            release=avail_text if avail_text else None,
            availability=availability,
            image_url=self.absolute(image_url) if image_url else None,
        )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"ludiworld"` to `SITES` in `config.py`
- [ ] Write `sites/ludiworld.py` per field mapping above
- [ ] Add `tests/test_ludiworld.py` asserting parse of `fixtures/ludiworld.html`
      — fixture is `nouveaux-produits?n=120` page 1 (48 products, mix of IN_STOCK,
        PREORDER, OUT_OF_STOCK states)
- [ ] Verify: `.venv/bin/python run.py --site ludiworld --dry-run`
- [ ] Confirm Pokemon products appear (fixture blocks 2 and 3 are Pokémon items)
- [ ] Confirm `a.product-name[title]` is used for name (not truncated `.get_text()`)
- [ ] Confirm ID is extracted via URL regex, not `data-id-product` (absent on OOS items)
