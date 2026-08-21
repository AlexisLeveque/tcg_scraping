"""FX rates: the cache/TTL ladder, the API inversion, and to_eur.

Entirely offline — every test injects its own ``fetch`` callable, so nothing here
ever touches frankfurter.app.
"""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from scraper import fx

# What the API actually returns: units of X per 1 EUR.
PAYLOAD = {
    "amount": 1.0,
    "base": "EUR",
    "date": "2026-08-21",
    "rates": {"CHF": 0.94, "USD": 1.16},
}

FALLBACK = {"CHF": 1.06, "USD": 0.86}


class _Fetch:
    """A stand-in for the network call, counting how often it was used."""

    def __init__(self, payload=None, error: Exception | None = None):
        self.payload = payload
        self.error = error
        self.calls = 0

    def __call__(self):
        self.calls += 1
        if self.error is not None:
            raise self.error
        return self.payload


def _write_cache(path, rates: dict[str, float], *, age_hours: float) -> None:
    """Write a cache file whose timestamp is ``age_hours`` old (aware UTC)."""
    stamp = datetime.now(timezone.utc) - timedelta(hours=age_hours)
    path.write_text(
        json.dumps({"fetched_at": stamp.isoformat(), "rates": rates}),
        encoding="utf-8",
    )


def _get(path, fetch, ttl_hours=12, fallback=FALLBACK):
    return fx.get_rates(path, ttl_hours=ttl_hours, fallback=fallback, fetch=fetch)


# --- the cache ladder -------------------------------------------------------

def test_fresh_cache_never_fetches(tmp_path):
    cache = tmp_path / ".fx.json"
    _write_cache(cache, {"EUR": 1.0, "CHF": 1.05, "USD": 0.85}, age_hours=1)
    fetch = _Fetch(PAYLOAD)

    rates = _get(cache, fetch)

    assert fetch.calls == 0            # the whole point: no network at all
    assert rates == {"EUR": 1.0, "CHF": 1.05, "USD": 0.85}


def test_stale_cache_is_refetched_and_rewritten(tmp_path):
    cache = tmp_path / ".fx.json"
    _write_cache(cache, {"EUR": 1.0, "CHF": 9.99, "USD": 9.99}, age_hours=30)
    fetch = _Fetch(PAYLOAD)

    rates = _get(cache, fetch)

    assert fetch.calls == 1
    assert rates["CHF"] == pytest.approx(1 / 0.94)

    on_disk = json.loads(cache.read_text(encoding="utf-8"))
    assert on_disk["rates"]["CHF"] == pytest.approx(1 / 0.94)
    assert on_disk["rates"]["EUR"] == 1.0
    written_at = datetime.fromisoformat(on_disk["fetched_at"])
    assert written_at.tzinfo is not None        # aware UTC, like .attempts.json
    assert (datetime.now(timezone.utc) - written_at).total_seconds() < 60


def test_missing_cache_fetches_and_writes(tmp_path):
    cache = tmp_path / ".fx.json"
    fetch = _Fetch(PAYLOAD)

    rates = _get(cache, fetch)

    assert fetch.calls == 1
    assert cache.exists()
    assert rates["USD"] == pytest.approx(1 / 1.16)


def test_failed_fetch_falls_back_to_a_stale_cache(tmp_path):
    """Daily ECB rates barely drift, so an old rate beats no rate."""
    cache = tmp_path / ".fx.json"
    _write_cache(cache, {"EUR": 1.0, "CHF": 1.04, "USD": 0.88}, age_hours=240)
    fetch = _Fetch(error=RuntimeError("network down"))

    rates = _get(cache, fetch)

    assert fetch.calls == 1
    assert rates == {"EUR": 1.0, "CHF": 1.04, "USD": 0.88}


def test_no_cache_and_failed_fetch_uses_the_fallback(tmp_path):
    cache = tmp_path / ".fx.json"
    fetch = _Fetch(error=RuntimeError("network down"))

    rates = _get(cache, fetch)

    assert rates == {"EUR": 1.0, "CHF": 1.06, "USD": 0.86}
    assert not cache.exists()   # a fallback is never persisted


