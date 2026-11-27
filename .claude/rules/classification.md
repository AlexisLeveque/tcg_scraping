---
paths:
  - "scraper/classify.py"
  - "scraper/products.py"
  - "scraper/history.py"
  - "data/**"
  - "web/admin.py"
  - "web/queries.py"
  - "web/discovery.py"
  - "web/sets_editor.py"
  - "web/products_editor.py"
  - "web/templates/admin/**"
  - "tests/test_classify.py"
  - "tests/test_products.py"
  - "tests/test_history.py"
  - "tests/test_discovery.py"
  - "tests/test_web_admin.py"
  - "docs/curation-plan.md"
---

# Classification, product lines, canonical products, price history

_Moved verbatim from the root `CLAUDE.md`._

## Architecture notes (`scraper/history.py`, `classify.py`, `products.py`)

  - `history.py` — **price history**: the record `state/<site>.json` throws away. One
    SQLite file (`state/history.db`, schema versioned by `PRAGMA user_version`), appended
    by each worker thread right after it saves that site's state, gated by
    `config.HISTORY_ENABLED`. **Change-only writes** — a row lands only when the parsed
    `(amount, currency, availability)` differs from the product's last one, so ~288
    runs/day over ~11k tracked products cost a few hundred rows instead of 3.2M. The
    comparison deliberately excludes `price_eur` (the daily ECB rate drifts, and keying on
    it would fake a change for every foreign-currency product every day) and the raw
    string (a catalogue-wide reformat is not a price move); `price_eur` itself is computed
    **at write time** and never recomputed from newer rates. It walks the `{**carried,
    **snapshots}` mapping the runner persists, so it inherits `absence_means_unavailable`'s
    forced-OUT_OF_STOCK for free. Write-only for now — nothing reads it, and a failure is
    logged and never fails a scrape. `python -m scraper.history --backfill` seeds it
    (idempotently) from the existing state files. Since schema v2 each product row also
    carries its **classification** (see below) plus three `*_override` columns a human
    curates; `history.effective(row)` is the single place overrides are applied and the
    only place the "French unless the title says otherwise" default lives. Since v3 it
    also carries a `canonical_id` — which *product* this listing is one shop's copy of
    (see "Canonical products" below) — and since v4 a `product_key` (plus its override),
    the second identity route for the products that belong to no expansion.
  - `classify.py` — **what a product *is*, derived from its title**: set code, product
    type, language, rough pack count, `is_lot`, confidence. Pure (no `config`, no I/O);
    the registry is `data/sets.json`, loaded once by the runner and passed in. See
    "Product classification" below.
  - `products.py` — **which standalone product *line* a title names**, for the family
    `classify.py` structurally cannot reach: promos and named collections that belong to
    no expansion. Same discipline (pure, no `config`, registry passed in — it reuses
    `classify`'s own `_alias_pattern` / `_alias_is_safe` / `_game_key` rather than
    re-deriving them); the registry is `data/products.json`. Produces a `product_key`
    like `OP-ILLUSTRATION-BOX#07`. See "Product lines" below.

## Product classification (which set, what type, what language)

`scraper/classify.py` turns a **product title** into the four facts needed to recognise
the same display at two different shops: `set_code`, `product_type`, `language` and a
rough `pack_count`, plus `is_lot` and a `confidence`. The runner attaches them to each
`products` row in `state/history.db`. This is **description, never
selection** — it does not decide what is tracked, and must never grow into a second
`filters.is_target`.

`data/sets.json` is the registry: per game, per set, the canonical `code`, its
`code_aliases` (`SV10` = `EV10`, `SWSH12` = `EB12`), `regional_codes` (jp/kr/cn), the set
**names** per language (pre-normalised with `filters.normalize`) and a release year. It
is **tracked in git** — reference data about the games, not live box-owned data like
`watchlist.json`. Add a set by editing it, then re-derive the existing rows with
`.venv/bin/python -m scraper.history --reclassify` (idempotent; it never touches the
`*_override` columns).

Four rules, each of them a real failure the live catalogue produces:

- **Codes are normalised, not enumerated.** 423 distinct spellings exist (`ME05` / `ME5` /
  `ME 05`, `OP16` / `OP-16` / `OP 16`), so a token is canonicalised (zero-padded, upper)
  before lookup. An unknown token is **never** guessed at — `set_code` stays NULL and the
  row becomes review-queue fodder, because a wrong code is a wrong price comparison.
