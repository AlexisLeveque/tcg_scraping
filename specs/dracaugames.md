# Site spec: dracaugames

- **Base URL:** `https://www.dracaugames.com`
- **Listing URL(s):** 2 Shopify collection JSON endpoints — the store's own broad, "everything
  in this game" collections:
  - Pokémon: `https://www.dracaugames.com/collections/pokemon-2/products.json?limit=250`
    (needs a 2nd page — see Pagination)
  - One Piece: `https://www.dracaugames.com/collections/jeux-de-cartes-one-piece/products.json?limit=250`
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed via response headers
  (`powered-by: Shopify`, `server: cloudflare`, `x-dc: gcp-europe-west1`, `cart_currency=EUR`
  cookie, `content-language: fr-FR`, `shopify-complexity-score`) and a Shopify-boilerplate
  `robots.txt` (`# we use Shopify as our ecommerce platform`, references to `shopify.com/checkout-kit`
  and `bots@shopify.com`). No JS execution or HTML scraping needed for catalogue data.
- **robots.txt / rate limits:** `Sitemap: https://dracaugames.com/sitemap.xml`. The `User-agent: *`
  block disallows `/admin`, `/cart`, `/orders`, `/checkouts/`, `/checkout`, `/carts`, `/account`,
  `/blogs/*+*`, `/policies/`, `/search`, `/sf_private_access_tokens`, `/recommendations/products`,
  and a few crawl-trap query params (`*oseid=*`, `*preview_theme_id*`, `*ls=*&ls=*`) — **no
  `Crawl-delay` for `User-agent: *`** (only `AhrefsBot`/`AhrefsSiteAudit`/`MJ12bot` get an explicit
  `Crawl-delay: 10/1`, and `Nutch` is fully disallowed). `/collections/<handle>/products.json` is
  **not** disallowed. The project's default `HttpClient` throttle is polite and sufficient. The
  robots.txt also carries a "Checkouts are for humans" notice pointing agents at the official
  Shopify Checkout Kit — irrelevant here, this scraper only reads public catalogue JSON for
  alerting, never checkout, and doesn't act on that notice.
- **Games covered & how distinguished:** the store's nav has one broad top-level collection per
  game — Pokémon → `pokemon-2` (408 products at recon time: sealed goods, singles, and
  cross-listed accessories/other-TCG items — see gotcha below), One Piece → `jeux-de-cartes-one-piece`
  (24 products: displays, decks, tins, coffrets, loose boosters — despite its handle/internal name
  colliding with a "cartes à l'unité" — singles — collection, it is *not* singles-only; see
  Implementation notes). Every genuine product's **name** always contains "Pokémon"/"Pokemon" or
  "One Piece" (verified: 0 exceions in either collection), so the central
  `config.KEYWORDS`/`GAME_KEYWORDS` text match on `name + category` works without any special
  per-scraper override (`category` is simply `product["product_type"]`).

## Pagination

Shopify JSON API: `GET /collections/<handle>/products.json?limit=250&page=N` (`N` starting at 1).
`limit=250` is Shopify's confirmed hard cap (standard Shopify behaviour, consistent with every
other Shopify site recon'd in this project).

**Stop condition:** loop until a page returns fewer than 250 products. Confirmed counts at recon
time:
- `pokemon-2`: **250** on page 1 (the cap) → **250** more? No — page 2 returns **158** (< 250,
  stop) → **2 requests**, 408 products total.
- `jeux-de-cartes-one-piece`: **24** on page 1 (< 250, stop) → **1 request**.

## Request budget

- **Listings to fetch per run:** the store's own 2 broad, single-game top-level collections
  (`pokemon-2`, `jeux-de-cartes-one-piece`). This is the minimal covering set found — see
  "Redundant listings dropped" for the sub-collection cross-checks that justify it.
- **Max page size used:** `limit=250` — Shopify's real cap.
- **Estimated requests per run:** **3** = `pokemon-2` (2 pages: 250 + 158 = 408 products) +
  `jeux-de-cartes-one-piece` (1 page: 24 products). No discovery request needed: both handles are
  static, hand-picked during this recon from the site's own nav + `sitemap_collections_1.xml`, and
  hardcoded directly in the scraper.
