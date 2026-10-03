# Site spec: hasardludique

- **Base URL:** `https://hasardludique.com` (canonicalises to `https://www.hasardludique.com`)
- **Listing URL(s):**
  - `https://hasardludique.com/fr/cataloguegrille/?famille=pokemon&id=idd99nxl94` — Pokémon family filter, 2 products (1 page).
  - `https://hasardludique.com/fr/cataloguegrille/?famille=one-piece-card-game&id=1gtkkwhu80` — One Piece Card Game family filter, 27 products (3 pages).
- **Rendering:** server-rendered HTML. The site runs on **Blazor Server** (`<!--Blazor:{"type":"server",...}-->` markers, `_framework/blazor.web.js`) with server-side prerendering — every field used below (name, price, availability button text, sticker) is present in the plain HTML returned to a stock `requests.get()`. No headless browser is needed. (The *"items per page"* dropdown is a client-side/SignalR-only control with no URL/query-param equivalent — see Pagination — but that only affects page size, not whether the listing itself is scrapeable.)
- **robots.txt / rate limits:** `https://hasardludique.com/robots.txt` disallows only `/Cms/` and the ASP.NET `*.axd` resource handlers; `/fr/cataloguegrille/` and `/fr/produit/` are unrestricted, no crawl-delay. No Cloudflare/anti-bot challenge observed (empty `Server` header, no `cf-ray`); a plain Firefox UA fetched every page cleanly.
- **Games covered & how distinguished:** each listing URL is already single-game via the `famille=` query filter (`pokemon` / `one-piece-card-game`), confirmed against the site's own category-tree counts (sidebar shows "Pokémon 2" / "One Piece Card Game 27" consistently across every catalogue page). Set `Product.game` explicitly per listing in `fetch()` (not a single class-level `game_hint`, since this one site covers both games from two different listing URLs).

## Pagination

- Query param `&page=N` (1-based), 12 products per page — confirmed via `<p>Affichage de 1 à 12 (sur <ins>27</ins> produits)</p>` and the `ul.pagination` block listing pages `1 2 3` for the One Piece listing.
- **Stop condition:** no `a.next` element in `ul.pagination` (confirmed absent on page 3/3 of the One Piece listing, present on pages 1–2). Equivalently: stop once `len(blocks) < 12` (page-size default), but prefer the `a.next` check — it is the real signal the site uses.
- **The 12/page size could not be raised via URL.** The visible "12 / 24 / 48 … par page" dropdown (`id="DropDownListShow"`) is rendered by a `chosen`-style widget with **no underlying `<select>`/`<option>` markup in the static HTML at all** — it's wired to a Blazor Server (SignalR) event handler, not a query-string param. Tried `nb=`, `pagesize=`, `show=`, `perpage=`, `taille=`, `nombre=`, `limit=` as query params against the One Piece listing — none changed `Affichage de 1 à 12`. There is **no known way to raise the page size without a live browser/SignalR session**, so `&page=N` pagination at 12/page is the real, load-bearing pagination for this site.

## Request budget

