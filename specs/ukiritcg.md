# Site spec: ukiritcg

- **Base URL:** https://www.ukiritcg.com
- **Listing URL(s):** `https://www.ukiritcg.com/wp-json/wc/store/v1/products?per_page={page_size}&page={page}&orderby=id&order=asc` (whole shop, one page)
- **Rendering:** JSON API (WooCommerce Store API, public, no auth). Rung: plain `requests` with browser headers worked (HTTP/2 200, no challenge). No impersonate needed.
- **robots.txt / rate limits:** WP default + Yoast; only wc-logs / uploads / wp-admin disallowed. No crawl-delay. API not restricted.
- **Games covered & how distinguished:** Pokémon only (no One Piece product anywhere in the 65, grep for "one piece" = 0). Mix of FR, JP (`JP`, `JPN`, set codes SV*/M1*), CN (`CN`, `VERSION CHINOISE`) sealed, plus singles/graded. Shop categories: `Pokemon français` (11), `Pokemon chinois` (12), `Nouvel arrivage` (20), `Cartes` (18), `Cartes à l'unité` (16), `Cartes gradées` (2). **Category terms do not identify the game or even sealed** (about 20 sealed displays have `categories: []`), so do NOT query by category (misses uncategorised products).

## Pagination
`X-WP-Total: 65`, `X-WP-TotalPages: 1` at per_page=100 (the cap). Use `woocommerce.iter_products` (stops on the first short page): page 2 is never requested.

## Request budget
- **Listings to fetch per run:** 1 (all products, no category filter).
- **Max page size used:** `per_page=100` (Store API cap; 65 products fit).
- **Estimated requests per run:** 1 listing x 1 page = **1**.
- **Redundant listings dropped:** per-category / per-game queries (would miss uncategorised sealed items and add requests).
- **Dedup note:** no discovered URLs.
- Use `_fields` = `woocommerce.FIELDS` (keeps `images` whole). Payload is small (65 products).

## Product container
JSON array of objects, 65 per page in `fixtures/ukiritcg.json` (full unfiltered response, includes description etc.; the scraper should request `_fields=FIELDS`).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(item["id"])` | "1226" | use Store API id unchanged (lock detection relies on it) |
| name | `html.unescape(item["name"])` | "Display – Pokémon – Tempête argentée – EB12 – Français" | names contain `&#8211;` entities |
| url | `item["permalink"]` | https://www.ukiritcg.com/... | absolute already |
| price | `prices.price` minor units -> `woocommerce.format_price` | "349,90 €" (`34990`, `currency_minor_unit` 2, EUR) | single-currency EUR. Variable products ("Select options": 1284, 1275, 1017, 1010, 886) return the **lowest** variant price (7990 = 79,90; price_html shows 79,90–86,90 = no-shrink/shrink). Acceptable; never a "no price" case seen |
| release | none | None | no structured release date. Descriptions only have prose like "sortie en avril 2025" on JP/CN SEO text (6 products), not reliable; skip |
| availability | see below | | |
| image_url | `item["images"][0]["src"]` | https://www.ukiritcg.com/wp-content/uploads/2025/09/PIXEL-60.png | |
| category | build `"Pokémon " + type` from the name (game MUST be in it) | "Pokémon Display" | Shop category terms are unreliable; derive type from title tokens (Display, Booster, Blister, Tripack, Coffret, Art Set, Classeur...) |

## Availability mapping
Observed state combos over 65 products: `(is_in_stock True, backorder False, "Add to cart")` 41; `(False, False, "Read more")` 19 (all "Out of stock"); `(True, False, "Select options")` 5 (variable, in stock). `is_on_backorder` is False everywhere.
- `is_in_stock: false` -> Availability.OUT_OF_STOCK
- `is_in_stock: true` -> Availability.IN_STOCK
- No pre-order signal exists in the structured data: no backorder flag, no "Précommande" button text, no pre-order category/tag (tags are empty). -> never emit COMING_SOON/PREORDER from the API.

**Orderability signal:** `is_in_stock` (plus `add_to_cart.text` "Add to cart"/"Select options" vs "Read more").

