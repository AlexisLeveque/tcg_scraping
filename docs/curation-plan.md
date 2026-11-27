# Curating the residue — the plan for the 7,830 unclassified listings

> **Status, 2026-11-27** (catalogue now 26,947 listings). Step 1 (`MERCH`, and the queue
> no longer shows merch / accessory / single / lot rows) and step 2 (the JP, CN, Sun & Moon
> and XY registry, 96 entries) have landed, together with two rules this plan did not
> foresee: a region-only set code implies the language — which replaces most of step 3's
> per-site defaults, since no shop but two cleared the ≥95% bar — and a full booster box
> reads as a display. Step 5's precondition, provenance for machine-written curation, is
> schema v6 (`curation_provenance`, `--revert-batch`). Measured on a copy: grouped 7,276 →
> 9,182, review queue 13,560 → 11,342 (same predicate both sides), dispersion median
> 2.15× → 2.22×, p90 6.88× → 6.67×. The numbers below are the August measurement.
>
> **Later the same day:** step 4 landed too — `coffret` split into six kinds (classifier
> v8). None of them groups on the set route — every kind has several SKUs per set
> (`poster_collection` passed the spread audit and was still refused at review) — so they
> belong to the line registry; what the split buys is honest types on the boards, the queue
> and the line route (see
> `.claude/rules/classification.md`, the `coffret` residue note). Step 5 ran on the 1,492
> rows that lacked only a set code: Haiku proposed, Sonnet audited, 86 written as batch
> `llm-setcode-2026-11-27` (`--revert-batch` undoes it). A second registry round added
> Black & White (NB02–NB10), XY Générations and the Chinese Collect 151 volumes. Live after
> both: grouped ≈ 9,980 of 26,980; dispersion median 2.03×, p90 6.23×.

Measured on the live catalogue, **2026-08-27**: 11,342 listings, 3,738 grouped into
canonical products, **7,604 ungrouped** and **7,830 rows in the `/admin/verifier`
queue** (a row can be queued for a reason other than being ungrouped — see
`ligne_auto`).

The site is built and the record is being kept. What is missing is the *curation*:
getting each listing onto the right product so a price board answers a real
question. Doing that by hand is ~7,800 clicks. This is the plan for doing it with
an LLM instead, and — more to the point — for doing most of it **without** one.

## The rule that shapes everything: an LLM writes rules, not rows

The obvious design is to hand every queued title to a model and write its answer
into the four `*_override` columns. That is the wrong default, for a reason that is
structural rather than a matter of accuracy:

**`--reclassify` never rewrites an override.** That is deliberate and load-bearing —
it is what makes the classifier safe to improve over a curated database. But it
means 7,000 machine-written overrides are *permanent*. Every future classifier fix
routes around them. A prompt regression discovered in November corrupts rows written
in August, and nothing in the pipeline will ever revisit them.

A registry entry or a classifier rule has the opposite shape. It fixes the rows that
exist, it fixes every listing that arrives next month for free, it is reviewable as a
diff, and it is reverted by editing one line of JSON.

So the order of preference, strongest first:

1. a **deterministic rule** in `classify.py` (fixes the class, forever);
2. a **registry entry** in `data/sets.json` / `data/products.json` (same, and
   editable from `/admin/sets` and `/admin/lignes` without a deploy);
3. a **site-level default** (one decision, hundreds of rows);
4. a **per-row override** — the last resort, for the genuine residue.

The LLM's highest-value job is at levels 1 and 2, where it proposes *rules a human
approves*. Level 4 is where it is least useful and most dangerous.

## Where the queue actually is

By first refusal, in `canonical_key`'s own check order (`is_lot` → language → route
→ set → type), which is what the `motif` chips report:

| motif | rows | meaning |
|---|---:|---|
| `langue_supposee` | 3,550 | language was never observed; the "French by default" fallback is refused at the gate |
| `sans_code` | 3,033 | no set code, from the classifier or a human |
| `ingroupable` | 763 | type is in `_UNGROUPABLE_TYPES` (`coffret`, `case`, `other`, `single`, `accessory`) |
| `lot` | 258 | two different products in one listing |
| `ligne_auto` | 226 | grouped by the line registry, awaiting a human's confirmation |