- **The code index is per game.** `EB` is Pokémon's *Épée & Bouclier* **and** One Piece's
  *Extra Booster*. Game scoping is the only thing separating them, so a product whose game
  is neither gets no set at all. A One Piece dual code (`OP15-EB04`) resolves to the EB.
- **`set_code` is an international-equivalent grouping key, not the code on the box.**
  `EV10` / `SV10` / `SV9A` are one expansion at three retailers, and they collapse onto one
  string so "the same set at 55 shops" is one group. The *region* is not lost — `language`
  carries it, and it is part of the grouping key. That is what makes the JP `SV*` → `EV*`
  aliases defensible (394 rows are attributed through them, French shops included, which
  dual-print `[SV3][EV03]`); what corrupts a group is a language that was never detected,
  not a code alias that was. The corollary: an alias that cannot name **one** set is not an
  alias. `SV11` covers both Black Bolt (`EV10.5B`) and White Flare (`EV10.5W`), two
  expansions sold side by side, so it is absent and those titles fall back to their set
  *name* — a deliberate high→medium downgrade, taken because the alternative merged 205
  rows across 14 groups and answered "cheapest Foudre Noire ETB" with a Flamme Blanche.
- **Half the titles carry no code** (5,884 of 11,236), so set *names* are matched
  longest-first at `medium` confidence. An alias must be ≥2 words or ≥8 characters —
  EV03.5's real name is "151", which as a name is indistinguishable from a card number.
  And a **series** name is never an alias: "Méga-Évolution" is in 439 titles across every
  ME set, "Écarlate et Violet" in 474 across every EV set. A title naming **two** sets
  ("Coffret Poster Foudre Noire & Flamme Blanche", a two-set duopack — 50 in the corpus)
  is attributed to neither: picking a half would merge a joint product into a real set's
  price board.
- **Types match whole tokens, in enum precedence order** — *outermost container first*,
  so `CASE` outranks `DISPLAY` and `ETB`. It did not until Phase 3's dispersion audit, and
  the cost was 90 titles: a case names what it contains ("Case de 12 Displays", "Case (12
  Displays)", "Carton 10 Coffret Dresseur d'Élite"), so each one graded as a single unit of
  its own contents and a €3,161 carton sat in the group of €60 displays. Bare `case` still
  is **not** a keyword — of the 172 titles carrying the token, 82 are binders, deck boxes
  and card cases — so `_CASE_RE` requires the token to be followed by *what the case
  contains*, with only connectives and counts in between (or any prose at all if an
  explicit count sits immediately before, and no `pour`/`for` inside that gap — otherwise a
  *storage* case reads its own capacity as contents and a 20 € sleeve joins a 600 € carton's
  group). Loosening it further to "a few words, then a container noun" invents cases out of
  a "Deck Box" category. English word order puts the container *before* the token
  ("Booster Display Case", "Elite Trainer Box Case"), which a forward-only rule cannot see
  at all, so `_CASE_BACKWARD_RE` matches that shape too — 4 titles live, and it is what
  keeps a 1 229,99 € case out of the 214,99 € display group. Types otherwise reuse `deal_alert`'s
  accessory-position and half-display guards rather than re-deriving them (`deal_alert.py`
  is on the live Discord path and is not modified from here). `category` is a **fallback,
  never a vote** — it is consulted only when the title names no type at all, because a
  shop's "Coffret Pokémon" collection contains mini tins and pokébox alike. A count the
  title spells out can re-grade a bare `BOOSTER` — "Pack de 36 Boosters EV04" is a box, and
  6-11 is a bundle, not a box, because the next shop lists that same item as
  "Bundle (lot de 6 boosters)".
