"""Foreign-exchange rates, so prices in CHF/USD can be compared in real EUR.

Most of the catalogue is priced in euros, but a few shops sell in CHF or USD.
Anything that ranks or thresholds across sites (a "cheapest display" board, a
price history) has to speak one currency, and that currency is EUR.

Rates come from the ECB, via `frankfurter.app` — free, no API key, no account,
one request, refreshed once per business day. That cadence is why a long TTL and
a *very* forgiving degradation ladder are fine here: daily reference rates barely
move week to week, so a stale rate is enormously better than no rate.

**The convention, and the one thing that is easy to get backwards.** The API
answers in *units of X per 1 EUR* (``{"rates": {"CHF": 0.94}}`` means 1 EUR buys
0.94 CHF). Internally we store the **inverse** — *EUR per one unit of X* — so a
conversion to EUR is always a multiply (``100 CHF * 1.06 = 106 EUR``). The
inversion happens once, on ingest, in :func:`_rates_from_payload`; everything
downstream (the cache file, :func:`get_rates`, :func:`to_eur`) is EUR-per-unit.

Pure-ish and offline-testable: this module never imports ``config`` — the cache
path, the TTL and the fallback table are passed in by the caller, mirroring how
:mod:`scraper.deals` and :mod:`scraper.filters` take their settings as
arguments. The network call is injectable (``fetch=``) so every test is offline.
"""

from __future__ import annotations

import json
import logging
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

logger = logging.getLogger(__name__)

# ECB reference rates, published once per business day. One request, no key.
API_URL = "https://api.frankfurter.app/latest?from=EUR&to=CHF,USD"

# Deliberately short: this call sits in front of a scrape run, and a slow FX
# endpoint must never eat into the 5-minute cron window. A timeout just falls
# through to the cache/fallback ladder below.
DEFAULT_TIMEOUT = 8

# The base currency is 1.0 by definition and is never fetched or cached-in from
# the API payload (which excludes it).
BASE = "EUR"

# The cache lives in the state dir under this name, alongside the other two
# run-level side-files (.attempts.json, .timings.json). The *filename* lives here
# rather than in config, and the path is derived from whatever state dir the
# caller is using — exactly like StateStore does — so pointing a run at another
# state dir (a test's tmp_path, say) moves the FX cache with it instead of
# writing into the real one.
CACHE_FILENAME = ".fx.json"


def cache_path(state_dir) -> Path:
    """Where the FX cache lives for a given state directory."""
    return Path(state_dir) / CACHE_FILENAME


def _now() -> datetime:
    """Aware UTC now — matching state/.attempts.json, not the naive last_run."""
    return datetime.now(timezone.utc)


def _default_fetch() -> dict:
    """Fetch the raw API payload. Raises on any transport/HTTP error.

    Imported lazily so that a caller who only ever hits the cache (the common
    case: 12h TTL, ~288 runs a day) doesn't pay for the import.
    """
    import requests

    response = requests.get(API_URL, timeout=DEFAULT_TIMEOUT)
    response.raise_for_status()
    return response.json()


def _rates_from_payload(payload) -> dict[str, float]:
    """Convert an API payload into our EUR-per-unit table.

    The API gives *units per 1 EUR*; we store *EUR per unit*, so every rate is
    inverted here (``1 / rate``) and nowhere else. A payload missing ``rates``,
    or carrying a zero/negative/non-numeric rate, is rejected wholesale by
    raising — a partially-bogus table must not be written to the cache, where it
    would outlive the bad response by the whole TTL.
    """
    if not isinstance(payload, dict):
        raise ValueError("FX payload is not an object")
    raw = payload.get("rates")
    if not isinstance(raw, dict) or not raw:
        raise ValueError("FX payload has no usable 'rates'")

    rates: dict[str, float] = {BASE: 1.0}
    for currency, value in raw.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"FX rate for {currency!r} is not a number: {value!r}")
        if value <= 0:
            raise ValueError(f"FX rate for {currency!r} is not positive: {value!r}")
        rates[str(currency).strip().upper()] = 1.0 / float(value)
    return rates


