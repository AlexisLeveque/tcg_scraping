# Site spec: masteryeti

> **2026-10-03 — the game listings moved to the WooCommerce Store API.** The
> 2-page Pokémon cap below ("pre-orders don't depend on page depth") held for
> pre-orders but left 338 of 388 Pokémon products — 16 in stock — never seen,
> and no older product could ever alert a restock. The scraper now reads
> `/wp-json/wc/store/v1/products?category=86` (Pokémon, 388, 4 pages) and
> `category=241` (One Piece TCG, 67, 1 page) at `per_page=100`,
> `orderby=id&order=asc`, `_fields=` the shared set + `add_to_cart`. The
> `précommandes` catch-all stays HTML (1 request) because the plugin's release
> text exists only there. **6 requests/run** (was 7). Ids are the same post ids
> (`data-product_id` = Store API `id`). Pre-order tell on the API: the
> `precommandes` term or an `add_to_cart.text` of "Précommander…", then
> `is_in_stock` splits PREORDER / COMING_SOON. Measured: `is_in_stock` agrees
> with the loop button on all 455 products (false ⇔ "Lire la suite"). Prices
> now read `"40,00 €"` (was `"40,00€"`) — same amount, so no alert.

- **Base URL:** `https://masteryeti.fr` (no `www` — see gotcha #1 below; `https://www.masteryeti.fr` 301-redirects to this bare domain on every path tested, so using the bare domain saves one round trip per request)
- **Listing URL(s):**
  - `https://masteryeti.fr/categorie-produit/precommandes/` — site-wide pre-order catch-all category (any game/product type). 12 products, 1 page today. **Primary source for the COMING_SOON/PREORDER states**, whichever game they belong to.
  - `https://masteryeti.fr/categorie-produit/cartes-a-collectionner/pokemon/?orderby=date` — Pokémon category, sorted newest-first. 381 products total; only the **first 2 pages (36 items)** are fetched per run — see Request budget.
  - `https://masteryeti.fr/categorie-produit/cartes-a-collectionner/one-piece-tcg/` — One Piece TCG category. 66 products, 4 pages — fetched **in full**.
- **Rendering:** server-rendered HTML. WordPress + WooCommerce (confirmed via `x-powered-by: PHP`, `link: <.../wp-json/>`, `woocommerce-loop-product__title` classes, `wp-content/plugins/woocommerce/...` asset paths). **Not Shopify** — no `/products.json`, no Shopify CDN, no `cart.js`; do **not** set `throttle_group`/`impersonate` for this site. No JS execution needed; every field below is present in the plain HTML returned to a stock `requests.get()`.
- **robots.txt / rate limits:** `https://masteryeti.fr/robots.txt` disallows only `/wp-admin`, `/wp-includes`, `/wpcontent/cache`, `/trackback`, `*.php`, `*.inc`, `*.gz`, and `/wp-login.php`. None of our target paths (`/categorie-produit/...`) are disallowed. No crawl-delay directive. No Cloudflare/anti-bot challenge observed — plain `curl` and plain `requests` both return `200` identically (tested seconds apart), so no TLS-fingerprint workaround is needed.
- **Games covered & how distinguished:** the Pokémon and One Piece listing URLs are each already single-game via the category path (`.../pokemon/` and `.../one-piece-tcg/`) — set `game_hint`-equivalent per listing in `fetch()` (not a class-level `game_hint`, since the précommandes listing is cross-game and must fall back to the engine's name-based detection). Category membership is also visible per-product via `li` class tokens (`product_cat-pokemon`, `product_cat-one-piece-tcg`), useful for deriving the `category` field on the précommandes listing where the game isn't implied by the URL.

## Pagination

WordPress standard: `<listing-url>page/N/` (`N` starting at **2** — page 1 has no `/page/1/` segment, it's just the bare listing URL). Query params (`?orderby=date`) come *after* the page segment, e.g. `.../pokemon/page/2/?orderby=date`. Verified: page size is a **fixed 18 products/page**, not overridable via any of `per_page`, `products_per_page`, `count`, `posts_per_page` query params (all four tested — no effect, same 18 every time).

- **Stop condition:** either `soup.select("li.product")` returns fewer than 18 items, or `soup.select_one("a.next.page-numbers")` is absent (both confirmed independently on the último page of each fixture — belt-and-suspenders, use either).
- The result-count paragraph (`p.woocommerce-result-count`, e.g. `"Affichage de 1–18 sur 381 résultats"`) is present but not required for the stop condition — the two signals above are simpler and sufficient.

## Request budget

- **Listings to fetch per run:**
  - `précommandes` catch-all — paginate fully (today: 1 page).
  - Pokémon category — **capped at the first 2 pages** (36 of 381 items), sorted `?orderby=date` explicitly.
  - One Piece category — paginate fully (today: 4 pages, 66 items).
- **Max page size used:** 18/page — confirmed to be a **hard site cap** (four different `per_page`-style query params tried, all no-ops). This is the real ceiling; there is no larger page size to request.
- **Estimated requests per run:** **7** = 1 (précommandes) + 2 (Pokémon, capped) + 4 (One Piece, full). Arithmetic: précommandes `ceil(12/18)=1`; Pokémon capped by design at 2 regardless of `ceil(381/18)=22`; One Piece `ceil(66/18)=4`.
- **Redundant listings dropped:**
  - Full Pokémon coverage (all 22 pages) was considered and **deliberately dropped** down to 2 pages. Justification: (a) the default category ordering (`menu_order`) was verified to be **identical** to `orderby=date` on this store (same 18 post-IDs, same order, both descending) — i.e. products are shown newest-first either way, so the newest arrivals are reliably in the first pages; (b) a pre-order/new item is confirmed to appear in **both** its game category page *and* the précommandes catch-all simultaneously (verified live: post-32573, an MTG pre-order, carries the same `li.pre-order` + `wpro-pre-order-shop-page` markup on `/categorie-produit/cartes-a-collectionner/magic/` as it does on `/categorie-produit/precommandes/`) — so pre-orders don't depend on page depth at all, they're caught by the cheap catch-all; (c) the remaining risk — an older Pokémon item's stock-status flipping (e.g. a random restock) while sitting beyond page 2 — is accepted as out of scope, consistent with this project's "hot pre-orders first" priority (see CLAUDE.md) and the ~380-item catalog being dominated by long-tail accessories (binders, sleeves, deckboxes) rather than boosters/displays. If deeper restock coverage is later wanted, widen the constant in the scraper (page cap), not the request architecture.
  - One Piece is **not** capped — at only 66 items / 4 pages it is cheap enough to cover in full, so no restock/back-in-stock blind spot exists there.
  - The site-wide `étiquette-produit/nouveautes` tag (127 products, "new arrivals") was investigated and **dropped**: it is a manually-curated tag that, at recon time, contained **zero** Pokémon/One Piece products (only board games/RPG/Magic) despite Pokémon/One Piece products existing and being recently added — i.e. it is not reliably applied to TCG items on this store, so it cannot be trusted as a coverage source. `AND`-combining it with a category filter (`?product_cat=pokemon&product_tag=nouveautes`) was verified to be technically possible (the two-taxonomy combo works — confirmed non-empty for a category that *does* overlap, `jeux-de-societe` × `nouveautes` → 98 results) but returns 0 for Pokémon/One Piece today for the reason above.
  - Combining two `product_cat` terms (e.g. `pokemon` **AND** `precommandes`) via the URL was tested and does **not** work — WordPress OR's multiple values within the same taxonomy (`?product_cat=pokemon,precommandes` returned the union, 393 = 381+12); there is no AND-query shortcut here, which is why précommandes is scraped as its own separate listing rather than as a category filter layered onto the Pokémon/One Piece listings.
- **Dedup note:** all 3 listing URLs are **hardcoded** (no nav-page discovery step), so no href-dedup pass is needed. However, **the same product id can legitimately appear in more than one listing within a single run** — e.g. a Pokémon pre-order appears on both the précommandes catch-all *and* the first 2 pages of the Pokémon category simultaneously (see justification above). This is a same-run duplicate-yield concern, not a discovery-dedup concern: `fetch()` should track ids already yielded this run (a local `set()`, scoped to the generator call — not module-level state, see the "no module-level mutable state" rule in `ADDING_A_SITE.md`) and skip re-yielding, so the engine never processes the same product twice per run.

## Product container

Selector: `li.product` (standard WooCommerce shop-loop item), inside `ul.products`.

Confirmed counts per fixture:
- `fixtures/masteryeti.html` (précommandes) — **12** products.
- `fixtures/masteryeti_pokemon.html` (Pokémon page 1) — **18** products.
- `fixtures/masteryeti_one_piece.html` (One Piece page 1) — **18** products.
- `fixtures/masteryeti_outofstock_example.html` (general shop, `orderby=popularity`, kept only to document the OUT_OF_STOCK case) — **18** products, 9 of them `outofstock` (includes a Pokémon and a One Piece example).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `div.bottom-product a.button` attr `data-product_id` | `"32671"` | Present on **every** block regardless of stock/orderability state (verified on open pre-orders, plain in-stock, and out-of-stock examples). Also recoverable from the `li` class token `post-(\d+)` as a fallback (same value, e.g. `post-32671`), but the attribute is simpler and doesn't need a regex. |
| name          | `h2.woocommerce-loop-product__title` | `"Pokémon M3 : Coffret Special Mega Gallade EX – Japonais"` | `.get_text(strip=True)`. |
| url           | `a.woocommerce-LoopProduct-link` attr `href` | `"https://masteryeti.fr/produits/cartes-a-collectionner/pokemon/pokemon-m3-coffret-special-mega-gallade-ex-japonais/"` | **Do not** use the add-to-cart button's `href` for this — it points at `?add-to-cart=<id>` on the *listing* page when orderable, and only coincidentally equals the product page URL when not orderable ("Lire la suite"). The wrapping `<a class="woocommerce-LoopProduct-link ...">` around the thumbnail+title+price always gives the real product page URL in both states. Already absolute (bare `masteryeti.fr` domain); `self.absolute()` is a no-op here but still correct/safe to call. |
| price         | `span.price ins .woocommerce-Price-amount` (sale price) **else** `span.price > .woocommerce-Price-amount` (normal price) | `"49,00€"` / `"34,20€"` (sale example) | Check `ins` **first** — same discounted-price pattern as `sites/ultrajeux.py`: `del` holds the crossed-out original price, `ins` holds the current price. `.get_text(strip=True)`. |
| release       | `.wpro-pre-order-shop-page` (only present on pre-order blocks) | `"Précommande, sortie prévue mi-Septembre"` | `None` for plain in-stock/out-of-stock blocks — the loop page shows no date/availability text for those (only the product detail page might, which is not fetched to keep the request budget lean). |
| availability  | derived — see mapping below | `PREORDER` | |
| image_url     | `div.thumb-product` inline `style="background-image: url(...)"` — regex `url\((.*?)\)`, strip stray quotes | `"https://masteryeti.fr/wp-content/uploads/2026/07/LTQMFUF020475.jpg"` | No `<img>` tag in the loop; it's a CSS background-image lazy pattern. |
| category      | `li` class tokens `product_cat-pokemon` / `product_cat-one-piece-tcg` → map to `"Pokémon"` / `"One Piece TCG"` | `"Pokémon"` | On the game-specific listings this is redundant with the URL (every item on `.../pokemon/` carries `product_cat-pokemon`); on the précommandes catch-all it's how you tell a Pokémon/One Piece pre-order apart from a board-game one. |

## Availability mapping

The controlling signal is the loop **add-to-cart button's class**, not the `li` stock-status class (WooCommerce's native `instock`/`outofstock` and this store's pre-order plugin are two independent gates — see the ⚠️ note below).

- **Orderable now** — button carries `add_to_cart_button ajax_add_to_cart` (button text `"Ajouter au panier"` for a plain product, or `"Précommander dès maintenant"` for a pre-order — confirmed live: 12/12 précommandes-listing items today have this exact button+text combo, `li` class `pre-order instock`):
  - `li` class has `pre-order` → `Availability.PREORDER` (pre-order **open** — has price, has an add-to-cart button that actually works).
  - `li` class has no `pre-order` → `Availability.IN_STOCK`.
- **Not orderable now** — button lacks `add_to_cart_button`/`ajax_add_to_cart` (text `"Lire la suite"`, links straight to the product page instead of doing an ajax add-to-cart — confirmed live on 9 examples in `fixtures/masteryeti_outofstock_example.html`, including a Pokémon and a One Piece item, all `li` class `outofstock` with no `pre-order` token):
  - `li` class has no `pre-order` → `Availability.OUT_OF_STOCK`.
  - `li` class has `pre-order` (**not observed live at recon time — no such product currently exists on the store**; see ⚠️ below) → `Availability.COMING_SOON`.

**Orderability signal (state which field decides it):** presence of both `add_to_cart_button` **and** `ajax_add_to_cart` on the `div.bottom-product a.button` class list. This is native WooCommerce loop-template behaviour (`woocommerce_template_loop_add_to_cart` swaps to a plain "Lire la suite" link whenever `WC_Product::is_purchasable()` is false), so it holds regardless of which plugin gates purchasability — confirmed to correctly separate all 12 open-pre-order and all 9 not-orderable examples found live.

> ⚠️ **The COMING_SOON case (pre-order announced but not yet open) could not be observed live** — every current pre-order on this store (12/12, spanning board games and Magic) is already **open** ("Précommander dès maintenant" + working add-to-cart). The site's pre-order plugin ("PRENA – Product Pre-Orders for WooCommerce", `wp-content/plugins/product-pre-orders-for-woo`) is documented to show a **"Coming soon"**-style placeholder (customizable, default English "Coming soon") in place of the availability-date text when a product has no pre-order start date set yet — i.e. the `.wpro-pre-order-shop-page` div would show that placeholder text instead of `"Précommande, sortie prévue le ..."`, while the button would (per the general WooCommerce rule above) fall back to `"Lire la suite"`. **The mapping rule above is the best inference from documented plugin behaviour + the confirmed WooCommerce orderability rule, not a directly-observed selector.** The implementer should treat `li.pre-order` + non-orderable-button as `COMING_SOON` per the rule above, but should verify it live the first time such a product appears on this store (e.g. a Pokémon set announced weeks ahead of its pre-order opening), and adjust the exact "not yet open" text-detection if the live markup differs from this inference. Until then, this path is untested in `tests/test_masteryeti.py` beyond asserting the *rule*, not a fixture-backed example — call this out in the PR/test comments.

## Implementation notes / gotchas

1. **Use the bare domain `https://masteryeti.fr` as `base_url`, not `https://www.masteryeti.fr`.** Every `www.masteryeti.fr` path tested 301-redirects to the bare domain — using `www` would silently double every request (redirect + final fetch), which matters a lot given the "leanest per run" mandate. `self.get()` follows redirects transparently either way, but only the bare domain avoids paying for the extra hop.
2. **The précommandes listing is cross-game.** Most of its 12 current items are board games / Magic, not Pokémon/One Piece. Yield everything from it as normal `Product`s (per the "yield everything, let the engine filter" contract) — do **not** try to pre-filter by keyword in the scraper.
3. **De-duplicate ids within a single `fetch()` call** (see "Dedup note" above) — a fresh Pokémon/One Piece pre-order genuinely appears on two of the three listings during its pre-order window.
4. **Pagination URL shape:** page 1 has no `/page/1/` segment — `.../pokemon/` **is** page 1. Only page 2+ needs `/page/N/` appended (before any query string).
5. **Sale/discounted price:** `del`/`ins` pattern (see field mapping) — check `ins` first exactly like `sites/ultrajeux.py`'s discount handling.
6. **Encoding:** UTF-8 throughout (`content-type: text/html; charset=UTF-8` on every response tested) — no ISO-8859-1 concern like UltraJeux; fixtures can be read with `read_text()`/`open(..., encoding="utf-8")` in tests.
7. **No anti-bot / Cloudflare challenge observed.** Plain `requests.get()` with a standard UA returned `200` identically to `curl` on every URL tested — no `impersonate` needed.
8. **This is not Shopify.** Do **not** set `throttle_group = "shopify"` or `impersonate = "chrome"` — this store is WooCommerce/WordPress on Hostinger (`platform: hostinger` response header), on its own infrastructure, with full per-host parallelism available.

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

IMG_URL_RE = re.compile(r"url\((.*?)\)")
PAGE_SIZE = 18
POKEMON_PAGE_CAP = 2  # deliberately capped — see specs/masteryeti.md "Request budget"

CATEGORY_LABELS = {
    "product_cat-pokemon": "Pokémon",
    "product_cat-one-piece-tcg": "One Piece TCG",
}


@register
class MasterYeti(BaseScraper):
    name = "masteryeti"
    base_url = "https://masteryeti.fr"  # bare domain — see gotcha #1

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()  # local to this call — dedup across the 3 listings

        def emit(products):
            for p in products:
                if p is None or p.id in seen:
                    continue
                seen.add(p.id)
                yield p

        yield from emit(self._scrape_listing(
            f"{self.base_url}/categorie-produit/precommandes/", max_pages=None))
        yield from emit(self._scrape_listing(
            f"{self.base_url}/categorie-produit/cartes-a-collectionner/pokemon/",
            max_pages=POKEMON_PAGE_CAP, query="?orderby=date"))
        yield from emit(self._scrape_listing(
            f"{self.base_url}/categorie-produit/cartes-a-collectionner/one-piece-tcg/",
            max_pages=None))

    def _scrape_listing(self, base, *, max_pages, query=""):
        page = 1
        while max_pages is None or page <= max_pages:
            url = base if page == 1 else f"{base}page/{page}/"
            html = self.get(url + query)
            soup = self.soup(html)
            blocks = soup.select("li.product")
            if not blocks:
                break
            for block in blocks:
                yield self._parse_block(block)
            if len(blocks) < PAGE_SIZE or not soup.select_one("a.next.page-numbers"):
                break
            page += 1

    def _parse_block(self, block) -> Product | None:
        btn = block.select_one("div.bottom-product a.button")
        if btn is None or not btn.get("data-product_id"):
            return None
        product_id = btn["data-product_id"]

        link = block.select_one("a.woocommerce-LoopProduct-link")
        title = block.select_one("h2.woocommerce-loop-product__title")
        if link is None or title is None:
            return None

        cls = block.get("class", [])
        is_preorder_tag = "pre-order" in cls
        btn_cls = btn.get("class", [])
        orderable = "add_to_cart_button" in btn_cls and "ajax_add_to_cart" in btn_cls

        if orderable:
            availability = Availability.PREORDER if is_preorder_tag else Availability.IN_STOCK
        else:
            availability = Availability.COMING_SOON if is_preorder_tag else Availability.OUT_OF_STOCK

        price_tag = (
            block.select_one("span.price ins .woocommerce-Price-amount")
            or block.select_one("span.price > .woocommerce-Price-amount")
        )
        price = price_tag.get_text(strip=True) if price_tag else None

        release_tag = block.select_one(".wpro-pre-order-shop-page")
        release = release_tag.get_text(strip=True) if release_tag else None

        img = block.select_one("div.thumb-product")
        image_url = None
        if img and img.get("style"):
            m = IMG_URL_RE.search(img["style"])
            if m:
                image_url = m.group(1).strip("'\"")

        category = next(
            (label for cls_key, label in CATEGORY_LABELS.items() if cls_key in cls), ""
        )

        return Product(
            id=product_id,
            name=title.get_text(strip=True),
            url=self.absolute(link["href"]),
            category=category,
            price=price,
            release=release,
            availability=availability,
            image_url=image_url,
        )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "masteryeti" to `SITES` in `config.py`
- [ ] Write `sites/masteryeti.py` per field mapping above
- [ ] Add `tests/test_masteryeti.py` asserting parse of `fixtures/masteryeti.html`,
      `fixtures/masteryeti_pokemon.html`, `fixtures/masteryeti_one_piece.html`, and the
      OUT_OF_STOCK case in `fixtures/masteryeti_outofstock_example.html`
- [ ] Verify: `.venv/bin/python run.py --site masteryeti --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON,
      open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
      — **and** flag to the owner that the COMING_SOON path is inferred, not
      live-observed (see the ⚠️ note in "Availability mapping"); watch the first real
      occurrence on this site to confirm.
- [ ] Confirm the per-run request count matches the Request budget (7: 1 précommandes +
      2 Pokémon-capped + 4 One-Piece-full), no duplicate/redundant fetches, and that
      same-run cross-listing duplicate ids are de-duped (see "Dedup note")
- [ ] Confirm `base_url` is the bare `https://masteryeti.fr` (no `www`) to avoid the
      301-redirect round trip on every request
- [ ] Confirm `throttle_group`/`impersonate` are **left unset** — this is not Shopify
      and shows no anti-bot behaviour
