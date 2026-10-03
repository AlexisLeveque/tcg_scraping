# Site spec: pokemagique

- **Base URL:** `https://tanchocards.fr` -- **pokemagique.fr and www.pokemagique.fr both answer `301 -> https://tanchocards.fr/`** (LiteSpeed/Hostinger). The shop was renamed; the page `<title>` is still "PokeMagique - Boutique de cartes et d'accessoires Pokemon". Use `tanchocards.fr` as `base_url` (the scraper must not rely on the redirect; `self.absolute()` and product `permalink`s are all on tanchocards.fr). Keep `name = "pokemagique"` as requested.
- **Listing URL(s):** `https://tanchocards.fr/wp-json/wc/store/v1/products?per_page=100`
- **Platform / rendering:** **WooCommerce, JSON Store API** (no HTML parsing). Use `scraper/woocommerce.py` (`iter_products`, `parse_common_fields`, `format_price`). Not Shopify, so no `throttle_group`/`impersonate` (plain `requests` got 200 on every call).
- **robots.txt / rate limits:** Yoast default, `Disallow` only for wc-logs/uploads/add-to-cart/wp-admin. `/wp-json/` is **not** disallowed. No 429 seen over 5 requests.
- **Games covered & how distinguished:** Pokemon (26 sealed items) and One Piece (1 sealed item). No game field; see "Game attribution". Out-of-scope shelves on the same shop: Riftbound, Naruto Mythos, plush, figurine, accessories (sleeves, toploaders, portfolios, "Phoenix Shield" protections). **No single cards in the catalogue** (51 products total).

## Pagination
`?per_page=100&page=N`. The whole catalogue is **51 products** (`X-WP-Total: 51`, `X-WP-TotalPages: 1`), so page 1 is everything. Stop when a page returns fewer than `per_page` items (helper handles it; `iter_products` also guards non-JSON / non-array / max_pages). Shop is small: use `strict=False` (sold-out products stay listed, see below) and `allow_empty=False` is fine.

## Request budget
- **Listings to fetch per run:** 1 (all-products Store API endpoint).
- **Max page size used:** `per_page=100` (Store API cap is 100; catalogue is 51).
- **Estimated requests per run:** 1 listing x 1 page = **1 request**.
- **Redundant listings dropped:** per-category queries (18 categories exist: pokemon-fr, booster-fr, nuit-noire, ...) -- the unfiltered feed already contains them all and a category filter would miss uncategorised items.
- **Dedup note:** no dynamic URL discovery needed.

## Product container
JSON array element of `/wp-json/wc/store/v1/products` (51 per page in the fixture `fixtures/pokemagique.json`, a trimmed copy of the real response: keys kept `id,name,slug,permalink,type,sku,short_description,is_in_stock,is_purchasable,is_on_backorder,on_sale,stock_availability,add_to_cart,prices,categories,tags,images`).

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `str(item["id"])` | "18196" | stable WP post id |
| name | `html.unescape(item["name"])` | "Display Nuit Noire \| ME05" | **Not truncated.** Format `<Type> <Set> \| <CODE>`. Some have odd spacing/pipes: "Coffret  \| Premiers Partenaires \| Serie 3" (double space - collapse whitespace). **No language tag in the name.** |
| url | `item["permalink"]` | "https://tanchocards.fr/produit/display-nuit-noire/" | already absolute |
| price | `format_price(item["prices"])` (minor-unit string, 2 decimals) | "219,95 EUR" style per helper | `prices.price` is the live price (for the on-sale variable OP deck `price`=1695, `regular_price`=1995 -> use `price`). **No-price wording: `prices.price == "0"`** with `is_purchasable false` -> return `None`. |
| release | none | None | Only free text ("Duopack \| Aout 2026" is the product name, not a field). Leave None. |
| availability | derived (below) | | |
| image_url | `item["images"][0]["src"]` | ".../2026/07/Display-ME05.jpg" | may be empty list -> None |
| category | see "Game attribution" | "Pokemon \| Nuit Noire, Pokemon FR" | joined category names, prefixed with the game when inferred |
| language | derived from categories / short_description | "jp" | set `Product.language` explicitly (see Gotchas) |

