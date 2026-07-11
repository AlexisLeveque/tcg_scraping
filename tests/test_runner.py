"""Runner-level tests: the fetch -> filter -> diff -> save pipeline."""

from __future__ import annotations

import pytest

import config
from scraper.base import BaseScraper
from scraper.events import EventType
from scraper.models import Availability, Product
from scraper.registry import _REGISTRY, register
from scraper.runner import run
from scraper.state import StateStore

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

    # Second run with a price change on product 1 -> exactly that one alert.
    products[0].price = "39,99 €"
    second = run(config, sites=[STUB_NAME], dry_run=False)
    changed = [e for e in second.events if e.type == EventType.PRICE_CHANGED]
    assert len(changed) == 1
    assert changed[0].product.id == "1"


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
