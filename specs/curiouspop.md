# Site spec: curiouspop

- **Base URL:** `https://curiouspop.com`
- **Listing URL(s):** WooCommerce Store API, **no filter params** (full unfiltered
  catalogue, paginated):
  `https://curiouspop.com/wp-json/wc/store/v1/products?per_page=100&page=N`
- **Rendering:** JSON API — the public, unauthenticated **WooCommerce Store API**
  (`/wp-json/wc/store/v1/products`), the same endpoint used by
  `sites/konobacards.py`. Confirmed by plain `curl` returning full structured JSON
  (no auth, no cookies). This is WordPress + WooCommerce (`wp-json`, `wc/store/v1`
  namespace, standard Yoast robots block all present).
- **robots.txt / rate limits:** Standard WordPress/Yoast robots.txt — disallows only
  `/wp-admin/`, `wc-logs`/`woocommerce_transient_files`/`woocommerce_uploads`, and
  `add-to-cart` query URLs. No disallow on `/wp-json/`, no crawl-delay. Sitemap:
  `https://curiouspop.com/sitemap.xml`. No special headers signalling rate limits on
  the API responses either. The project's default `HttpClient` throttle is polite and
  sufficient.
- **Games covered & how distinguished:** This is a **general TCG/collectibles shop**,
  not a Pokémon/One Piece-only store — the 183-product catalogue also contains Funko
  Pop (69 category hits), board games ("jeu de société", 19), PSA/PCA graded single
  cards (22), and accessories, alongside Pokémon and One Piece product lines. There is
  **no single game-scoped listing URL** to set as a `game_hint` — the central
  `scraper.filters.is_target()` / `detect_game()` (keyed on `config.KEYWORDS` /
  `GAME_KEYWORDS`, matched against `name + category`) does the per-game split, exactly
  as designed. See "Games are mixed into other categories" below for why the scraper
  must yield the **entire** catalogue rather than a game-filtered subset.

## Pagination

`GET /wp-json/wc/store/v1/products?per_page=100&page=N`, `N` starting at 1. No search
or category filter — this is the full store catalogue.

`per_page=100` is the **confirmed hard cap**: `per_page=150` returns HTTP 400 with an
explicit message: `"per_page doit être compris entre 0 (inclus) et 100 (inclus)"`
(French for "per_page must be between 0 and 100 inclusive"). Same cap as konobacards.

Response headers confirm exact totals: `x-wp-total: 183`, `x-wp-totalpages: 2` at
`per_page=100` (recon time). Stop condition: loop until a page returns **fewer than
100 items** (or an empty array) — plain REST offset pagination, no "next link"
parsing required (though the API does also emit an RFC5988 `Link: rel="next"` header
if preferred).

Confirmed counts at recon time:
- Page 1: **100** products.
- Page 2: **83** products (< 100 → stop). No id overlap between the two pages
  (verified: `len(ids_p1 & ids_p2) == 0`).
- Total: **183**, exactly matching `x-wp-total`.

## Request budget

- **Listings to fetch per run:** **1** listing — the full, unfiltered product catalogue,
  paginated to completion. No per-game search/category split.
- **Max page size used:** `per_page=100` — confirmed real cap (150 → HTTP 400 with an
  explicit "must be between 0 and 100" message).
- **Estimated requests per run:** **2** = page 1 (100 items) + page 2 (83 items, short
  page ends the loop). This is about as lean as a paginated API gets — on par with
  the leanest Shopify sites in this repo, and leaner than konobacards' 5 (whose
  catalogue is ~2x the size and split by per-game search).