- **`is_lot` needs a joiner, not just two type words.** "Display de 10 Bundles" and
  "Coffret Découverte 3 Decks" are single SKUs naming their own contents; co-occurrence
  alone flagged 116 titles at ~41% precision and needlessly excluded ~60 real cross-shop
  SKUs from grouping. A lot is two *different* types with a `+`/`&`/`et`/`avec` **between
  them** in reading order, so a joiner belonging to a series name ("Écarlate et Violet") or
  to an accessory ("Display + Protection Acrylique") cannot manufacture one. **A container
  word is not a lot marker** for the same reason: `_LOT_RES` used to match a bare `case
  de` / `carton`, which contradicted this rule from the other end and flagged 105 of the
  151 case-typed titles — every one of them one carton of one thing ("Carton 10 Coffret
  Dresseur d'Élite", "Case de 24 Boosters sous blisters"). Removing the two patterns moved
  nothing else (the corpus has no "carton of A + B"), and a real lot that happens to name a
  case still reads as one ("Lot de 5 Protections PVC Clear Case").

Language is read from the ~7 encodings shops actually use (bracketed codes, words
including the feminine/plural forms, VF/VO, flag emoji — including the wrong 🇨🇵, which
several shops use for French — and the collection name). Short codes are matched
**case-sensitively**: lowercase "en"/"vo" are ordinary French words, and `DE` appears 86
times in the corpus as the French preposition, never as German. Conversely `KO` **is** a
tag — play-in labels its Korean stock "Pokémon KO" and declares no `language_hint`, so
without it 26 titles default to French and a Korean 30-booster display prices the French
36-booster one. An untagged title stores `NULL`, deliberately: the default belongs in `history.effective`, where it is still
distinguishable from a tag a shop actually wrote.

`record_run` classifies on insert, on a title change, or when `classify.CLASSIFIER_VERSION`
is stale — bumping that constant is how a rule fix reaches rows already recorded, one site
per run. A `game` or `category` change deliberately does **not** re-derive (shops re-shelve
constantly and it almost never moves the answer); `--reclassify` is the fix when it does. **Migration 2 is the first non-idempotent step in the history ladder** (SQLite has
no `ADD COLUMN IF NOT EXISTS`), which is exactly what `_migrate`'s re-read of
`user_version` under the write lock exists for; do not make those ALTERs "tolerant".

Measured on the live 11,237-row catalogue (2026-08-21): **44.9% high, 6.9% medium, 48.2%
low**. Known gaps, all of them NULL rather than wrong: the SL / XY / SM / JP-S families are
not seeded, and a JP set that reuses an international number is mis-mapped (`SV7 Stella
Miracle` reads as EV07 "Couronne Stellaire") — the one systematic *error* in the set index,
and the reason to keep the confidence column honest.

**The regional registry (2026-11-27).** Those families are now seeded: the JP Scarlet &
Violet, Sword & Shield and Mega sets, the Chinese `CSV*C` / `CBB*C` sets, Soleil et Lune
(with the English `SM*` as `code_aliases`) and XY — 96 entries, taking 3,476 rows from no
set to one (measured on a copy of the 26,947-row catalogue, 0 rows moved). Two encodings,
and the choice between them is the `SV11` rule again: a JP set that maps **1:1** onto one
international set is a `regional_codes.jp` spelling of it (`SV2a` → `EV03.5`, `M6a` →
`ME05.5`); a JP set that has **no** English set of its own (`SV3a`, every `S*`), or that is
one of a **pair folded into one** English set (`SV4K` + `SV4M` → EV04, `M1S` + `M1L` →
ME01), is its **own entry**, because aliasing both halves onto one code is exactly the
merge `SV11` was removed to prevent. The pre-existing standalone `M02`–`M06` entries were
kept rather than folded into `ME0x` — they already carried ~230 grouped JP rows, and
language keeps them apart from the international groups anyway. Known compromises: JP
`SM9`–`SM12` resolve through the English `SM*` aliases (~18 rows, the `SV7` class of
error), the CN entries carry codes but no names (the English names are retailer
translations), and `SV01S` / `SV01V` / `ST37` / `ST38` have no names because "violet ex"
sits inside "Écarlate et Violet ex" and "baroque works" is a Premium Card Collection line.

**A region-only set implies the language.** An entry may carry `"region": "jp"|"cn"|"kr"`
— this set is printed only in that language family — and a set reached through a
`regional_codes[lang]` spelling names that printing too. When the title carries **no**
language tag, either one gives the classification that language (so it counts as
*observed* at the grouping gate). An explicit tag always wins — Korean shops reuse JP
codes and tag "KO" — and a plain code, `code_alias` or international name implies
nothing, nor does a regional spelling dual-printed beside the international one
(`[SV3][EV03]`). `web/sets_editor.py` writes `region` only on the entries that have it, so
the file still round-trips byte for byte.

**A full booster box is a display.** `BOOSTER_BOX` resolves to `DISPLAY` when the title
spells no count, or a full-display count for the game — Pokémon 36 and 30 (JP), One Piece
24 and 20 (PRB), and 15/18/20 for Chinese Pokémon only. Any other count (10, 18 outside
CN, 72…), a retailer "sous sleeves/blister" repack, a lot or a case stays where it was.
Before this, 106 (game, set, language) combinations had one sealed display split across a
`display` group and a `booster_box` group; 246 listings moved, priced at a median 0.93×
their new peers.

**`MERCH` — not TCG product** (`docs/curation-plan.md` step 1): plush, figures, posters,
keyrings, mugs, stickers, puzzles. Decided by **reading order**, not by the enum's
precedence: the merch noun must come at or before every sealed-type keyword, so "Coffret
Poster …" is a coffret and "Poster Pikachu A2" is merch; a "… Collection" phrase and any
spelled-out booster count mean sealed product. Ungroupable on both routes. `ACCESSORY`
keeps meaning card-play gear (sleeves, binders, playmats). **The review queue no longer
shows `merch`, `accessory`, `single` or `is_lot` rows** — the scope is sealed product, and
a lot is a correct singleton, so none of them is a question a curator can answer.

**Working through the 7,830-row review queue** — the measured breakdown of what is
still unclassified, and the five-step plan for clearing it (a `MERCH` ban list, the
missing JP/CN set registry, per-site language defaults, the `coffret` split, and only
then a per-row LLM pass) is in **`docs/curation-plan.md`**. Its governing rule is worth
knowing before reaching for a model here: **an LLM should write rules, not rows** —
`--reclassify` never rewrites an `*_override`, so machine-written overrides are
permanent and route around every future classifier fix, whereas a registry entry or a
classify rule fixes the past *and* the future and is reverted by editing one line.

## Product lines (the things that belong to no expansion)

`scraper/products.py` + `data/products.json` are the **second registry**, for a family
`classify.py` structurally cannot reach: promos and named collections that ship on their
own. Three stacked failures, all verified live — One Piece's **Illustration Box** (74
listings, 20+ shops), its **Premium Card Collection** (105 listings, 25 shops), Pokémon's
**Collection Illustration Premiers Partenaires** (58 listings, 24 shops), none of them
grouped before:

1. **There is no set to point at.** `set_code` is correctly NULL, so the row is a
   singleton for ever.
2. **The ordinal *is* the identity.** Vol.1 and Vol.6 are different products at very
   different prices, and `(game, set_code, product_type, language)` has no slot for it.
3. **The type is not stable across shops.** The same Illustration Box Vol.7 is `coffret`
   at poke_geek, `other` at gamesavenue and `booster` at play-in — so a key containing
   `product_type` cannot survive one of these products even if the first two were fixed.

The module turns a title into a **`product_key`** — `OP-ILLUSTRATION-BOX#07`,
`OP-PREMIUM-CARD-COLLECTION#live-action-edition#02` — and the rules are `classify.py`'s,
one for one, because the ways the catalogue lies are the same ways:

- **Game-scoped, longest alias first, `_alias_is_safe` as the floor** — reused from
  `classify`, not re-derived. `"coffret illustration"` is One Piece's box *and* Pokémon's
  Amphinobi tin; only the game separates them. `"uta"` is three characters and is refused
  **at registry load**, loudly, rather than firing from unrelated titles.
- **A required part that is missing means no identity.** The `SV11` precedent: outpost's
  "Premium Card Collection - Best Selection - EN" genuinely does not say which volume, and
  guessing merges a 30 € Vol.1 into a 90 € Vol.6.
