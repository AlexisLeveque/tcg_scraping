"""Runner-level tests: the fetch -> filter -> diff -> save pipeline."""

from __future__ import annotations

import threading
import time
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import config
from scraper.base import BaseScraper, SiteClosed
from scraper.events import EventType
from scraper.models import Availability, Product
from scraper import registry
from scraper.notify.discord import DiscordNotifier
from scraper.registry import _REGISTRY, register
from scraper.runner import _dispatch_order, _outside_active_hours, _throttled, run
from scraper.state import SiteTiming, StateStore


def _seed_attempt(state_dir, site: str, ago: timedelta) -> None:
    """Record ``site``'s last attempt as ``ago`` in the past, so throttling can
    be tested against an arbitrary age without waiting."""
    StateStore(state_dir).mark_attempt(site, datetime.now(timezone.utc) - ago)

STUB_NAME = "runner_stub"

#: Extra stub names registered by :func:`_register_stub` (the concurrency tests
#: need several sites at once), torn down alongside STUB_NAME.
_EXTRA_STUBS: set[str] = set()


@pytest.fixture(autouse=True)
def _clean_registry():
    """Drop the stub scrapers after each test so they never leak into the
    process-global registry and pollute other tests."""
    yield
    _REGISTRY.pop(STUB_NAME, None)
    for name in _EXTRA_STUBS:
        _REGISTRY.pop(name, None)
    _EXTRA_STUBS.clear()


def _make_scraper(products: list[Product]):
    """Register a throwaway scraper that yields the given products."""

    @register
    class _StubScraper(BaseScraper):
        name = STUB_NAME
        base_url = "http://stub"

        def fetch(self):
            yield from products

    return _StubScraper


def _register_stub(name: str, fetch):
    """Register an extra throwaway scraper called ``name`` running ``fetch()``.

    Unlike :func:`_make_scraper` this takes a callable, so a test can make a
    site block, sleep or raise — which is how the concurrency tests observe what
    the runner is doing.
    """
    _EXTRA_STUBS.add(name)
    return register(
        type(
            f"_Stub_{name}",
            (BaseScraper,),
            {
                "name": name,
                "base_url": f"http://{name}",
                "fetch": lambda self: fetch(),
            },
        )
    )


def _product(site: str) -> Product:
    """A minimal tracked (keyword-matching) product for stub site ``site``."""
    return Product(
        id=f"{site}-1",
        name=f"Booster Pokémon {site}",
        url=f"http://{site}/1",
        price="9,99 €",
        availability=Availability.IN_STOCK,
    )


def test_duplicate_product_across_pools_fires_once(tmp_path, monkeypatch):
    """A product yielded twice in one fetch (e.g. it appears in two listing
    pools) must produce exactly one event, not one per occurrence — otherwise
    the notifier's "N ×" count is inflated while Discord shows a single card."""
    _make_scraper(
        [
            Product(
                id="42",
                name="Booster Pokémon",
                url="http://stub/42-booster",
                price="35,99 €",
                availability=Availability.IN_STOCK,
            ),
            # Same product, second listing pool — same id + url.
            Product(
                id="42",
                name="Booster Pokémon",
                url="http://stub/42-booster",
                price="35,99 €",
                availability=Availability.IN_STOCK,
            ),
        ]
    )

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    store = StateStore(tmp_path)
    # Seed a previous snapshot so the availability transition is BACK_IN_STOCK
    # (not a first-run NEW), matching the reported scenario.
    store.save(
        STUB_NAME,
        {"42": {"price": "35,99 €", "availability": "out_of_stock"}},
    )

    result = run(config, sites=[STUB_NAME], dry_run=True)

    back_in_stock = [e for e in result.events if e.type == EventType.BACK_IN_STOCK]
    assert len(back_in_stock) == 1


def test_product_changing_twice_alerts_once(tmp_path, monkeypatch):
    """A pre-order re-opening *and* dropping in price is one alert, not two.

    Both changes are real, but the second card repeats the first: the price and
    the status are both on it. The alert is led by the availability change and
    carries the price change as `merged`, so nothing is lost — and the counts
    the log line and the status board report stay one per product.
    """
    _make_scraper(
        [
            Product(
                id="1",
                name="Booster Pokémon",
                url="http://stub/1",
                price="29,90 €",
                availability=Availability.PREORDER,
            )
        ]
    )
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    StateStore(tmp_path).save(
        STUB_NAME, {"1": {"price": "39,90 €", "availability": "out_of_stock"}}
    )

    result = run(config, sites=[STUB_NAME], dry_run=True)

    assert len(result.events) == 1
    assert result.events[0].type == EventType.PREORDER_OPEN
    assert result.events[0].merged == (EventType.PRICE_CHANGED,)
    assert result.reports[0].events == 1


def test_price_rise_is_shown_when_another_change_alerts(tmp_path, monkeypatch):
    """A restock that came back *dearer* still shows the old price.

    NOTIFY_PRICE_INCREASE governs what may **trigger** an alert, not what an
    alert may show. The restock was always going to fire, and a reader deciding
    whether to buy right now needs to see the price moved since they last looked
    — hiding it leaves a card whose price looks unchanged. The rise on its own is
    still dropped (test_runner_applies_price_increase_policy).
    """
    _make_scraper(
        [
            Product(
                id="1",
                name="Booster Pokémon",
                url="http://stub/1",
                price="49,90 €",
                availability=Availability.IN_STOCK,
            )
        ]
    )
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "NOTIFY_PRICE_INCREASE", False)
    StateStore(tmp_path).save(
        STUB_NAME, {"1": {"price": "39,90 €", "availability": "out_of_stock"}}
    )

    result = run(config, sites=[STUB_NAME], dry_run=True)

    assert [e.type for e in result.events] == [EventType.BACK_IN_STOCK]
    assert result.events[0].merged == (EventType.PRICE_CHANGED,)
    # ...and that is what makes the embed render the strikethrough.
    embed = DiscordNotifier(None)._embed(result.events[0])
    prix = next(f["value"] for f in embed["fields"] if f["name"] == "💴 Prix")
    assert prix == "~~39,90 €~~ → **49,90 €**"


@pytest.mark.parametrize(
    "notify_increase, expected",
    [(False, 0), (True, 1)],
)
def test_runner_applies_price_increase_policy(
    tmp_path, monkeypatch, notify_increase, expected
):
    """The runner must honour config.NOTIFY_PRICE_INCREASE: with it off a rise
    alerts nothing, with it on the old behaviour is back. Without this, dropping
    the filter from _run_one would go unnoticed."""
    products = [
        Product(
            id="1",
            name="Booster Pokémon",
            url="http://stub/1",
            price="39,99 €",
            availability=Availability.IN_STOCK,
        )
    ]
    _make_scraper(products)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "NOTIFY_PRICE_INCREASE", notify_increase)
    StateStore(tmp_path).save(
        STUB_NAME, {"1": {"price": "35,99 €", "availability": "in_stock"}}
    )

    result = run(config, sites=[STUB_NAME], dry_run=True)

    changed = [e for e in result.events if e.type == EventType.PRICE_CHANGED]
    assert len(changed) == expected