def _read_cache(cache_path: Path) -> tuple[dict[str, float], datetime] | None:
    """Return ``(rates, fetched_at)`` from disk, or ``None``.

    Anything unreadable, unparseable or structurally wrong is treated as "no
    cache" rather than raised: a corrupt side-file must never break a run, and
    the next successful fetch overwrites it anyway.
    """
    try:
        with open(cache_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None

    raw = data.get("rates")
    if not isinstance(raw, dict) or not raw:
        return None
    rates: dict[str, float] = {}
    for currency, value in raw.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return None
        if value <= 0:
            return None
        rates[str(currency).strip().upper()] = float(value)
    rates.setdefault(BASE, 1.0)

    try:
        fetched_at = datetime.fromisoformat(str(data.get("fetched_at")))
    except (TypeError, ValueError):
        return None
    if fetched_at.tzinfo is None:  # tolerate a naive timestamp; assume UTC
        fetched_at = fetched_at.replace(tzinfo=timezone.utc)
    return rates, fetched_at


def _write_cache(cache_path: Path, rates: dict[str, float]) -> None:
    """Atomically write the cache; a disk error is swallowed and logged.

    Same best-effort pattern as ``StateStore._write_json``: this is a bookkeeping
    side-file whose loss costs one extra HTTP request, never a broken run.
    """
    path = Path(cache_path)
    tmp = path.with_name(path.name + ".tmp")  # same dir -> os.replace is atomic
    payload = {"fetched_at": _now().isoformat(), "rates": rates}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(payload, f, indent=2)
        os.replace(tmp, path)
    except OSError:
        logger.warning("Could not write the FX cache at %s", path, exc_info=True)


def get_rates(
    cache_path,
    *,
    ttl_hours: float,
    fallback: dict[str, float] | None = None,
    fetch=None,
) -> dict[str, float]:
    """Return EUR-per-unit rates, e.g. ``{"EUR": 1.0, "CHF": 1.06, "USD": 0.86}``.

    The degradation ladder, in order:

    1. a cache younger than ``ttl_hours`` is returned as-is — **no network**
       (a cache stamped in the future counts as stale, not as fresh);
    2. otherwise fetch, and on success write the cache and return the new rates;
    3. if the fetch fails but a stale cache exists, return the stale rates
       regardless of age (daily ECB rates barely drift);
    4. if there is no cache at all, return ``fallback`` (plus ``EUR: 1.0``);
    5. a corrupt cache file counts as "no cache" and never raises.

    ``fetch`` is a zero-argument callable returning the parsed API dict (or
    raising), injectable so tests never touch the network.
    """
    # Resolved here rather than as a default argument value, so that patching
    # ``fx._default_fetch`` (the test suite's offline guard) actually takes.
    fetch = fetch or _default_fetch
    path = Path(cache_path)
    cached = _read_cache(path)

    if cached is not None:
        rates, fetched_at = cached
        # The lower bound matters: a cache stamped in the *future* (a box whose
        # clock was wrong when it wrote, then corrected) gives a negative age,
        # which would read as "fresh" forever and pin the rates for good.
        age = _now() - fetched_at
        if timedelta(0) <= age < timedelta(hours=ttl_hours):
            return rates

    try:
        rates = _rates_from_payload(fetch())
    except Exception as exc:
        if cached is not None:
            logger.warning(
                "FX refresh failed (%s) — using the cached rates from %s",
                exc, cached[1].isoformat(),
            )
            return cached[0]
        logger.warning("FX refresh failed (%s) and no cache — using fallback", exc)
        out = {BASE: 1.0}
        out.update(
            {str(k).strip().upper(): float(v) for k, v in (fallback or {}).items()}
        )
        return out

    _write_cache(path, rates)
    return rates


def to_eur(amount, currency, rates: dict[str, float]) -> float | None:
    """Convert ``amount`` in ``currency`` to EUR, or ``None`` if we can't.

    ``None`` — never a guess — for a missing amount, a missing currency, a
    currency with no rate, or an amount that is not a number: a wrong number here would silently corrupt every
    comparison downstream, whereas ``None`` is visibly absent. Currency matching
    is case-insensitive.
    """
    if amount is None or currency is None:
        return None
    rate = rates.get(str(currency).strip().upper())
    if rate is None:
        return None
    try:
        return float(amount) * rate
    except (TypeError, ValueError):
        # A raw price string ("27,50 €") is not a number. The contract is "None,
        # never a guess", and the caller (a price recorder walking a whole
        # catalogue) must not die on one unparseable row.
        return None
