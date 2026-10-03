# Site spec: fantasysphere

- **Base URL:** `https://www.fantasysphere.net` (bare `fantasysphere.net` also serves the
  same content directly — no redirect either way — but `www` is used consistently by the
  site's own canonical/`next`/`prev` links, so it's the one to standardize on)
- **Listing URL(s):**
  - `https://www.fantasysphere.net/jeux-de-cartes-a-collectionner/pokemon/` (Pokémon, all
    sealed products + accessories + singles under the Pokémon tree; paginated)
  - `https://www.fantasysphere.net/jeux-de-cartes-a-collectionner/one-piece-tcg/` (One
    Piece, same shape; paginated)
  - `https://www.fantasysphere.net/preorder` (site-wide "Précommandes" listing, every game
    mixed together; single page today) — needed to disambiguate two availability states
    that read identically elsewhere, see Availability mapping below
- **Rendering:** server-rendered HTML (plain PHP; `PHPSESSID` cookie, `nginx`, no
  CDN/WAF). Product names, prices and badges are directly in the raw HTML — confirmed with
  a plain `requests.get()` (no special headers, no TLS fingerprinting concern): `200`,
  full page body. No JSON API found (checked `main.min.js` for `/ajax/*` endpoints — only
  `/ajax/basket/add/yes` for cart mutations, nothing listing-shaped). No headless browser
  needed.
- **robots.txt / rate limits:** `Allow: /` broadly; disallows only `/category/r/*`,
  `/product/r/*` (review-sort variants), `/*sort=*`, `/*stock=*`, `/*spec_val*`,
  `/*min-price=*`, `/*max-price=*`, `/*redir=*`, `/search`, `/admin/` — none of which this
  plan touches (the three listing URLs above and their `?page=N` pagination are all
  allowed). No documented rate limit; treat it like any other unknown-limit retailer (the
  framework's default per-host `RATE_LIMIT_DELAY` applies). Not a Shopify site — no
  `throttle_group`/`impersonate` needed.
- **Games covered & how distinguished:** the two per-game top-level category URLs already
  scope Pokémon vs One Piece by URL path, so `category` can be set from the listing source
  (`"Pokémon"` / `"One Piece"`). The `/preorder` listing mixes every game the shop carries
  (Yu-Gi-Oh!, Digimon, Dragon Ball, Gundam, Palworld, Flesh & Blood, etc. observed at
  recon time — zero Pokémon/One Piece items were live today) so its products are yielded
  with no forced category; the central engine's `GAME_KEYWORDS` (`"pokemon"`/`"pokémon"`,
  `"one piece"`/`"one-piece"`) reliably classifies them from the product **name**, which
  always carries the game name (e.g. `"... - Pokémon - FR"`, `"One Piece Card Game - TCG
  - ..."`). Do **not** set a class-level `game_hint` — this scraper covers both games from
  different URLs, exactly like `ultrajeux`.

## Pagination

Query param `?page=N`, 1-indexed, `N=1` is the bare URL with no query string. Page size is
fixed at **52 products/page** — no page-size override was found (`?n=`, `?limit=`,
`?per_page=` all silently ignored; the filter form only exposes a `sort` param with
`name_ASC/DESC`, `price_ASC/DESC` — no "newest first" option, so there is no way to read
just a "what's new" slice and stop early).

**Stop condition — do not just loop until a page returns 0 products.** Requesting a page
number past the real last page does **not** 404 or come back empty: it silently falls back
to serving **page 1's content again** (verified: `?page=6` on the 5-page Pokémon listing
returned the exact same 52 products, byte-identical hrefs, as the bare `?page=1` URL — an
naive "stop when `page > 6` gives 0 blocks" loop would instead loop forever re-scraping
page 1). The reliable signal is the `<link rel="next" href="...">` tag in `<head>`: present
on every page except the last. Loop `page = 1, 2, ...`, parse blocks, then stop **after**
processing the current page if no `<link rel="next">` is present. (`<link rel="prev">` is
present on every page except page 1 — useful as a sanity check but not needed for the stop
condition.)

At recon time: Pokémon category shows "**229 produits**" → 5 pages (52×4 + 21). One Piece
category shows "**147 produits**" → 3 pages (52×2 + 43). The `/preorder` listing shows
"**25 produits**", one page, no `rel="next"` at all — loop the same way, it will just stop
after page 1.

## Request budget

- **Listings to fetch per run:** 3 listings — the Pokémon category, the One Piece
  category, and the site-wide `/preorder` listing — each paginated per the stop condition
  above.
