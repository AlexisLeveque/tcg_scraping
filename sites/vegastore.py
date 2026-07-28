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

import re
from collections.abc import Iterable
from datetime import date, datetime

from scraper.base import BaseScraper
from scraper.dates_fr import MONTHS_FR
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

RELEASE_RE = re.compile(
    r"(?:sortie|disponible|dispo)\s*(?:le|:|pr[ée]vue(?:\s*le)?)?\s*:?\s*"
    r"(\d{1,2}(?:\s+(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)|[/.]\d{1,2}[/.]\d{2,4}))",
    re.I,
)

# Month names come from `scraper.dates_fr`; its `is_future` is deliberately
# NOT reused here — it requires an explicit year, while this store's dominant
# form is a bare "DD <mois>" needing the no-rollover policy documented on
# `_is_future` below.


@register
class VegaStore(BaseScraper):
    name = "vegastore"
    base_url = "https://www.vegastore.fr"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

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
        """Fetch, paginate, and parse one collection's products.json.

        The guarded pagination loop (page cap + non-JSON handling) lives in the
        shared ``scraper.shopify`` helper; here we just parse each raw product.
        """
        for p in iter_collection_products(self, handle):
            product = self._parse_product(p)
            if product is not None:
                yield product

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
    2-digit year allowed) and ``DD <month name>`` (no year). For the bare-month
    form we assume the current year and require the date to be later *this*
    year — we deliberately do **not** roll a past-this-year date over to next
    year: a product page whose ``body_html`` still says "disponible le 5
    janvier" months after that release would otherwise be reported as a future
    pre-order forever (and eventually fire a spurious ``PREORDER_OPEN``). The
    cost is missing a rare December-announced-for-January pre-order, which is
    the safer trade-off (no false alert). Any unparseable text degrades
    gracefully to "not future" (falls back to IN_STOCK/OUT_OF_STOCK).
    """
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
        month = MONTHS_FR.get(normalize(m.group(2)))
        if month:
            try:
                return date(today.year, month, day) > today
            except ValueError:
                return False

    return False
