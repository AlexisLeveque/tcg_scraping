# Curated deal channels & watchlist

Separate from the generic per-booster flag ("Deal detection" in `CLAUDE.md`), two extra
Discord channels (one per game,
`DISCORD_WEBHOOK_POKEMON_DEALS` / `DISCORD_WEBHOOK_ONE_PIECE_DEALS`) surface only the products
the owner actively wants to buy. A product is routed there — **in addition** to its normal
per-game channel — when it is orderable (preorder / in stock), is **not** an implausible
deal (per-booster below the floor — see above), and qualifies via **either** of:

- **Type rules** (`scraper/deal_alert.py`, `config.DEAL_ALERT_RULES`): the type-based,
  French-only shortlist (display / etb / upc / booster6 / duopack) under per-game target
  prices, with a booster-count fallback. Code-driven. See *What a cap cannot decide* below
  for why the type half of a rule has to carry its own weight.
- **Watchlist** (`scraper/watchlist.py`, `watchlist.json`): specific one-off items **by name**.
  Add an item either from the Discord status channel (`docs/status-channel.md` — the usual
  way) or by
  editing `watchlist.json` directly; no code change either way. It is a JSON array of
  `{"keyword", "game"?, "max_price"?, "language"?}` objects and is **not tracked in git**
  (it is live data the box owns, and the status channel writes to it — see
  `watchlist.example.json` for the shape). `keyword`
  is an accent-insensitive substring of name+category; `game` optional (routes per game;
  omit = any); `max_price` optional cap (strict `<`, EUR/CHF 1:1; omit/`null` = any price);
  `language` optional (`"fr"` = French-only like the type rules; omit/`null` = any language, so
  US/JP imports qualify). A bad row is logged and skipped, never crashing the run.

**One message per product (deal channels only).** These two channels are the ones you
*react* to from a phone, so the push notification has to lead with the product name.
Discord shows a message's `content` in the push when there is one and falls back to the
embed title otherwise — so the `🔔 3 × Précommande ouverte` grouping header was putting
the event type on the lock screen. The deal notifiers set `per_product=True`
(`notify/discord.py`): one message per product, embed alone, **no content line**. The
embed title leads with the name, so that is what the push shows (verified live,
2026-08-05), and the channel gains no text duplicating the card right beneath it. The
per-game channels stay grouped — they are scanned rather than reacted to, and are far
too high-volume for a message each.

**Sent as each site finishes (deal and invitation channels only, since 2026-12-13).** The
runner used to call every notifier once, after the run's last site — and the shared Shopify
queue makes a run last ~5 min, so a deal a fast site found in its first seconds waited
that long for nothing. These channels now set `streaming=True`: the runner hands them each
site's events the moment that site completes (`runner._scrape_all`, collected with
`as_completed` on the calling thread, so sends stay serial). The per-game digests still go
out once at the end, which is why the same product can now reach the deal channel *before*
its grouped per-game card.