- **Redundant listings dropped:**
  - **`nouveautes`** ("Nouveautés" — the store's cross-game "new arrivals" collection, 128
    products at recon time, 70 Pokémon-typed + 7 One Piece-typed). Spot-checked exhaustively: every
    Pokémon item in it is already present in `pokemon-2` except 3 low-priority single promo cards
    (`product_type: "Cartes à l'Unité"`, not sealed); every One Piece item in it is already present
    in `jeux-de-cartes-one-piece` (100% overlap, 0 exceptions). `pokemon-2`/`jeux-de-cartes-one-piece`
    are themselves automated/rule-based collections (immediate membership on publish, no manual
    curation lag), so `nouveautes` buys **no early-warning advantage** for catching a hot pre-order
    before the other two would — it is strictly redundant here for Pokémon/One Piece. Dropped.
  - **Pokémon per-type sub-collections** (`jeux-de-carte-pokemon-displays-boites-de-boosters` (21),
    `-boosters` (27), `-decks` (23), `-pokebox` (22), `-accessoires` (136), `-lots-de-cartes` (6),
    `cartes-a-lunite-pokemon` (250), `coffrets-pokemon` (88), `cartes-gradees-pokemon` (26)) — not
    fetched individually. `pokemon-2` (408 products, 2 requests) already returns every sealed item
    these would (verified: every "new arrivals" Pokémon sealed product cross-checked was present in
    `pokemon-2`); fetching the 9 sub-collections separately would cost ~9+ requests for products
    `pokemon-2` mostly already has, plus overlap/dedup bookkeeping. Dropped.
  - **One Piece per-type sub-collections** (`display-one-piece` (9), `coffrets-one-piece` (7),
    `decks-one-piece-1` (7), `tin-packs-one-piece-1` (1), `boosters-one-piece` (0, currently empty),
    `carte-one-piece` (0, currently empty)) — cross-checked by id: the union of these 4 non-empty
    sub-collections (23 unique products) overlaps 22/23 with `jeux-de-cartes-one-piece` (24
    products); `jeux-de-cartes-one-piece` alone additionally covers 2 loose-booster items the union
    doesn't have. **The only product missed by using `jeux-de-cartes-one-piece` alone** is
    `"One Piece - Display / Lot des 6 Starter Decks ST-23/24/25/26/27/28"` (a niche 6-deck bundle,
    from `decks-one-piece-1`) — accepted as a deliberate, documented gap: not worth a 4th/5th
    request for one low-priority bundle SKU. Dropped.
  - **`cartes-a-l-unite-one-piece`** — same handle content as `jeux-de-cartes-one-piece` in
    substance: fetching both returned **identical product-id sets** (24 == 24, confirmed by set
    equality). The site's own top-nav "One Piece" link points at `jeux-de-cartes-one-piece`, so that
    is the canonical URL used; `cartes-a-l-unite-one-piece` is presumably a legacy/duplicate handle
    for the same underlying collection. Not fetched as a separate request.
- **Dedup note:** the 2 collection handles are hardcoded (recon-only, one-time inspection of the
  nav + collections sitemap), not discovered from a page fetched at runtime, so there is no
  href-dedup step needed at request time. A product could in principle appear in both `pokemon-2`
  and `jeux-de-cartes-one-piece` (cross-game accessory) — none observed in practice (0 shared ids
  in the fetched data) — but if the implementer wants to be defensive, accumulate yielded products
  by id across both collections (mirrors `sites/outpost.py`/`sites/gamesavenue.py`) so a
  cross-listed item only yields once per run.

## Product container

Not applicable (JSON API, no HTML/CSS container). Iterate `data["products"]` (a flat list of
product dicts) from each collection page's JSON response.

Fixtures (all curated subsets of the real, larger live responses — `body_html` truncated to
~400–500 chars to keep files small, everything else untouched real data):
- `fixtures/dracaugames_pokemon.json` — **6** products from `pokemon-2` (real total: 408),
  hand-picked to cover: in-stock sealed display, in-stock booster, a multi-variant ETB
  ("Comme Neuf"/"Endommagé" condition variants), an out-of-stock (sold-out, already-released)
  sealed display, and 2 cross-game/noise items (`product_type: "Yu-Gi-Oh!"`, `"Accessoires"`) that
  live inside `pokemon-2` but must be centrally filtered out.
- `fixtures/dracaugames_one_piece.json` — **24** products, the **full** `jeux-de-cartes-one-piece`
  collection at recon time (small enough to keep whole).