def test_no_cache_no_fetch_no_fallback_still_has_eur(tmp_path):
    rates = fx.get_rates(
        tmp_path / ".fx.json",
        ttl_hours=12,
        fallback=None,
        fetch=_Fetch(error=RuntimeError("boom")),
    )
    assert rates == {"EUR": 1.0}


# --- a corrupt cache counts as no cache -------------------------------------

# The timestamp is stamped in at *call* time, an hour old, so every case below
# is a cache that is still well inside the TTL. Hardcoding a date here would rot:
# once it aged past ttl_hours these cases would quietly start taking the
# stale-cache-refetch path and stop testing _read_cache's validation at all —
# still green, for the wrong reason.
@pytest.mark.parametrize(
    "template",
    [
        "not json at all {{{{",
        "[]",                                          # right JSON, wrong shape
        '{{"fetched_at": "{stamp}"}}',                 # no rates
        '{{"fetched_at": "{stamp}", "rates": {{}}}}',  # empty rates
        '{{"fetched_at": "nonsense", "rates": {{"CHF": 1.05}}}}',
        '{{"fetched_at": "{stamp}", "rates": {{"CHF": 0}}}}',
        '{{"fetched_at": "{stamp}", "rates": {{"CHF": -1.05}}}}',
        '{{"fetched_at": "{stamp}", "rates": {{"CHF": "x"}}}}',
        '{{"fetched_at": "{stamp}", "rates": {{"CHF": true}}}}',
    ],
)
def test_corrupt_cache_is_treated_as_absent(tmp_path, template):
    stamp = (datetime.now(timezone.utc) - timedelta(hours=1)).isoformat()
    cache = tmp_path / ".fx.json"
    cache.write_text(template.format(stamp=stamp), encoding="utf-8")
    fetch = _Fetch(PAYLOAD)

    rates = _get(cache, fetch)

    assert fetch.calls == 1                       # it refetched instead of raising
    assert rates["CHF"] == pytest.approx(1 / 0.94)


def test_corrupt_cache_and_failed_fetch_uses_the_fallback(tmp_path):
    cache = tmp_path / ".fx.json"
    cache.write_text("}{ garbage", encoding="utf-8")

    rates = _get(cache, _Fetch(error=RuntimeError("boom")))

    assert rates == {"EUR": 1.0, "CHF": 1.06, "USD": 0.86}


# --- the inversion (units-per-EUR in, EUR-per-unit out) ---------------------

def test_api_rate_is_inverted_on_ingest(tmp_path):
    """1 EUR = 0.94 CHF, so 1 CHF must come out worth *more* than 1 EUR."""
    rates = _get(tmp_path / ".fx.json", _Fetch({"rates": {"CHF": 0.94}}))

    assert rates["CHF"] == pytest.approx(1.0638, abs=1e-3)
    assert rates["CHF"] > 1
    assert fx.to_eur(100, "CHF", rates) > 100


def test_currency_keys_are_normalised(tmp_path):
    rates = _get(tmp_path / ".fx.json", _Fetch({"rates": {" chf ": 0.94}}))
    assert "CHF" in rates


# --- a malformed payload must not poison the cache --------------------------

@pytest.mark.parametrize(
    "payload",
    [
        {"amount": 1.0, "base": "EUR"},          # no rates key
        {"rates": {}},                           # empty rates
        {"rates": {"CHF": 0}},                   # zero -> division by zero
        {"rates": {"CHF": -0.94}},               # negative
        {"rates": {"CHF": "0.94"}},              # string, not a number
        {"rates": {"CHF": True}},                # bool sneaking past isinstance
        "totally not a dict",
        None,
    ],
)
def test_malformed_payload_is_treated_as_a_failed_fetch(tmp_path, payload):
    cache = tmp_path / ".fx.json"
    rates = _get(cache, _Fetch(payload))

    assert rates == {"EUR": 1.0, "CHF": 1.06, "USD": 0.86}   # the fallback
    assert not cache.exists()                                # nothing poisoned


def test_malformed_payload_keeps_a_stale_cache(tmp_path):
    cache = tmp_path / ".fx.json"
    _write_cache(cache, {"EUR": 1.0, "CHF": 1.04}, age_hours=100)

    rates = _get(cache, _Fetch({"rates": {"CHF": 0}}))

    assert rates == {"EUR": 1.0, "CHF": 1.04}
    on_disk = json.loads(cache.read_text(encoding="utf-8"))
    assert on_disk["rates"]["CHF"] == 1.04       # untouched


