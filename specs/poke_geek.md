# poke-geek — recon spec

- **Site**: https://www.poke-geek.fr
- **Scraper slug**: `poke_geek`
- **Platform**: Shopify (theme `template-pg-v1`; `/cdn/shop/...` assets, `/collections/<h>/products.json` public)
- **Recon date**: 2026-07-25
- **Currency**: EUR (`€`), prices are plain decimal strings (`"107.90"`)
- **Games carried**: Pokémon (dominant), One Piece, plus Yu-Gi-Oh!, Magic, Lorcana,
  Dragon Ball, Riftbound, Weiss Schwarz — the central `config.KEYWORDS` filter drops
  the non-target ones, no site-side exclusion needed.

## Data source

Plain Shopify `products.json`. **No HTML parsing at all** — the JSON feed carries every
field the `Product` contract needs. `limit=250` is honoured; `page` paginates normally
(verified: `produits-scelles-fr` → 250, 229, 0).

A plain-`requests` User-Agent is enough (the shared `scraper/http.py` session already
sends a browser UA). A bare `python-urllib` UA got **403**, so do not bypass the shared
session.

## Request budget — 9 requests/run across 7 collections

> **Update 2026-10-03 — only page 1 of `nouveautes-restock` is read; 15 requests/run.**
> The merchant filed ~4000 single cards into it (453 → 4482 products, 18 pages, ~35 MB), so
> it alone cost 18 of the run's 25 requests and ~170 s for 47 products of its own — 32
> accessories/board games and 15 sealed products. Each of those 15 is in one of five small
> collections now read instead (`booster-japonais-unite`,
> `collections-displays-pokemon-japonais`, `boosters-one-piece-jpn`,
> `duopack-tripack-anglais`, `me02-5-heros-transcendants`), verified id by id against that
> day's tracked set. The new-listing safety net is two heads, one request each, read with
> `iter_collection_products(..., max_pages=1, head_only=True)`:
> - **page 1 of the root `/products.json`**, ordered newest-published first (strictly
>   descending `published_at` across the page, measured). Fails during a bulk single-card
>   import: 246/250 singles that day.
> - **page 1 of `nouveautes-restock`**. Its order is the merchant's (not created/published;
>   `sort_by=created-descending` returns the identical page, so products.json ignores it),
>   but the singles sit at its tail (page 18: 230/232 singles) and its head stays sealed:
>   245/250 non-singles, and it held 12 of the 15 sealed products only that collection
>   carried. Holds through a singles burst; fails on a new product the merchant does not
>   promote to the top.
> `precommande` (16) was re-checked and held no Pokémon/One Piece product the sealed
> collections lacked. There is no global "scellé" collection (`collections.json` pages 1-2,
> 288 handles). Counts below are the original recon's.

The store has **3218 products** in `all`, the overwhelming majority of them **single
cards** (`cartes` alone is 1317). A root `/products.json` crawl would cost **13
requests/run** and return mostly singles we never alert on, so we read targeted
collections instead.

| handle | live count | pages | why |
|---|---|---|---|
| `produits-scelles-fr` | 479 | 2 | the sealed-FR bulk: 476 of 479 are Pokémon/One Piece sealed |
| `produit-scelle-japonais` | 154 | 1 | JP imports |
| `produit-scelle-anglais` | 57 | 1 | EN imports |
| `produit-scelle-coreen` | 18 | 1 | KR imports |
| `produit-chinois` | 45 | 1 | CN imports (42/45 target) |
| `one-piece` | 125 | 1 | One Piece sealed the FR/JP collections miss |
| `nouveautes-restock` | 453 | 2 | new-arrivals + restock safety net (see below) |