- **Max page size used:** 52/page, which is the platform's fixed, non-configurable page
  size (no `?n=`/`?limit=`/`?per_page=` override exists — tested and confirmed ignored).
- **Estimated requests per run:** **9** = 5 pages (Pokémon) + 3 pages (One Piece) + 1 page
  (`/preorder`, single page today, loop is generic so it grows automatically if the site
  ever adds a second page). This is on the higher side versus a lean Shopify JSON site
  (~4/run) but is the smallest set that keeps full catalogue coverage on a platform with no
  bulk JSON endpoint and no bigger page size — see "Redundant listings dropped" for what
  was tried and rejected as *not* smaller.
- **Redundant listings dropped:**
  - **A larger `?n=`/`?limit=` page size** was tried (`?page=1&n=200`) and had no effect —
    still exactly 52 products back. Not available on this platform.
  - **Sorting by "newest" and only reading page 1** was considered (would cut both category
    listings to 1 request each) but the `sort` dropdown only offers `name_ASC/DESC` and
    `price_ASC/DESC` — no date-added option — so there is no way to bound the scrape to
    "just the new stuff" from the category pages; full pagination is required for full
    coverage.
  - **Dropping `/preorder` as redundant with the two category listings was considered and
    rejected** — see the ⚠️ note in Availability mapping below for exactly why it is
    load-bearing, not optional: the category listings alone cannot tell a pending
    (not-yet-orderable) pre-order apart from an ordinary sold-out item, both of which render
    with the identical `outofstock`/`rupture` badge. The `/preorder` listing is scoped to
    pre-order-tagged products only, so anything found there (whichever badge it carries) is
    known to be a pre-order; that one extra request is what makes `COMING_SOON` vs
    `OUT_OF_STOCK` distinguishable without opening every single product page (which would
    turn 9 requests/run into 300+).
  - **A combined "all games" top-level listing**
    (`/jeux-de-cartes-a-collectionner/`) exists but was rejected: it mixes in Yu-Gi-Oh!,
    Magic, Digimon, Dragon Ball, Lorcana, etc. at a much larger total count, for zero
    additional Pokémon/One Piece coverage over the two per-game category URLs (which
    already filter by game via the URL path itself) — strictly more requests for the same
    target-game yield.
- **Dedup note:** not applicable here — none of the three listing URLs are discovered
  dynamically; all three are hardcoded constants. (If a future revision adds per-subcategory
  discovery from the nav — e.g. `booster-pokemon`, `coffret-pokemon`, etc. — note that the
  same subcategory `href` appears twice per nav entry, once as the dropdown link and again
  wherever else it's referenced, so any such list must be deduped with
  `list(dict.fromkeys(urls))` before fetching. Not needed for the plan above.)

## Product container

