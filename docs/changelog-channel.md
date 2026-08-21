# Changelog channel

`.github/workflows/changelog.yml` posts a one-message summary of every push to `main` into
a dedicated Discord **changelog** channel, so what lands in the repo is visible without
watching git. This is separate from the scraper's product alerts:

- Alerts (`DISCORD_WEBHOOK_POKEMON` / `DISCORD_WEBHOOK_ONE_PIECE`) live in local `.env` on the cron box
  and are sent by the app at runtime.
- The changelog webhook is a **GitHub Actions repo secret** named `DISCORD_CHANGELOG_WEBHOOK`,
  sent by CI on push — never put it in `.env` or in source.

The workflow builds a linked bullet list of the pushed commits (first line each, merge
commits skipped) as a green Discord embed. If the secret is unset the job is a **no-op** —
it logs and exits 0, so it can never turn a build red.

## One-time setup

Only the repo owner can do this, since it needs a Discord webhook URL from the changelog
channel:

```bash
# 1. In Discord: changelog channel → Edit Channel → Integrations → Webhooks → New Webhook → Copy URL
# 2. Register it as the repo secret CI reads:
gh secret set DISCORD_CHANGELOG_WEBHOOK --repo AlexisLeveque/card_scraping
#    (paste the webhook URL when prompted)
```

After that, every push to `main` auto-posts. To disable, delete the secret
(`gh secret delete DISCORD_CHANGELOG_WEBHOOK`) — the job harmlessly no-ops again.

## Backfilling a missed post

GitHub sometimes creates **no workflow run at all** for a push to `main` — the whole event
is dropped, so *CI is missing for that commit too*, not just the changelog. It is silent by
construction: there is no failed run to look at, and nothing in the repo can prevent it (it
happened on 2026-07-19 to `38e5f48`, `fc69542` and `6d20f8c`, while `9120701`, merged
between them the same way, ran fine). Diagnose it by asking for the runs attached to a
commit:

```bash
gh api "repos/AlexisLeveque/card_scraping/actions/runs?head_sha=$(git rev-parse <sha>)" -q .total_count
```

`0` means the event was dropped, and *both* workflows will be missing. To post what was
skipped, run the workflow by hand with a commit range (left side exclusive):

```bash
gh workflow run changelog.yml -f range=d4c0fcc..fc69542
```