## Availability mapping
Evidence (51 products, live 2026-10-04): every product has `is_on_backorder: false`; no "Precommande" wording in any `add_to_cart.text`, `stock_availability.text`, name or category. **No product was in a pre-order state at recon time, so no pre-order tell could be observed.** Observed states:
- `prices.price == "0"` and `is_purchasable == false` (+ `stock_availability.text == "En rupture de stock"`, button "Lire la suite") -> `Availability.COMING_SOON`. These are placeholder listings with no price (Booster Storm Emeralda M6, Display Storm Emeralda M6, Booster Flammes Fantasmagoriques ME02, Booster Mega-Evolution ME01). This is an inference from price 0 / not purchasable (a placeholder awaiting a price), not from explicit "bientot" wording; the ME01/ME02 boosters are long-released sets, so those two are probably just retired placeholders. Alternative the owner may prefer: `OUT_OF_STOCK`. Because there's no price, an eventual price + `is_in_stock true` would then flip it to IN_STOCK.
- `is_on_backorder == true` -> `Availability.PREORDER` (standard WooCommerce backorder; **never observed here**, include defensively and check it before `is_in_stock`, per `woocommerce.py` doc).
- `is_in_stock == true` (`stock_availability.class == "in-stock"`, button "Ajouter au panier") -> `Availability.IN_STOCK`.
- `is_in_stock == false` with a price > 0 (`class == "out-of-stock"`, button "Lire la suite", e.g. Display Nuit Noire 219,95) -> `Availability.OUT_OF_STOCK`.
- Variable product (`type == "variable"`, the One Piece deck): `is_in_stock true`, `add_to_cart.text == "Choix des options"`, `single_text`="Ajouter au panier" -> IN_STOCK on `is_in_stock`.

**Orderability signal (state which field decides it):** `is_in_stock` (with `is_on_backorder` checked first, and `prices.price == "0"`/`is_purchasable == false` for pending).

> Reserve `PREORDER` for orderable-now pre-orders; the shop currently has none, so the implementer must not map anything to `PREORDER` except `is_on_backorder`. Ask the owner / re-probe later if the shop starts using "Duopack | Aout 2026"-style future-dated items (that Duopack is currently plain `in-stock`, button "Ajouter au panier", so it is IN_STOCK).

**Sold-out products stay listed** (e.g. Display Nuit Noire, ETB Nuit Noire, Bundle Nuit Noire all `is_in_stock:false` and still present with a price). So `absence_means_unavailable` is **not** needed.

## Game attribution (check against `filters.is_target`)
Names often omit the game ("Display Nuit Noire | ME05", "Booster Aventures Ensemble | EV09"), so `filters.is_target` on name alone would drop ~22 of 26 Pokemon items. Category names carry the cue, so **`Product.category` must include the game word**. Rule: collect `categories[].name` and `slug`; if any slug starts with `pokemon-` or `booster-` or is one of `nuit-noire, chaos-ascendant, equilibre-parfait, jap, storm-emeralda, chasing-glory-together`, prefix `"Pokemon"` (with accent: "Pokemon" as the shop writes "Pokémon") to the joined category string; for `one-piece` the category name "One Piece" already carries it (and the title does too). Do **not** prefix for `riftbound`, `naruto-mythos`, `peluches`, `figurine`, `accessoires`, `phoenix-shield`. I verified every `booster-*`/`pokemon-*`/set-named category in the fixture holds only Pokemon products, but did not verify `jap` (1 product, Display Storm Emeralda M6 = Pokemon) beyond that. The category string is read by two consumers (game detection + pack-count typing): the type keywords are in the **name** (Display/ETB/Booster/Coffret/Bundle/Tripack/Duopack) and the category names ("Booster FR", "Booster JAP") also contain "Booster", so **drop the generic `Booster FR/JAP/CHN` and `Pokemon FR/JAP/CHN` shelf names from the category string** and keep only the game prefix + set-name categories ("Nuit Noire"), else a Display would also read "booster". Do not add a tripack-duopack-style shelf: none exists (Tripack/Duopack are separate products; count from the name).
Plush, figurine, sleeves, toploaders, portfolios and protections are not sealed TCG product and have no game cue in category -> not tracked by the core (and they are in Pokemon-ish shelves only as "Peluches"/"Accessoires"). Riftbound and Naruto items are other games and are correctly dropped by the core.

