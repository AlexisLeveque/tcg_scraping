# Site spec: philibert

- **Base URL:** `https://www.philibertnet.com`
- **Listing URL(s):**
  - `https://www.philibertnet.com/fr/212-pokemon?p=N` — Pokémon parent category (100 products, 3 pages @ 48/page). Primary source for **all** Pokémon TCG products (in stock, coming-soon and open pre-orders).
  - `https://www.philibertnet.com/fr/15860-one-piece-le-jeu-de-cartes?p=N` — One Piece parent category (17 products, 1 page). Primary source for **all** One Piece TCG products.
- **Rendering:** server-rendered HTML (PrestaShop). Product name/price/badges are present verbatim in the raw `curl` response — no JS execution needed, no JSON API found (PrestaShop exposes only a `BreadcrumbList` + `Product` `application/ld+json` block **per product detail page**, not per listing — not useful for the listing scrape; see gotcha 6).
- **robots.txt / rate limits:** Standard PrestaShop-generated `robots.txt` (`Sitemap: https://www.philibertnet.com/sitemaps/sitemap_1.xml`). Disallows query-string variants (`?orderby=`, `?orderway=`, `?tag=`, `?id_currency=`, `?search_query=`, `?back=`, `?n=`) and controller/account/cart/checkout paths — none of which we touch. Plain category paths with `?p=N` are **not** disallowed. No explicit crawl-delay for `User-agent: *`. **Note:** the site sits behind Akamai Bot Manager (`_abck` / `bm_sz` cookies observed on every response) — see gotcha 1 for the operational risk this implies.
- **Games covered & how distinguished:** each listing URL is a single-game parent category, so the scraper should set `game_hint` per fetch loop (`Game.POKEMON` for `212-pokemon`, `Game.ONE_PIECE` for `15860-one-piece-le-jeu-de-cartes`). No cross-game listing is used, so no keyword ambiguity. (Sibling per-language subcategories exist — e.g. `10296-pokemon-fr`, `17214-one-piece-le-jeu-de-cartes`, `17215-one-piece-card-game` — but recon confirmed the parent category is a **strict superset** of its subcategories; see Request budget.)

## Pagination

PrestaShop category pagination: `GET /fr/<id>-<slug>?p=N` (`N` starting at 1). Page size is a fixed **48 products/page** — confirmed the theme has no `?n=` page-size selector in the rendered HTML, and passing `?n=200` manually was tested and had **no effect** (still 48 products returned; `?n=` is also explicitly disallowed in `robots.txt` for crawling anyway).

