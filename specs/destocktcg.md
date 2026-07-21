# Site spec: destocktcg

- **Base URL:** https://www.destocktcg.fr
- **Listing URL(s):**
  - Pokémon (all subcategories aggregated): `https://www.destocktcg.fr/jeux-de-cartes-a-collectionner/pokemon/` (+ `?page=N`)
  - One Piece (all subcategories aggregated): `https://www.destocktcg.fr/jeux-de-cartes-a-collectionner/one-piece-card-game/` (+ `?page=N`)
- **Rendering:** server-rendered HTML (plain `requests` + BeautifulSoup is sufficient; no JS/API needed). Confirmed: product names/prices/stock badges are present verbatim in the raw HTML fetched with a plain `curl`.
- **robots.txt / rate limits:** `https://www.destocktcg.fr/robots.txt` allows `/` generally. Disallowed paths: `/search`, `/category/r/*`, `/product/r/*`, and any URL containing `sort=`, `stock=`, `spec_val`, `min-price=`, `max-price=`, `redir=`, `no_script=`, plus `/account/password-new*`, `/admin/`. **None of these apply to the chosen listing URLs** (`/jeux-de-cartes-a-collectionner/<game>/?page=N`), so the plan is fully robots-compliant. No crawl-delay directive. Site is behind Cloudflare (`server: cloudflare`, `cf-ray` header) but returned plain HTTP 200 with full content for every recon request using the framework's own default UA string (`Mozilla/5.0 ... Firefox/115.0` — see `scraper/http.py`) — no CAPTCHA/JS-challenge encountered.
- **Games covered & how distinguished:** Two dedicated, single-game category URLs — `.../pokemon/` and `.../one-piece-card-game/`. Each is a "parent" category that already aggregates every Pokémon (resp. One Piece) sub-category (boosters, displays, ETBs, coffrets, decks, accessories, imports…) into one paginated list — confirmed by cross-checking sub-category nav links against the aggregate page's product count. **Do not additionally scrape the per-sub-category pages** (e.g. `pokemon/boite-de-boosters-pokemon/`) — they are strict subsets of the parent listing and would only add duplicate requests.

  Many product names on this site do **not** contain the word "pokemon"/"one piece" at all (e.g. generic sleeve/protector accessories like *"1 Protection Plastique pour Coffret Dresseur d'Elite - Anti-UV, Rayures"*), and `config.KEYWORDS = ["one piece", "pokemon"]` matches on `name + category`. Since the listing HTML itself carries **no** per-block category/breadcrumb text, the scraper must **hardcode `category`** from which listing URL a product came from (`"Pokémon"` for the pokemon listing, `"One Piece"` for the one-piece listing) — mirroring the `masterset`/`konobacards`/`hitndrop` pattern (see `category-carries-game-and-type` project memory). Do not rely on name-substring detection alone or these accessory items will be silently dropped by `is_target`.

## Pagination

- URL pattern: base listing URL for page 1 (no param), then `?page=2`, `?page=3`, … (`?page=N`).
- Page size is fixed at **52 products/page** — tried `?n=`, `?limit=` overrides, no effect. 52 is the real, non-configurable cap.
- Stop condition: the page's "next page" control is an `<a title="Page suivante">` link (lowercase "suivante", inside `.input-group-append`) that is **present** on every page except the last. Stop when `soup.select_one('a[title="Page suivante"]')` is `None` (mirrors `sites/ultrajeux.py`'s `"Page Suivante"` check, note the different capitalization on this site). A page with zero `article.product-item-list` blocks is a second, defensive stop condition.
- Verified counts: Pokémon listing shows "265 produits" → pages 1–5 have 52 blocks each, page 6 has 5 blocks (52×5+5=265, confirmed no duplicate/missing `data-product-id` across all 6 fetched pages). One Piece listing shows "33 produits" → exactly 1 page, no "Page suivante" link present.

## Request budget

