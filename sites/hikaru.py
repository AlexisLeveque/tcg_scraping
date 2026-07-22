"""Hikaru Distribution — Shopify ``products.json`` JSON API, no HTML scraping.

Three static, hand-picked collections cover both target games with zero
pagination overhead — the store carries 3000+ non-target products (accessories,
TOPPS, graded singles, Riftbound, …), so a site-wide ``/products.json`` crawl
would cost 12+ requests/run for no gain over these 3 targeted feeds. See
``specs/hikaru.md`` "Request budget".

- ``precommandes-pokemon`` (Pokémon-only pre-order pool) — 1 request.
- ``one-piece-card-game``  (everything One Piece)        — 1 request.
- ``nouveautes``           (mixed-game new arrivals)     — 1 request; catches
  the PREORDER→IN_STOCK graduation and brand-new in-stock items.

**``category`` is load-bearing for the two single-game collections.** 80% of
``precommandes-pokemon`` titles carry no "pokemon" text — just a set code
(``"Mega Pack - Nuit Noire - ME05"``) — so the central ``config.KEYWORDS``
filter (which matches on ``name + category``) would silently drop the very
pre-orders this scraper exists to catch. Both single-game collections are
single-game by construction, so we inject the known game into ``category`` (and
``product.game``) unconditionally for their items rather than trusting the
title. ``nouveautes`` is mixed, so its game is left to the central detector,
fed by the product's own tags. See ``specs/hikaru.md`` gotcha #2.

**Availability comes from Shopify's own ``variants[].available``, not the page's
pre-order widget.** Every product page runs a client-side Spurit "Preorder Now"
app, but its ``spo-*`` tags and JS config proved unreliable (identical across
products regardless of state, and one config blob was keyed to the wrong product
id). ``variants[].available`` already reflects Shopify's inventory computation —
the ground truth for "can this be added to cart right now" — so we use it plus a
plain-text "précommande" signal to split pending from open pre-orders. See
``specs/hikaru.md`` gotcha #1.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

# Whether an item is a pre-order *at all* (vs. plain sold-out / in-stock) — the
# literal word in the title or (tag-stripped) body. `available` then splits
# pending (COMING_SOON) from open (PREORDER).
PREORDER_RE = re.compile(r"pr[ée]commande", re.I)

_MONTH = (
    r"(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)"
)
_WEEKDAY = r"(?:lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche)"

# Best-effort release date out of body_html. This store writes the date many
# ways, so the trigger word is followed by an optional run of qualifiers and an
# optional weekday before the date itself. All five shapes below are real live
# strings — an earlier, tighter version matched only 17 of the 46 bodies that
# mention a date:
#   "Date de sortie : 24 juillet 2026"      (day month year)
#   "Date de sortie : Mai 2026"             (month year — no day)
#   "Sortie prévue : juin 2026"             (qualifier between trigger and date)
#   "Date de sortie officiel 13 Mars 2026"  ("officiel", not "officielle")
#   "disponible au Japon le 1 juillet 2026" (qualifier + "le")
#   "Date de sortie : Vendredi 17 Juillet 2026" (weekday before the day)
# A trailing date is always required, so prose like "les boosters sont sortie de
# display" still yields no match.
RELEASE_RE = re.compile(
    r"(?:date\s+de\s+sortie|sortie|disponible)"
    # Longest-first: "japonaise" must be tried before "japon", or the leftover
    # "aise" blocks the match.
    r"(?:\s+(?:officiel(?:le)?s?|pr[ée]vue?|japonais(?:e)?|au\s+japon|japon))*"
    r"\s*:?\s*(?:le\s+)?"
    rf"(?:{_WEEKDAY}\s+)?"
    r"("
    r"\d{1,2}[/.]\d{1,2}[/.]\d{2,4}"
    rf"|\d{{1,2}}\s+{_MONTH}(?:\s+\d{{4}})?"
    rf"|{_MONTH}\s+\d{{4}}"
    r")",
    re.I,
)

_TAG_STRIP_RE = re.compile(r"<[^>]+>")

# Game detection for the mixed `nouveautes` feed, run over the product's tags.
# Only the *game* is taken from tags — see `_category` for why the tags
# themselves must never reach `Product.category`.
_POKEMON_TAG_RE = re.compile(r"pok[ée]mon", re.I)
_ONE_PIECE_TAG_RE = re.compile(r"one[\s-]*piece", re.I)


def _game_label_from_tags(tags: list[str]) -> str:
    """Return the canonical game label a product's tags name, or ``""``.

    Pokémon is checked first only for determinism; no live product on this
    store carries tags for both games.
    """
    text = " ".join(tags)
    if _POKEMON_TAG_RE.search(text):
        return "Pokémon"
    if _ONE_PIECE_TAG_RE.search(text):
        return "One Piece"
    return ""

# handle -> forced game (single-game collection), or None for the mixed
# "nouveautes" feed whose game is left to the central detector. See gotcha #2.
#
# `nouveautes` is listed FIRST on purpose: an item can appear in both it and a
# single-game collection, and `fetch()` dedupes last-wins. `available` is a
# property of the variant, identical whichever collection endpoint serves it, so
# the merge never trades away fresher stock state — the only thing that differs
# is the game, and the single-game parse pins it explicitly (vs. `nouveautes`'
# tag-derived guess), so we let that pinned parse win by fetching it last.
_LISTINGS: dict[str, Game | None] = {
    "nouveautes": None,
    "precommandes-pokemon": Game.POKEMON,
    "one-piece-card-game": Game.ONE_PIECE,
}


@register
class Hikaru(BaseScraper):
    name = "hikaru"
    base_url = "https://hikarudistribution.com"

    def fetch(self) -> Iterable[Product]:
        """Fetch each collection and yield one Product per item, deduped by id.

        An item can appear in both ``nouveautes`` and a single-game collection,
        so accumulate by id and let the last listing win. ``nouveautes`` is
        fetched first (see ``_LISTINGS``) so the single-game parse — which pins
        the game explicitly rather than guessing it from tags — wins the merge.
        The guarded pagination loop (page cap + non-JSON handling) lives in the
        shared ``scraper.shopify`` helper.
        """
        by_id: dict[str, Product] = {}
        for handle, game in _LISTINGS.items():
            for raw in iter_collection_products(self, handle):
                product = self._parse_product(raw, game)
                if product is not None:
                    by_id[product.id] = product
        yield from by_id.values()

    def _parse_product(self, p: dict, forced_game: Game | None) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        Returns ``None`` when no stable ``id`` can be derived, when there are no
        variants, or when there is no handle (no working ``/products/`` URL to
        link) — skipping beats emitting junk.
        """
        product_id = str(p.get("id") or "")
        if not product_id:
            return None
        handle = p.get("handle")
        if not handle:
            return None
        variants = p.get("variants") or []
        if not variants:
            return None

        title = (p.get("title") or "").strip()
        # Strip tags once — both the pre-order signal and the release date read it.
        body = _TAG_STRIP_RE.sub(" ", p.get("body_html") or "")
        tags = p.get("tags") or []
        is_preorder = bool(PREORDER_RE.search(f"{body} {title}")) or any(
            t.lower() == "pre-order" for t in tags
        )
        # Any variant orderable ⇒ orderable: a multi-variant listing part-sold-out
        # is still purchasable (matches the gamesavenue/pika precedent).
        available = any(v.get("available") for v in variants)

        price = self._price(variants[0].get("price"))

        m = RELEASE_RE.search(body)
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0].get("src") if images and images[0].get("src") else None

        product = Product(
            id=product_id,
            name=title,
            url=f"{self.base_url}/products/{handle}",
            price=price,
            release=release,
            availability=self._availability(available, is_preorder),
            image_url=image_url,
            category=self._category(p, forced_game),
        )
        # Single-game collections are unambiguous — pin the game so the central
        # detector (which reads name+category) can't be fooled by a set-code-only
        # title. Left as Game.OTHER for `nouveautes`, where the runner detects it.
        if forced_game is not None:
            product.game = forced_game
        return product

    @staticmethod
    def _price(raw_price: str | None) -> str | None:
        """Format the variant price, treating a 0.00 placeholder as *no price*.

        This store lists not-yet-priced items at ``"0.00"`` (live: "One Piece
        Devil Fruits Collection Vol.3 - DF-03"). Emitting that as a real
        ``"0.00 €"`` is worse than emitting nothing: when the real price lands,
        0.00 → 14.90 is a price *rise*, which ``config.NOTIFY_PRICE_INCREASE =
        False`` suppresses, so the alert never fires. Reporting ``None`` instead
        makes the same moment fire ``PRICE_APPEARED`` — which is exactly what it
        is — and stops a price ever being blanked to 0.00 from reading as a
        huge, alert-worthy drop.
        """
        if raw_price is None:
            return None
        try:
            if float(raw_price) <= 0:
                return None
        except (TypeError, ValueError):
            # Unparseable but non-empty: pass it through rather than drop a real
            # price we simply didn't recognise.
            return f"{raw_price} €" if str(raw_price).strip() else None
        return f"{raw_price} €"

    @staticmethod
    def _availability(available: bool, is_preorder: bool) -> Availability:
        """Map (orderable now?) × (is a pre-order?) to Availability.

        The pre-order signal decides *whether this is a pre-order at all*;
        ``available`` alone decides pending vs orderable-now. Keeping the
        COMING_SOON/PREORDER split is what lets a ``PREORDER_OPEN`` event fire
        when a pending pre-order opens — collapsing both into PREORDER would
        mean that transition never fires (29 of 30 live pre-orders are pending).
        """
        if is_preorder:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK

    @staticmethod
    def _category(p: dict, forced_game: Game | None) -> str:
        """Derive ``category`` — load-bearing for the central keyword filter.

        Always ``"<game label> <product_type>"``: the game comes from the
        listing when it is single-game, else from the product's own tags; the
        type comes from the store's structured ``product_type`` field. Titles
        here often lack any game word (80% of ``precommandes-pokemon``), so the
        game label is what lets ``is_target``/``detect_game`` see the product at
        all, while ``product_type`` keeps a type signal for ``deals`` /
        ``deal_alert``, which match on ``name + category``.

        **Raw tags are deliberately not passed through**, even though they are
        what identifies the game on the mixed ``nouveautes`` feed. They are
        free-form merchandising labels, and both ``deals.pack_count`` and
        ``deal_alert`` read ``name + category`` — so a tag would silently act as
        a product-type claim the product itself never makes. Live example:
        "Collection Illustration Premiers Partenaires — Série 2" is tagged
        "Duo Pack", which made ``pack_count`` return 2 with ``estimated=False``
        and print a confident "17,45 € / booster" for a product whose name
        promises no such thing; a bare "display" tag would likewise trigger the
        ×36 default and route the item into the curated deal channel under the
        display rule's cap. The type is read off the *name* instead, which is
        the product's own claim — "Display - Origine Perdue - EB11" still
        counts as a display, because "display" is in its title.
        """
        product_type = (p.get("product_type") or "").strip()
        if forced_game is not None:
            label = "Pokémon" if forced_game is Game.POKEMON else "One Piece"
        else:
            label = _game_label_from_tags(p.get("tags") or [])
        return f"{label} {product_type}".strip()