- **Redundant listings dropped:**
  - **Per-game category scraping** (`categorie-produit/cartes-pokemon`,
    `categorie-produit/cartes-one-piece`, etc., or `?category=<id>` filters) was
    considered and rejected: the catalogue is split across **~14 categories**
    (Funko Pop, Coffrets et boxes, Cartes pokémon, booster, Cartes gradées PCA PSA,
    Cartes Pokémon à l'unité, jeu de société, Pack, Pokémons, Displays Pokémon
    Japonaises, Accessoires, Pokémon Japonais, Cartes One Piece, Deck, …), and a
    single product can carry 2-3 of them at once (e.g. id 2379 carries `Cartes
    pokémon` + `Displays Pokémon Japonaises` + `Pokémon Japonais`). Enumerating and
    paginating every Pokémon/One-Piece-relevant category would cost **more**
    requests than fetching the whole unfiltered catalogue in 2 pages, for a strict
    **subset** of the coverage (see next point) — so it's both more expensive and
    less complete. Rejected.
  - **Per-game text search** (`search=pokemon` / `search=one+piece`, the approach
    `sites/konobacards.py` uses) was considered and rejected for a **coverage**
    reason, not just a request-count one: this store lists **graded single cards**
    (category `Cartes Pokémon à l'unité`, PSA/PCA graded) whose product **names
    never contain the word "pokémon" at all** — e.g. id 1337 `"Nosferalto obscur
    7/82 Team Rocket PCA 6"`, id 1348 `"Roucoups 22/102 set de base PSA 9"`. A
    `search=pokemon` text query would **silently miss every one of these 21
    single-card products** (confirmed: all 21 items in that category sampled, and
    none match `re.search(r"pok[eé]mon", name, re.I)`). Fetching the full catalogue
    is required for full coverage, and — matching the central `is_target()` logic,
    which matches against `name + category` — the category text ("Cartes Pokémon à
    l'unité") is what actually carries the "pokemon" signal for these items, not
    the name. Since the site is already small enough to fetch whole in 2 requests,
    there is no downside to doing so — it is simultaneously the cheapest **and**
    the only fully-covering option.
- **Dedup note:** Not applicable — the listing URL is a static, hardcoded pattern
  (`?per_page=100&page=N`, N incrementing); there is no dynamically-discovered
  category/series link list to dedupe.

## Games are mixed into other categories

Verified against the fixture with the project's actual `config.KEYWORDS = ["one
piece", "pokemon"]` / `EXCLUDE_KEYWORDS` and `is_target()` logic (matches
`name + category`, accent/case-insensitive):

- **81 of 183** products (44%) match Pokémon or One Piece — confirming the catalogue
  is genuinely mixed, not single-game.
- Of those 81: **61** match on the word "pokémon"/"pokemon" **in the name**; the
  remaining Pokémon matches (the 21 graded singles, e.g. `"Nosferalto obscur..."`)
  match only via **category** text (`"Cartes Pokémon à l'unité"`, `"Pokémons"`, …).
  This is exactly why the scraper must yield the *whole* catalogue and let the
  central filter's combined `name + category` matching do the work — a
  name-only scraper-side pre-filter would drop those 21.
- **One Piece is a single product today**: `"One Piece – Display Les Nouveaux
  Empereurs – OP09 – 24 boosters en français"` (id 2373, category `"Cartes One
  Piece"`). This is expected to grow as the shop stocks more One Piece product —
  the unfiltered full-catalogue fetch naturally picks up anything added later
  without needing a code change.

## Product container

Not HTML — each response page is a **JSON array**; one array element = one product.
No CSS selector; parse with `json.loads(self.get(url))`.