@pytest.mark.parametrize(
    "availability, notify_only_orderable, expected",
    [
        # Orderable states always alert, policy on or off.
        (Availability.IN_STOCK, True, 1),
        (Availability.PREORDER, True, 1),
        # UNKNOWN is ambiguous (the scraper couldn't parse it) -> benefit of the
        # doubt, it still alerts rather than silently going dark.
        (Availability.UNKNOWN, True, 1),
        # Only *provably* unbuyable states are suppressed with the policy on...
        (Availability.COMING_SOON, True, 0),
        (Availability.OUT_OF_STOCK, True, 0),
        # ...and alert again with the policy off.
        (Availability.COMING_SOON, False, 1),
        (Availability.OUT_OF_STOCK, False, 1),
    ],
)
def test_runner_applies_orderable_policy(
    tmp_path, monkeypatch, availability, notify_only_orderable, expected
):
    """With NOTIFY_ONLY_ORDERABLE on, a NEW event is dropped only for a product
    you provably can't act on (coming-soon / out-of-stock). Orderable states and
    the ambiguous UNKNOWN still alert; turning the policy off alerts regardless."""
    products = [
        Product(
            id="1",
            name="Booster Pokémon",
            url="http://stub/1",
            price="35,99 €",
            availability=availability,
        )
    ]
    _make_scraper(products)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "NOTIFY_ONLY_ORDERABLE", notify_only_orderable)
    # Seed unrelated prior state so this is NOT a first run (which would seed
    # silently) — product "1" is still new, so it diffs as NEW and the policy
    # applies. A real run (not dry-run) so the gate is active, not exempt.
    StateStore(tmp_path).save(
        STUB_NAME, {"seed": {"price": "1,00 €", "availability": "in_stock"}}
    )

    result = run(config, sites=[STUB_NAME], dry_run=False)

    new = [e for e in result.events if e.type == EventType.NEW]
    assert len(new) == expected


def test_dry_run_exempt_from_orderable_policy(tmp_path, monkeypatch):
    """--dry-run is the dev inspection loop, so the orderable policy must not hide
    coming-soon / out-of-stock products there — a scraper's availability mapping
    can't be verified against output that silently drops half the catalogue."""
    products = [
        Product(
            id="1",
            name="Booster Pokémon",
            url="http://stub/1",
            price="35,99 €",
            availability=Availability.OUT_OF_STOCK,
        )
    ]
    _make_scraper(products)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "NOTIFY_ONLY_ORDERABLE", True)

    result = run(config, sites=[STUB_NAME], dry_run=True)

    assert [e for e in result.events if e.type == EventType.NEW]


def test_runner_alerts_the_transition_into_orderable(tmp_path, monkeypatch):
    """The orderable policy must not swallow the *becoming*-orderable moment: a
    product that was out of stock and flips to in stock still alerts, because the
    event's product is orderable by then."""
    products = [
        Product(
            id="1",
            name="Booster Pokémon",
            url="http://stub/1",
            price="35,99 €",
            availability=Availability.IN_STOCK,
        )
    ]
    _make_scraper(products)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "NOTIFY_ONLY_ORDERABLE", True)
    StateStore(tmp_path).save(
        STUB_NAME, {"1": {"price": "35,99 €", "availability": "out_of_stock"}}
    )

    result = run(config, sites=[STUB_NAME], dry_run=False)

    back = [e for e in result.events if e.type == EventType.BACK_IN_STOCK]
    assert len(back) == 1


def test_first_run_seeds_silently_then_alerts_on_change(tmp_path, monkeypatch):
    """A brand-new site's first real run must emit no events (otherwise it
    floods Discord with its whole catalogue), but still persist state so that
    genuine changes on later runs do alert."""
    products = [
        Product(
            id="1",
            name="Booster Pokémon",
            url="http://stub/1",
            price="35,99 €",
            availability=Availability.IN_STOCK,
        ),
        Product(
            id="2",
            name="Display One Piece",
            url="http://stub/2",
            price="89,99 €",
            availability=Availability.PREORDER,
        ),
    ]
    _make_scraper(products)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    # First real run: no prior state -> seed baseline, alert nothing.
    first = run(config, sites=[STUB_NAME], dry_run=False)
    assert first.events == []
    assert StateStore(tmp_path).has_state(STUB_NAME)

    # Second run with a price *drop* on product 1 -> exactly that one alert.
    # (A rise would be suppressed by config.NOTIFY_PRICE_INCREASE.)
    products[0].price = "29,99 €"
    second = run(config, sites=[STUB_NAME], dry_run=False)
    changed = [e for e in second.events if e.type == EventType.PRICE_CHANGED]
    assert len(changed) == 1
    assert changed[0].product.id == "1"


def test_throttled_when_recent_and_configured(tmp_path):
    """A site in SITE_MIN_INTERVAL whose last attempt is younger than the drawn
    gap is skipped. Band (3600, 3600) makes the random draw deterministic."""
    store = StateStore(tmp_path)
    _seed_attempt(tmp_path, "phil", timedelta(minutes=5))
    cfg = SimpleNamespace(SITE_MIN_INTERVAL={"phil": (3600, 3600)})
    assert _throttled("phil", store, cfg) is True


def test_not_throttled_when_interval_elapsed(tmp_path):
    """Once the last attempt is older than the whole band, the site runs again."""
    store = StateStore(tmp_path)
    _seed_attempt(tmp_path, "phil", timedelta(hours=2))
    cfg = SimpleNamespace(SITE_MIN_INTERVAL={"phil": (1500, 2400)})
    assert _throttled("phil", store, cfg) is False


def test_not_throttled_when_unlisted_or_never_run(tmp_path):
    """A site absent from the table is never throttled (default behaviour), and
    a listed site with no attempt yet runs now so it can seed its baseline."""
    store = StateStore(tmp_path)
    # Unlisted site, even with a fresh attempt.
    _seed_attempt(tmp_path, "other", timedelta(seconds=1))
    assert _throttled("other", store, SimpleNamespace(SITE_MIN_INTERVAL={})) is False
    # Listed but never attempted.
    cfg = SimpleNamespace(SITE_MIN_INTERVAL={"phil": (3600, 3600)})
    assert _throttled("phil", store, cfg) is False


def test_throttled_site_skipped_on_cron_path(tmp_path, monkeypatch):
    """On the default (no --site) real run, a recently-attempted throttled site
    is skipped whole: it produces no events and, crucially, no report — so the
    status board leaves its last-known entry untouched rather than flapping."""
    _make_scraper(
        [Product(id="1", name="Booster Pokémon", url="http://stub/1", price="9,99 €")]
    )
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "SITES", [STUB_NAME])
    monkeypatch.setattr(config, "SITE_MIN_INTERVAL", {STUB_NAME: (3600, 3600)})
    _seed_attempt(tmp_path, STUB_NAME, timedelta(minutes=5))

    result = run(config, sites=None, dry_run=False)

    assert result.events == []
    assert [r.site for r in result.reports] == []


