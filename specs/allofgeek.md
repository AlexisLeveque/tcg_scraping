# Site spec: allofgeek

- **Base URL:** https://www.allofgeek.store  (WordPress/WooCommerce, "All of Geek by jonax", Belgium, locale fr-BE, EUR)
- **Listing URL(s):** `https://www.allofgeek.store/wp-json/wc/store/v1/products?per_page=100&page=1&_fields=<woocommerce.FIELDS>,short_description` (whole catalogue, no category filter)
- **Rendering:** JSON API (WooCommerce Store API), no HTML parsing
- **robots.txt / rate limits:** `/robots.txt` returned the homepage HTML (no robots file, so no crawl-delay or disallow). No rate-limit headers seen. **Rung used: plain browser-header `requests`** (Firefox UA) -> HTTP/2 200 `application/json`; no Cloudflare/challenge, no `curl_cffi` needed. 3 requests made in recon (robots/home, fixture, one `_fields` size check), spaced >1 s.
- **Games covered & how distinguished:** 84 products across many games (Magic, Yu-Gi-Oh, Lorcana, Altered, Star Wars, video/board games). Category slugs `pokemon` and `onepiece` (note: not `one-piece`) name a game. **The pre-orders are NOT in them**: they sit in category `precommandes` (id 47), which carries no game (see gotchas).

## Pagination
`X-WP-Total: 84`, `X-WP-TotalPages: 1` at `per_page=100` (the Store API cap). Single page. Use `scraper.woocommerce.iter_products` (stops at the first short page, so one request).

## Request budget
- **Listings to fetch per run:** 1, the whole catalogue (no `category=` filter).
- **Max page size used:** `per_page=100` (Store API cap); catalogue is 84, so one page. If it grows past 100 the shared loop paginates by itself (add `orderby=id&order=asc` then).
- **Estimated requests per run:** 1 listing x 1 page = **1**.
- **Redundant listings dropped:** per-category queries (`category=pokemon`, `onepiece`) would cost 2+ requests and would **miss** the pre-orders (category `precommandes`) and uncategorised items (the `category` filter never returns uncategorised products). The catalogue is smaller than one page, so the unfiltered query is both leanest and complete.
- **Dedup note:** no dynamic URL discovery.
- **Payload:** untrimmed response is 497 KB (the fixture); `FIELDS + short_description` is 305 KB (measured), `images` being requested whole on purpose. The release date lives in `short_description` (not `description`); drop that field from `_fields` if the date is not wanted.

## Product container
JSON array, one object per product (84 in `fixtures/allofgeek.json`, the untrimmed response).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(item["id"])` | "9767" | `parse_common_fields` |
| name | `html.unescape(item["name"])` | "Précommande – Display de Pack de Booster Méga-Évolution – ME06 Règne Delta (Display x36) – FR" | escaped in the API (`&#8211;`) |
| url | `item["permalink"]` | "https://www.allofgeek.store/produit/precommande-display-de-pack-de-booster-mega-evolution-me06-regne-delta-display-x36-fr" | |
| price | `woocommerce.format_price(item["prices"])` | "219,90 €" (raw `21990`, minor unit 2, EUR) | pre-orders already carry a real price; it does not mean they are open |
| release | regex on tag-stripped `short_description`: `Date de sortie\s*:\s*(\d{2}/\d{2}/\d{4})` | "06/11/2026" | dd/mm/yyyy, label exactly `Date de sortie:`; on 28 of 84 products; 0 in `description`; may be `None` |
| availability | derived | COMING_SOON | rules below |
| image_url | `images[0].src` | "https://i0.wp.com/www.allofgeek.store/wp-content/uploads/2026/10/ALLOFGEEK-2.png?fit=1366%2C768&ssl=1" | `parse_common_fields` |
| category | `fields.category` + injected game | "precommandes" -> must become "Pokémon, precommandes" | see gotchas |
| language | titles end `– FR`; "Pokémon – Booster 30ans Chinois – ( 1X )" is Chinese | | set `language="cn"` when name contains `Chinois` |

## Availability mapping
Observed signals: `is_in_stock` (True/False), `add_to_cart.text` (`Ajouter au panier` in stock / `Lire la suite` out), `stock_availability.text` (`En stock`, `Plus que N en stock`, `Rupture de stock`). `is_purchasable` is True everywhere and `is_on_backorder` is False on all 84 products: no backorder or pre-order plugin signal.

A product is a **pre-order** iff its unescaped name starts with `Précommande` (case-insensitive) **or** it has category slug `precommandes`. Check that first, then stock.
- pre-order and `is_in_stock` False (`Rupture de stock`, button `Lire la suite`) -> Availability.COMING_SOON. All 3 live pre-orders (ids 9774, 9771, 9767) are in this state.
- pre-order and `is_in_stock` True -> Availability.PREORDER (orderable now). **Not observed live**, inferred from the stock boolean.
- not a pre-order, `is_in_stock` True -> Availability.IN_STOCK
- not a pre-order, `is_in_stock` False -> Availability.OUT_OF_STOCK

**Orderability signal:** `is_in_stock` (equivalently `add_to_cart.text == "Ajouter au panier"`).

**The pre-order marker goes stale, and that is how a release shows up.** Evidence: id 9225 ("Pokémon JCC : Display ... ME04 Chaos Ascendant", release 22/05/2026) keeps the slug `precommande-pokemon-jcc-display-...` and the text "Chaque précommande est fermée et définitive", but its **name has lost the prefix and its category moved from `precommandes` to `Pokémon`**; it is `En stock`. So on release the shop renames and re-categorises, and the product reads IN_STOCK. **Do not use the slug as a pre-order signal** (ME04 would read PREORDER for ever). Id 8648 "Pokémon – Display EV9 – Carte Promo" has a pre-order banner image but no prefix: IN_STOCK.

