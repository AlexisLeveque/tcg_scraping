"""Orchestration: fetch -> filter -> diff -> notify -> save.

One broken site must never abort the whole run, so each scraper is wrapped in a
try/except. Returns all events so callers (CLI, tests) can inspect them.

Sites are scraped **concurrently** (``config.MAX_CONCURRENT_SITES`` workers),
because the run is almost pure network wait: scraping N sites one after another
made the run's wall time the *sum* of every site's fetching, which crept toward
the 5-minute cron window as sites were added. Threads (not processes) because
the work is I/O-bound, and the pieces are already independent per site — its own
scraper instance, its own ``state/<name>.json``, its own try/except. Politeness
is unaffected: the per-host rate limit lives in :class:`scraper.http.HttpClient`,
so each retailer still sees at most one request per ``RATE_LIMIT_DELAY``; what
disappears is one site waiting on an unrelated site's clock.

Sites are *started* slowest-first (see :func:`_dispatch_order`), because a run
bounded by its slowest site only achieves that bound if that site starts early.

Everything touching shared state stays on the calling thread by design: the
throttle bookkeeping (a read-modify-write of ``state/.attempts.json``) before
dispatch, the duration bookkeeping (``state/.durations.json``) after it, and the
notifiers, which must see every event exactly once. Results are re-assembled in
config order, so what the CLI, the status channel and the tests see depends on
neither the dispatch order nor which site finished first.

Notifiers come in two kinds (:attr:`Notifier.streaming`). The grouped digests
are called once, after the last site. The *streaming* ones — the push channels
you act on, where speed-to-alert is the point — are called per site, the moment
that site finishes: the calling thread collects results in **completion** order
and hands each site's events over while the workers carry on scraping. Before
that, a deal a fast site found in its first seconds sat waiting for the run's
slowest site (the Shopify queue made that ~5 min).
"""

from __future__ import annotations

import logging
import random
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable

from . import alarm, classify, fx, history
from . import products as product_lines
from .base import BaseScraper, SiteClosed
from .deals import deal_info
from .diff import collapse_by_product, diff, is_non_drop_price_change
from .events import Event
from .filters import detect_game, is_target
from .http import HttpClient
from .models import Availability, Game, is_unorderable
from .notify.base import Notifier
from .registry import get_enabled
from .shopify_challenge import CACHE_FILENAME as CLEARANCE_FILENAME
from .state import SiteTiming, StateStore
from .watchlist import matched_watchlist

logger = logging.getLogger(__name__)


class EmptyCatalogue(RuntimeError):
    """``fetch()`` returned nothing for a site whose state still holds products.

    Raised by :func:`_run_one` and handled like any other per-site failure (see
    the comment at the raise for why it must happen before diff and save).
    """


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
    duration: float = 0.0      # seconds this site's scrape took
    closed: bool = False       # raised SiteClosed: not a run, see _safe_run_one


@dataclass
class RunResult:
    events: list[Event]
    errors: dict[str, str]  # site name -> error message
    reports: list[SiteReport] = field(default_factory=list)
    closed: list[str] = field(default_factory=list)  # sites that raised SiteClosed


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


def _outside_active_hours(name: str, config, now: datetime | None = None) -> bool:
    """Is this site currently outside the hours it may be fetched in?

    Complements :func:`_throttled`: the interval decides *how often* a site is
    fetched, this decides *when at all*. A site in ``config.SITE_ACTIVE_HOURS``
    is skipped whole outside its ``(weekdays, start_hour, end_hour)`` window —
    used for philibert, where the request budget is worth spending on the hours
    a pre-order actually drops rather than on 3am.

    The skip records **no attempt**, so the throttle clock does not advance while
    the site is asleep and the first run after the window opens fetches straight
    away instead of waiting out another interval.

    Hours are the box's **local** time (the same clock cron schedules against);
    the range is half-open, so ``(8, 18)`` ends at 17:59. Sites absent from the
    table are never restricted — the default is unchanged.

    A malformed entry **fails open** (logged, site unrestricted) rather than
    raising or silently sleeping. Two failure modes make that the right default:
    this runs in the serial dispatch loop, *outside* ``_run_one``'s per-site
    try/except, so an unpackable-shape error here would abort the whole ~40-site
    run; and a window that can never contain "now" (an inverted range like
    ``(22, 6)``, which this does NOT wrap) would put the site to sleep forever
    while the status board still shows it 🟢 from its last good run — dark and
    unalarmed, since a skipped site emits no report. Failing open costs at worst
    the cadence the site had before it was windowed, and says so in the log.
    """
    window = getattr(config, "SITE_ACTIVE_HOURS", {}).get(name)
    if not window:
        return False
    try:
        weekdays, start_hour, end_hour = window
        valid = bool(weekdays) and 0 <= start_hour < end_hour <= 24
    except (TypeError, ValueError):
        valid = False
    if not valid:
        logger.error(
            "[%s] ignoring malformed SITE_ACTIVE_HOURS entry %r — expected "
            "(weekdays, start_hour, end_hour) with 0 <= start < end <= 24; "
            "the site is running unrestricted",
            name,
            window,
        )
        return False
    now = now or datetime.now().astimezone()
    if now.weekday() not in weekdays:
        return True
    return not (start_hour <= now.hour < end_hour)