def test_failed_managed_site_still_backs_off(tmp_path, monkeypatch):
    """The whole point of gating on last *attempt*: a throttled site whose fetch
    FAILS must still be throttled next run, not re-hit every 5 min. A success-
    based clock would never advance on failure and would hammer a blocked host —
    exactly the Akamai scenario this feature exists to prevent."""

    @register
    class _BoomScraper(BaseScraper):
        name = STUB_NAME
        base_url = "http://stub"

        def fetch(self):
            raise RuntimeError("403 Forbidden")

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "SITES", [STUB_NAME])
    monkeypatch.setattr(config, "SITE_MIN_INTERVAL", {STUB_NAME: (3600, 3600)})

    # First run: attempted, fetch fails -> recorded as an error, but the attempt
    # clock is stamped regardless.
    first = run(config, sites=None, dry_run=False)
    assert STUB_NAME in first.errors
    assert StateStore(tmp_path).last_attempt(STUB_NAME) is not None

    # Second run 5 min-equivalent later: it must now be throttled OUT despite
    # having failed (never succeeded) — i.e. it backs off, not hammers.
    second = run(config, sites=None, dry_run=False)
    assert second.errors == {}
    assert [r.site for r in second.reports] == []


#: Mon–Fri 08:00–17:59, the philibert window — as (weekdays, start, end).
_WORKING_HOURS = ({0, 1, 2, 3, 4}, 8, 18)


def _at(day: int, hour: int) -> datetime:
    """A local-time datetime on the given weekday (Mon=0) at the given hour.

    2026-08-03 is a Monday, so adding ``day`` lands on that weekday.
    """
    return datetime(2026, 8, 3 + day, hour, 30).astimezone()


@pytest.mark.parametrize(
    "day,hour,outside",
    [
        (2, 10, False),  # Wednesday mid-morning: the normal case
        (0, 8, False),   # Monday 08:30 — the window opens at 08:00 inclusive
        (4, 17, False),  # Friday 17:30 — still in; the range ends AT 18:00
        (4, 18, True),   # Friday 18:30 — half-open range, so 18:xx is out
        (2, 7, True),    # Wednesday 07:30 — before opening
        (2, 3, True),    # Wednesday 03:30 — the middle of the night
        (5, 10, True),   # Saturday, inside the hours but not a working day
        (6, 10, True),   # Sunday, same
    ],
)
def test_active_hours_window(day, hour, outside):
    """The window gates on weekday AND hour, with a half-open hour range."""
    cfg = SimpleNamespace(SITE_ACTIVE_HOURS={"phil": _WORKING_HOURS})
    assert _outside_active_hours("phil", cfg, _at(day, hour)) is outside


def test_no_active_hours_means_always_active():
    """A site absent from the table runs at any hour — the default is unchanged,
    so adding this feature can't quietly put the other 40 sites to sleep."""
    cfg = SimpleNamespace(SITE_ACTIVE_HOURS={"phil": _WORKING_HOURS})
    assert _outside_active_hours("other", cfg, _at(6, 3)) is False
    # And a config predating the setting entirely (getattr fallback).
    assert _outside_active_hours("phil", SimpleNamespace(), _at(6, 3)) is False


@pytest.mark.parametrize(
    "window",
    [
        (set(), 8, 18),          # no weekday can ever match
        ({0, 1, 2}, 22, 6),      # inverted range: NOT wrapped, so never matches
        ({0, 1, 2}, 8, 8),       # empty half-open range
        ({0, 1, 2}, -1, 18),     # hour out of range
        ({0, 1, 2}, 8, 25),      # ditto
        ({0, 1, 2}, 8),          # wrong arity — the easy hand-edit typo
        "8-18",                  # not a tuple at all
    ],
)
def test_malformed_window_fails_open(window, caplog):
    """A malformed entry must neither raise nor silently sleep.

    Raising would abort the WHOLE run: this is called from the serial dispatch
    loop, outside _run_one's per-site try/except, so one typo would take all ~40
    sites down. Sleeping forever is just as bad and quieter — a skipped site
    emits no report, so the status board would keep showing it 🟢 from its last
    good run, with no alarm. So: log, and leave the site unrestricted."""
    cfg = SimpleNamespace(SITE_ACTIVE_HOURS={"phil": window})
    with caplog.at_level("ERROR"):
        assert _outside_active_hours("phil", cfg, _at(2, 3)) is False
    assert "malformed SITE_ACTIVE_HOURS" in caplog.text


def _window_excluding_now() -> tuple[set[int], int, int]:
    """An every-weekday window whose HOUR range excludes the current hour.

    Driving the runner-level skip through the *hour* branch matters: that is the
    branch that fires ~14×/day for philibert, and a weekday-only test would stay
    green if it ever short-circuited."""
    hour = datetime.now().astimezone().hour
    return ({0, 1, 2, 3, 4, 5, 6}, 0, hour) if hour else ({0, 1, 2, 3, 4, 5, 6}, 1, 24)


def _window_including_now() -> tuple[set[int], int, int]:
    """An every-weekday window containing exactly the current hour."""
    hour = datetime.now().astimezone().hour
    return ({0, 1, 2, 3, 4, 5, 6}, hour, hour + 1)


def test_out_of_hours_site_skipped_without_advancing_the_clock(tmp_path, monkeypatch):
    """Outside its window the site is skipped whole (no events, no report) and —
    the part that matters — records NO attempt. Stamping one would make the first
    run after the window opens throttle itself against a fetch that never
    happened, delaying the day's first scrape by a whole interval."""
    _make_scraper(
        [Product(id="1", name="Booster Pokémon", url="http://stub/1", price="9,99 €")]
    )
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "SITES", [STUB_NAME])
    monkeypatch.setattr(config, "SITE_MIN_INTERVAL", {STUB_NAME: (1500, 2100)})
    monkeypatch.setattr(config, "SITE_ACTIVE_HOURS", {STUB_NAME: _window_excluding_now()})

    result = run(config, sites=None, dry_run=False)

    assert result.events == []
    assert [r.site for r in result.reports] == []
    assert StateStore(tmp_path).last_attempt(STUB_NAME) is None


def test_out_of_days_site_skipped(tmp_path, monkeypatch):
    """The weekday branch reaches the same skip — every day but today."""
    _make_scraper(
        [Product(id="1", name="Booster Pokémon", url="http://stub/1", price="9,99 €")]
    )
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "SITES", [STUB_NAME])
    other_days = {0, 1, 2, 3, 4, 5, 6} - {datetime.now().astimezone().weekday()}
    monkeypatch.setattr(config, "SITE_ACTIVE_HOURS", {STUB_NAME: (other_days, 0, 24)})

    result = run(config, sites=None, dry_run=False)

    assert [r.site for r in result.reports] == []