- **Listings to fetch per run:** the two category "parent" listings only — Pokémon (paginated) + One Piece (paginated, but only 1 page in practice).
- **Max page size used:** 52/page — the real, fixed cap (no larger page size available via query params; tested and confirmed).
- **Estimated requests per run:** **7** = 6 pages (Pokémon: 265 products ÷ 52/page, rounded up) + 1 page (One Piece: 33 products, fits on page 1). Arithmetic: `ceil(265/52) + ceil(33/52) = 6 + 1 = 7`.
- **Redundant listings dropped:**
  - The site also has a **global, cross-game** `/preorder` listing (52 products, 1 page, no pagination) that surfaces every pre-order across every game the store sells (Pokémon, One Piece, Magic, Riftbound, Palworld…), in **both** pre-order sub-states (see Availability mapping below). It was fetched during recon and its Pokémon/One Piece entries were diffed 1:1 against the two category listings: **every** Pokémon/One Piece product on `/preorder` (all ~23 of them, both the "0 €" pending items and, in general, any real-priced open ones) is **already present** in the corresponding category listing, in the same state. Fetching `/preorder` in addition would therefore duplicate the exact same 23 items and buy zero extra coverage — dropped.
  - The individual Pokémon sub-category pages (e.g. `boite-de-boosters-pokemon/`, `coffrets-et-pokebox/`, `me01-mega-evolution/`, …) are each a strict subset of the parent `.../pokemon/` listing — dropped for the same reason.
  - There is no separate "nouveautés"/new-releases listing on this site (checked the nav — no such link exists), so there is nothing further to drop; the two category listings are simultaneously the pre-order feed *and* the in-stock/out-of-stock feed, which is what lets a PREORDER→IN_STOCK (or COMING_SOON→PREORDER) transition be detected without a second request per game.
- **Dedup note:** page URLs here are a static `?page=N` sequence discovered by counting, not scraped hrefs, so there is no dynamic-href duplication risk to guard against. `data-product-id` (see Field mapping) is the id used for the run's own in-memory/state dedup as usual.

## Product container

Selector: `article.product-item-list` (52 products/page in the fixture; the actual data lives one level in, at `div.product-item-info` — select that first for convenience: `block.select_one("div.product-item-info")`).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `button.btn-wishlist[data-product-id]` attr `data-product-id` (within the block) | `"1750"` | Stable numeric id, also embedded as the URL's trailing `-<id>` segment (regex `r"-(\d+)$"` on the path as a fallback) — both were cross-checked and agree on every sampled product. **Do not** use the `product-item-info_N` DOM id — that's a per-page positional index (1..52, reset every page), not the product id. |
| name          | `div.product-item-name a` `.get_text(strip=True)` | `"30e Anniversaire - Coffret Dresseur d'Élite ETB - Pokémon - FR"` | The `a`'s `title` attribute holds the identical string on every sampled block — no truncation risk on this site (`text-truncate` is CSS-only ellipsis, the underlying text is complete). |
| url           | same `a`, attr `href` | `/product/30e-anniversaire-coffret-dresseur-delite-etb-pokemon-fr-1750` | Use `self.absolute(href)`. |
| price         | see rule below | `"0 €"` / `"199,90 €"` | Raw string as displayed. "No real price yet" wording is literally **`"0 €"`** (a placeholder, not absence of the element) — see Availability mapping; this is the orderability signal on this site. |
| release       | *(not present on listing pages)* | `None` | The release date ("Date de sortie : 16/09/2026") only appears on the **product detail page**, which this scraper intentionally does not fetch (see Request budget). Leave `release=None` from the listing scrape — availability + price changes still drive the diff events. |
| availability  | derived — see mapping below | `COMING_SOON` / `PREORDER` / `IN_STOCK` / `OUT_OF_STOCK` | |
| image_url     | `img.product-image` attr `src` (inside `div.product-image-wrapper`) | `/assets/uploads/products/30e-anniversaire-coffret-dresseur-delite-etb-pokemon-fr-6a4e85f39d043.jpg` | Use `self.absolute()`. A `<picture><source srcset="....webp">` sibling also exists if a webp preference is wanted; the plain `<img src>` (jpg) is simpler and sufficient. |
| category      | hardcoded per listing URL | `"Pokémon"` / `"One Piece"` | Not present in the listing markup itself — see "Games covered" above for why this must be hardcoded rather than left blank. |

### Price extraction rule (discount handling)

