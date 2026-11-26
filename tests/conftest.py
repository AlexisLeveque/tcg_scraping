"""Make the project root importable so `import scraper` / `import sites` work."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from scraper import fx  # noqa: E402  (needs the path above)


@pytest.fixture(autouse=True)
def _fx_stays_offline(monkeypatch):
    """No test ever calls the FX endpoint.

    ``runner.run()`` refreshes the exchange rates before dispatch, so any test
    that drives a real run would otherwise make a live HTTPS call — and CI is
    network-free by design (see CLAUDE.md). Blocking the fetch here leaves the
    ladder in fx.get_rates to fall through to the cache or the fallback table,
    which is what an offline box does anyway. tests/test_fx.py injects its own
    ``fetch`` and is unaffected.
    """

    def _refuse():
        raise RuntimeError("FX network access is disabled in tests")

    monkeypatch.setattr(fx, "_default_fetch", _refuse)


@pytest.fixture(autouse=True)
def _cardmarket_stays_offline(monkeypatch):
    """Same guard for the Cardmarket archiver: tests inject their own fetch."""
    from scraper import cardmarket

    def _refuse(url, etag):
        raise RuntimeError("Cardmarket network access is disabled in tests")

    monkeypatch.setattr(cardmarket, "_default_fetch", _refuse)