def test_in_hours_site_runs_normally(tmp_path, monkeypatch):
    """Inside the window the site behaves exactly as an unwindowed one."""
    _make_scraper(
        [Product(id="1", name="Booster Pokémon", url="http://stub/1", price="9,99 €")]
    )
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "SITES", [STUB_NAME])
    # Pinned rather than inherited: the assertion below is about the window, so
    # it must not quietly depend on the real config never gaining a stub key.
    monkeypatch.setattr(config, "SITE_MIN_INTERVAL", {})
    monkeypatch.setattr(config, "SITE_ACTIVE_HOURS", {STUB_NAME: _window_including_now()})

    result = run(config, sites=None, dry_run=False)

    assert [r.site for r in result.reports] == [STUB_NAME]
    assert StateStore(tmp_path).last_attempt(STUB_NAME) is None  # not in the interval table


def test_explicit_site_bypasses_active_hours(tmp_path, monkeypatch):
    """`--site X` means 'run X now' — a 3am debugging run must not be silently
    skipped, the same exemption the throttle interval already has."""
    _make_scraper(
        [Product(id="1", name="Booster Pokémon", url="http://stub/1", price="9,99 €")]
    )
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "SITE_ACTIVE_HOURS", {STUB_NAME: _window_excluding_now()})

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert [r.site for r in result.reports] == [STUB_NAME]


def test_real_schedule_tables_are_well_formed():
    """Both scheduling tables are keyed by site name and read with `.get()`, so a
    typo doesn't raise — it silently un-schedules the site (philibert back to 288
    fetches/day, which is what got it blocked). Check the real config's keys
    against the registry, and that each window is a sane half-open range."""
    registry.discover()
    known = set(registry._REGISTRY)
    for table in ("SITE_MIN_INTERVAL", "SITE_ACTIVE_HOURS"):
        for name in getattr(config, table, {}):
            assert name in known, f"{table} names an unregistered site: {name}"

    # The runtime fails a malformed window open (logged, site unrestricted) so a
    # typo can't abort the run or silently sleep a site; this keeps the committed
    # config from relying on that safety net in the first place.
    for name, window in config.SITE_ACTIVE_HOURS.items():
        weekdays, start, end = window
        assert weekdays and weekdays <= {0, 1, 2, 3, 4, 5, 6}, f"{name}: bad weekdays"
        assert 0 <= start < end <= 24, f"{name}: bad hour range"
        inside = _at(min(weekdays), start)  # first allowed weekday, opening hour
        assert _outside_active_hours(name, config, inside) is False, (
            f"{name}: window rejected as malformed at runtime"
        )


def test_explicit_site_bypasses_throttle(tmp_path, monkeypatch):
    """An explicit `--site` (sites=[...]) means 'run it now' — throttling only
    applies to the default cron path, so the site runs despite a recent attempt."""
    _make_scraper(
        [Product(id="1", name="Booster Pokémon", url="http://stub/1", price="9,99 €")]
    )
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "SITE_MIN_INTERVAL", {STUB_NAME: (3600, 3600)})
    _seed_attempt(tmp_path, STUB_NAME, timedelta(minutes=5))

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert [r.site for r in result.reports] == [STUB_NAME]


def test_dry_run_first_run_still_shows_products(tmp_path, monkeypatch):
    """Dry-run never writes state, so every dry-run looks like a first run; it
    must stay exempt from silent seeding so the dev inspection loop still sees
    the products as NEW."""
    _make_scraper(
        [Product(id="1", name="Booster Pokémon", url="http://stub/1", price="9,99 €")]
    )
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    result = run(config, sites=[STUB_NAME], dry_run=True)

    assert [e for e in result.events if e.type == EventType.NEW]
    assert not StateStore(tmp_path).has_state(STUB_NAME)


# --- concurrent site scraping ----------------------------------------------


def test_sites_are_scraped_concurrently(tmp_path, monkeypatch):
    """Three sites must genuinely overlap, not merely appear to.

    The barrier is the whole test: each site's fetch blocks until all three have
    arrived, so this can only complete if three workers are in flight at once. A
    serial runner deadlocks until the timeout and every site reports an error —
    there is no timing luck involved either way.
    """
    barrier = threading.Barrier(3, timeout=10)

    def _fetch(site: str):
        def inner():
            barrier.wait()
            return [_product(site)]

        return inner

    names = ["conc_a", "conc_b", "conc_c"]
    for name in names:
        _register_stub(name, _fetch(name))

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "MAX_CONCURRENT_SITES", 4)

    result = run(config, sites=names, dry_run=True)

    assert result.errors == {}
    assert [r.site for r in result.reports] == names
    assert len(result.events) == 3


def test_serial_when_concurrency_disabled(tmp_path, monkeypatch):
    """MAX_CONCURRENT_SITES = 1 restores the old fully serial run.

    Each site records how many fetches are in flight while it works; serially
    that can never exceed one.
    """
    lock = threading.Lock()
    in_flight = 0
    peak = 0

    def _fetch(site: str):
        def inner():
            nonlocal in_flight, peak
            with lock:
                in_flight += 1
                peak = max(peak, in_flight)
            time.sleep(0.02)
            with lock:
                in_flight -= 1
            return [_product(site)]

        return inner

    names = ["serial_a", "serial_b", "serial_c"]
    for name in names:
        _register_stub(name, _fetch(name))

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "MAX_CONCURRENT_SITES", 1)

    result = run(config, sites=names, dry_run=True)

    assert peak == 1
    assert [r.site for r in result.reports] == names


def test_results_keep_config_order_regardless_of_finish_order(
    tmp_path, monkeypatch
):
    """A fast site finishing first must not reorder the run's output.

    Reports feed the status board and events feed the notifiers; both should
    read the same run to run rather than reflecting whichever site was quickest.
    """

    def _slow():
        time.sleep(0.15)
        return [_product("order_slow")]

    _register_stub("order_slow", _slow)
    _register_stub("order_fast", lambda: [_product("order_fast")])

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "MAX_CONCURRENT_SITES", 4)

    names = ["order_slow", "order_fast"]
    result = run(config, sites=names, dry_run=True)

    assert [r.site for r in result.reports] == names
    assert [e.product.site for e in result.events] == names


def test_failure_isolation_survives_parallelism(tmp_path, monkeypatch):
    """One site blowing up must still not touch the others — the property the
    per-site try/except has always guaranteed, now that it runs on a worker
    thread where an escaping exception would surface far from its site."""
    _register_stub("iso_ok1", lambda: [_product("iso_ok1")])
    _register_stub("iso_boom", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    _register_stub("iso_ok2", lambda: [_product("iso_ok2")])

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "MAX_CONCURRENT_SITES", 4)

    names = ["iso_ok1", "iso_boom", "iso_ok2"]
    result = run(config, sites=names, dry_run=True)

    assert result.errors == {"iso_boom": "boom"}
    assert [r.site for r in result.reports] == names
    assert [r.error for r in result.reports] == [None, "boom", None]
    assert {e.product.site for e in result.events} == {"iso_ok1", "iso_ok2"}


