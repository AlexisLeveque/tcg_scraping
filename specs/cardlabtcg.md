# Site spec: cardlabtcg

- **Base URL:** https://cardlabtcg.com
- **Listing URL(s):** `https://cardlabtcg.com/products.json?limit=250&page=1` (store‑wide
  root catalogue — one endpoint, no per‑collection fetching needed)
- **Rendering:** JSON API — **Shopify** storefront (`robots.txt` says so explicitly:
  "Shopify storefront. Public product, collection, page, blog, policy, cart, and
  localized HTML is crawlable." — fetched 2026-08-29, 200 OK).
- **robots.txt / rate limits:** `https://cardlabtcg.com/robots.txt` — standard Shopify
  robots (disallows `/cart`, `/checkout`, `/admin`, filter/sort crawl traps; nothing
  disallows `/products.json`). No explicit crawl-delay. Sitemap at
  `https://cardlabtcg.com/sitemap.xml`.
- **Games covered & how distinguished:** Mixed catalogue — Pokémon (JP/FR/CN imports),
  One Piece Card Game (JP/EN), plus some Yu-Gi-Oh! (not a tracked game here, ignore).
  **There is no reliable per-product game field from the API** — see "Request budget" /
  "Field mapping" below for the evidence and the required workaround.

## ⚠️ Mandatory Shopify conventions (this IS a Shopify store)

This is confirmed Shopify (`products.json` returns the standard Shopify product shape:
`id`, `handle`, `variants[].available`, `images[].src`, `tags`, `product_type`,
`body_html`). The implementer **must**:
- Use `scraper/shopify.py`'s `iter_collection_products(self)` (handle=None → root
  catalogue) and `parse_common_fields` for the shared extraction.
- **Never read `variants[0]` as ground truth.** 21 of 244 products in the fixture are
  multi-variant (Shrink/No-shrink, release "Vague 1/2/3" tranches). Example:
  `Luffy ST29-001 One Piece Magazine Vol.21` has variant 1 (`x1 Carte seule`)
  `available: false` but variant 3 (`x1 Carte avec magazine`) `available: true` — reading
  `variants[0]` alone would report this in-stock product as sold out. Use
  `any(v["available"] for v in variants)` for orderability and
  `cheapest_orderable_price(variants)` for price.
- Set `throttle_group = "shopify"` on the class (CI-enforced by
  `tests/test_throttle_groups.py`).
- Set `impersonate = "chrome"` on the class (CI-enforced by the same test file) — every
  Shopify site here fetches via `curl_cffi`/browser TLS fingerprint per project policy,
  even though this particular store answered plain `curl`/`requests` with 200 in this
  recon session.

## Pagination

`products.json?limit=250&page=N`. The fixture's page 1 returned **244 products** (the
site's entire catalogue); page 2 (`&page=2`) returned **0 products** — confirmed by an
actual fetch during this recon (`fixtures/cardlabtcg.json` is page 1; a second `curl` to
`&page=2` came back `{"products": []}`). Stop condition: a page shorter than the
requested `limit` is the last page — `iter_collection_products` already implements this,
so no page-2 request is even spent once page 1 comes back short.

## Request budget

- **Listings to fetch per run:** 1 — the store-wide root `/products.json` (handle=None
  in `iter_collection_products`). This alone covers 100% of the catalogue (both games,
  everything Yu-Gi-Oh too, which the runner's keyword gate will simply drop).
- **Max page size used:** `limit=250`, Shopify's hard cap. The whole catalogue (244
  products) fits in that one page.
- **Estimated requests per run:** **1**. (244 products < 250 page size ⇒ the pagination
  loop stops after page 1; no collection-by-collection fetching is needed or wanted.)
- **Redundant listings dropped:** The store also exposes 203 `collections.json` entries
  (mostly one per Japanese expansion, e.g. `neo-genesis`, `platine-japonais`,
  `impact-des-destins-xy10-japonais`…) plus two seemingly-generic ones,
  `produits-scelles` ("Pokémon", 54 products) and `one-piece` ("One Piece", **1**
  product) — both fetched and checked live: together they cover only 55 of the 244
  products and 189 are missing from both, so they are **not** a usable per-game
  covering set and are dropped entirely in favour of the single root endpoint. Do not
  scrape the 203 per-collection JSON endpoints — that would be ~203 requests/run for
  data the 1-request root catalogue already contains in full.
