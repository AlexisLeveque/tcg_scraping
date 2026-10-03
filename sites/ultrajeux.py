"""UltraJeux pre-sale scraper — the reference implementation.

This is the worked example every new site scraper should follow: set ``name`` /
``base_url``, implement ``fetch()`` to yield ``Product`` objects, and let the core
engine handle filtering, dedup, change detection and notification.

Three listings per game (Pokémon ``jeu=4``, One Piece ``jeu=1031``):

- the pre-order catalogue (``preco=1``) and the new-releases catalogue
  (``nouveaute=1``), paginated to the end, so availability transitions
  (PREORDER → IN_STOCK) are detected as products graduate from one to the
  other;
- the first :data:`CATALOGUE_PAGES` pages of the game's whole catalogue, which
  the site sorts by release date, newest first. A product that has left the
  nouveautés window is still refreshed there for a while, so a sell-out and the
  restock after it stay visible. Before 2026-10-03 nothing covered that zone:
  Illustration Box IB-07/IB-08 and the ST31–ST36 starters kept their last
  in-window snapshot, so a restock could not alert. Older products still fall
  out of view (the full Pokémon catalogue is 26 pages) — a known, accepted gap.

The listings used to be ``jeu=0`` (every game, ~23 pages a run, 49 of 453
products tracked — Warhammer, board games, Lorcana…). Per game they cost ~11
pages and reach further. Scoping to the two games is choosing listings, not
filtering keywords: what is tracked is still decided by the core.

Accessories (portfolios, deck boxes, playmats, sleeves, binders, 4D Build
kits…) are dropped here, by the shop's own product type — the label it puts
above every tile — because the core cannot tell them from sealed product: their
titles name the game like everything else. See :data:`ACCESSORY_TYPES`.

Orderability is read off the tile: a tile whose only control is "Alertez-moi !"
cannot be ordered online, whatever its text says. "Disponible en Magasin"
(in-store stock only) is the common case — it used to fall through to
``PREORDER`` and alert as buyable.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

PRODUCT_ID_RE = re.compile(r"produit-(\d+)-")

LISTING_URL = "https://www.ultrajeux.com/cat.php?cat=0&jeu={jeu}"

# (jeu id, the game name the site appends to every type label on a tile).
GAMES: list[tuple[int, str]] = [
    (4, "Pokémon"),
    (1031, "One Piece Card Game"),
]

# How deep into each game's catalogue (20 tiles a page, newest release first)
# a run looks. A window, by design: the full Pokémon catalogue is 26 pages,
# too many for a 5-minute cadence.
CATALOGUE_PAGES = 3

# Safety cap on the paginated preco/nouveaute listings (1-2 pages each today).
MAX_PAGES = 10

# The shop's product types that are accessories or merchandise, not sealed
# product. Matched against the *whole* type label (the tile's category with the
# game name stripped), never as a substring: "Mini-Tin" is sealed, "TinCube"
# (a storage cube) is not.
ACCESSORY_TYPES = frozenset(
    {
        "Alcove Flip Box",
        "Boite Vide ETB",
        "Carnet",
        "Casquette, Sac, Accessoires",
        "Classeurs et/ou Feuilles",
        "Construction",
        "Deck Box illustrée",
        "Figurine",
        "Guides des joueurs ETB",
        "Malette de Rangement",
        "Pin's & Jetons",
        "Portfolio",
        "Portfolio A4 - 9 cases",
        "Portfolio A5 - 4 Cases",
        "Portfolio PROBINDER - 12 Cases",
        "Portfolio PROBINDER A4 - 9 Cases",
        "Poster",
        "Presentoir de Cartes",
        "Protèges Cartes Standard",
        "Réfléxion",
        "Tapis de Jeu",
        "Tapis de Souris",
        "TinCube",
    }
)


@register
class UltraJeux(BaseScraper):
    name = "ultrajeux"
    base_url = "https://www.ultrajeux.com"

    def fetch(self) -> Iterable[Product]:
        # The three listings overlap (a pre-order is also on catalogue page 1);
        # yield each product once.
        seen: set[str] = set()
        for jeu, game_name in GAMES:
            base = LISTING_URL.format(jeu=jeu)
            listings = [
                (f"{base}&preco=1", MAX_PAGES, False),
                (f"{base}&nouveaute=1", MAX_PAGES, False),
                (base, CATALOGUE_PAGES, True),
            ]
            for list_url, max_pages, is_window in listings:
                for product in self._scrape_listing(list_url, max_pages, is_window):
                    if product.id in seen:
                        continue
                    seen.add(product.id)
                    if self._is_accessory(product.category, game_name):
                        continue
                    yield product

    def _scrape_listing(
        self, list_url: str, max_pages: int = MAX_PAGES, is_window: bool = False
    ) -> Iterable[Product]:
        """Paginate through ``list_url`` and yield one Product per block.

        Stops at the last page, or at ``max_pages``: silently for the catalogue
        window (stopping there is the point), with a warning for a listing that
        is meant to be read to the end.
        """
        for page in range(1, max_pages + 1):
            html = self.get(f"{list_url}&page={page}")
            soup = self.soup(html)

            blocks = soup.select("div.block_produit")
            if not blocks:
                return

            for block in blocks:
                product = self._parse_block(block)
                if product is not None:
                    yield product

            # Stop when there is no "next page" link.
            if not soup.select_one("a[title='Page Suivante']"):
                return
        if not is_window:
            logger.warning(
                "[%s] %s hit the %d-page cap; listing may be truncated",
                self.name, list_url, max_pages,
            )

    @staticmethod
    def _is_accessory(category: str | None, game_name: str) -> bool:
        """True when the tile's product type is an accessory (whole-label match)."""
        label = (category or "").strip()
        if label.endswith(" " + game_name):
            label = label[: -len(game_name) - 1].strip()
        return label in ACCESSORY_TYPES

    def _parse_block(self, block) -> Product | None:
        title_tag = block.select_one("p.titre a")
        if not title_tag:
            # Navigation tile (e.g. game-hub page) — no product content.
            return None
        href = title_tag.get("href", "")
        product_id = self._extract_id(href)
        if not product_id:
            return None

        name = title_tag.get_text(strip=True)

        # Category: prefer the hyperlinked label; fall back to the span's own
        # text for game-hub pages where the span has no child <a>.
        cat_a = block.select_one("span.main_bloc_article_titre a")
        cat_span = block.select_one("span.main_bloc_article_titre")
        category = (cat_a or cat_span).get_text(strip=True) if (cat_a or cat_span) else ""

        price = self._parse_price(block)

        release_tag = block.select_one("p.disponibilite b")
        release = release_tag.get_text(strip=True) if release_tag else None

        # The product scan is sometimes absent on freshly-listed items (only a
        # country flag / "new" icon is present) — guard and leave None.
        img_tag = block.select_one("img.produit_scan")
        image_url = (
            self.absolute(img_tag["src"])
            if img_tag and img_tag.get("src")
            else None
        )

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            category=category,
            price=price,
            release=release,
            availability=self._availability(price, release, self._alert_only(block)),
            image_url=image_url,
        )

    @staticmethod
    def _extract_id(url: str) -> str | None:
        m = PRODUCT_ID_RE.search(url)
        return m.group(1) if m else None

    @staticmethod
    def _parse_price(block) -> str | None:
        """Extract the displayed (possibly discounted) price from a product block.

        Three structures are documented in the site spec:

        1. No price yet — ``span.prix`` absent; ``span.titre_pourcent`` holds
           the placeholder text ("Prix Bientôt Disponible").
        2. Normal price — ``span.prix`` holds the numeric string.
        3. Discounted price — both spans present; ``span.prix`` holds the
           after-discount price, ``span.titre_pourcent`` holds the badge
           ("Promo -10%").  **Check ``span.prix`` first** so discounted items
           return the price, not the badge.
        """
        prix_p = block.select_one("p.prix")
        if not prix_p:
            return None
        price_span = prix_p.select_one("span.prix")  # real price — check FIRST
        if price_span:
            return price_span.get_text(strip=True)
        # Fallback: "Prix Bientôt Disponible" text or whatever placeholder is there.
        tpc = prix_p.select_one("span.titre_pourcent")
        text = (tpc or prix_p).get_text(strip=True)
        return text or None

    @staticmethod
    def _alert_only(block) -> bool:
        """True when the tile offers "Alertez-moi !" and no add-to-cart.

        That is the shop saying "not orderable online". Only the *positive*
        signal counts: a tile with neither control (a markup change) is not
        read as unorderable, or a template change would silence every alert.
        """
        selector = block.select_one("p.selecteur")
        if selector is None:
            return False
        has_alert = any(
            (i.get("value") or "").strip().lower().startswith("alertez")
            for i in selector.select("input[type=button]")
        )
        has_cart = selector.select_one("input[type=submit]") is not None
        return has_alert and not has_cart

    @staticmethod
    def _availability(
        price: str | None, release: str | None, alert_only: bool = False
    ) -> Availability:
        """Derive availability from price wording, release text and the cart.

        Mapping (checked in this order):

        - No price, or price contains "bientôt"/"disponible"
          → ``COMING_SOON``  (placeholder "Prix Bientôt Disponible")
        - Release text "Indisponible" → ``OUT_OF_STOCK``
        - Release text "Disponible en Magasin" → ``OUT_OF_STOCK``: in-store
          stock only. Verified 2026-10-03 on produit-33282: the product page
          lists two Paris shops "Disponible" and offers no add-to-cart, only
          "Alertez-moi !" (its schema.org ``InStock`` is the shops' stock).
        - Tile offers only "Alertez-moi !" (``alert_only``): a dated release
          ("Sortie le …", "Disponible le …") → ``COMING_SOON`` (announced, cart
          not open), anything else → ``OUT_OF_STOCK``.
        - Bare release text "Disponible" → ``IN_STOCK``
        - "Sortie le …" / "Disponible le …" with a cart → ``PREORDER``
        """
        if not price:
            return Availability.COMING_SOON
        norm = price.lower()
        if "bientôt" in norm or "bientot" in norm or "disponible" in norm:
            return Availability.COMING_SOON
        # Has a real numeric price — refine state using the release text.
        norm_rel = " ".join((release or "").lower().split())
        if norm_rel in ("indisponible", "disponible en magasin"):
            return Availability.OUT_OF_STOCK
        if alert_only:
            if norm_rel.startswith(("sortie le", "disponible le")):
                return Availability.COMING_SOON
            return Availability.OUT_OF_STOCK
        if norm_rel == "disponible":
            return Availability.IN_STOCK
        # "Sortie le DD/MM/YYYY" and "Disponible le DD/MM/YYYY" → PREORDER
        return Availability.PREORDER
