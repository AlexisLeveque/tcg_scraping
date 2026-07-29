"""BoostrClub scraper — Shopify ``products.json`` API (no HTML parsing).

Two requests per run — one per game collection (``pokemon`` and
``one-piece-card-game``), each ``limit=250`` (the Shopify storefront cap);
both fit in a single page today, so no pagination is performed. Availability
has no price gating (every listing, orderable or not, shows a real price):
the orderability signal is the first variant's ``available`` boolean, and a
parsed "Sortie : ..." release date (from the AI-generated ``body_html``)
refines it into COMING_SOON / OUT_OF_STOCK / PREORDER / IN_STOCK. See
specs/boostrclub.md for the full field mapping and availability rules.
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import date

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

_RELEASE_RE = re.compile(r"Sortie\s*:\s*([^<]+)")
_DATE_RE = re.compile(r"(\d{1,2})\s+(\w+)\s+(\d{4})")
_YEAR_RE = re.compile(r"^(\d{4})$")
_MONTHS = {
    "janvier": 1, "février": 2, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "août": 8, "aout": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "décembre": 12, "decembre": 12,
}


def _parse_release(text: str | None) -> date | None:
    if not text:
        return None
    text = text.strip()
    m = _DATE_RE.search(text)
    if m:
        d, mon, y = m.groups()
        month = _MONTHS.get(mon.lower())
        if month:
            try:
                return date(int(y), month, int(d))
            except ValueError:
                return None
    m = _YEAR_RE.match(text)
    if m:
        return date(int(m.group(1)), 12, 31)
    return None


def _variant_price(variant: dict) -> float:
    """Sort key: a variant with an unparseable price sorts last, never first."""
    try:
        return float(variant.get("price"))
    except (TypeError, ValueError):
        return float("inf")


@register
class BoostrClub(BaseScraper):
    name = "boostrclub"
    base_url = "https://www.boostrclub.com"
    # Shopify rate-limits per client IP across every store — see CLAUDE.md.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    # (collection handle, Game) — one request per game per run.
    _LISTINGS = [
        ("pokemon", Game.POKEMON),
        ("one-piece-card-game", Game.ONE_PIECE),
    ]

    def fetch(self) -> Iterable[Product]:
        for handle, game in self._LISTINGS:
            url = f"{self.base_url}/collections/{handle}/products.json?limit=250"
            data = json.loads(self.get(url))
            for item in data.get("products", []):
                product = self._parse_item(item, game)
                if product is not None:
                    yield product

    def _parse_item(self, item: dict, game: Game) -> Product | None:
        item_id = item.get("id")
        title = item.get("title")
        handle = item.get("handle")
        variants = item.get("variants") or []
        if not item_id or not title or not handle or not variants:
            return None

        # A listing can carry several variants (e.g. a "Shrink" bundle next to
        # the single item). Quote the cheapest *buyable* one — falling back to
        # the cheapest overall — so a dearer variant listed first neither hides
        # the real price nor makes a buyable product read as out of stock.
        available = any(v.get("available") for v in variants)
        candidates = [v for v in variants if v.get("available")] if available else variants
        variant = min(candidates, key=_variant_price)
        price_val = variant.get("price")
        price = f"{price_val} €" if price_val is not None and price_val != "" else None

        m = _RELEASE_RE.search(item.get("body_html") or "")
        release_text = m.group(1).strip() if m else None
        release_date = _parse_release(release_text)

        today = date.today()
        if available:
            availability = (
                Availability.PREORDER
                if release_date and release_date > today
                else Availability.IN_STOCK
            )
        else:
            availability = (
                Availability.OUT_OF_STOCK
                if release_date and release_date <= today
                else Availability.COMING_SOON
            )

        images = item.get("images") or []
        image_url = images[0].get("src") if images else None

        return Product(
            id=str(item_id),
            name=title,
            url=self.absolute(f"/products/{handle}"),
            game=game,
            category=item.get("product_type") or "",
            price=price,
            release=release_text,
            availability=availability,
            image_url=image_url,
        )
