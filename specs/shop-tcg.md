# Site spec: shop-tcg (REWORK - WiziShop, replaces the WooCommerce spec)

- **Base URL:** https://www.shop-tcg.fr
- **Platform:** WiziShop (`media.cdnws.com/_i/426119/...` CDN, `/panier.php`, `<input name=id_prod>`). Same family as `lesdesgivres`. `/wp-json/` is gone: the old `sites/shop_tcg.py` (WooCommerce Store API) must be rewritten, not patched.
- **Listing URL(s):** `/pokemon/`, `/one-piece/`, `/precommandes/` (3 requests/run, no detail pages).
- **Rendering:** server-rendered HTML. No JSON feed. Plain `requests` with the default browser headers gets 200 on every URL (rung 1; no `impersonate`, no hashcash, no Cloudflare). Not Shopify => no `throttle_group`.
- **robots.txt / rate limits:** `User-agent: *` disallows only `/p/*`, `/s/*`, `/panier.php*`. The `Crawl-delay: 10` applies to named AI bots only (not us). ~12 requests spaced 3 s: no 403/429.
- **Games covered & how distinguished:** by the listing URL (`/pokemon/` -> Pokemon, `/one-piece/` -> One Piece). Parent categories already **include their children**: `/pokemon/` (16) is the union of `display-pokemon/` (5), `boosters-pokemon/` (1), etb, coffret; `/one-piece/` (16) includes `singles-one-piece/` and `promo-one-piece/`. So the subcategories are redundant and are NOT fetched.

## Pagination
Tiles are 16 per page in both categories (`.prod-list__numberProduct` reads "16 articles"), no `link[rel=next]`, no pager markup: everything fits on one page. WiziShop's page size is 20 (lesdesgivres: `link[rel=next]` -> `/<cat>/2`), so keep the same guarded loop (follow `link[rel=next]`, cap ~5 pages) and expect 1 page each. No page-size parameter found. At 16/20 the catalogue is close to the page boundary; the `rel=next` loop is what protects it.

## Request budget
- **Listings to fetch per run:** 3: `/pokemon/`, `/one-piece/`, `/precommandes/`.
- **Max page size used:** platform fixed (20); each listing = 1 page.
- **Estimated requests per run:** 3 listings x 1 page = **3**. (lesdesgivres needs 2 + 1 per product because its tiles carry no stock; here the tile carries stock, so no detail pages.)
- **Redundant listings dropped:** the 4 Pokemon + 3 One Piece subcategories (children are already in the parents - verified: `display-pokemon/` 5 ids all in `/pokemon/`; `boosters-pokemon/` id 41 in `/pokemon/`; `singles-one-piece/` id 386 in `/one-piece/`), `/precommande-discord.html` (static explainer page, no products).
- **Why `/precommandes/` earns its request:** it is the only listing-level pre-order signal (see below). It is a flag source only.
- **Optional extra (not recommended):** reading `Status : Précommande` for every orderable tile needs a detail page per tile (~9 "Ajouter au panier" tiles today => +9 requests). Not worth it.
- **Dedup note:** listings are fixed, nothing discovered dynamically. A product can be in several listings: key everything on id.

## Product container
Selector: `article.prod__article` (16 in `fixtures/shop-tcg.html` = /pokemon/, 16 in `fixtures/shop-tcg_one_piece.html`, 16 in `fixtures/shop-tcg_precommandes.html`). Identical markup to lesdesgivres.

