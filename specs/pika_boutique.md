# Site spec: pika_boutique (REWORK — Next.js "Pika Boutique 2.0", no longer Shopify)

- **Base URL:** https://pika-boutique.fr
- **Listing URL(s):** `https://pika-boutique.fr/coffrets` and `https://pika-boutique.fr/boosters` (2 pages, no pagination)
- **Rendering:** server-rendered HTML (Next.js app router, cards are in the raw HTML). No usable JSON API (see Gotchas).
- **robots.txt / rate limits:** `Allow: /`; disallows `/admin /api/ /compte /connexion /panier /commande /recherche`. No crawl-delay. We touch none of the disallowed paths. Sitemap at `/sitemap.xml` (only static category pages, no products).
- **Games covered & how distinguished:** each card carries a game logo `<img src="/tcg/<slug>.webp" alt="Pokémon|One Piece|Yu-Gi-Oh!|League of Legends">`. The shop also sells Yu-Gi-Oh! and Riftbound ("League of Legends" logo) in the same listings, so category must come from this logo, not from the page.
- **Bypass rung:** none needed. Plain `requests` with browser headers got 200 on every URL (robots, sitemap, /precommandes, /boutique, /coffrets, /boosters, a product page). No `impersonate`. Host is Vercel, no Cloudflare/challenge seen. 7 requests total during recon, spaced 2-3 s.
- **Not Shopify anymore:** `/products.json` -> 404 (Vercel). `grep -ci shopify` on the coffrets page = 0. **Remove `throttle_group = "shopify"` and `impersonate = "chrome"`** (tests/test_throttle_groups.py enforces the group only for Shopify sites; drop pika_boutique from its list if it names it).

## Pagination
None needed. `/coffrets` shows 62 cards and its header says "62 produits · dès 12,90 €"; `/boosters` shows 16 cards, header "16 produits". Every product is on one page. `?page=2` on `/boutique` is ignored (returns the same 31 cards), so there is no server-side page param; the huge `/boutique` (6 014 products, mostly singles) only renders 31 and is client-loaded — do not use it.
Guard: parse the header count (`h1` -> next `p`, regex `(\d+)\s+produits`) and log a warning if `len(cards) < header count` (would mean the shop started capping/lazy-loading these pages). Stop condition: single fetch per listing.

## Request budget
- **Listings to fetch per run:** `/coffrets` (displays, ETB, coffrets, tins, bundles — all games) + `/boosters` (Pokémon boosters). Verified disjoint: 62 + 16 = 78 unique product URLs, 0 overlap.
- **Max page size used:** n/a — the whole category is returned in one response (62 / 16 cards; ~550 KB and ~245 KB HTML).
- **Estimated requests per run:** **2** (2 listings x 1 page). No discovery request.
- **Redundant listings dropped:** `/precommandes` (8 cards, all already in `/coffrets`: 4 One Piece + 2 Yu-Gi-Oh! seen in coffrets; precommandes is a subset, so a PREORDER->IN_STOCK graduation is visible in /coffrets anyway); `/boutique?tcg=pokemon|one-piece` (6 014 products, 99% singles, only 31 rendered); `/cartes-a-l-unite`, `/cartes-gradees` (singles, out of scope); `/accessoires` (sleeves/binders, not sealed TCG product). All One Piece products on the whole shop (`/boutique` facet "One Piece 5") = the 5 in `/coffrets`, so One Piece coverage is complete. `/coffrets?format=display&tcg=pokemon&lang=jp|kr` are filtered views of `/coffrets` (currently empty: no JP/KR Pokémon in the page) — covered by the unfiltered page, no extra fetch.
- **Dedup note:** a card has two `<a href="/produit/...">` (image + title); iterate over `article` elements, not over links.
- Optional later: if the nav ever exposes a new sealed category (e.g. a dedicated `/displays`), add it; today none exists. Fetch-only-these-two also means singles are excluded by construction (no keyword/regex needed).

## Product container
Selector: `article` (62 per page on /coffrets, 16 on /boosters in the fixtures; no other `article` on these pages).

