# Site spec: variantes

- **Base URL:** https://www.variantes.com (bare `variantes.com` 301s to `www`; use the `www` host)
- **Listing URL(s):**
  1. `https://www.variantes.com/193-jcc-tcg-jeux-cartes-a-collectionner?resultsPerPage=100&page=N` (TCG - JCC, 362 products on 2026-10-04)
  2. `https://www.variantes.com/191-precommandes` (pre-order category, 3 products today, none TCG)
- **Rendering:** server-rendered HTML (PrestaShop 1.7, Apache). No JSON API used. Plain `requests` works (no Cloudflare, no 403; ~25 requests made in recon). Not Shopify/Woo: no `throttle_group`, no `impersonate`.
- **robots.txt / rate limits:** stock PrestaShop robots.txt. Disallows `?n=`, `?order=`, `?tag=`, `?search_query=`; does NOT disallow `?page=` or `?resultsPerPage=`. No crawl-delay.
- **Games covered & how distinguished:** one mixed category "TCG - JCC" holds Pokémon, One Piece, plus Magic, Riftbound, Star Wars Unlimited, Cyberpunk, Naruto, Kayou (Mon Petit Poney, KPop Demon Hunter, Tokidoki). No per-game sub-category (breadcrumb: Accueil > JEUX DE SOCIÉTÉ > TCG - JCC, a leaf). Game is only in the title; let the core detect it. Yield everything. Regex count on the 362 titles: 233 contain "Pokémon" or "One Piece" (roughly 170 Pokémon, 60 One Piece).
- **Singles:** none. All 362 are sealed or accessories (a few "Premium TOPLOADER", "Classeur Portofolio", "Coffret de Rangement" appear; the core handles them). No scope filter needed in the plugin.

## Pagination
`?resultsPerPage=100&page=N`. Verified: `resultsPerPage=100` returns 100 products (default 42); `&page=4` returned 62 (362 = 3x100 + 62). `<link rel="next">` exists while more pages remain and is absent on the last page, but **its href drops `resultsPerPage`**, so build the URL yourself rather than following it. Stop when a page has <100 `article.product-miniature` blocks (or 0 blocks; an out-of-range page returns HTTP 200 with 0 blocks). Cap pages (e.g. 8). Do not exceed 100 per page.

## Request budget
- **Listings to fetch per run:** TCG category (4 pages at 100) + precommandes category (1 page).
- **Max page size used:** 100 (accepted; default 42; larger not tested on purpose).
- **Estimated requests per run:** 4 + 1 = **5**.
- **Redundant listings dropped:** no per-game pages exist; homepage/new-products pages would duplicate the TCG list. Default order puts "Nouveau" items first, so fetching only page 1-2 would cost 3 requests, but restocks of older sold-out items (about 70% of the catalogue) would be missed; keep all 4 pages.
- **Dedup note:** URLs are hard-coded (no discovery). Still dedup product ids across pages with a `seen` set.

## Product container
Selector: `article.product-miniature`  (100 per page in `fixtures/variantes.html`, which is the exact `?resultsPerPage=100` page 1; `fixtures/variantes_precommandes.html` is category 191 with 3 blocks)

## Field mapping
| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `article[data-id-product]` (equals the leading number of the URL slug, `/(\d+)-`) | "60538" | verified identical on a sample |
| name | `.product-title a` text (strip) | "Display One Piece OP17 : Les Guerriers les Plus Puissants au Monde (Français)" | NOT truncated; full title in the grid |
| url | `.product-title a` attr=`href` | "https://www.variantes.com/jcc-tcg-jeux-cartes-a-collectionner/60508-display-one-piece-op17-les-guerriers-les-plus-puissants-au-monde-francais-4582770058833.html" | already absolute; pass through `self.absolute()` anyway |
| price | `.price` text (strip; contains NBSP `\xa0`) | "289,90 €" | every product has a price, even sold out; replace `\xa0` with a space |
| release | none in listing | None | only the pre-order product page says "Sortie en octobre 2026"; not worth a request per product |
| availability | derived, see below | | |
| image_url | `img` attr=`src` | "https://www.variantes.com/60682-home_default/pokemon-30-ans-coffret-amphinobi-ex.jpg" | `data-full-size-image-url` is the large version |
| category | none per product | "TCG - JCC" | all items share it; carries neither game nor type, so type/game come from the title |

## Availability mapping
Flags in `ul.product-flags li.product-flag`: seen `Epuisé`, `Nouveau`, `-20%/-30%/-40%/-50%`, `Exclusivité web !`. Over all 362 TCG listings: 193 `Epuisé` alone, 10 `Nouveau`+`Epuisé`, 3 `Exclusivité web !`+`Epuisé`, 5 discount+`Epuisé`; the rest have no `Epuisé`.
- flag `Epuisé` -> Availability.OUT_OF_STOCK. **Sold-out products stay listed.** Evidence: the product page of an Epuisé item (`/jcc-tcg-jeux-cartes-a-collectionner/60536-pokemon-poster-30-ans-0196214147225.html`) serves `schema.org/OutOfStock`, a disabled `button.add-to-cart`, and "Prévenez-moi par email quand cet article sera de retour en stock".
- no `Epuisé` flag and product id present in the category 191 listing -> Availability.PREORDER (open, orderable). Evidence: the product page `https://www.variantes.com/jeux-de-societe-exploration-developpement-boutique/59585-skyrift-les-vagues-du-destin-3760243852442.html` shows an enabled "Ajouter au panier" plus "Précommande : Sortie en octobre 2026", JSON-LD `schema.org/PreOrder`, `allow_oosp:1`. That is a board game (no TCG pre-order exists today); its grid block carries no flag, identical to an in-stock block. There is no announced-but-not-orderable state on this shop, so `COMING_SOON` is never produced.
- otherwise -> Availability.IN_STOCK. Evidence: Pokébox Q3 2026 (`/60493-pokemon-pokebox-q3-2026-3-visuels-0196214141674.html`) serves `schema.org/InStock`; the OP17 FR display page has an enabled add-to-cart and an empty availability line.