Measured on a live run: those 7 handles return **1059 distinct products** (after the
gift-card skip of gotcha #6), **913 of which pass `is_target`** — a 86% useful-hit rate.
Language breakdown of the import collections: 154 `jp`, 57 `en`, 45 `cn`, 18 `kr`.

**Why `nouveautes-restock` is worth its 2 requests.** The 6 sealed/import collections
alone already cover 816 sealed target products; `nouveautes-restock` adds only ~20 more.
But the ones it adds are exactly the failure mode that matters here — items the merchant
has *not yet* filed into a sealed collection (live examples: `Display One Piece EB-04
Egghead Crisis – Japonais`, `Display Pokémon SV9a Heat Wave Arena – Japonais`, several
JP boosters à l'unité). Since the whole point of this project is being first on a new
listing, the new-arrivals feed is the safety net against the merchant's own
categorisation lag, not a redundant listing.

**Rejected**: `restocks-recents` (642 products, 3 pages) — it overlaps
`nouveautes-restock` almost entirely and its 8 unique additions are old JP boosters, so
it costs 3 requests for near-zero coverage. `derniers-produits` (63) adds 1 unique
accessory. `precommande` is a **1-product stale collection** (a Yu-Gi-Oh! deck) and is
*not* how this store marks pre-orders — do not read it.

## Field mapping

Shared `scraper.shopify.parse_common_fields` covers `id` / `handle` → URL / image /
`product_type`, plus the id/handle/variants guards. Site-specific bits below.

| `Product` field | source |
|---|---|
| `id` | `product.id` (Shopify numeric id, stable, `str()`-ed) |
| `name` | `product.title` — **full, untruncated** (JSON API, so the truncated-listing-title trap does not apply here) |
| `url` | `https://www.poke-geek.fr/products/<handle>` |
| `price` | **cheapest orderable variant**, formatted `"96.90 €"` — see gotcha #1 |
| `release` | `Date de sortie …` out of the whitespace-collapsed `body_html` — see gotcha #3 |
| `availability` | see mapping below |
| `image_url` | `images[0].src` |
| `category` | `product.product_type` **verbatim** — see gotcha #2 (gift cards are skipped outright, gotcha #6) |
| `language` | the **collection**'s language for the 4 import feeds, else `None` — see gotcha #5 |

## Availability mapping

Signals: Shopify's own per-variant `available` flag (ground truth for "can I add this to
cart"), plus whether the item reads as a pre-order at all (`précommande` in the title or
tag-stripped body, or a `Date de sortie` still in the future).

| orderable? | pre-order signal? | `Availability` |
|---|---|---|
| yes | yes | `PREORDER` |
| yes | no | `IN_STOCK` |
| no | yes | `COMING_SOON` |
| no | no | `OUT_OF_STOCK` |

Live distribution over a full run: 306 `IN_STOCK`, 740 `OUT_OF_STOCK`, 13 `COMING_SOON`,
0 `PREORDER` (see gotcha #4). 50 products yield a parseable `release`. Exactly **1** has a
genuinely future `Date de sortie` (`6 août 2026`, unavailable → `COMING_SOON`); the other
12 `COMING_SOON` come from `précommande` wording.

## Gotchas

1. **`variants[0]` is not safe — use the cheapest *orderable* variant.** 22 products are
   multi-variant, and the store lists the **dearer** one first on every "Scellé (Shrink)"
   / "No Shrink (Sans Film)" display (e.g. *Ninja Spinner M4*: `107.90` then `96.90`).
   Worse, `Display Pokémon Écarlate & Violet – White Flare Japonais` has the **cheap
   variant sold out** (Shrink `162.90` unavailable, No Shrink `195.90` available), so a
   naive `min()` over all variants would quote a price you cannot pay. Take orderability
   as "any variant available", and the price as the cheapest **orderable** variant while
   any exists (falling back to the cheapest listed price when nothing is orderable, which
   is the useful preview for a sold-out item). Same rule as `sites/vcollect.py`.

2. **`category` = `product_type` verbatim; do *not* inject a game label.** Unlike
   `vcollect`/`hikaru`, this store's `product_type` is clean, structured **and already
   carries the game**: `Display Pokémon`, `Booster One Piece`, `ETB Pokémon`, `Coffret
   Lorcana`, `Display Yu-Gi-Oh!`… Passing it through gives the central filter its game
   word *and* gives `deals`/`deal_alert` their type word for free. Injecting a game would
   be actively wrong here — it would relabel the Yu-Gi-Oh!/Magic/Lorcana items this
   multi-game store also carries.
   **Tags must never be passed through**: this merchant's `tags` are free-form and
   include whole product titles as single tags (real live tag: `"YU-GI-OH! JCC - Booster
   25th Ann. Rarity Collection FR x24 - Précommande"`), so they would poison both the
   keyword filter and `deals.pack_count`.

3. **Release dates are low-coverage — anchor on the `Date de sortie` label.** 533 bodies
   mention "sortie"/"disponible", but almost all of it is prose ("expédié sous 24–48h",
   "disponibles lors de la commande"). Only **53** bodies carry a parseable `Date de
   sortie <jour mois année>` / `<JJ/MM/AAAA>`, and the merchant writes almost anything
   between the label and the date, so the pattern uses a bounded, non-greedy `.{0,30}?`
   filler rather than an enumeration of the variants seen — all of these are live:
   `Date de sortie 6 février 2026`, `Date de sortie ETB   22 mai 2026`, `Date de sortie et
   expédition prévue : 10 octobre 2025`, `Date de sortie associée à l’extension : 20
   janvier 2023`, `Date de sortie (Japon) 13 mai 2022`, `Date de Sortie : Disponible à
   partir du 4 octobre 2024`. An earlier `officiel(le)s?`-only filler matched just 40 of
   the 53. The 30-char bound plus the non-greedy quantifier keeps each label anchored to
   *its own* date; verified over the live catalogue, all 53 captures are correct.
   **The body must be whitespace-collapsed first** (`_clean_body`): `.` does not cross a
   newline and the theme wraps its characteristics table, so the label and its date
   routinely sit on different lines.
   Day-less forms ("Mars 2024", "Mai 2026", "Octobre 2021") are deliberately **not** captured —
   `scraper.dates_fr.is_future` cannot parse them, so capturing them would only produce a
   `release` string that always reads as "not future". Anything unmatched simply leaves
   `release = None` and the plain `IN_STOCK`/`OUT_OF_STOCK` branch applies.

4. **The `PREORDER` (open pre-order) branch is unexercised by live data.** No product is
   currently both orderable *and* future-dated/`précommande`-worded. The mapping is
   shipped as designed anyway (it mirrors `vcollect`/`hikaru`) and is covered by a direct
   unit test on `_availability` rather than by a fixture product.

5. **Language comes from the collection, not the title — and `language_hint` cannot
   express it.** The name heuristic is *not* sufficient here: `filters._IMPORT_RE` covers
   only `english|anglais|japanese|japonais|chinese|chinois`, so it has **no term for
   Korean at all**, and none for "Édition Chine"/"Import Chine". Measured live, that made
   all **18** products of `produit-scelle-coreen` ("Display Pokémon Coréen SV11B…") and 3
   of `produit-chinois` read as French — and one of them, `Display Slim Pokémon PTCG 13.0
   – Black Crystal Passion (csv5C) – Édition Chine` at 47.90 €, was already qualifying for
   the **French-only curated deal channel**. The Korean displays sat just above the caps,
   one price drop away from the same.

   A class-level `language_hint` cannot fix this (the catalogue is genuinely mixed), and
   widening the shared `_IMPORT_RE` would change behaviour for every other site. So the
   language is attached **per product, from the collection it came from**: the four import
   collections are single-language by construction, which is a stronger signal than the
   title anyway. `runner.py` preserves a language a scraper already set
   (`if p.language is None and scraper.language_hint`), so this composes cleanly.

   Two consequences the implementation depends on, both verified live:
   - **Fetch order matters.** `fetch()` dedupes last-wins and 99 of the 154 Japanese items
     are also in `nouveautes-restock`, so the language-bearing collections are listed
     **after** the mixed feeds — the same ordering trick as `sites/hikaru.py`.
   - **`produits-scelles-fr` stays `None`, not `"fr"`.** An explicit language *overrides*
     the name heuristic, so claiming "fr" for the whole FR collection would force a
     mistagged import to French; `None` lets a "– Japonais" title speak for itself, and an
     untagged name already defaults to French. Safe because the import collections share
     no product with each other or with `produits-scelles-fr` (measured: 0 overlap).

   Codes are the ones `scraper.notify.discord._CODE_FLAGS` already defines — **`"kr"` /
   `"cn"`, not ISO `"ko"` / `"zh"`** — so each import still renders its flag rather than a
   blank. There is a test guarding this.

6. **Gift cards must be skipped.** `Carte-Cadeau Poke-Geek – Offrez du TCG Pokémon, One
   Piece & …` (`product_type: "Carte cadeau"`, five denomination variants) is orderable
   and Pokémon-named, so it passes `is_target` and would emit a `PRICE_CHANGED` into the
   Pokémon channel every time the merchant edits a tier. Dropped at the source via
   `_SKIPPED_PRODUCT_TYPES`.

7. **Expect the implausibility floor to fire on genuinely cheap import displays.**
   A live run yields 66 great deals and 11 implausible ones. Most of the 11 are the
   intended catch (an accessory whose *name* mentions boosters — "Protection Plexi
   Display Pokémon Japonaise (10 boosters)" at 0.38 €/booster). But several are real
   Korean 30-booster displays at 1.66–2.66 €/booster, which are simply that cheap on
   the Korean market and are therefore denied their 🔥 flag and kept out of the curated
   deal channels. That is the framework's existing single-floor-per-currency policy
   (`config.GREAT_DEAL_MIN`), not a site-specific defect — the per-booster line still
   renders, so nothing goes dark. Flagged here because this store carries far more KR/CN
   imports than the others, so it will surface the trade-off more often.

8. **No zero-price placeholders.** Every live variant has a real positive price, so the
   shared helper's `"0.00"` → `None` rule is inert here (still relied on, for free).

## Fixture

`fixtures/poke_geek.json` — a curated 8-product subset of the real payloads, in the
native `{"products": [...]}` shape, chosen to exercise every branch:

| id | why it is in the fixture |
|---|---|
| `15625032991052` | multi-variant, **dearer listed first**, both orderable → `IN_STOCK` @ `96.90 €`; past `Date de sortie 13 mars 2026` |
| `14923796218188` | multi-variant, **cheap variant sold out** → `IN_STOCK` @ `195.90 €` (not `162.90`) |
| `15064382931276` | multi-variant, second variant unavailable → `IN_STOCK` @ `77.90 €`; `Date de sortie 12 septembre 2025` |
| `15755903566156` | One Piece, single variant, orderable → `IN_STOCK` |
| `15515753840972` | One Piece, `précommande` body wording, unavailable → `COMING_SOON` |
| `15338549117260` | Pokémon, `précommande` body wording, unavailable → `COMING_SOON` |
| `15074127774028` | Pokémon, unavailable, no pre-order signal → `OUT_OF_STOCK` |
| `15922925896012` | the one live **future** `Date de sortie` (`6 août 2026`), unavailable → `COMING_SOON` via the *date* path rather than wording |
