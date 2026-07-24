"""Orchestration: fetch -> filter -> diff -> notify -> save.

One broken site must never abort the whole run, so each scraper is wrapped in a
try/except. Returns all events so callers (CLI, tests) can inspect them.
"""

from __future__ import annotations

import logging
import random
from dataclasses import dataclass, field
from datetime import datetime, timezone

from . import alarm
from .base import BaseScraper
from .deals import deal_info
from .diff import diff, is_non_drop_price_change
from .events import Event
from .filters import detect_game, is_target
from .http import HttpClient
from .models import Game, is_unorderable
from .notify.base import Notifier
from .registry import get_enabled
from .state import StateStore
from .watchlist import matched_watchlist

logger = logging.getLogger(__name__)


@dataclass
class SiteReport:
    """What one site did this run — the raw material for the status channel.

    The runner already computed all of this for its log line; keeping it as
    structured data lets :mod:`scraper.status` render the dashboard without
    re-deriving anything or parsing logs.
    """

    site: str
    fetched: int = 0
    tracked: int = 0
    events: int = 0
    error: str | None = None   # None = the scrape succeeded


@dataclass
class RunResult:
    events: list[Event]
    errors: dict[str, str]  # site name -> error message
    reports: list[SiteReport] = field(default_factory=list)


def _throttled(name: str, store: StateStore, config) -> bool:
    """Should this site be skipped this run to hold it below the cron cadence?

    The whole run fires every ~5 min (pre-orders sell out fast, so the *run* stays
    frequent), but a site listed in ``config.SITE_MIN_INTERVAL`` is only actually
    fetched once its last *attempt* is older than a gap drawn **fresh each run**
    from that site's ``(low, high)`` seconds band. Drawing per-run does double
    duty: it cuts the request volume (the point of the interval) *and* makes the
    spacing between fetches deliberately irregular, so a bot-manager can't lock
    onto a fixed period the way it could with an exact every-N-minutes cron. Used
    for Akamai-protected hosts (philibert) that a rigid 5-min cadence got blocked.

    Gates on the last *attempt* (see ``store.mark_attempt``), not the last
    success, precisely so a blocked site (403 raises before its state is saved)
    still backs off instead of being re-hit every run while it is blocking us.

    Sites absent from the table are never throttled — the default is unchanged.
    A site with no attempt yet (never run, or its state was reset) is *not*
    throttled, so it runs now and seeds its baseline.
    """
    band = getattr(config, "SITE_MIN_INTERVAL", {}).get(name)
    if not band:
        return False
    last = store.last_attempt(name)
    if last is None:
        return False
    low, high = band
    age = (datetime.now(timezone.utc) - last).total_seconds()
    return age < random.uniform(low, high)


def _run_one(
    scraper: BaseScraper,
    store: StateStore,
    config,
    dry_run: bool,
) -> tuple[list[Event], SiteReport]:
    products = list(scraper.fetch())

    # Fill in site + game, then keyword-filter centrally.
    kept = []
    for p in products:
        p.site = scraper.name
        if p.game == Game.OTHER:
            p.game = detect_game(
                f"{p.name} {p.category}", config.GAME_KEYWORDS
            )
        if p.game == Game.OTHER and scraper.game_hint:
            p.game = scraper.game_hint
        if p.language is None and scraper.language_hint:
            p.language = scraper.language_hint
        # A watchlist keyword also tracks the product, even if the general
        # KEYWORDS wouldn't — so a specific item named without "pokemon"/"one
        # piece" is still followed. Scoped to the owner's curated watchlist, so
        # unlike the broad type keywords it can't drag in other games' catalogues.
        if is_target(p, config.KEYWORDS, config.EXCLUDE_KEYWORDS) or matched_watchlist(
            p, config.WATCHLIST
        ):
            info = deal_info(
                p,
                config.GREAT_DEAL_THRESHOLD,
                config.DEAL_PACK_DEFAULTS,
                config.GREAT_DEAL_MIN,
            )
            if info:
                # Derived, display-only; snapshot() ignores raw so it never enters
                # dedup/diff state. Travels with the Product into the notifiers.
                p.raw["deal"] = info
            kept.append(p)

    # Dedupe by id (the dedup key): a product can appear in more than one listing
    # pool (e.g. Ludiworld lists an item under both /nouveaux-produits and its
    # category page), so fetch() may yield it several times. Without this, diff()
    # emits one event per occurrence — inflating the notifier's "N ×" count while
    # Discord collapses the same-URL embeds into a single card. Keep the last
    # occurrence to match the state snapshot's last-wins behaviour below.
    kept = list({p.id: p for p in kept}.values())

    had_state = store.has_state(scraper.name)
    previous = store.load(scraper.name) if had_state else {}

    # First real run of a site: seed the baseline silently. Without this, a
    # brand-new site has no prior state, so every product diffs as NEW and
    # floods Discord with its entire catalogue. We save the snapshot below but
    # emit no events, so only genuine *changes* on later runs alert. Dry-run is
    # exempt: it never saves state (so every dry-run looks like a first run) and
    # is the dev inspection loop, where seeing the products is the point.
    first_run = not dry_run and not had_state
    if first_run:
        events: list[Event] = []
    else:
        events = [
            e for e in diff(previous, kept)
            if e.type in config.ENABLED_EVENTS
            and (config.NOTIFY_PRICE_INCREASE or not is_non_drop_price_change(e))
            # Notification policy: don't alert on products you provably can't act
            # on (coming-soon / out-of-stock). The event's product carries its
            # current availability, so a NEW/price change on such an item is
            # dropped, while the transition *into* orderability (PREORDER_OPEN /
            # RELEASED / BACK_IN_STOCK) always passes — its product is orderable by
            # construction. UNKNOWN is ambiguous and still alerts (see
            # models.is_unorderable), the same benefit of the doubt the
            # price-increase policy gives an unparseable price. Gates every channel
            # (console + all Discord webhooks). Exempt under --dry-run, the dev
            # inspection loop where seeing every product — whatever its
            # availability — is the point.
            and (
                dry_run
                or not config.NOTIFY_ONLY_ORDERABLE
                or not is_unorderable(e.product)
            )
        ]

    logger.info(
        "[%s] fetched %d, %d tracked, %d event(s)%s",
        scraper.name, len(products), len(kept), len(events),
        " (first run: seeded, no alerts)" if first_run
        else " (dry-run)" if dry_run else "",
    )
    for e in events:
        logger.info(
            "[%s] %s: %s (%s)",
            scraper.name, e.type.value, e.product.name, e.product.price or "no price",
        )

    if not dry_run:
        snapshots = {p.id: p.snapshot() for p in kept}
        # Preserve products not seen this run (e.g. transient fetch gaps) so we
        # don't lose dedup history; current products overwrite their entries.
        merged = {**previous, **snapshots}
        store.save(scraper.name, merged)

    return events, SiteReport(
        site=scraper.name,
        fetched=len(products),
        tracked=len(kept),
        events=len(events),
    )


