# Site spec: troll2jeux

- **Base URL:** https://troll2jeux.com/ (www not needed; 200 directly)
- **Platform:** **PrestaShop** (NOT Shopify, NOT WooCommerce) -> plain `requests` HTML scraping; no `scraper/shopify.py`/`woocommerce.py`, no `impersonate`, no `throttle_group`. Behind Cloudflare (robots.txt is Cloudflare-managed) but plain curl with a Firefox UA got 200s on every request (7 requests total, 2s apart).
- **Listing URL(s):**
  - Pokémon: `https://troll2jeux.com/10000057-pokemon?resultsPerPage=100`
  - One Piece: `https://troll2jeux.com/10002430-one-piece?resultsPerPage=100` (the parameter was verified on Pokémon at recon; the One Piece URL with it was confirmed by the implementation's live dry-run — 16 items, one page)
- **Rendering:** server-rendered HTML (no JSON API found; no JSON-LD on listing pages).
- **robots.txt / rate limits:** Cloudflare content-signals boilerplate, `User-agent: *` block; nothing blocking category pages. No 429 seen.
- **Games covered & how distinguished:** one category per game, so set `Product.category`/game from the listing. The Pokémon category mixes sealed product with **non-sealed merch** (plush "Peluche", puzzle, sleeves "Pochettes", binder "Portfolio"). Not singles, but still merch: yield everything and let core filters decide (do not filter in the plugin). Singles were not seen in either category (35 Pokémon + 16 One Piece items, all sealed/merch). The 3rd category `10002434-precommandes` is a cross-game preorder list (Lorcana, D&D, SWU, Hellbreak; 17 items, **zero Pokémon/One Piece**) -> not needed.

## Pagination
Default page size is 30. `?resultsPerPage=100` is honoured (verified: returns all 35 Pokémon items in one page, 200). Fallback pattern if ever needed: `?page=N` (PrestaShop; pager shows "1/2", `link[rel=next]` present). Stop when no `link[rel=next]`. With `resultsPerPage=100` Pokémon (35) and One Piece (16) each fit in one page; still guard: if `link[rel=next]` exists in the response, follow it (cap 5 pages). Do NOT use huge values (other shops 403 on `resultsPerPage=99999`); 100 is verified fine.

## Request budget
- **Listings to fetch per run:** 2 (Pokémon category, One Piece category).
- **Max page size used:** `resultsPerPage=100` (verified working; default 30). Category sizes 35 and 16.
- **Estimated requests per run:** 2 listings x 1 page = **2** (3 only if a category outgrows 100 items).
- **Redundant listings dropped:** `10002434-precommandes` (no PKM/OP items); no per-subcategory pages needed, the game category already lists everything incl. out-of-stock. No per-product detail fetches (stock is readable from the listing button).
- **Dedup note:** URLs are static, nothing discovered dynamically. Each article repeats the product link in several `<a>` tags; take the first (`h3 a`).

## Product container
Selector: `article.js-product-miniature`  (30 on Pokémon page 1 at default size; 35 Pokémon / 16 One Piece with the fixture's listings -> 51 total)

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `article["data-id-product"]` (also first number in URL `/\d+-`) | "10062917" | stable PrestaShop id |
| name | `h3 a` text (or `title` attr) | "Pokémon ME04 : Chaos Ascendant Booster" | not truncated (full title also in `title`/img `alt`) |
| url | `h3 a` attr=`href` | "https://troll2jeux.com/pokemon/10062917-pokemon-me04-chaos-ascendant-booster-196214141056.html" | already absolute; use self.absolute() anyway |
| price | `span.price` text | "6,50 €" | price present even when out of stock |
| release | none in listing | None | |
| availability | derived from `.act_box_cart a` (below) | PREORDER | |
| image_url | `img.front-image` attr=`data-src` | "https://troll2jeux.com/579228-home_default/pokemon-me04-chaos-ascendant-booster.jpg" | lazy-loaded; `src` is a placeholder (`img.holder`) |
| category | URL first path segment (`/pokemon/`, `/one-piece/`, `/jeux-de-societe/`) -> set to game name e.g. "Pokémon" / "One Piece" plus the segment | "pokemon" | the game must be in category/name for `filters.is_target`; prefix with the listing's game ("Pokémon"/"One Piece") |

Language: titles carry it. `classify.extract_language` verified: "(japonais)" -> jp, "... EN" -> en, "... VO" -> jp (One Piece ST-22 "VO"; ambiguous at the shop, fine), "... FR"/"VF" -> fr, untagged "Pokémon ME04 ... Booster" -> None (French by default, which is correct: untagged items are FR at this shop). No `language_hint` needed. Title format `Pokémon : booster X (japonais)`.

## Availability mapping
Signal = the CTA anchor inside `.act_box_cart` of each article (evidence from fixtures/live):
- `a.ajax_add_to_cart_button.preorder` (title/text **"Précommander"**) -> Availability.PREORDER (orderable now; e.g. Peluche Bulbizarre, Puzzle Pokémon, Peluche Evoli 45cm, Peluche Pikachu 30cm; Lorcana/SWU on the preorder page)
- `a.ajax_add_to_cart_button` without `preorder` (title **"Ajouter au panier"**) -> Availability.IN_STOCK
- `a.view_button` (title/text **"Afficher plus"**, no add-to-cart) -> Availability.OUT_OF_STOCK. Verified on the product page of ST-32 Roronoa Zoro FR: `#product-availability.product-unavailable` = "Produit en rupture de stock". Sold-out products **stay listed** with their price.
- No pre-order-announced-but-not-orderable state was observed in the listing (a not-yet-orderable pre-order would show as "Afficher plus" = OUT_OF_STOCK, indistinguishable from sold-out from the listing alone). So COMING_SOON is never emitted; no evidence of one.

**Orderability signal:** presence of `a.ajax_add_to_cart_button` and its `preorder` class (button text "Précommander").

> Reserve `PREORDER` for pre-orders you can order right now: here the "Précommander" button *is* an orderable pre-order, so PREORDER is correct. When the button disappears (-> OUT_OF_STOCK) and returns as IN_STOCK, core emits RELEASED/BACK_IN_STOCK.

## Implementation notes / gotchas
- Plain `requests` works; UA is the project default. `absence_means_unavailable` NOT needed (sold-out items stay listed).
- Currently no Pokémon/One Piece sealed product is in "Précommander" state (only plush/puzzle), but the class is the generic tell.
- One Piece category includes board-game-like items? No: all 16 are TCG decks/boxes (Starter Decks FR/EN, Sail Deck Set, Illustration Box Vol.7/8). A One Piece themed board game ("Traîtres à bord version One Piece") lives under `/jeux-de-societe/` and is not in the category.
- Titles contain the game ("Pokémon ...", "One Piece ...") so `filters.is_target` passes; still set `category` to include the game as a safety net (check both consumers: game detection and pack-count typing).
- Approx counts: Pokémon 35 items of which ~17 sealed TCG (boosters, bundles, displays, coffrets, decks, pokébox, packs; rest = plush/sleeves/binder/puzzle); One Piece 16 sealed decks/boxes.
- Fixture `fixtures/troll2jeux.html` is a trimmed concatenation of both listings' articles inside `<div class="listing" data-src=...>` wrappers (51 articles). Parse with `article.js-product-miniature` (read bytes; BeautifulSoup).

## Suggested skeleton
```python
@register
class Troll2Jeux(BaseScraper):
    name = "troll2jeux"
    base_url = "https://troll2jeux.com"
    LISTINGS = [("Pokémon", "/10000057-pokemon?resultsPerPage=100"),
                ("One Piece", "/10002430-one-piece?resultsPerPage=100")]
    def fetch(self):
        for game, path in LISTINGS:
            url = self.absolute(path)
            for _ in range(MAX_PAGES):          # follow link[rel=next] if present
                soup = self.soup(self.get(url).text)
                for art in soup.select("article.js-product-miniature"):
                    yield self._parse(art, game)
                nxt = soup.select_one("link[rel=next]")
                if not nxt: break
                url = nxt["href"]
    def _parse(self, art, game):
        pid = art["data-id-product"]; a = art.select_one("h3 a")
        cta = art.select_one(".act_box_cart a")
        if cta and "ajax_add_to_cart_button" in cta.get("class", []):
            av = PREORDER if "preorder" in cta["class"] else IN_STOCK
        else: av = OUT_OF_STOCK
        ...
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "troll2jeux" to SITES in config.py
- [ ] Write sites/troll2jeux.py per field mapping above (plain requests; PrestaShop; no throttle_group/impersonate)
- [ ] Add tests/test_troll2jeux.py asserting parse of fixtures/troll2jeux.html (51 articles; Bulbizarre PREORDER; ME04 Booster IN_STOCK 6,50 €; ST-32 Zoro OUT_OF_STOCK; "(japonais)" -> jp)
- [ ] Verify: `.venv/bin/python run.py --site troll2jeux --dry-run`
- [ ] Confirm availability split by CTA button (Précommander / Ajouter au panier / Afficher plus)
- [ ] Confirm 2 requests per run (resultsPerPage=100, no extra fetches)