A product block has either:
1. One plain `span.product-item-price` (no extra class) → that text **is** the price (e.g. `"3,00 €"`, or `"0 €"` for a pending pre-order).
2. Two spans when discounted: `span.product-item-price.promo` (current/after-discount price — **use this one**) and `span.product-item-price.base` (crossed-out original price — ignore for `Product.price`, it's not the payable price).

Selector: `info.select_one("span.product-item-price.promo") or info.select_one("span.product-item-price:not(.base)")`.

## Availability mapping

The site shows at most **one** stock badge per product block: `span.product-item-label` with class `preorder` (text "précommande"), class `outofstock` (text "en réassort"), or class `promo` (a discount badge, unrelated to stock — e.g. "- 17%"). No badge at all = normal in-stock item.

- No badge (or `promo` badge) + real (non-zero) price → `Availability.IN_STOCK`
- `outofstock` badge ("en réassort") → `Availability.OUT_OF_STOCK` (previously-stocked item currently being restocked)
- `preorder` badge ("précommande") **+ price is exactly `"0 €"`** → `Availability.COMING_SOON` (pre-order **announced but not orderable yet** — placeholder price)
- `preorder` badge ("précommande") **+ price is a real, non-zero amount** → `Availability.PREORDER` (pre-order **open, orderable now**)

**Orderability signal (state which field decides it):** the **price value itself** — `"0 €"` vs. a real amount — not just the badge. Confirmed empirically: every sampled `preorder`-badged product across all 8 recon requests (6 Pokémon pages + 1 One Piece page + the global `/preorder` page) with price `"0 €"` renders, on its product detail page, a **"Prévenez-moi de l'ouverture des précommandes"** (notify-me) button and **no add-to-cart button** — e.g. product id 1750 (`30e Anniversaire - Coffret Dresseur d'Élite ETB`). Conversely, a `preorder`-badged product with a real price (e.g. id 1766, `Booster Palworld – [BP-02] Legends Awaken`, 5,90 €, not Pokémon/One Piece but same template/site) renders an enabled **"Ajouter au panier"** (add to cart) button on its detail page. `price == "0 €"` never occurs without the `preorder` badge, and no `preorder`-badged Pokémon/One Piece product in the fixtures currently has a real price (all ~23 current Pokémon/One Piece pre-orders are in the pending "30e Anniversaire" wave) — the `PREORDER`-open branch is forward-looking for the next one that opens, exactly like the reference site.

> ⚠️ Do **not** classify every `preorder`-badged product as `Availability.PREORDER`. A `"0 €"` price is the site's own not-yet-orderable placeholder — treat it as `COMING_SOON` so the later flip to a real price is what fires the `PREORDER_OPEN` event.

## Implementation notes / gotchas

- **Two listing URLs, two hardcoded categories.** `fetch()` should loop over `[("Pokémon", pokemon_url), ("One Piece", one_piece_url)]`, paginating each and setting `category=label` on every yielded `Product` (see "Games covered" above for why).
- **`price == "0 €"` is not "no price element"** — the element is always present; check the *text*, not presence/absence (unlike UltraJeux where the placeholder replaces the price span entirely). A robust check: strip the string, take the leading numeric run, and treat `0`/`0.0`/empty as "no real price" (French decimal comma, e.g. `"0,00 €"`, was not observed but treat defensively the same as `"0 €"`).
- **`product-item-info_N` DOM id is not the product id** — it's a positional counter (1..52) that resets on every page; two different products on two different pages can share the same `product-item-info_52`. Always use `data-product-id` (or the URL's trailing number) instead.
- **Site-wide, not Pokémon/One-Piece-only.** The store also sells Magic, Yu-Gi-Oh!, Riftbound, Palworld, etc. — the two chosen listing URLs are already scoped to one game each by the site's own category tree, so no extra keyword filtering is needed inside `fetch()` beyond the hardcoded `category` (the engine's central `KEYWORDS`/`GAME_KEYWORDS` still apply downstream as usual).
- **Cloudflare-fronted** but no anti-bot friction observed with the framework's default UA/session — no proxy or headless browser needed. If this ever starts 403'ing, treat it like the `philibert` case (see project memory) rather than escalating to headless rendering.
- **No release date on listing pages** — `Product.release` will be `None` for every item from this scraper. This is an accepted trade-off to keep the request budget at 7/run (fetching each product's detail page for the date would multiply requests by ~300).
- Encoding is plain UTF-8 (`content-type: text/html; charset=UTF-8` in the response headers) — no special byte-reading handling needed in tests, unlike UltraJeux's ISO-8859-1.

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"-(\d+)$")