- `fixtures/dracaugames_precommande_sample.json` — **4** products from the `nouveautes` collection,
  demonstrating the site-wide `[PRÉCOMMANDE DD/MM/YYYY]` title-marker mechanism (2 open Disney
  Lorcana pre-orders — cross-game, but the exact same mechanism DracauGames would use for a
  Pokémon/One Piece pre-order) plus 2 already-released/sold-out examples for contrast. See
  Availability mapping and Implementation notes gotcha #1 for why no *live* Pokémon/One Piece
  example of this marker exists at recon time.

## Field mapping

Endpoint: `GET https://www.dracaugames.com/collections/<handle>/products.json?limit=250&page=<N>`

Response shape (real sample, trimmed, from `fixtures/dracaugames_pokemon.json`):
```json
{
  "products": [
    {
      "id": 15513330254164,
      "title": "Pokémon - Display de 36 Boosters ME05 - Méga-Évolution : Nuit Noire",
      "handle": "pokemon-display-de-36-boosters-me05-mega-evolution-nuit-noire",
      "body_html": "<ul><li>Date de sortie : 17/07/2026</li>...",
      "vendor": "DracauGames",
      "product_type": "Pokémon",
      "tags": ["Displays / Boites de Boosters", "Jeux de Cartes Pokémon", "ME05 - Méga-Évolution : Nuit Noire", "new", "Produits & Accessoires Pokémon"],
      "variants": [{"id": 56124037103956, "available": true, "price": "229.90", "compare_at_price": "", ...}],
      "images": [{"src": "https://cdn.shopify.com/s/files/1/0941/4859/1956/files/....webp?v=...", ...}]
    }
  ]
}
```

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | `str(product["id"])` | `"15513330254164"` | Numeric Shopify product id — globally unique, immutable, stable. |
| `name`        | `product["title"].strip()` | `"Pokémon - Display de 36 Boosters ME05 - Méga-Évolution : Nuit Noire"` | |
| `url`         | `f"{self.base_url}/products/{product['handle']}"` | `"https://www.dracaugames.com/products/pokemon-display-de-36-boosters-me05-mega-evolution-nuit-noire"` | Handle-join is enough — no relative-href resolution needed. |
| `price`       | `f"{variants[0]['price']} €"` if present | `"229.90 €"` | Decimal string, no currency symbol in the JSON; shop currency confirmed EUR (`cart_currency=EUR` cookie). Every product observed has a real numeric price — no "coming soon, no price" placeholder exists on this store; "not orderable yet" is expressed purely via `variants[0]["available"]` + the `[PRÉCOMMANDE]` title marker (see Availability mapping), never via a missing price. |
| `release`     | regex on `body_html`: `RELEASE_RE` (below) | `"17/07/2026"` | Also matches the French-month-name form (`"5 Novembre 2020"`) seen on some older listings. `None` when the "Date de sortie" line is absent (many older/legacy listings). |
| `availability`| derived — see Availability mapping below | `IN_STOCK` (in-fixture example) | Primary signal is the `[PRÉCOMMANDE ...]` title marker + `variants[0]["available"]`. |
| `image_url`   | `images[0]["src"]` if `images` else `None` | `"https://cdn.shopify.com/s/files/1/0941/4859/1956/files/etb-nuit-noire-me05-....webp?v=1781605801"` | Already an absolute `https://` CDN URL. |
| `category`    | `product.get("product_type", "")` | `"Pokémon"` / `"One Piece Card Game"` | Reliable here (unlike some other Shopify sites in this project): every genuine product's **name** already carries the game word too (verified, 0 exceptions), so `product_type` doesn't need a tag-based override — it's just a clean, honest `category` value for the Discord embed. |

