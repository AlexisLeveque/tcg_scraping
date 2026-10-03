# Site spec: lerepairedelexie

- **Base URL:** `https://www.lerepairedelexie.fr` (WordPress + WooCommerce, Kadence theme; NOT the same shop as `lerepaireducollectionneur`)
- **Listing URL(s):** the URL the owner gave, `https://www.lerepairedelexie.fr/categorie`, is a **404 "Page Not Found"** (that is what `fixtures/lerepairedelexie.html` contains, kept only as evidence). The real category pages are `/categorie/pokemon/...` and `/categorie/autres-licenses/one-piece/...`. They are not scraped; use the public **WooCommerce Store API** instead:
  - Pokémon: `https://www.lerepairedelexie.fr/wp-json/wc/store/v1/products?category=28&per_page=100&orderby=id&order=asc&page=N`  (category 28 = "L'univers des cartes", child of Pokémon id 24)
  - One Piece: `https://www.lerepairedelexie.fr/wp-json/wc/store/v1/products?category=88&per_page=100&orderby=id&order=asc&page=N`  (category 88 = "One Piece", child of "Autres licences" id 26)
- **Rendering:** JSON API (WooCommerce Store API). Plain `curl` with a Firefox UA returned 200 on every request; no Cloudflare/WAF (server header `hcdn`, `x-hcdn-cache-status: BYPASS`). No `curl_cffi` / `throttle_group` needed.
- **robots.txt / rate limits:** standard WooCommerce: disallows `/wp-admin/` (except admin-ajax), wc-logs/uploads dirs and `?add-to-cart=` URLs. No crawl-delay; `/wp-json/` not disallowed.
- **Games covered & how distinguished:** a small shop (354 products in total, `X-WP-Total: 354`), mostly Pokémon merch (clothes, plush, mugs...) plus Lorcana, Riftbound, Magic, Kayou, Dragon Ball. Games are separated **only by category tree**, not reliably by name:
  - Pokémon sealed lives under `univers-des-cartes` (id 28). Names often do NOT say "Pokémon" ("ETB ME05 – Nuit Noire [FR]", "Display EV09 – Aventures ensemble [FR]", "Coffret premium Méga-Amphinobi-Ex"), and the Store API `categories` array usually does **not** include the `pokemon` term (only 1 of 44 does, the "Booster surprise"). The plugin must supply the game itself (see gotchas).
  - One Piece: category 88 (displays are under child `displays-one-piece` 97 and also carry `one-piece`); names say "One Piece".

## Pagination
`page=N` from 1, `per_page=100` (Store API hard cap). Use `scraper.woocommerce.iter_products(self, TEMPLATE, params=..., ...)`; it stops on the first short page. Both listings fit in one page (44 and 4 items), so each costs exactly 1 request. `orderby=id&order=asc` for stable paging.
Template: `https://www.lerepairedelexie.fr/wp-json/wc/store/v1/products?category={cat}&orderby=id&order=asc&per_page={page_size}&page={page}&_fields=` + `woocommerce.FIELDS` (`id,name,permalink,prices,is_in_stock,is_on_backorder,categories,images`). Do not use nested `images.src` in `_fields`.

## Request budget
- **Listings to fetch per run:** 2 (category 28 = Pokémon cards/sealed/storage; category 88 = One Piece).
- **Max page size used:** `per_page=100` (real cap).
- **Estimated requests per run:** **2** = 1 page (44 items) + 1 page (4 items). If category 28 ever passes 100 items it becomes 3; the loop handles it.
- **Redundant listings dropped:** the whole-catalogue endpoint (354 products, 4 pages). Verified every Pokémon/One Piece sealed item is in the two category queries: a name scan of all 354 products for booster/display/etb/coffret/bundle/deck/tin/duo/blister found Pokémon hits outside category 28 only for deck boxes, a POP figure, a lunch box and a T-shirt, none sealed TCG. Category 24 ("Pokémon", 323 items, 4 pages) rejected: mostly merch, no sealed product that 28 misses. Category 26 ("Autres licences", 24 items) rejected: Lorcana/Kayou/etc.; its One Piece part is category 88. Leaf categories (displays, etb, coffrets, boosters, decks-de-combat) are subsets of 28.
- **Dedup note:** static category ids, nothing discovered dynamically. Dedup by id across the two listings anyway (cheap `seen` set).
- **Residual risk:** a future Pokémon sealed product filed outside category 28 would be missed. If coverage doubt arises, switch the Pokémon listing to `category=24` (4 requests).