class _Recorder:
    """A notifier that records every call: ``calls`` holds, per call, the list
    of sites whose events it was handed."""

    def __init__(self, streaming: bool, log: list | None = None, name: str = ""):
        self.streaming = streaming
        self.calls: list[list[str]] = []
        self._log = log
        self._name = name

    def notify(self, events):
        sites = [e.product.site for e in events]
        self.calls.append(sites)
        if self._log is not None:
            self._log.append((self._name, sites))


def test_streaming_notifier_gets_a_fast_site_before_the_slow_one_finishes(
    tmp_path, monkeypatch
):
    """The point of streaming: a fast site's alert must not wait for the slowest.

    The slow site's fetch blocks until the streaming notifier has received the
    fast site's events, so this can only pass if delivery happens *while* the
    slow site is still running. Without streaming (or with results collected in
    dispatch order) the slow site times out and reports an error — no timing
    luck either way.
    """
    delivered = threading.Event()

    class _Signal(_Recorder):
        def notify(self, events):
            super().notify(events)
            if any(e.product.site == "stream_fast" for e in events):
                delivered.set()

    def _slow():
        if not delivered.wait(timeout=10):
            raise RuntimeError("fast site's events were not streamed in time")
        return [_product("stream_slow")]

    # Slow listed (and, with no timings, dispatched) first: walking the futures
    # in dispatch order would block on it and deadlock this test.
    _register_stub("stream_slow", _slow)
    _register_stub("stream_fast", lambda: [_product("stream_fast")])

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "MAX_CONCURRENT_SITES", 4)

    streamer = _Signal(streaming=True)
    result = run(
        config, sites=["stream_slow", "stream_fast"], notifiers=[streamer],
        dry_run=True,
    )

    assert result.errors == {}
    assert streamer.calls == [["stream_fast"], ["stream_slow"]]
    # Streaming is a delivery detail: the run's own output keeps config order.
    assert [e.product.site for e in result.events] == ["stream_slow", "stream_fast"]


def test_each_event_reaches_each_notifier_exactly_once(tmp_path, monkeypatch):
    """A streaming notifier gets one call per site and nothing at the end; a
    digest notifier gets the whole run once, after the last site."""
    names = ["once_a", "once_b", "once_c"]
    for name in names:
        _register_stub(name, (lambda n: lambda: [_product(n)])(name))

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "MAX_CONCURRENT_SITES", 4)

    streamer = _Recorder(streaming=True)
    digest = _Recorder(streaming=False)
    run(config, sites=names, notifiers=[streamer, digest], dry_run=True)

    assert len(streamer.calls) == 3
    assert sorted(s for call in streamer.calls for s in call) == names
    assert digest.calls == [names]


def test_failing_streaming_notifier_breaks_nothing(tmp_path, monkeypatch):
    """A notifier raising mid-run (a Discord outage) must cost neither the other
    notifiers nor the remaining sites — the same isolation the end-of-run loop
    always had, now applied between sites. A failed site streams an empty list."""
    _register_stub("nfail_ok1", lambda: [_product("nfail_ok1")])
    _register_stub("nfail_boom", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    _register_stub("nfail_ok2", lambda: [_product("nfail_ok2")])

    class _Broken:
        streaming = True

        def notify(self, events):
            raise RuntimeError("discord down")

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "MAX_CONCURRENT_SITES", 4)

    names = ["nfail_ok1", "nfail_boom", "nfail_ok2"]
    streamer = _Recorder(streaming=True)
    digest = _Recorder(streaming=False)
    result = run(
        config, sites=names, notifiers=[_Broken(), streamer, digest], dry_run=True
    )

    assert result.errors == {"nfail_boom": "boom"}
    assert sorted(map(tuple, streamer.calls)) == [(), ("nfail_ok1",), ("nfail_ok2",)]
    assert digest.calls == [["nfail_ok1", "nfail_ok2"]]


def test_serial_run_streams_between_sites(tmp_path, monkeypatch):
    """The serial path (one worker, or ``--site X``) streams too: each site's
    events go out before the next site is even fetched."""
    log: list = []

    def _fetch(site: str):
        def inner():
            log.append(("fetch", site))
            return [_product(site)]

        return inner

    names = ["sstream_a", "sstream_b"]
    for name in names:
        _register_stub(name, _fetch(name))

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "MAX_CONCURRENT_SITES", 1)

    streamer = _Recorder(streaming=True, log=log, name="stream")
    digest = _Recorder(streaming=False, log=log, name="digest")
    run(config, sites=names, notifiers=[streamer, digest], dry_run=True)

    assert log == [
        ("fetch", "sstream_a"),
        ("stream", ["sstream_a"]),
        ("fetch", "sstream_b"),
        ("stream", ["sstream_b"]),
        ("digest", names),
    ]


def test_discord_notifier_is_a_digest_by_default():
    assert DiscordNotifier(None).streaming is False
    assert DiscordNotifier(None, streaming=True).streaming is True


def test_slowest_known_site_is_dispatched_first():
    """The run can't end before its slowest site does, so that site must start
    first rather than sit queued behind the quick ones — otherwise its cost is
    added to the tail (which is exactly what play-in, near the end of SITES,
    was doing)."""
    scrapers = [SimpleNamespace(name=n) for n in ["fast", "slow", "medium"]]
    timings = {
        "fast": SiteTiming(1.0),
        "slow": SiteTiming(40.0),
        "medium": SiteTiming(9.0),
    }

    order = _dispatch_order(scrapers, timings)

    assert [scrapers[i].name for i in order] == ["slow", "medium", "fast"]


def test_unknown_duration_sites_go_first_in_config_order():
    """A site with no timing yet might be the slow one, so it leads; ties keep
    config order so the dispatch is deterministic rather than arbitrary."""
    scrapers = [SimpleNamespace(name=n) for n in ["new_a", "known", "new_b"]]

    order = _dispatch_order(scrapers, {"known": SiteTiming(40.0)})

    assert [scrapers[i].name for i in order] == ["new_a", "new_b", "known"]


def test_site_that_failed_last_run_is_dispatched_first():
    """A failed site's recorded duration predicts nothing about the next run —
    the failure may have been a 403 in 0.1s or a host that hung for the full
    timeout — so it is scheduled like an unknown site: first.

    The case that matters is this one: a normally-*fast* site that starts
    failing. Keeping only its last good duration would leave it scheduled last,
    so if it were in fact hanging it would land squarely on the tail.
    """
    scrapers = [SimpleNamespace(name=n) for n in ["quick_but_broken", "slow_ok"]]
    timings = {
        "quick_but_broken": SiteTiming(0.5, failed=True),
        "slow_ok": SiteTiming(40.0),
    }

    order = _dispatch_order(scrapers, timings)

    assert [scrapers[i].name for i in order] == ["quick_but_broken", "slow_ok"]


def test_dispatch_order_does_not_leak_into_results(tmp_path, monkeypatch):
    """Scheduling is internal: reports and events must still come back in config
    order even when the run deliberately starts the sites in another one."""
    _register_stub("disp_fast", lambda: [_product("disp_fast")])
    _register_stub("disp_slow", lambda: [_product("disp_slow")])

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "MAX_CONCURRENT_SITES", 4)
    # disp_slow is listed second but known to be the slow one -> dispatched first.
    StateStore(tmp_path).save_timings({"disp_fast": 0.1, "disp_slow": 30.0})

    names = ["disp_fast", "disp_slow"]
    result = run(config, sites=names, dry_run=True)

    assert [r.site for r in result.reports] == names
    assert [e.product.site for e in result.events] == names