Because the motif is only the *first* refusal, it understates the work. The true
blocker cross-tab over the 7,604 ungrouped rows:

```
1517  set
1061  language only
 809  set + type=coffret
 622  language + set + type=accessory
 492  language + set
 400  language + set + type=other
 376  language + set + type=coffret
 334  set + type=other
 327  set + type=single
 312  type=coffret
 258  lot
```

By type, the ungrouped residue is **1,754 `coffret`**, 1,016 `other`, 850
`accessory`, 669 `display`, 571 `single`, 563 `deck`, 266 `tin`, 263 `etb`.

One measurement that settles a design question before it is asked: the residue has
**6,091 distinct normalised titles across 6,183 rows**. Titles do not repeat across
shops — every shop writes its own. There is no dedup lever here; a pass is a pass
over every row.

And the whole residue is **~106k tokens of titles**. A full LLM pass costs cents.
**Money is not the constraint on this project — sticky wrong overrides are.**
Optimise for abstention and reversibility, never for tokens.

---

## Step 1 — the ban list: a `MERCH` type (−2,144 rows, no LLM)

A large part of the queue is not a TCG product at all and never will be curated:
sleeves, playmats, portfolios, binders, deck boxes, keyrings, plushes, Funko Pops,
Re-Ment figures, mugs, graded singles. Asking a human — or a model — to assign a set
code to a Pikachu keyring is pure waste.

Measured yield of banning type `accessory` + `single`, plus `is_lot`, plus a
head-noun keyword list: **2,144 of 7,604 rows (28%)**, leaving 5,460.

Three rules make this safe:

- **Match the head noun, not a substring.** This is the project's existing
  "match tokens, not substrings" guardrail, and a naive whole-title ban fires on real
  sealed products: `Coffret Poster Évolutions Prismatiques EV8.5` (banned by
  "poster"), `Coffret Collection Classeur — Foudre Noire [SV10.5 - EV10.5]` (banned
  by "classeur"). `Coffret poster` is a coffret; `Poster Pikachu A2` is a poster.
  A whole-title keyword sweep banned **514 rows beyond the type ban**, and a visible
  fraction of them were real products.
- **Banned means a new `ProductType.MERCH`, not a deletion and not an override.**
  It is a classifier answer like any other: derived, re-derivable, in
  `_UNGROUPABLE_TYPES`, and excluded from the review-queue predicate. The rows keep
  being scraped, keep alerting, keep their price history. They simply stop asking a
  human for a set code. Writing this as `product_type_override` instead would make
  it permanent and would be a lie about who decided it.
- **`is_lot` rows are already correct.** A bundle of two different products is
  nobody's comparable SKU and `canonical_key` already refuses it — those 258 rows
  are *supposed* to be singletons. The only change needed is to stop showing them in
  a queue that implies a human can fix them. (This is the "bundles stay alone" rule,
  and it is already implemented; it just leaks into the screen.)

Deliverable: `ProductType.MERCH` + head-noun rules in `classify.py`, a
`CLASSIFIER_VERSION` bump, the queue predicate excluding `MERCH` and `is_lot`, tests
over the fixtures that already exist. No LLM involved.

## Step 2 — mine the missing set registry (~300 rows for ~25 JSON lines)

`sans_code` is 3,033 rows, and a chunk of them carry a set code the registry simply
has not been taught. Mining the code-shaped tokens in unattributed titles returns
almost exactly the gap CLAUDE.md already records as known:

```
32 SV8A   27 SV2A   27 SV9A   22 SV6A   19 SV5M   18 SV4M
17 SV5K   17 SV4K   14 SV2P   14 SV7A   14 SV1V   13 SV5A   12 SV4A   10 SV2D
22 CSV9.5C   14 CBB5C   14 CBB1C   12 CSV10C     (Chinese families)
14 TS1   11 DF3   10 LD1                          (One Piece)
```

Noise to skip, and the reason a human approves the list rather than a script
applying it: `PSA10`/`PSA9` are grading labels, `DE30`/`DE2`/`DE6`/`DE15` are the
French preposition followed by a number, `PACK2` is packaging. This is the same
false-positive family `classify.py` already guards against with case-sensitive short
codes.