A request per product also means many more chances to fail, so two guards come with it.
Each send is wrapped individually: the runner catches notifier exceptions per *notifier*,
so an unguarded loop would let the first failure drop every product still queued behind
it — now one failure costs one product, logged, and the batch continues. And a **short**
429 (`retry_after`, or the `Retry-After` header when a Cloudflare edge answers with HTML
instead of Discord's JSON) is slept off once and retried. A 429 longer than
`MAX_RETRY_AFTER` (5s) is **not** retried at all: sleeping less than we were asked earns
a second 429 for certain, so the retry buys nothing and costs the wait — the next cron
run is the real retry.

## What a cap cannot decide

A rule is a broad type keyword plus a price cap calibrated for **one** product, so any
*different, cheaper* product carrying that keyword clears the cap automatically — being
cheaper is precisely what makes it not the thing you want, and the cap can never see it.
Measured over the listings **orderable on 2026-09-08** (the population this channel can
ever fire on): of the 96 Pokémon listings the type rules admitted, **51 were not the
product the rule was aiming at**, and every genuine French 36-booster display sat at
189,99–209,99 € — the top 10% of the 210 € cap, with every display false positive *below*
them. The stock-dependent slice is why two of the rules below are scoped by a set rather
than a threshold: a product that is out of stock today is exactly the one this channel
exists to catch tomorrow, so a rule must be checked against the whole corpus and not only
against what is buyable while it is being written.

So the type half has to carry its own weight. Seven rules do that, each one a failure the
live catalogue produced; together they took the 96 down to 45, removing 51 and adding
none, with One Piece unchanged at 8.

- **Type keywords match tokens, not substrings** (`deals.keyword_pattern`, shared with the
  pack-count table). "upc" sits inside "C(upc)anaille", which put a 0,50 € single card
  under the then-280 € Ultra Premium rule. The pattern anchors the front and leaves the back
  open, so the plural a shop's shelf uses ("Displays") still matches — konobacards' title
  names no type at all and is typed entirely by that shelf.
- **An ETB is a "Coffret Dresseur d'Élite", not any "dresseur".** The bare word also names
  the *Nécessaire / Kit du Dresseur* (the Trainer's Toolkit — a different product at
  37,99–44,90 €, which therefore clears the 65 € cap by construction), the "Deck du
  Dresseur", and at least one card ("Dresseurs d'Arène 158/195"). Of 391 Pokémon titles
  carrying "dresseur", 353 also say élite/ETB and **not one** of the remaining 38 is an
  ETB. Three spellings are listed, because the shops write all three: `normalize` keeps a
  straight apostrophe and drops a curly one outright, and several shops write no `d'` at
  all ("Coffret Dresseur Élite ME04 – Chaos Ascendant" — 7 live titles, two of which carry
  no "ETB" either and so had nothing else to match on).
  `classify.py` keeps the **bare** word on purpose: it describes rather than selects, so a
  Toolkit landing in `ETB` costs a review-queue row instead of an alert.
- **An accessory *after* the type word owns it too.** `_leads_with_accessory` reads French
  word order, where the product comes first; English inverts it ("Elite Trainer Box
  **Protection Acrylique**", "Présentoir **Acrylique** 4-Slots"), so a forward-only rule
  cannot see those at all and they qualified at ~25-30 €. Same shape and same fix as
  `classify._CASE_BACKWARD_RE`. Only the two words directly behind count, and the scan
  stops at a `+` or `(`: a display sold *with* a protector still qualifies, and "Display 24
  Boosters **Sleeved**" is a display whose boosters are sleeved, not a sleeve.
- **A display holds boosters.** "Display de 10 Mini Tins" is a display *of tins* — the type
  records the container while the cap prices its contents, which is the failure `classify`
  documents for its `case` type one shelf up. 17 of these were arriving at 129–200 €.
  Matched in either word order, since the shops write both; safe by measurement rather than
  construction, as of the 74 Pokémon titles pairing a display word with a tin word,
  **none** states 36 boosters.
- **…and a full display's worth of them.** A stated count that is not one a full display
  has is not that product: a half display ("Display de 18 boosters EV09", 119,90 €), a
  Chinese 10- or 15-booster display, a Japanese 30 — each cheaper *because it is less*.
  This is `_PARTIAL_QUALIFIERS` ("demi display") generalised to the shops that spell the
  fraction as a number. Only an explicit count is judged; most French displays state none.
  **`_FULL_DISPLAY` is a set per game, not a number, because "smaller" was never the
  test**: One Piece's Premium Booster displays (PRB-01, PRB-02) hold **20** and are the
  *dearer* per-booster SKU, not a fraction of the 24 — four French listings at
  119,99–159,90 €, squarely what this channel is for, and a single-number rule sent every
  one of them dark on its next restock. The 10-booster PRB is the Japanese edition and is
  still refused, for being an import rather than for being small. `tests/test_deal_alert.py`
  binds the set to the display counts in `config.DEAL_PACK_DEFAULTS` — the estimate must be
  *in* the set; the set may hold more, never fewer.
- **A freebie's count is not the display's own.** `pack_count` returns the first booster
  number anywhere in the text, so "Display ME03 Équilibre Parfait (+ 3 boosters offerts)"
  counted as 3 and a genuine 199,90 € display was refused for holding three boosters. Both
  the count and the accessory scan read `_before_bundle`, so they cannot disagree about
  where the product's own description ends. The marker is the **`+`** alone: a bare `(` is
  far more often the product's own spec ("Display (x10 Booster Packs) - csv9.5C",
  "Display Boosters Nuit Noire (36)"), so cutting there would blind the count check to
  exactly the numbers it exists to read, while every freebie in the corpus carries the `+`
  whether or not parentheses surround it.
- **The language test is taken at its stricter setting** — see below.

**Still getting through**, and worth knowing before trusting this channel: untagged
JP/CN imports whose title states no count and no language (7 live, all philibert — it
lists the same import twice, once as "Booster Japonais" and once as a bare "Display"),
a Spanish UPC in USD (neither language vocabulary knows "Spanish", and USD is judged 1:1),
and a Palworld display that royaltcg shelves under its "Pokémon" collection, so
`detect_game` reads the category and routes it here. The registry cannot help with the
first group as it stands: only **2 of 109** sets in `data/sets.json` carry
`regional_codes`, and the JP `SV*` family that *is* seeded is dual-printed by French shops
(`[SV9][EV09]` on a genuine French display), so keying on it would drop real products.

**Language.** "Is this French?" is `filters.is_french_product`, and these channels take it
at a stricter setting (`deal_alert._is_french`). The fleet-wide heuristic's tag vocabulary
is the narrower one — `EN|VO|ENG|JP|JAP|JPN|CN|CHN` plus the language words — so it knows
neither `KO`/`KR` (play-in tags its Korean stock "Pokémon … - KO") nor the flag emoji
several shops use instead of a word, and five 🇯🇵 displays and four Korean ones were
qualifying as French. `classify.extract_language` already reads all of those, so it is
layered on top rather than duplicated. Consulting the stricter of two vocabularies here is
the precedent the orderability gate already sets: the runner suppresses on
`models.is_unorderable` while these channels demand `models.is_orderable` — a curated buy
channel refuses what the general channel merely tolerates. An explicit `Product.language`
still wins, and an untagged title is still French.

French retailers list French
products untagged and only tag imports, so an untagged name defaults to French — but a
whole-catalogue import store (Jap'On Demande) tags nothing, and every product would read as
French. Such a site sets `language_hint = "jp"` on its scraper class (mirrors `game_hint`);
the runner copies it into `Product.language`, which wins over the name heuristic in both the
type rules and the watchlist, and drives the flag emoji in Discord embeds. `language` is
derived, not persisted — it stays out of `snapshot()`.

A watchlist keyword also **widens the tracking gate** in `runner.py` (`is_target(...) or
matched_watchlist(...)`), so an item named without "pokemon"/"one piece" is still followed —
scoped to the curated watchlist, so it can't drag in other games the way the broad type
keywords would.