- **Stop condition:** the product-card block list on the page is empty (`soup.select("div.product-card")` returns `[]`). Confirmed empirically:
  - `212-pokemon`: p=1 → 48, p=2 → 48, p=3 → 4, p=4 → 0 (3 pages, 100 products total, matches the page's own `total-products` counter).
  - `15860-one-piece-le-jeu-de-cartes`: p=1 → 17, p=2 → 0 (1 page total).
  - A secondary/confirming signal also exists: `a.paginator-item__next` carries `aria-disabled="true"` on the last page (absent on non-last pages) — either check works; the empty-blocks check is simpler and is what the skeleton below uses (same convention as `ultrajeux`/`outpost`).

## Request budget

- **Listings to fetch per run:** 2 parent categories — `212-pokemon` (3 pages) and `15860-one-piece-le-jeu-de-cartes` (1 page). This is the minimal covering set for full Pokémon + One Piece coverage (in-stock, coming-soon, and open-pre-order items all live in the same parent category — see Availability mapping).
- **Max page size used:** 48/page — this is the theme's **fixed** page size; no larger size is honored (`?n=200` tested, ignored) and `?n=` is disallowed by `robots.txt` besides. Nothing to tune here; just paginate.
- **Estimated requests per run:** **4** = 3 (`212-pokemon`, 100 items ÷ 48/page) + 1 (`15860-one-piece-le-jeu-de-cartes`, 17 items, 1 page). No discovery request needed — both category URLs are static and hand-picked from the (one-time, recon-only) homepage nav inspection; hardcode them in the scraper, don't rediscover every run.
- **Redundant listings dropped:**
  - `10296-pokemon-fr` (7 products) — verified a **strict subset** of `212-pokemon`'s 100 products across all 3 pages (`comm -23` diff empty). Dropped, adds zero unique coverage.
  - `17214-one-piece-le-jeu-de-cartes` (4 products, French-language SKUs) and `17215-one-piece-card-game` (7 products, JP/EN import SKUs) — their **union** (11 ids) is a strict subset of the parent `15860` category's 17 products; the parent has 6 additional directly-assigned products (ids `155647`, `162819`, `163430`, `168529`, `168537`, `172769`) that neither child subcategory lists. Scraping the two children *instead of* the parent would therefore **lose** 6 products, and scraping them *in addition to* the parent would be 2 fully redundant requests. Only the parent `15860` is fetched.
  - No dedicated "nouveautés" / "précommandes" cross-game hub page was used — pre-order items (both `COMING_SOON` and open `PREORDER`) already live directly inside the two parent categories fetched (see Availability mapping), so no extra listing is needed to catch them.
- **Dedup note:** both listing URLs are **hardcoded** (not discovered from a nav/menu page at runtime), so no href-dedup step is needed in this scraper.

## Product container

Selector: `div.product-card` — 48 products on `212-pokemon` p=1/p=2, 4 on p=3 (100 total, matches the page's own `total-products` counter); 17 on `15860-one-piece-le-jeu-de-cartes` p=1 (matches its `total-products` counter). No non-product blocks matched this selector in any fixture (counts line up exactly with each page's stated total).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `block["data-pid"]` | `"177323"` | PrestaShop's internal numeric product id — stable, unique site-wide. Also present as the leading numeric segment of the URL slug (`/fr/pokemon/177323-...html`) as a fallback/cross-check via `re.search(r"/(\d+)-", href)` — both gave identical values in every sample checked. |
| `name`        | `block.select_one("p.product-card__content-title a.product-card__title").get_text(strip=True)` | `"Pokémon ME05 Nuit Noire - Coffret Dresseur d'Élite"` | |
| `url`         | same `<a>`, `href` attr, via `self.absolute(href)` | `"https://www.philibertnet.com/fr/pokemon/177323-pokemon-coffret-dresseur-d-elite-me05-nuit-noire-2100001360948.html"` | |
| `price`       | `block.select_one("p.product-card__price")` (NOT `.product-card__price--old`) | `"219,95€"` | `None` when no `.product-card__price` element is present — this is the wording-free "no price yet" case (announced/coming-soon products show no price at all). Discounted items have **both** `.product-card__price` (current, after-discount) and `.product-card__price--old` (struck-through original) — always read `.product-card__price` (BeautifulSoup class-token matching means `--old` never falsely matches the plain selector; verified: item with `2,97€`/`5,95€` old price returned `"2,97€"`). |
| `release`     | `block.select_one(".badge.bg-badge-comingsoon.badge-bottom .badge-label, .badge.bg-badge-preorder.badge-bottom .badge-label")` | `"DISPO : Juillet"`, `"DISPO : mi Juillet"`, `"DISPO : 18 Juillet 2026"` | Free-form French text, not a parseable date — store as-is like other sites' raw release text. `None` for regular in-stock items (no such badge). |
| `availability`| derived — see Availability mapping below | `Availability.COMING_SOON` | |
| `image_url`   | `block.select_one(".product-card__thumbs img.product-card__thumb")["src"]` (first `<img>`; a second `.product-card__thumb--over` hover-swap image also exists and must be skipped — the plain selector picks the first match, which is correct) | `"https://cdn1.philibertnet.com/864892-large_default/pokemon-coffret-dresseur-d-elite-me05-nuit-noire-2100001360948.jpg"` | Already absolute (CDN URL) — `self.absolute()` is a harmless no-op if applied. |
| `category`    | static string per listing (`"Pokémon"` / `"One Piece"`), matching `game_hint` | `"Pokémon"` | The page's own `data-datalayer-event` JSON attribute has `item_category2`/`item_category3`, but they describe listing/breadcrumb context ("Précommandes", "Tout le catalogue") rather than the game, and are inconsistent between the two categories (One Piece's `item_category2` is always `"Tout le catalogue"`, never "One Piece") — not reliable for `category`. A static per-listing string is simpler and correct since each URL is single-game. |