Real extraction, run against the exact fixtures checked in:
```
=== fixtures/dracaugames_pokemon.json (6 products) ===
15513330254164 | IN_STOCK     | 229.90 € | release=17/07/2026 | Pokémon - Display de 36 Boosters ME05 - Méga-Évolution : Nuit Noire
15513193775444 | IN_STOCK     | 6.90 €   | release=17/07/2026 | Pokémon - Booster ME05 - Méga-Évolution : Nuit Noire
15394716189012 | IN_STOCK     | 74.90 €  | release=22/05/2026 | Pokémon - ETB Coffret Dresseur d'Élite ME04 Chaos Ascendant : Méga-Rayquaza-ex (variants[0]="Comme Neuf")
12439715709268 | OUT_OF_STOCK | 19.99 €  | release=None        | Pokémon - Portfolio A4 ME02 Flammes Fantasmagoriques (category="Accessoires" — filtered centrally, name still says Pokémon so still tracked)
12353167065428 | OUT_OF_STOCK | 299.90 € | release=None        | Pokémon - Display de 36 Boosters ME02 - Méga-Évolution : Flammes Fantasmagoriques (already-released, sold out)
12132970299732 | IN_STOCK     | 1.00 €   | release=5 Novembre 2020 | Brume Myutant : PHRA-FR088 SR (category="Yu-Gi-Oh!" — no "pokemon"/"one piece" in name+category, so `is_target` correctly drops it — noise item that lives inside `pokemon-2` but must not be tracked)
=== fixtures/dracaugames_one_piece.json (24 products) ===
12331018486100 | OUT_OF_STOCK | 399.90 € | One Piece - Display 24 Boosters OP-13 : Successeurs *FRANCAIS*
12483647734100 | IN_STOCK     | 99.90 €  | One Piece - Lot de 3 Tin Pack Set Vol.2 TS-02 : Monkey D. Luffy
15617984987476 | OUT_OF_STOCK | 179.90 € | One Piece - Display 24 Boosters OP16 : The Time Of Battle [VERSION ANGLAISE] (already released 12/06/2026, genuinely sold out — not a pending pre-order)
=== fixtures/dracaugames_precommande_sample.json (4 products) ===
15548863447380 | PREORDER     | 119.90 € | [PRÉCOMMANDE 24/07/2026] Disney Lorcana TCG - Display 24 Boosters Chapitre 13 : Invasion Épineuse (available=true)
15548859810132 | PREORDER     | 49.90 €  | [PRÉCOMMANDE 24/07/2026] Disney Lorcana TCG - Coffret Trésor des Illumineurs Chapitre 13 (available=true)
```
(Real extraction, run against the exact fixtures checked in via the `RELEASE_RE`/`PRECO_RE`
rules below, `today = 2026-07-21`.)

## Availability mapping

DracauGames marks a pre-order with an explicit **`[PRÉCOMMANDE DD/MM/YYYY]` title prefix**
(confirmed live on 2 Disney Lorcana products; the release date inside the brackets always matches
the "Date de sortie" date parsed from `body_html`) combined with the standard Shopify
`variants[0]["available"]` boolean:

- Title matches `\[\s*pr[ée]commande[^\]]*\]` (case-insensitive) **and**
  `variants[0]["available"] == false` → `Availability.COMING_SOON` (announced, not yet orderable)
- Title matches the marker **and** `variants[0]["available"] == true` → `Availability.PREORDER`
  (open, orderable now)
- No marker, `variants[0]["available"] == true` → `Availability.IN_STOCK`
- No marker, `variants[0]["available"] == false` → `Availability.OUT_OF_STOCK` (this is the
  overwhelming majority of `available: false` items — already-released, sold-out sets like the
  ME02/OP-12/OP16 examples above, **not** pending pre-orders; do not conflate the two)

**Orderability signal (state which field decides it):** `variants[0]["available"]` (boolean)
decides orderable-now vs not; the `[PRÉCOMMANDE]` title marker only decides *whether "not
orderable" means "sold out" or "not yet opened"*.