#: Sites whose history write has already failed once in this process. The first
#: failure logs a full traceback; later ones log a one-line warning. See
#: :func:`_record_history`.
_HISTORY_FAILED: set[str] = set()
_HISTORY_FAILED_LOCK = threading.Lock()

#: The set registry, loaded at most once per process and shared read-only by
#: every worker thread. See :func:`_sets_index`.
_SETS_INDEX: dict[str, object] = {}
_SETS_INDEX_LOCK = threading.Lock()

#: The product-line registry, on the same terms. See :func:`_lines_index`.
_LINES_INDEX: dict[str, object] = {}
_LINES_INDEX_LOCK = threading.Lock()


def _sets_index(config):
    """The :class:`scraper.classify.SetIndex` for this process, or ``None``.

    Loaded **once**, not once per site and certainly not once per product:
    ``load_registry`` reads a JSON file and compiles ~150 regexes, and the fleet
    calls the recorder 55 times a run, 288 times a day. Keeping the load here
    rather than inside :mod:`scraper.classify` is what lets that module stay pure
    (no ``config`` import, no file I/O in ``classify``).

    A worker thread can be the first to ask for it, so the load is behind a lock
    and the *result* is then read-only for the rest of the process — the one
    shape of shared mutable state the parallel run allows (compare
    ``_HISTORY_FAILED`` above).

    A missing or malformed registry is not fatal: it is logged once and the
    products are recorded unclassified, to be filled in by
    ``python -m scraper.history --reclassify``.
    """
    path = getattr(config, "SETS_REGISTRY_PATH", None)
    if path is None:
        return None
    key = str(path)
    with _SETS_INDEX_LOCK:
        if key not in _SETS_INDEX:
            try:
                _SETS_INDEX[key] = classify.load_registry(path)
            except Exception:
                logger.exception("Set registry %s unusable; not classifying", path)
                _SETS_INDEX[key] = None
        return _SETS_INDEX[key]


def _lines_index(config):
    """The :class:`scraper.products.LineIndex` for this process, or ``None``.

    Loaded once, behind a lock, read-only afterwards — the same shape and the
    same reasoning as :func:`_sets_index`, one file over.

    A missing or malformed ``data/products.json`` is not fatal here either: it
    is logged once and the products are recorded with no ``product_key``, which
    drops the ~230 line-identified listings back into the singletons until
    ``python -m scraper.history --reclassify --remap`` puts them back. Visible
    in the log, and cheaper than failing 55 scrapes over a registry a human is
    editing by hand.
    """
    path = getattr(config, "PRODUCTS_REGISTRY_PATH", None)
    if path is None:
        return None
    key = str(path)
    with _LINES_INDEX_LOCK:
        if key not in _LINES_INDEX:
            try:
                _LINES_INDEX[key] = product_lines.load_registry(path)
            except Exception:
                logger.exception(
                    "Product-line registry %s unusable; not deriving product keys",
                    path,
                )
                _LINES_INDEX[key] = None
        return _LINES_INDEX[key]


