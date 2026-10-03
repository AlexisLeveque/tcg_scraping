"""VegaStore scraper — Shopify JSON API, fourteen hand-picked collections.

Unlike UltraJeux (HTML scraping), VegaStore is powered by Shopify and exposes a
clean ``products.json`` endpoint per collection — no HTML parsing needed.
Fourteen single-game, sealed-product collections are hardcoded (see the site
spec's "Request budget", and why broader collections like ``tous_nos_produits``
or merch collections like ``goodies`` are deliberately excluded), at one request
per collection. The shop's collections are hand-curated and overlap little, so
each one is there for products no other listing carries — the 2026-10-03
coverage audit found the French sealed catalogue (``carte_pokemon_francaises``,
158 products) had never been read at all.

Two things the plugin does beyond parsing, both measured on that collection:
the Pokémon collections carry their game into ``category`` for the products that
name none themselves (empty tags, title without "Pokémon"), and single/graded
cards — product type "Carte à l'unité" — are dropped, a class the central filter
cannot tell from sealed stock.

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

# Either game's name, read the way `filters.is_target` reads it (accent-folded).
_GAME_RE = re.compile(r"\bpokemon\b|\bone\W*piece\b")

# `carte_pokemon_francaises` mixes 16 single and graded cards in with its
# sealed stock, all typed "Carte à l'unité" — as are three "Deck prêt à jouer
# de 40 cartes" battle decks, which are sealed product and are kept on their
# `deck` token. Matched on the whole type, never a substring.
_SINGLE_TYPE = "carte a l'unite"
_DECK_RE = re.compile(r"\bdecks?\b")


def _is_single_card(p: dict) -> bool:
    """True for a single/graded card — a class the core cannot tell apart."""
    if normalize((p.get("product_type") or "").strip()) != _SINGLE_TYPE:
        return False
    return not _DECK_RE.search(normalize(p.get("title") or ""))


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

    # Hand-picked sealed-product collections (see the spec's "Request budget"),
    # each mapped to the game label it carries into ``category`` — or ``None``
    # to leave the game to the product's own title/tags. Note the preserved
    # typo `deck-de-comnbat` and the underscores in `carte_pokemon_japonaises`
    # / `carte_pokemon_francaises` — all the site's real handles (sic).
    #
    # The Pokémon collections are labelled because the shop does not reliably
    # tag them: "Pokébox - Méga Puissances FR" (in stock, in `booster` and
    # `coffret-pokemon`) and the four "Pack … 30 ans" have empty tags and no
    # game word in the title, so the central keyword gate dropped them. The
    # One Piece collections stay unlabelled: `booster-display-japonais` holds a
    # stray Pokémon display, which a forced label would mis-file.
    _collections: dict[str, str | None] = {
        # Pokémon
        "booster": "Pokémon",
        "coffret-pokemon": "Pokémon",
        "coffret-dresseur-delite-pokemon": "Pokémon",
        "display-pokemon": "Pokémon",
        "carte_pokemon_japonaises": "Pokémon",
        "deck-de-comnbat": "Pokémon",
        # Added 2026-10-03 (coverage audit): the shop files most of its French
        # sealed stock — displays, ~20 ETBs, UPCs, tripacks — under
        # `carte_pokemon_francaises` alone, so none of it was ever read; each
        # of the other three held products found in no other listing.
        "carte_pokemon_francaises": "Pokémon",
        "displays-cases-fr": "Pokémon",
        "boosters-bundle-fr-cn-jpn": "Pokémon",
        "30-ans-pokemon": "Pokémon",
        # One Piece
        "blister-booster-one-piece": None,
        "displays-one-piece-fr": None,
        "coffrets-decks-one-piece-fr-en": None,
        "booster-display-japonais": None,
    }

    def fetch(self) -> Iterable[Product]:
        for handle, game_label in self._collections.items():
            yield from self._scrape_collection(handle, game_label)

    def _scrape_collection(
        self, handle: str, game_label: str | None
    ) -> Iterable[Product]:
        """Fetch, paginate, and parse one collection's products.json.

        The guarded pagination loop (page cap + non-JSON handling) lives in the
        shared ``scraper.shopify`` helper; here we just parse each raw product.
        """
        for p in iter_collection_products(self, handle):
            product = self._parse_product(p, game_label)
            if product is not None:
                yield product

    def _parse_product(
        self, p: dict, game_label: str | None = None
    ) -> Product | None:
        product_id = str(p.get("id") or "")
        if not product_id:
            return None
        if _is_single_card(p):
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
        # Only when the product does not already name its game: an untagged
        # item gets its collection's label, a tagged one keeps its category
        # exactly as before.
        if game_label and not _GAME_RE.search(
            normalize(f"{p.get('title') or ''} {category}")
        ):
            category = f"{game_label}, {category}" if category else game_label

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
