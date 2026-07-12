"""VegaStore scraper — Shopify JSON API, ten hand-picked collections.

Unlike UltraJeux (HTML scraping), VegaStore is powered by Shopify and exposes a
clean ``products.json`` endpoint per collection — no HTML parsing needed. Ten
single-game, sealed-product-type collections are hardcoded (see the site spec's
"Request budget" for why exactly these ten, and why broader collections like
``tous_nos_produits`` or merch collections like ``goodies`` are deliberately
excluded): together they're the minimal covering set for Pokémon/One Piece
sealed TCG products, each already single-game, at one request per collection.

This store has no "coming soon / no price yet" placeholder like UltraJeux's
"Prix Bientôt Disponible" — every product always carries a real numeric price.
Orderability is governed by ``variants[0]["available"]``, combined with a
release-date regex on ``body_html`` to distinguish an open pre-order
(``PREORDER``) from an announced-but-not-yet-orderable item (``COMING_SOON``).
No live Pokémon/One Piece product currently exercises those two branches, but
they are kept as the forward-looking mechanism for the next real pre-order
announcement (see the spec's gotcha #1).
"""

from __future__ import annotations

import json
import re
from collections.abc import Iterable
from datetime import date

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

RELEASE_RE = re.compile(
    r"(?:sortie|disponible|dispo)\s*(?:le|:|pr[ée]vue(?:\s*le)?)?\s*:?\s*"
    r"(\d{1,2}(?:\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)|[/.]\d{1,2}[/.]\d{2,4}))",
    re.I,
)

_MONTHS_FR = {
    "janvier": 1, "fevrier": 2, "février": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "aout": 8, "août": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "decembre": 12, "décembre": 12,
}

PAGE_SIZE = 250  # Shopify's confirmed hard cap for products.json


@register
class VegaStore(BaseScraper):
    name = "vegastore"
    base_url = "https://www.vegastore.fr"

    # Hand-picked, single-game, sealed-product collections (see spec's
    # "Request budget" for why these 10 — and only these 10 — are fetched).
    # Note the preserved typo `deck-de-comnbat` and the underscore in
    # `carte_pokemon_japonaises` — both are the site's real handles (sic).
    _collections = [
        # Pokémon
        "booster", "coffret-pokemon", "coffret-dresseur-delite-pokemon",
        "display-pokemon", "carte_pokemon_japonaises", "deck-de-comnbat",
        # One Piece
        "blister-booster-one-piece", "displays-one-piece-fr",
        "coffrets-decks-one-piece-fr-en", "booster-display-japonais",
    ]

    def fetch(self) -> Iterable[Product]:
        for handle in self._collections:
            yield from self._scrape_collection(handle)

    def _scrape_collection(self, handle: str) -> Iterable[Product]:
        """Fetch and paginate ``handle``'s products.json (loop-until-short-page)."""
        page = 1
        while True:
            url = (
                f"{self.base_url}/collections/{handle}/products.json"
                f"?limit={PAGE_SIZE}&page={page}"
            )
            data = json.loads(self.get(url))
            products = data.get("products", [])
            for p in products:
                product = self._parse_product(p)
                if product is not None:
                    yield product
            if len(products) < PAGE_SIZE:
                break
            page += 1

    def _parse_product(self, p: dict) -> Product | None:
        product_id = str(p.get("id") or "")
        if not product_id:
            return None
        variants = p.get("variants") or []
        if not variants:
            return None
        v = variants[0]

        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images and images[0].get("src") else None

        tags = p.get("tags") or []
        category = ", ".join(tags) if tags else p.get("product_type", "")

        return Product(
            id=product_id,
            name=(p.get("title") or "").strip(),
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=self._availability(release, available),
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _availability(release: str | None, available: bool) -> Availability:
        if release and _is_future(release):
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK


def _is_future(release: str) -> bool:
    """Best-effort parse of a ``RELEASE_RE`` match into a date; True if it's
    still ahead of today.

    Two shapes come out of the regex: ``DD/MM/YYYY`` (or ``DD.MM.YYYY``,
    2-digit year allowed) and ``DD <month name>`` (no year — the site writes
    these for announcements made within the current year). For the bare-month
    form, assume the current year, rolling over to next year if that date has
    already passed this year (an announcement made in December for a January
    release, say). Any unparseable text degrades gracefully to "not future"
    (falls back to IN_STOCK/OUT_OF_STOCK) rather than raising.
    """
    from datetime import datetime

    release = release.strip()
    today = date.today()

    for fmt in ("%d/%m/%Y", "%d/%m/%y", "%d.%m.%Y", "%d.%m.%y"):
        try:
            return datetime.strptime(release, fmt).date() > today
        except ValueError:
            continue

    m = re.match(r"(\d{1,2})\s+([a-zà-ÿ]+)", release, re.I)
    if m:
        day = int(m.group(1))
        month = _MONTHS_FR.get(m.group(2).lower())
        if month:
            try:
                candidate = date(today.year, month, day)
            except ValueError:
                return False
            if candidate < today:
                candidate = date(today.year + 1, month, day)
            return candidate > today

    return False
