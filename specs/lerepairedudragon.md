# Site spec: lerepairedudragon

- **Base URL:** https://www.lerepairedudragon.fr/ (bare `lerepairedudragon.fr` 301s to `http://www.…` then to https; always use the `www` https host)
- **Platform:** PrestaShop 1.6 (HTML only; no JSON product API). Not Shopify/WooCommerce, so no `shopify.py`/`woocommerce.py` helpers. Server: Apache, no Cloudflare/WAF seen, plain `requests` works (browser UA used in recon; no `impersonate` needed, no throttle_group).
- **Listing URL(s):**
  - Pokémon (parent category, includes all child categories): `https://www.lerepairedudragon.fr/1920-pokemon` (+ `?p=2`)
  - One Piece (parent category, includes children): `https://www.lerepairedudragon.fr/2093-one-piece-card-game`
- **Rendering:** server-rendered HTML
- **robots.txt / rate limits:** standard PrestaShop robots. It Disallows `/*?n=` (page-size param), `?orderby=`, `?orderway=`, `?search_query=`, `?tag=`. `?p=N` is NOT disallowed. So do not use `n=`; the default page size is 24. No crawl-delay.
- **Games covered & how distinguished:** one listing URL per game, so set `game_hint`-style handling by URL, but the core detects game from the title anyway (every Pokémon title ends in "- Pokémon"; One Piece titles contain "One Piece" except the booster/display ones, see below). Category must carry the game for `filters.is_target` (see gotchas).