This is the **highest leverage per line of work in the whole project**: roughly 25
registry entries fix ~300 existing rows and every future listing of those sets.

Two cautions carried over from the existing design notes:

- **An alias that cannot name one set is not an alias.** `EV10.5` appears bare in 45
  titles, and `SV11` covers both Black Bolt (`EV10.5B`) and White Flare (`EV10.5W`).
  Those stay unattributed on purpose. A model asked to "resolve" them will happily
  pick one.
- **A JP set that reuses an international number is the one systematic error in the
  index** (`SV7 Stella Miracle` reading as EV07 "Couronne Stellaire"). Seeding the JP
  families is exactly the operation that could widen that error, so each entry needs
  its `regional_codes` right, not just its code.

Route: LLM proposes the list from the mined tokens plus sample titles → human
approves → entered through `/admin/sets` (which validates with the classifier's own
`_normalise_registry_code` / `_alias_is_safe` and writes a byte-identical one-hunk
diff) → "Reclassifier maintenant" → commit `data/sets.json` by hand.

## Step 3 — per-site language defaults (~1,150 rows), and why not "French"

Language is the largest single motif (3,550) and 1,061 rows are blocked on it *and
nothing else* — they have a set, a groupable type, and no lot flag. Resolving
language alone groups them.

The tempting fix — default untagged titles to French, since most shops are French —
is **wrong, and wrong precisely where the volume is**. Per-site, untagged count
against the mix of languages that *were* tagged:

| site | untagged | observed mix | safe default? |
|---|---:|---|---|
| `masterset` | 425 | cn 72 / jp 65 / fr 61 / en 60 | **no** — genuinely mixed |
| `dracaugames` | 304 | fr 33 / en 7 / jp 1 | yes → `fr` |
| `eldartcg` | 255 | fr 75 / jp 63 / cn 30 / en 19 | **no** |
| `parkage` | 250 | 1 tagged, and it is `jp` | **no** — and not `fr` |
| `konobacards` | 230 | jp 59 / fr 42 / en 20 / cn 14 | **no** |
| `japondemande` | 208 | **zero tagged** — a Japan importer | **no** — and not `fr` |
| `catscollectibles` | 206 | cn 29 / jp 20 / en 3 | **no** |
| `tradingcardsxxx` | 177 | 2 tagged, both `en` | **no** |
| `pokemonshop` | 166 | fr 17 / cn 1 / en 1 | yes → `fr` |
| `monpokestore` | 81 | fr 200 / en 5 / jp 5 / cn 1 | yes → `fr` |

This is the failure `canonical_key` refuses low-confidence language *for*: pricing an
untagged Japanese 30-booster display against a French 36-booster one. A blanket
French default would have done it at `japondemande` and `parkage` at scale.

So the rule is a **per-site default only where the observed mix is ≥95% one
language**, declared as data (a `language_hint` on the scraper, or a site table read
by `effective`) and reported at `high` confidence because it is an observation about
the shop, not an assumption about the catalogue. The mixed shops — `masterset`,
`eldartcg`, `konobacards`, `poke_geek`, `vegastore` — get nothing here and fall to
step 5.

`japondemande` and `parkage` deserve a look before defaulting them to `jp`: zero and
one tagged rows is not a sample, it is an absence, and the answer may be that the
scrapers should be reading a language the listings do carry.

## Step 4 — split `coffret` (~1,566 rows)

`coffret` is French for "box", so it is a shelf label and not a SKU — one set's
entire gift-box range lands on it. That is why it is in `_UNGROUPABLE_TYPES`, and
CLAUDE.md already names the precondition for re-admitting it: **split `COFFRET` into
finer types**, not loosen the key.

The residue makes the split look tractable. A sample of the bucket:

```
Coffret – EB3.5 La Voie du Maître – Coffret Pin's : Ludester
Coffret Pochette Évolutions Prismatiques EV8.5 : Français
Pokémon - Pokébox Mai 2024 Boite Choc Paradoxe : Serpente-Eau ex
[SCELLE] Pokebox Flamigator [FR]
Coffret Collector Pokémon – Dracaufeu VMAX (Battle Set Gift Box – Édition Chinoise)
Mystery Box Édition Limitée – S12 Paradigm Trigger – Épée et Bouclier – Japonais
Valisette | Pokémon | Collection Noël 2022 | Arceus | 🇫🇷
Coffret Collection Illustration EV06.5 Fable Nébuleuse "Scalpereur"
```

