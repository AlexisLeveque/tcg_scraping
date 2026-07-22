# Site spec: displayz

- **Base URL:** https://displayz.com
- **Listing URL(s):**
  - `https://displayz.com/6-display-pok%C3%A9mon?resultsPerPage=300` (Display Pokémon — 11 products)
  - `https://displayz.com/12-coffret-pok%C3%A9mon?resultsPerPage=300` (Coffret Pokémon / ETB / UPC — 13 products)
  - `https://displayz.com/13-international?resultsPerPage=300` (Displays japonais — 6 products)
  - ~~`https://displayz.com/10-protections?resultsPerPage=300`~~ (Protections/accessoires — 6 products).
    **Not scraped:** pure accessories (sleeves, toploaders, plexi cases), not sealed card
    product, so it would cost a request per run on items this project never alerts on.
- **Rendering:** server-rendered HTML (PrestaShop 1.7-family + Elementor "Creative Elements"
  theme; every product is fully present in the raw HTML, no XHR/JSON needed).
- **robots.txt / rate limits:** Standard PrestaShop-generated `robots.txt`. It disallows
  crawling of `/*?n=` (a *different*, non-functional query param — see Pagination) but does
  **not** disallow `?resultsPerPage=` or the category paths themselves. No `Crawl-delay`
  directive. This is a small boutique (~36 products total across all 4 categories); be
  gentle regardless — the shared HTTP client's built-in throttle is sufficient.
- **Games covered & how distinguished:** Pokémon-only shop. All 4 categories are Pokémon
  sealed product or Pokémon-tagged accessories; there is **no One Piece TCG inventory**
  (a site search for "one piece" only turns up two generic multi-game sleeve/toploader
  accessory listings that mention "Pokémon One Piece Magic etc." in their name — not
  actual One Piece TCG product). Set `game_hint = Game.POKEMON` on the scraper class so
  every product defaults to Pokémon regardless of name/category wording.

## Pagination
Each category page is server-rendered with a default page size of **12** and real
pagination via `?page=N` (confirmed: `12-coffret-pokémon` with 13 products shows
"Affichage 1-12 de 13 article(s)" and a `?page=2` link on the default request).

**However, the PrestaShop controller also honours `?resultsPerPage=N`, which this theme's
markup does not expose as a visible selector but the backend still applies.** Verified
against `12-coffret-pokémon` (13 products):

| Param tried | Result |
|---|---|
| `?n=50` / `?n=100&page=1` | ignored — still 12/13 (default page size, `?n=` is not the right param on this install) |
| `?selected_pagination=50` | ignored — still 12/13 |
| `?resultsPerPage=50` / `=100` / `=300` / `=1000` | **all 13 returned on one page** |

