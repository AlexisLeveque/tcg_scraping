# Site spec: all4play

- **Base URL:** https://all4play.fr (`https://www.all4play.fr` redirects here — call the
  API on the bare host to avoid the extra hop; both schemes/hosts return HTTP 200 but the
  effective URL after redirect is always `https://all4play.fr/`)
- **Listing URL(s):** JSON API — see below. No HTML listing is needed.
  - Pokémon: `https://all4play.fr/wp-json/wc/store/v1/products?category=pokemon&per_page=100`
  - One Piece: `https://all4play.fr/wp-json/wc/store/v1/products?category=one-piece&per_page=100`
- **Rendering:** JSON API — WooCommerce **Store API** (`wp-json/wc/store/v1`), the same
  public, unauthenticated REST layer used by `fuji-store` (see `specs/fuji_store.md` — this
  site is effectively the same store engine, smaller catalogue). No headless browser, no
  TLS fingerprinting concern: plain `requests` with no custom User-Agent even gets a clean
  200 (`server: Apache/2.4.67 (Debian)`, no Cloudflare/WAF headers observed).
- **robots.txt / rate limits:** `https://all4play.fr/robots.txt` disallows only
  `/wp-admin/`, WooCommerce log/upload paths (`wc-logs`, `woocommerce_transient_files`,
  `woocommerce_uploads`), and `?add-to-cart=` URLs — none of that applies to the Store API
  reads used here. No documented rate limit; this plan is 2 requests/run against the
  site's own host.
- **Games covered & how distinguished:** WooCommerce product **category slug**.
  `category=pokemon` (term id 29, 42 products total) and `category=one-piece` (term id 33,
  22 products total). Each request is scoped to one game already, so set `game_hint`
  (`Game.POKEMON` / `Game.ONE_PIECE`) per listing rather than relying on name/category
  detection — see "Request budget" for why a single combined-category request was
  considered and rejected.

## Pagination