## Field mapping
Fixtures: `fixtures/pika_boutique_coffrets.html`, `fixtures/pika_boutique_boosters.html` (validated with BeautifulSoup).

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id | `"v2-" + slug`, slug = last segment of `/produit/<slug>` | `v2-display-the-time-of-battle-op-16-jap` | **Prefix is mandatory** (replatform id collision: old Shopify numeric ids live in `state/pika_boutique.json` and `history.db`). Set the old state aside (move `state/pika_boutique.json`) and reseed silently with `--no-notify`. Slugs are unique and stable (also the JSON-LD `sku`). |
| name | `a[href^="/produit/"]` attr `aria-label` (first link in the article), fallback title-link text | `Display The Time of Battle (OP-16) - JAP` | untruncated (aria-label = full title). |
| url | same `<a>` attr `href`, `self.absolute()` | `https://pika-boutique.fr/produit/display-the-time-of-battle-op-16-jap` | |
| price | the `<p>` whose text contains `€` (inside the `div` with the `<button>`), `get_text(strip=True)` | `89,80 €` (contains `\xa0` before €) | Present on every card incl. sold out (`150,00 €` on an Épuisé ETB). Normalise `\xa0`. No "no price" wording seen. |
| release | not shown on cards; product page only has prose ("expédié dès sa réception") | None | leave `None`. |
| availability | derived from the `<button>` text/`disabled` (below) | PREORDER | |
| image_url | `a[href^="/produit/"] img` attr `src`, `self.absolute()` | `https://pika-boutique.fr/uploads/products/display-the-time-of-battle-op-16-jap-display-coffrets-one-piece-pika-boutique.webp` | relative; some are `/images/produits/...webp`. |
| category | game name from `img[src^="/tcg/"]` attr `alt`, mapped: `Pokémon`->"Pokémon", `One Piece`->"One Piece", `Yu-Gi-Oh!`->"Yu-Gi-Oh!", `League of Legends`->"Riftbound" | `One Piece` | **Must carry the game** (titles are often bare set codes, e.g. `BOOSTER EV06.5`, so `filters.is_target` depends on category). Optionally append the type from the page: `"Pokémon Display"`-style, but keep the game word first. Yu-Gi-Oh!/Riftbound: still yield them with their own game word (core filter drops them) — do NOT re-implement is_target; do not label them Pokémon. |
| language | `a[href^="/produit/"] span[title]` attr `title`: `Version japonaise`->"jp", `Version française`->"fr", (`Version coréenne` presumably ->"kr", unseen) | `jp` | JP badge also shown as text "JP". Current data: 5 One Piece + 3 YGO JP; all Pokémon FR. Set `Product.language` (check how `ultrajeux`/other sites pass it). Names also end in ` - JAP`. |

## Availability mapping
Per-card signals (counts from the fixtures, coffrets+boosters):
- Button `Précommander` (aria-label `Précommander : <name>`, enabled) + badge `Pré-commande` on the image, and **no stock `<p>`** -> `Availability.PREORDER` (6 cards; 4 One Piece, 2 YGO). Product-page JSON-LD confirms: `offers.availability = https://schema.org/PreOrder` and description "Produit en précommande : expédié dès sa réception".
- Stock `<p>` `En stock` / `Plus que N en stock` + button `Ajouter au panier` -> `Availability.IN_STOCK` (52 + 12 cards).
- Stock `<p>` `Épuisé` + button `disabled` (aria-label `<name> épuisé`) -> `Availability.OUT_OF_STOCK` (8 cards, e.g. `ETB Rivalités Destinées - EV10` at 150,00 €). 
- `Availability.COMING_SOON`: **no announced-but-not-orderable state exists on this site** in the data (every pre-order seen was immediately orderable). Rule for the hypothetical: a card with the `Pré-commande` badge but a `disabled` button -> `COMING_SOON`. Not observable today; implement the rule, don't expect it to fire. Pre-orders appear on the listing only once orderable, i.e. a new pre-order surfaces as a NEW product already `PREORDER`.

**Orderability signal:** the card `<button>`: enabled with text `Précommander` -> PREORDER; enabled `Ajouter au panier` -> IN_STOCK; `disabled` / text `Épuisé` -> not orderable.

> Reserve `PREORDER` for pre-orders you can order now: require the button to be enabled (no `disabled` attribute), as in the rule above.