def test_run_records_timings_for_next_run(tmp_path, monkeypatch):
    """A real run must leave its timings behind, or the next run has nothing to
    schedule with."""
    _register_stub("dur_ok", lambda: [_product("dur_ok")])

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    run(config, sites=["dur_ok"], dry_run=False)

    recorded = StateStore(tmp_path).load_timings()["dur_ok"]
    assert recorded.seconds is not None and recorded.seconds >= 0
    assert recorded.failed is False


def test_failure_keeps_last_good_duration_and_flags_the_site(tmp_path, monkeypatch):
    """The scheduling hint must survive a failure rather than be overwritten by
    it: the stored duration stays the last *successful* one (so it is still
    right when the site recovers) and `failed` records that it can't be trusted
    for now."""
    store = StateStore(tmp_path)
    store.save_timings({"flappy": 42.0})

    _register_stub("flappy", lambda: (_ for _ in ()).throw(RuntimeError("boom")))
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    run(config, sites=["flappy"], dry_run=False)

    recorded = StateStore(tmp_path).load_timings()["flappy"]
    assert recorded.seconds == 42.0   # NOT the ~0s the failure took
    assert recorded.failed is True


def test_recovery_clears_the_failed_flag(tmp_path, monkeypatch):
    """Once a site works again its fresh duration is authoritative, so normal
    slowest-first ordering resumes instead of it leading every run forever."""
    store = StateStore(tmp_path)
    store.save_timings({"recovered": None})
    assert store.load_timings()["recovered"].failed is True

    _register_stub("recovered", lambda: [_product("recovered")])
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    run(config, sites=["recovered"], dry_run=False)

    assert StateStore(tmp_path).load_timings()["recovered"].failed is False


def test_dry_run_does_not_record_timings(tmp_path, monkeypatch):
    """Dry-run is documented as never writing state; the scheduling hint is no
    exception. It still *reads* what is there, so the dev loop is ordered too."""
    _make_scraper([_product(STUB_NAME)])
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    run(config, sites=[STUB_NAME], dry_run=True)

    assert StateStore(tmp_path).load_timings() == {}


def test_timings_merge_across_partial_runs(tmp_path, monkeypatch):
    """A `--site X` run (or one where sites were throttled out) must not wipe
    what we know about the sites it didn't touch."""
    store = StateStore(tmp_path)
    store.save_timings({"other_site": 12.0})

    _make_scraper([_product(STUB_NAME)])
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    run(config, sites=[STUB_NAME], dry_run=False)

    recorded = StateStore(tmp_path).load_timings()
    assert recorded["other_site"].seconds == 12.0
    assert STUB_NAME in recorded


def test_site_listed_twice_runs_once(tmp_path, monkeypatch):
    """`--site x --site x` (or a duplicate in SITES) must collapse to one run.

    Serially the duplicate was merely wasted work; concurrently both copies
    write the same state/<name>.json.tmp, so one os.replace loses the file and
    the site is reported as failed — a phantom alarm for a healthy site.
    """
    _make_scraper([_product(STUB_NAME)])
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "MAX_CONCURRENT_SITES", 4)

    result = run(config, sites=[STUB_NAME, STUB_NAME], dry_run=False)

    assert result.errors == {}
    assert [r.site for r in result.reports] == [STUB_NAME]


def test_parallel_sites_write_their_own_state(tmp_path, monkeypatch):
    """State is per-site JSON, so concurrent saves must not collide or bleed."""
    names = ["state_a", "state_b", "state_c"]
    for name in names:
        _register_stub(name, (lambda n: lambda: [_product(n)])(name))

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "MAX_CONCURRENT_SITES", 4)

    run(config, sites=names, dry_run=False)

    store = StateStore(tmp_path)
    for name in names:
        assert list(store.load(name)) == [f"{name}-1"]


# --- BaseScraper.absence_means_unavailable ---------------------------------
# Most sites list a sold-out product as out of stock, so a product missing from
# a run is a fetch gap and its snapshot is carried forward. A shop that *hides*
# unavailable products inverts that: there, absence is the out-of-stock signal.


def _absence_scraper(products, *, absence_means_unavailable: bool):
    @register
    class _AbsenceStub(BaseScraper):
        name = STUB_NAME
        base_url = "http://stub"

        def fetch(self):
            return iter(products)

    _AbsenceStub.absence_means_unavailable = absence_means_unavailable
    return _AbsenceStub


def _seed_two(tmp_path):
    """State holding two in-stock products at 29,90 €."""
    StateStore(tmp_path).save(
        STUB_NAME,
        {
            "1": {"price": "29,90 €", "availability": "in_stock"},
            "2": {"price": "29,90 €", "availability": "in_stock"},
        },
    )


def _still_here():
    return [
        Product(
            id="1",
            name="Booster Pokémon",
            url="http://stub/1",
            price="29,90 €",
            availability=Availability.IN_STOCK,
        )
    ]


def _restocked():
    return _still_here() + [
        Product(
            id="2",
            name="Display Pokémon",
            url="http://stub/2",
            price="29,90 €",
            availability=Availability.IN_STOCK,
        )
    ]


def test_missing_product_is_carried_forward_by_default(tmp_path, monkeypatch):
    """Default: absence is a fetch gap, so the snapshot survives untouched."""
    _absence_scraper(_still_here(), absence_means_unavailable=False)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    run(config, sites=[STUB_NAME], dry_run=False)

    saved = StateStore(tmp_path).load(STUB_NAME)
    assert saved["2"]["availability"] == "in_stock"


def test_missing_product_is_marked_out_of_stock_when_absence_means_unavailable(
    tmp_path, monkeypatch
):
    """Opt-in: absence is the sell-out signal, so the snapshot flips to OOS."""
    _absence_scraper(_still_here(), absence_means_unavailable=True)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    run(config, sites=[STUB_NAME], dry_run=False)

    saved = StateStore(tmp_path).load(STUB_NAME)
    assert saved["2"]["availability"] == "out_of_stock"
    # The rest of the snapshot is kept, so dedup history is not lost...
    assert saved["2"]["price"] == "29,90 €"
    # ...and the product still present this run is untouched.
    assert saved["1"]["availability"] == "in_stock"


