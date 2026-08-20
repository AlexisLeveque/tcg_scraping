# Curated deal channels & watchlist

Separate from the generic per-booster flag ("Deal detection" in `CLAUDE.md`), two extra
Discord channels (one per game,
`DISCORD_WEBHOOK_POKEMON_DEALS` / `DISCORD_WEBHOOK_ONE_PIECE_DEALS`) surface only the products
the owner actively wants to buy. A product is routed there — **in addition** to its normal
per-game channel — when it is orderable (preorder / in stock), is **not** an implausible
deal (per-booster below the floor — see above), and qualifies via **either** of:

- **Type rules** (`scraper/deal_alert.py`, `config.DEAL_ALERT_RULES`): the type-based,
  French-only shortlist (display / etb / upc / booster6 / duopack) under per-game target
  prices, with a booster-count fallback. Unchanged, code-driven.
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

A request per product also means many more chances to fail, so two guards come with it.
Each send is wrapped individually: the runner catches notifier exceptions per *notifier*,
so an unguarded loop would let the first failure drop every product still queued behind
it — now one failure costs one product, logged, and the batch continues. And a **short**
429 (`retry_after`, or the `Retry-After` header when a Cloudflare edge answers with HTML
instead of Discord's JSON) is slept off once and retried. A 429 longer than
`MAX_RETRY_AFTER` (5s) is **not** retried at all: sleeping less than we were asked earns
a second 429 for certain, so the retry buys nothing and costs the wait — the next cron
run is the real retry.

**Language.** "Is this French?" is `filters.is_french_product`. French retailers list French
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