def _record_history(site, kept, saved, config, rates, state_dir) -> None:
    """Append this site's price/availability changes to state/history.db.

    Runs on the worker thread that just scraped the site, on its own short-lived
    connection: WAL plus a busy timeout handles 8 concurrent short writers, and
    keeping it here avoids handing the results back to the calling thread, which
    would mean changing signatures a dozen tests already build.

    Off unless ``config.HISTORY_ENABLED`` is set — read with ``getattr`` so the
    ``SimpleNamespace`` configs the engine tests pass default to *off* and record
    nothing. ``state_dir`` comes from the ``StateStore`` the run is already using,
    so the database can never drift to a different directory than the state files.

    Entirely best-effort: history is a side-channel nothing reads yet, so any
    failure is logged and swallowed rather than failing a working scrape.

    **The traceback is logged once per site per process, not once per run.** A
    database that is broken rather than merely busy fails every site of every
    run: 54 sites × 288 runs × a ~600-byte traceback is ~9 MB a day into a log
    that keeps 6 MB total, so the naive version would shred the log of record —
    including whatever was actually wrong — in a few hours. The first failure
    still gets the full traceback; the rest get one line.
    """
    if not getattr(config, "HISTORY_ENABLED", False):
        return
    if state_dir is None:
        return
    try:
        with history.connect(history.db_path(state_dir)) as conn:
            n_products, observations = history.record_run(
                conn, site, kept, saved, datetime.now(timezone.utc),
                rates or {"EUR": 1.0}, _sets_index(config), _lines_index(config),
            )
        logger.debug(
            "[%s] history: %d product(s), %d new observation(s)",
            site, n_products, observations,
        )
    except Exception as exc:
        with _HISTORY_FAILED_LOCK:
            first = site not in _HISTORY_FAILED
            _HISTORY_FAILED.add(site)
        if first:
            logger.exception("[%s] price history recording failed", site)
        else:
            logger.warning("[%s] price history still unavailable: %s", site, exc)