**Orderability signal:** the `Epuisé` flag for sold out vs orderable; for PREORDER, membership of the product id in category 191 (`/191-precommandes`), since the TCG grid never marks pre-orders. Only the product page (`#product-availability` text "Précommande : Sortie en ...", `availability_message`) does.

> Risk for the owner: no TCG pre-order was visible during recon (category 191 held 3 non-TCG games). I could NOT verify that the shop files TCG pre-orders in category 191 (staff-managed). If it does not, a TCG pre-order reads as plain IN_STOCK and PREORDER_OPEN never fires for it. The only alternative is fetching the product page of non-`Epuisé` items flagged `Nouveau` (18 today; adds requests; not recommended). Re-check when a Pokémon/One Piece pre-order exists. Restocks (about 190 sold-out items) surface as OUT_OF_STOCK -> IN_STOCK (BACK_IN_STOCK).

## Implementation notes / gotchas
- Language of imports: titles carry it; `scraper.classify.extract_language` verified on the fixture: "(Anglais)", "(English)", "(EN)", "- EN", "(Version anglaise)" -> `en`; "(Français)", "(FR)" -> `fr`; untagged titles -> None (French by default downstream, which is right: "Display One Piece OP15" at 189,90 € is the French one beside "Display One Piece OP15 (EN)" at 169,90 €). No JP/KR/CN products seen. No `language_hint`.
- Types are in titles: "Display", "Double Pack (x8)", "Bundle", "Coffret", "ETB", "Tripack", "Pokébox", "Deck de Combat", "Booster". Typo seen: "Dipslay One Piece Double Pack". "Pokémon - Bundle 30 ans" is click&collect only per its description but has a normal add-to-cart.
- Prices have `\xa0` before `€`; a discounted item shows the current price in `.price`.
- No shared helper for PrestaShop HTML: cap pages, stop on a short page, and raise if page 1 has 0 blocks (a maintenance/rate-limit page must not read as an empty catalogue).
- The site does not hide sold-out items: do NOT set `absence_means_unavailable`.
- Homepage nav links are base64-obfuscated; the category ids were decoded from them (`193` = TCG - JCC, `191` = Précommandes).

## Suggested skeleton
```python
@register
class Variantes(BaseScraper):
    name = "variantes"
    base_url = "https://www.variantes.com"
    TCG = "/193-jcc-tcg-jeux-cartes-a-collectionner"
    PRE = "/191-precommandes"
    MAX_PAGES = 8

    def _blocks(self, url):
        return self.soup(self.get(url)).select("article.product-miniature")

    def fetch(self):
        pre_ids = {b["data-id-product"] for b in self._blocks(self.base_url + self.PRE)}
        seen = set()
        for page in range(1, self.MAX_PAGES + 1):
            blocks = self._blocks(f"{self.base_url}{self.TCG}?resultsPerPage=100&page={page}")
            if page == 1 and not blocks:
                raise RuntimeError("variantes: empty listing")
            for b in blocks:
                pid = b["data-id-product"]
                if pid in seen: continue
                seen.add(pid)
                a = b.select_one(".product-title a")
                flags = [f.get_text(strip=True) for f in b.select(".product-flag")]
                if "Epuisé" in flags: av = Availability.OUT_OF_STOCK
                elif pid in pre_ids: av = Availability.PREORDER
                else: av = Availability.IN_STOCK
                yield Product(id=pid, name=a.get_text(strip=True), url=self.absolute(a["href"]),
                              price=b.select_one(".price").get_text(" ", strip=True).replace("\xa0", " "),
                              availability=av, image_url=b.select_one("img")["src"],
                              category="TCG - JCC")
            if len(blocks) < 100: break
```

## Ready-to-go checklist for the implementation agent
- [ ] Add "variantes" to SITES in config.py
- [ ] Write sites/variantes.py per field mapping above
- [ ] Add tests/test_variantes.py asserting parse of fixtures/variantes.html (100 blocks, ids, prices, `Epuisé` -> OUT_OF_STOCK) and fixtures/variantes_precommandes.html (3 ids)
- [ ] Verify: `.venv/bin/python run.py --site variantes --dry-run`
- [ ] Pre-order states: only open pre-orders exist (PREORDER via category 191), never COMING_SOON
- [ ] Confirm 5 requests per run (4 TCG pages at 100 + category 191), no duplicate fetches; tracked count about 230 of 362
