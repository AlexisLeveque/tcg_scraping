# Site spec: blazingtail

- **Base URL:** `https://www.blazingtail.fr`
- **Listing URL(s):** a single curated category page —
  `https://www.blazingtail.fr/2060-nouveautes?resultsPerPage=32`
  This is category id `2060`, whose own nav label (confirmed in the fixture, see
  `fixtures/blazingtail.html:1586`) is literally **"Nouveautés et Précommandes"** ("New
  releases & Pre-orders") — the site's own hand-curated feed of what's new/pre-orderable,
  mixing **both** Pokémon and One Piece products together.
- **Rendering:** server-rendered HTML (PrestaShop 1.7). Plain `curl` with a standard
  browser UA returns the fully-populated product grid — no JS execution needed. Tried
  `&from-xhr=1` (the usual PrestaShop ajax-JSON escape hatch) — it returned the **same
  full HTML document**, not JSON, so this theme doesn't support that shortcut. Not needed
  anyway: the plain HTML page is already a single, small (~210 KB) request.
- **robots.txt / rate limits:** Standard PrestaShop-generated `robots.txt`. Disallows
  crawling of `?order=`, `?tag=`, `?id_currency=`, `?search_query=`, `?back=`, `?n=`,
  `?q=` and various `controller=` account/checkout pages — **none of these apply** to our
  target URL or the `resultsPerPage` param we use (not `?n=`, which is PrestaShop's old
  URL-rewritten items-per-page alias; `resultsPerPage` is the modern query-string form and
  is not disallowed). No crawl-delay directive, no sitemap listed. Site sits behind
  Cloudflare (`server: cloudflare`) but no challenge/block was encountered with a plain
  browser UA — every recon request returned a clean `200`.
- **Games covered & how distinguished:** Blazing Tail is a Pokémon-focused shop (boosters,
  displays, ETB, coffrets, cartes à l'unité) that **also** carries a small One Piece Card
  Game section (cards + displays, mostly Japanese imports). No `game_hint` — the
  `2060-nouveautes` listing already mixes both games (confirmed live: of the 16 products in
  the fixture, 14 are Pokémon and 2 are One Piece), and every product name is
  self-describing ("Pokémon – …" / "One Piece …" / "Carte One Piece …"), so the engine's
  central name-based game detection (`scraper/filters.py`) works without help. Every
  standalone One Piece category found during recon (`2057-cartes-one-piece`,
  `2059-display-one-piece`) is a strict subset of what already surfaces through
  `2060-nouveautes` when new — see "Redundant listings dropped".

## Pagination

**Current (2026-12-27) — everything below this paragraph is history.** Since
2026-12-26 ~21:05 Cloudflare answers a JS challenge (403, `cf-mitigated: challenge`) to
**any URL carrying `page=`**, `page=1` included, to `requests` and to a Chrome TLS
fingerprint alike; the same listings without it return 200 from the same box. So the
scraper sends **one request per listing, `?resultsPerPage=96`, no `page`** (32 for the
~27,000-product `1325` Japanese category, whose first items only are wanted). Tested on
`1324-coffret-pokemon` (76 products, the largest): 96 → 200 with all 76; 100 → 403.
In-stock items are listed first. A listing showing fewer products than its own
"Il y a N produits" total logs a truncation warning;
`1325` and `1326` (Chinese, 13,776 products on 2026-12-29, 19 of them in stock) are always
cut among sold-out singles, so they warn only if the last product read is not sold out.
12 requests/run.

Query params (standard PrestaShop 1.7 theme): `?resultsPerPage=N&page=M`.
- `resultsPerPage` confirmed to work up to at least **1000** (tested `300` and `1000`
  against multiple categories, including the 49-product `1324-coffret-pokemon` category —
  both overrides returned all 49 in one page, vs. the site's own default of 32/page).
  No server-side rejection was observed at any tested value at recon time.
  **Superseded 2026-09-11:** from ~2026-09-07 the origin (Apache's "You don't have
  permission to access this resource", behind Cloudflare) answers **403** to
  `resultsPerPage=300` while the homepage, the bare listing, `?page=1`,
  `resultsPerPage=12` and `resultsPerPage=36` all return 200 from the same box with the
  same headers — a URL rule, not an IP or fingerprint block (1,030 consecutive failures
  before it was noticed). The scraper now asks for **32**, the shop's own default —
  verified live the same day: `run.py --site blazingtail --dry-run` with
  `resultsPerPage=32` → `fetched 15, 15 tracked, 15 event(s) in 0.3s`, matching the
  15 products the listing showed from an outside IP.
  Never raise it back to a "give me everything" value.
- `page` is the classic 1-based page index (confirmed via the `?page=2` link rendered on
  the 49-product coffret category at its default page size). The `2060-nouveautes` listing
  itself only ever holds a handful of products (16 at recon time) — comfortably under any
  `resultsPerPage` value — so in practice this scraper needs **exactly one page, one
  request**. Implement the `page` loop anyway (stop when `soup.select("article.product-miniature")`
  is empty, or when the "Affichage X-Y de Z article(s)" total is already fully covered) so
  it self-scales if the curated list ever grows past whatever `resultsPerPage` value is
  used — but expect it to never trigger in normal operation.
- Stop condition: no `article.product-miniature` blocks on the page, **or** the pagination
  nav (`nav.pagination-container`) has no rendered "next" link inside
  `div.pagination-list-container nav`.
  As implemented (2026-09-11): stop on an empty page, a short page (< 32 blocks), or a
  page that adds **no new product id** (an out-of-range `page` answered with the last
  page again), and never fetch more than **10 pages** (warns if the cap is hit). The
  "next link" test is not used: at 32/page these three guards already bound the loop,
  and the loop is reachable at all only since the page size dropped from 300.

## Request budget

- **Listings to fetch per run:** **1** — `GET https://www.blazingtail.fr/2060-nouveautes?resultsPerPage=32`.
  This single page is the site's own "Nouveautés et Précommandes" feed and already contains
  both target games.
- **Max page size used:** `resultsPerPage=32` — the shop's own default, above the observed
  live need (15–16 items). Was 300 until 2026-09-11, when the origin started refusing it
  (see Pagination); the page loop covers any growth past 32.
- **Estimated requests per run:** **1** = 1 listing × 1 page (16 products < 32). No
  discovery request needed — the listing URL is static and hardcoded, not
  dynamically-discovered from a nav page.
- **Redundant listings dropped:**
  - **Per-type Pokémon categories** (`1318-booster-pokemon`, `1319-etb-pokemon`,
    `1320-tripack-pokemon`, `1321-display-pokemon`, `1323-upc-pokemon`,
    `1324-coffret-pokemon`, `1344-pokebox-pokemon`, plus ~40 set/character sub-categories
    in the footer nav) — rejected. These are the site's **full catalogue** (e.g. 49 items
    in coffret alone, mostly long-released/OUT_OF_STOCK sets — confirmed 19-22
    `out_of_stock`-badged items per category sampled), not a "new/pre-order" feed. Scraping
    even just the 5 largest of these would cost 5+ requests/run for ~180 mostly-irrelevant
    (already-released, long OUT_OF_STOCK) products, working against the project's stated
    goal (catch **hot pre-orders** before they sell out) while multiplying the per-run
    request count by 5-40×. The curated `2060-nouveautes` page already surfaces exactly the
    new/pre-order items this scraper exists to catch.
  - **`2057-cartes-one-piece` (One Piece root category, 12 products)** — rejected as a
    *second* listing. Confirmed it aggregates its `2059-display-one-piece` subcategory too
    (PrestaShop "show subcategory products" theme option is on), so it's the full One Piece
    catalogue, same reasoning as the Pokémon per-type categories above: mostly
    already-released items, not specifically new/pre-order ones. The 2 One Piece items
    that *are* new/pre-order right now (a promo card and the OP17 display) both already
    appear in `2060-nouveautes` — confirmed by id match (80366, 80613 present in both the
    nouveautes fixture and the 2057 category fixture).
  - **A `?from-xhr=1` "ajax" variant** — tried, returned identical full HTML (not a leaner
    JSON payload), so there is no cheaper alternative representation of this page to use
    instead.
- **Dedup note:** Not applicable — the single listing URL is hardcoded, not
  dynamically discovered from a nav/menu page, so there is nothing to dedupe.

**Known trade-off (documented, not fixed):** because `2060-nouveautes` is a *hand-curated*
"what's new" list, a product could in principle be manually removed from it by the shop
owner some time after release, before our diff/state layer observes every intermediate
availability transition (e.g. a later restock after selling out). This mirrors the same
trade-off every "new arrivals" feed has; it's accepted here in exchange for keeping the
scraper at 1 request/run. If this ever proves to lose important restock signal in
practice, the next-cheapest fallback would be adding `1318-booster-pokemon` +
`1321-display-pokemon` + `1319-etb-pokemon` (the 3 highest-value product types) at the
cost of +3 requests/run — not implemented now since there's no live evidence it's needed.

## Product container

Selector: `article.product-miniature` (16 products in the fixture, verified 16/16 parse
cleanly with `data-id-product` present on every block).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `article["data-id-product"]` | `"77321"` | The PrestaShop base product id, stable and unique — **do not** use `data-id-product-attribute` (that's the pre-selected variant/combination id, e.g. `"62534"`, and varies with which illustration/attribute is shown by default). |
| name          | **JSON-LD `ItemList`**, joined on `url` (see "Truncated titles" below); falls back to `article.select_one("p.product-miniature__title")` | `"Monkey D. Luffy ST29-001 – One Piece Magazine Vol.21 Promo Card - en Japonais"` | The grid title is **truncated at ~64 chars** (3 of 16 products in the fixture). Do **not** use it as the primary source. |
| url           | `article.select_one("a.product-miniature__link")["href"]` | `"https://www.blazingtail.fr/77321-62534-tripack-pokemon-chaos-ascendant-me04.html#/11-illustration-aleatoire"` | Already absolute; `self.absolute()` is a no-op safety net. The `#/…` fragment selects the default-shown combination/illustration — harmless to keep as-is, dedup is by `id`, not `url`. |
| price         | `article.select_one("span.product-miniature__price")` `.get_text(strip=True)` | `"19,99 €"` | `None` if the span is absent (not observed live in the fixture — every sampled product has a price — kept as the defensive COMING_SOON fallback, see Availability). |
| release       | *(no structured field on the listing)* | `None` | No release-date text is exposed on the product-miniature block (unlike UltraJeux's `p.disponibilite`). Leave `release=None` — optional field, not worth an extra per-product page fetch to recover it. |
| availability  | derived (see mapping below) | `PREORDER` | Primary signal: the badge inside `ul.product-flags li` (`class` + text). Secondary/confirming signal: presence/absence of `div.available-combinations`. |
| image_url     | `article.select_one("img.product-miniature__image")["src"]` | `"https://www.blazingtail.fr/80539-default_m/tripack-pokemon-chaos-ascendant-me04.jpg"` | A larger version is available at `img["data-full-size-image-url"]` if a bigger image is ever wanted; the `src` (default/medium size) is fine for a Discord embed thumbnail. |
| category      | short type label derived from `name`, falling back to `img.product-miniature__image["alt"]` | `"Display"` | The block carries no category/type text (unlike UltraJeux's `span.main_bloc_article_titre`). Derive one short label (Display / ETB / Tripack / Coffret / Blister / …): it feeds the `f"{name} {category}"` matchers in `filters.py`, `deals.py` and `deal_alert.py`, and **both notifiers render `category` as the visible type field** (`notify/discord.py:150`, `notify/console.py:23`) — so it must stay short, never raw alt text. Check the **name first**: alt copy often mentions another type in passing ("Coffret avec 8 boosters"), which would mislabel a Coffret as a Booster. The alt is still needed as a fallback — the OP17 display's name states no type at all, and without it that product misses the One Piece display deal rule. |

## Availability mapping

The listing block carries a `ul.product-flags` with at most one `<li class="badge …">`
flag. Three classes were observed site-wide during recon: `badge new` (text
"Précommande"), `badge out_of_stock` (text "Indisponible"), and `badge pack` (text "Pack"
— a marketing bundle label, unrelated to stock/availability, ignore it for this purpose).

Confirmed against the fixture (16/16 blocks) plus 3 extra category fixtures fetched during
recon (`1319-etb-pokemon`, `1324-coffret-pokemon`, `1318-booster-pokemon`, 122 products
total sampled):

| badge class      | badge text     | price present | meaning (confirmed via product-page schema.org check) |
|---|---|---|---|
| `badge out_of_stock` | "Indisponible" | yes (last known price kept) | genuinely out of stock — confirmed `"availability": "https://schema.org/OutOfStock"` + no active add-to-cart on the product page for a sampled item (an old, long-released ETB, id 68113) |
| `badge new`       | "Précommande"  | yes | pre-order **open, orderable now** — confirmed `"availability": "https://schema.org/BackOrder"` + active `Ajouter au panier` button + on-page text *"Ce produit est en précommande. Votre commande sera expédiée dès sa disponibilité en stock."* for both sampled examples (id 80613, the OP17 One Piece display; id 80366, a One Piece promo card) |
| *(none)*          | —              | yes | in stock — confirmed `"availability": "https://schema.org/InStock"` + no pre-order banner on the product page for a sampled item (id 80476, "Display Nuit Noire ME05") |
| *(none)*          | —              | no  | not observed live anywhere in recon (every sampled product across 122 items has a price, even out-of-stock ones) — kept as the standard defensive fallback used by every other site spec in this project |

Mapping rules, in order:

- badge class contains `out_of_stock` → `Availability.OUT_OF_STOCK`.
- no price at all (`span.product-miniature__price` absent/empty) → `Availability.COMING_SOON`
  (defensive fallback — **not observed live** on this site at recon time; every sampled
  product across all fetched pages has a price, so no live example exists to confirm the
  wording that would accompany a genuinely-unpriced "announced but not yet orderable"
  listing. See gotcha below.)
- badge class contains `new` **and its label normalises to contain "precommande"** →
  `Availability.PREORDER` (**open, orderable now** — confirmed via product-page schema.org
  `BackOrder` + active add-to-cart, see table above). Match the **label as well as the
  class**: `new` is PrestaShop's built-in *new product* flag, whose visible text is a
  shop-configurable string that this shop has relabelled "Précommande". Keying on the class
  alone would turn a plain "Nouveau" badge on an in-stock item into a false
  `PREORDER_OPEN` alert (and a spurious `RELEASED` when it flipped back).
- otherwise (no badge, price present) → `Availability.IN_STOCK`.

**Orderability signal (state which field decides it):** the `ul.product-flags li` badge
**class** (`out_of_stock` / `new` / absent) is the field that drives this mapping directly
on the listing page — it was cross-checked against each product's own detail-page
`schema.org` `availability` value (`OutOfStock` / `BackOrder` / `InStock`) and matched every
time. A `BackOrder` schema value with an active "Ajouter au panier" button is this site's
actual "orderable pre-order" signal; there is no *pending, not-yet-orderable* pre-order
example currently live on the site to observe (every product with a "Précommande" badge in
this recon was already fully orderable — see the gotcha below for what to watch for if
that ever changes).

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A pre-order
> that's merely announced (shown out of stock / `available:false` / no "add to cart") is
> `COMING_SOON`, **not** `PREORDER` — even when it already has a price and a `Preorder`
> tag. The engine fires the "Précommande ouverte" (`PREORDER_OPEN`) alert **only** on the
> `COMING_SOON → PREORDER` transition (see `scraper/diff.py`); if you classify a pending
> pre-order as `PREORDER` up front, its value never changes when it opens, no event fires,
> and the user is never told it became orderable. A real price alone does **not** mean a
> pre-order is open — verify orderability from the stock signal, not the price.

## Implementation notes / gotchas

- **Truncated titles — read names from JSON-LD, not the grid.** The theme cuts
  `p.product-miniature__title` at ~64 characters and appends `...` (3 of the 16 fixture
  products, 19%). The lost tail is where this shop puts the **language tag**, so
  `"… Promo Card - en Japonais"` scrapes as `"… Promo Card -..."` and
  `filters.is_french_product()` then reads a Japanese import as French — which would let it
  reach the **French-only** curated deal channels. The same response already embeds a
  `<script type="application/ld+json">` block of `@type: ItemList` whose
  `itemListElement[]` carry the **untruncated** `name` plus a `url` that matches the
  article's `href` exactly (fragment included), so join on `url` and prefer that name —
  **zero extra requests**. Fall back to the grid title if the ItemList is missing, and never
  let a malformed JSON block raise.

- **No live "pending pre-order" example was found during recon.** Every "Précommande"
  badge observed (2 examples, both One Piece) was already open/orderable
  (`schema.org/BackOrder` + active add-to-cart). This site appears to only publish a
  product page once pre-orders are genuinely open, rather than announcing items ahead of
  time with no price/no orderability (unlike UltraJeux's "Prix Bientôt Disponible"
  pattern). The `COMING_SOON` branch above (no price at all) is therefore a defensive
  fallback per the project's own field-mapping convention, not something confirmed live —
  **if this site ever does show a "Précommande" badge on a product with no price or with
  an inactive add-to-cart, re-check its product page for the exact wording** (look for
  `schema.org/PreOrder` instead of `BackOrder`, or a missing add-to-cart form/button) and
  update this mapping rather than assuming the current rules cover it.
- **Use `data-id-product`, not the URL.** The product URL embeds both the base id and the
  pre-selected attribute/combination id (`/77321-62534-tripack-….html`) — parsing the URL
  with a regex would work too but the `data-id-product` attribute on the `<article>` is
  already exactly what's needed, with no regex required.
- **`div.available-combinations` ("N versions en stock") is inconsistent — don't use it as
  the primary availability signal.** It's present on most in-stock/pre-order-open items but
  is also **absent** on some plain in-stock virtual/bundle products (e.g. id 80610
  "Portfolio 9 cases", id 77323 "ETB Chaos Ascendant" — both no badge, price present, no
  `available-combinations` div, yet clearly ordinary in-stock products). It reflects
  PrestaShop's *combinations* feature (how many attribute variants currently have stock),
  not a general in-stock/out-of-stock flag — the badge class is the reliable signal, this
  div is not.
- **The `badge pack` flag is unrelated to availability** — it's a "Pack"/bundle marketing
  label (seen on id 80607, "Pack Complet – Nuit Noire") and can appear (in principle)
  alongside or instead of an availability badge; only match on `out_of_stock` / `new`
  specifically, don't treat any non-empty badge as meaningful for availability.
- **Encoding:** UTF-8 throughout (`content-type: text/html; charset=utf-8` confirmed via
  `curl -I`), no ISO-8859-1 gotcha like UltraJeux. Read fixtures as UTF-8 text directly in
  tests.
- Cloudflare-fronted but no bot-challenge encountered; standard browser UA + the project's
  shared `HttpClient` throttle should be sufficient. No auth, no rate-limit headers seen.

## Suggested skeleton

```python
from __future__ import annotations

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register


@register
class BlazingTail(BaseScraper):
    name = "blazingtail"
    base_url = "https://www.blazingtail.fr"

    # The site's own curated "Nouveautés et Précommandes" (new releases & pre-orders)
    # category — already mixes Pokémon + One Piece, and is the minimal covering set
    # for this scraper's purpose (see spec's Request budget for why the broader
    # per-type catalogue categories are deliberately NOT scraped).
    _list_url = "https://www.blazingtail.fr/2060-nouveautes"

    def fetch(self) -> Iterable[Product]:
        page = 1
        while True:
            html = self.get(f"{self._list_url}?resultsPerPage=300&page={page}")
            soup = self.soup(html)
            blocks = soup.select("article.product-miniature")
            if not blocks:
                break
            for block in blocks:
                product = self._parse_block(block)
                if product is not None:
                    yield product
            # This listing is small enough today to always fit on page 1; loop
            # anyway so it self-scales if the curated list ever grows.
            if not soup.select_one("div.pagination-list-container nav a"):
                break
            page += 1

    def _parse_block(self, block) -> Product | None:
        product_id = block.get("data-id-product")
        if not product_id:
            return None

        title_tag = block.select_one("p.product-miniature__title")
        link_tag = block.select_one("a.product-miniature__link")
        if not title_tag or not link_tag or not link_tag.get("href"):
            return None

        name = title_tag.get_text(strip=True)
        url = self.absolute(link_tag["href"])

        price_tag = block.select_one("span.product-miniature__price")
        price = price_tag.get_text(strip=True) if price_tag else None

        img_tag = block.select_one("img.product-miniature__image")
        image_url = self.absolute(img_tag["src"]) if img_tag and img_tag.get("src") else None

        badge_tag = block.select_one("ul.product-flags li")
        badge_class = badge_tag.get("class", []) if badge_tag else []

        return Product(
            id=product_id,
            name=name,
            url=url,
            price=price,
            release=None,
            availability=self._availability(price, badge_class),
            image_url=image_url,
        )

    @staticmethod
    def _availability(price, badge_class) -> Availability:
        if "out_of_stock" in badge_class:
            return Availability.OUT_OF_STOCK
        if not price:
            return Availability.COMING_SOON
        if "new" in badge_class:  # "Précommande" badge — confirmed open/orderable
            return Availability.PREORDER
        return Availability.IN_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "blazingtail" to SITES in config.py
- [ ] Write sites/blazingtail.py per field mapping above
- [ ] Add tests/test_blazingtail.py asserting parse of fixtures/blazingtail.html (16
      products, including the two "Précommande"-badged One Piece items ids 80366/80613 as
      `PREORDER`, and confirming `OUT_OF_STOCK` parses correctly against a small extra
      fixture/inline snippet if the main fixture doesn't itself contain an `out_of_stock`
      badge — see gotcha above, none of the 16 nouveautes-page products happen to be
      out-of-stock, but the `1319-etb-pokemon` category page does (id 68113) if a second
      fixture is wanted for that branch)
- [ ] Verify: `.venv/bin/python run.py --site blazingtail --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON,
      open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN).
      Note: no live "pending" example exists on this site today (see gotcha) — the
      COMING_SOON branch is a defensive no-price fallback; double check it against the
      live site if/when the badge ever appears without a price before assuming it's dead
      code.
- [ ] Confirm the per-run request count matches the Request budget (1 request:
      `2060-nouveautes?resultsPerPage=300`, no per-type category fetches, no
      duplicate/redundant fetches)

## Update 2026-10-03 — the per-type sealed categories are now read

The "Known trade-off" above materialised (coverage audit 2026-10-03): three products that
left "Nouveautés" while in stock (Tripack ME04, Blister ME05, OP17 JP) were frozen
`in_stock` in the state, and displays that never passed through it (OP17 JP, EV02, ME03,
CSV1-3C, SV7, SV5M) were never tracked. Catching the restock of a sold-out item is the job,
so the "Redundant listings dropped" decision is reversed. The scraper now reads, after
`2060-nouveautes`: `1318-booster-pokemon`, `1319-etb-pokemon`, `1320-tripack-pokemon`,
`1321-display-pokemon`, `1323-upc-pokemon`, `1324-coffret-pokemon`,
`1344-pokebox-pokemon`, `1325-cartes-pokemon-japonaises`, `1326-cartes-pokemon-chinoises`,
`1337-deck` and `2059-display-one-piece` (the One Piece sealed category; its parent
`2057-cartes-one-piece` is 5,117 products, nearly all singles).

- **Same URL shape, same page size.** Every request is `?resultsPerPage=32&page=N`, the
  shape already proven safe; only the category id varies. Cap 10 pages per listing.
- **Game in `category`.** Each per-type listing appends its game ("Display Pokémon",
  "Display One Piece"), so attribution no longer depends on the shop remembering to put
  the game in the title (today's titles all do; kyzuna's and tcgspeed's stopped).
  `1337-deck` and `2060-nouveautes` stay unlabelled
  (mixed or unproven). One entry per id is yielded, the later listing's copy winning,
  as the runner would.
- **`1325` is 21,598 products, nearly all Japanese single cards.** The shop lists in-stock
  products first, and the in-stock sealed JP items (SV7, SV5M, SV6A, SV3, SV4K displays,
  a starter deck) lead page 1 — so only page 1 is read. Known gap: a JP sealed item that
  sells out sinks among ~21k singles and is no longer seen (its snapshot is carried).
- **Excluded classes.** Titles starting with "Carte" (single cards), "Promo Card" and
  portfolios are dropped on whole tokens.
- **JSON-LD names are HTML-unescaped** ("D&#039;Azur" reached the name verbatim).

Dry-run 2026-10-03: `fetched 555, 554 tracked` (was 19 / 19). **24 requests/run** (was 1):
1318 boosters 8 pages, tripacks 3, coffrets 3, displays 2, every other listing 1. Most of
the added products are long-sold-out or unpriced old sets — they cost requests, not alerts.