Caveat: the three ME06 items show release 06/11/2026, 10 days before today (2026-11-16), yet are still `Précommande` + out of stock: either sold-out pre-orders or released and awaiting stock. COMING_SOON is the safe reading (silenced by `NOTIFY_ONLY_ORDERABLE`). The pending -> open flip itself was never seen on this shop.

> Reserve `PREORDER` for pre-orders orderable now (prefix/category AND `is_in_stock` True). A price alone does not make one open: all three ME06 items have prices and cannot be ordered.

## Implementation notes / gotchas
- **The pre-orders are invisible to the core filter.** I ran the fixture through `filters.is_target` / `detect_game` with the project config: none of the three ME06 pre-orders is tracked (category `precommandes`, names say only "Méga-Évolution"/"ME06"). The plugin must attribute the game and put it in `Product.category` (read by the game gate and by pack-count typing): for a product without a `pokemon`/`onepiece` slug, if the name matches `Méga-?Évolution|\bME\s?\d{2}\b|pok[ée]mon|\bEV\d` append "Pokémon"; if `one piece|\bOP-?\d{2}\b` append "One Piece"; otherwise skip. Keep the original category names too (`"Pokémon, precommandes"`); the type words come from the title.
- **Game from slug otherwise:** `pokemon` -> Pokémon, `onepiece` -> One Piece.
- **Scope out (not sealed Pokémon/One Piece product).** All slugs confirmed in the fixture: `altered, magic, live, pokemon, onepiece, pca, precommandes, lorcana, jeux, yugioh, star-w, accessoires, pop-peluche`.
  - `jeux`: Switch games "Légendes Pokémon Z-A" (8049, 8046, console bundle 8043) and Yahtzee One Piece (8614) pass the keyword gate; skip slug `jeux`.
  - `accessoires`, `pop-peluche`, `live` (Live Boxbreak spots 7200/7196/7191/7187, not products), `pca` (graded single, 7101).
  - **id 1705 "ASSURANCE MONDIAL RELAY" (2,00 €)**: shipping insurance that carries **every** category (Pokémon, Onepiece, precommandes...) and would read as a tracked Pokémon product. Skip by name `ASSURANCE` / id.
  - Other games (magic, yugioh, lorcana, altered, star-w) get dropped by the core gate; optionally skip by slug.
- **Lots:** id 9771 "Précommande – Pack Bundle – Règne Delta ME06 ETB + DISPLAY + DUO PACK – FR" (307,50 €) and 9774 "Lot de 6 boosters ... + Deck Dracaufeu" (45,90 €) are `+` bundles; sealed Pokémon, so yield them and let the classifier's `is_lot` handle them.
- **Sold-out items are NOT hidden** (28 of 84 `Rupture de stock`, e.g. One Piece OP-13 display 8278). Do **not** set `absence_means_unavailable`; lenient (`strict=False`) is fine. Use `allow_empty=False` on the single listing.
- EUR, minor units (`21990` -> "219,90 €"), `format_price` does it. No anti-bot, no `impersonate`, no `throttle_group` (own WordPress host).
- Expected tracked yield after exclusions/injection: ~12: 3 ME06 pre-orders (COMING_SOON), ME03 9009 and ME04 9225 displays (IN_STOCK), Booster 30ans Chinois 9826 (cn, 9,00 €), Mewtwo-ex deck 8740, EV9 display 8648 (400,00 €), One Piece OP-10 blister 8843, OP-13 blister 8281, OP-13 display 8278 and starter deck 7444 (OOS).

## Suggested skeleton
```python
LIST_URL = ("https://www.allofgeek.store/wp-json/wc/store/v1/products"
            "?per_page={page_size}&page={page}&_fields=" + FIELDS + ",short_description")
SKIP_SLUGS = {"jeux", "accessoires", "pop-peluche", "live", "pca"}

@register
class Allofgeek(BaseScraper):
    name = "allofgeek"; base_url = "https://www.allofgeek.store"
    def fetch(self):
        for item in iter_products(self, LIST_URL, what="all products", allow_empty=False):
            p = self._parse_item(item)
            if p: yield p
    def _parse_item(self, item):
        f = parse_common_fields(item, self)
        if f is None or f.slugs & SKIP_SLUGS or "assurance" in f.name.lower(): return None
        # game: slug pokemon/onepiece, else infer from title (precommandes); else None
        # category = f.category (+ ", Pokémon" / ", One Piece" when inferred from title)
        pre = f.name.lower().lstrip().startswith("précommande") or "precommandes" in f.slugs
        in_stock = bool(item.get("is_in_stock"))
        avail = (PREORDER if in_stock else COMING_SOON) if pre else (IN_STOCK if in_stock else OUT_OF_STOCK)
        release = regex on tag-stripped item["short_description"]
        language = "cn" if "chinois" in f.name.lower() else None
        return Product(...)
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "allofgeek" to SITES in config.py
- [ ] Write sites/allofgeek.py per field mapping above
- [ ] Add tests/test_allofgeek.py asserting parse of fixtures/allofgeek.json (3 ME06 pre-orders tracked as COMING_SOON with Pokémon in category and release "06/11/2026"; id 1705 and the `jeux` Pokémon/One Piece games skipped; ME04 9225 IN_STOCK)
- [ ] Verify: `.venv/bin/python run.py --site allofgeek --dry-run` (compare the tracked count, expect ~12)
- [ ] Confirm pre-order states are split: announced/not-orderable -> COMING_SOON, open/orderable -> PREORDER
- [ ] Confirm 1 request per run (per_page=100, whole catalogue, no category queries)