Verified against the fixture: `fixtures/curiouspop_p1.json` (100 products, raw page 1),
`fixtures/curiouspop_p2.json` (83 products, raw page 2), and `fixtures/curiouspop.json`
(the two pages merged into one 183-product array, for convenience) — 183 total,
matching `X-WP-Total` exactly, 0 duplicate ids.

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `product["id"]` (int, stringify) | `"2379"` | WooCommerce post id — stable & unique on the site (183/183 unique in the fixture). |
| name          | `html.unescape(product["name"])` | `"Display Pokémon 151 NEUF SCELLE – SV2A JAPONAIS"` | Raw JSON has HTML entities (`&#8211;` etc.) on 103/183 products — must `html.unescape`, same as konobacards. |
| url           | `product["permalink"]` | `"https://curiouspop.com/produit/display-pokemon-151-neuf-scelle-sv2a-japonais/"` | Already absolute; `self.absolute()` is a no-op safety net, not required. |
| price         | derived from `product["prices"]["price"]` (minor units, cents) | `"170,00 €"` | Format: `f"{int(minor)/100:.2f}".replace(".", ",") + " €"`. `prices.currency_code` is `"EUR"` on all 183 sampled products. **Every one of the 183 products has a non-empty price** at recon time — the "no price yet" (`COMING_SOON`) branch is untested against live data, kept only as the standard WooCommerce Store API fallback (see Availability mapping). |
| release       | *(no structured field)* | — | No release-date field anywhere in the schema. Only **one** product out of 183 (id 1781, `"Collection Premium- Pouvoirs en Evolution"`) has any release-adjacent text at all, and it's just the bare phrase `"Date de sortie officielle"` in `description` with **no actual date attached** — not usable. Leave `release=None`. |
| availability  | derived (see mapping below) | `OUT_OF_STOCK` | Primary (and, per this recon, **only observed**) signal: `product["is_in_stock"]` (bool). See the important caveat below the mapping table. |
| image_url     | `product["images"][0]["src"]` if `images` non-empty else `None` | `"https://curiouspop.com/wp-content/uploads/2025/02/Display-pokemon-151-Japonais.webp"` | |
| category      | `product["categories"][0]["name"]` if `categories` non-empty else `""` | `"Cartes pokémon"` (or `"Cartes One Piece"`, `"Cartes gradées PCA PSA"`, `"Coffrets et boxes"`, …) | First category is usually the game-level one (`"Cartes pokémon"` / `"Cartes One Piece"`) when present, but not guaranteed — e.g. id 1337's `categories` list is `["Cartes gradées PCA PSA", "Cartes pokémon", "Cartes Pokémon à l'unité"]`, so `categories[0]` there is the grading category, not the game one. This doesn't break central filtering since `is_target()`/`detect_game()` check the **whole** `name + category` string, not just `categories[0]` — but don't rely on `category` alone for a scraper-side game decision. |

## Availability mapping

**Important finding: this store has no observable pre-order mechanism at all.**
Checked exhaustively across all 183 products' `name`, `description`,
`short_description`, `slug`, and `categories` for any of: `précommande(s)`,
`pre-order`/`preorder`, `prochainement`, `réserv*`, `à venir`, `bientôt`, `coming
soon`, `sortie prévue` — **zero matches**. `is_on_backorder` is `false` on all 183
products (backorders are not enabled on any item), `is_purchasable` is `true` on all
183 (WooCommerce's "product page exists" flag, not an orderability one — same
caveat as konobacards), and `add_to_cart.text` is fully redundant with
`is_in_stock` (`"Ajouter au panier"` on all 18 in-stock items, `"Lire la suite"` on
all 165 out-of-stock items — not an independent signal). There is no WooCommerce
pre-order plugin field/tag/meta present in the Store API response (`tags: []` and
`brands: []` on every product).

Consequently, **every one of the 81 sampled Pokémon/One Piece products is currently
`is_in_stock: false`** (0 in stock at recon time) — there is no live example to
validate a `PREORDER` or `COMING_SOON` state against; the mapping below is the
correct/standard WooCommerce Store API convention (matching konobacards' fallback
rule) but is **untested against a real pre-order item on this site** because none
exists in the current catalogue:

- `is_in_stock: true` -> `Availability.IN_STOCK` (18/183 sampled products, none of
  them Pokémon/One Piece at recon time — the in-stock items sampled are Funko Pop,
  board games, and similar).
- `is_in_stock: false` **and** `prices.price` non-empty -> `Availability.OUT_OF_STOCK`
  (165/183 sampled products, including **all 81** Pokémon/One Piece matches).
- `is_in_stock: false` **and** `prices.price` empty/`None` -> `Availability.COMING_SOON`
  (standard WooCommerce "not yet priced" convention; **not observed** — every
  product in the fixture has a price).
- No confirmed `PREORDER` signal exists on this site today.

**Orderability signal (state which field decides it):** `product["is_in_stock"]`
(bool) is the only orderability signal this store's API exposes. Corroborated by
`product["stock_availability"]["class"]` (`"in-stock"` / `"out-of-stock"`, redundant
with `is_in_stock`). **Do not use `is_purchasable`** — it is `true` on all 183
products regardless of stock state, so (as with konobacards) it does not
distinguish orderable from not-orderable.