## Product container
JSON array, one element = one product. Fixtures: `fixtures/lerepairedelexie_cat28.json` (44), `fixtures/lerepairedelexie_cat88.json` (4). The whole-catalogue pages (100/100/100/54 = 354 unique ids) and category 26 were inspected during recon but not committed (unused by tests). They were saved without `_fields` (full payload); the real scraper trims.

## Field mapping
Use `woocommerce.parse_common_fields(item, self)` for id/name/url/price/category/image.
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(item["id"])` | `"7644"` | WooCommerce post id |
| name | `html.unescape(item["name"])` | `"ETB ME05 – Nuit Noire [FR]"` | entities like `&#8211;`, `&#038;` |
| url | `item["permalink"]` | `https://www.lerepairedelexie.fr/produit/etb-me05-nuit-noire-fr/` | absolute |
| price | `woocommerce.format_price(item["prices"])` | `"70,00 €"` (minor `"7000"`) | present even when sold out |
| release | none | `None` | no date field; descriptions are empty for sealed |
| availability | derived (below) | `OUT_OF_STOCK` | |
| image_url | `images[0].src` | `.../wp-content/uploads/...webp` | |
| category | joined category names, **prefixed with the game** | `"Pokémon, ETB, L'univers des cartes"` | see gotchas |

## Availability mapping
- `is_in_stock: true` and `is_on_backorder: true` -> `Availability.PREORDER` (defensive only: **0 of 354** products have `is_on_backorder: true`)
- `is_in_stock: true` -> `Availability.IN_STOCK`
- `is_in_stock: false` -> `Availability.OUT_OF_STOCK`
- `COMING_SOON`: **no signal exists** on this shop.

**Orderability signal (state which field decides it):** `is_in_stock` (equivalently `stock_availability.class` = `in-stock` / `out-of-stock`, `add_to_cart.text` = "Ajouter au panier" / "Lire la suite").

Evidence (full catalogue of 354): `(is_in_stock, add_to_cart.text)` tuples: in-stock "Ajouter au panier" 265, in-stock "Choix des options" 48 (variable merch), out-of-stock "Lire la suite" 39, out-of-stock variable 1, gift card 1. `is_purchasable` is true everywhere (not a signal). `ETB ME05 – Nuit Noire [FR]` (id 7644): `is_in_stock:false`, `stock_availability.text:"En rupture de stock"`, `low_stock_remaining:0`; its product page JSON-LD says `schema.org/OutOfStock`. No pre-order plugin is installed (plugins on a product page: woocommerce, kadence-blocks/pro, fluid-checkout, complianz, burst-statistics, points-and-rewards; nothing pre-order related), and no "précommande"/"pre-order" text appears in any name, short_description, description or tag (regex over all 354). The shop does not appear to use pre-orders. ME05 ETB/Bundle (out of stock) may be an announced or sold-out set, but the API cannot tell, so they are OUT_OF_STOCK; a restock fires BACK_IN_STOCK.

> Reserve `PREORDER` for orderable pre-orders: the only rule that could yield it is the native WooCommerce backorder flag, which no product currently uses.