Candidate types, to be settled by the taxonomy pass rather than guessed here:
`pokebox`, `coffret_collector`, `coffret_poster`, `coffret_pins`, `mini_tin`,
`valisette`, `mystery_box`, `collection_illustration`.

This is a **taxonomy decision made once**, not 1,566 decisions: the LLM proposes the
split from ~200 sampled titles, a human approves the type list and its token rules,
and the rules go into `classify.py` as ordinary whole-token matching in enum
precedence order. Only then can the new types leave `_UNGROUPABLE_TYPES` — and they
should be re-admitted **one at a time**, each verified against the price-dispersion
audit (max/min of latest `price_eur` over multi-shop groups) before the next. A
coffret group's spread is *identity*, not price; that audit is how a bad split is
caught before it silently answers "ME02.5 coffret = 13,90 €" to someone looking at a
94,90 € item.

`case` (152 rows) is the same shape one shelf up and is **out of scope here**:
re-admitting it needs the *contents* in the key (a case of displays is not a case of
ETBs), which is a change to `canonical_key`, not to the type list.

## Step 5 — the per-row LLM pass, on what is left

After steps 1–4, the expected residue is roughly **1,500–2,500 rows**: mixed-language
shops, genuinely unattributable titles, `other`, and one-off products.

Design, and every clause here is a failure mode being pre-empted:

- **Batch 50 titles per request**, with the site name and the shop's URL slug
  alongside the title — the shop is real evidence about language and product class.
- **The set registry goes in a cached prompt prefix.** It is static across the whole
  run, so it is written once and re-read from cache for every batch.
- **Constrain the output to the registry.** The model picks a `set_code` from the
  enumerated list or returns `null`. It may never emit a code that is not in
  `data/sets.json` — a code the registry has not seen is a *registry* proposal
  (step 2), not a row answer.
- **Abstention must be the cheap option.** `{"set_code": null, "confidence": "low"}`
  has to be an unremarkable answer, not a failure. The asymmetry the whole project is
  built on applies here too: a missing group costs a human one click; a wrong group
  silently corrupts every comparison that touches it and nobody ever finds out.
- **Haiku 4.5 for the bulk**, escalating only low-confidence rows to a larger model.
  The task is lookup-and-match against a supplied registry, not reasoning.
- **Write through `history.set_overrides`**, never inline SQL — the same rule
  `/admin` follows, so the invariants stay unit-testable without HTTP.
- **Record provenance.** Machine-written overrides need to be distinguishable from
  human ones (a `curated_by` column, or a side table keyed on product id), so a bad
  prompt is revertible with one `UPDATE` instead of being indistinguishable from the
  owner's own work forever. Without this, step 5 is irreversible — which is the one
  outcome that would make it not worth running.
- **Sample-audit before committing the batch**: 50 rows read by hand, and the
  price-dispersion audit re-run over the groups the pass touched.

## Order of work, and why this order

1. **`MERCH` + head-noun ban list** — −2,144 rows, pure `classify.py`, zero risk to
   any existing grouping, no LLM. Do it first because it shrinks every later step.
2. **Missing set registry** — ~300 rows for ~25 JSON lines, and it is self-healing.
3. **Per-site language defaults** — ~1,150 rows for a table of shop facts.
4. **`coffret` split** — the biggest single bucket, and the one that needs a human to
   approve a taxonomy before any code is written.
5. **Per-row LLM pass** — only on what survives, and only once provenance exists.

Steps 1–4 are ordinary classifier work and land as separate PRs through the standard
loop. Step 5 is the only one that needs new plumbing.

Each step is verified the same way: `--reclassify --remap` (idempotent), then the
grouped/ungrouped counts, then **price dispersion over multi-shop groups** — median,
p90, and the count above 10×. A step that groups more rows and widens the tail has
made the site worse, and that is the only number that says so.
