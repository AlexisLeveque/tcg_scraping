# Site spec: pokuji

> **Update 2026-10-03 (coverage audit).** Two claims below are wrong. (1) The shop **does**
> retire a product from `precommandes` once it ships (nine left it on 2026-08-27, five then in
> stock), so the COMING_SOON → PREORDER → IN_STOCK graduation is *not* visible on that listing
> alone. (2) The pre-order shelf is not the whole picture: the in-stock Pokémon / One Piece
> catalogue (63 products, mostly JP displays) was never read. The scraper now also reads the
> archives `/produits/cartes-a-collectionner-tcg/pokemon/` and `/one-piece/` (HTML — `robots.txt`
> disallows `/wp-json/`). They are sorted in stock first, 20 per ~1 MB page, so each is read only
> up to its first page showing a sold-out product (order verified at runtime, full read as
> fallback), with `absence_means_unavailable = True`; **~6 requests/run** (was 2). The
> Elementor pagination bar stops at page 5 although page 6+ still serve products — the end is a
> short or empty page, never the "Suivant" link. On an archive "Voir le produit" is plain stock;
> only a product still carrying `precommandes` is a pre-order there. Loose promo cards ("Carte
> promo One Piece …") are dropped.

- **Base URL:** https://www.pokuji.fr (redirects 301 → `https://pokuji.fr` — use the apex
  domain directly in `base_url`/listing URLs to skip the extra redirect hop on every one
  of the ~288 runs/day)
- **Listing URL(s):** `https://pokuji.fr/produits/precommandes/` (+ `/page/2/`, `/page/3/`, …)
- **Rendering:** server-rendered HTML (WordPress + WooCommerce + Elementor "Loop Grid"
  widget). No JS needed, no browser-TLS block encountered.
- **robots.txt / rate limits:** `https://pokuji.fr/robots.txt` disallows `/panier/`,
  `/commander/`, `/mon-compte/`, `/search/`, `/wp-json/`, `/wp-admin/`, and a few query-string
  filters (`?rest_route=`, `?add-to-cart=`, `?ivrating=`, `?srsltid=`, `/jet-menu/`). The
  listing path `/produits/precommandes/` is **not** disallowed. No explicit crawl-delay.
  `curl` and plain `requests` both get `200` (no TLS fingerprint block; not Shopify, not
  behind Cloudflare/Akamai as far as tested).
- **Games covered & how distinguished:** The site is a **multi-TCG store** (Pokémon, One
  Piece, Magic, Lorcana, Naruto Mythos, Dragon Ball, Cyberpunk TCG, Riftbound, Yu-Gi-Oh,
  Topps…) — there is no Pokémon-only or One Piece-only pre-order feed. Game is **not** set
  by the scraper (no `game_hint`); every product name always spells out "Pokémon" or "One
  Piece" explicitly (e.g. "Display Pokémon m6 Storm Emeralda…", "Carte promo One Piece
  Luffy…"), so the engine's central name/category keyword detection handles it cleanly.
  The container's own WooCommerce category classes (`product_cat-pokemon`,
  `product_cat-pokemon-francais`, `product_cat-pokemon-japonais`, `product_cat-one-piece`,
  `product_cat-one-piece-francais`, `product_cat-one-piece-japonais`, …) are also directly
  readable from each block's `class` attribute and are folded into `category` (see below),
  giving the keyword filter a second place to match "pokemon"/"one piece" besides the name.

## Pagination
Classic WordPress pagination, not a query-param page-size: `.../precommandes/`,
`.../precommandes/page/2/`, `.../precommandes/page/3/`, … Stop when the page has no
`a.page-numbers.next` link (mirrors the `ultrajeux` "Page Suivante" pattern). Tested
`?posts_per_page=100` on the listing URL — the Elementor Loop Grid widget **ignores** it;
page size is fixed by the widget's own setting (20 on page 1, 15 on the last/second page
in this fixture — i.e. 20 is the real per-page cap, not configurable via URL).

At recon time the `précommandes` category holds **35 products across 2 pages** (page 1 =
20, page 2 = 15, no page 3). This will grow slowly over time: the site does **not** appear
to remove a product from this category once its pre-order window closes (see
`Précommande terminée` example below, still present on page 2) — so page count should be
expected to creep up over months as historical, now-closed entries accumulate. Re-check the
page count occasionally; it is not expected to explode (it is a hand-curated
"upcoming/notable" taxonomy, not "everything ever sold").

## Request budget
- **Listings to fetch per run:** exactly **one** listing — the `précommandes` (pre-orders)
  category — paginated to its end.