**Recommendation for the implementation agent — a defensive, name-based fallback:**
Several sibling WooCommerce sites in this repo (konobacards, hitndrop) mark
pre-orders with a `"Précommande(s)"` prefix in the product `name`, combined with
`is_in_stock` to split pending vs open, using the exact same
`re.compile(r"pr[ée]commandes?\b", re.IGNORECASE)` regex `sites/konobacards.py`
already defines. **Mirror that same rule here** (pending → `COMING_SOON` when
`is_in_stock: false`, open → `PREORDER` when `is_in_stock: true`) as a defensive
measure in case curiouspop starts using the same convention later — but note this
is **speculative**: zero examples exist in the current 183-product catalogue to
validate the regex against on this specific site. Until such a product appears, the
mapping collapses to the two simple states above (`IN_STOCK` / `OUT_OF_STOCK`), and
`COMING_SOON`/`PREORDER` will simply never be emitted for curiouspop — which is
correct and honest given the data, not a bug. **Do not invent a fake PREORDER state
for merely-out-of-stock Pokémon/One Piece items** just because this repo cares about
catching pre-orders — an item with no pre-order signal that is simply
`is_in_stock: false` is `OUT_OF_STOCK`, full stop.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A pre-order
> that's merely announced (shown out of stock / `available:false` / no "add to cart") is
> `COMING_SOON`, **not** `PREORDER` — even when it already has a price and a `Preorder`
> tag. The engine fires the "Précommande ouverte" (`PREORDER_OPEN`) alert **only** on the
> `COMING_SOON → PREORDER` transition (see `scraper/diff.py`); if you classify a pending
> pre-order as `PREORDER` up front, its value never changes when it opens, no event fires,
> and the user is never told it became orderable. A real price alone does **not** mean a
> pre-order is open — verify orderability from the stock signal, not the price.

## Implementation notes / gotchas

- **Language: this is a mixed FR/JP store, not a whole-catalogue Japanese-import
  store — do NOT set `language_hint = "jp"`.** Evidence: applying the project's own
  `is_french()` heuristic (`scraper.filters`, matches uppercase `EN`/`JP`/etc. codes
  or the words `english`/`anglais`/`japanese`/`japonais`) against `name + category`
  across all 183 products, **179/183 (98%) are untagged** (read as French by
  default, per the standard French-retailer convention this project already uses
  for e.g. ultrajeux/konobacards) and only **2 products explicitly mention "Japon"**
  (both Pokémon displays: id 2431 `"Display Japonaise M2A Mega Brave"` and id 2379
  `"Display Pokémon 151 NEUF SCELLE – SV2A JAPONAIS"`), with **2 more explicitly
  labelled `"français"`**. This is the same untagged-default-French / tagged-import
  pattern every other French retailer in this repo already follows — leave the name
  heuristic (`is_french_product`) to decide per-product, exactly as designed.
- **Known gap in the shared `is_french()` regex (core engine, not this scraper's to
  fix, but worth flagging):** the shared regex matches masculine `"japonais"` but
  **not** feminine `"japonaise"`/`"japonaises"`, because `\bjaponais\b` requires a
  word boundary immediately after the `s` and the trailing `e` in the feminine form
  breaks that boundary. Concretely, id 2431 `"Display Japonaise M2A Mega Brave"`
  (category `"Displays Pokémon Japonaises"`) is explicitly, unambiguously a Japanese
  import in both its name and category, yet the shared heuristic currently reads it
  as French. This doesn't need fixing in `sites/curiouspop.py` (it's `scraper/filters.py`
  code, shared by every site), but the implementation agent — or whoever later
  touches `filters.py` — should know this false-negative exists and where it comes
  from; it will route that one item into the French-only deal channels/watchlist
  checks incorrectly today.
- The catalogue includes plenty of non-TCG products (Funko Pop, board games,
  accessories) — this is expected and handled entirely by the central
  `is_target()`/`EXCLUDE_KEYWORDS` filter; the scraper itself does **no** filtering
  and should yield every product it finds, per the project convention.
- `category` is not consistently game-scoped as `categories[0]` (see field mapping
  note above) — this is fine because central filtering uses the whole
  `name + category` string, not just the first category.