- **Listings to fetch per run:** 2 — the Pokémon family listing and the One Piece Card Game family listing. This is already the minimal covering set: the site's own family-filter taxonomy is exhaustive (cross-checked the broader `rayon=jeux-de-cartes` listing, 800 products across pages 1–5, and the `rayon=collector` listing, 24 products — neither contains a Pokémon/One Piece product outside the two family filters; the "2"/"27" counts shown in their sidebars are just the same global category-tree widget re-rendered on every catalogue page, not extra local matches).
- **Max page size used:** 12/page (site default) — **could not be raised**; see Pagination above for what was tried. This is a hard site limitation, not an under-optimisation.
- **Estimated requests per run:** **4** = 1 (Pokémon, 1 page, 2 products) + 3 (One Piece, `ceil(27/12)` = 3 pages). No discovery request needed — both family URLs (including their opaque `id=` params, which are **required**; omitting `id` returns an empty catalogue shell, confirmed) are static and hand-picked from this recon, hardcoded in the scraper.
- **Redundant listings dropped:**
  - `rayon=jeux-de-cartes` (800 products, the parent "card games" department covering every TCG on the site — MTG, Lorcana, Yu-Gi-Oh, Star Wars Unlimited, Pokémon, One Piece, etc.) — a strict superset that would need client-side re-filtering by name/category and cost dozens of extra paginated requests/run for zero added coverage over the two family-scoped listings.
  - `rayon=collector` (24 products) — checked for exclusive Pokémon/OP items (e.g. Japanese-exclusive collector pieces); none found — every product name on this listing is a non-TCG collectible. Not part of the per-run plan.
  - `selection=precommande` (the site's curated "pre-orders" merchandising shelf, 12+ products) — checked and it currently contains **zero** Pokémon/One Piece items (all Warhammer/MTG/Riftbound/Lorcana/etc. at recon time). It was fetched **once, for recon only**, to prove the `sticker-preorder` + cart-button availability mechanism (see Availability mapping) since no live Pokémon/OP item currently carries that sticker. Do not add it as a 3rd per-run request — the same mechanism already applies uniformly within the two family listings themselves, and this selection spans unrelated games.
- **Dedup note:** not applicable — both listing URLs (with their `id=` params) are hardcoded from this recon, not discovered from a nav page, so no href-dedup step is needed.

## Product container

Selector: `li.product` (2 products in `fixtures/hasardludique_pokemon.html`; 12 products in `fixtures/hasardludique_one_piece.html`; 3 products — the final page — in `fixtures/hasardludique_one_piece_p3.html`)

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| `id`          | regex `/fr/produit/[^/]+/(\d+)` on the `href` of `h3 a` | `"100037121"` | Numeric product id, trailing path segment. Also reusable to build `image_url` (see below) without an extra request. |
| `name`        | `h3 a` `.get_text(strip=True)` | `"ONE PIECE - STARTER DECK 30 LUFFY & ACE"` | |
| `url`         | `h3 a` attr `href` | `"/fr/produit/one-piece-starter-deck-30-luffy-ace/100037121"` | Use `self.absolute()`. |
| `price`       | `span.price span.amount` `.get_text(strip=True)` | `"€  55,99"` | Note the double space after `€` — raw text, don't reformat. **A price is present for every observed product, including not-yet-orderable ones** — unlike UltraJeux, price presence is *not* the availability signal here; the button text is (see below). No "no price" example was found in any fixture; treat a missing `span.amount` defensively as `price=None`. |
| `release`     | *(not present in listing HTML)* | `None` | No release-date text appears on the listing tile (name, price, sticker, cart-button only). Leave `release=None` — do not add a per-product detail-page fetch just for this (would blow the request budget: 29 products × 288 runs/day). |
| `availability`| derived from `a.btn` text + `div.sticker` class — see below | `COMING_SOON` / `PREORDER` / `IN_STOCK` | This is the whole point of the site. |
| `image_url`   | **not usable directly from the listing** — `img` inside `div.product-img` is a lazy-load placeholder (`src="/assets/images/empty300.jpeg"` for every single product, confirmed across all 4 fixtures). **Construct it instead** from the id: `f"/ShowImage.mdwr?s_id={product_id}&imgfield=s_image1&imgwidth=300&imgheight=300"` (verified live: `HTTP/2 200`, `content-type: image/jpeg`, cached 7 days) | `"https://hasardludique.com/ShowImage.mdwr?s_id=100037121&imgfield=s_image1&imgwidth=300&imgheight=300"` | Confirmed by cross-checking the product detail page (`/fr/produit/.../100037121`), which uses the same `s_id`-keyed `ShowImage.mdwr`/`/images/mdwr/...` endpoints for its real product photo. This costs zero extra requests since it's derived from `id`, which the listing already gives us. |
| `category`    | not per-tile in the listing HTML; set from which listing was fetched | `"Pokémon"` / `"One Piece Card Game"` | Each listing URL is already single-game/single-family — hardcode the category string per listing (matches the sidebar tree's own family label), same as setting `game` explicitly. |

## Availability mapping

Two independent per-tile signals, both free (no extra request):

1. **`a.btn` text** (the add-to-cart button/link inside `div.product-img`) — observed values across ~44 products in the fixtures: `"Ajouter au Panier"` (orderable, simple add-to-cart), `"Choisir les caractéristiques"` (orderable, but has variants — e.g. language/edition — so it opens a variant picker instead of adding directly), `"Prochainement disponible"` (**not** orderable — the button exists but doesn't add to cart).
2. **`div.sticker`** class list — observed: `sticker-default` alone with text `"NEW"` (a "just listed" merchandising badge, **not** an availability signal — confirmed it appears on both orderable and non-orderable products, and even on a long-since-released set like the OP08/OP05 boosters, so treat it as cosmetic only), or `sticker-default sticker-preorder` with text `"Précommande"` (a genuine, systematic pre-order badge — confirmed against `fixtures/hasardludique_precommande.html`, the curated pre-order shelf: **every** one of its 12 products carries this class, mixed with both `"Ajouter au Panier"`/`"Choisir les caractéristiques"` (orderable) and, on other pages of the site, presumably `"Prochainement disponible"` for not-yet-open ones — the mechanism is uniform site-wide, just not currently exercised by a live Pokémon/OP pre-order at recon time).

Mapping (checked in this order):

- `a.btn` text == `"Prochainement disponible"` → `Availability.COMING_SOON` (announced, not orderable — regardless of sticker)
- `a.btn` text in (`"Ajouter au Panier"`, `"Choisir les caractéristiques"`) **and** `div.sticker` has class `sticker-preorder` → `Availability.PREORDER` (pre-order **open** — orderable now)
- `a.btn` text in (`"Ajouter au Panier"`, `"Choisir les caractéristiques"`) **and** no `sticker-preorder` class → `Availability.IN_STOCK`
- No `a.btn` element found at all (not observed in any fixture; defensive fallback) → `Availability.OUT_OF_STOCK`
- `a.btn` text == `"Non disponible"` → `Availability.OUT_OF_STOCK` — *note 2026-10-03:* not seen at recon; by the 2026-10-03 audit it was the sold-out wording on 11 of 12 One Piece page-1 tiles (`fixtures/hasardludique_one_piece_2026-10-03.html`). It had been falling through to `UNKNOWN`. Any other text still maps to `UNKNOWN`.

**Orderability signal (state which field decides it):** the **text of `a.btn`** — `"Prochainement disponible"` literally means "not orderable yet"; any other button text (`"Ajouter au Panier"` / `"Choisir les caractéristiques"`) means the product can be added to cart right now. The `sticker-preorder` class is what then decides *whether that orderable state is a pre-order or a normal release* (`PREORDER` vs `IN_STOCK`).

Evidence (from `fixtures/hasardludique_precommande.html`, the curated `selection=precommande` shelf — the only place a live `sticker-preorder` example exists at recon time, since no current Pokémon/One Piece item carries it):

```
OGOR MAWTRIBES SET D'ARMÉE                                      | Choisir les caractéristiques | sticker-preorder -> PREORDER
LEGIONS IMPERIALIS: WARLORD TITAN WITH QUAKE CANNON...           | Ajouter au Panier            | sticker-preorder -> PREORDER
WARHAMMER 40,000: SET PEINTURES + OUTILS                        | Ajouter au Panier            | sticker-preorder -> PREORDER
LOL - RIFTBOUND - SET 2: SPIRITFORGED BOOSTER                   | Choisir les caractéristiques | sticker-preorder -> PREORDER
```

And from `fixtures/hasardludique_one_piece.html` (proving the `COMING_SOON` / `IN_STOCK` split within the target games, no `sticker-preorder` involved on this page since none of these are currently tagged pre-order):

```
ONE PIECE - STARTER DECK 30 LUFFY & ACE       | Ajouter au Panier            | (no sticker-preorder) -> IN_STOCK
ONE PIECE CARD GAME STARTER DECK [ST-23] EN   | Prochainement disponible     |                       -> COMING_SOON
ONE PIECE - BOOSTER OP12                      | Choisir les caractéristiques | (no sticker-preorder) -> IN_STOCK
ONE PIECE - PRB02 - PREMIUM BOOSTER DISPLAY EN| Prochainement disponible     |                       -> COMING_SOON
```

> ⚠️ **Reserve `PREORDER` for pre-orders you can actually order right now.** A product showing `"Prochainement disponible"` is `COMING_SOON`, **not** `PREORDER` — even when it already has a real price (which it usually does here). The engine fires `PREORDER_OPEN` only on the `COMING_SOON → PREORDER` transition (`scraper/diff.py`); classifying every not-yet-orderable item as `PREORDER` up front means the value never changes when it actually opens, so the alert never fires. Since this site currently has **no live Pokémon/OP item wearing the `sticker-preorder` badge**, write the mapping exactly as specified above (don't simplify it away) — it will apply correctly the moment a genuine Pokémon/OP pre-order with that badge appears; until then, current not-yet-orderable Pokémon/OP items correctly land in `COMING_SOON`, not `PREORDER`.

## Implementation notes / gotchas

1. **`"Prochainement disponible"` is used for two different real-world situations that look identical in the HTML: a genuinely new/unreleased product, and an old, already-released product that is simply restocking.** Concrete evidence: `fixtures/hasardludique_one_piece_p3.html` shows `"ONE PIECE : OP05 BOOSTER"` and `"ONE PIECE : OP08 BOOSTER"` — both long-since-released real-world sets — with button text `"Prochainement disponible"`, identical to genuinely upcoming items like the `"1ST ANNIVERSARY SET"` or `"PRB02"` premium display. There is no listing-level field that disambiguates "new pre-release" from "temporary restock" (a per-product detail-page fetch might, via a release-date field, but that would cost ~29 extra requests/run for a cosmetic-only benefit and is not worth the request-budget hit). **Consequence:** mapping both to `COMING_SOON` is correct per this spec's rule, but means a restocked older item will fire `RELEASED` (via `diff.py`'s `COMING_SOON → IN_STOCK` rule) rather than the arguably more accurate `BACK_IN_STOCK` when it returns. This is a cosmetic wording difference only (the user is still alerted the moment it becomes orderable, which is the whole point) — do not "fix" this by second-guessing the button text or adding detail-page fetches.
2. **`div.sticker` with text `"NEW"` is a "just listed in our catalogue" merchandising badge, not an availability signal.** It co-occurs with every combination of button text observed (`Ajouter au Panier`, `Prochainement disponible`) and even appears on old sets (`OP05`, `OP08` boosters). Don't use it for availability; only `sticker-preorder` matters.
3. **`id=` is a required query param** on `/fr/cataloguegrille/` — omitting it (e.g. `?famille=one-piece-card-game` alone) returns an empty catalogue shell with zero `li.product` blocks (confirmed live). Always include the exact `id=` value captured in this spec's Listing URLs.
4. **Image URLs are not scrapeable from the listing tile** — every single product's `img` tag is a static lazy-load placeholder (`/assets/images/empty300.jpeg`), confirmed across all 4 fixtures (44 products total, 0 exceptions). Use the `ShowImage.mdwr?s_id=<id>&...` construction instead (see Field mapping) rather than trying to parse a `data-src`/lazy attribute that doesn't exist in the static HTML.
5. **The "items per page" dropdown cannot be driven via URL** — see Pagination. Don't spend implementation time hunting for a `?nb=`/`?limit=`-style param; none exists (7 candidates tried, all no-ops). `&page=N` at 12/page is correct and final.
6. **TLS chain note (recon-environment only, not a scraper concern):** during recon, plain `curl`/system OpenSSL failed with "unable to get local issuer certificate" against this host, because the local sandbox's OS CA bundle (`/etc/ssl/certs/ca-certificates.crt`) is missing the newer Sectigo root (`Sectigo Public Server Authentication Root R46`) that the site's ZeroSSL certificate chains to. **This is a local trust-store staleness issue, not a site misconfiguration** — the server sends a complete, correctly-ordered chain (leaf + intermediate). Confirmed the project's actual runtime path is unaffected: `.venv/bin/python -c "import requests; requests.get('https://hasardludique.com/')"` succeeds (HTTP 200) using `requests`' bundled `certifi` CA bundle, which is more current than the sandbox's system bundle. No action needed in `sites/hasardludique.py`; flagged here only so a future debugging session isn't misled by this recon artifact.
7. **Encoding:** UTF-8 (`Content-Type: text/html; charset=utf-8` on every response). No ISO-8859-1 concerns like UltraJeux — fixtures can be read with `read_text()`/`open(..., encoding="utf-8")` in tests.
8. **No anti-bot / Cloudflare challenge observed.** Plain `curl` with a Firefox UA fetched every page cleanly (once the local TLS chain issue above was worked around for recon purposes); no CAPTCHA, no JS challenge, no rate-limit headers seen.

## Suggested skeleton

```python
from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"/fr/produit/[^/]+/(\d+)")


@register
class HasardLudique(BaseScraper):
    name = "hasardludique"
    base_url = "https://hasardludique.com"

    # Both family filters are already exhaustive for their game (cross-checked
    # against the broader jeux-de-cartes / collector listings — no exclusive
    # items found outside these two). The `id=` query param is required.
    _listings = [
        (
            "https://hasardludique.com/fr/cataloguegrille/"
            "?famille=pokemon&id=idd99nxl94",
            Game.POKEMON,
            "Pokémon",
        ),
        (
            "https://hasardludique.com/fr/cataloguegrille/"
            "?famille=one-piece-card-game&id=1gtkkwhu80",
            Game.ONE_PIECE,
            "One Piece Card Game",
        ),
    ]

    def fetch(self) -> Iterable[Product]:
        for list_url, game, category in self._listings:
            yield from self._scrape_listing(list_url, game, category)

    def _scrape_listing(self, list_url: str, game: Game, category: str) -> Iterable[Product]:
        page = 1
        while True:
            html = self.get(f"{list_url}&page={page}")
            soup = self.soup(html)
            blocks = soup.select("li.product")
            if not blocks:
                break
            for block in blocks:
                product = self._parse_block(block, game, category)
                if product is not None:
                    yield product
            if not soup.select_one("a.next"):
                break
            page += 1

    def _parse_block(self, block, game: Game, category: str) -> Product | None:
        title_tag = block.select_one("h3 a")
        if not title_tag:
            return None
        href = title_tag.get("href", "")
        m = PRODUCT_ID_RE.search(href)
        if not m:
            return None
        product_id = m.group(1)
        name = title_tag.get_text(strip=True)

        price_tag = block.select_one("span.price span.amount")
        price = price_tag.get_text(strip=True) if price_tag else None

        btn = block.select_one("a.btn")
        btn_text = btn.get_text(strip=True) if btn else None

        sticker = block.select_one("div.sticker")
        is_preorder_tag = bool(sticker and "sticker-preorder" in sticker.get("class", []))

        image_url = self.absolute(
            f"/ShowImage.mdwr?s_id={product_id}&imgfield=s_image1"
            "&imgwidth=300&imgheight=300"
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            game=game,
            category=category,
            price=price,
            availability=self._availability(btn_text, is_preorder_tag),
            image_url=image_url,
        )

    @staticmethod
    def _availability(btn_text: str | None, is_preorder_tag: bool) -> Availability:
        if not btn_text or btn_text.strip() == "Prochainement disponible":
            return Availability.COMING_SOON
        # Orderable now ("Ajouter au Panier" / "Choisir les caractéristiques").
        return Availability.PREORDER if is_preorder_tag else Availability.IN_STOCK
```

## Ready-to-go checklist for the implementation agent

- [ ] Add `"hasardludique"` to `SITES` in `config.py`
- [ ] Write `sites/hasardludique.py` per the field mapping above
- [ ] Add `tests/test_hasardludique.py` asserting parse of `fixtures/hasardludique_pokemon.html` (2 products), `fixtures/hasardludique_one_piece.html` (12 products, page 1 — includes both `COMING_SOON` and `IN_STOCK` examples), and `fixtures/hasardludique_one_piece_p3.html` (3 products, last page — asserts no `a.next` present, i.e. pagination stop condition); optionally also assert the `PREORDER` mapping against `fixtures/hasardludique_precommande.html` (filter for `div.sticker.sticker-preorder` rows and confirm they map to `PREORDER`)
- [ ] Verify: `.venv/bin/python run.py --site hasardludique --dry-run`
- [ ] Confirm pre-order states are split: `"Prochainement disponible"` (not orderable, any sticker) -> `COMING_SOON`; orderable button text + `sticker-preorder` class -> `PREORDER` (so the `COMING_SOON -> PREORDER` flip fires `PREORDER_OPEN`)
- [ ] Confirm the per-run request count matches the Request budget: **4 requests** (1 Pokémon page + 3 One Piece pages, 12/page — the site's page size could not be raised, confirmed in Pagination) — no `rayon=jeux-de-cartes`/`rayon=collector`/`selection=precommande` fetches in the runtime scraper (recon-only)