Standard WordPress REST pagination: `page=N` (1-indexed), `per_page=100` (the real
server-enforced cap — `per_page=200` returns HTTP 400 `rest_invalid_param`: *"per_page doit
être compris entre 1 (inclus) et 100 (inclus)"*, verified). Both catalogues are far under
the cap, so **each listing is exactly one page**:
- Pokémon: `X-WP-Total: 42`, `X-WP-TotalPages: 1`.
- One Piece: `X-WP-Total: 22`, `X-WP-TotalPages: 1`.

Implement the loop generically anyway (`page` starting at 1, stop when
`page > X-WP-TotalPages` read from the first response, or when a page returns fewer than
`per_page` items) so growth past 100 products in a category is handled automatically
without a code change — but expect it to run exactly one iteration per listing today.

## Request budget

- **Listings to fetch per run:** 2 covering listings (Pokémon category, One Piece
  category), each a single page. No `precommande`-category catch-all request is needed:
  the site's "Précommande" WooCommerce category (term id 2561, currently 1 product — a
  Riftbound display, not Pokémon/One Piece) is applied *alongside* the game category on
  products that carry it (confirmed: the one live example carries
  `["jeux-de-cartes", "precommande", "riftbound"]` together), so a Pokémon/One Piece
  pre-order would show up in the game-category listing regardless, tagged with
  `precommande` in its own `categories` list. A third request to the precommande category
  would only ever return items *already* covered by the two game listings (for this
  site's two target games) plus noise from other games — dropped as redundant.
- **Max page size used:** `per_page=100` — the server-enforced maximum (verified: 200 is
  rejected with 400 `rest_invalid_param`).
- **Estimated requests per run:** **2** = 1 page (Pokémon, `X-WP-Total=42`) + 1 page (One
  Piece, `X-WP-Total=22`). No discovery request needed — both category slugs are stable,
  found once via `GET /wp-json/wc/store/v1/products/categories?per_page=100` (not needed
  at runtime; the numeric ids are 29/33 if the implementer prefers ids over slugs, both
  work as the `category` query value).
- **Redundant listings dropped:**
  - The per-game *subcategories* (`booster-display-pokemon`, `coffret`, `deck-pokemon`,
    `accessoire-pokemon` for Pokémon; `booster-display-one-piece`, `deck-one-piece`,
    `accessoire-one-piece` for One Piece) were checked individually and are **already
    included** in the parent category's result set — verified by comparing product-id sets
    (`booster-display-pokemon`'s 10 ids ⊆ `pokemon`'s 42 ids). Scraping them separately
    would add up to 7 more requests/run for zero additional coverage.
  - **A single combined request was tested and works** —
    `?category=pokemon,one-piece&per_page=100` returns all 64 products (42+22, no overlap,
    `X-WP-Total: 64`) in one call, which would drop the plan to **1 request/run**. It is
    **not** the recommendation here: two of the 42 Pokémon products (ids `2091`, `2089` —
    Ultra Pro sleeves/deck-box accessories) are tagged only with
    `accessoire-pokemon`/`accessoires-et-autres`/`protege-carte` in their own `categories`
    field, **not** the literal `pokemon` slug, even though the `category=pokemon` *query*
    correctly includes them (WooCommerce's category filter traverses the term hierarchy;
    the returned product's own category list does not). A combined query would need to
    infer each product's game from a substring match on its category slugs (`"pokemon" in
    slug` / `"one-piece" in slug`) instead of a clean per-request `game_hint` — fragile,
    and the entire saving is one request/run on a plan that's already 2. Not worth it;
    keep the two clean per-game requests.
- **Dedup note:** not applicable — no URLs are discovered dynamically; both category
  slugs are hardcoded constants and each is fetched exactly once per run.

## Product container

Not HTML — the "container" is one JSON object per array element in the response body (a
top-level JSON array of product objects).
- `fixtures/all4play_pokemon.json` — full Pokémon category response, 42 products.
- `fixtures/all4play_one_piece.json` — full One Piece category response, 22 products.
- `fixtures/all4play_precommande_sample.json` — the site's one current "Précommande"
  category example (a Riftbound display, not Pokémon/OP, but it is the only live
  example of the open-pre-order signal — see availability mapping below).
- `fixtures/all4play.html` — raw HTML of the Pokémon category page, saved to confirm the
  platform (WooCommerce: `woocommerce` markers, `add_to_cart_button` present, product
  names appear server-rendered) and that `/wp-json/` is reachable. **Not used by the
  scraper** — the JSON API above is the actual data source.

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `product["id"]` (int, cast to str) | `"13149"` | WooCommerce product id — stable & unique site-wide. |
| name          | `product["name"]`, `html.unescape()`d | `"Pokémon - Deck de combat de ligue Mewtwo"` | Names are complete (not truncated) — this is the full JSON field, not a grid-listing snippet. |
| url           | `product["permalink"]` | `"https://all4play.fr/produit/pokemon-deck-de-combat-de-ligue-mewtwo/"` | Already absolute; `self.absolute()` is a no-op safety net. |
| price         | `product["price_html"]`, tags stripped, `\xa0`→space | `"34,90 €"` | Or divide `prices["price"]` (minor-units int string, e.g. `"3490"`) by `10 ** prices["currency_minor_unit"]` and format yourself. `prices["price"] == "0"` or `is_purchasable == False` = no price yet. |
| release       | *(no reliable field — see gotchas)* | `None` | No structured release-date field. Some (stale) descriptions mention a past ship date; do **not** rely on it (see gotchas) — leave `release=None`. |
| availability  | derived (see mapping below) | `Availability.IN_STOCK` | Derived from `prices.price`, `is_purchasable`, `is_in_stock`, and whether `"precommande"` appears among `categories[].slug`. |
| image_url     | `product["images"][0]["src"]` | `"https://all4play.fr/wp-content/uploads/2026/01/pokemon-deck-combat-de-ligue-mewtwoex-de-la-team-rocket.jpg"` | `images` can be an empty list — guard with `if product["images"]`. |
| category      | `", ".join(c["name"] for c in product["categories"])`, unescaped | `"Deck, Pokémon"` | `categories[].name` can carry HTML entities (`&amp;` seen on "Booster &amp; Display") — unescape. |

## Availability mapping

The Store API gives the same signals as `fuji-store` (`prices.price`, `is_purchasable`,
`is_in_stock`), plus this store's own use of a **"Précommande" WooCommerce category**
(slug `precommande`, term id 2561) as the open-pre-order flag, applied *in addition to*
the game category:

- **`prices.price == "0"` or `is_purchasable == False`** → `Availability.COMING_SOON`.
  Confirmed samples in the Pokémon fixture: ids `1866` ("Mini Tin Fable Nébuleuse EV6.5")
  and `1846` ("Display Couronne Stellaire EV7"), both `price: "0"`, `is_purchasable:
  false`. **Caveat:** both of these are old (2024-era) sets, not upcoming releases —
  this looks like the store zeroing the price on a discontinued/delisted listing rather
  than a genuine "announced, not yet priced" pre-order. There is no way to tell the two
  cases apart from the API alone; mapping both to `COMING_SOON` is safe either way since
  it is the unorderable state (no false alert either way — see the ⚠️ note below).
- **`prices.price != "0"`, `is_in_stock == True`, and `"precommande"` is in
  `categories[].slug`** → `Availability.PREORDER` — pre-order **open**: priced,
  in stock (i.e. `add_to_cart` works), and still flagged as a pre-order. Confirmed live
  example (not Pokémon/OP, but the only current instance of this state on the site): id
  `17410` "Display Vendetta - Riftbound : League of Legends EN" —
  `prices.price: "12490"`, `is_in_stock: true`, `categories`: `["jeux-de-cartes",
  "precommande", "riftbound"]` (`fixtures/all4play_precommande_sample.json`). Its
  description literally states *"Cet article est en précommande et sera expédié à partir
  du Vendredi 31 Juillet"* — ships in the future relative to the recon date (2026-07-30).
- **`prices.price != "0"`, `is_in_stock == True`, and no `"precommande"` category** →
  `Availability.IN_STOCK`. This is the overwhelming majority case in both fixtures, e.g.
  id `13149` "Pokémon - Deck de combat de ligue Mewtwo" (`price: "3490"`, `is_in_stock:
  true`, categories `["deck", "pokemon"]`, no precommande tag).
  `stock_availability.text` for these reads `"N en stock"`.
- **`prices.price != "0"` and `is_in_stock == False`** → `Availability.OUT_OF_STOCK`.
  The majority of both catalogues right now — e.g. id `16665` "Display OP16 - The Time of
  Battle - One Piece EN" (`price: "12990"`, `is_in_stock: false`, empty description,
  freshly uploaded image June 2026 — this could plausibly be an unreleased/awaiting-stock
  item rather than a genuinely sold-out one, but with no `precommande` category and no
  description text there is no signal to promote it; treat it conservatively as
  `OUT_OF_STOCK`). `stock_availability.text` reads `"Rupture de stock"`.

**Orderability signal (state which field decides it):** `is_in_stock` decides whether the
product can be added to the cart right now; the `precommande` WooCommerce category is what
separates a currently-orderable pre-order (`PREORDER`) from a currently-orderable released
item (`IN_STOCK`) — both have `is_in_stock: true`. The transition the engine's `diff.py`
watches for is a product's `categories` losing the `precommande` slug (or the site simply
never adding it and the product going straight to `IN_STOCK` once released) while
`is_in_stock` flips `false → true`.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** Do not
> promote a `prices.price == "0"` / `is_purchasable == False` item to `PREORDER` just
> because it might later carry the `precommande` tag — it is `COMING_SOON` until
> `is_purchasable`/`is_in_stock` are true. Do not, conversely, assume the *absence* of the
> `precommande` category on an out-of-stock item means it isn't a pending pre-order — this
> store does **not** reliably tag every pre-order it announces (evidence: the OP16
> displays above have a real price, are out of stock, and carry no `precommande` tag or
> description hint at all). This is a real gap in this specific store's data — flagged
> under gotchas below — not something the scraper can resolve from the API alone.

## Implementation notes / gotchas

- **This store's catalogue is small and mostly out-of-stock legacy inventory, not a
  curated "new releases" feed.** Of 42 Pokémon + 22 One Piece products at recon time, only
  a handful are `is_in_stock: true`; most are older sets sitting at `OUT_OF_STOCK`. This is
  expected for a small local shop (unlike a big pre-order specialist) — don't be surprised
  if most runs produce no events. The scraper still does its job: it will fire
  `BACK_IN_STOCK` the moment any of these legacy items restocks, and `NEW`/`PREORDER_OPEN`
  the moment a genuinely new SKU or an open pre-order appears.
- **No reliable release-date field, and existing description text is stale.** Several old
  One Piece displays (already sold out, e.g. OP10 through OP14) still carry their original
  "Cet article est en précommande, il sera expédié à partir du **`<past date>`**" boilerplate
  in `description` — the text was never cleaned up after release/sellout. Do **not** regex
  a date out of `description` and use it to promote/demote availability the way
  `fuji-store` does (see its spec) — here the text is not kept current, so a date-compare
  would misfire on old inventory. Leave `release=None`.
- **`categories` on the product object does not always include the parent game slug.**
  Two Pokémon accessory products (`2091`, `2089`) are tagged only with
  `accessoire-pokemon`/`accessoires-et-autres`/`protege-carte` — no literal `pokemon` slug
  — even though the `category=pokemon` API query correctly returns them (the *query*
  filter traverses the category hierarchy; the *response* object's own category list does
  not always repeat every ancestor). This is why `game_hint` is set per-listing rather than
  derived from each product's own `categories` field (see "Request budget" for the same
  reason a combined single-category-query plan was rejected).
- **HTML entities in `name`/`categories[].name`.** E.g. `"Booster &amp; Display"` — run
  `html.unescape()` on every text field before use.
- **`price` is a raw minor-units integer string, not a formatted price**, same as
  `fuji-store`: `prices["price"] == "3490"` means `34.90 €`, not `€3490`. Either format it
  yourself (`int(price) / 10 ** prices["currency_minor_unit"]`) or strip tags from
  `price_html` (`"<span ...>34,90&nbsp;<span ...>&euro;</span></span>"` → strip HTML,
  replace `\xa0` with a plain space → `"34,90 €"`).
- **No TLS/WAF concerns.** Plain `requests`, no custom headers even, gets a clean 200 with
  CORS headers exposed (`access-control-expose-headers: X-WP-Total, X-WP-TotalPages, Link,
  Cart-Token`) — this is the same public Store API WooCommerce ships for its own
  storefront JS cart widget, not an undocumented/fragile endpoint. No `impersonate`, no
  `throttle_group` needed (this is not Shopify).
- **Language.** Names already carry explicit `EN`/`ENG`/`FR` suffixes for imports (e.g.
  `"Display OP13 - Carrying on his will - One Piece EN"` vs `"... - One Piece FR"`);
  untagged names default to French per the standard `is_french_product` heuristic, which
  matches this store's convention (French stock is the default, imports are marked). No
  `language_hint` needed.

## Suggested skeleton

```python
import html
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register


@register
class All4Play(BaseScraper):
    name = "all4play"
    base_url = "https://all4play.fr"

    _api = "https://all4play.fr/wp-json/wc/store/v1/products"
    # Each request is scoped to one game's WooCommerce category slug, so the
    # game is known up front - stamped onto every Product directly.
    _categories = [
        ("pokemon", Game.POKEMON),
        ("one-piece", Game.ONE_PIECE),
    ]

    def fetch(self) -> Iterable[Product]:
        for category_slug, game in self._categories:
            yield from self._scrape_category(category_slug, game)

    def _scrape_category(self, category_slug: str, game: Game) -> Iterable[Product]:
        page = 1
        while True:
            data = self.get_json(
                f"{self._api}?category={category_slug}&per_page=100&page={page}"
            )
            if not data:
                break
            for item in data:
                product = self._parse_product(item, game)
                if product is not None:
                    yield product
            if len(data) < 100:
                break
            page += 1

    def _parse_product(self, item: dict, game: Game) -> Product | None:
        product_id = str(item.get("id") or "")
        if not product_id:
            return None

        name = html.unescape(item.get("name") or "")
        url = self.absolute(item.get("permalink") or "")

        prices = item.get("prices") or {}
        price_minor = prices.get("price", "0")
        purchasable = bool(item.get("is_purchasable"))
        in_stock = bool(item.get("is_in_stock"))
        categories = item.get("categories") or []
        slugs = [c.get("slug") for c in categories]

        price = None
        if price_minor != "0" and purchasable:
            minor_unit = prices.get("currency_minor_unit", 2)
            suffix = prices.get("currency_suffix") or ""
            price = f"{int(price_minor) / 10 ** minor_unit:.2f}{suffix}".replace(
                "\xa0", " "
            )

        availability = self._availability(price_minor, purchasable, in_stock, slugs)

        images = item.get("images") or []
        image_url = images[0]["src"] if images else None
        category = ", ".join(html.unescape(c.get("name") or "") for c in categories)

        return Product(
            id=product_id,
            name=name,
            url=url,
            game=game,
            price=price,
            availability=availability,
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _availability(price_minor, purchasable, in_stock, slugs) -> Availability:
        if price_minor == "0" or not purchasable:
            return Availability.COMING_SOON
        if in_stock:
            return Availability.PREORDER if "precommande" in slugs else Availability.IN_STOCK
        return Availability.OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "all4play" to SITES in config.py
- [ ] Write sites/all4play.py per field mapping above
- [ ] Add tests/test_all4play.py asserting parse of `fixtures/all4play_pokemon.json`,
      `fixtures/all4play_one_piece.json`, and `fixtures/all4play_precommande_sample.json`
      (the open-pre-order / `PREORDER` case)
- [ ] Verify: `.venv/bin/python run.py --site all4play --dry-run`
- [ ] Confirm pre-order states are split: `price == "0"` or `not is_purchasable` ->
      COMING_SOON; priced + in stock + `precommande` category -> PREORDER; priced + in
      stock + no `precommande` category -> IN_STOCK; priced + not in stock ->
      OUT_OF_STOCK (so the COMING_SOON -> PREORDER and any -> IN_STOCK flip fires
      PREORDER_OPEN/RELEASED correctly)
- [ ] Confirm the per-run request count matches the Request budget: **2 requests/run**
      (1 Pokémon page + 1 One Piece page at per_page=100), no redundant subcategory
      fetches, no dynamically-discovered URLs to dedupe
