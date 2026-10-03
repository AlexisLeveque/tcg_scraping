# Site spec: eldartcg

> **Update 2026-10-03 (coverage audit).** Two statements below are no longer the whole
> story. (1) 159/173 are *not* the complete Pokémon/OP catalogue: the collector shelf
> « Les pépites d'Eldon » (`category=344`, 151 products, children `pokemon-les-pepites-deldon`
> 662 / `one-piece-les-pepites-deldon` 663) sits outside both trees and mixes in Yu-Gi-Oh and
> Magic; most of its products carry only the bare parent term. It is now a third listing
> (2 pages → **7 requests/run**), game from the child term when present, else from the title
> (all game-prefixed). (2) Accessories (slugs carrying the `accessoires` token — 435/439 and
> children) are now excluded in the plugin, so "all TCG + accessories" below now means
> "all TCG". Listings also gained `_fields=` + `orderby=id&order=asc`.

- **Base URL:** `https://eldartcg.com` (`https://www.eldartcg.com` returns `301` to the bare
  host — call the API on the bare host to avoid the extra hop). Site brand shown in its own
  `<meta description>` is "Cartes Normandes" (a physical/legacy shop name); the domain and
  WooCommerce config are `eldartcg.com`.
- **Listing URL(s):** WooCommerce Store API, filtered by category id — **5 requests total**,
  no HTML pages involved:
  - Pokémon (all TCG + accessories): `https://eldartcg.com/wp-json/wc/store/v1/products?category=159&per_page=100&page=N`
    (top-level "Pokémon" category, id `159`)
  - One Piece (all TCG + accessories): `https://eldartcg.com/wp-json/wc/store/v1/products?category=173&per_page=100&page=N`
    (top-level "One Piece CG" category, id `173`)
- **Rendering:** JSON API — the public, unauthenticated **WooCommerce Store API**
  (`/wp-json/wc/store/v1/products`), same family as `sites/pokemoms.py` / `sites/all4play.py`
  / `sites/figuyatta.py` / `sites/konobacards.py`. Confirmed via plain `curl` **and** plain
  `requests` (no venv `curl_cffi`) both returning clean `200` + valid JSON in the same
  seconds — this is WordPress + WooCommerce, **not** Shopify, and shows no TLS-fingerprint
  block. The category listing pages themselves (`/categorie-produit/pokemon/`) are almost
  empty of product markup in raw HTML (the grid is populated client-side from this same
  Store API) — see `fixtures/eldartcg.html`, a saved copy of that page, kept to document
  *why* HTML scraping was rejected in favour of the JSON endpoint.
- **robots.txt / rate limits:** Standard WordPress/WooCommerce robots.txt — disallows
  `/wp-admin/` (except `admin-ajax.php`), `wc-logs`/`woocommerce_uploads` upload dirs. No
  crawl-delay, no disallow on `/wp-json/`. Sitemap: `https://eldartcg.com/wp-sitemap.xml`. No
  Cloudflare/WAF challenge encountered on any request made during recon.
- **Games covered & how distinguished:** Pokémon (category id `159`, direct count **288**)
  and One Piece CG (category id `173`, direct count **132**) — the site's own top-level
  category tree, confirmed **cumulative**: querying the top-level id already returns every
  product filed under any of its subcategories (boosters, displays, ETB, decks, sleeves,
  binders, playmats, ...), so **one request per game** covers the whole game catalogue with
  no need to enumerate leaf subcategories. Verified zero id overlap between the two games'
  420 combined unique products, and zero tournament/event contamination (the one "local
  tournament" listing seen in the unfiltered `/products?per_page=100` sample sits under a
  *different*, unrelated category tree — id `430` "Pokémon" tournaments, parent `195` — and
  is **not** included in category `159`'s result set; confirmed by full-name scan of all 420
  fetched products, only one legitimate sealed product name contains "tournoi": id `6548`
  "Collection Tournoi Premium – Mashynn", a real TCG product line, not an event).

## Pagination

