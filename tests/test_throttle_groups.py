"""Every Shopify scraper must declare `throttle_group = "shopify"`.

Shopify rate-limits per client IP across *all* stores, so an untagged Shopify
site spends the shared group's budget without queueing behind its clock — which
is exactly what took every Shopify site down when parallel scraping landed
(PR #66). The docs say to tag them; this makes forgetting fail CI instead of
Discord.

The check is deliberately source-based rather than behavioural: it needs to fire
for a site *added* without the tag, offline and without touching the network.
"""

from __future__ import annotations

import inspect
from pathlib import Path

import pytest

from scraper import registry

registry.discover()

# A module is talking to Shopify if it uses the shared helper or builds a
# `products.json` URL itself — the two ways every Shopify site here fetches.
_SHOPIFY_MARKERS = ("scraper.shopify", "products.json")


def _scrapers() -> list:
    return sorted(registry._REGISTRY.values(), key=lambda s: s.name)


def _looks_like_shopify(scraper) -> bool:
    try:
        source = Path(inspect.getsourcefile(scraper)).read_text(encoding="utf-8")
    except (TypeError, OSError):  # pragma: no cover - defensive
        return False
    return any(marker in source for marker in _SHOPIFY_MARKERS)


@pytest.mark.parametrize("scraper", _scrapers(), ids=lambda s: s.name)
def test_shopify_sites_declare_the_shopify_throttle_group(scraper):
    if not _looks_like_shopify(scraper):
        pytest.skip("not a Shopify site")
    assert scraper.throttle_group == "shopify", (
        f"{scraper.name} fetches Shopify but does not set "
        f'throttle_group = "shopify" (see ADDING_A_SITE.md)'
    )


def test_the_guard_actually_matches_some_sites():
    """Guard the guard: a broken marker would make every case skip silently."""
    tagged = [s for s in _scrapers() if s.throttle_group == "shopify"]
    assert len(tagged) >= 15
    assert all(_looks_like_shopify(s) for s in tagged)


def test_every_declared_group_has_a_configured_delay():
    """A typo'd group name would silently fall back to the per-host delay."""
    import config

    declared = {s.throttle_group for s in _scrapers() if s.throttle_group}
    assert declared <= set(config.THROTTLE_GROUP_DELAY)