Validated against `fixtures/philibert.html` (Pokémon p=1, 48 products), `fixtures/philibert_pokemon_p2.html` (p=2, 48), `fixtures/philibert_pokemon_p3.html` (p=3, 4), and `fixtures/philibert_one_piece.html` (One Piece p=1, 17) — see sample extraction in Implementation notes gotcha 5.

## Availability mapping

The **status badge** (top-left position on the product thumbnail) and **stock label** (below the price row) are the two authoritative signals — read the exact CSS class, not badge position/text alone (see gotcha 2, sale badges share the same positions).

- `.badge.bg-badge-comingsoon` present (badge-label text **"À venir"**) → `Availability.COMING_SOON` — announced, **no price shown at all**. This is the pending pre-order state.
- `.badge.bg-badge-preorder` present (badge-label text **"Précommande"**) → `Availability.PREORDER` — pre-order **open**, has a real price (e.g. `"219,95€"`). This is the orderable pre-order state.
- `.stock-label.out-of-stock` present (visible text **"Indisponible"**) → `Availability.OUT_OF_STOCK` — released product currently out of stock (has a price in the sample seen, but no add-to-cart availability).
- None of the above, and a real `.product-card__price` is present → `Availability.IN_STOCK`.
- *Note 2026-10-03 (live, 6 requests):* the "Indisponible" label is the exception, not
  the rule. The full catalogue that day was 172 products with **zero** out of stock;
  sold-out products are removed from the listings, and their product URLs redirect to
  a category listing (checked on 177323 ETB ME05 and 163428 OP13 display, both carried
  as orderable in state). The scraper therefore sets `absence_means_unavailable`, and
  `fetch()` now raises on an empty page, a missing paginator or the page cap instead of
  ending the listing early (so the line 18 "empty-blocks check" is no longer the stop
  condition — the disabled next link is).