- **Two lines, two variants or two ordinals in one title ⇒ nothing.** The two-set-duopack
  precedent, resolved on span *disjointness* so a nested alias ("live action" inside "live
  action edition") is the longest-first winner rather than a conflict. destocktcg's "Lot
  Illustration Box Vol.5 & Vol.6" and displayz's "TRIO Coffrets ... série 1 + série 2 +
  série 3" both yield nothing.
- **There is deliberately no default variant.** "Premium Card Collection VOL5" is almost
  certainly Best Selection Vol.5 — and "Premium Card Collection Base Shop Limited Vol.01"
  spells its volume the same way and is a different product. Four listings stay singletons
  instead of one of them landing in the wrong group.
- **An ordinal is `required` or it is not in the key — there is no `optional`.** It reads
  like the tolerant setting and is the opposite: a volume present in the key when a shop
  spells it out and absent when the next shop does not is *one SKU in two groups*.
  `leader-collection` was declared that way and split three listings of one product across
  `…#leader-collection` (shop-tcg, snooop) and `…#leader-collection#01` (japondemande), so
  the price board answered a different number depending on which half you landed on. Either
  the volume is identity — in which case a title omitting it has not named the product and
  must stay a singleton — or it is not, and does not belong in the key at all.
- **A bare number after the line name (`Illustration Box 03`) is opt-in per line**
  (`"bare_ordinal": true`), because it is the loosest rule in the file: safe for a line
  whose name is followed by its volume, a trap for one whose name is followed by its
  contents.
- **A line may declare its type** (`"type": "tin"` on `OP-TIN-PACK-SET`, `"display"` on
  `PKM-DISPLAY-GEM-PACK`). On the line route a row whose effective type equals the declared
  one is admitted even though that type is in `_LINE_UNGROUPABLE_TYPES`; every other refused
  type (a `single` or a `tripack` on that line) stays refused, and a line without `type` is
  unchanged. The type is a *gate*, not identity — the key does not change shape — and
  `canonical_key` reads it from the `LineIndex` its callers already hold. Measured +74
  grouped, 0 lost, 0 moved; applied by `--remap`, no `CLASSIFIER_VERSION` bump.
- **One product, one line.** The Devil Fruit Collection was once declared three times
  (singular, plural, a "df" suffix), so each volume sat in two groups. Before adding a line,
  check that the product is not already a line under another spelling; add the spelling as
  an alias instead.

Versioning is folded into **`classify.CLASSIFIER_VERSION`** — same title, same trigger,
same row, same stamp — so a rule change in `products.py` bumps *that* constant. Two
counters over one trigger can only drift into a half-stale row. Edit the registry, then
`.venv/bin/python -m scraper.history --reclassify --remap`.

## Canonical products (the same thing, at 55 shops)

A `products` row is one **listing** — that display, at ultrajeux, at 219,90 €. A
`canonical_products` row (schema v3) is the **product** itself, so "what does this display
cost across all 55 shops?" is one join. The identity key is exactly
**`(game, set_code, product_type, language)`**, `UNIQUE` in the table, and deliberately
carries **no pack count**: `half_display` / `case` / `booster_box` are already distinct
types, and the count is the least reliable field the classifier derives, so adding it only
splits one product in two the moment a shop omits the number.

**Auto-grouping is timid, and that is the design.** A listing joins a group only when all
four fields are confidently known: a real `set_code`, a type outside
`_UNGROUPABLE_TYPES` (`single`, `accessory`, `merch`, `other`, `coffret` and its six kinds,
`case` — see the residue notes below for why the box types are there), `is_lot = 0`, and a language that was **observed**
rather than assumed (`effective`'s low-confidence "French by default" is refused here —
that is what the confidence rung is *for*). Everything else stays a singleton for the
Phase 5 review queue. The asymmetry justifies it: a missing group costs a human one click,
a wrong group silently corrupts every price comparison that touches it and nobody ever
finds out. On the live catalogue that is 3,481 of 11,256 rows grouped into 732 populated
canonical products, 511 of which span more than one shop; of the 7,775 singletons, 5,415
simply have no set code. (`--remap` reports 754 rows in `canonical_products`: it never
deletes a group whose members all left, the same way `merge` tombstones rather than
deletes, so 22 emptied by the `case` exclusion are still on the table.)
Grouping keys off `history.effective(row)`, never the raw derived columns, so a
human's `*_override` moves the product instead of being ignored.

**The second identity route (schema v4): `product_key`.** When `scraper/products.py`
recognised the title, the registry has named the SKU outright — which volume of which
line — and that **outranks** anything the set index found. `set_code` and `product_type`
go NULL in the canonical row and the key becomes `(game, NULL, NULL, language,
product_key)`, so the unstable `coffret`/`other`/`booster` typing stops mattering. Both
routes share one table behind a **`COALESCE` expression UNIQUE index** — a plain
five-column constraint would not work, because NULL is distinct from NULL in a SQLite
index and the same line would be re-inserted on every run.

Precedence matters and is the point: destocktcg tags its "Premiers Partenaires -
Collection Illustration - Série 1" coffret `[ME01] [ME02]`, which are the expansions of
the *boosters inside it*; keyed on that code the coffret joins the ME01 display's price
board. The rest of the gate is unchanged — `is_lot = 1` still refuses, the language must
still have been **observed**, a `canonical_locked` row is still never overruled, and
grouping still reads `effective()`. What differs is the type list: `_LINE_UNGROUPABLE_TYPES`
refuses only the types that name a **different physical object** (`tripack`, `display`,
`etb`, `blister`, `case`, `single`, `accessory`, …) and lets `coffret` / `other` /
`booster` / `deck` through, because those four are what the *same* listing is typed as at
different shops. fantasysphere's "Tri-Pack - 3 Boosters - Collection Illustration Premiers
Partenaires - Série 1" is 12 € against the coffret's 35 € and is what that list exists for.

Measured on the live catalogue (2026-08-25): **+161 listings grouped** (3,489 → 3,650)
into **38 line canonical products, 31 of them at more than one shop**, and **no
previously-grouped row changed group**. Dispersion over the new groups: median **1.72×**,
p90 **2.83×**, max **4.51×**, none above 10× — the tail is price spread on sold-out
collectables (konobacards at 180 € for a 25th Edition three other shops list at 40-59 €),
not identity. Two known soft spots: `#live-action-edition#02` pools the Baroque Works and
Straw Hat Crew editions (1.03× — invisible in price, genuinely two SKUs), and
`#one-piece-day-25` carries a poke_geek listing whose title leads with a promo card. Both
are why a line row stays in the review queue rather than being retired by being grouped —
see below.

**Migration 4 rebuilds `canonical_products`** to widen that key, which means dropping a
table `products` has a foreign key into — so `history.connect` now enables
`PRAGMA foreign_keys` **after** the migration ladder rather than before it (the pragma is
a no-op inside the transaction the ladder runs in). Verified on a copy of the live
database: row counts, tombstones, `canonical_locked` and every `*_override` preserved,
`foreign_key_check` and `integrity_check` clean.

**Machine-written curation carries provenance (schema v6).** `curation_provenance` holds
one live machine claim per `(product, field)`: the value written, the value it replaced,
the `source` and the `batch`. Pass `provenance=history.Provenance(source, batch)` to
`set_overrides` / `attach_canonical` for any write a model proposed; a normal human write,
attach or merge on that field deletes the claim, because the human now owns it.
`python -m scraper.history --revert-batch NAME` restores `previous` only where the field
still holds the machine value (a later human write wins), deletes the batch's claims and
remaps; `--provenance-report` counts live claims per batch. This is what makes
`docs/curation-plan.md` step 5 reversible — without it a machine override is permanent,
since `--reclassify` never touches an `*_override`. No machine write goes through these
functions without `provenance=`.

**Merging is data, not schema.** `history.merge(conn, keep, drop)` repoints the dropped
group's members, **locks** them (`canonical_locked`), and *tombstones* the dropped row via
`merged_into` rather than deleting it. Every read goes through `resolve_canonical`, which
follows the chain, so a stale id and a listing that arrives tomorrow carrying the dropped
key both land on the keeper. **Observations never move** — they hang off the immutable
`(site, site_product_id)` — so a merge rewrites no history and is undone by clearing
`merged_into` and the locks. `.venv/bin/python -m scraper.history --remap` regroups
everything (idempotent), and is what to run after `--reclassify` or a batch of overrides;
it never overrules a locked row.

The audit that keeps this honest is **price dispersion**: for every multi-shop group,
max/min of the latest `price_eur`. A group of genuinely identical products has a modest
spread, so the tail is where the bad merges are. Live: median 1.8×, p90 5.2×, and 20 of
508 priced multi-shop groups above 10×. What is left in that tail is worth knowing before
trusting a number off this table — none of it is the grouping key being wrong:

- **`coffret` is not auto-grouped** — it is in `_UNGROUPABLE_TYPES` alongside `single`,
  `accessory` and `other`, and for a sharper reason than they are. Those three are the
  classifier saying "unclassified"; `coffret` is classified and still not a SKU. It is
  French for "box", so one set's whole gift-box shelf lands on it: `ME02.5 coffret [FR]`
  pooled 43 listings across 15 shops that were at least five different products (a 13,90 €
  mini-tin Pokébox, four ~30 € character coffrets, a 32,90 € sticker collection, a 49,90 €
  Pin's Deluxe, a 94,90 € Premium Poster Collection, a 126 € pack of three). Unlike `etb`
  or `display`, whose spread is *price*, a coffret group's spread is **identity** — a
  cheapest-price board would answer "ME02.5 coffret = 13,90 €" to someone looking at the
  94,90 € item. Only 4 of 24 coffret groups were trustworthy (median spread 3.43×, 83% at
  or above 2×), so all 318 of those rows go to the Phase 5 review queue instead: a missing
  group costs a human one click, a wrong one corrupts every comparison silently.
  Re-admitting `coffret` needs `COFFRET` **split into finer types** (mini-tin / pokébox /
  premium collection) in a later phase, not a finer key.
  **The split (classifier v8, 2026-11-27).** `coffret` is now the residual of six kinds —
  `poster_collection`, `pokebox`, `premium_collection`, `pin_collection`,
  `illustration_collection`, `ex_box` (`classify.COFFRET_FAMILY`; precedence in
  `ProductType`: below ETB / CASE / UPC / DISPLAY / the packs, above `coffret`). Measured
  against a 500-title gold set labelled independently: precision 99–100% for pokébox,
  premium, poster and pin's, 94% illustration, 91% ex box (its misses are multi-box lots
  `_is_lot` does not flag, not wrong kinds). Mini tins and tin-shaped Pokébox stay `coffret`;
  Ultra Premium stays `upc`; One Piece "Premium Card Collection" is deliberately not matched
  (the line route owns it, and One Piece never gets the kind). **The split answers "what
  kind of box", not "which box"**, so **no kind groups on the set route**: each set has
  several SKUs of every kind — a Pokébox per character (p90 6.8×), an ex box per Pokémon
  (max 8×), premium collections from 115 € to 399 €, a poster collection per Méga.
  `poster_collection` *passed* the spread audit (median 1.74×, max 2.29×) and was still
  refused at review: ME02.5's Lucario and Gardevoir posters are not priced alike (74,99 vs
  79,99 € at one shop), the group also caught the pair sold together and a multi-product
  "Pack – 1 Coffret Poster + …", and "Prix mini" filters on orderability, so one character
  selling out makes the board quote the other. **A spread that passes is necessary, not
  sufficient.** Grouping these is the line registry's job; every kind stays admissible on
  the **line** route exactly as `coffret` was. `discovery._noise()` skips the family's values, since
  "illustration", "premium", "pin" and "ex" are words product lines are built from.
  Still `coffret`: binder and sticker collections, mystery boxes, tournament boxes.