# --- to_eur -----------------------------------------------------------------

RATES = {"EUR": 1.0, "CHF": 1.06, "USD": 0.86}


def test_to_eur_converts_each_known_currency():
    assert fx.to_eur(50, "EUR", RATES) == pytest.approx(50.0)
    assert fx.to_eur(100, "CHF", RATES) == pytest.approx(106.0)
    assert fx.to_eur(100, "USD", RATES) == pytest.approx(86.0)


def test_to_eur_is_case_insensitive():
    assert fx.to_eur(100, "chf", RATES) == pytest.approx(106.0)
    assert fx.to_eur(100, " Usd ", RATES) == pytest.approx(86.0)


@pytest.mark.parametrize(
    "amount, currency",
    [
        (100, "GBP"),    # no rate for it — never guess
        (100, "JPY"),
        (100, None),     # scraper couldn't tell
        (None, "CHF"),   # no price yet
        (None, None),
    ],
)
def test_to_eur_returns_none_rather_than_guessing(amount, currency):
    assert fx.to_eur(amount, currency, RATES) is None


def test_to_eur_accepts_a_numeric_string_amount():
    assert fx.to_eur("100", "CHF", RATES) == pytest.approx(106.0)


def test_to_eur_returns_none_for_an_amount_that_is_not_a_number():
    """A raw price string is not a number — the contract is None, not a crash.

    ``Product.price`` is stored raw ("27,50 €"), so a caller walking a whole
    catalogue will hand one of these over sooner or later. One unparseable row
    must not take the run down with it.
    """
    assert fx.to_eur("27,50 €", "EUR", RATES) is None
    assert fx.to_eur(object(), "EUR", RATES) is None


def test_cache_path_follows_the_state_dir(tmp_path):
    """The cache moves with the state dir — it is not an import-time constant."""
    assert fx.cache_path(tmp_path) == tmp_path / fx.CACHE_FILENAME
    assert fx.cache_path(str(tmp_path)).name == ".fx.json"


def test_default_fetch_is_resolved_at_call_time(tmp_path, monkeypatch):
    """Patching ``fx._default_fetch`` takes effect — the offline guard depends
    on it (see the autouse fixture in tests/conftest.py)."""
    calls = []

    def _spy():
        calls.append(1)
        return {"rates": {"CHF": 0.94}}

    monkeypatch.setattr(fx, "_default_fetch", _spy)
    rates = fx.get_rates(tmp_path / ".fx.json", ttl_hours=12, fallback={"CHF": 1.06})

    assert calls == [1]
    assert rates["CHF"] == pytest.approx(1 / 0.94)


def test_a_naive_cache_timestamp_is_read_as_utc(tmp_path):
    """A hand-edited cache without a timezone must not crash the comparison."""
    cache = tmp_path / ".fx.json"
    stamp = datetime.now(timezone.utc).replace(tzinfo=None) - timedelta(hours=1)
    cache.write_text(
        json.dumps({"fetched_at": stamp.isoformat(), "rates": {"CHF": 1.04}}),
        encoding="utf-8",
    )
    fetch = _Fetch(PAYLOAD)

    rates = _get(cache, fetch)

    assert fetch.calls == 0                 # read as UTC, so still inside the TTL
    assert rates["CHF"] == pytest.approx(1.04)


def test_a_cache_stamped_in_the_future_is_refetched(tmp_path):
    """A wrong clock must not pin the rates forever.

    ``fetched_at`` ahead of now makes ``now - fetched_at`` negative, which is
    "younger than the TTL" by any naive comparison — so a box whose clock was
    days fast when it wrote the cache would never refresh again, even after the
    clock was fixed. Treat the future as stale.
    """
    cache = tmp_path / ".fx.json"
    _write_cache(cache, {"EUR": 1.0, "CHF": 9.99}, age_hours=-72)
    fetch = _Fetch(PAYLOAD)

    rates = _get(cache, fetch)

    assert fetch.calls == 1
    assert rates["CHF"] == pytest.approx(1 / 0.94)