## Field mapping (listing tile; validated with BeautifulSoup on the fixtures)
| Product field | Selector / rule | Sample value | Notes |
|---|---|---|---|
| id | `input[name=id_prod]` value, **prefixed `w`** | "w84" (raw "84") | numeric WiziShop product id, stable (slugs get reused, e.g. `...-fr-2`). Old WooCommerce ids were bare integers: prefix `w` so history.db never merges the two. |
| name | `.prod__name__title` text (or `a.prod__link[title]`) | "Display Pokémon Abyss Eye M5 JP" | titles already carry set code + language (FR/JP/EN) |
| url | `a.prod__link` attr `href` (relative) | "/display-pokemon-abyss-eye-jp" | `self.absolute()` |
| price | `.prod__price__cur strong` first text node + " €" (or `input#shown-price-<id>` value) | "79,90 €" | present on every tile seen, even sold out. No "no price" wording seen. |
| release | not on tile. Only in the name for pre-orders: `— Sortie 2026-10-23` (ISO) | "2026-10-23" | optional regex `Sortie (\d{4}-\d{2}-\d{2})`; only non-Pokémon/OP items carry it today |
| availability | tile button + `/precommandes/` membership (below) | IN_STOCK | |
| image_url | `img.prod__img` attr `src` (`data-pin-media` is the same URL) | "https://media.cdnws.com/_i/426119/162/1317/63/bundle-6-boosters-pokemon-mega-evolution-me02-5-heros-transcendants-fr.jpeg" | here `src` is the real URL (lesdesgivres used `data-src`); fall back to `data-src` |
| category | the listing's label: "Pokemon" / "One Piece" | "Pokemon" | **must carry the game**: the tile has no category and some titles omit the game word (e.g. "ETB Pokémon 30ème Anniversaire" ok, but "Collector One Piece Chopper's 1", "Display Panini One Piece..." vary). The type words ("Display", "ETB", "Coffret", "Bundle", "Tripack") are already in the title, so category = game word only, same as lesdesgivres (keeps pack-count typing reading the title). |

Sample extracted (/pokemon/): `115 Bundle 6 boosters Pokémon Héros Transcendants ME02.5 FR 49,90 €`, `84 Display Pokémon Abyss Eye M5 JP 79,90 €`, `26 Display Pokémon Nuit Noire ME05 FR 195,90 €`. (/one-piece/): `14 Display One Piece OP-17 JP 129,90 €`, `35 Premium Card Collection One Piece Luffy P-159 29th Anniversary JP (4 normales + 4 foil) 69,90 €`.

## Availability mapping
Sold-out products are **kept in the listings** (15 of 16 Pokémon tiles are sold out today) => do NOT set `absence_means_unavailable`.

**Stock is on the tile** (unlike lesdesgivres, whose tile always says "Ajouter au panier"): the hover button
- `button.prod__btn--disabled`, text "Stock épuisé" -> sold out. Confirmed on the product page `/display-pokemon-mega-evolution-chaos-ascendant-me04-fr` (tile id 70): `#prod-stock.stock-ko`, ld+json `OutOfStock`, og:availability "out of stock".
- `button.prod__btn--addCart`, text "Ajouter au panier" -> orderable. Confirmed on id 84's page: `#prod-stock.stock-ok` "En stock", ld+json `InStock`, og:availability "instock".
Tile counts today: Pokémon 15 sold out / 1 orderable (id 84); One Piece 8 sold out / 8 orderable.