Selector: `article.product-item-list` (52 products/page on the Pokémon and One Piece
category fixtures; 25 on the `/preorder` fixture, single page)

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | last path segment of the product URL (everything after the final `/`, e.g. `href.rstrip("/").rsplit("/", 1)[-1]`) | `"boite-de-36-boosters-mega-evolution-nuit-noire-me05-pbl-pokemon-fr-10045232"` | **Not** a bare numeric id — most slugs end in a trailing product-id number (`-10045232`) but not all do (5/52 One Piece products on the fixture have a purely-textual slug with no trailing digits, e.g. `/product/pokemon-tri-pack-ecarlate-et-violet-evolutions-a-paldea-sv02-ev02-forgerette-vrombi-fr`). The full slug is always present and always unique site-wide, so use it directly rather than trying to regex out a numeric suffix that isn't always there. |
| name          | `a.product-item-name-link["title"]` — i.e. `block.select_one(".product-item-name a")["title"]` | `"Bundle 6 Boosters - Mega-Evolution : Nuit Noire [ME05][PBL] - Pokémon - FR"` | **Use the `title` attribute, not `get_text()`** — the visible link text is hard-truncated at ~64 chars with a trailing `"..."` (e.g. renders as `"Bundle 6 Boosters - Mega-Evolution : Nuit Noire [ME0..."`), which would silently drop the language/set tag on longer names (see the "Truncated listing titles" project lesson). `title` always carries the untruncated name. |
| url           | same `<a>`'s `href`, via `self.absolute()` | `"https://www.fantasysphere.net/product/bundle-6-boosters-mega-evolution-nuit-noire-me05-pbl-pokemon-fr-10045235"` | Relative on the page (`/product/...`); `self.absolute()` resolves it. |
| price         | `.product-item-prices-wrapper .product-item-price.promo` if present, else `.product-item-prices-wrapper .product-item-price` | `"39,90 €"` | Two-span structure on discounted items: `span.product-item-price.base` (crossed-out original) + `span.product-item-price.promo` (current, after-discount price) — **check `.promo` first**, same pattern as `ultrajeux`'s `span.prix`. Plain items have a single `span.product-item-price` with no modifier class. No "coming soon, no price yet" example was observed in any of the three fixtures — every sampled product (including every current pre-order) has a real numeric price; availability is decided from the badge/preorder-list signal below, not from price presence. |
| release       | — | `None` | Not available on any listing page. The release date (`"Date de sortie : DD/MM/YYYY"`) only appears on individual **product** pages, which are not fetched by this plan (fetching all ~400 product pages just for a date string would blow the request budget by 40×). Leave `None`. |
| availability  | derived — see mapping below | `Availability.PREORDER` | |
| image_url     | `img.product-image["src"]`, via `self.absolute()` | `"https://www.fantasysphere.net/assets/uploads/products/pro-binder-premium-pikachu-ultra-pro-pokemon-12-cases-480-6a6898fa6e446.jpg"` | A `<picture>` also offers a `.webp` variant via `<source srcset>`; the plain `.jpg` from `img.product-image[src]` is simpler and sufficient. |
| category      | `"Pokémon"` / `"One Piece"` literal, set by which listing URL the block came from; `None`/omit for blocks from `/preorder` (mixed games, no per-block category label available) | `"Pokémon"` | No per-product category label exists inside a listing block on any of the three pages (unlike `ultrajeux`'s `span.main_bloc_article_titre`) — the two category-page listings are already scoped to one game by URL, so hardcode the string per listing; `/preorder` isn't scoped, so leave it unset and let the central name-based game detection do the work (it does — see "Games covered" above). |

## Availability mapping

The site exposes exactly **four** listing-badge states (`span.product-item-label`, read via
its second CSS class):

| Badge class | Badge text | Where seen |
|---|---|---|
| *(none)* | *(none)* | plain in-stock item |
| `new` | `new` | recently added item, still in stock |
| `promo` | `- N%` | discounted item, still in stock |
| `preorder` | `précommande` | pre-order — **only ever seen on `/preorder`** at recon time |
| `outofstock` | `rupture` | **ambiguous — see ⚠️ below** |

- *(none)*, `new`, `promo` (on a Pokémon/One Piece category page) -> `Availability.IN_STOCK`
- `outofstock` (`rupture`), on a **category** page, for a slug **not** also present in the
  `/preorder` listing's crawl -> `Availability.OUT_OF_STOCK` (an ordinary sold-out item,
  confirmed on the fixture: `tri-pack-3-boosters-collection-illustration-premiers-partenaires-serie-2-pokemon-fr-10044299`
  has **no** "Cet article est en précommande" text on its own product page — it is not a
  pre-order at all, just sold out)
- `outofstock` (`rupture`), for a slug that **is** present in the `/preorder` listing's crawl
  (regardless of which badge it carries on the category page) -> `Availability.COMING_SOON`
  (pre-order announced, not currently orderable — confirmed on the fixture:
  `boite-de-12-boosters-mastery-pack-warrior-flesh-blood-fab-en-10045664`'s own product page
  has the "Ajouter au panier" button hidden — `class="... d-none in-stock"` — with the
  "rupture de stock" message shown instead, `class="... out-stock "` with **no** `d-none`)
- `preorder` (`précommande`), anywhere -> `Availability.PREORDER` (open, orderable now —
  confirmed on the fixture: `boite-de-24-boosters-au-dela-du-courage-yu-gi-oh-betb-fr-10045704`'s
  product page has the "Ajouter au panier" button **visible** — no `d-none` — and the
  "rupture de stock" message hidden — `class="... out-stock d-none"`)

**Orderability signal (state which field decides it):** on a product's own page, the
`#submitBasketAdd` "Ajouter au panier" button carries a `d-none` class when the item cannot
currently be added to the basket, and its sibling `<span class="text-danger ... out-stock">`
("En rupture de stock") carries `d-none` in the opposite case — exactly one of the pair is
visible at a time. **This scraper never needs to fetch a product page to read that signal
directly** — the `/preorder` listing's own badge (`preorder` vs `outofstock`) already
encodes exactly this button state for every pre-order product, which is why keeping that
one extra request in the plan (see Request budget) is what makes the distinction possible
from listing pages alone.

