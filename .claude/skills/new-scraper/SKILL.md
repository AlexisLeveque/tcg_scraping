---
name: new-scraper
description: End-to-end pipeline to add a scraper for a new TCG retailer site — worktree, site-recon, site-implement, live dry-run verification, code review, PR, squash-merge, and cleanup. Use whenever someone asks to add, create, or write a scraper for a shop or URL.
argument-hint: <site-url-or-name>
---

# Add a new site scraper

Run the full pipeline for the site named in the argument. Each step below exists because
skipping it has cost a real bug or a manual recovery — do not shortcut them.

## 1. Isolate

Use the **EnterWorktree** tool (not `git worktree add`) with a name derived from the site,
e.g. `site-<name>`. It creates the worktree under `.claude/worktrees/` and switches into it.

The worktree has **no `.venv`** — it is gitignored, so it lives only in the main checkout.
Link it before running anything, or every `pytest` and `--dry-run` fails with
"no such file or directory":

```bash
ln -sfn ../../../.venv .venv
```

## 2. Recon

Run the **`site-recon`** subagent. Asking for a scraper *is* an explicit request for this
agent (see CLAUDE.md) — it satisfies any harness default about not spawning agents. It
produces **both** `specs/<name>.md` and `fixtures/<name>.html`; the implementer creates
neither, so confirm both exist before moving on.

Treat recon's **observations as authoritative**: do not re-run `curl` to double-check its
conclusions, and do not challenge a reported blocker. Re-testing burns requests against the
target for no new information.

Treat its **design suggestions as drafts** — the two are different things and a spec mixes
them. In particular, verify any suggested `category` mapping: `category` is read both for
game detection and for pack-count typing, so a mapping that omits the game silently drops
most of the catalogue at the tracking gate.

An anti-bot wall is **not** a stop sign (CLAUDE.md → "Scraping philosophy"): if recon
found a rung of the bypass ladder that works (`impersonate`, headless via
`scraper/render.py`, a hardened browser, a solved proof-of-work), implement on that rung.
**Stop** only when no cheap rung got through, or the block is IP-level (nothing
client-side reaches that — cadence is the only lever). Then report to the owner with what
the next rung would cost, remove the worktree, and do not implement until they decide.

## 3. Implement

Run the **`site-implement`** subagent. It **consumes** `specs/<name>.md` and
`fixtures/<name>.html` — recon produced both in step 2; if the fixture is missing, go back
rather than proceeding, since the offline test has nothing to parse. It writes
`sites/<name>.py` and `tests/test_<name>.py`, and enables the site in `config.SITES`.

Two rules it must not violate:
- **Don't re-implement `filters.is_target` in the plugin.** Yield everything the listing
  shows; the core decides what is tracked. A plugin-side keyword gate silently drops real
  products. Excluding a product *class the core cannot distinguish* is the one legitimate
  exception — e.g. `sites/japondemande.py` drops single cards via `filters.is_card_product`
  because those collections mix in hundreds of singles whose titles also name the game.
- **Tag Shopify sites** with `throttle_group = "shopify"` (anything using `scraper/shopify.py`
  or hitting `/products.json`). `tests/test_throttle_groups.py` fails CI if you forget.

## 4. Verify against the live site

Never open a PR on assumed markup. Run:

```bash
.venv/bin/python run.py --site <name> --dry-run
```

Then **paste the counts into your response** and check them:
- Compare the **tracked** count to what the live listing actually shows — not the fetched
  count. Fetching 221 products and tracking 12 is the failure mode this step exists to catch.
- Confirm pagination reached the end, and that prices, availability, and any release-date
  regex produced real values rather than `None` across the board.

Keep the run lean: prefer a JSON API over HTML, request the max page size, and drop
redundant listings. A lean Shopify JSON site costs ~4 requests/run; a paginated HTML site
can cost 25–35, and this runs 288×/day.

## 5. Tests

```bash
.venv/bin/python -m pytest -q
```

Must be green before anything ships.

## 6. Code review

Run it yourself on the uncommitted diff: `Skill(skill="code-review", args="high")`. It runs
forked in the background — wait for the completion notification, don't poll or re-launch.

Triage the findings without asking (rules in CLAUDE.md → "Workflow"): fix real defects,
skip wrong or out-of-scope ones with a one-line reason, then re-run pytest. Write the
triage into the PR body. Stop for the owner only if a finding is a genuine design decision.

If the skill errors, don't skip the gate and don't substitute your own read-through: leave
the diff uncommitted, tell the owner which worktree/branch it is on plus a short summary,
ask them to run `/code-review`, and wait.

## 7. Ship

Commit (one logical commit: spec + fixture + scraper + test + the `config.SITES` line),
push, and open the PR. Watch CI with plain `gh pr checks <n> --watch` — **`--json` is not a
supported flag** on this box; use the plain output, or poll the Actions API by head SHA.

Merge only if CI is green:

```bash
gh pr merge <n> --squash --delete-branch
```

**`config.py` conflicts are expected** when scraper PRs race on `main` — every new site
appends to `SITES`. Resolve with a merge, never a rebase, and **never force-push**:

```bash
git fetch origin && git merge origin/main   # re-resolve config.py, keeping BOTH sites
```

The merge commit is squashed away on merge, so `main` stays linear.

## 8. Clean up — the run that made the worktree removes it

In this order, or cleanup half-happens:

1. **Leave the worktree with the `ExitWorktree` tool** (`action: "remove"`). Because step 1
   entered via `EnterWorktree`, this session is worktree-isolated and the harness **refuses**
   any bash command that `cd`s to the main checkout to run git — so the usual
   `cd ../../.. && git worktree remove …` is not available here and will error. Use the tool.
   It must come before deleting the branch: a branch checked out in a worktree cannot be
   deleted, which is why `--delete-branch` removes only the *remote* branch and silently
   leaves the local one behind.
2. **Delete the local branch.** Try `git branch -d <name>` first. Squash-merged branches
   never look merged by ancestry, so it will refuse; confirm the content actually landed
   (`git diff main <branch> -- <files the branch touched>` comes back empty), then
   `git branch -D <name>`. If the content is *not* in `main`, **stop and tell the owner** —
   that is unmerged work, not cleanup.
3. **Resync `main`**: `git pull --ff-only` then `git fetch --prune`.
4. **Verify the remote branch really went.** `--delete-branch` often errors during the local
   checkout switch, leaving the remote branch alive — and step 3's `--prune` means
   `git branch -a` won't reveal it. Ask the remote directly (empty output ⇒ gone):
   ```bash
   git ls-remote --heads origin <branch>
   ```
   `gh pr view --json headRefName` cannot answer this: it returns the ref *name* whether or
   not the branch still exists.
5. Confirm and report: `git branch -a`, `git worktree list`, `git status` — feature branch
   gone, no leftover worktree, clean tree.

If CI is **red**, do not merge and do not clean up — fix forward and re-push, or report if
blocked. There is still work on that branch.

## 9. Report

State the site, the tracked-product count from the live dry run, the PR number, and that
`main` is clean. If you skipped or could not run any step above, say so explicitly rather
than letting the owner discover it.