- **Dedup note:** N/A — a single non-paginated endpoint call; no dynamically-discovered
  URLs to dedupe.

## The tracking-gate problem — category MUST carry the game (read this before writing category logic)

`filters.is_target` matches `product.name + " " + product.category` against
`config.KEYWORDS = ["one piece", "pokemon"]` only. Evidence gathered against the full
244-product fixture (`fixtures/cardlabtcg.json`):

- **`product_type` is `""` for every single product** (checked all 244 — one distinct
  value: the empty string). Useless as a game/type source.
- **Update 2026-10-03 (coverage audit) — `vendor` *is* a game source, and the plugin
  now filters singles.** Pokémon stock is published under the vendor `"Poke-Lab™"`
  (63 live products, all Pokémon; One Piece, Yu-Gi-Oh! and the house mystery boxes
  share `"CardLab™"`). 13 of them had a title and body the classifier below could not
  attribute (4 in stock: "Display Sun & Moon Dream Come True / All Stars Collection",
  "Booster Super Electric Breaker"), so the plugin uses the vendor when the classifier
  finds no game; "Premium Trainer Box" joins the keyword list. Single cards (~47 live,
  read by plugin-local token rules — a card number `142/103` or `OP05-119`, a grading
  token, and the shop's promo shapes `131/M-P`,
  `P-084`, `No.006`, trailing `- SAR`) and Elite Lab Bags are now dropped in the
  plugin — they were tracked. Live: tracked 191 → 156, requests unchanged (1).
- **`tags` is empty for 213/244 products**; the 31 with tags carry idiosyncratic
  single-token labels (`"OP17"`, `"M6"`, `"LUFFY MAG2"`, `"POKÉMON 30TH"`…) that do not
  reliably say "pokemon"/"one piece" either — only a handful literally say `"one piece"`.
- **219 of 244 titles (90%) contain neither "pokemon" nor "one piece"** (checked via
  accent-stripped, lowercased substring match). Typical titles: `"Display SV10 The
  Glory of Team Rocket"`, `"ETB EV10 Rivalités Destinées FR"`, `"Kaido OP17-062 SP
  Keisuke Itakagi Baki"` — none of these contain a bare game-name keyword.
- **`body_html` (already present in the same `products.json` payload — free, no extra
  request) resolves 89 more** via a literal "one piece"/"pokemon" substring check,
  leaving 130/244 (53%) still unresolved by name+description alone.

**Conclusion: the site plugin must build its own game classifier from title +
`body_html`, using set-code prefixes and character names (word-boundary matched), and
write the detected game into `category`** — exactly the `sites/onepiece_cards.py`-style
pattern this project already uses for a title that "rarely says so".

### Validated classifier (word-boundary regexes, run against the fixture)

Result on all 244 fixture products: **157 Pokémon, 53 One Piece, 5 Yu-Gi-Oh! (excluded —
not a tracked game, leave uncategorized/OTHER), 29 unknown (12%), 0 ambiguous
(pokemon+one piece both matching)** once every pattern is word-boundary anchored (a naive
substring version without `\b` produced 21 false "ambiguous" hits, e.g. "ace" matching
inside "Emeralda" — do not use plain substring matching for character names).

Rules, checked against `normalize(title) + " " + normalize(body_html)` unless noted
"(title only)":

**Pokémon** — any of:
- Set-code regex (title only): `\b(sv\d{1,2}[a-z]?|ev\d{1,2}(\.\d)?|me\d{1,2}(\.\d)?|s\d{1,2}[a-z]?|sm\d{1,2}[a-z]?|xy\d{1,2}|bw\d{1,2}|dp\d{1,2}|cp\d{1,2}|m\d[a-z]?|l\d{1,2})\b`
  (covers `SV11`, `EV10.5`, `ME2.5`, `S12`, `SM7`, `XY10`, `BW7`, `DP1`, `CP1`, `M6a`,
  `L1`…)
- Keyword phrases: `pokemon`, `pokedex`, `gold star`, `crystal`, `mcdonald(s)`,
  `collect 151`, `elite lab`, `gem pack`, `carddass`, `etb`, `151` — plus the FR set
  names actually seen in this catalogue (`evolutions prismatiques`, `rivalites
  destinees`, `flamme blanche`, `foudre noire`, `fable nebuleuse`, `hero(s)
  transcendants`, `flammes fantasmagoriques`)
