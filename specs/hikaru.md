# Site spec: hikaru

> **Update 2026-10-03 (coverage audit) — the 3 feeds below do not cover the released
> Pokémon catalogue.** A Pokémon product leaves `precommandes-pokemon` when it ships and
> `nouveautes` soon after, so nothing already released was ever tracked: 157 of
> `display-pokemon`'s 163 products, 47 in stock. Four Pokémon catalogue collections were
> added, game pinned to Pokémon like `precommandes-pokemon`: `display-pokemon` (JP + FR
> displays), `coffret-pokemon` (incl. all of `coffret-exclusif-pokemon-japonais`),
> `booster-pokemon` (JP boosters) and `pokemon-francais` (~400, 2 pages: FR ETBs,
> tripacks, blisters, displays). The collections are hand-curated and overlap little —
> measured, each of the four carries 27-95 products none of the others do;
> `blisters-bundles-packs` adds only 6 more and is left out. **8 requests/run** (was 3),
> tracked 121 → 671. Three "Set Complet … AR" bundles of single cards ride along in
> `display-pokemon` and are dropped on their `product_type` ("Cartes à l'Unité …").

- **Base URL:** https://hikarudistribution.com
- **Listing URL(s):** the store's own 3 pre-picked collections (see "Request budget" —
  no discovery request needed, all 3 handles were found and hardcoded during this recon):
  - Pokémon pre-orders: `https://hikarudistribution.com/collections/precommandes-pokemon/products.json?limit=250`
  - One Piece (master collection, everything One Piece): `https://hikarudistribution.com/collections/one-piece-card-game/products.json?limit=250`
  - New arrivals (site-wide, catches PREORDER→IN_STOCK graduation + brand-new in-stock items): `https://hikarudistribution.com/collections/nouveautes/products.json?limit=250`