def test_restock_at_the_same_price_alerts_when_absence_means_unavailable(
    tmp_path, monkeypatch
):
    """The bug this flag exists for: a sell-out then a restock at the old price.

    Carried forward verbatim, the returning product diffs equal to its stale
    in-stock snapshot and emits *nothing* — losing the single most valuable
    alert this project sends. Marking the absence OUT_OF_STOCK arms the
    transition, so the return fires BACK_IN_STOCK.
    """
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    # Run 1: product "2" has sold out and dropped out of the catalogue.
    _absence_scraper(_still_here(), absence_means_unavailable=True)
    _seed_two(tmp_path)
    result = run(config, sites=[STUB_NAME], dry_run=False)
    assert result.events == []  # a sell-out alerts nobody

    # Run 2: it is restocked, at exactly the price it left at.
    _REGISTRY.pop(STUB_NAME, None)
    _absence_scraper(_restocked(), absence_means_unavailable=True)
    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert [(e.type, e.product.id) for e in result.events] == [
        (EventType.BACK_IN_STOCK, "2")
    ]


def test_restock_at_the_same_price_is_silent_without_the_flag(tmp_path, monkeypatch):
    """The same sequence on the default: nothing fires.

    Documents why the opt-in is needed, and pins the carry-forward behaviour
    every other site relies on to survive a transient fetch gap.
    """
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    _absence_scraper(_still_here(), absence_means_unavailable=False)
    _seed_two(tmp_path)
    run(config, sites=[STUB_NAME], dry_run=False)

    _REGISTRY.pop(STUB_NAME, None)
    _absence_scraper(_restocked(), absence_means_unavailable=False)
    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert result.events == []


# --- FX refresh ------------------------------------------------------------
# The rates are refreshed once, serially, before dispatch. Two things must hold
# forever: it writes inside config.STATE_DIR (never the real state dir behind a
# test's back), and a dry run does not do it at all.


def test_fx_refresh_uses_the_configured_state_dir(tmp_path, monkeypatch):
    _make_scraper([])
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    seen: list = []

    def _spy(cache_path, **kwargs):
        seen.append(cache_path)
        return {"EUR": 1.0}

    monkeypatch.setattr("scraper.runner.fx.get_rates", _spy)
    run(config, sites=[STUB_NAME], notifiers=[])

    assert seen == [tmp_path / ".fx.json"]


def test_dry_run_does_not_refresh_fx(tmp_path, monkeypatch):
    """--dry-run writes no state and does no third-party I/O."""
    _make_scraper([])
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    def _boom(*args, **kwargs):  # pragma: no cover - must never run
        raise AssertionError("a dry run must not refresh the FX rates")

    monkeypatch.setattr("scraper.runner.fx.get_rates", _boom)
    run(config, sites=[STUB_NAME], dry_run=True)

    assert not (tmp_path / ".fx.json").exists()


# --- BaseScraper / SiteClosed ----------------------------------------------
# A shop whose owner deliberately closes the storefront (hakucards re-enables
# Shopify's password gate whenever he has nothing to sell) is not broken. The
# run is abandoned with no state write, no events and no error — so the alarm
# channel stays quiet and the status board shows the shop as closed.


def _closed_scraper(*, absence_means_unavailable: bool = True):
    @register
    class _ClosedStub(BaseScraper):
        name = STUB_NAME
        base_url = "http://stub"

        def fetch(self):
            raise SiteClosed("closed right now (password gate, HTTP 401)")
            yield  # pragma: no cover - makes fetch a generator, as a site's is

    _ClosedStub.absence_means_unavailable = absence_means_unavailable
    return _ClosedStub


def test_site_closed_is_not_reported_as_a_failure(tmp_path, monkeypatch):
    """No error ⇒ the alarm counters ignore it and the board doesn't flap red."""
    _closed_scraper()
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert result.errors == {}


def test_site_closed_reaches_the_board_and_nothing_else(tmp_path, monkeypatch):
    """Named for the status board, but no report: a report would record a
    0-second timing and read as a clean 0-product run."""
    _closed_scraper()
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert result.closed == [STUB_NAME]
    assert result.reports == []
    assert not (tmp_path / ".timings.json").exists()


def test_site_closed_leaves_the_catalogue_untouched(tmp_path, monkeypatch):
    """The whole point: a closure must not read as a catalogue-wide stockout.

    ``absence_means_unavailable`` is on — correct for this shop, where a product
    that leaves the catalogue has genuinely been withdrawn. But a *closed* shop
    served no catalogue at all, so absence carries no information. SiteClosed
    aborts before the runner's state-writing block, so both seeded products keep
    their snapshots verbatim.
    """
    _closed_scraper(absence_means_unavailable=True)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    run(config, sites=[STUB_NAME], dry_run=False)

    saved = StateStore(tmp_path).load(STUB_NAME)
    assert saved["1"]["availability"] == "in_stock"
    assert saved["2"]["availability"] == "in_stock"


def test_yielding_nothing_no_longer_floods_on_reopen(tmp_path, monkeypatch):
    """The failure SiteClosed was invented against, now closed from the core too.

    Same scraper, same flag, but the closure expressed as "no products" instead.
    Before 2026-10-03 the runner read every previously-seen product as missing
    and rewrote it OUT_OF_STOCK, so re-opening alerted the entire catalogue at
    once as BACK_IN_STOCK. An empty catalogue over a non-empty state is now a
    failed run, raised before the state-writing block, so nothing is rewritten.
    """
    _absence_scraper([], absence_means_unavailable=True)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    run(config, sites=[STUB_NAME], dry_run=False)

    saved = StateStore(tmp_path).load(STUB_NAME)
    assert saved["1"]["availability"] == "in_stock"
    assert saved["2"]["availability"] == "in_stock"


# --- empty catalogue -------------------------------------------------------
# A site that returns 0 products while its state holds some is broken (stale
# selectors, a re-themed shop, an anti-bot page) — givet went six weeks and
# play-in three days reading green. It must fail like any other broken site.


def test_empty_catalogue_over_a_known_one_is_a_failure(tmp_path, monkeypatch):
    _absence_scraper([], absence_means_unavailable=False)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert "catalogue vide" in result.errors[STUB_NAME]
    assert "2" in result.errors[STUB_NAME]  # how many the state knew
    assert result.events == []
    [report] = result.reports
    assert report.error is not None


def test_empty_catalogue_failure_alarms_through_the_debounce(tmp_path, monkeypatch):
    """The existing alarm path applies unchanged: recorded but silent while
    under the debounce, alarmed once the streak is old enough."""
    from scraper import alarm

    posts: list[str] = []
    monkeypatch.setattr(
        alarm, "post", lambda url, *, title, **kw: posts.append(title) or True
    )
    monkeypatch.setattr(config, "ALARM_MIN_FAILING_HOURS", 6)
    _absence_scraper([], absence_means_unavailable=False)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    def backdate(hours):
        tracked = alarm._load(tmp_path)
        start = datetime.now(timezone.utc) - timedelta(hours=hours)
        tracked[STUB_NAME]["first_seen"] = start.isoformat()
        alarm._save(tmp_path, tracked)

    run(config, sites=[STUB_NAME], dry_run=False, alarm_webhook="http://hook")
    assert posts == []
    backdate(5.9)  # just under the configured debounce: still silent
    run(config, sites=[STUB_NAME], dry_run=False, alarm_webhook="http://hook")
    assert posts == []
    backdate(6.1)  # just over: the next failing run alarms
    run(config, sites=[STUB_NAME], dry_run=False, alarm_webhook="http://hook")
    assert len(posts) == 1