- **Edge case (rare, 1/117 in the samples):** no price, no comingsoon/preorder badge, no out-of-stock label — a product whose card renders with nothing to go on (spot-checked: its own product-detail-page JSON-LD *did* have a price, `29.95€`, so this looks like a listing-page rendering quirk, not a genuinely un-priced product). Map to `Availability.UNKNOWN` (the `Product` model's own default) rather than guessing `IN_STOCK` — do not silently assume purchasable.

**Orderability signal (state which field decides it):** the badge's CSS class — `bg-badge-comingsoon` vs `bg-badge-preorder` — is the exact boolean-like signal that flips pending → open. There is no separate `available`/stock boolean exposed in the listing markup (no Shopify-style API here); the badge class **is** the signal PrestaShop's own template uses to decide "show add-to-cart" vs "show notify-me", so it is authoritative.

```python
@staticmethod
def _availability(block) -> Availability:
    if block.select_one(".badge.bg-badge-comingsoon"):
        return Availability.COMING_SOON
    if block.select_one(".badge.bg-badge-preorder"):
        return Availability.PREORDER
    if block.select_one(".stock-label.out-of-stock"):
        return Availability.OUT_OF_STOCK
    if block.select_one("p.product-card__price"):
        return Availability.IN_STOCK
    return Availability.UNKNOWN
```

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A pre-order that's merely announced ("À venir" badge, no price) is `COMING_SOON`, **not** `PREORDER` — even though both states share the same `item_category3: "Précommandes"` datalayer tag. The engine fires `PREORDER_OPEN` only on the `COMING_SOON → PREORDER` transition (see `scraper/diff.py`); collapsing both badge states into `PREORDER` up front means that transition never happens and the "it's orderable now" alert never fires. Verified on the fixture: of the 4 pre-order-tagged Pokémon products in `fixtures/philibert.html`, 3 show `"À venir"` + no price (→ COMING_SOON) and 1 shows `"Précommande"` + `"219,95€"` (→ PREORDER) — the site itself visibly distinguishes these two states, use both.

## Implementation notes / gotchas

1. **Akamai Bot Manager is present** (`_abck` and `bm_sz` cookies on every response, `SERVERID` cookie). All recon requests (≈10, spread over category pages 1–3 and both games) returned clean `200` HTML with no CAPTCHA/challenge page, using a plain `requests`-style GET with a Firefox UA and no cookie jar — so a stateless `requests` session works today. This is nonetheless a **risk to flag**: Akamai bot detection can tighten over time (fingerprinting, rate-based blocking) in ways a single-snapshot recon can't predict. If `run.py --site philibert` starts seeing `403`s or non-product HTML, that's the likely cause — no fix is available within the `requests`-only framework short of slowing down further or adding a real browser fingerprint/cookie jar.
2. **Sale/discount badges share the same CSS *position* classes as availability badges — select by exact background class, not position.** `bg-badge-sale` ("Soldes" / "2ème démarque : -50%") can appear in the same `badge-top-left`/`badge-bottom` slots as `bg-badge-comingsoon`/`bg-badge-preorder`. Always match the specific `bg-badge-comingsoon`/`bg-badge-preorder`/`bg-badge-redprice`/`bg-badge-sale` class, never `.badge-top-left`/`.badge-bottom` alone, or a discounted in-stock item will be misread as a coming-soon one.
3. **`.product-card__price--old` vs `.product-card__price`.** On sale items both exist in the same `.product-card__prices` wrapper; the struck-through original is `.product-card__price--old`. `block.select_one("p.product-card__price")` correctly returns only the current/effective price because BeautifulSoup class-token matching treats `product-card__price` and `product-card__price--old` as distinct tokens (confirmed: a `2,97€`/`5,95€` old price pair returned `"2,97€"`, not the old price).
4. **Parent category ≠ union of its subcategories.** `212-pokemon`'s subcategory `10296-pokemon-fr` is a full subset (safe to ignore), but One Piece's `15860` parent has 6 directly-assigned products that are in **neither** of its two subcategories (`17214`, `17215`). Always scrape the **parent** category URL, never assume subcategories are sufficient or that parent = subcategory-union.
5. **Selectors validated with real extracted values** against all 4 saved fixtures (`.venv/bin/python3` + BeautifulSoup, ad hoc during recon): 48/48/4/17 blocks respectively (matches each page's own `total-products` counter); sample id/name/price/badge/image extraction shown correct for both games, both pre-order sub-states, a discounted item, and the single observed out-of-stock item (One Piece "Deck de Démarrage", `.stock-label.out-of-stock` → "Indisponible").
6. **No listing-level JSON API.** `application/ld+json` (`schema.org/Product`) exists only on individual **product detail pages**, not on category listing pages — fetching it for every product would multiply requests by ~100 and defeat the whole point of a lean per-run budget. The listing page's inline `data-datalayer-event` attribute (one small JSON blob per product-card `div`) is the closest thing to structured data at listing-scrape time, and is only used here for `id` cross-checking during recon — not required by the scraper (the `data-pid` attribute already gives the id directly, no JSON parsing needed).
7. **Encoding.** Response `Content-Type: text/html; charset=UTF-8` confirmed via headers; `self.get()` / `requests` decodes this correctly with no special handling needed (unlike UltraJeux's ISO-8859-1).
8. **French-only URLs used.** Both listing URLs are the `/fr/` locale (site defaults to French for a France-based retailer); an `/en/` locale mirror exists (seen in `hreflang`/lang-switcher links) but was not explored — not needed, `/fr/` gives full product coverage and French wording is consistent with the rest of the project (UI/notifications are French per project convention).

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"/(\d+)-")


@register
class Philibert(BaseScraper):
    name = "philibert"
    base_url = "https://www.philibertnet.com"

    # (category path, game, static category label) — both are parent categories,
    # confirmed supersets of their respective subcategories (see spec).
    _listings = [
        ("/fr/212-pokemon", Game.POKEMON, "Pokémon"),
        ("/fr/15860-one-piece-le-jeu-de-cartes", Game.ONE_PIECE, "One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        for path, game, category in self._listings:
            yield from self._scrape_listing(path, game, category)

    def _scrape_listing(self, path: str, game: Game, category: str) -> Iterable[Product]:
        page = 1
        while True:
            html = self.get(f"{self.base_url}{path}?p={page}")
            soup = self.soup(html)
            blocks = soup.select("div.product-card")
            if not blocks:
                break
            for block in blocks:
                product = self._parse_block(block, game, category)
                if product is not None:
                    yield product
            page += 1

    def _parse_block(self, block, game: Game, category: str) -> Product | None:
        title_tag = block.select_one("p.product-card__content-title a.product-card__title")
        if not title_tag:
            return None
        href = title_tag.get("href", "")
        product_id = block.get("data-pid") or self._extract_id(href)
        if not product_id:
            return None

        name = title_tag.get_text(strip=True)

        price_tag = block.select_one("p.product-card__price")
        price = price_tag.get_text(strip=True) if price_tag else None

        release_tag = block.select_one(
            ".badge.bg-badge-comingsoon.badge-bottom .badge-label, "
            ".badge.bg-badge-preorder.badge-bottom .badge-label"
        )
        release = release_tag.get_text(strip=True) if release_tag else None

        img_tag = block.select_one(".product-card__thumbs img.product-card__thumb")
        image_url = self.absolute(img_tag["src"]) if img_tag and img_tag.get("src") else None

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(href),
            game=game,
            category=category,
            price=price,
            release=release,
            availability=self._availability(block),
            image_url=image_url,
        )

    @staticmethod
    def _extract_id(href: str) -> str | None:
        m = PRODUCT_ID_RE.search(href)
        return m.group(1) if m else None

    @staticmethod
    def _availability(block) -> Availability:
        if block.select_one(".badge.bg-badge-comingsoon"):
            return Availability.COMING_SOON
        if block.select_one(".badge.bg-badge-preorder"):
            return Availability.PREORDER
        if block.select_one(".stock-label.out-of-stock"):
            return Availability.OUT_OF_STOCK
        if block.select_one("p.product-card__price"):
            return Availability.IN_STOCK
        return Availability.UNKNOWN
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"philibert"` to `SITES` in `config.py`
- [ ] Write `sites/philibert.py` per the field mapping and skeleton above
- [ ] Add `tests/test_philibert.py` asserting parse of `fixtures/philibert.html` (Pokémon p=1, 48 products), `fixtures/philibert_pokemon_p2.html` (p=2, 48), `fixtures/philibert_pokemon_p3.html` (p=3, 4, last page), and `fixtures/philibert_one_piece.html` (One Piece p=1, 17 products, includes the one observed `OUT_OF_STOCK` item) — read as UTF-8 text (`read_text()` is fine here, unlike UltraJeux's ISO-8859-1 fixture)
- [ ] Verify: `.venv/bin/python run.py --site philibert --dry-run`
- [ ] Confirm pre-order states are split: `"À venir"` (`bg-badge-comingsoon`, no price) -> `COMING_SOON`, `"Précommande"` (`bg-badge-preorder`, has price) -> `PREORDER` (so the COMING_SOON -> PREORDER flip fires `PREORDER_OPEN`)
- [ ] Confirm the per-run request count matches the Request budget: **4 requests** (3 for `212-pokemon` + 1 for `15860-one-piece-le-jeu-de-cartes`), fixed 48/page (no `?n=` override — it doesn't work and is robots-disallowed anyway), no fetch of the redundant subcategories (`10296-pokemon-fr`, `17214-...`, `17215-...`)
- [ ] Watch the first few live runs for `403`/challenge-page responses (Akamai Bot Manager risk, gotcha 1) — not expected based on recon, but flag to the user if seen