**Pre-order wording:** only ONE product has it: id 1401 "Mid-Autumn Moon Festival Gift Box – Pokemon Chinois Simplifié" has a description starting "Précommande 🎑 Coffret Pokémon – Fête de la Lune 2025", yet it is `is_in_stock: true`, "Add to cart", 22 in stock. It is **not boilerplate** (0 other products, no footer; homepage HTML has no "précommande"/"pre-order" either) and it is **already stale** (a 2025 event still labelled pré-commande while plainly orderable). Do not key on it (would need the heavy `description` field too); with sellable stock it is IN_STOCK. Treat this shop as a stock-only site: the PREORDER_OPEN flip cannot be detected; IN_STOCK/BACK_IN_STOCK events only.

> Reserve `PREORDER` for orderable pre-orders: nothing here qualifies, so none emitted.

## Implementation notes / gotchas
- **Sold-out items are kept** (19 of 65 returned with `is_in_stock:false`), so do NOT set `absence_means_unavailable`. Use `strict=False`, but `allow_empty=False` is sensible (catalogue never empty).
- **Scope: sealed only.** Drop singles/graded: items whose categories include `Cartes à l'unité` or `Cartes gradées`, or `filters.is_card_product(name)` (titles like "Meloetta (mBD 022)", "Absol (s12a 191)", "dracaufeu sv2a collect aura 9.5", "Carte Pokemon PSL ..."). Careful: category `Cartes` alone also holds sealed-ish "BOOSTER SCELLE PROMO MCDO 2025" (1312) and "MASTER SET AR COMPLET..." (1270, a card set) – use `Cartes à l'unité`/`gradées` + `is_card_product`, accept those two borderline. Accessories ("Classeur gempack 2", "CARD FILE") pass through; core typing handles them.
- **Game attribution:** many titles lack "Pokémon" ("BLISTER MEGA EVOLUTION", "BOOSTER 151C VOLUME 3 – CN", "DISPLAY TERASTAL FESTIVAL – JP SV8A"); the whole shop is Pokémon, so set `game_hint = Game.POKEMON` if the base supports it, and put "Pokémon" in `category` (e.g. `"Pokémon Display"`) so `filters.is_target` does not drop 40% of the catalogue. Verify tracked count ≈ number of sealed items (~45) in the dry run.
- **Language:** titles carry `JP`/`JPN`/`CN`/`VERSION CHINOISE`/`Français`/`FR`; shop category `Pokemon chinois`/`Pokemon français` is partial. Set `language` per-product when the Product field exists: CN if name has `CN`/`chinois` or category "Pokemon chinois", JP if `JP`/`JPN`, else leave default. Un-tagged SV-code displays like "DISPLAY POKÉMON STELLAR MIRACLE – SV7" are Japanese (SV code); consider JP for titles with bare SV*/M1*/SM* codes and no FR/EV marker.
- Variable products: min price only; fine.
- Password-protected handled by `iter_products`.

## Suggested skeleton
```python
@register
class UkiriTCG(BaseScraper):
    name = "ukiritcg"; base_url = "https://www.ukiritcg.com"
    game_hint = Game.POKEMON
    impersonate = None  # plain requests is fine
    LIST_URL = base_url + "/wp-json/wc/store/v1/products?_fields=" + woocommerce.FIELDS + \
        "&orderby=id&order=asc&per_page={page_size}&page={page}"
    def fetch(self):
        for item in woocommerce.iter_products(self, self.LIST_URL, allow_empty=False):
            cats = {c["name"] for c in item["categories"]}
            name = html.unescape(item["name"])
            if cats & {"Cartes à l'unité", "Cartes gradées"} or filters.is_card_product(name): continue
            f = woocommerce.parse_common_fields(item)  # id, name, url, price, image
            avail = IN_STOCK if item["is_in_stock"] else OUT_OF_STOCK
            yield Product(..., category=f"Pokémon {type_from_name(name)}", availability=avail)
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "ukiritcg" to SITES in config.py
- [ ] Write sites/ukiritcg.py per field mapping above
- [ ] Add tests/test_ukiritcg.py asserting parse of fixtures/ukiritcg.json (65 items, singles dropped, 1226 -> OUT_OF_STOCK "349,90 €", 1430 IN_STOCK "434,90 €")
- [ ] Verify: `.venv/bin/python run.py --site ukiritcg --dry-run`
- [ ] Pre-order split: not applicable (no pre-order signal; stock-only)
- [ ] Confirm 1 request per run; no absence_means_unavailable; tracked count ~ sealed count