- **Max page size used:** 20/page (the real, only-available cap; no query param increases it).
- **Estimated requests per run:** **2** (page 1 + page 2, at current catalogue size). Grows
  by 1 request roughly every time ~20 more products accumulate in the category (see
  Pagination note above) — expect low single digits for a long time, nowhere near the
  ~10–15 concern threshold.
- **Redundant listings dropped:** the per-game leaf category pages (`pokemon-francais`,
  `pokemon-japonais`, `pokemon-chinois`, `one-piece-francais`, `one-piece-anglais`,
  `one-piece-japonais`, …) were considered and **rejected**. Each is a *full* product
  catalogue for that game/language (accessories, sleeves, old fully-released sets, etc.),
  not just new/upcoming items — `pokemon-francais` alone paginates past 5 pages (100+
  products) and there are 6 such game/language combinations for Pokémon + One Piece alone.
  Crawling them would cost 30+ requests/run for coverage the `précommandes` listing already
  gives for free: confirmed by finding the *same* product (e.g. "Bundle Naruto Mythos TCG…",
  id `44722`) present in **both** the `précommandes` listing and its leaf category, still
  tagged `product_cat-precommandes` **after** it flipped from pre-order to regular
  `Ajouter au panier` / in-stock. In other words the site does not retire a product from
  `précommandes` on release, so the PREORDER → IN_STOCK graduation ultrajeux needs two
  listings for is visible on this **one** listing here. The parent hub pages
  (`/produits/cartes-a-collectionner-tcg/pokemon/`, `.../one-piece/`) were also checked and
  contain **zero** products directly — they are subcategory tiles only (0 `€`, 0
  `div.e-loop-item.product` matches) — so they earn nothing and are skipped too.
- **Dedup note:** no dynamically-discovered URLs are used (a single fixed listing URL,
  paginated numerically) — nothing to dedupe here. If a future revision adds per-game
  listings after all, remember hrefs on this theme appear twice per block (the image-wrap
  `<a>` and the `h3.product_title a`) — dedupe any harvested href list before fetching.

## Product container
Selector: `div.e-loop-item.product`  (20 products on page 1 of the fixture, 15 on page 2)