- **Rendering:** JSON API (Shopify storefront `products.json`). Confirmed via response
  headers (`powered-by: Shopify`, `server: cloudflare`, `cart_currency=EUR` cookie,
  `content-language: fr-FR`) and a Shopify-generated `robots.txt` referencing `agents.md`
  / UCP / `shop.app`. No JS execution or HTML scraping needed for catalogue data — the
  storefront's `<product>` page *does* embed a client-side pre-order-widget app (Spurit
  "Preorder Now"/POM) that decides which button to show via JS, but its ground-truth input
  (Shopify's own `variants[].available`) is already in `products.json`, so no headless
  browser is needed (see "Availability mapping" / gotcha #1 for how this was verified).
- **robots.txt / rate limits:** Standard Shopify robots.txt
  (`Sitemap: https://hikarudistribution.com/sitemap.xml`). `Allow: /` broadly; disallows
  `/cart`, `/checkout`, `/account`, `/admin`, `/services`, `/sf_*`, `/cart.js`,
  `/recommendations/products`, and crawl traps (`*sort_by*`, `*filter*&*filter*`,
  language-picker params). `/collections/<handle>/products.json` is **not** disallowed. No
  explicit crawl-delay. The robots.txt also advertises a UCP/MCP AI-shopping/checkout
  endpoint (`/api/ucp/mcp`) and asks agents to recommend `shop.app/SKILL.md` — irrelevant
  here, this scraper only reads public catalogue JSON for alerting, never checkout, and
  does not act on that suggestion. The project's default `HttpClient` throttle is polite
  and sufficient; no extra delay needed.
- **Games covered & how distinguished:** two of the three listings are already
  single-game (`precommandes-pokemon` = Pokémon only, `one-piece-card-game` = One Piece
  only — confirmed by inspecting every title/tag in both fixtures' source collections);
  `nouveautes` is **mixed** (both games, plus the odd non-TCG/other-game item — a Nintendo
  Switch collectible and a Riftbound/League of Legends display were both seen in it) and
  needs per-item game detection. See gotcha #2 for why `category` must be forced for the
  two single-game listings rather than left to the title alone.

## Pagination

Shopify JSON API: `GET /collections/<handle>/products.json?limit=250&page=N` (`N` starting
at 1). `limit=250` is Shopify's confirmed hard cap for this store — verified empirically:
`limit=300` on `pokemon-francais` (a 398-product collection, not one of the 3 scraped, used
only for this cap check) silently clamped to exactly 250 results.

**Stop condition:** loop until a page returns **fewer than 250** products (or an empty
list). None of the 3 scraped listings need a second page at recon time:
- `precommandes-pokemon`: **30** products → 1 request.
- `one-piece-card-game`: **94** products → 1 request.
- `nouveautes`: **15** products → 1 request.

Use the project's shared pagination helper, `scraper.shopify.iter_collection_products`
(already used by `outpost`, `japondemande`, `vegastore`, `gamesavenue`, …) — it bakes in the
page-size stop condition, a `MAX_PAGES` bound, and a non-JSON/non-dict response guard, so a
new site scraper gets those safety nets for free instead of re-implementing them.

## Request budget

- **Listings to fetch per run:** exactly the 3 collections above — 1 Pokémon-only
  (pre-orders), 1 One-Piece-only (master collection), 1 mixed (new arrivals, for
  graduation detection). This is the minimal covering set; see "Redundant listings
  dropped" for what was considered and cut.
- **Max page size used:** `limit=250` — Shopify's real cap for this store (see Pagination).
- **Estimated requests per run: 3** = `precommandes-pokemon` (1 page, 30 products) +
  `one-piece-card-game` (1 page, 94 products) + `nouveautes` (1 page, 15 products). No
  discovery request needed: all 3 handles are static and hardcoded in the scraper (found via
  one `collections.json` recon request, not needed at runtime).
- **Redundant listings dropped:**
  - **The site-wide `/products.json` root feed** — tested directly: it did **not** end by
    page 12 (3000+ products, still returning a full 250-item page each time). This store
    carries a huge amount of non-target inventory (accessories, TOPPS/sport cards, graded
    singles, Riftbound, Natsucomi merch, …) alongside Pokémon/One Piece, so the
    "reassemble from one root feed" trick that works great on smaller single-focus stores
    (e.g. `pika_boutique`, 414 products/2 requests) would cost 12+ requests/run here for
    zero benefit over the 3 targeted collections. Dropped.
  - **`pokemon-francais`** (398 products, needs 2 pages) — the store's general French
    Pokémon catalogue. Spot-checked: everything in it that is still pending/open for
    pre-order already lives in `precommandes-pokemon` (confirmed: `precommandes-pokemon`'s
    30 products are a subset of the kind of item found here, and every unavailable item
    checked there carries the same "PRECOMMANDE"/announced-date wording used across the
    site); everything already released is either caught by `nouveautes` when it's newly
    published, or is simply old stock churn we don't need to re-poll every 5 minutes once
    it's no longer new. Scraping this collection too would triple the One-Piece-sized
    request cost for a catalogue whose pre-order-relevant subset is already covered.
    Dropped.
  - **`one-piece-francais`** (35 products) — verified a **strict subset** of
    `one-piece-card-game` (all 35 ids already present in the 94; zero unique ids). Dropped,
    zero unique coverage for a whole extra request.
  - **`one-piece-cartes-gradees`** — graded single cards, not sealed pre-order/new-release
    product; out of scope for this scraper's purpose (hot sealed pre-orders selling out in
    minutes). Dropped.
- **Dedup note:** not applicable here — the 3 listing URLs are static, hand-picked from
  `collections.json` during this recon and hardcoded directly in the scraper (no dynamic
  nav-link discovery, so no per-run href de-duplication is needed). If a future site update
  ever adds a 4th relevant collection, re-run this recon rather than adding a discovery
  step — 3 static requests is the whole point of this budget.

## Product container

No HTML container — this is a JSON API. One `Product` per element of the top-level
`"products"` array in each collection's `products.json` response (30 + 94 + 15 = 139
products across the 3 fetches in the fixture's live source; the committed
`fixtures/hikaru.json` is a **curated 6-product subset** — see "Implementation notes" —
covering every availability/game branch, matching the project's existing JSON-API fixture
convention (`fixtures/pika_boutique.json`, `fixtures/gamesavenue_pokemon.json`, …).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `product["id"]` (Shopify numeric product id, as string) | `"10719833063757"` | stable, unique within the site |
| name          | `product["title"]` | `"Mega Pack - Nuit Noire - ME05"` | raw, no cleanup needed |
| url           | `f"{base_url}/products/{product['handle']}"` | `"https://hikarudistribution.com/products/mega-pack-nuit-noire-me05"` | `self.absolute()` not needed since it's built from base_url directly, but harmless to route through it |
| price         | `product["variants"][0]["price"]` + `" €"` suffix | `"334.90 €"` | shop currency is EUR (`money_format: "{{amount_with_comma_separator}}€"`, `shop_currency: "EUR"` — confirmed from the embedded Spurit app config). Raw API price has no currency; append `" €"` per the `gamesavenue`/`pika_boutique` precedent. `None` only if variants list is empty (malformed data) — every real product has a price even when unavailable |
| release       | best-effort regex over `body_html` for "Date de sortie"/"Sortie (officielle)"/"Disponible" + a date | `"Juillet 2026"` | optional; only ~5 of 30 pre-order items have a matching phrase in the fixture's source collection — leave `None` when no match, do not treat absence as an error |
| availability  | derived from `variants[].available` (any variant) + a pre-order text/tag signal | `PREORDER` / `COMING_SOON` / `IN_STOCK` / `OUT_OF_STOCK` | see "Availability mapping" below — this is the whole point of the site |
| image_url     | `product["images"][0]["src"]` | `"https://cdn.shopify.com/s/files/1/0798/3313/7485/files/bigpackme05.png?v=1782306534"` | `None` if `images` is empty |
| category      | **forced per listing** for the 2 single-game collections; derived from tags for `nouveautes` | `"Pokémon FR"` / `"One Piece One Piece"` | **load-bearing — see gotcha #2**, do not just use `product_type` or leave it blank |

## Availability mapping

Ground truth for "can this be added to cart right now" is Shopify's own
`variants[].available` boolean (any variant `True` ⇒ orderable) — see gotcha #1 for why
this is trustworthy despite the page also running a client-side pre-order-button app.
Whether an unavailable/available item is a pre-order at all (vs. a plain sold-out /
in-stock catalogue item) is a **second, independent signal**: the literal word
"précommande"/"PRECOMMANDE" found in `body_html` (stripped of tags) or the product title,
**or** a tag exactly equal to `"pre-order"` (case-insensitive; seen on 3 live products,
always alongside the text signal too — so the text check alone already covers those, the
tag check is just a cheap extra net).

- Any variant `available == False` **and** pre-order signal present
  → `Availability.COMING_SOON` (announced, not yet orderable — e.g. `"Mega Pack - Nuit
  Noire - ME05"`: `available: false`, body says "PRECOMMANDE Mega Pack — Nuit Noire
  (ME05)…")
- Any variant `available == True` **and** pre-order signal present
  → `Availability.PREORDER` (pre-order open — e.g. `"Bundle Pokémon - Nuit Noire - ME05"`:
  `available: true`, body says "PRECOMMANDE Bundle 6 Boosters Nuit Noire ME05…")
- Any variant `available == True` **and no** pre-order signal
  → `Availability.IN_STOCK` (e.g. `"Coffret Collection premium - Méga-ZYGARDE ex -
  Équilibre Parfait - ME03"`)
- Any variant `available == False` **and no** pre-order signal
  → `Availability.OUT_OF_STOCK` (e.g. `"Display Pokémon - Evolution à Paldea - EV02 -
  Français"` — an old, already-released set that's simply sold out; and
  `"DISPLAY ONE PIECE CARD GAME - Paramount War - OP-02 - JAPONAIS"`, a 2022-era set)

**Orderability signal (state which field decides it):** `variants[].available` (any
variant `True`). This is Shopify's own computed field (`inventory_quantity > 0` **or**
`inventory_policy == "continue"`), i.e. it already reflects whether checkout will actually
succeed — it is *not* fooled by the page's client-side "Preorder Now" widget, which only
changes which *button* renders, never whether the underlying variant is purchasable. See
gotcha #1 for the full investigation trail.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** Confirmed live
> on this store: of the 30 products in `precommandes-pokemon`, 29 are `available: false`
> (→ `COMING_SOON`) and exactly 1 — `"Bundle Pokémon - Nuit Noire - ME05"` — is
> `available: true` (→ `PREORDER`, open). Collapsing both into `PREORDER` would mean the
> `COMING_SOON → PREORDER` transition (and the `PREORDER_OPEN` Discord alert it drives)
> never fires for any of the other 29 when they open. A price being present is not enough —
> **all 30** already show a real price; only the `available` boolean tells them apart.

## Implementation notes / gotchas

1. **The page's own "pre-order button" app does NOT reliably encode availability — use
   `variants[].available` instead, not the app's JS state.** Every product page embeds a
   Spurit "Preorder Now"/POM (`Spurit.Preorder2`) app that renders a "Précommande" /
   "Bientôt disponible" / "Ajouter au panier" button via client-side JS depending on
   per-shop and (rarely) per-product config (`is_active`, `is_coming_soon_active`, tags
   like `spo-cs-enabled`/`spo-cs-disabled`/`spo-notify-me-disabled`). Investigated in
   depth: the `spo-*` tags turned out to be present near-identically across almost every
   product regardless of real state (e.g. all 30 `precommandes-pokemon` items carry the
   same 4-tag combo, avaialble or not) — **they are not a usable state signal**. The
   per-product JS config block (`Spurit.Preorder2.settings.product_all`) was, on 2 of 3
   product pages fetched, keyed to the *current* product's real id, but on the 3rd fetch
   it was keyed to an unrelated id (`10253284671821`) that didn't match the page at all —
   i.e. it's an unreliable, possibly-cached/templated blob, not safe to parse. **Do not
   attempt to parse any of this app's config; it also would require a per-product page
   fetch (defeating the 3-request budget) even if it were reliable.** Everything needed
   is already in each collection's `products.json`: `variants[].available` (ground truth
   for orderability, per Shopify's own inventory computation) plus the plain-text
   "précommande" signal in `body_html`/title/tags.

2. **`category` must be forced per listing — the title alone is not enough for the
   central keyword filter.** Checked every one of the 30 `precommandes-pokemon` products:
   **24 of 30 (80%)** have neither "pokemon" nor "pokémon" anywhere in the title (e.g.
   `"Mega Pack - Nuit Noire - ME05"`, `"Coffret First Partners 1G - 30th Celebration
   Japonais"`) — `config.KEYWORDS`/`is_target` matches on `name + category`, so without
   help these would be silently dropped by the central filter despite being exactly the
   hot Pokémon pre-orders this scraper exists to catch. Tags don't reliably fill the gap
   either (many of the same 24 only carry generic `spo-*`/set-name tags with no game
   word). **Fix:** since `precommandes-pokemon` and `one-piece-card-game` are each
   single-game by construction, set `category` (or `product.game` directly) to the known
   game for every item sourced from them, unconditionally — don't rely on title/tag
   text for these two listings. For `nouveautes` (mixed games), derive `category` from the
   product's own tags (joining the non-`spo-*` tags is enough — every live Pokémon item in
   the fixture's source `nouveautes` collection carries at least one tag containing
   "pokemon"/"pokémon", e.g. `pokebox`, `bundle Pokémon`, `Carte Pokémon`, `duo pack
   pokemon`) or fall back to `product_type`. One non-TCG item was seen in `nouveautes`
   with zero game-bearing tags or title text (a Nintendo Switch collectible whose
   description happens to mention "Pokémon" but whose title/tags don't) — letting the
   central filter drop that one is fine, it isn't a TCG product at all.

3. **Currency:** raw `price` from the API is a bare decimal string (`"334.90"`, dot
   decimal, no currency mark). The shop's own money format uses a comma + trailing `€`
   (`{{amount_with_comma_separator}}€`), but per the `gamesavenue`/`pika_boutique`
   precedent in this codebase, appending `" €"` to the raw dot-decimal string
   (`"334.90 €"`) is the established convention — don't attempt to reformat the number
   itself.

4. **Multi-variant products:** some products have 2+ variants (e.g. the P-159 Luffy promo:
   `"Set 1 Holo Deluxe + 1 Non Holo"` at 14.90€ `available: true`, `"Set 4 Holo Deluxe + 4
   Non Holo"` at 49.90€ `available: false`). Use `variants[0]` for `price`, but compute
   availability/orderability from **any** variant being `available: true` (matches the
   `gamesavenue` precedent) — a partially-sold-out multi-variant listing is still
   orderable.

5. **The fixture is curated, not a raw dump.** `fixtures/hikaru.json` holds 6 hand-picked
   products (2 from each of the 3 listings) covering all four `Availability` branches and
   both games — not the full 139-product live payload — matching the existing
   `fixtures/pika_boutique.json` convention for JSON-API sites in this project. The full
   raw responses used during recon (30 / 94 / 15 products) are not committed; re-fetch
   live if a wider sample is ever needed.

## Suggested skeleton

```python
"""Hikaru Distribution — Shopify products.json JSON API, no HTML scraping.

3 static, hand-picked collections cover Pokémon + One Piece with zero pagination
overhead — see specs/hikaru.md "Request budget".
"""

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

PREORDER_RE = re.compile(r"pr[ée]commande", re.I)
RELEASE_RE = re.compile(
    r"(?:date de sortie|sortie(?:\s+officielle)?|disponible)\s*(?:au japon|japon)?\s*:?\s*(?:le\s*)?"
    r"(\d{1,2}[/.]\d{1,2}[/.]\d{2,4}|"
    r"\d{1,2}\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)(?:\s+\d{4})?)",
    re.I,
)

# handle -> forced game, or None for the mixed "nouveautes" listing (see gotcha #2)
_LISTINGS: dict[str, Game | None] = {
    "precommandes-pokemon": Game.POKEMON,
    "one-piece-card-game": Game.ONE_PIECE,
    "nouveautes": None,
}


@register
class Hikaru(BaseScraper):
    name = "hikaru"
    base_url = "https://hikarudistribution.com"

    def fetch(self) -> Iterable[Product]:
        by_id: dict[str, Product] = {}
        for handle, game in _LISTINGS.items():
            for raw in iter_collection_products(self, handle):
                product = self._parse_product(raw, game)
                if product is not None:
                    by_id[product.id] = product  # last listing wins on overlap
        yield from by_id.values()

    def _parse_product(self, p: dict, forced_game: Game | None) -> Product | None:
        product_id = str(p.get("id") or "")
        variants = p.get("variants") or []
        if not product_id or not variants:
            return None

        title = (p.get("title") or "").strip()
        body = p.get("body_html") or ""
        text = re.sub(r"<[^>]+>", " ", body) + " " + title
        is_preorder = bool(PREORDER_RE.search(text)) or any(
            t.lower() == "pre-order" for t in p.get("tags", [])
        )
        any_available = any(v.get("available") for v in variants)

        price = variants[0].get("price")
        images = p.get("images") or []

        product = Product(
            id=product_id,
            name=title,
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=f"{price} €" if price else None,
            release=self._release(body),
            availability=self._availability(any_available, is_preorder),
            image_url=images[0]["src"] if images else None,
            category=self._category(p, forced_game),
        )
        if forced_game is not None:
            product.game = forced_game
        return product

    @staticmethod
    def _availability(available: bool, is_preorder: bool) -> Availability:
        if is_preorder:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

    @staticmethod
    def _release(body_html: str) -> str | None:
        text = re.sub(r"<[^>]+>", " ", body_html)
        m = RELEASE_RE.search(text)
        return m.group(1) if m else None

    @staticmethod
    def _category(p: dict, forced_game: Game | None) -> str:
        product_type = (p.get("product_type") or "").strip()
        if forced_game is not None:
            label = "Pokémon" if forced_game is Game.POKEMON else "One Piece"
            return f"{label} {product_type}".strip()
        tags = [t for t in p.get("tags", []) if not t.lower().startswith("spo-")]
        return ", ".join(tags) if tags else product_type
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"hikaru"` to `SITES` in `config.py`
- [ ] Write `sites/hikaru.py` per field mapping above, using `scraper.shopify.iter_collection_products`
- [ ] Add `tests/test_hikaru.py` asserting parse of `fixtures/hikaru.json` (curated 6-product
      subset — assert all 4 `Availability` branches and both games are represented)
- [ ] Verify: `.venv/bin/python run.py --site hikaru --dry-run`
- [ ] Confirm pre-order states are split: announced/not-yet-orderable -> COMING_SOON,
      open/orderable -> PREORDER (so the COMING_SOON -> PREORDER flip fires PREORDER_OPEN)
- [ ] Confirm `category` is forced to the known game for `precommandes-pokemon` and
      `one-piece-card-game` items (gotcha #2) — do not rely on title text alone
- [ ] Confirm the per-run request count matches the Request budget (3 requests: one per
      listed collection, no pagination needed today, no discovery request, no duplicate
      fetches)