**Out-of-stock products are NOT hidden** (8 `Épuisé` cards are listed) -> do **not** set `absence_means_unavailable`.

## Implementation notes / gotchas
- **No JSON source**: `/api/` is robots-disallowed and not referenced in the HTML; no `__NEXT_DATA__` (app router); the RSC `self.__next_f` payload only carries UI layout (checked: no product array on the listing); JSON-LD on listings is only OnlineStore/WebSite/BreadcrumbList/CollectionPage (no ItemList). Product pages carry a rich `Product` JSON-LD (sku, gtin13, `availability`, Type/Jeu/Langue) but fetching 78 pages/run is out of the question; the card is sufficient.
- **Singles/graded excluded by construction**: they live only under `/cartes-a-l-unite`, `/cartes-gradees` and the 6 014-item `/boutique`; neither of our two listings contains them (card titles in these pages are all sealed: displays, ETB, coffrets, boosters, bundles). No title regex needed. Delete the old `_SINGLE_RE` / tag logic.
- Old module comment on bare set codes still applies: names like `BOOSTER EV06.5` lack "Pokémon", so inject the game into `category`.
- Header count (`62 produits`) lets you detect truncation; add the warning, not a hard failure.
- Boosters page is Pokémon FR only today (16); coffrets mixes games (43 Pokémon, 5 One Piece, 10 YGO, 4 Riftbound).
- Encoding UTF-8, `&#x27;` entities handled by bs4. Class names are Tailwind and unstable: use the structural selectors above (href prefix, `/tcg/` img, `button`), never class names.
- Replatform: id prefix `v2-`, move old state aside, silent reseed before enabling (see memory "Replatform id collision", "Re-enable needs a silent reseed").

## Suggested skeleton
```python
@register
class PikaBoutique(BaseScraper):
    name = "pika_boutique"
    base_url = "https://pika-boutique.fr"
    LISTINGS = ("/coffrets", "/boosters")
    # no impersonate, no throttle_group

    def fetch(self):
        seen = set()
        for path in self.LISTINGS:
            soup = self.soup(self.get(self.absolute(path)))
            for art in soup.select("article"):
                link = art.select_one('a[href^="/produit/"]')
                if not link: continue
                slug = link["href"].rstrip("/").rsplit("/", 1)[-1]
                pid = f"v2-{slug}"
                if pid in seen: continue
                seen.add(pid)
                btn = art.select_one("button"); label = btn.get_text(strip=True) if btn else ""
                disabled = btn is not None and btn.has_attr("disabled")
                if disabled or label == "Épuisé": avail = OUT_OF_STOCK  (COMING_SOON if Pré-commande badge)
                elif label == "Précommander": avail = PREORDER
                else: avail = IN_STOCK
                game = {"Pokémon":..., "One Piece":..., "Yu-Gi-Oh!":..., "League of Legends":"Riftbound"}[logo alt]
                price = next(p.get_text(strip=True).replace("\xa0"," ") for p in art.select("p") if "€" in p.get_text())
                yield Product(id=pid, name=link["aria-label"], url=self.absolute(link["href"]),
                              price=price, availability=avail, category=game,
                              image_url=self.absolute(img["src"]), language=lang_from_title_attr)
```

## Ready-to-go checklist for the implementation agent
- [ ] `pika_boutique` is already in SITES; rewrite sites/pika_boutique.py per this spec; remove `throttle_group="shopify"` and `impersonate` (check tests/test_throttle_groups.py)
- [ ] Prefixed ids `v2-<slug>`; set old `state/pika_boutique.json` aside; silent reseed (`--no-notify`) before merge
- [ ] Rewrite tests/test_pika_boutique.py against fixtures/pika_boutique_coffrets.html + _boosters.html (expect 62 + 16 cards; 6 PREORDER, 8 OUT_OF_STOCK, 64 IN_STOCK; 5 One Piece JP)
- [ ] Verify: `.venv/bin/python run.py --site pika_boutique --dry-run` (tracked count = Pokémon + One Piece cards only)
- [ ] Pre-order states: enabled `Précommander` -> PREORDER; disabled -> not PREORDER
- [ ] Request count = 2 per run; no `absence_means_unavailable`
- [ ] Delete the old fixtures/pika_boutique* Shopify JSON fixtures if the test no longer uses them