Each block's own `class` attribute carries several fields directly, no digging into
descendants required:
- the WooCommerce stock state as a plain CSS class: `instock` or `outofstock`
- the numeric WordPress post/product id as `post-<id>` (e.g. `post-48476`) — present even
  when the block has no add-to-cart button at all (out-of-stock blocks have neither an
  `a.add_to_cart_button` nor a `data-product_id`, so **do not** rely on that attribute for
  `id` — use the container's own `post-<id>` class, which is always present)
- every WooCommerce category term as `product_cat-<slug>` (e.g. `product_cat-pokemon`,
  `product_cat-pokemon-francais`, `product_cat-precommandes`)

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | regex `^post-(\d+)$` over the container's `class` list | `"48476"` | from container class, not the add-to-cart button (missing when out of stock) |
| name          | `h3.product_title a` | `"Display Pokémon m6 Storm Emeralda – 30 boosters – Japonais"` | `.get_text(strip=True)` |
| url           | `h3.product_title a` attr=`href` | `"https://pokuji.fr/boutique/cartes-a-collectionner-tcg/pokemon/display-pokemon-m6-storm-emeralda-30-boosters-japonais/"` | already absolute; `self.absolute()` is a safe no-op |
| price         | `p.price .woocommerce-Price-amount bdi` | `"209,99 €"` | `.get_text(" ", strip=True)` (nested `<span class="woocommerce-Price-currencySymbol">€</span>` inside the `bdi`); price is present even on COMING_SOON items — see warning below |
| release       | — | `None` | no release/date text anywhere on the listing; leave `None` |
| availability  | derived — see mapping below | `PREORDER` | |
| image_url     | `img` attr=`data-lazy-src`, fallback attr=`src` | `"https://pokuji.fr/wp-content/uploads/2026/06/Pokemon-Jap-19.jpg"` | WP Rocket lazy-loads *most* images (`src` is a blank SVG placeholder, real URL in `data-lazy-src`), but not all — some blocks (seen on `post-48476`) ship a plain eager `src` with no lazy attrs at all. Always try `data-lazy-src` first, fall back to `src` |
| category      | container's own `product_cat-*` classes, joined | `"display-pokemon-japonais, pokemon, pokemon-japonais"` | strip the `product_cat-` prefix; drop boilerplate terms that carry no signal: `cartes-a-collectionner-tcg`, `cartes`, `precommandes`, `promos`, `promotions`, `promos-flash`, `1-boutique-pokuji` |

## Availability mapping
- `p.stock` has class **`preorder-soon`** (text `"Précommande à venir"`) -> `Availability.COMING_SOON`  (pre-order **announced, not yet orderable** — this is the authoritative, locale-independent signal: a dedicated CSS class the theme's own stylesheet keys off, found via `.woocommerce div.product.outofstock .stock.out-of-stock.preorder-soon` in the page's CSS)
- container class `outofstock` + stock text contains `"terminée"` (`"Précommande terminée"`) -> `Availability.OUT_OF_STOCK`  (pre-order window closed / no longer available under that listing)
- container class `outofstock` + stock text contains `"Rupture"` (`"Rupture de stock"`) -> `Availability.OUT_OF_STOCK`  (plain sold out)
- container class `outofstock` + none of the above matched -> `Availability.OUT_OF_STOCK`  (safe default for any other out-of-stock wording)
- container class `instock` + `a.add_to_cart_button` text contains `"Précommander"` (`"Précommander !"`) -> `Availability.PREORDER`  (pre-order **open — orderable now**)
- container class `instock` + `a.add_to_cart_button` text is `"Ajouter au panier"` -> `Availability.IN_STOCK`  (fully released, ordinary add-to-cart)
- container class `instock` + button text is `"Voir le produit"` **or the button is missing** -> `Availability.PREORDER`  (seen only on products that require an option/variant pick before add-to-cart — e.g. a language choice via the "WooCommerce Advanced Product Fields" plugin; every observed case in the fixtures is still tagged `product_cat-precommandes` and `instock`, i.e. still an open pre-order, just not one-click-addable from the grid)
- neither `instock` nor `outofstock` class present on the container -> `Availability.UNKNOWN`

**Orderability signal (state which field decides it):** the container's own WooCommerce
stock-state class (`instock` vs `outofstock`) is the base signal, **refined** by the
`preorder-soon` class (which overrides an `outofstock` reading to `COMING_SOON` rather than
`OUT_OF_STOCK`) and by the add-to-cart button's own text (which splits an `instock` reading
into `PREORDER` vs `IN_STOCK`). There is no boolean `available:true/false` field like a
Shopify variant — it's this class/text combination.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** Confirmed on
> this site exactly as this warning describes: "Bundle Pokémon ME04 Chaos Ascendant – 6
> boosters" (id `47167`) already has a real price (`44,99 €`) while its stock line reads
> `"Précommande à venir"` (`preorder-soon` class) and it is `outofstock` with **no**
> add-to-cart button at all — a price alone does not make it orderable. That product is
> `COMING_SOON`, not `PREORDER`. Compare "Display Pokémon m6 Storm Emeralda" (id `48476`),
> which is `instock` with a `"Précommander !"` button — that one is the genuinely open,
> orderable `PREORDER`. Collapsing both into `PREORDER` would mean the
> `COMING_SOON → PREORDER` transition never happens for the first product when its
> pre-order actually opens, so the `PREORDER_OPEN` Discord alert would silently never fire
> for it.

## Implementation notes / gotchas
- **Not Shopify** — this is WooCommerce (confirmed via `wp-content`, `woocommerce_uploads`
  in `robots.txt`, and WooCommerce's own CSS classes throughout: `product_cat-*`,
  `instock`/`outofstock`, `woocommerce-Price-amount`). Do **not** set `throttle_group` or
  `impersonate` — plain `requests` via `self.get()` works fine (verified with both `curl`
  and `requests` from the same host, both `200`).
- **www → apex redirect.** `https://www.pokuji.fr/` 301s to `https://pokuji.fr/`. Use the
  apex domain (`https://pokuji.fr`) as `base_url` and in the listing URL directly to avoid
  paying an extra redirect round-trip on every one of the ~288 daily runs.
- **A JSON-LD `ItemList` exists on the page (`<script type="application/ld+json"
  class="saswp-schema-markup-output">`) but do NOT use it as the primary source.** It looks
  tempting (`Product`/`Offer` schema with `sku`, `price`, `availability`, `image`) but two
  problems rule it out: (1) it only lists **9** of the 20 products actually on the page —
  it is a "featured/recent" cap from the "Schema & Structured Data For WP" plugin, not the
  full listing; (2) its `availability` is bare `schema.org/InStock` /
  `schema.org/OutOfStock` — it **collapses** the `COMING_SOON` (`preorder-soon`) vs.
  `OUT_OF_STOCK` (`"Précommande terminée"` / `"Rupture de stock"`) distinction this project
  needs into a single `OutOfStock` value. Parse the HTML loop grid instead; it has the fine
  distinction and full coverage.
- **`self.absolute()` is effectively a no-op here** — every href/img URL on the listing is
  already a full `https://pokuji.fr/...` URL, not a relative path. Still fine (and cheap)
  to route everything through `self.absolute()` per convention, in case that ever changes.