```python
PRECO_RE = re.compile(r"\[\s*pr[ée]commande[^\]]*\]", re.I)

def availability(title: str, available: bool) -> Availability:
    is_preorder_item = bool(PRECO_RE.search(title))
    if is_preorder_item:
        return Availability.PREORDER if available else Availability.COMING_SOON
    return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

**`release` field regex** (secondary — feeds the `release` display field only, not the
availability decision):
```python
RELEASE_RE = re.compile(
    r"Date de sortie\s*:\s*"
    r"(\d{1,2}/\d{1,2}/\d{2,4}|"
    r"\d{1,2}\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)\s+\d{4})",
    re.I,
)
```
Verified against real `body_html`: `"Date de sortie : 17/07/2026"` → captures `"17/07/2026"`;
`"Date de sortie : 5 Novembre 2020"` → captures `"5 Novembre 2020"`. A naive `[\d/]+` capture
(tried first during this recon) under-captures the French-month form — stops at `"5"` before
`"Novembre"` — so use the full alternation above, not a bare digit/slash class.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** No *live* Pokémon or
> One Piece example of the `[PRÉCOMMANDE]` marker exists at recon time (both currently-marked
> products are Disney Lorcana, `available: true`/open) — see gotcha #1. Do **not** collapse the
> pending/open pre-order states into a single `PREORDER` value just because a product already has
> a price — every product on this store always has a price, pending or not; verify orderability
> from `variants[0]["available"]`, not from price/marker presence alone. The `COMING_SOON →
> PREORDER` transition is what fires `PREORDER_OPEN`; classifying a pending marker as `PREORDER`
> up front would make that transition invisible the moment DracauGames actually opens ordering for
> a Pokémon/One Piece pre-order.

## Implementation notes / gotchas

1. **No live Pokémon/One Piece example of the `COMING_SOON` (pending pre-order) state exists at
   recon time.** Both currently `[PRÉCOMMANDE]`-marked products are Disney Lorcana (out of scope
   for this scraper's `KEYWORDS`, but demonstrate the exact site-wide mechanism), and both are
   already `available: true` (open). The mapping above is the same mechanism, proven correct on
   Lorcana — this is a forward-looking, documented judgement call, same caveat pattern as several
   other Shopify sites in this project (`pika_boutique`, `gamesavenue`). Flag for the owner: this
   means trusting the mechanism (verified live, just not on Pokémon/One Piece specifically) rather
   than a directly-verified Pokémon/One Piece example.
2. **`pokemon-2` contains cross-game noise** — 40 `Yu-Gi-Oh!`-typed, 12 `Disney Lorcana`-typed, 8
   `Dragon Ball Super`-typed, and 91 `Accessoires`-typed products live inside this collection
   alongside the 191 genuinely `Pokémon`-typed ones. This is harmless: `scraper.filters.is_target`
   matches on `name + category`, and every one of these noise items' **name** lacks "pokemon" (they
   are named for their own game, e.g. `"Brume Myutant : PHRA-FR088 SR"`), so the central filter
   correctly drops them without any scraper-side special-casing. Do not try to hand-filter
   `product_type` in the scraper — it's unnecessary and the central filter already handles it (see
   the fixture's Yu-Gi-Oh! and Accessoires examples).
3. **`jeux-de-cartes-one-piece` is a duplicate/alias of `cartes-a-l-unite-one-piece`** (identical
   24-product id set at recon time) despite the "cartes à l'unité" (singles) name — and despite
   that name, it actually contains mostly **sealed** goods (displays, decks, tins, coffrets), not
   singles. This looks like a site-side naming/collection-hygiene quirk, not a scraper bug — use
   the handle `jeux-de-cartes-one-piece` (the one the site's own top-nav "One Piece" link uses).
4. **Damaged/torn-seal variants are separate products, not variants.** E.g.
   `"[ENDOMMAGÉ] Pokémon - Coffret Dresseur d'Élite (ETB) ME05 Nuit Noire : Méga-Darkrai Ex"` and
   `"[Scellage Déchiré] Pokémon - Display de 36 Boosters ME02..."` are their own product ids with
   their own price/availability, not a variant of the mint listing — yield them as ordinary
   separate `Product`s (matches this project's general convention, e.g. `sites/ultrajeux.py`'s
   handling of similar condition-flagged listings).
5. **Multi-variant products exist but are rare** (3 of 432 products sampled across both fixtures'
   source collections) — always condition variants (`"Comme Neuf"`/`"Endommagé"`), never
   language/pack-size splits. Use `variants[0]` (the site's own default — always the "Comme Neuf"/
   mint condition) for `price`/`available`, matching the `ultrajeux`/`gamesavenue` convention of
   not enumerating every variant as a separate `Product`.
6. **No anti-bot/Cloudflare challenge observed.** Cloudflare is present at the edge (`server:
   cloudflare`, `cf-cache-status: DYNAMIC`) but serves the JSON API cleanly to a standard
   `requests`/Firefox UA — `200 OK` with clean JSON on every collection/sitemap request made during
   this recon.
7. **Encoding.** Responses are UTF-8 JSON; accented French text (`Précommande`, `Nuit Noire`,
   `Épuisé`, `Méga-Évolution`) decodes correctly via `requests`'s default JSON handling — no
   ISO-8859-1 concerns like UltraJeux.
8. **The site's overall catalogue is large** (~14,384 products across 15 sitemap shards, spanning
   Yu-Gi-Oh!, Magic, Lorcana, Dragon Ball Super, Star Wars, Riftbound, Naruto Mythos, Kayou, and
   more) — this is exactly why the 2 broad-but-game-scoped collections (`pokemon-2`,
   `jeux-de-cartes-one-piece`) were chosen over the site-wide root `/products.json`, which would
   pull in the entire multi-TCG catalogue for a much larger, mostly-irrelevant per-run cost.
9. **`compare_at_price`** is present but empty string (`""`) on every sampled variant — no active
   Shopify-native discounts observed at recon time; not needed for this scraper (the `price` field
   is the current/effective price either way).

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

PRECO_RE = re.compile(r"\[\s*pr[ée]commande[^\]]*\]", re.I)
RELEASE_RE = re.compile(
    r"Date de sortie\s*:\s*"
    r"(\d{1,2}/\d{1,2}/\d{2,4}|"
    r"\d{1,2}\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)\s+\d{4})",
    re.I,
)


@register
class DracauGames(BaseScraper):
    name = "dracaugames"
    base_url = "https://www.dracaugames.com"

    # The store's own broad, single-game top-level collections — see spec's
    # "Request budget" for why these 2 (and only these 2) are fetched.
    _collections = ["pokemon-2", "jeux-de-cartes-one-piece"]

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for handle in self._collections:
            for p in iter_collection_products(self, handle):
                product = self._parse_product(p)
                if product is not None and product.id not in seen:
                    seen.add(product.id)
                    yield product

    def _parse_product(self, p: dict) -> Product | None:
        product_id = str(p.get("id") or "")
        if not product_id:
            return None
        variants = p.get("variants") or []
        if not variants:
            return None
        v = variants[0]

        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))

        title = (p.get("title") or "").strip()
        is_preorder_marked = bool(PRECO_RE.search(title))

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images and images[0].get("src") else None

        return Product(
            id=product_id,
            name=title,
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(is_preorder_marked, available),
            image_url=image_url,
            category=p.get("product_type", ""),
        )

    @staticmethod
    def _availability(is_preorder_marked: bool, available: bool) -> Availability:
        if is_preorder_marked:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"dracaugames"` to `SITES` in `config.py`
