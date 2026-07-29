"""Every Shopify scraper must declare `throttle_group = "shopify"` and
`impersonate = "chrome"`.

Shopify rate-limits per client IP across *all* stores, so an untagged Shopify
site spends the shared group's budget without queueing behind its clock — which
is exactly what took every Shopify site down when parallel scraping landed
(PR #66). The docs say to tag them; this makes forgetting fail CI instead of
Discord.

The `impersonate` half is the same bargain for the same outbreak: Shopify's edge
was observed answering 429 to urllib3's TLS fingerprint and 200 to a Chrome one
at the same store seconds apart, so every Shopify site fetches via curl_cffi. An
untagged new site would silently fall back to urllib3 and 429 alone.

A third guard closes the gap the first two cannot see: both attributes are only
honoured by `BaseScraper.get`/`get_json`, so a site that reaches for
`self.http.get*()` declares them correctly and still bypasses both.

The checks are deliberately source-based rather than behavioural: they need to
fire for a site *added* without the tag, offline and without touching the
network.
"""

from __future__ import annotations

import inspect
import re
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


@pytest.mark.parametrize("scraper", _scrapers(), ids=lambda s: s.name)
def test_shopify_sites_fetch_with_a_browser_tls_fingerprint(scraper):
    if not _looks_like_shopify(scraper):
        pytest.skip("not a Shopify site")
    assert scraper.impersonate == "chrome", (
        f"{scraper.name} fetches Shopify but does not set "
        f'impersonate = "chrome" (see ADDING_A_SITE.md)'
    )


# `self.http.get* (...)` — the fetch methods that skip BaseScraper's policy.
# Non-fetching access (`self.http.session`, `self.http.timeout`) is harmless and
# deliberately not matched.
_BYPASS = re.compile(r"self\.http\.get(_text|_json)?\s*\(")


@pytest.mark.parametrize("scraper", _scrapers(), ids=lambda s: s.name)
def test_sites_fetch_through_basescraper_not_the_raw_http_client(scraper):
    """Declaring `impersonate`/`throttle_group` is useless if a site bypasses them.

    `BaseScraper.get`/`get_json` are what actually apply the two attributes; the
    client underneath defaults both to None. So `self.http.get_json(url)` reads
    as correct, passes the two guards above, and still fetches with urllib3's
    fingerprint outside the shared clock. `onepiece-cards` shipped exactly that
    and was the only Shopify site 429ed on 2026-07-29 while twenty peers were
    fine. Use `self.get(...)` / `self.get_json(...)`.
    """
    source = Path(inspect.getsourcefile(scraper)).read_text(encoding="utf-8")
    offenders = _BYPASS.findall(source)
    assert not offenders, (
        f"{scraper.name} calls self.http.get*() directly, which drops "
        f"impersonate and throttle_group — use self.get() / self.get_json()"
    )


def test_the_bypass_guard_would_catch_a_regression():
    """Guard the guard: a broken regex would pass every site silently."""
    assert _BYPASS.search("data = self.http.get_json(url)")
    assert _BYPASS.search("html = self.http.get_text(url)")
    assert _BYPASS.search("resp = self.http.get(url, timeout=5)")
    # The sanctioned forms must not trip it.
    assert not _BYPASS.search("data = self.get_json(url)")
    assert not _BYPASS.search("session = self.http.session")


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
