# Site spec: ludotrotter (REWORK: WooCommerce ludotrotter.fr -> PrestaShop ludotrotter.com)

- **Base URL:** https://ludotrotter.com  (ludotrotter.fr now 302s every URL here; set `base_url` to the .com)
- **Listing URL(s):**
  - Pokémon: `https://ludotrotter.com/20-cartes-a-collectionner-pokemon`
  - One Piece: `https://ludotrotter.com/19-cartes-a-collectionner-one-piece-card-game`
- **Rendering:** server-rendered HTML (PrestaShop 1.7+/8 theme "ludobird"); a JSON twin of every listing exists (`?from-xhr`, see below).
- **Bypass rung:** none needed. Cloudflare-fronted but plain browser headers (Firefox UA via curl) got 200 on every request (robots.txt, 2 listings, 2 product pages, JSON route), no challenge. `impersonate` not required (the owner also saw 200 with the project's default requests headers on 2026-12-13). Not probed with curl_cffi: no evidence it is needed.
- **robots.txt / rate limits:** stock PrestaShop robots, no Crawl-delay. It disallows `*?n=`, `*?order=`, `*?q=` etc. but NOT `?page=` nor `?from-xhr`/`?resultsPerPage`. We use none of the disallowed params.
- **Games covered & how distinguished:** one category per game (ids 19 and 20); the URL decides the game, so set `game` from the listing. The listing is a leaf in practice (no subcategories seen); titles end with ` - FR - Pokémon` / ` - EN - One Piece Card Game`.
- **Catalogue size (2026-12-13):** tiny. Pokémon = 12 products (1 page), One Piece = 8 products (1 page). All sealed (Pokébox, Blister, Mini-tin, Display, Coffret, Duopack, Starter Deck, Devil Fruit Collection). No singles seen.

## Pagination
Shop page size is 12 (the fixture shows exactly 12 on page 1 of Pokémon, "Affichage 1-12 de 12 article(s)"). Pattern: `<listing>?page=N`. Verified: `?page=2` on Pokémon returns HTTP 200 with 0 `article.product-miniature` (an out-of-range page is an empty 200, not a 404), so never loop on "empty": stop on the pagination block. Stop condition: read `div.pagination__number` ("Affichage a-b de TOTAL article(s)") and stop when `b >= TOTAL`; equivalently, with the JSON route, `pagination.pages_count` / `pagination.current_page`. Cap the loop (e.g. 5 pages). I did not find the shop's real max for `resultsPerPage`: `?resultsPerPage=48` was accepted (200, same 12 rows, only 12 exist), but it was not proven to raise the page size, and large values are what 403'd gentlemen_du_jeu, so do NOT send it. Today Pokémon sits exactly at 12 = one full page, so the first new Pokémon product will create page 2: the code must follow pagination, not assume one page.

## Request budget
- **Listings to fetch per run:** 2 (Pokémon category + One Piece category). No discovery request, no product-page fetches.
- **Max page size used:** shop default 12 (no safe larger value proven; `resultsPerPage` not used).
- **Estimated requests per run:** 2 listings x 1 page = **2** (3 once Pokémon passes 12 products; 4 if One Piece also passes 12). Per-host rate limit applies.
- **Redundant listings dropped:** `/18-cartes-a-collectionner` (parent of all TCGs: would pull every other game), per-product pages (listing HTML already has price + cart button + badges), JSON twin (see below, would double the requests for no extra signal).
- **Dedup note:** listings are fixed, nothing discovered dynamically. Still dedupe by id across pages (a product inserted mid-run can repeat on a page boundary).

### JSON alternative (`?from-xhr`)
`GET <listing>?from-xhr` with `Accept: application/json` returns `application/json` (fixture `fixtures/ludotrotter_pokemon.json`): keys `products` (list), `pagination` (`total_items`, `current_page`, `pages_count`), `rendered_products` (the same HTML tiles). Each product has `id_product`, `name`, `url`, `price` ("28,00 €"), `price_amount`, `category_name` ("Pokémon"), `cover.large.url`, and `add_to_cart_url` (a URL when orderable, `null` when "Rupture de stock", verified on ids 517/520/667). It has NO flags/badge and no availability/date field in the listing. Same request count as HTML, larger payload (160 KB vs 255 KB HTML, comparable), and it hides the badge shelf where a pre-order tag would show, so the HTML route is the recommendation. Use JSON only if HTML markup breaks.

## Product container
Selector: `article.product-miniature`  (12 per page in `fixtures/ludotrotter.html` Pokémon; 8 in `fixtures/ludotrotter_one_piece.html`)

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `article["data-id-product"]` -> `f"ps{n}"` | "ps514" | **MUST be prefixed.** Old WooCommerce ids were bare post IDs and can collide with PrestaShop integers in history.db (see replatform-id collision). Also move the old `state/ludotrotter.json` aside (run `--no-notify` reseed) so old and new ids never diff against each other. Alternative: regex `/(\d+)-[^/]+\.html$` on the href gives the same number. |
| name | `a.product-miniature__title` text (strip) | "Pokébox - Méga Puissances - FR - Pokémon" | language tag is hyphen-delimited, core reads it; do not set `language` |
| url | `a.product-miniature__title` attr `href` | "https://ludotrotter.com/514-pokebox-mega-puissances-fr-pokemon.html" | already absolute; wrap in `self.absolute()` anyway |
| price | `div.product-miniature__price` text (strip) | "28,00 €" | has a non-breaking space before `€`: normalise `\xa0` to a plain space. Discount, if any, in `div.product-miniature__discount-price` (empty in fixtures); then the sale price is in `.product-miniature__price` (assumed, not observed). No price wording seen; `None` if empty. |
| release | none on the tile | None | Only in the title for some ("Duopack - Octobre 2026"); leave `None`. Product page has `availability_date` (null on the two pages fetched). |
| availability | derived (below) | IN_STOCK | |
| image_url | `img.product-miniature__image` attr `src` | "https://ludotrotter.com/1161-default_md/pokebox-mega-puissances-fr-pokemon.jpg" | |
| category | per listing: `"Pokémon"` / `"One Piece"` | "Pokémon" | The tile has no category element. Game word alone satisfies `filters.is_target`; pack-count/type typing reads the title ("Display", "Blister", "Starter Deck"). Set `game` too (`Game.POKEMON` / `Game.ONE_PIECE`). |

Validated with BeautifulSoup against the fixtures: Pokémon extracted 12 rows (e.g. 519 "Display - ME05 - Nuit Noire - FR - Pokémon" 220,00 €), One Piece 8 rows (e.g. 604 "Deck de Démarrage EX - GEAR 5TH - FR - One Piece Card Game" 37,00 €).

## Availability mapping
Observed states (2026-12-13), all by evidence in the fixtures:
- Orderable: tile contains `button[data-button-action="add-to-cart"]` ("Ajouter au panier"); 17 of 20 tiles. Product page JSON: `availability:"in_stock"`, schema.org InStock (checked on id 519).
- Sold out: the tile has an extra `li.badge` "Rupture de stock" in `ul.product-flags` and NO add-to-cart button (ids 517, 520, 667). Product page: `availability_message:"Rupture de stock"`, `availability:"unavailable"`, schema.org OutOfStock (id 517).
- Every tile also carries `li.badge` "Neuf" (generic, ignore).

Rules:
- badge text contains "précommande"/"precommande" (case/accents-insensitive) AND add-to-cart button present -> Availability.PREORDER (pre-order open)
- same badge but no add-to-cart / "Rupture de stock" -> Availability.COMING_SOON (announced, cart closed)
- add-to-cart button present, no pre-order badge -> Availability.IN_STOCK
- "Rupture de stock" badge / no add-to-cart button -> Availability.OUT_OF_STOCK

**Orderability signal:** presence of `button[data-button-action="add-to-cart"]` in the tile (JSON twin: `add_to_cart_url` non-null). Not the price.

**HONEST GAP: no pre-order existed on the shop at recon time.** I searched both listings' HTML for "précommande"/"pre-commande" and found nothing; no flag other than "Neuf" and "Rupture de stock" appears; the two product pages checked have `availability_date: null` and no pre-order wording. The pre-order tell on this shop is therefore UNKNOWN. The rules above for a "précommande" badge are an educated guess (PrestaShop shows pre-orders as a product flag or an `availability_message` like "Précommande"/"Disponible le ..."), not observed. The implementer should implement it defensively (badge text, plus a case-insensitive "précommande" check on the tile text), and the owner should re-check when a pre-order (for example the next Pokémon set) is listed. If the shop instead flips a pre-order to `availability_date` on the product page only, this scraper would see it as plain IN_STOCK and the listing-only plan would need a product-page fetch for in-stock candidates.

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A pre-order that's merely announced (sold out / no add-to-cart) is `COMING_SOON`, not `PREORDER`, even if it has a price. The engine fires `PREORDER_OPEN` only on `COMING_SOON -> PREORDER`.

## Out-of-stock handling
Sold-out products stay on the listing with the "Rupture de stock" badge (3 of 20 today). So the shop does NOT hide them: do NOT set `absence_means_unavailable`; a disappearance is just carried (normal merge).

## Implementation notes / gotchas
- Replatform: bump `base_url` to https://ludotrotter.com, rewrite `fetch()` entirely (the old file's `li.product`, `a.next`, `product_cat-*` classes are all gone). Keep `name = "ludotrotter"`. Prefix ids `ps`; set aside the old state file to avoid a NEW-event flood and the id collision (silent reseed, `--no-notify`).
- Page 2 beyond the end is an empty 200: guard with the pagination text, and raise `RuntimeError` if page 1 of a listing has zero `article.product-miniature` (block page / markup change), as the old scraper did.
- The tile prices include `\xa0`; the tile's JSON price is also `"28,00 €"` with the same NBSP.
- Same HTML twice per tile for the link (image link and title link); use only `a.product-miniature__title`.
- The old scraper's `ludotrotter.fr` WooCommerce category/pre-order classes no longer exist.

## Suggested skeleton
```python
@register
class Ludotrotter(BaseScraper):
    name = "ludotrotter"
    base_url = "https://ludotrotter.com"
    LISTINGS = [("/20-cartes-a-collectionner-pokemon", Game.POKEMON, "Pokémon"),
                ("/19-cartes-a-collectionner-one-piece-card-game", Game.ONE_PIECE, "One Piece")]
    def fetch(self):
        seen = set()
        for path, game, word in LISTINGS:
            for page in range(1, MAX_PAGES + 1):
                url = self.absolute(path) + (f"?page={page}" if page > 1 else "")
                soup = self.soup(self.get(url))
                blocks = soup.select("article.product-miniature")
                if not blocks and page == 1: raise RuntimeError(...)
                for b in blocks: parse -> Product(id=f"ps{b['data-id-product']}", ...)
                # stop: "Affichage a-b de T article(s)" in div.pagination__number, b >= T
```

## Ready-to-go checklist for the implementation agent
- [ ] "ludotrotter" is already in SITES in config.py (rework: nothing to add, check for any `.fr` reference in config/docs)
- [ ] Rewrite sites/ludotrotter.py per field mapping above (ids prefixed `ps`, base_url .com)
- [ ] Rewrite tests/test_ludotrotter.py against fixtures/ludotrotter.html (12 products, ids ps517/ps520/ps667 OUT_OF_STOCK, ps514 IN_STOCK 28,00 €) and fixtures/ludotrotter_one_piece.html (8 products, all IN_STOCK, game One Piece); add a synthetic tile test for the guessed pre-order badge
- [ ] Verify: `.venv/bin/python run.py --site ludotrotter --dry-run` (expect 20 products, tracked count matches)
- [ ] Set aside old `state/ludotrotter.json` and reseed silently (`--no-notify`) before merging
- [ ] Pre-order states split: announced/cart closed -> COMING_SOON, open -> PREORDER (tell unverified, see gap)
- [ ] Per-run requests = 2 (plus 1 per extra full page); no `resultsPerPage`, no `?n=`/`?order=`