## Pagination
Pokémon: `/1920-pokemon` shows 24 items, `/1920-pokemon?p=2` shows the 25th (25 products total). Page links are in `ul.pagination` (`a[href*="?p="]`, relative hrefs like `/1920-pokemon?p=2`). Stop condition: no `ul.pagination li.pagination_next a` / no next link (`li#pagination_next_bottom.disabled` on the last page). Out-of-range `?p=9` silently returns page 1 again (do NOT loop on empty-ness; follow the "next" link and also stop when the page's first product id was already seen). One Piece: 15 products, single page, no pagination.

## Request budget
- **Listings to fetch per run:** 2 parent categories (Pokémon 1920, One Piece 2093). Parent categories include their child categories' products (verified: 1920 contains the decks/accessories/coffrets/boosters of its 4 children; 2093 contains every item of its 4 children: 11 decks + 3 boosters/displays + 1 event + 0 specials = 15). So the 7 child/other category pages are redundant.
- **Max page size used:** default 24 (the only way to raise it is `?n=`, which robots.txt disallows, so not used). Pokémon therefore needs 2 pages.
- **Estimated requests per run:** 1920 p1 + 1920 p2 + 2093 = **3** (Pokémon 2 pages + One Piece 1). Optional optimisation: fetch p2 only when the page-1 pagination shows a next link (still 2 now; this is what the stop condition does).
- **Redundant listings dropped:** child categories 222-boosters-pokemon (7), 1921-coffrets-pokemon (3), 1922-decks-pokemon, 305-accessoires-pokemon, 2571/2572/2573/2574 (One Piece children), and the "Précommande" categories (1892 board games, 1898 Yu-Gi-Oh!, 1916 Magic): no Pokémon/One Piece pre-order category exists; pre-orders for these games sit in the game categories above with "Précommande" wording in the availability text.
- **Dedup note:** no dynamic discovery; 2 fixed URLs plus the `?p=2` follow-up. Dedup products by id anyway (a product can be listed in two categories).

## Product container
Selector: `ul.product_list > li.ajax_block_product` (24 products on Pokémon p1, 1 on p2, 15 on One Piece)

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | regex `/(\d+)-[^/]*\.html$` on the product href | "173707" | `data-id-product` on the cart button gives the same id but is absent on sold-out items, so use the URL |
| name | `a.product-name` attr=`title` (NOT its text) | "Display Méga-Évolution : Nuit Noire (ME05) - Pokémon" | the visible text is truncated to ~25 chars + "..." ("Display Méga-Évolution :..."); the `title` attribute (also on `a.product_img_link` and the img `alt`) holds the full name |
| url | `a.product-name` attr=`href` | "https://www.lerepairedudragon.fr/pokemon/173707-display-mega-evolution-nuit-noire-me05-pokemon.html" | already absolute; use self.absolute() anyway |
| price | `.right-block .content_price .price.product-price` text (the current price; `.old-price` is the struck-through one) | "229.90€" | format `229.90€` (dot decimal, euro glued). Normalise to e.g. "229,90 €" or keep as-is if `deals.parse_price` reads it. Check: sold-out items still show a price (e.g. "20.90€") |
| release | none on listing | None | pre-order date is embedded in the availability text and often in the title ("Précommande 4 Décembre 2026"); optionally regex `(\d{1,2}[/ ]\w+[/ ]20\d\d)` from the availability text |
| availability | `.right-block span.availability span` (class + text) plus presence of `a.ajax_add_to_cart_button` | see below | |
| image_url | `a.product_img_link img` attr=`src` | "https://www.lerepairedudragon.fr/190788-home_default/display-….jpg" | 250x250 `home_default` |
| category | URL segment 1 of product href (the product's default category), e.g. `pokemon`, `decks-pokemon`, `accessoires-pokemon`, `one-piece-card-game`, `decks-one-piece-tcg` | "decks-pokemon" | see category notes |

Also in the block: `.product-desc` short text ("en français", "EV09 en français", "OP13 - En Français"), usable as extra language evidence.

## Availability mapping
Evidence (fixtures): `span.availability > span.available-now|out-of-stock` text, `link[itemprop=availability]` href (schema.org InStock/OutOfStock) and the add-to-cart anchor.
- `out-of-stock` span, text "Actuellement Indisponible", `OutOfStock` link, no `a.ajax_add_to_cart_button` -> OUT_OF_STOCK. Sold-out products STAY listed (7 One Piece items observed, e.g. "Deck pour débutant - Sabo (ST35…)" at 20.90€).
  - Exception: if the name/availability text contains "précommande" (seen on a Magic pre-order listed as "Actuellement Indisponible"; not seen yet for Pokémon/One Piece) -> COMING_SOON (announced, not orderable).
- `available-now` + cart button + text starting with "Précommande" (e.g. "Précommande: sortie le 9 DÉCEMBRE 2026 - l'intégralité de votre commande…", "Précommande disponible le 7 OCTOBRE 2026 …") -> PREORDER (orderable now: the cart button is present and schema says InStock). Seen on Yu-Gi-Oh!/board games in `fixtures/lerepairedudragon_preorder.html`; no Pokémon/One Piece pre-order was live on 2026-10-04, so the Pokémon/One Piece wording is inferred to be identical (same shop-wide mechanism: the vendor writes "Précommande…" in the PrestaShop "available later/now" message and in the title).
- `available-now`, text "Disponible" -> IN_STOCK.
- `available-now` with text "Disponible à partir du dd/mm/yy" (6 One Piece starter decks: ST31–ST36, dated 31/07/26, i.e. in the past; the cart button is present) -> IN_STOCK if the date is <= today, PREORDER if the date is in the future (orderable now, ships at that date). Never COMING_SOON since the cart button is present.
- "INSCRIPTION TOURNOI" (a €10 tournament entry, `one-piece-card-game` category, id in listing 2093) -> not a product; the core should not track it, but if it leaks, filter in the plugin by availability text == "INSCRIPTION TOURNOI" or name starting "Tournoi" (legitimate class exclusion; it is an event ticket, not sealed product).

**Orderability signal (state which field decides it):** presence of `a.ajax_add_to_cart_button` in the block (equivalently `link[itemprop=availability]` = InStock / span class `available-now`). `PREORDER` vs `IN_STOCK` is then decided by the "Précommande" / future "à partir du" wording.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** Here a pre-order with a cart button is orderable (PREORDER); one with the `out-of-stock` class and "précommande" in its name is announced only (COMING_SOON). That COMING_SOON -> PREORDER flip is the PREORDER_OPEN event. Don't mark a price alone as open.

## Language / imports
Titles are consistently French and carry the language in prose: "(… en FRANÇAIS)", "(ST36 - en français)", "(ST09 - en anglais)", "(version anglaise)". `scraper.classify.extract_language(name)` was run on all 48 fixture titles: returns `fr` for every "en français/FRANÇAIS" title, `en` for "en anglais" and "version anglaise", and `None` for untagged Pokémon French titles (core defaults to French, which is correct: all Pokémon items here are French; the `.product-desc` says "en français"). No JP/KR/CN imports were present on 2026-10-04. No `language_hint` needed. Optionally, if a title lacks any language word, `.product-desc` ("en français") can be appended to the string passed to the language logic, but it is not required.

## Product-type / category notes (single cards excluded)
- No single cards in the Pokémon/One Piece categories (singles live in separate `cartes-a-l-unite` categories 1485/1488 that are not under 1920/2093). Nothing to filter.
- Non-sealed items DO appear in the Pokémon listing: accessories (`accessoires-pokemon`: "Classeur à Anneaux A4 Pikachu", "Portfolio…", "Paquet 65 protèges-carte", "Deck Box Pikachu") and also accessories whose default category is plain `pokemon` ("Portfolio Pokéball (A4 9 cases)", "Portfolio A4 9 cases - Pikachu"). So the category segment does NOT reliably give type; rely on the title (the core `classify` types them as accessory). Do not drop them in the plugin; the core handles it.
- Ambiguous: `decks-pokemon` mixes Decks Combat de Ligue/Deluxe, "Coffret Académie de Combat" (starter coffrets); `pokemon` (default) covers displays, boosters, "Collection Premium" coffrets, world-championship decks (27.90€) and a 449.90€ "Pokémon Trading Card Game Classic (version anglaise)".
- The One Piece category segment for boosters/displays is `one-piece-card-game`, decks are in `decks-one-piece-tcg` (note: some starter decks like ST25/ST21 sit under `one-piece-card-game`).
- Roughly 24 sealed-ish Pokémon products (25 listed incl. ~7 accessories) and 14 One Piece products (15 incl. the tournament entry): about 39 listed, ~31 sealed product.

## Implementation notes / gotchas
- **Category must carry the game**: One Piece displays/boosters titles read "Booster Successeurs (OP13 …) - One Piece Card Game" (contains "One Piece") so game detection is fine, but the OP17 title is "Booster Les Guerriers les Plus Puissants au Monde (OP-17 en FRANÇAIS) - …" (truncated in fixture; check the full text contains "One Piece"). To be safe set `category` to something like "Pokémon" / "One Piece" + the URL category segment, e.g. `f"Pokémon {segment}"`, so `filters.is_target`/game detection never drops items whose title lacks the game name (e.g. "Pokémon Trading Card Game Classic (version anglaise)" has it, "Coffret Académie de Combat (version 3) - Pokémon le jeu de cartes" has it). Verify tracked count == fetched sealed count in the dry-run.
- Use the `title` attribute for the name (visible text is truncated with "...").
- Encoding UTF-8; non-breaking hyphens (U+2011) appear in names ("Méga‑Amphinobi‑ex") – keep as-is.
- Sold-out items stay listed, so `absence_means_unavailable` is NOT needed.
- Each listing has two `.content_price` blocks per product (one inside `.left-block` with microdata, one in `.right-block`); use the `.right-block` one.
- The listing price on promos is the new price (`span.price`), with the old one in `span.old-price`; do not read `old-price`.
- Stale "Disponible à partir du 31/07/26" dates on products that are actually sold out/dispo show the date message may be leftover; trust the cart-button presence.
- Be polite: 3 requests/run through the shared client, ~1 s apart.

## Suggested skeleton
```python
@register
class LeRepaireDuDragon(BaseScraper):
    name = "lerepairedudragon"
    base_url = "https://www.lerepairedudragon.fr"
    LISTINGS = [("/1920-pokemon", "Pokémon"), ("/2093-one-piece-card-game", "One Piece")]

    def fetch(self):
        seen = set()
        for path, game_label in self.LISTINGS:
            url = self.base_url + path
            for _ in range(5):                      # page cap
                soup = self.soup(self.get(url))
                for li in soup.select("ul.product_list > li.ajax_block_product"):
                    a = li.select_one("a.product-name")
                    m = re.search(r"/(\d+)-[^/]*\.html$", a["href"])
                    ...  # id, name=a["title"], price=.right-block .price, availability, image
                nxt = soup.select_one("ul.pagination li.pagination_next:not(.disabled) a")
                if not nxt: break
                url = self.absolute(nxt["href"])
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "lerepairedudragon" to SITES in config.py
- [ ] Write sites/lerepairedudragon.py per field mapping above (name from `title` attr)
- [ ] Add tests/test_lerepairedudragon.py asserting parse of fixtures/lerepairedudragon_pokemon_p1.html, _pokemon_p2.html, _onepiece.html (OOS + "à partir du" cases) and _preorder.html (PREORDER wording; Yu-Gi-Oh! items, fixture only used for wording). Fixtures are trimmed to `ul.product_list` + `ul.pagination`, read as bytes.
- [ ] Verify: `.venv/bin/python run.py --site lerepairedudragon --dry-run`
- [ ] Confirm pre-order states are split: out-of-stock "précommande" -> COMING_SOON, cart-button "Précommande…" -> PREORDER
- [ ] Confirm request count = 3/run (1920 p1, p2, 2093), no child categories fetched