- One product (id 1596, `"Coffret Dracaufeu Ultra premium – Vente uniquement en
  Boutique à Paris-"`) is explicitly marked in-store-only in its own name; nothing
  special to do about it (still `is_in_stock: false` / has a price like any other
  product), just noted in case its wording looks odd in a Discord embed.
- No authentication, no cookies, no anti-bot friction observed — a plain `curl`
  with a browser User-Agent returns clean JSON immediately (HTTP/2 200, ~0.7s).

## Suggested skeleton

```python
"""CuriousPop scraper — WooCommerce Store API JSON, no HTML scraping.

Fetches the *entire* unfiltered product catalogue (2 pages at per_page=100) rather
than a per-game search or category filter — see specs/curiouspop.md "Request
budget" / "Games are mixed into other categories" for why: the catalogue mixes
Pokémon/One Piece in with Funko Pop, board games, and graded singles across ~14
overlapping categories, and graded single cards (e.g. "Nosferalto obscur 7/82 Team
Rocket PCA 6") carry no "pokemon" text in their name at all — only in their
category — so a name-based search would under-cover. The central
scraper.filters.is_target()/detect_game() (name + category) does the per-game
split; this scraper's only job is to yield every product it finds.

No confirmed pre-order signal exists on this site (see spec) — availability is
derived purely from is_in_stock today; a defensive "Précommande" name-regex
(mirroring sites/konobacards.py) is included for forward-compatibility but is
untested against real data.
"""

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

PAGE_SIZE = 100       # confirmed hard cap: per_page=150 -> HTTP 400
MAX_PAGES = 10        # generous headroom guard, same rationale as konobacards


@register
class CuriousPop(BaseScraper):
    name = "curiouspop"
    base_url = "https://curiouspop.com"
    # No language_hint: mixed FR/JP catalogue, name heuristic decides per product.

    def fetch(self):
        for page in range(1, MAX_PAGES + 1):
            url = (
                f"{self.base_url}/wp-json/wc/store/v1/products"
                f"?per_page={PAGE_SIZE}&page={page}"
            )
            data = json.loads(self.get(url))  # non-JSON -> log + return, don't raise
            if not data:
                return
            for item in data:
                product = self._parse_item(item)
                if product is not None:
                    yield product
            if len(data) < PAGE_SIZE:
                return
        # log a warning: hit MAX_PAGES cap

    def _parse_item(self, item):
        product_id = item.get("id")
        if not product_id:
            return None
        name = html.unescape(item.get("name", ""))
        # price: prices["price"] minor units -> "xx,xx €", None if empty
        # availability: is_in_stock True -> IN_STOCK
        #               is_in_stock False + price empty -> COMING_SOON
        #               is_in_stock False + price set -> OUT_OF_STOCK
        #               (optional defensive precommande-name-regex branch, see spec)
        # image_url: images[0]["src"] or None
        # category: categories[0]["name"] or ""
        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(item.get("permalink", "")),
            category=category,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
        )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "curiouspop" to SITES in config.py
- [ ] Write sites/curiouspop.py per field mapping above (single unfiltered listing,
      2 pages/run, per_page=100 cap)
- [ ] Add tests/test_curiouspop.py asserting parse of fixtures/curiouspop.json
      (183 products) and/or the two raw pages fixtures/curiouspop_p1.json (100) /
      fixtures/curiouspop_p2.json (83) for pagination-stop-condition testing
- [ ] Verify: `.venv/bin/python run.py --site curiouspop --dry-run`
- [ ] Confirm no `language_hint` is set (mixed FR/JP catalogue — see Implementation
      notes) and be aware of the separate, pre-existing `is_french()` feminine-form
      gap noted above (not this scraper's bug to fix)
- [ ] Confirm pre-order states are split if/when this site ever shows a
      "Précommande" name signal: announced/not-yet-orderable -> COMING_SOON,
      open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires
      PREORDER_OPEN) — currently untestable against live data, no example exists
- [ ] Confirm the per-run request count matches the Request budget: **2 requests**
      (per_page=100, 2 pages, no per-game search/category split, no discovery
      request needed — the listing URL is static)