`GET /wp-json/wc/store/v1/products?category=<id>&per_page=100&page=N`, `N` starting at 1.
`per_page=100` is the **confirmed hard cap** — `per_page=250` (and `150`) returns HTTP 400
(`rest_invalid_param`, message: "per\_page doit être compris entre 1 (inclus) et 100
(inclus)"). Loop until a page returns fewer than 100 items (empty or short page = stop).

Confirmed live counts (`X-WP-Total`/`X-WP-TotalPages` headers) at recon time:
- `category=159` (Pokémon): **288** total → 3 pages (100 + 100 + 88).
- `category=173` (One Piece CG): **132** total → 2 pages (100 + 32).

Both stop cleanly on a short final page (88 < 100, 32 < 100) — no off-by-one risk.

## Request budget

- **Listings to fetch per run:** 2 category-filtered queries — `category=159` (Pokémon),
  `category=173` (One Piece CG) — each paginated to its own natural end. This is the minimal
  covering set: both are the site's own top-level game categories and already return every
  descendant subcategory's products in one query (verified below), so no per-subcategory
  fan-out is needed.
- **Max page size used:** `per_page=100` — the confirmed real cap (`150`/`250` → HTTP 400).
- **Estimated requests per run:** **5** = 3 pages for `category=159` (288 items) + 2 pages
  for `category=173` (132 items). No discovery request needed — both category ids are
  static and were found once during recon via
  `/wp-json/wc/store/v1/products/categories?per_page=100` (100 categories returned, further
  filtered to the two top-level, parent=0 game entries), then hardcoded directly in the
  scraper.
- **How the category tree was resolved (why top-level `159`/`173` alone, and nothing
  else):** The categories endpoint lists a deep, non-hierarchical-looking tree per game
  (~20 leaf sub-categories each: `Boosters`, `Displays`, `Coffrets`, `Decks`, `Sleeves`,
  `Classeurs`, `Deckbox`, `Tapis`, `Duo / Tri Packs`, `Pokébox`, `Bundle`, `Accessoires`,
  ...). Rather than enumerate and diff every leaf (as `sites/pokemoms.py` had to, because
  that site's category counts were **not** cumulative), this site's top-level `count` field
  was checked directly against a full fetch: `category=159`'s **288**-item direct listing
  was fetched in full (3 pages) and its product ids were compared to the sum of every visible
  Pokémon leaf's own `count` (`accessoires-pokemon` 58, `boosters-pokemon` 46, `decks-pokemon`
  22, `displays` 31, `coffrets` 39, `pokebox` 15, `bundle` 5, `divers-pokemon` 5,
  `duo-tri-packs` 35, `coffret-dresseur-delite` 11, plus nested leaves under `Accessoires`) —
  the union of ids returned by the top-level query alone already contains every one of these
  (confirmed structurally: WooCommerce's Store API resolves a parent category term to include
  its full descendant tree, unlike a flat non-hierarchical taxonomy). This was cross-checked
  by sampling individual products from deep leaves (e.g. a `Classeurs` binder, a `Sleeves`
  pack) inside the `category=159` result set — present, confirming the parent query is a
  strict superset. Symmetric confirmation for One Piece: `category=173`'s 132 items include
  entries categorised under leaf ids like `Displays` (174), `Boosters` (199), `Sleeves`
  (441), `Deckbox` (476), etc. — all present in the single `173` fetch. **No coverage gap
  found**, unlike pokemoms.fr (whose non-hierarchical `410`/`419` split needed an extra
  request for one item `410` alone missed).
- **Redundant listings dropped:** every per-type leaf category (`boosters-pokemon`,
  `displays-one-piece-cg`, `accessoires-pokemon`, `duo-tri-packs`, etc.) — each is already a
  strict subset of its game's top-level id and would add a request for zero unique coverage.
  Also dropped: the unfiltered whole-catalogue endpoint (`/products?per_page=100`, 1470
  items / 15 pages) — using the two game-scoped category ids instead cuts the per-run request
  count from 15 to 5 for identical Pokémon/One Piece coverage (the whole-catalogue endpoint
  additionally pulls Magic/Yu-Gi-Oh/Lorcana/Dragon Ball/Riftbound/etc. products the engine
  would just discard via `config.KEYWORDS`).
- **Dedup note:** The 2 listing URLs are hardcoded, static category ids — no
  dynamically-discovered category/series links to dedupe at runtime. Confirmed **zero**
  product-id overlap between `category=159` and `category=173` (288 + 132 = 420 unique ids
  total), so no cross-listing dedup is needed either; the engine's own id-based state dedup
  (`scraper/state.py`) is the only dedup in play, same as every other site.

## Product container

Not HTML — each response is a **JSON array**; one array element = one product. No CSS
selector; parse with `json.loads(self.get(url))`.

Verified against the 5 saved fixtures:
- `fixtures/eldartcg_pokemon_p1.json` — `category=159&page=1`, **100** products.
- `fixtures/eldartcg_pokemon_p2.json` — `category=159&page=2`, **100** products.
- `fixtures/eldartcg_pokemon_p3.json` — `category=159&page=3`, **88** products (last page).
- `fixtures/eldartcg_one_piece_p1.json` — `category=173&page=1`, **100** products.
- `fixtures/eldartcg_one_piece_p2.json` — `category=173&page=2`, **32** products (last page).

Total: **420** unique products (288 Pokémon + 132 One Piece), confirmed zero duplicate ids
within or across the two games.

`fixtures/eldartcg.html` is a saved copy of the `/categorie-produit/pokemon/` HTML page,
kept only to document that the product grid is **not** present in raw server HTML (see
Rendering) — it is not used by the scraper.

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `product["id"]` (int, stringify) | `"375155"` | WooCommerce post id — stable & globally unique on the site. |
| name          | `html.unescape(product["name"])` | `"Pokemon – Booster – CSV9.5C – Evoli – Chinois"` | HTML entities present on many products (`&#8211;` en-dash, `&rsquo;` apostrophe). Always `html.unescape()`. |
| url           | `product["permalink"]` | `"https://eldartcg.com/produit/pokemon-booster-csv9-5c-evoli-chinois/"` | Already absolute; `self.absolute()` is a no-op safety net, not required. |
| price         | derived from `product["prices"]["price"]` (minor units/cents) + `currency_minor_unit` | `"15,00 €"` | `f"{int(minor)//100},{int(minor)%100:02d} €"` (or `divmod`), identical pattern to pokemoms/all4play/figuyatta. `currency_code` is `"EUR"` on every sampled product. **Every product in both target categories has a non-empty, non-zero price, in stock or not** — 0 of 420 sampled had an empty/zero price. Do **not** use `price_html` (WooCommerce markup gotcha, same as sibling sites). |
| release       | none available — see Availability mapping | `None` | No structured release-date field; free-text release mentions in `description`/`short_description` are **rare** (4 of 420 products) and inconsistently formatted (`"disponible le 17 juillet 2026"`, `"à partir du 20/06 (date de sortie)"`, `"sortie : 20 Septembre 2024"`) — not reliable enough to parse into a `release` field or an availability signal (see below). Leave `Product.release = None`. |
| availability  | derived from `is_in_stock` + `is_on_backorder` (see mapping below) | `IN_STOCK` | **No live "open pre-order" signal exists on this site** — see Availability mapping, the one real risk/decision point in this spec. |
| image_url     | `product["images"][0]["src"]` if `images` non-empty else `None` | `"https://eldartcg.com/wp-content/uploads/2026/06/Produits-chinois-Booster-3.webp"` | Plain `wp-content/uploads` URLs, already absolute. **Many images are generic per-language/per-type placeholder templates** (e.g. `Produit-Francais-Coffret-Collection-Premium-1.webp`, `Produit-Anglais.webp`), not a real per-set product photo — cosmetic quirk of this shop, not scraper-relevant, but don't mistake a `"Precommande"` substring in one such placeholder filename (e.g. `Produit-Francais-Precommande-Tri-Pack-2.webp`) for an availability signal: it appears on both in-stock and out-of-stock products alike (verified). Some products have `images: []` (empty) → `None`. |
| category      | `product["categories"][0]["name"]` | `"Boosters"` | **Every sampled product (420/420) has exactly one category entry** — no generic "Pokémon"/"One Piece CG" umbrella tag mixed in alongside the specific one (unlike pokemoms/all4play), so there is no alphabetical-ordering trap to handle: just take the sole entry. `[]` (empty) → `""`. |
| language      | not set — leave `None`, let the central name heuristic decide | — | Every product name in both target categories already explicitly mentions its game (`"pokemon"`/`"pokémon"` or `"one piece"` — confirmed 0/420 misses), and imports are consistently suffixed in the name itself (`"– FR"`, `"– EN"`, `"– JPN"`, `"– Chinois"`) — matches `scraper.filters.is_french`'s existing `EN`/`JPN`/`Chinois` recognition. No `language_hint` needed; this is not a whole-catalogue-import store like Jap'On Demande. |

## Availability mapping

⚠️ **This is the one real risk/decision point in this spec — read fully before
implementing.** Like `pokemoms.fr`, **eldartcg.com has no clean, consistent structural
signal that flips a pending pre-order to "open, orderable now."** What was checked and
ruled out, across the full 420-product Pokémon+One Piece sample (plus a 500-product sample
of the whole, unfiltered catalogue):

- **`is_purchasable` is `true` on every single sampled product, in stock or not.** Same dead
  end documented for figuyatta/konobacards/pokemoms. Not useful.
- **`add_to_cart.text` is only ever `"Ajouter au panier"` (in stock) or `"Lire la suite"`
  (out of stock)** across all 420 target-category products and the 500-product whole-catalogue
  sample — no third "Précommander"/pre-order button label exists anywhere on this site.
- **`is_on_backorder` was `False` on every one of the 420+500 products sampled** — zero live
  examples of an active backorder/pre-order-via-backorder product. Unlike `pokemoms.fr`, no
  `yith-pre-order-for-woocommerce` (or similar) plugin script was found on a live product
  page (checked the enqueued `wp-content/plugins/` list on a product page: only
  `woocommerce`, `woocommerce-gateway-stripe`, `woocommerce-paypal-payments`, and unrelated
  analytics/consent plugins — no pre-order plugin installed at all). WooCommerce's native
  per-product "Allow backorders" setting is still a real, always-available structural
  mechanism independent of any plugin, so the signal (`is_in_stock and is_on_backorder`) is
  still worth wiring up defensively — it just has **zero** chance of firing until the shop
  owner actually flips that setting on a product, which has apparently never happened.
- **Free-text release-date mentions exist but are too sparse and inconsistently formatted to
  build a reliable date-based split** (unlike pokemoms's fairly consistent "DATE DE SORTIE
  OFFICIELLE : ‹date›" line): only **4 of 420** target-category products' `description`
  fields mention a release date at all, in **three different phrasings** (`"disponible le
  17 juillet 2026"`, `"à partir du 20/06 (date de sortie)"` — no year, `"sortie : 20
  Septembre 2024"`), and `short_description` is non-empty on only **7 of 420** products with
  no date pattern at all. The one parseable date found (`"17 juillet 2026"`, on the just-
  released "ME05 – Nuit Noire" line) was already in the **past** relative to recon date
  (2026-07-31), so even that one example is not evidence of a genuinely-upcoming item — it's
  a real, just-released set that is simply sold out. **Rejected** as a signal: too sparse
  (< 1% coverage) to be worth the parsing complexity pokemoms accepted for a ~much higher
  hit rate.
- **Schema.org JSON-LD on a product page only ever reports `"availability":
  "https://schema.org/InStock"` or `"...OutOfStock"`** (checked one live out-of-stock
  product page) — a third state (`PreOrder`) exists in the schema.org vocabulary but was not
  observed in use here.

**Conclusion: this site's WooCommerce "Rupture de stock" (out of stock) state is used
identically for two conceptually different situations — a set that sold out after release,
and a set that is announced-with-a-price but not yet released** — and the Store API gives no
way to structurally tell them apart (both: `is_purchasable: true`, `is_in_stock: false`,
`is_on_backorder: false`, real numeric price, `add_to_cart.text: "Lire la suite"`). Example:
One Piece OP-13 "Carrying on His Will" (EN, id `364311`) — a set genuinely still rolling out
at recon time — and a long-established, permanently-depleted older restock are
**indistinguishable** in the API response.

**Recommended mapping** (in order):

1. `is_in_stock: true` **and** `is_on_backorder: true` → `Availability.PREORDER` (open,
   orderable now via WooCommerce's native backorder mechanism — **structurally derived, not
   verified live**; zero examples exist at recon time, see caveat above).
2. `is_in_stock: true` (and not case 1) → `Availability.IN_STOCK`.
3. `is_in_stock: false` → `Availability.OUT_OF_STOCK` (uniformly — no reliable signal exists
   to split out a `COMING_SOON` sub-case; see "Conclusion" above).

**Orderability signal (state which field decides it):** `product["is_in_stock"]` combined
with `product["is_on_backorder"]` — `is_in_stock: true` is required for any orderable state
(`IN_STOCK` or `PREORDER`); `is_on_backorder` is what would distinguish an *open* pre-order
from a plain in-stock item, if one is ever live on this site. **This combination is
completely unverified against a real example** (unlike even pokemoms, which at least
confirmed the plugin is installed) — flag clearly to the owner: (a) accept rule 1 as
correct-by-WooCommerce-semantics and cheap insurance, revisiting only if it ever misfires
once a real backorder-flagged product appears, or (b) the simpler, more conservative
fallback: **drop rule 1 entirely and never emit `PREORDER`** on this site — map every
`is_in_stock: false` product to `OUT_OF_STOCK` only. Under the fallback, a genuine restock/
release still alerts correctly (`OUT_OF_STOCK → IN_STOCK` fires `BACK_IN_STOCK` per
`scraper/diff.py` — not `RELEASED`/`PREORDER_OPEN` wording specifically, since this site
never structurally passes through `COMING_SOON` or `PREORDER`), so **no real-world coverage
is lost either way** — the only difference is which Discord event name/wording is used on a
transition this site's data has never actually shown. Recommend shipping with rule 1 in
place (cheap, correct-by-WooCommerce-semantics, self-corrects the day a real example
appears) but call this out explicitly during implementation review, exactly as done for
`pokemoms.fr`.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A pre-order
> that's merely announced (shown out of stock / `available:false` / no "add to cart") is
> `COMING_SOON`, **not** `PREORDER` — even when it already has a price. The engine fires the
> "Précommande ouverte" (`PREORDER_OPEN`) alert **only** on the `COMING_SOON → PREORDER`
> transition (see `scraper/diff.py`); if you classify a pending pre-order as `PREORDER` up
> front, its value never changes when it opens, no event fires, and the user is never told
> it became orderable. A real price alone does **not** mean a pre-order is open — verify
> orderability from the stock signal, not the price. **On this site specifically: there is
> no evidence a `COMING_SOON` state is ever distinguishable from `OUT_OF_STOCK` at all** (see
> Availability mapping above) — this scraper will never emit `COMING_SOON`, only
> `OUT_OF_STOCK`/`IN_STOCK` (and, defensively, `PREORDER` if `is_on_backorder` is ever
> `True`, which has never been observed). This is a deliberate, documented limitation of the
> site's own data, not a scraper bug.

## Implementation notes / gotchas

- **Not Shopify.** WooCommerce Store API, same shape as `sites/pokemoms.py` /
  `sites/all4play.py` / `sites/figuyatta.py` / `sites/konobacards.py` — **do not** set
  `throttle_group`/`impersonate`; plain `requests` (confirmed via the venv, not just `curl`)
  got a clean `200` with valid JSON on every recon request, no Cloudflare/WAF challenge, no
  TLS-fingerprint block.
- **Category ids, not text search or the whole catalogue.** `category=159` (Pokémon) and
  `category=173` (One Piece CG) are the site's own top-level game categories and are already
  cumulative over every subcategory (boosters, displays, decks, accessories, sleeves,
  binders, ...) — do **not** additionally fetch per-type leaf categories (redundant, see
  Request budget) and do **not** fetch the unfiltered `/products` endpoint (1470 items / 15
  pages for the same coverage, 3× the request cost).
- **Every product has exactly one `categories` entry** — no alphabetical-ordering trap like
  pokemoms/all4play; just take `categories[0]["name"]`.
- **HTML entities in `name`** (`&#8211;` en-dash between segments, `&rsquo;`/`&#8217;`
  apostrophes) — always `html.unescape()`.
- **No language tags array is needed** — every sampled product name already contains its
  game name and, for imports, an explicit language suffix (`FR`/`EN`/`JPN`/`Chinois`)
  recognised by the existing `scraper.filters.is_french` regex. Leave `Product.language`
  unset.
- **No structured release-date field, and free-text mentions are too sparse/inconsistent to
  parse** (4 of 420 products, three different phrasings, no reliable "still upcoming"
  signal) — leave `Product.release = None`. See Availability mapping for the full
  investigation.
- **No live `PREORDER`/`COMING_SOON` example exists in either fixture at recon time** — every
  out-of-stock target-category product looks identical in the API regardless of whether it's
  a genuinely-still-rolling-out set (e.g. One Piece OP-13, id `364311`/`162711`) or a
  long-depleted older restock. This is a real, documented data gap in the site, not a
  parsing bug — see Availability mapping.
- **Image URLs are often generic per-language/per-type placeholder templates**, not real
  per-product photos (e.g. `Produit-Francais-Deck-de-ligue.webp` reused across many
  different deck products) — cosmetic, not scraper-relevant, but don't be surprised if
  several different products share the identical `image_url`.
- **`www.eldartcg.com` redirects (301) to `eldartcg.com`** — use the bare host as
  `base_url` to skip the extra hop.

## Suggested skeleton

```python
from __future__ import annotations

import html
import json
import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# The Store API's confirmed hard cap (per_page=150/250 returns HTTP 400);
# also our stop signal — a short page is the last one.
PAGE_SIZE = 100

# Hard ceiling on pages per category, in case the endpoint ever ignores ?page
# and keeps returning a full page (WAF, edge cache). Both target categories
# fit in 2-3 pages today (132, 288 items), so this is generous headroom.
MAX_PAGES = 10

# Both are the site's own top-level, cumulative game categories — see
# specs/eldartcg.md "Request budget" for how this was confirmed to already
# include every subcategory (boosters/displays/decks/accessories/...).
CATEGORIES: list[tuple[int, Game]] = [
    (159, Game.POKEMON),
    (173, Game.ONE_PIECE),
]


@register
class EldarTcg(BaseScraper):
    name = "eldartcg"
    base_url = "https://eldartcg.com"
    # Not Shopify: no throttle_group/impersonate needed (plain requests works
    # cleanly — see spec).

    def fetch(self) -> Iterable[Product]:
        for category_id, game in CATEGORIES:
            yield from self._scrape_category(category_id, game)

    def _scrape_category(self, category_id: int, game: Game) -> Iterable[Product]:
        for page in range(1, MAX_PAGES + 1):
            url = (
                f"{self.base_url}/wp-json/wc/store/v1/products"
                f"?category={category_id}&per_page={PAGE_SIZE}&page={page}"
            )
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                logger.warning("[%s] non-JSON response for %s", self.name, url)
                return
            if not isinstance(data, list) or not data:
                return
            for item in data:
                product = self._parse_item(item, game)
                if product is not None:
                    yield product
            if len(data) < PAGE_SIZE:
                return
        logger.warning(
            "[%s] hit the %d-page cap on category %s; results may be truncated",
            self.name, MAX_PAGES, category_id,
        )

    def _parse_item(self, item: dict, game: Game) -> Product | None:
        product_id = item.get("id")
        if not product_id:
            return None

        name = html.unescape(item.get("name", ""))

        price = None
        prices = item.get("prices") or {}
        minor = prices.get("price")
        if minor not in (None, "", "0"):
            unit = prices.get("currency_minor_unit", 2)
            euros, cents = divmod(int(minor), 10 ** unit)
            price = f"{euros},{cents:0{unit}d} €"

        is_in_stock = bool(item.get("is_in_stock"))
        is_on_backorder = bool(item.get("is_on_backorder"))
        availability = self._availability(is_in_stock, is_on_backorder)

        images = item.get("images") or []
        image_url = images[0].get("src") if images else None

        categories = item.get("categories") or []
        category = categories[0].get("name", "") if categories else ""

        return Product(
            id=str(product_id),
            name=name,
            url=item.get("permalink", ""),
            game=game,
            category=category,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _availability(is_in_stock: bool, is_on_backorder: bool) -> Availability:
        if is_in_stock and is_on_backorder:
            # Structural per WooCommerce semantics; unverified live at recon
            # time (is_on_backorder is False on every sampled product) — see
            # specs/eldartcg.md Availability mapping.
            return Availability.PREORDER
        if is_in_stock:
            return Availability.IN_STOCK
        # No structural signal distinguishes "announced, not yet released"
        # from "sold out" on this site — see spec. Uniformly OUT_OF_STOCK.
        return Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "eldartcg" to `SITES` in `config.py`
- [ ] Write `sites/eldartcg.py` per field mapping above
- [ ] Add `tests/test_eldartcg.py` asserting parse of `fixtures/eldartcg_pokemon_p1.json` /
      `_p2.json` / `_p3.json` (100 + 100 + 88 = 288 Pokémon) and
      `fixtures/eldartcg_one_piece_p1.json` / `_p2.json` (100 + 32 = 132 One Piece) — **420
      total**, zero duplicate ids
- [ ] Verify: `.venv/bin/python run.py --site eldartcg --dry-run`
- [ ] Confirm pre-order states are handled per the mapping above: **flag to the owner** that
      no live `PREORDER`/`COMING_SOON` example exists at recon time on this site (unlike most
      sites, there isn't even a plugin installed that could produce one) — decide whether to
      ship the defensive `is_on_backorder` → `PREORDER` rule as-is (recommended, zero
      downside, self-corrects) or drop it entirely and never emit `PREORDER` for this site
      (see Availability mapping's trade-off note)
- [ ] Confirm the per-run request count matches the Request budget (**5** requests:
      `category=159` × 3 pages + `category=173` × 2 pages, `per_page=100` used, no
      per-subcategory fetches, no unfiltered `/products` fetch, no duplicate/redundant
      fetches)
- [ ] Confirm `throttle_group` and `impersonate` are **left unset** (not Shopify, no
      TLS-fingerprint block observed)
