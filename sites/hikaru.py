"""Hikaru Distribution — Shopify ``products.json`` JSON API, no HTML scraping.

Seven static, hand-picked collections cover both target games — the store
carries 3000+ non-target products (accessories, TOPPS, graded singles,
Riftbound, …), so a site-wide ``/products.json`` crawl would cost far more for
no gain over these targeted feeds. See ``specs/hikaru.md`` "Request budget".

- ``precommandes-pokemon`` (Pokémon-only pre-order pool) — 1 request.
- ``one-piece-card-game``  (everything One Piece)        — 1 request.
- ``nouveautes``           (mixed-game new arrivals)     — 1 request; catches
  the PREORDER→IN_STOCK graduation and brand-new in-stock items.
- ``display-pokemon``, ``coffret-pokemon``, ``booster-pokemon``,
  ``pokemon-francais`` (the released Pokémon catalogue) — 5 requests. Added
  2026-10-03: the three feeds above never see a Pokémon product again once it
  leaves ``nouveautes``, so the whole released catalogue — 157 displays alone,
  47 in stock — was never tracked, and a restock could never alert.

8 requests/run in all. Single cards that ride along in those listings are
dropped on their ``product_type`` (see ``_SINGLE_TYPE_RE``).

**``category`` is load-bearing for the two single-game collections.** 80% of
``precommandes-pokemon`` titles carry no "pokemon" text — just a set code
(``"Mega Pack - Nuit Noire - ME05"``) — so the central ``config.KEYWORDS``
filter (which matches on ``name + category``) would silently drop the very
pre-orders this scraper exists to catch. Both single-game collections are
single-game by construction, so we inject the known game into ``category`` (and
``product.game``) unconditionally for their items rather than trusting the
title. ``nouveautes`` is mixed, so its game is left to the central detector,
fed by the product's own tags. See ``specs/hikaru.md`` gotcha #2.

**Availability comes from Shopify's own ``available`` flag, not the page's
pre-order widget.** Every product page runs a client-side Spurit "Preorder Now"
app, but its ``spo-*`` tags and JS config proved unreliable (identical across
products regardless of state, and one config blob was keyed to the wrong product
id). Shopify's own flag already reflects its inventory computation —
the ground truth for "can this be added to cart right now" — so we use it plus a
plain-text "précommande" signal to split pending from open pre-orders. See
``specs/hikaru.md`` gotcha #1.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, parse_common_fields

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
# optional weekday before the date itself. Every shape below is a real live
# string — an earlier, tighter version matched only 17 of the 46 bodies that
# mention a date, this one matches 39:
#   "Date de sortie : 24 juillet 2026"      (day month year)
#   "Date de sortie : Mai 2026"             (month year — no day)
#   "Sortie prévue : juin 2026"             (qualifier between trigger and date)
#   "Date de sortie officiel 13 Mars 2026"  ("officiel", not "officielle")
#   "disponible au Japon le 1 juillet 2026" (qualifier + "le")
#   "Date de sortie : Vendredi 17 Juillet 2026" (weekday before the day)
#   "Sortie japonaise : 4 septembre 2026"   (qualifier; "japonaise" before "japon")
# The "1er" ordinal is accepted too, matching what scraper.dates_fr can parse.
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
    rf"|\d{{1,2}}(?:er)?\s+{_MONTH}(?:\s+\d{{4}})?"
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
#
# The four Pokémon catalogue listings (added 2026-10-03) cover what is already
# released, which the pre-order feed never sees again once an item ships: the
# coverage audit found 157 of `display-pokemon`'s 163 products untracked, 47 of
# them in stock. The shop's collections are hand-curated and overlap little, so
# each of the four is there for products none of the others carry (measured
# that day: display-pokemon 70 — the Japanese displays —, coffret-pokemon 27,
# booster-pokemon 43, pokemon-francais 95 — the French ETBs, tripacks and
# displays). `blisters-bundles-packs` was left out: 6 products of its 81 are in
# none of the four, for one more request on every run.
_LISTINGS: dict[str, Game | None] = {
    "nouveautes": None,
    "display-pokemon": Game.POKEMON,
    "coffret-pokemon": Game.POKEMON,
    "booster-pokemon": Game.POKEMON,
    "pokemon-francais": Game.POKEMON,  # ~400 products: 2 pages
    "precommandes-pokemon": Game.POKEMON,
    "one-piece-card-game": Game.ONE_PIECE,
}

# Single cards ride along in the catalogue listings: `display-pokemon` carries
# three "Set Complet 12/12 AR" bundles of singles, typed "Cartes à l'Unité
# <set>". The shop's `product_type` says so outright, so the class is dropped on
# it — matched on the leading words, never a substring of the title. (A sealed
# starter deck typed "Carte Pokémon - Japonais" does not match and is kept.)
_SINGLE_TYPE_RE = re.compile(r"^cartes?\s+a\s+l\W?unite\b")


@register
class Hikaru(BaseScraper):
    name = "hikaru"
    base_url = "https://hikarudistribution.com"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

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

        The id/handle/variants guards, the URL, the image and the price (with
        its "0.00 placeholder means no price yet" rule) are the site-agnostic
        half, handled by ``scraper.shopify.parse_common_fields``; ``None`` from
        it means skip this product. Only availability wording, the release date
        and ``category`` are site-specific — this store lists not-yet-priced
        items at ``"0.00"`` (live: "One Piece Devil Fruits Collection Vol.3 -
        DF-03"), which the shared helper already maps to ``None``.
        """
        common = parse_common_fields(p, self.base_url)
        if common is None:
            return None
        if _SINGLE_TYPE_RE.match(normalize(common.category.strip())):
            return None

        # Strip tags once — both the pre-order signal and the release date read it.
        body = _TAG_STRIP_RE.sub(" ", common.body_html)
        is_preorder = bool(PREORDER_RE.search(f"{body} {common.title}")) or any(
            t.lower() == "pre-order" for t in (p.get("tags") or [])
        )

        m = RELEASE_RE.search(body)

        product = Product(
            id=common.id,
            name=common.title,
            url=common.url,
            price=common.price,
            release=m.group(1) if m else None,
            availability=self._availability(common.available, is_preorder),
            image_url=common.image_url,
            category=self._category(p, forced_game),
        )
        # Single-game collections are unambiguous — pin the game so the central
        # detector (which reads name+category) can't be fooled by a set-code-only
        # title. Left as Game.OTHER for `nouveautes`, where the runner detects it.
        if forced_game is not None:
            product.game = forced_game
        return product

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
