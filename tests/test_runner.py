"""Runner-level tests: the fetch -> filter -> diff -> save pipeline."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest

import config
from scraper.base import BaseScraper
from scraper.events import EventType
from scraper.models import Availability, Product
from scraper.registry import _REGISTRY, register
from scraper.runner import _throttled, run
from scraper.state import StateStore


def _seed_attempt(state_dir, site: str, ago: timedelta) -> None:
    """Record ``site``'s last attempt as ``ago`` in the past, so throttling can
    be tested against an arbitrary age without waiting."""
    StateStore(state_dir).mark_attempt(site, datetime.now(timezone.utc) - ago)

STUB_NAME = "runner_stub"


@pytest.fixture(autouse=True)
def _clean_registry():
    """Drop the stub scraper after each test so it never leaks into the
    process-global registry and pollutes other tests."""
    yield
    _REGISTRY.pop(STUB_NAME, None)


def _make_scraper(products: list[Product]):
    """Register a throwaway scraper that yields the given products."""

    @register
    class _StubScraper(BaseScraper):
        name = STUB_NAME
        base_url = "http://stub"

        def fetch(self):
            yield from products

    return _StubScraper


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