So `?resultsPerPage=300` (or any value ≥ the largest category's product count) reliably
returns the **entire category in a single request** — no `?page=N` loop needed in
practice. No hard cap was found below 1000 (the biggest category tested is only 13
products, so this is not a proof of a server-side ceiling — just that none of 50/100/300/1000
truncated it).

**Stop condition / safety net:** after parsing, compare the number of parsed product
blocks against the "Affichage X-Y de **Z** article(s)" (or "Il y a **Z** produits.") count
in the page. If parsed count < Z (catalogue outgrew the `resultsPerPage` value used, or a
future site update changes the cap), fall back to following `?page=2`, `?page=3`, … until
a page returns no product blocks. This is a defensive fallback, not the expected path.

## Request budget
- **Listings to fetch per run:** the 4 top-level category pages (`6-display-pokémon`,
  `12-coffret-pokémon`, `13-international`, `10-protections`) — confirmed via
  `/plan-site` (HTML sitemap) to be the **complete category list** (the 5th entry,
  `2-accueil`, is the root/home category and not a product listing).
- **Max page size used:** `?resultsPerPage=300` (comfortably above the current largest
  category, 13 products; cheap headroom for catalogue growth without needing pagination).
- **Estimated requests per run:** **4** — one request per category, each returning its
  full product set in a single page (13 + 11 + 6 + 6 = 36 products total, well under the
  300 cap). No per-product detail-page requests are needed: availability, price and stock
  state are all derivable from the listing page alone (see Availability mapping).
- **Redundant listings dropped:**
  - `/nouveaux-produits` (PrestaShop's "new products" feed) — checked, returns only 2
    products (PrestaShop's own last-N-days window), a strict subset of what the 4 category
    pages already cover. Not worth an extra request.
  - Product **detail pages** — not fetched at all. Everything needed (price, préco tag,
    "Rupture de stock" badge) is already on the category card; hitting 36 individual
    product pages every 5 minutes would be the opposite of lean.
  - No search/keyword endpoint is used — the 4 categories are exhaustive already.
- **Dedup note:** category listing hrefs here are enumerated once from a static class
  attribute (`article[data-id-product]`), not discovered dynamically from mixed
  image/title links, so no href-dedup step is needed. (If a future revision adds
  discovery of category URLs from a nav page, remember that nav menus render each
  category link twice — once under the desktop menu, once under mobile — so dedupe with
  `list(dict.fromkeys(urls))`.)

## Product container
Selector: `article.elementor-section-wrap[data-id-product]`
(equivalently `article[data-id-product]`) — 13 products in `fixtures/displayz.html`
(the `12-coffret-pokémon?resultsPerPage=300` fixture); 11 in `fixtures/displayz_cat6.html`;
6 in `fixtures/displayz_cat13.html`; 6 in `fixtures/displayz_cat10.html`.

Each category page's total-count text (`Affichage 1-N de N article(s)` /
`Il y a N produits.`) matches the block count exactly in every fixture — no hidden
cross-sell/"similar products" blocks reuse this selector on these listing pages.

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `article[data-id-product]` attribute | `"294"` | Direct PrestaShop product id — stable, no regex needed. |
| name          | `h3.ce-product-name a` (or `.ce-product-name a`) text | `"[Préco]ETB POKÉMON 30 ANS CELEBRATIONS Neuf scellé vérifié"` | |
| url           | `.ce-product-name a` (or `.ce-product-image a`) `href` | `"https://displayz.com/294--préco-etb-pokémon-30-ans-celebrations-neuf-scellé-vérifié.html"` | Already absolute; `self.absolute()` is a safe no-op. |
| price         | `div.ce-product-price` → direct child `<span>` that is **not** `.screen-reader-text` | `"149,90 €"` | The div's first span is a visually-hidden `"Prix:"` label — skip it, take the sibling span. No no-price listing was found on this site (every product carries a numeric price, even announced-but-not-orderable pre-orders). |
| release       | — (not present on listing cards) | `None` | A release date appears only in the product-detail description HTML (e.g. "Date de sortie officielle: 06 Novembre 2026"), which would cost one extra request per product — not scraped; leave `release=None`. |
| availability  | derived from préco-tag + stock badge (see below) | `PREORDER` | |
| image_url     | `img` inside `.ce-product-image`, `src` attribute | `"https://displayz.com/794-product_main_2x/-préco-etb-pokémon-30-ans-celebrations-neuf-scellé-vérifié.jpg"` | |
| category      | **do not use** `.ce-product-meta__value` | `"Accueil"` (always) | Every product's *default* PrestaShop category is the root ("Accueil") regardless of which category page it's listed under — this field is useless for game/type detection. Instead, hardcode a label per listing URL scraped and pass it into `_parse_block`. **The label must carry the game (+ the language for imports) and NOTHING else** — the core appends it to the name for the keyword gate *and* for deal typing, so a product-type word in the label (`display`, `presentoir`, `etb`, `dresseur`, `upc`, `ultra premium`) types every product in that listing as that type. Hence `"Pokémon"` / `"Pokémon Japonais"`, not `"Display Pokémon"`. |

## Availability mapping

The listing card carries exactly two independent signals per product:
1. **Préco tag** — the *current* product **name** contains `"préco"` (accent-insensitive:
   `"[Préco]"`, `"(Préco)"`, `"Préco "`…) → this item is being sold as a pre-order right now.
   ⚠️ **Do not use the URL slug for this check** — PrestaShop never rewrites a product's
   URL slug after the product graduates out of pre-order, so many slugs still contain
   `préco`/`précommande` for products whose *current* name and stock state show they are
   now ordinary in-stock/out-of-stock items (e.g. product 259,
   `.../259--préco-etb-pokémon-me2-flammes-fantasmagoriques.html`, has no `[Préco]` in its
   displayed name any more). The **name** is the live signal; the URL is historical.
2. **Stock badge** — presence of `div.ce-product-badge-out` (text "Rupture de stock") on
   the card = **not orderable right now**; its absence = orderable right now. Verified
   against product-detail pages: when the badge is present, the add-to-cart button is
   `aria-disabled="true"` and the embedded product JSON says
   `"availability":"unavailable"` / `schema.org/OutOfStock`; when absent, the button is
   enabled and the JSON says `schema.org/InStock`.

Combine the two:

- Préco tag present + `ce-product-badge-out` present -> `Availability.COMING_SOON`
  (pre-order **announced but not orderable yet** — e.g. id 296 "[Préco]UPC Coffret Ultra
  Premium POKÉMON 30 ANS CELEBRATIONS Journée MENTALI", price shown `349,90 €`, badge
  "Rupture de stock", add-to-cart disabled, release date in the description is months out)
- Préco tag present + no badge -> `Availability.PREORDER` (pre-order **open, orderable
  now** — e.g. id 294 "[Préco]ETB POKÉMON 30 ANS CELEBRATIONS...", price `149,90 €`, no
  badge, add-to-cart enabled)
- No préco tag + `ce-product-badge-out` present -> `Availability.OUT_OF_STOCK` (previously
  released item, currently sold out — e.g. id 259 "ETB POKÉMON ME2 FLAMMES
  FANTASMAGORIQUES")
- No préco tag + no badge -> `Availability.IN_STOCK` (e.g. id 245 "ETB Pokémon M1
  MÉGA-ÉVOLUTION LUCARIO Coffret dresseur d'élite")

**Orderability signal (state which field decides it):** `div.ce-product-badge-out`
presence/absence on the listing card (mirrors the product-detail page's add-to-cart
`aria-disabled` attribute and its embedded JSON `"availability"` field — no extra
request is needed to read this off the listing page).

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A pre-order
> that's merely announced (shown out of stock / `available:false` / no "add to cart") is
> `COMING_SOON`, **not** `PREORDER` — even when it already has a price and a `[Préco]` tag
> (id 296 above has both a price and the tag, and is still `COMING_SOON` because the
> badge says it's not orderable). The engine fires the "Précommande ouverte"
> (`PREORDER_OPEN`) alert **only** on the `COMING_SOON → PREORDER` transition (see
> `scraper/diff.py`); classifying a pending pre-order as `PREORDER` up front means its
> value never changes when it truly opens, so no event fires and the owner is never told.

## Implementation notes / gotchas
- **The product URL slug is historical, not live** — see the Availability section above.
  Use the current displayed **name** for the préco-tag check, never the URL.
- **`category` from `.ce-product-meta__value` is always "Accueil"** — every product's
  PrestaShop default category is the root, so this field carries no game/type signal.
  Hardcode the category label per listing URL instead (see field mapping above).
- **The shop stamps its own brand into some product names** ("Mystery box 2026 Displayz").
  `"displayz"` *contains* `"display"`, so the brand alone makes `deal_alert` type the
  product as a sealed display and `deals` hand it the 36-booster display default. Strip
  the standalone brand token from the name before yielding the Product.
- **Accented text / encoding:** the page is served as UTF-8 (`charset=utf-8` in the
  `Content-Type` header) — no ISO-8859-1 gotcha like UltraJeux. When reading a saved
  fixture from disk in tests, `read_text(encoding="utf-8")` or letting BeautifulSoup sniff
  bytes both work; the URLs and names contain accented characters (`é`, `É`) that must
  round-trip correctly.
- **`resultsPerPage` is undocumented in this theme's markup** (no visible page-size
  selector) but the backend honours it — verified empirically (see Pagination). If a
  future PrestaShop/theme upgrade removes support for it, the fallback is the standard
  `?page=N` loop the theme *does* render links for.
- One product (`77`, "Mystery box 2026 Displayz") has no `[Préco]`/game wording in its
  name but is a legitimate Pokémon mystery-box product on the Display Pokémon category
  page — the central `KEYWORDS`/game-detection filter may miss it by name alone; the
  `game_hint = Game.POKEMON` class attribute on this scraper covers it regardless of
  keyword match on the name.
- No JSON-LD `Product` block was needed/used for any field — plain CSS selectors on the
  listing card are sufficient and cheaper to parse than the full product-detail JSON.

## Suggested skeleton
```python
from __future__ import annotations

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register


@register
class Displayz(BaseScraper):
    name = "displayz"
    base_url = "https://displayz.com"
    game_hint = Game.POKEMON

    # (url, category label). The label carries game + language ONLY — never a
    # product type, which would mis-type every product in the listing.
    _listings = [
        ("https://displayz.com/6-display-pok%C3%A9mon?resultsPerPage=300", "Pokémon"),
        ("https://displayz.com/12-coffret-pok%C3%A9mon?resultsPerPage=300", "Pokémon"),
        # Label carries game+type: the JP displays are named by set code only, so a
        # bare "International" drops all 6 at the keyword gate, and "Japonais" is what
        # keeps them out of the French-only curated deal channels.
        ("https://displayz.com/13-international?resultsPerPage=300", "Pokémon Japonais"),
    ]

    def fetch(self) -> Iterable[Product]:
        for url, category in self._listings:
            yield from self._scrape_listing(url, category)

    def _scrape_listing(self, url: str, category: str) -> Iterable[Product]:
        html = self.get(url)
        soup = self.soup(html)
        blocks = soup.select("article.elementor-section-wrap[data-id-product]")
        for block in blocks:
            product = self._parse_block(block, category)
            if product is not None:
                yield product
        # Defensive fallback only: compare parsed count against the page's own
        # "Affichage X-Y de Z article(s)" total and follow ?page=2.. if Z > len(blocks).

    def _parse_block(self, block, category: str) -> Product | None:
        pid = block.get("data-id-product")
        name_tag = block.select_one("h3.ce-product-name a")
        if not pid or not name_tag:
            return None
        name = name_tag.get_text(strip=True)
        url = name_tag["href"]  # already absolute on this site

        price_div = block.select_one("div.ce-product-price")
        price = None
        if price_div:
            for span in price_div.find_all("span", recursive=False):
                if "screen-reader-text" not in (span.get("class") or []):
                    price = span.get_text(strip=True)
                    break

        img = block.select_one(".ce-product-image img")
        image_url = img.get("src") if img else None

        is_preco = "préco" in name.lower() or "preco" in _strip_accents(name.lower())
        is_out = block.select_one(".ce-product-badge-out") is not None
        if is_preco:
            availability = Availability.COMING_SOON if is_out else Availability.PREORDER
        else:
            availability = Availability.OUT_OF_STOCK if is_out else Availability.IN_STOCK

        return Product(
            id=pid,
            name=name,
            url=self.absolute(url),
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
            category=category,
        )
```
(`_strip_accents` — a small accent-folding helper, e.g. via `unicodedata.normalize`, so
the préco check also matches an unaccented `"preco"`/`"precommande"` spelling if it ever
appears; not strictly required by the fixtures seen, but cheap insurance.)

## Ready-to-go checklist for the implementation agent
- [ ] Add "displayz" to SITES in config.py
- [ ] Write sites/displayz.py per field mapping above
- [ ] Add tests/test_displayz.py asserting parse of fixtures/displayz.html (and ideally
      fixtures/displayz_cat6.html / _cat10.html / _cat13.html for the other categories)
- [ ] Verify: `.venv/bin/python run.py --site displayz --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON,
      open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count matches the Request budget (4 requests: one per
      category, `resultsPerPage=300`, no per-product detail-page fetches, no duplicate
      listings)