- Character names: `pikachu`, `charizard`, `dracaufeu`, `mewtwo`, `mew`, `zekrom`,
  `reshiram`, `kyurem`, `genesect`, `florizarre`, `venusaur`, `squirtle`, `carapuce`,
  `suicune`, `raikou`, `entei`, `lugia`, `celebi`, `umbreon`, `noctali`, `nymphali`,
  `mentali`, `aquali`, `givrali`, `farfaduvet`, `frison`, `moyade`, `trioxhydre`,
  `majaspic`, `keldeo`, `meloetta`, `victini`, `zeraora`, `eevee`, `evoli`, `gengar`,
  `charmander`

**One Piece** — any of:
- Set-code regex (title only): `\b(op\d{1,2}|st\d{1,2}|eb\d{1,2}|prb\d{1,2}|p-\d+)\b`
  (covers `OP17`, `ST29`, `EB04`, `PRB01`, `P-159`) — **note**: `EB##` collides with
  Pokémon's own "Épée & Bouclier" abbreviation elsewhere in the project (`classify.py`
  scopes it by game); on *this* site every `EB0x` occurrence observed in the fixture is a
  One Piece Extra Booster (`"Booster EB04 - Egghead Crisis"`, body_html confirms "ONE
  PIECE CARD GAME"), so it is safe here specifically — but double-check with `--dry-run`
  if the site later adds a Pokémon Épée & Bouclier product coded `EB`.
- Keyword phrases: `one piece`, `natsucomi`, `saikyo jump`, `v-jump`
- Character names: `luffy`, `zoro`, `chopper`, `kaido`, `shanks`, `boa hancock`, `nami`,
  `sanji`, `franky`, `brook`, `jinbe`, `robin`, `usopp`, `trafalgar`, `doflamingo`,
  `xebec`, `teach`, `roger`, `law`

**Yu-Gi-Oh!** (exclude — not tracked): `yu-gi-oh`, `yugioh`

Apply in this order: Yu-Gi-Oh! check first (5 hits, all cleanly `PRECO Display
Japonaise Yu-Gi-Oh! ...` / `Display Japonaise Yu-Gi-Oh!...` titles), then Pokémon, then
One Piece. **If a title matches both Pokémon and One Piece patterns, do not guess** —
leave `category` without a game token (the product is then correctly dropped by
`is_target`, matching the project's "no set code, no guess" philosophy) — this did not
occur in the fixture once word boundaries were used, but the rule should still exist
against future titles.

**Known gap — the 29/244 (12%) that stay unclassified** with the rules above (real
titles from the fixture, so the implementer can see exactly what's being missed and
extend the vocabulary if desired): `Display Sun & Moon Dream Come True (Set A/B)`,
`Display Sun & Moon All Stars Collection (Set A/B)`, `Booster Super Electric Breaker`,
`Booster Mystère` / `Mystère 2`, `Booster Moonlight Pursuit`, `Booster Miracle of the
Desert 1st`, `Booster Neo Genesis / Gold, Silver, to a New World`, `Booster Neo Awakening
Legends`, `Booster Neo Crossing the Ruins`, `Booster Rocket Gang Strikes Back 1st`,
`Booster VS Series Grass / Lightning`, `Display Shadow Of The Blue Sea "Lost Origin"`,
`Premium Trainer Box Mega`, `Émeraude Version JP Scellé`, `Special Deck Set Ex`, plus
generic accessories (`Premium Bumper x1 ... EDITION`, `Protection Acrylique x1 DISPLAY
JAP...`, `Sleeve Pack x50 ELB01™ ...`, `Booster Full Protect Packcase X1 TAILLE
S/L`, `Coffret Dragon Boat Festival Gift Box 2025`). Most of the sealed-product ones
(Neo Genesis, Rocket Gang, VS Series, Sun & Moon…) are genuinely old-school Pokémon
Japanese sets the classifier above doesn't yet name — safe to add their set-name keywords
later; the accessories (bumpers, sleeves, protective cases) are legitimately
cross-game/ambiguous from the title alone and are fine to leave untracked. **This is not
a blocker** — it is a documented, inspectable gap, not a silent one; run `--dry-run` and
compare the tracked count against 244 minus (5 Yu-Gi-Oh + however many of the 29 the
owner decides not to chase) to confirm coverage matches expectations.

## Product container

Not HTML — one JSON object per product in `data["products"]` (top-level key), 244 in the
fixture (single page, whole catalogue).

## Field mapping

| Product field | Selector / rule | Sample value | Notes |
|---------------|-----------------|--------------|-------|
| id            | `str(product["id"])` | `"16286775738703"` | Shopify numeric id, stable |
| name          | `product["title"]` | `"Kaido OP17-062 SP Keisuke Itakagi Baki"` | |
| url           | `f"{base_url}/products/{product['handle']}"` | `.../products/kaido-op17-062-sp-keisuke-itakagi-baki` | use `self.absolute()` or shopify helper's URL directly |
| price         | `cheapest_orderable_price(variants)` (never `variants[0]`) | `"219.90 €"` | Shopify placeholder `"0.00"` already excluded by `cheapest_orderable_price`/`parse_common_fields` (treated as no price) |
| release       | regex over `body_html` (see below) | `"Expédition prévue : début septembre 2026"` | raw text, `None` if no match |
| availability  | derived — see mapping below | `PREORDER` | see "Availability mapping" |
| image_url     | `product["images"][0]["src"]` if present | `"https://cdn.shopify.com/s/files/.../IMG-8276.jpg?v=..."` | |
| category      | `f"{game_label} {type_label}".strip()` — game_label from the classifier above (`"Pokémon"` / `"One Piece"` / omit), type_label optional (Booster/Display/Coffret/ETB/Deck/Bundle/Case/Carte, derived from a title keyword scan, may be `""`) | `"One Piece Carte"` | **must contain the game token** or the product is silently dropped at the gate |

`release` extraction: search stripped `body_html` (or the raw HTML with a `<[^>]+>`
strip) for one of `Expédition prévue[^\.<]{0,80}`, `Sortie prévue[^\.<]{0,80}`, `Date de
sortie[^\.<]{0,80}`, case-insensitive; matched on 52/244 fixture products (evidence:
`"Kaido OP17-062 SP Keisuke Itakagi Baki"` → `"Expédition prévue : début septembre
2026"`; `"Premium Card Collection Kumamoto Special Flagship 2026"` → `"Date de sortie
officielle : 22 février 2026"`). `None` when no match.

## Availability mapping — the pre-order tell (evidence-based)

**The `available` boolean on each Shopify variant is the reliable orderability signal**
(any variant orderable ⇒ product orderable — see the multi-variant warning above). It is
**not**, by itself, enough to tell a genuine future pre-order apart from an ordinary
already-released in-stock/sold-out item — that second axis comes from whether
`body_html` mentions an announced release/pre-order (French wording, since this is a
French retailer): `précommande`, `sortie annoncée`, `expédition prévue`, `sortie prévue`
(any of these, case/accent-insensitive).

> **Correction applied during implementation.** This list originally also carried a bare
> `date de sortie`. On this store that is a spec-sheet line quoting a *past* date
> ("Date de sortie au Japon 21 octobre 2022") on ordinary sold-out stock — 38 products
> have it as their only signal. Reading it as a pre-order tell mis-graded 37 of the 68
> `COMING_SOON` rows, announced two in-stock products as pre-orders, and — because the
> wording never changes — made `EventType.RELEASED` unreachable for all of them. The
> forward-looking phrases are the real tell; `date de sortie` is still used to extract
> the release *string*, just not to decide availability. Corrected cross-tab below.

Cross-tab measured on the full 244-product fixture (post-correction — the pre-correction
figures were 19 / 39 / 68 / 118):

| `available` | mentions pre-order/release wording in `body_html` | count | → Availability |
|---|---|---|---|
| `true`  | yes | 17 | `PREORDER` (open — orderable now, future release announced) |
| `true`  | no  | 41 | `IN_STOCK` |
| `false` | yes | 32 | `COMING_SOON` (announced, not yet orderable) |
| `false` | no  | 154 | `OUT_OF_STOCK` |

**Evidence for the split being real, not just a price/tag coincidence** (this is the
part the correctness guardrail in `CLAUDE.md` asks to prove):
- `"Luffy 29TH Premium & Standard Version P-159"` — tags include literal `"preorder"` and
  `"preorder-dec-2026"`; both variants `available: true`; `body_html` banner reads
  (accent-stripped) `"precommande — sortie annoncee decembre 2026"` → **PREORDER**, and
  it genuinely can be added to cart today.
- `"Booster Pokémon 30th Celebration - M6a"` — `available: false` on every variant;
  `body_html` banner reads `"precommande — sortie annoncee 16 septembre 2026"` →
  **COMING_SOON** — announced, cannot be ordered yet. The same wording/product family
  (`"Display Pokémon 30th Celebration - M6a"`, `"Deck Set Premium 30th Celebration
  Noctali & Mentali"`, `"Coffret Pokémon 30th Celebration Futuristic Box"`) is
  consistently `available: false` right now — this is the exact COMING_SOON → PREORDER
  transition the engine's `PREORDER_OPEN` event exists to catch once these open.
- **The marketing banner text alone is not trustworthy without the `available` flag**:
  `"ONE PIECE x ROUND 1 - Pack Promotionnel - JAPONAIS"` still displays a stale "✅ EN
  STOCK — Préparation sous 48-72h" banner in its `body_html` while its variant is
  `available: false` (it sold out after the banner was written) — proving the banner
  text can go stale and confirming `available` must be the primary signal, with the
  pre-order wording only deciding which of the two non-/orderable sub-states applies.
- One residual imprecision, documented rather than hidden: `"Rocks D. Xebec OP17-118
  Pirate Crew Super Alt Art"` (a ~6000€ single card, `available: false`) carries the
  generic boilerplate paragraph shared by every "cartes à l'unité" single-card listing
  in this OP-17 line ("...disponibles en précommande sur CardLab...") even though it
  reads more like "this specific rare card sold out" than "this line hasn't launched
  yet". Classified `COMING_SOON` by the rule above; worst case it is one card that reads
  as announced-not-orderable rather than sold-out — both are non-alerting states under
  `NOTIFY_ONLY_ORDERABLE`, so the practical impact is nil.

**Orderability signal (state which field decides it):** Shopify variant `available`
(`any(v["available"] for v in variants)`) — this is what flips pending → open. The
pre-order/release wording in `body_html` only classifies *which kind* of
non-/orderable state applies; it never overrides `available`.

> ⚠️ Per the standing project rule: do **not** collapse the `available:false` +
> pre-order-wording case into `PREORDER` just because a price and pre-order framing
> exist — that is exactly `COMING_SOON`. Only `available:true` + pre-order wording is
> `PREORDER`. This split is directly evidenced above (the M6a family vs the P-159 item).

## Implementation notes / gotchas

- **Multi-variant products (21/244)** need `cheapest_orderable_price` +
  `any(available)` — see the mandatory-conventions section above. Some carry
  release-tranche variants (`"Vague 1: Début Août"`, `"Vague 2: Mi-Août"`…) at different
  prices; the cheapest **orderable** one is what a buyer can actually pay.
- **`product_type` and most `tags` are useless** for game/category — do not read them as
  the game source; see "The tracking-gate problem" above.
- **The site does not appear to hide out-of-stock products** — 186 of 244 fixture
  products are currently `available: false` and still present in `/products.json` (many
  at a real price, some at the Shopify `"0.00"` placeholder). No evidence of listings
  disappearing when sold out, so **`absence_means_unavailable` is not needed** — but this
  was only checked against one fetch; if a later `--dry-run` shows a product vanishing
  and reappearing across runs instead of flipping `available`, revisit this.
- Yu-Gi-Oh! products are real and mixed into the same root feed (5 in the fixture) —
  they will simply fail the game-keyword gate and never be tracked; no special handling
  needed beyond not accidentally tagging them Pokémon/One Piece.
- `body_html` is HTML (contains inline `<style>`/`<div>` blocks with a per-product
  marketing template) — strip tags before running the release/pre-order regexes, or run
  them against the raw HTML with a permissive `[^\.<]` stop class as shown above (both
  approaches were validated against the fixture).
- Price strings are already validated by `scraper.deals.parse_price` when produced via
  `cheapest_orderable_price` — no extra formatting needed, it already appends `" €"`.

## Suggested skeleton

```python
from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, cheapest_orderable_price

import re

_POKEMON_CODE_RE = re.compile(r"\b(sv\d{1,2}[a-z]?|ev\d{1,2}(\.\d)?|me\d{1,2}(\.\d)?|"
                               r"s\d{1,2}[a-z]?|sm\d{1,2}[a-z]?|xy\d{1,2}|bw\d{1,2}|"
                               r"dp\d{1,2}|cp\d{1,2}|m\d[a-z]?|l\d{1,2})\b")
_ONEPIECE_CODE_RE = re.compile(r"\b(op\d{1,2}|st\d{1,2}|eb\d{1,2}|prb\d{1,2}|p-\d+)\b")
# ... + word-boundary keyword/character lists per the spec, YUGIOH check first ...
_RELEASE_RE = re.compile(
    r"(expedition prevue|sortie prevue|date de sortie)[^.<\n,]{0,80}", re.I)
# NB: matched against the RAW body_html. `<` is the stop character that ends the
# sentence at its element boundary; run over tag-stripped text there is no `<`
# left and the match swallows the following paragraphs.
_PREORDER_RE = re.compile(
    r"precommande|sortie annoncee", re.I)


@register
class CardLabTcg(BaseScraper):
    name = "cardlabtcg"
    base_url = "https://cardlabtcg.com"
    throttle_group = "shopify"
    impersonate = "chrome"
    # No game_hint: the catalogue is genuinely mixed, and game_hint would not
    # help is_target pass anyway (it only affects post-gate game assignment) —
    # category must carry the game token itself.

    def fetch(self):
        for p in iter_collection_products(self):  # handle=None -> root catalogue
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p):
        variants = p.get("variants") or []
        if not variants or not p.get("handle"):
            return None
        available = any(v.get("available") for v in variants)
        price = cheapest_orderable_price(variants)
        title, body = p.get("title", ""), p.get("body_html") or ""
        game = self._detect_game(title, body)   # -> "Pokémon" | "One Piece" | None
        if game is None:
            category = ""   # will fail is_target -> correctly untracked
        else:
            category = f"{game} {self._detect_type(title)}".strip()
        has_release_signal = bool(_PREORDER_RE.search(body) or _RELEASE_RE.search(body))
        if has_release_signal:
            availability = Availability.PREORDER if available else Availability.COMING_SOON
        else:
            availability = Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
        release_match = _RELEASE_RE.search(body)
        images = p.get("images") or []
        return Product(
            id=str(p["id"]),
            name=title,
            url=f"{self.base_url}/products/{p['handle']}",
            price=price,
            release=release_match.group(0) if release_match else None,
            availability=availability,
            image_url=images[0]["src"] if images else None,
            category=category,
        )
```

## Ready-to-go checklist for the implementation agent

- [ ] Add "cardlabtcg" to SITES in config.py
- [ ] Write sites/cardlabtcg.py per field mapping above, using
      `scraper/shopify.py`'s `iter_collection_products` + `cheapest_orderable_price`
      (never `variants[0]`)
- [ ] Set `throttle_group = "shopify"` and `impersonate = "chrome"` on the class
- [ ] Implement the title+body_html game classifier (word-boundary regexes/keywords as
      specified) and make sure `category` always carries the detected game token
- [ ] Add tests/test_cardlabtcg.py asserting parse of fixtures/cardlabtcg.json (this is a
      **JSON** fixture, not HTML — load with `json.loads(FIXTURE.read_text())`)
- [ ] Verify: `.venv/bin/python run.py --site cardlabtcg --dry-run`
- [ ] Confirm pre-order states are split: `available:false` + pre-order/release wording
      -> COMING_SOON, `available:true` + pre-order/release wording -> PREORDER (so the
      COMING_SOON -> PREORDER flip fires PREORDER_OPEN) — the M6a family (currently
      COMING_SOON) is the concrete product to watch for this transition
- [ ] Confirm the per-run request count is 1 (root `/products.json?limit=250`, no
      per-collection fetching)
- [ ] Compare `--dry-run` tracked count against the ~215/244 expected coverage (244 minus
      5 Yu-Gi-Oh minus however many of the 29 documented unknowns remain unclassified);
      investigate if it's materially lower