## Language of imports
Titles never carry a language tag. The cue is (a) `short_description` last segment, e.g. `<p>x1 booster | JAP 🇯🇵</p>`, `<p>x1 booster | CHN 🇨🇳</p>`, `<p class=...>36 boosters | FR 🇫🇷</p>`, and (b) categories `Pokemon FR 🇫🇷` / `JAP 🇯🇵` / `CHN 🇨🇳` and `Booster FR/JAP/CHN`. I checked `scraper.classify.extract_language`: it returns `jp` for `'x1 booster | JAP 🇯🇵'`, `cn` for `'x1 booster | CHN 🇨🇳'`, `fr` for `'x1 booster | FR 🇫🇷'`, and `None` on the bare titles (so these would default to French in the core -> wrong for 9 JP/CN items: Abyss Eye M5 x2, Storm Emeralda M6 x2, Chasing Glory Together CSV10C x2, and the other CHN/JAP shelf items). **The scraper must set `Product.language`** (the field exists, `models.py:83`): run `extract_language` on the category names + stripped `short_description` text, fall back to `None`. Categories checked: `Pokemon JAP 🇯🇵`, `Booster JAP 🇯🇵` -> jp; `Pokemon CHN 🇨🇳`, `Booster CHN 🇨🇳` -> cn. Items with only the bare `jap` category (Display Storm Emeralda) are JP per their `short_description`/name "M6"; use the short_description.

## Implementation notes / gotchas
- **Domain redirect**: base_url must be `https://tanchocards.fr`; the original `pokemagique.fr` only 301s. Mention in the module docstring.
- Entities: names contain `&#8211;`/NBSP-type chars in some fields -> `html.unescape`, collapse whitespace (`" ".join(s.split())`). `short_description` is HTML: strip tags before language detection.
- `description` is large; do not request it (use `_fields` carefully: memory says `_fields` is silently lossy -- do NOT use `_fields`, take the whole 100-item page; total payload is ~170 KB uncompressed for 51 items).
- Prices are minor units with `currency_minor_unit: 2` -> `format_price` handles it. Free `0` placeholders -> `None`.
- Variable product (One Piece deck ST-31..36): `price_range` is `None`, `prices.price` is `1695` (on sale from 1995). One product only, no per-variant call needed.
- One Piece coverage is thin (1 sealed deck); it is correct to expect tracked ~27 of 51.
- Duplicate names: Peluche Pikachu x2 (different ids) - irrelevant (plush not tracked).
- Typing/ambiguity flags: "Bundle Nuit Noire" (a 6-booster Pokemon bundle; core deals logic may type it); "Tripack Nuit Noire" and "Duopack | Aout 2026" have the right word in the name so pack count reads 3 / 2 from tokens -- no category conflict because the generic shelf names are dropped. "Coffret ... Premiers Partenaires | Serie 3" is a 3-booster coffret (short_description says "3 boosters").

## Suggested skeleton
```python
@register
class Pokemagique(BaseScraper):
    name = "pokemagique"
    base_url = "https://tanchocards.fr"
    list_url = base_url + "/wp-json/wc/store/v1/products?per_page=100"

    def fetch(self):
        for item in iter_products(self, self.list_url, strict=False, allow_empty=False):
            common = parse_common_fields(item)          # id, name, url, image...
            # price: None if prices.price == "0" else format_price(item["prices"])
            # availability: price 0/not purchasable -> COMING_SOON; is_on_backorder -> PREORDER;
            #   is_in_stock -> IN_STOCK; else OUT_OF_STOCK
            # category: game prefix + set categories (drop 'Booster FR/JAP/CHN','Pokemon FR/JAP/CHN')
            # language: extract_language(cat names + strip_tags(short_description))
            yield Product(...)
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "pokemagique" to SITES in config.py
- [ ] Write sites/pokemagique.py per field mapping above (base_url tanchocards.fr; no impersonate/throttle_group)
- [ ] Add tests/test_pokemagique.py asserting parse of fixtures/pokemagique.json (e.g. 27 sealed Pokemon/OP tracked; Display Nuit Noire OUT_OF_STOCK; Booster Nuit Noire IN_STOCK; Booster Storm Emeralda M6 COMING_SOON/no price/lang jp; Booster Chasing Glory Together lang cn)
- [ ] Verify: `.venv/bin/python run.py --site pokemagique --dry-run`
- [ ] Confirm pre-order states split (note: no pre-order observed on this shop at recon; only `is_on_backorder` -> PREORDER)
- [ ] Confirm per-run request count = 1