- **Multi-game catalogue, no `game_hint`.** Unlike a single-game import store, pokuji sells
  Pokémon, One Piece, Magic, Lorcana, Naruto Mythos, Dragon Ball, Cyberpunk TCG, Riftbound,
  Yu-Gi-Oh, Topps, etc. all under the same `précommandes` feed. Yield every block found —
  the engine's central keyword/game filter drops what isn't Pokémon/One Piece. Do **not**
  set `game_hint`.
- **Encoding:** the fixture is plain UTF-8 (no ISO-8859-1 gotcha like `ultrajeux`); reading
  it as text in tests is fine.
- **Rating/review widget noise:** each block also renders a "Noté X sur 5" star-rating
  shortcode widget with a handful of inline SVGs — harmless, just don't accidentally
  `select_one('a')` and grab the `"#reviews"` anchor instead of the title link; scope every
  selector to `h3.product_title a` / `a.add_to_cart_button` specifically, not a bare `a`.
- **`sold-individually` / `first` / `last` classes** are just WooCommerce/Elementor grid
  layout markers on some containers (position-in-row hints) — ignore them, they carry no
  product-state meaning.

## Suggested skeleton
```python
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

POST_ID_RE = re.compile(r"^post-(\d+)$")
CATEGORY_NOISE = {
    "cartes-a-collectionner-tcg", "cartes", "precommandes",
    "promos", "promotions", "promos-flash", "1-boutique-pokuji",
}


@register
class Pokuji(BaseScraper):
    name = "pokuji"
    base_url = "https://pokuji.fr"          # apex — www redirects here
    list_url = "https://pokuji.fr/produits/precommandes/"

    def fetch(self) -> Iterable[Product]:
        page = 1
        while True:
            url = self.list_url if page == 1 else f"{self.list_url}page/{page}/"
            html = self.get(url)
            soup = self.soup(html)

            blocks = soup.select("div.e-loop-item.product")
            if not blocks:
                break

            for block in blocks:
                product = self._parse_block(block)
                if product is not None:
                    yield product

            if not soup.select_one("a.page-numbers.next"):
                break
            page += 1

    def _parse_block(self, block) -> Product | None:
        classes = block.get("class", [])
        product_id = next(
            (m.group(1) for c in classes if (m := POST_ID_RE.match(c))), None
        )
        title = block.select_one("h3.product_title a")
        if not product_id or not title:
            return None

        href = title.get("href", "")
        name = title.get_text(strip=True)

        price_tag = block.select_one("p.price .woocommerce-Price-amount bdi")
        price = price_tag.get_text(" ", strip=True) if price_tag else None

        img = block.select_one("img")
        image_url = None
        if img:
            src = img.get("data-lazy-src") or img.get("src")
            image_url = self.absolute(src) if src else None

        category = ", ".join(
            c[len("product_cat-"):] for c in classes
            if c.startswith("product_cat-") and c[len("product_cat-"):] not in CATEGORY_NOISE
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            price=price,
            availability=self._availability(block, classes),
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _availability(block, classes) -> Availability:
        stock_p = block.select_one("p.stock")
        stock_classes = stock_p.get("class", []) if stock_p else []

        if "outofstock" in classes:
            if "preorder-soon" in stock_classes:
                return Availability.COMING_SOON
            return Availability.OUT_OF_STOCK
        if "instock" in classes:
            btn = block.select_one("a.add_to_cart_button")
            btn_text = btn.get_text(strip=True) if btn else ""
            if "Précommander" in btn_text:
                return Availability.PREORDER
            if btn_text == "Ajouter au panier":
                return Availability.IN_STOCK
            # "Voir le produit" or no button: still instock, needs a variant/option pick
            return Availability.PREORDER
        return Availability.UNKNOWN
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "pokuji" to SITES in config.py
- [ ] Write sites/pokuji.py per field mapping above
- [ ] Add tests/test_pokuji.py asserting parse of fixtures/pokuji.html (page 1: instock
      PREORDER/IN_STOCK cases) and fixtures/pokuji_page2.html (page 2: COMING_SOON via
      `preorder-soon`, and OUT_OF_STOCK via "Précommande terminée"/"Rupture de stock")
- [ ] Verify: `.venv/bin/python run.py --site pokuji --dry-run`
- [ ] Confirm pre-order states are split: "Précommande à venir" (`preorder-soon` class,
      outofstock, no button) -> COMING_SOON, "Précommander !" button (instock) -> PREORDER
      (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm the per-run request count matches the Request budget (~2 requests/run:
      one listing, its real page cap of 20/page, no per-game leaf-category fetches, no
      throttle_group/impersonate needed — this is plain WooCommerce, not Shopify)