- **`case` is not auto-grouped either**, and it is the same failure one shelf up. A case is
  a carton *of something*, and the type records the carton while the key says nothing about
  the contents — so `ME05 case [FR]` is a shelf, not a SKU. It pooled 5 listings across 3
  shops that are at least four different products: 168,00 € of 24 blisters, 264,00 € of 12
  tripacks, cartons of ETBs at 649,99 € and 799,90 €, and 1 229,99 € of displays. That
  7,3× spread is **identity**, not price, so a cheapest-price board answered "ME05 case =
  168 €" to someone looking at the carton of displays. It was the only case group to reach
  a third shop, and the one other multi-shop group (`One Piece PRB02 case [JP]`, 1,2×)
  prices a carton of 20 displays against a carton of 12 — even the *narrow* case group is
  two products, which is why the exclusion is the whole type and not a dispersion cutoff.
  All 151 case rows go to the Phase 5 queue (28 of them were grouped before). Re-admitting
  `case` needs the **contents in the key** — a case *of displays* is not a case *of ETBs* —
  not a looser gate.
- **Wholesale multi-packs the classifier does not recognise** ("Pack de 12 Tripacks",
  "Boite 24 blisters", "Lot de 5 Mini Tins"). Making `pack/boîte/lot de N <container>`
  read as a `case` was tried and **rejected**: it cannot tell a case of twelve identical
  tripacks from a lot of five assorted mini tins, and it would have merged those two under
  one key.
- **Shop-side title defects** — a pre-order deposit priced at 25 € beside the same shop's
  349 € listing, a case titled as the unit it contains. Nothing in the title to key on.