## Implementation notes / gotchas
- **Game attribution (the easy failure):** most Pokémon sealed names and category names don't contain "Pokémon" (category names are "ETB", "Displays", "Coffrets", "L'univers des cartes"), so `filters.is_target` would drop them. Per listing, prefix `category` with the game: listing 28 -> `"Pokémon, " + c.category`; listing 88 -> `"One Piece, " + c.category`. Keep the original names after the prefix so pack-count typing still sees "Displays"/"ETB". Verify the **tracked** count in the dry-run, not the fetched count.
- **Singles:** category 28 contains graded single cards (slug `cartes-a-l-unite`, 3 items: ids 7167 "Pikachu V 170/185 FA ... ACG 9", 7175 "Pikachu ex JP 018/066 PCA 9,5", 7178). Exclude by that slug (One Piece equivalent `cartes_a_lunite`, 0 items now).
- **Accessories** (sleeves, binders, portfolios, toploaders, Ultra Pro, Vault X, Dragon Shields) are ~30 of the 44 items in category 28 (slugs `rangements-et-protections`, `portfolio_binders`, `sleeves_toploaders`, `accessoires_tcg`, `deckbox`, `playmat`). Scope is sealed only, so exclude those slugs in the plugin. Keep `decks-de-combat`, `coffrets`, `etb`, `displays`, `boosters` ("Booster surprise Pokémon", id 6895, 3 €, carries `boosters,autre,lot-de-cartes`).
- Sealed items observed (Pokémon 8 + One Piece 4 = about 12): Display EV09 (250 €, OOS), ETB ME05 (70 €, OOS), Bundle ME05 (45 €, OOS), Coffret premium Méga-Amphinobi-Ex (50 €, in stock), Deck combat de ligue Méga-Lucario-Ex (34,99 €), Deck de combat de ligue Mewtwo-Ex Team Rocket (34,99 €), Deck de combat Deluxe Koraidon-Ex (26,99 €), Booster surprise (3 €); One Piece: Display OP16 FR (168 €, OOS), Display OP03 ENG (350 €, OOS), Display OP06 ENG (275 €, OOS), Lot de 3 decks One Piece (39,99 €, in stock).
- Out-of-stock items stay listed, so do **not** set `absence_means_unavailable`. The catalogue is never empty: pass `allow_empty=False`.
- Language: names carry `[FR]` / `[ENG]`; no `language_hint`.
- Other games (Lorcana, Riftbound, Kayou, Magic, Dragon Ball) are outside both listings and are not fetched.
- Tiny shop: expect near-zero events; the value is catching a restock or a new drop.

## Suggested skeleton
```python
@register
class LeRepaireDeLexie(BaseScraper):
    name = "lerepairedelexie"
    base_url = "https://www.lerepairedelexie.fr"
    TEMPLATE = base_url + "/wp-json/wc/store/v1/products?category={cat}&orderby=id&order=asc&per_page={page_size}&page={page}&_fields=" + woocommerce.FIELDS
    LISTINGS = ((28, "Pokémon"), (88, "One Piece"))
    EXCLUDED_SLUGS = {"cartes-a-l-unite", "cartes_a_lunite", "rangements-et-protections",
                      "portfolio_binders", "sleeves_toploaders", "accessoires_tcg", "deckbox", "playmat"}

    def fetch(self):
        seen = set()
        for cat, game in self.LISTINGS:
            for item in woocommerce.iter_products(self, self.TEMPLATE, params={"cat": cat},
                                                   allow_empty=False, what=f"category={cat}"):
                c = woocommerce.parse_common_fields(item, self)
                if not c or c.id in seen or c.slugs & self.EXCLUDED_SLUGS:
                    continue
                seen.add(c.id)
                yield Product(id=c.id, name=c.name, url=c.url, price=c.price,
                              availability=self._availability(item),
                              image_url=c.image_url, category=f"{game}, {c.category}")
    # _availability: in_stock and on_backorder -> PREORDER; in_stock -> IN_STOCK; else OUT_OF_STOCK
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "lerepairedelexie" to SITES in config.py
- [ ] Write sites/lerepairedelexie.py per field mapping above
- [ ] Add tests/test_lerepairedelexie.py asserting parse of fixtures/lerepairedelexie_cat28.json and _cat88.json (game-prefixed category, singles and accessories excluded, ETB 7644 OUT_OF_STOCK, coffret 7635 IN_STOCK)
- [ ] Verify: `.venv/bin/python run.py --site lerepairedelexie --dry-run` (tracked count about 12, not 48)
- [ ] Confirm backorder -> PREORDER mapping is defensive only; COMING_SOON has no signal on this shop
- [ ] Confirm 2 requests per run, no HTML fetch