**Pre-order tell.** The shop marks pre-orders with a product-page spec line `.prod-carac__desc li` = "Status : Précommande" (vs "Status : En Stock"; server-rendered; the shop's own JS renames the button "Précommander" when the status is Précommande and the box is not `stock-ko`). Observed:
- id 35 (OP Luffy P-159 JP): Status Précommande, ld+json `InStock`, button "Ajouter au panier" -> open pre-order.
- id 5 (Riftbound Gift of the Rift, "Sortie 2026-12-04 (allocations)"): Status Précommande, `stock-ko`/`OutOfStock` -> announced, not orderable.
- id 70 (Chaos Ascendant display): Status En Stock, sold out -> plain OUT_OF_STOCK.
- id 84 (Abyss Eye JP): Status **Précommande** although the set released 22 May 2026 -> the label is sticky and unreliable alone.
The status is NOT on the tile, but the **`/precommandes/` category lists these products** (16 today: ids 5, 47, 48, 49, 53, 9, 426, 51, 52, 43, 35, 8, 21, 17, 18, 76). Membership is the cheap proxy; id 84 is not in it (so it stays IN_STOCK).

Rules (`preorder_ids` = ids found on `/precommandes/`; button read from the tile in the game listing):
- id in `preorder_ids` and "Stock épuisé" -> **COMING_SOON** (pre-order announced/pending; e.g. 5, 51, 52, 43, 21, 426).
- id in `preorder_ids` and "Ajouter au panier" -> **PREORDER** (open; e.g. 35). Optional guard: a `Sortie YYYY-MM-DD` already past => IN_STOCK.
- not in `preorder_ids` and "Ajouter au panier" -> IN_STOCK
- not in `preorder_ids` and "Stock épuisé" -> OUT_OF_STOCK
- Caveat: no Pokémon pre-order exists right now, so the Pokémon path is unobserved; the mechanism is shop-wide.

**Orderability signal:** the tile's `button.prod__btn--addCart` vs `button.prod__btn--disabled` (equivalently product-page `#prod-stock` `stock-ok`/`stock-ko`, ld+json `offers.availability`). The COMING_SOON -> PREORDER flip = disabled -> addCart on an id that stays in /precommandes/.

> Reserve `PREORDER` for orderable pre-orders: a "Stock épuisé" pre-order is COMING_SOON even with a price.

## Yield policy
- Yield tiles from `/pokemon/` and `/one-piece/` only. `/precommandes/` contributes ids only: its tiles have no game (it is mostly Riftbound / Yu-Gi-Oh! / Palworld) and a game-less category would break detection. Every OP/Pokémon pre-order seen also sits in its own game category (ids 35, 21 in /one-piece/). A pre-order present only in `/precommandes/` would be invisible: accepted risk.
- `/one-piece/` includes single promo cards (id 386 "Carte promo One Piece Luffy Ichiban Kuji OP13-001 JP", 38 "Carte promo One Piece Monkey D. Luffy P-159 JP", 36 "Carte promo One Piece × Round1 Alt-Art aléatoire JP"). Singles are out of scope: check whether `filters.is_card_product` catches these titles; otherwise exclude that class only, never add a keyword gate. Promo sets/packs/collections (21, 15, 117) are sealed.
- Language is in titles as trailing FR / JP / EN; no `language_hint` needed.

## Implementation notes / gotchas
- Replatform: ids must be `f"w{id_prod}"`. Also set the old WooCommerce `state/shop-tcg.json` aside (curiouspop precedent) so the old integer ids are not carried and the new ids do not flood NEW: re-seed silently.
- Fixtures: `fixtures/shop-tcg.html` (/pokemon/), `fixtures/shop-tcg_one_piece.html`, `fixtures/shop-tcg_precommandes.html`, product pages `fixtures/shop-tcg_product_{instock,soldout,preorder}.html` (evidence only). `fixtures/shop-tcg_pokemon.json` and `shop-tcg_one-piece.json` are the OLD WooCommerce fixtures: delete with the old scraper/tests.
- Never key on slugs (reused). Encoding UTF-8; prices use comma decimals.
- Listings are tiny (16/16/16): an empty parse means a selector break; the empty-catalogue guard handles it.

## Suggested skeleton
```python
@register
class ShopTcg(BaseScraper):
    name = "shop-tcg"; base_url = "https://www.shop-tcg.fr"
    LISTINGS = {"/pokemon/": "Pokemon", "/one-piece/": "One Piece"}
    def fetch(self):
        preorder_ids = {tile_id for tile in self._tiles("/precommandes/")}   # 1 request
        for path, label in self.LISTINGS.items():                            # 2 requests
            for tile in self._tiles(path):                                   # follow link[rel=next], cap 5
                pid = "w" + tile.select_one("input[name=id_prod]")["value"]
                orderable = tile.select_one("button.prod__btn--addCart") is not None
                pre = pid in preorder_ids
                av = (PREORDER if orderable else COMING_SOON) if pre else (IN_STOCK if orderable else OUT_OF_STOCK)
                yield Product(id=pid, name=..., url=self.absolute(href), price=..., availability=av,
                              image_url=img["src"], category=label, release=sortie_date_or_None)
```

## Ready-to-go checklist for the implementation agent
- [ ] Rewrite sites/shop_tcg.py (WooCommerce -> WiziShop HTML), keep `name="shop-tcg"`; drop old Woo helper use, old fixtures and tests
- [ ] Ids prefixed `w`; handle state migration (silent re-seed)
- [ ] tests/test_shop_tcg.py against the three listing fixtures (read bytes)
- [ ] Verify: `.venv/bin/python run.py --site shop-tcg --dry-run` (tracked count vs 16 + 16 minus excluded singles)
- [ ] Pre-order states split: in /precommandes/ + "Stock épuisé" -> COMING_SOON; + "Ajouter au panier" -> PREORDER
- [ ] Confirm 3 requests/run, no detail-page fetches