def test_empty_first_run_is_not_a_failure(tmp_path, monkeypatch):
    """No state ⇒ nothing to compare with; a brand-new empty site stays quiet."""
    _absence_scraper([], absence_means_unavailable=False)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert result.errors == {}


def test_empty_catalogue_over_an_empty_state_is_not_a_failure(tmp_path, monkeypatch):
    """A state file that never held a product gives no reason to expect one."""
    _absence_scraper([], absence_means_unavailable=False)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    StateStore(tmp_path).save(STUB_NAME, {})

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert result.errors == {}


def test_empty_catalogue_fails_under_dry_run_too(tmp_path, monkeypatch):
    """A dry-run is how a fix is verified; a green "fetched 0" there would pass
    a broken fix. It writes nothing either way."""
    _absence_scraper([], absence_means_unavailable=True)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    result = run(config, sites=[STUB_NAME], dry_run=True)

    assert STUB_NAME in result.errors
    assert StateStore(tmp_path).load(STUB_NAME)["1"]["availability"] == "in_stock"


def test_empty_catalogue_ok_records_every_product_closed(tmp_path, monkeypatch):
    """pokecop: "no invitation open" is real content. The empty run must pass
    and mark everything closed, or the next re-opening diffs equal and is lost."""
    stub = _absence_scraper([], absence_means_unavailable=True)
    stub.empty_catalogue_ok = True
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert result.errors == {}
    saved = StateStore(tmp_path).load(STUB_NAME)
    assert saved["1"]["availability"] == "out_of_stock"
    assert saved["2"]["availability"] == "out_of_stock"


def test_pokecop_opts_out_of_the_empty_catalogue_guard():
    from sites.pokecop import Pokecop

    assert Pokecop.empty_catalogue_ok
    assert Pokecop.absence_means_unavailable


def test_a_partial_catalogue_is_not_an_empty_one(tmp_path, monkeypatch):
    """One product back is a real catalogue: absence semantics apply as before."""
    _absence_scraper(_still_here(), absence_means_unavailable=True)
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert result.errors == {}
    assert StateStore(tmp_path).load(STUB_NAME)["2"]["availability"] == "out_of_stock"


def test_site_closed_emits_no_events(tmp_path, monkeypatch):
    """Nothing reaches Discord for a routine closure."""
    _closed_scraper()
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert result.events == []


def test_an_ordinary_failure_still_reports_an_error(tmp_path, monkeypatch):
    """SiteClosed must not have widened the quiet path: a real break still alarms."""

    @register
    class _BrokenStub(BaseScraper):
        name = STUB_NAME
        base_url = "http://stub"

        def fetch(self):
            raise RuntimeError("boom")
            yield  # pragma: no cover

    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert STUB_NAME in result.errors


def test_site_closed_emits_no_report_at_all(tmp_path, monkeypatch):
    """No report ⇒ no green "0 vus" entry; the board hears of it via ``closed``.

    Emitting a report with `error=None` instead would fold in as a green
    "0 vus / 0 suivis" and refresh `last_success` every 5 minutes, so a shop
    whose gate never lifts would be indistinguishable from a healthy one — and
    from a scraper that silently stopped finding products.
    """
    _closed_scraper()
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert [r.site for r in result.reports] == []


def test_site_closed_does_not_clobber_the_recorded_timing(tmp_path, monkeypatch):
    """SiteReport.duration defaults to 0.0, and `error is None` on this path.

    So emitting a report would have written a *successful* zero-second timing
    over the site's real duration, pinning it to the end of _dispatch_order.
    Reporting nothing leaves it out of the merge entirely.
    """
    _closed_scraper()
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    _seed_two(tmp_path)
    store = StateStore(tmp_path)
    store.save_timings({STUB_NAME: 21.3})

    run(config, sites=[STUB_NAME], dry_run=False)

    assert store.load_timings()[STUB_NAME].seconds == 21.3


def _make_locking_scraper(products: list[Product], locked: set[str]):
    """Like :func:`_make_scraper`, but the fetch also reports ``locked`` ids the
    way :func:`scraper.woocommerce.iter_products` does."""

    @register
    class _LockingStub(BaseScraper):
        name = STUB_NAME
        base_url = "http://stub"

        def fetch(self):
            self.locked_ids.update(locked)
            yield from products

    return _LockingStub


def test_a_password_protected_product_is_graded_coming_soon_and_stays_silent(
    tmp_path, monkeypatch
):
    """minotaurejeux's 30 ans UPC (2026-10-11): listed in stock, refused by the
    cart without the shop's password. It must neither alert nor be recorded as
    orderable — and an unlocked neighbour in the same run must be untouched."""
    products = [
        Product(id="1", name="Coffret Pokémon UPC", url="http://stub/1",
                price="229,00 €", availability=Availability.IN_STOCK),
        Product(id="2", name="Coffret Pokémon ETB", url="http://stub/2",
                price="69,90 €", availability=Availability.IN_STOCK),
    ]
    _make_locking_scraper(products, {"1"})
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "NOTIFY_ONLY_ORDERABLE", True)
    StateStore(tmp_path).save(
        STUB_NAME, {"seed": {"price": "1,00 €", "availability": "in_stock"}}
    )

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert [e.product.id for e in result.events] == ["2"]
    saved = StateStore(tmp_path).load(STUB_NAME)
    assert saved["1"]["availability"] == "coming_soon"
    assert saved["2"]["availability"] == "in_stock"


def test_lifting_the_password_alerts_as_a_release(tmp_path, monkeypatch):
    """The run the shop removes the lock is the moment to buy: the product goes
    coming_soon -> in_stock, which must alert like any other release."""
    products = [
        Product(id="1", name="Coffret Pokémon UPC", url="http://stub/1",
                price="229,00 €", availability=Availability.IN_STOCK),
    ]
    _make_locking_scraper(products, set())
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)
    monkeypatch.setattr(config, "NOTIFY_ONLY_ORDERABLE", True)
    StateStore(tmp_path).save(
        STUB_NAME, {"1": {"price": "229,00 €", "availability": "coming_soon"}}
    )

    result = run(config, sites=[STUB_NAME], dry_run=False)

    assert [e.type for e in result.events] == [EventType.RELEASED]


def test_a_locked_sell_out_keeps_its_own_label(tmp_path, monkeypatch):
    """Only an orderable reading is overruled. A locked product the site already
    graded OUT_OF_STOCK stays so (all4play has three such displays), so its
    restock still reads BACK_IN_STOCK rather than RELEASED."""
    products = [
        Product(id="1", name="Display Pokémon", url="http://stub/1",
                price="229,00 €", availability=Availability.OUT_OF_STOCK),
    ]
    _make_locking_scraper(products, {"1"})
    monkeypatch.setattr(config, "STATE_DIR", tmp_path)

    run(config, sites=[STUB_NAME], dry_run=False)

    saved = StateStore(tmp_path).load(STUB_NAME)
    assert saved["1"]["availability"] == "out_of_stock"