> ⚠️ **This is the site's central gotcha.** The two per-game category listings render an
> **identical** `outofstock`/`rupture` badge for two semantically different situations: a
> plain sold-out in-catalogue item (`OUT_OF_STOCK`) and a pre-order that hasn't opened yet
> or already re-closed (`COMING_SOON`) — there is no third badge, no data attribute, and no
> per-item JSON-LD on the listing page that tells them apart. The only place the site
> exposes "this specific product is a pre-order" as a fact is the `/preorder` listing (whose
> scope, by definition, is pre-order-tagged products only). **Build the set of pre-order
> slugs from `/preorder` first, then classify every `outofstock` slug you see on the two
> category listings against that set** — in the set → `COMING_SOON`, not in the set →
> `OUT_OF_STOCK`. Skipping the `/preorder` fetch (e.g. to save one request) silently
> collapses `COMING_SOON` into `OUT_OF_STOCK` for every pending Pokémon/One Piece pre-order,
> which — per the general framework warning — would never let a `COMING_SOON -> PREORDER`
> transition fire and would leave `PREORDER_OPEN` alerts dead for this site. Do **not**
> classify a `précommande`-badged item as anything other than `PREORDER`, and do **not**
> classify an `outofstock` item as `PREORDER` just because it happens to have a price — a
> real price is present in both the open and pending cases on this site (see the field
> mapping's price row), so price alone proves nothing about orderability here.

## Implementation notes / gotchas

- **Truncated names**: always read `title`, never `get_text()`, on `.product-item-name a`
  (see field mapping table).
- **IDs are slugs, not always numbers**: don't regex out a trailing digit run and skip
  blocks that lack one (per `ADDING_A_SITE.md`'s "skip blocks with no derivable stable id"
  guidance) — a handful of real products (5/52 on the One Piece fixture) have no trailing
  number at all; using the full slug avoids discarding them.
- **Pagination trap**: requesting a page past the last one does not stop the loop by
  itself (see Pagination section) — must check `<link rel="next">`, not "0 blocks
  returned" or "page number too high".
- **Overlap across the three listings is expected and harmless**: a Pokémon pre-order will
  legitimately appear in both the Pokémon category listing and the `/preorder` listing in
  the same run, with the same `id` (slug) both times. The core engine dedupes by
  `site:id`, so yielding it twice in one `fetch()` call is not a bug — just don't build any
  local "have I seen this id already this run" logic in the scraper itself (not your job;
  see `ADDING_A_SITE.md` → "What you do NOT do").
- **No Cloudflare/WAF/TLS concerns**: plain `requests` via `self.get()` works fine; no
  `impersonate` or `throttle_group` needed.
- **Encoding**: UTF-8 (`content-type: text/html; charset=UTF-8` header) — no special
  handling needed, unlike `ultrajeux`'s ISO-8859-1.
- **No release-date data from listings** — `release` is always `None` from this scraper
  (see field mapping). Acceptable per the `Product` contract (optional field).

## Suggested skeleton

```python
from __future__ import annotations

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register


@register
class FantasySphere(BaseScraper):
    name = "fantasysphere"
    base_url = "https://www.fantasysphere.net"

    _POKEMON_URL = "https://www.fantasysphere.net/jeux-de-cartes-a-collectionner/pokemon/"
    _ONE_PIECE_URL = "https://www.fantasysphere.net/jeux-de-cartes-a-collectionner/one-piece-tcg/"
    _PREORDER_URL = "https://www.fantasysphere.net/preorder"

    def fetch(self) -> Iterable[Product]:
        # 1. Build the pre-order slug -> "open?" map from /preorder first, so the
        #    category-listing pass below can disambiguate outofstock badges.
        preorder_open: dict[str, bool] = {}
        for slug, badge in self._paginate(self._PREORDER_URL):
            preorder_open[slug] = badge == "preorder"

        # 2. Walk each per-game category listing, classify with the map above.
        for category_label, url in (
            ("Pokémon", self._POKEMON_URL),
            ("One Piece", self._ONE_PIECE_URL),
        ):
            for block, slug, badge in self._paginate_blocks(url):
                yield self._parse_block(block, slug, badge, preorder_open, category_label)

        # 3. Also yield straight from /preorder itself (covers any pre-order not yet
        #    linked into its game category, and is where non-Pokémon/One Piece rows get
        #    filtered out centrally by keyword/game detection).
        for block, slug, badge in self._paginate_blocks(self._PREORDER_URL):
            yield self._parse_block(block, slug, badge, preorder_open, category_label=None)

    def _paginate_blocks(self, list_url):
        page = 1
        while True:
            url = list_url if page == 1 else f"{list_url}?page={page}"
            html = self.get(url)
            soup = self.soup(html)
            for block in soup.select("article.product-item-list"):
                a = block.select_one(".product-item-name a")
                if not a or not a.get("href"):
                    continue
                slug = a["href"].rstrip("/").rsplit("/", 1)[-1]
                label = block.select_one(".product-item-label")
                badge = label.get("class", [None, None])[-1] if label else None
                yield block, slug, badge
            if not soup.select_one('link[rel="next"]'):
                break
            page += 1

    def _parse_block(self, block, slug, badge, preorder_open, category_label):
        a = block.select_one(".product-item-name a")
        name = a.get("title") or a.get_text(strip=True)
        wrap = block.select_one(".product-item-prices-wrapper")
        price_tag = (
            wrap.select_one(".product-item-price.promo") or wrap.select_one(".product-item-price")
        ) if wrap else None
        price = price_tag.get_text(strip=True) if price_tag else None
        img = block.select_one("img.product-image")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        if badge == "preorder":
            availability = Availability.PREORDER
        elif badge == "outofstock":
            availability = (
                Availability.COMING_SOON if slug in preorder_open else Availability.OUT_OF_STOCK
            )
        else:
            availability = Availability.IN_STOCK

        return Product(
            id=slug,
            name=name,
            url=self.absolute(a["href"]),
            price=price,
            availability=availability,
            image_url=image_url,
            category=category_label or "",
        )
```

(Sketch only — the implementation agent should reconcile the two-pass structure above,
particularly building `preorder_open` before the category passes, and decide whether
`_paginate_blocks` on `/preorder` should run once and be reused for both the map-building
and the yielding pass rather than fetching it twice.)

## Ready-to-go checklist for the implementation agent

- [ ] Add "fantasysphere" to SITES in config.py
- [ ] Write sites/fantasysphere.py per field mapping above
- [ ] Add tests/test_fantasysphere.py asserting parse of fixtures/fantasysphere.html,
      fixtures/fantasysphere_one_piece.html and fixtures/fantasysphere_preorder.html
- [ ] Verify: `.venv/bin/python run.py --site fantasysphere --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON,
      open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN) —
      **this requires cross-referencing the `/preorder` listing's slugs against each
      category listing's `outofstock` badges, per the ⚠️ note above**; do not skip fetching
      `/preorder` to save a request.
- [ ] Confirm the per-run request count matches the Request budget (9: 5 Pokémon pages + 3
      One Piece pages + 1 `/preorder` page), pagination stops on missing
      `<link rel="next">` rather than an empty-page/page-count heuristic, and no
      dynamically-discovered URLs are fetched (none are used in this plan).

## Update 2026-10-03 — Japanese tree, excluded classes, page cap

The coverage audit of 2026-10-03 found three things this spec got wrong or did not cover:

- **"Two per-game listings cover the catalogue" no longer holds.** The separate
  "Produits & Cartes en Japonais" tree (`/produits-cartes-en-japonais/…`) is a child of
  neither listing: 25 Pokémon JP booster boxes (M4, M3, M1L orderable) and 11 One Piece
  JP ones (OP16 orderable) were never fetched. The scraper now also reads six *sealed*
  sub-categories of it — Pokémon `boites-de-booster-…`, `booster-…`, `coffrets-…`,
  `deck-…`; One Piece `…-boite-de-booster`, `…-booster` — never the parents, whose
  binders/deck boxes/playmats/sleeves are pure excess. Products from them carry
  `language="jp"` and the branch's game label as `category`. One page each today
  (52/page), so ~15 requests/run instead of 9. Dry-run 2026-10-03: 374 fetched,
  351 tracked, 81 of them Japanese.
- **Excess.** The per-game listings mix in ~120 graded cards and accessories. The block
  carries no category, so `sites/fantasysphere.py:is_excluded` drops them on title
  tokens (graded: `carte gradée`, `[PSA`/`[BGS`; accessory: protège-cartes, sleeves,
  portfolio, classeur, binder, deck box, playmat, tapis de jeu, sound loader, Ultra Pro),
  unless a sealed-container word is also present. Checked against every fantasysphere row
  in `history.db`: all 111 rows typed accessory/single/other-merch drop, no sealed-typed
  row does.
- **Pagination cap.** `MAX_PAGES = 15` now bounds the `rel="next"` walk (warns when hit).