def run(
    config,
    *,
    sites: list[str] | None = None,
    notifiers: list[Notifier] | None = None,
    dry_run: bool = False,
    alarm_webhook: str | None = None,
) -> RunResult:
    http = HttpClient(
        timeout=config.REQUEST_TIMEOUT,
        retries=config.RETRIES,
        rate_limit_delay=config.RATE_LIMIT_DELAY,
    )
    store = StateStore(config.STATE_DIR)
    site_names = sites if sites is not None else config.SITES

    logger.info(
        "Run start: sites=%s dry_run=%s", ",".join(site_names) or "(none)", dry_run
    )

    # Per-site throttling applies only to the default cron path (no explicit
    # --site) on a real run: an explicit `--site X` means "run X now" and must
    # not be silently skipped, and a dry-run is the dev inspection loop.
    throttling = sites is None and not dry_run

    all_events: list[Event] = []
    errors: dict[str, str] = {}
    ran: list[str] = []
    reports: list[SiteReport] = []

    managed = getattr(config, "SITE_MIN_INTERVAL", {})
    for scraper_cls in get_enabled(site_names):
        scraper = scraper_cls(http)
        # A throttled site is skipped whole: no fetch, no report, not in `ran`.
        # Emitting no report is deliberate — status.update_state() folds reports
        # in and leaves untouched sites alone, so the board keeps showing this
        # site's last real run (its relative timestamp just keeps counting) and
        # the alarm counters, which key off `ran`/`errors`, correctly ignore it.
        if throttling and scraper.name in managed:
            if _throttled(scraper.name, store, config):
                logger.info("[%s] throttled — skipping this run", scraper.name)
                continue
            # Record the attempt BEFORE fetching so a failure (e.g. a 403) still
            # advances the clock and the site backs off next run instead of being
            # re-hit every 5 min while it is blocking us.
            store.mark_attempt(scraper.name)
        ran.append(scraper.name)
        try:
            events, report = _run_one(scraper, store, config, dry_run)
            all_events.extend(events)
            reports.append(report)
        except Exception as exc:  # isolate per-site failures
            errors[scraper.name] = str(exc)
            reports.append(SiteReport(site=scraper.name, error=str(exc)))
            logger.exception("[%s] scrape failed", scraper.name)

    if notifiers:
        for notifier in notifiers:
            try:
                notifier.notify(all_events)
            except Exception:
                logger.exception("Notifier %s failed", type(notifier).__name__)

    # Operational alarm: a broken site (or a recovery) posts to the dedicated
    # alarm channel, throttled so a persistent failure doesn't flood it. Never
    # on dry-run (no state) and self-contained so it can't break the run.
    if alarm_webhook and not dry_run:
        try:
            alarm.dispatch(
                errors, ran, alarm_webhook, config.STATE_DIR,
                throttle_hours=config.ALARM_THROTTLE_HOURS,
                min_consecutive_failures=config.ALARM_MIN_CONSECUTIVE_FAILURES,
            )
        except Exception:
            logger.exception("Alarm dispatch failed")

    logger.info(
        "Run done: %d event(s), %d site error(s)", len(all_events), len(errors)
    )
    return RunResult(events=all_events, errors=errors, reports=reports)