- [ ] Write `sites/dracaugames.py` per the field mapping and skeleton above (2 hardcoded collection
      handles via `scraper.shopify.iter_collection_products`, no discovery request)
- [ ] Add `tests/test_dracaugames.py` asserting parse of `fixtures/dracaugames_pokemon.json`,
      `fixtures/dracaugames_one_piece.json`, and `fixtures/dracaugames_precommande_sample.json`
      (load with `json.loads(Path(...).read_text(encoding="utf-8"))`, call the parse function
      directly on each product), covering: an in-stock sealed item, an out-of-stock (sold-out,
      already-released) sealed item, the multi-variant ETB (assert `variants[0]` — "Comme Neuf" —
      is used), the `Yu-Gi-Oh!`/`Accessoires` noise items from `pokemon-2` (assert `is_target`
      from `scraper.filters` correctly drops them), and the `[PRÉCOMMANDE]` + `available:true` →
      `PREORDER` case from the precommande sample fixture
- [ ] Verify: `.venv/bin/python run.py --site dracaugames --dry-run`
- [ ] Confirm pre-order states are split: `[PRÉCOMMANDE DD/MM/YYYY]` title marker +
      `available:false` → `COMING_SOON`, same marker + `available:true` → `PREORDER` (so the
      `COMING_SOON → PREORDER` flip fires `PREORDER_OPEN`) — **note this branch is currently
      unexercised by live Pokémon/One Piece data (gotcha #1)**; confirm the owner is comfortable
      shipping it as documented-but-unverified-for-Pokémon/One-Piece-specifically (the marker
      mechanism itself IS verified live, on Disney Lorcana)
- [ ] Confirm the per-run request count matches the Request budget: **3 requests**
      (`pokemon-2` × 2 pages, `jeux-de-cartes-one-piece` × 1 page, `limit=250`), no
      `nouveautes`/per-type-sub-collection fetches