def _run_one(
    scraper: BaseScraper,
    store: StateStore,
    config,
    dry_run: bool,
    rates: dict[str, float] | None = None,
) -> tuple[list[Event], SiteReport]:
    started = time.monotonic()
    waited_before = scraper.http.throttle_wait() if scraper.http else 0.0
    products = list(scraper.fetch())

    # A product the shop has locked (see BaseScraper.locked_ids) is listed as
    # orderable but cannot be bought, so it is graded COMING_SOON here, before
    # diff: the alert gates then keep it silent, and the run the lock is lifted
    # it alerts as an ordinary transition into orderability. Only an orderable
    # (or UNKNOWN) reading is overruled: one the site already graded unbuyable
    # keeps its own label, so a locked sell-out stays OUT_OF_STOCK and its
    # restock still reads BACK_IN_STOCK rather than RELEASED.
    locked = getattr(scraper, "locked_ids", None) or set()
    graded = [p for p in products if p.id in locked and not is_unorderable(p)]
    for p in graded:
        p.availability = Availability.COMING_SOON
    if graded:
        # INFO, not DEBUG: these are alerts being held back, and a shop (or a
        # plugin) locking its whole catalogue must be visible in the log.
        logger.info(
            "[%s] %d password-protected product(s) graded coming_soon: %s",
            scraper.name, len(graded), ", ".join(p.id for p in graded),
        )

    had_state = store.has_state(scraper.name)
    previous = store.load(scraper.name) if had_state else {}

    # An empty catalogue from a site we have seen products on is a failure, not
    # a quiet run. A stale selector, a re-themed shop or an anti-bot page all
    # look exactly like this — `fetch()` returns normally with nothing — and
    # reading it as success hid givet for six weeks and play-in for three days
    # (audit 2026-10-03). Raising *here*, before diff and save, is what makes it
    # safe: no events, no state write (so `absence_means_unavailable` cannot
    # rewrite the whole catalogue OUT_OF_STOCK, then alert every product as
    # BACK_IN_STOCK when the site returns), and the per-site handler turns it
    # into a SiteReport error the debounced, throttled alarm already reads.
    # A first run (no state) is left alone: there is nothing to compare with.
    # A shop that is *legitimately* empty for a while must say so with
    # SiteClosed (sites/hakucards.py), which fetch() raises before we get here —
    # never with an exemption list — or, when "nothing right now" is the
    # site's real content rather than a closure, with `empty_catalogue_ok`
    # (pokecop: no Amazon invitation open). Not exempt under --dry-run: it writes
    # nothing anyway, and a dry-run is how a fix is verified, so a green
    # "fetched 0" there would let a broken fix pass for a working one.
    if not products and previous and not scraper.empty_catalogue_ok:
        raise EmptyCatalogue(
            f"catalogue vide : 0 produit récupéré alors que l'état en connaît "
            f"{len(previous)} — sélecteurs périmés, blocage anti-bot ou panne du site"
        )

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
        candidates = [
            e for e in diff(previous, kept)
            if e.type in config.ENABLED_EVENTS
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

        # One alert per product: a product that changed in several ways this run
        # (a pre-order re-opening *and* its price moving) would otherwise be sent
        # twice in the same batch, once per heading, the second copy adding
        # nothing the card didn't already show. Gates every channel at once and
        # keeps the counts (log line, SiteReport, status board) at one per
        # product. See diff.collapse_by_product.
        #
        # The price-increase policy is applied to the *collapsed* event, on
        # purpose. It governs what may **trigger** an alert, not what an alert
        # may show: a rise on its own is still dropped (it is the whole event, so
        # is_non_drop_price_change sees it), but a rise riding along with a
        # restock is kept and rendered, because a reader deciding whether to buy
        # right now needs to know the price moved since they last saw it. This
        # can never create an alert — the other change was always going to fire.
        events = [
            e for e in collapse_by_product(candidates)
            if config.NOTIFY_PRICE_INCREASE or not is_non_drop_price_change(e)
        ]

    # The duration is logged per site because sites now run concurrently: their
    # log lines interleave, so the old way of reading a site's cost (the gap to
    # the next site's line) no longer means anything. It is also what tells you
    # which site is setting the whole run's wall time, since the run costs about
    # as much as its slowest site.
    # Queue time on a shared throttle clock is excluded: it measures how many
    # *peers* were dispatched alongside this site, not the site's own cost, and
    # the number feeds the slowest-first scheduler (see HttpClient.throttle_wait).
    waited = (scraper.http.throttle_wait() if scraper.http else 0.0) - waited_before
    duration = time.monotonic() - started - waited
    logger.info(
        "[%s] fetched %d, %d tracked, %d event(s) in %.1fs%s",
        scraper.name, len(products), len(kept), len(events), duration,
        " (first run: seeded, no alerts)" if first_run
        else " (dry-run)" if dry_run else "",
    )
    for e in events:
        logger.info(
            # Every folded-in change is logged too ("preorder_open+price_changed"),
            # so collapsing the alert never hides a transition from the log.
            "[%s] %s: %s (%s)",
            scraper.name, "+".join(t.value for t in e.types),
            e.product.name, e.product.price or "no price",
        )

    if not dry_run:
        snapshots = {p.id: p.snapshot() for p in kept}
        # Preserve products not seen this run (e.g. transient fetch gaps) so we
        # don't lose dedup history; current products overwrite their entries.
        carried = {k: v for k, v in previous.items() if k not in snapshots}
        if carried and scraper.absence_means_unavailable:
            # ...unless the site *hides* unavailable products, where absence is
            # the out-of-stock signal rather than a gap. Carrying the last
            # snapshot verbatim there would make a sell-out invisible and, worse,
            # silence the restock: back at the same price, the returning product
            # diffs equal to its stale snapshot and emits nothing at all. Marking
            # it OUT_OF_STOCK keeps the history *and* arms the transition, so the
            # return fires BACK_IN_STOCK (or PREORDER_OPEN — diff allows both out
            # of OUT_OF_STOCK). See BaseScraper.absence_means_unavailable.
            carried = {
                k: {**v, "availability": Availability.OUT_OF_STOCK.value}
                for k, v in carried.items()
            }
        saved = {**carried, **snapshots}
        store.save(scraper.name, saved)
        # Price history: `saved` (not `kept`) is what gets recorded, so the
        # forced-OUT_OF_STOCK entries above are part of the record too.
        if scraper.record_history:
            _record_history(
                scraper.name, kept, saved, config, rates, store.state_dir
            )

    return events, SiteReport(
        site=scraper.name,
        fetched=len(products),
        tracked=len(kept),
        events=len(events),
        duration=duration,
    )


def _safe_run_one(
    scraper: BaseScraper,
    store: StateStore,
    config,
    dry_run: bool,
    rates: dict[str, float] | None = None,
) -> tuple[list[Event], SiteReport]:
    """:func:`_run_one`, with the per-site failure isolation applied.

    A site that raised :class:`~scraper.base.SiteClosed` comes back as a
    ``closed`` report, which :func:`run` keeps out of ``RunResult.reports`` —
    "this run did not happen", the same thing the pre-dispatch skips express by
    never calling this at all — and hands to the status board on its own.

    Runs on a worker thread, so it must never raise: an escaping exception would
    surface only when the future is read and would say nothing about *which*
    site broke. Instead the failure is logged here (with its traceback, next to
    that site's own log lines) and reported as a ``SiteReport.error``, which the
    caller turns back into the ``errors`` mapping the alarm channel reads.
    """
    started = time.monotonic()
    try:
        return _run_one(scraper, store, config, dry_run, rates)
    except SiteClosed as exc:
        # A shop that is deliberately, temporarily closed by its own owner (see
        # SiteClosed) is not a failure: reporting it as one would turn a routine,
        # days-long state into a red status board and a recurring alarm.
        #
        # **Not an ordinary report** — run() keeps it out of RunResult.reports,
        # the same shape as the throttle and active-hours skips, for three
        # reasons. A real report would flash a green "0 vus / 0 suivis" that is
        # indistinguishable from a scraper which silently stopped finding
        # products. save_timings() would likewise record SiteReport's
        # default duration of 0.0 as a *successful* zero-second run (it only maps
        # `error is not None` to None), clobbering the real duration and pinning
        # the site to the end of _dispatch_order. And no alarm can fire: the site
        # is in `ran` but not in `errors`, which alarm.dispatch reads as a clean
        # run, so a closure also ends an outage on the alarm side ("rétabli").
        #
        # The one thing a closed run must not be is *silent*: unlike a skip, it
        # did reach the site, and the site answered. So the name still goes to
        # the status board (RunResult.closed), or a failure just before the
        # closure would stay red for as long as the shop stays shut —
        # hakucards' DNS outage did, for days after the outage ended.
        #
        # Because _run_one raised before its state-writing block, nothing was
        # saved either: the previous snapshot is carried verbatim, so
        # `absence_means_unavailable` cannot read the closure as a catalogue-wide
        # stockout and the re-opening emits no events.
        logger.info("[%s] %s — no catalogue this run", scraper.name, exc)
        return [], SiteReport(site=scraper.name, closed=True)
    except Exception as exc:  # isolate per-site failures
        logger.exception(
            "[%s] scrape failed after %.1fs", scraper.name, time.monotonic() - started
        )
        # No duration on the report: a failure is an unreliable timer (see
        # StateStore.save_timings), so it must not become next run's estimate.
        return [], SiteReport(site=scraper.name, error=str(exc))


def _dispatch_order(
    scrapers: list[BaseScraper], timings: dict[str, SiteTiming]
) -> list[int]:
    """Indices of ``scrapers`` in the order they should be *started*.

    Longest-processing-time-first: with a fixed pool, the run can't finish
    before its slowest site does, so that site must not be left queued behind
    the short ones. Concretely, ``play-in`` (40–110s, the one headless-browser
    site) sits at index 34 of 36 in ``config.SITES``; started last it *added*
    its whole cost to the tail, started first it runs underneath everything
    else — measured at ~0.4s of overhead versus play-in's own duration, with
    every other site finished by +25s. This also stops the wall time creeping
    up as sites are added: new short sites fill the other workers instead of
    pushing the slow one later.

    Two kinds of site go first, both for the same reason — we have no usable
    estimate for them, and the cost of guessing wrong is asymmetric (a site that
    turns out fast frees its worker immediately, a slow one left until last
    lands entirely on the tail):

    * one that has **never completed** a scrape, and
    * one whose **last run failed**. Its recorded duration, however good it once
      was, predicts nothing about the next run: the failure may have been a 403
      in 0.1s or a host that hung for ``REQUEST_TIMEOUT`` × ``RETRIES``. Treating
      it as unknown also means a normally-fast site that starts timing out is
      promoted rather than left in place — which keeping only its last good
      duration would not have done.

    ``sorted`` is stable (including with ``reverse=True``), so ties keep config
    order and the dispatch stays deterministic.
    """

    def cost(index: int) -> float:
        timing = timings.get(scrapers[index].name)
        if timing is None or timing.failed or timing.seconds is None:
            return float("inf")
        return timing.seconds

    return sorted(range(len(scrapers)), key=cost, reverse=True)


def _scrape_all(
    scrapers: list[BaseScraper],
    store: StateStore,
    config,
    dry_run: bool,
    max_workers: int,
    rates: dict[str, float] | None = None,
    on_site_done: Callable[[list[Event]], None] | None = None,
) -> list[tuple[list[Event], SiteReport]]:
    """Scrape every site, returning results **in the order given**.

    Sites are *started* slowest-first (see :func:`_dispatch_order`) but the
    results are put back in the caller's order, so scheduling stays an internal
    detail: events, the status board and the tests never see it.

    ``on_site_done`` is called with each site's events **as soon as that site
    finishes**, on the calling thread, while the other workers keep scraping —
    the streaming notifiers' hook (see the module docstring). That is why the
    results are collected with ``as_completed`` rather than by walking the
    futures: they are dispatched slowest-first, so walking them in that order
    would block on the slowest site before looking at any fast one, and every
    "early" alert would wait for it all the same. The hook must not raise.

    Falls back to a plain serial loop for a single site or a single worker, so
    the common ``--site X`` path (and every test that runs one stub scraper)
    keeps the exact call sequence it had before threads existed.
    """
    if max_workers <= 1 or len(scrapers) <= 1:
        serial: list[tuple[list[Event], SiteReport]] = []
        for s in scrapers:
            serial.append(_safe_run_one(s, store, config, dry_run, rates))
            if on_site_done is not None:
                on_site_done(serial[-1][0])
        return serial

    order = _dispatch_order(scrapers, store.load_timings())
    logger.info(
        "Scraping %d site(s) with %d workers (first: %s)",
        len(scrapers), max_workers, scrapers[order[0]].name,
    )
    results: list[tuple[list[Event], SiteReport]] = [None] * len(scrapers)  # type: ignore[list-item]
    with ThreadPoolExecutor(
        max_workers=max_workers, thread_name_prefix="site"
    ) as pool:
        futures = {
            pool.submit(_safe_run_one, scrapers[i], store, config, dry_run, rates): i
            for i in order
        }
        # Completion order, not dispatch order — see the docstring.
        for future in as_completed(futures):
            i = futures[future]
            results[i] = future.result()
            if on_site_done is not None:
                on_site_done(results[i][0])
    return results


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
        group_delays=getattr(config, "THROTTLE_GROUP_DELAY", None),
        # A dry run writes nothing under state/, these passes included.
        clearance_path=(
            None if dry_run else Path(config.STATE_DIR) / CLEARANCE_FILENAME
        ),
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
    closed: list[str] = []

    managed = getattr(config, "SITE_MIN_INTERVAL", {})

    # Decide *serially* which sites run, then scrape them concurrently. The
    # throttle decision reads and writes the shared state/.attempts.json, so
    # keeping it on this thread avoids a read-modify-write race between workers
    # — and it costs nothing, since it does no network I/O.
    scrapers: list[BaseScraper] = []
    seen: set[str] = set()
    for scraper_cls in get_enabled(site_names):
        scraper = scraper_cls(http)
        # A name listed twice (a copy-paste in config.SITES, or `--site x --site
        # x`) used to just do the work twice. Concurrently it is worse than
        # wasteful: both copies would write the same state/<name>.json.tmp and
        # the loser's os.replace would raise FileNotFoundError, reporting a
        # working site as failed and firing the alarm channel.
        if scraper.name in seen:
            logger.warning("[%s] listed more than once — running it once", scraper.name)
            continue
        seen.add(scraper.name)
        # A throttled or out-of-hours site is skipped whole: no fetch, no report,
        # not in `ran`. Emitting no report is deliberate — status.update_state()
        # folds reports in and leaves untouched sites alone, so the board keeps
        # showing this site's last real run (its relative timestamp just keeps
        # counting) and the alarm counters, which key off `ran`/`errors`,
        # correctly ignore it.
        #
        # The window is checked before the interval, and skips without calling
        # mark_attempt: an out-of-hours run must not advance the throttle clock,
        # or the first run after the window opens would be throttled by an
        # "attempt" that never touched the network.
        if throttling and _outside_active_hours(scraper.name, config):
            logger.info("[%s] outside active hours — skipping this run", scraper.name)
            continue
        if throttling and scraper.name in managed:
            if _throttled(scraper.name, store, config):
                logger.info("[%s] throttled — skipping this run", scraper.name)
                continue
            # Record the attempt BEFORE fetching so a failure (e.g. a 403) still
            # advances the clock and the site backs off next run instead of being
            # re-hit every 5 min while it is blocking us.
            store.mark_attempt(scraper.name)
        ran.append(scraper.name)
        scrapers.append(scraper)

    # Refresh the FX rates once, HERE — serially, before dispatch, next to the
    # throttle bookkeeping above and for the same reason: fx.get_rates may write
    # the cache, and shared mutable state stays on the calling thread. It is
    # normally a no-op (a cache younger than FX_TTL_HOURS costs no request at
    # all). `rates` is threaded down to the price-history recorder, which stores
    # each observation's EUR value **at write time** — a historical record, never
    # recomputed later from newer rates.
    #
    # The path is derived from config.STATE_DIR at call time, not read from a
    # module-level constant: STATE_DIR is what a test (or a second checkout)
    # redirects, and an import-time path would keep writing into the real state
    # dir behind its back. Skipped entirely on a dry run, which by contract
    # writes no state and — being the dev loop — should not do third-party I/O.
    state_dir = getattr(config, "STATE_DIR", None)
    rates: dict[str, float] = {"EUR": 1.0}
    if not dry_run and state_dir is not None:
        try:
            rates = fx.get_rates(
                fx.cache_path(state_dir),
                ttl_hours=getattr(config, "FX_TTL_HOURS", 12),
                fallback=getattr(config, "FX_FALLBACK_RATES", None),
            )
            logger.debug("FX rates (EUR per unit): %s", rates)
        except Exception:
            # get_rates is already defensive; this is belt and braces so that no
            # currency hiccup can ever cost us a scrape run.
            logger.exception("FX refresh failed — continuing without rates")

    # Streaming notifiers get each site's events as soon as it finishes; the
    # rest get the whole run's events once, below. A notifier sits in exactly one
    # of the two lists, so no event reaches a channel twice.
    # getattr: a notifier is duck-typed — anything with notify() works.
    streaming = [n for n in (notifiers or []) if getattr(n, "streaming", False)]
    digest = [n for n in (notifiers or []) if not getattr(n, "streaming", False)]

    def stream(events: list[Event]) -> None:
        # Runs on this (the calling) thread, between two completed sites — so
        # sends stay serial, exactly as they were at the end of the run.
        for notifier in streaming:
            try:
                notifier.notify(events)
            except Exception:
                logger.exception("Notifier %s failed", type(notifier).__name__)

    max_workers = max(1, int(getattr(config, "MAX_CONCURRENT_SITES", 1) or 1))
    for events, report in _scrape_all(
        scrapers, store, config, dry_run, max_workers, rates,
        on_site_done=stream if streaming else None,
    ):
        all_events.extend(events)
        # A closed site leaves no timing and no alarm, only a note for the board
        # — see _safe_run_one. Its events list is empty, so extending above is a
        # no-op.
        if report.closed:
            closed.append(report.site)
            continue
        reports.append(report)
        if report.error is not None:
            errors[report.site] = report.error

    # Feed this run's timings back in for the next run's dispatch order. Written
    # once here, on this thread, rather than by each worker — one small shared
    # file, so there is nothing to race over. A failed site reports None, which
    # keeps its last good duration and flags it to be scheduled first next time.
    # Skipped on dry-run, which is documented as never writing state; it still
    # *reads* whatever is on disk, so the dev loop is scheduled just as well.
    if not dry_run:
        store.save_timings(
            {r.site: (None if r.error is not None else r.duration) for r in reports}
        )

    if digest:
        for notifier in digest:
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
                min_failing_hours=config.ALARM_MIN_FAILING_HOURS,
            )
        except Exception:
            logger.exception("Alarm dispatch failed")

    logger.info(
        "Run done: %d event(s), %d site error(s)", len(all_events), len(errors)
    )
    return RunResult(events=all_events, errors=errors, reports=reports, closed=closed)
