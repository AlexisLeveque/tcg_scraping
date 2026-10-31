# Status / transparency channel

`scraper/status.py` maintains **one Discord channel with exactly two messages**, edited in
place forever (never re-posted), answering "what is being scraped, and what am I looking
for?" without reading a log:

1. **Site status** — every registered scraper: 🟢 healthy (products seen/tracked, last run)
   / 🔒 closed by its own owner (closed-since) / 🔴 failing (consecutive-failure count,
   failing-since, the error) / ⚫ disabled.
   Fed by `runner.RunResult.reports` (`SiteReport` per site) — the runner already computed
   these counts for its log line — and `RunResult.closed`, the sites that raised
   `SiteClosed`. Those stay out of `reports` (no timing, never an alarm) but must still reach the
   board: a closure proves the site answers, and without it a failure just before the
   closure would stay red until the shop reopened (hakucards, October 2026). A closed site
   counts as operational, and any real report replaces its entry, ending the closure.
2. **Tracked keywords** — `KEYWORDS`, `EXCLUDE_KEYWORDS`, and the watchlist rules, plus the
   how-to for editing them. It also renders the **type-based deal rules**
   (`DEAL_ALERT_RULES`) with each cap's **per-booster equivalent**, and the 🔥
   `GREAT_DEAL_THRESHOLD` — the two gates use different criteria (an absolute cap per type
   vs. a price per booster), so showing them side by side is what makes a near-miss
   explicable without reading `config.py`.

## Adding keywords from Discord

Type a keyword into the channel; the next run (≤5 min) parses it, adds it to the watchlist,
re-renders message 2, and **deletes your message**, so the channel settles back to two.
Syntax (`scraper/control.py`): `dracaufeu ex` on its own, or with comma-separated options —
`max 65` / `<65`, `pokemon` / `one piece`, `fr`. Remove with a leading `-`. A message that
doesn't parse gets a ❌ and is **left in place** (a typo must stay visible); a repeated
option is an error too, which is what catches the decimal comma (`max 65,50` → use
`max 65.50`).

## Bot token, not a webhook

Unlike every other Discord integration here this needs a **bot token**, not a webhook: a
webhook is write-only and can neither read nor delete. `DISCORD_BOT_TOKEN` +
`DISCORD_STATUS_CHANNEL_ID` in `.env` (both unset ⇒ feature entirely off, zero API calls);
setup steps are in `.env.example` and `scraper/discord_bot.py`. Still no persistent process
— it's a few REST calls inside the existing cron run.

Keywords are written straight back to **`watchlist.json`**, which is deliberately **not
tracked in git**: it is live data owned by the box running the scraper, edited from Discord
between deploys, so tracking it would mean a conflict on every `git pull`.
`watchlist.example.json` documents the shape for a fresh checkout.

## First sync is a no-op on purpose

With no cursor yet, the initial fetch returns whatever history the channel already had;
executing that as commands would delete the owner's messages and turn each line into a
keyword. So the first run adopts the channel as-is (records where it came in, acts on
nothing) and only handles what is typed afterwards. The cursor advances even when a delete
fails, so a bot missing *Manage Messages* still can't replay old commands.

## Cost

At 288 runs/day this is one read per run and **zero writes in steady state**: relative times
use Discord's client-rendered `<t:epoch:R>` markup, so a healthy site renders identical text
run to run and the embed is only PATCHed when it actually changed.

This is the always-on counterpart to `scraper/alarm.py` (which stays quiet until something
breaks) — the two are complementary, not redundant.