@register
class DestockTCG(BaseScraper):
    name = "destocktcg"
    base_url = "https://www.destocktcg.fr"

    # Each is a "parent" category that already aggregates every sub-category
    # for that game (boosters, displays, ETBs, coffrets, decks, accessories,
    # imports…) — see specs/destocktcg.md "Request budget" for why no other
    # listing (per-sub-category pages, or the site-wide /preorder feed) needs
    # to be fetched separately.
    _listings = [
        ("Pokémon", "https://www.destocktcg.fr/jeux-de-cartes-a-collectionner/pokemon/"),
        ("One Piece", "https://www.destocktcg.fr/jeux-de-cartes-a-collectionner/one-piece-card-game/"),
    ]

    def fetch(self) -> Iterable[Product]:
        for category, list_url in self._listings:
            yield from self._scrape_listing(category, list_url)

    def _scrape_listing(self, category: str, list_url: str) -> Iterable[Product]:
        page = 1
        while True:
            url = list_url if page == 1 else f"{list_url}?page={page}"
            html = self.get(url)
            soup = self.soup(html)

            blocks = soup.select("article.product-item-list")
            if not blocks:
                break

            for block in blocks:
                product = self._parse_block(block, category)
                if product is not None:
                    yield product

            if not soup.select_one('a[title="Page suivante"]'):
                break
            page += 1

    def _parse_block(self, block, category: str) -> Product | None:
        info = block.select_one("div.product-item-info")
        name_a = info.select_one("div.product-item-name a")
        if not name_a:
            return None
        href = name_a.get("href", "")

        wishlist_btn = info.select_one("button.btn-wishlist[data-product-id]")
        product_id = (
            wishlist_btn["data-product-id"] if wishlist_btn else self._extract_id(href)
        )
        if not product_id:
            return None

        name = name_a.get_text(strip=True)
        price = self._parse_price(info)

        label = info.select_one("span.product-item-label")
        label_class = next(
            (c for c in (label.get("class") or []) if c != "product-item-label"), None
        ) if label else None

        img = info.select_one("img.product-image")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            category=category,
            price=price,
            release=None,
            availability=self._availability(label_class, price),
            image_url=image_url,
        )

    @staticmethod
    def _extract_id(url: str) -> str | None:
        m = PRODUCT_ID_RE.search(url)
        return m.group(1) if m else None

    @staticmethod
    def _parse_price(info) -> str | None:
        promo = info.select_one("span.product-item-price.promo")
        if promo:
            return promo.get_text(strip=True)
        plain = info.select_one("span.product-item-price:not(.base)")
        return plain.get_text(strip=True) if plain else None

    @staticmethod
    def _is_zero_price(price: str | None) -> bool:
        if not price:
            return True
        digits = re.sub(r"[^\d]", "", price)
        return digits == "" or int(digits) == 0

    @classmethod
    def _availability(cls, label_class: str | None, price: str | None) -> Availability:
        if label_class == "outofstock":
            return Availability.OUT_OF_STOCK
        if label_class == "preorder":
            return Availability.COMING_SOON if cls._is_zero_price(price) else Availability.PREORDER
        return Availability.IN_STOCK if not cls._is_zero_price(price) else Availability.COMING_SOON
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "destocktcg" to SITES in config.py
- [ ] Write sites/destocktcg.py per field mapping above
- [ ] Add tests/test_destocktcg.py asserting parse of fixtures/destocktcg.html (Pokémon page 1), fixtures/destocktcg_pokemon_p2.html, and fixtures/destocktcg_one_piece.html — cover at least one `IN_STOCK`, one `OUT_OF_STOCK` ("en réassort"), one `COMING_SOON` ("précommande" + "0 €"), and the promo-price (`.promo`/`.base`) case
- [ ] Verify: `.venv/bin/python run.py --site destocktcg --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable ("précommande" + "0 €") -> COMING_SOON,
      open/orderable ("précommande" + real price, add-to-cart enabled) -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count matches the Request budget (7 requests: 6 Pokémon pages + 1 One Piece page;
      no `/preorder` fetch, no per-sub-category fetches, no duplicate/redundant requests)
