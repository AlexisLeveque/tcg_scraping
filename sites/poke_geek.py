"""Poké-Geek scraper — Shopify ``products.json`` JSON API, no HTML scraping.

The store carries **3218 products**, the overwhelming majority of them single
cards (``cartes`` alone is 1317), so a root ``/products.json`` crawl would cost
13 requests/run to return mostly items we never alert on. Instead we read seven
targeted collections for **9 requests/run**, which return 1014 distinct products
of which 875 pass the central keyword filter — see ``specs/poke_geek.md``
"Request budget" for the measured comparison against every rejected listing.

**``category`` is ``product_type`` verbatim — no game label is injected.**
Unlike ``vcollect``/``hikaru``, this store's ``product_type`` is clean,
structured *and already names the game* (``"Display Pokémon"``, ``"Booster One
Piece"``, ``"ETB Pokémon"``), so passing it straight through feeds the central
``config.KEYWORDS`` filter its game word and ``deals``/``deal_alert`` their type
word in one go. Injecting a game would be actively *wrong* here: this is a
multi-game store that also lists Yu-Gi-Oh!, Magic, Lorcana and Dragon Ball, which
the central filter is supposed to drop. The product's ``tags`` are likewise never
passed through — this merchant uses whole product titles as single tags (live
example: ``"YU-GI-OH! JCC - Booster 25th Ann. Rarity Collection FR x24 -
Précommande"``), which would poison both the keyword filter and
``deals.pack_count``. See spec gotcha #2.

**Variants matter here**, as on ``vcollect``: 22 products are multi-variant and
the store lists the *dearer* "Scellé (Shrink)" option before the cheaper "No
Shrink". One live display even has its cheap variant sold out (Shrink 162.90 €
unavailable, No Shrink 195.90 € available), so a naive ``min()`` would quote a
price you cannot pay. Orderability is "any variant available" and the price is
the cheapest *orderable* one — see :func:`_cheapest_price` and spec gotcha #1.

**Language comes from the collection, not the title.** The store's Korean and
Chinese imports would otherwise read as French (``filters._IMPORT_RE`` has no
Korean term at all) and become eligible for the French-only curated deal
channel. A class-level ``language_hint`` cannot express this — the catalogue is
mixed — so the language is attached per product from the single-language import
collections it was fetched from. See ``_COLLECTIONS`` and spec gotcha #5.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.dates_fr import is_future
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, parse_common_fields

# The seven collections scraped, as (handle, language) in fetch order.
#
# Six cover the sealed catalogue by market; `nouveautes-restock` is the safety
# net for items the merchant has not yet filed into one of them (live: "Display
# One Piece EB-04 Egghead Crisis – Japonais"), which is precisely the brand-new
# listing this project exists to catch first. `restocks-recents` /
# `derniers-produits` / `precommande` were measured and rejected — see
# specs/poke_geek.md "Request budget".
#
# **The language is the collection's, and that is why the order matters.** The
# four import collections are single-language *by construction*, which is a
# stronger signal than the name heuristic: `filters._IMPORT_RE` has no term for
# Korean at all, so all 18 Korean displays ("Display Pokémon Coréen SV11B…")
# would otherwise read as French and become eligible for the French-only curated
# deal channel. `fetch()` dedupes last-wins, so the language-bearing collections
# are listed **after** the two mixed feeds they overlap (99 of the 154 Japanese
# items are also in `nouveautes-restock`) — the same ordering trick as
# `sites/hikaru.py`, for the same reason.
#
# `produits-scelles-fr` deliberately stays `None` rather than claiming "fr": an
# explicit language *overrides* the name heuristic, so a mistagged import sitting
# in the FR collection would be forced to French, while `None` lets its
# "– Japonais" title speak for itself (and an untagged name already defaults to
# French). The import collections carry no such risk — measured live, they share
# no product with each other or with `produits-scelles-fr`.
#
# Codes are the ones `scraper.notify.discord._CODE_FLAGS` already knows
# ("cn"/"kr", not ISO "zh"/"ko"), so each import still renders its flag.
_COLLECTIONS: tuple[tuple[str, str | None], ...] = (
    ("one-piece", None),                 # 125 items, 1 page — mixed language
    ("nouveautes-restock", None),        # 453 items, 2 pages — new + restocks
    ("produits-scelles-fr", None),       # 479 items, 2 pages — the sealed-FR bulk
    ("produit-scelle-japonais", "jp"),   # 154 items, 1 page
    ("produit-scelle-anglais", "en"),    #  57 items, 1 page
    ("produit-scelle-coreen", "kr"),     #  18 items, 1 page
    ("produit-chinois", "cn"),           #  45 items, 1 page
)

# Gift cards are a real, orderable, Pokémon-named product on this store
# ("Carte-Cadeau Poke-Geek – Offrez du TCG Pokémon, One Piece & …"), so they
# pass the central keyword filter and would emit a PRICE_CHANGED into the
# Pokémon channel every time the merchant edits a denomination tier. They are
# never something to buy on a pre-order alert, so drop them at the source.
_SKIPPED_PRODUCT_TYPES = frozenset({"carte cadeau"})

# Whether an item is a pre-order *at all* (vs. plain sold-out / in-stock); the
# `available` flag then splits pending (COMING_SOON) from open (PREORDER). The
# merchant misspells it "Precomande" on occasion, hence the optional double-m.
_PREORDER_RE = re.compile(r"pr[ée]comm?ande", re.I)

_TAG_STRIP_RE = re.compile(r"<[^>]+>")


def _clean_body(body_html: str) -> str:
    """Tag-stripped body on a single line, with whitespace collapsed.

    Both body readers depend on this. The release pattern's bounded ``.{0,30}?``
    filler is the strict one: ``.`` does not cross a newline, and this store
    wraps its characteristics table so the label and its date routinely land on
    different lines ("Date de sortie ETB\\n   22 mai 2026"). Collapsing runs of
    whitespace — including the ``&nbsp;`` the theme emits between table cells —
    also keeps the real filler inside the 30-character budget.
    """
    text = _TAG_STRIP_RE.sub(" ", body_html).replace("&nbsp;", " ")
    return " ".join(text.split())

_MONTH = (
    r"(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet|ao[uû]t|"
    r"septembre|octobre|novembre|d[ée]cembre)"
)

# Release date out of body_html, anchored on the store's "Date de sortie" label.
# The label is the discriminator, not the word "sortie" on its own: 533 bodies
# mention sortie/disponible but nearly all of it is shipping prose ("expédié
# sous 24-48h", "disponibles lors de la commande").
#
# Between the label and the date the merchant writes almost anything, so the
# filler is a bounded, non-greedy `.{0,30}?` rather than an enumeration of the
# variants seen. All of these are live, and an earlier `officiel(le)s?`-only
# filler matched just 40 of the 53 bodies that carry a parseable date:
#   "Date de sortie 6 février 2026"
#   "Date de sortie : 14 avril 2023"
#   "Date de sortie ETB   22 mai 2026"              (product type as filler)
#   "Date de sortie et expédition prévue : 10 octobre 2025"
#   "Date de sortie associée à l’extension : 20 janvier 2023"
#   "Date de Sortie : Disponible à partir du 4 octobre 2024"
#   "Date de sortie (Japon) 13 mai 2022"
#   "Date de sortie : 24/05/2024"
# The 30-char bound plus the non-greedy quantifier is what keeps the label
# anchored to *its own* date rather than reaching into the next sentence;
# verified over the live catalogue, every one of the 53 captures is the date
# that belongs to the label.
#
# Only the two shapes `scraper.dates_fr.is_future` can actually parse are
# captured; a day-less "Mars 2024" / "Octobre 2021" would only ever read as
# not-future, so capturing it would add a `release` string with no decision
# value.
_RELEASE_RE = re.compile(
    r"date\s+de\s+sortie.{0,30}?"
    r"("
    r"\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}"
    rf"|\d{{1,2}}(?:er)?\s+{_MONTH}\s+\d{{4}}"
    r")",
    re.I,
)


def _cheapest_price(variants: list[dict], available: bool) -> str | None:
    """Cheapest orderable variant price, formatted as ``"96.90 €"``.

    Only orderable variants are considered while any exist, so the alert always
    quotes a price you can actually pay. Both directions of error are live on
    this store: the dearer "Scellé (Shrink)" variant is usually listed *first*
    (so ``variants[0]`` overstates), and on at least one display the cheap
    variant is sold out (so a plain ``min()`` understates, hiding an unbuyable
    price behind every price cap). When nothing is orderable the product is
    ``COMING_SOON``/``OUT_OF_STOCK`` anyway and the cheapest listed price is the
    useful preview.

    Returns ``None`` if no variant carries a positive numeric price, matching
    the shared helper's "a Shopify ``0.00`` placeholder means no price yet"
    rule so ``diff`` and ``deals`` agree.
    """
    prices = []
    for v in variants:
        if available and not v.get("available"):
            continue
        try:
            price = float(v["price"])
        except (KeyError, TypeError, ValueError):
            continue
        if price > 0:
            prices.append(price)
    if not prices:
        return None
    return f"{min(prices):.2f} €"


@register
class PokeGeek(BaseScraper):
    name = "poke_geek"
    base_url = "https://www.poke-geek.fr"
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

        Items overlap heavily between the sealed collections and
        ``nouveautes-restock``, so accumulate by id and let the last listing
        win. Every *product* field is a property of the item itself, so it
        parses identically whichever endpoint served it; the one thing that
        differs is the **language**, which the listing supplies. The four
        single-language import collections are therefore listed last in
        ``_COLLECTIONS``, so their explicit language beats the ``None`` from the
        mixed feeds they overlap.

        The guarded pagination loop — page cap, non-JSON body, non-object body —
        lives in the shared ``scraper.shopify`` helper, so one bad collection
        response degrades to "that collection yielded less" rather than aborting
        the site.
        """
        by_id: dict[str, Product] = {}
        for handle, language in _COLLECTIONS:
            for raw in iter_collection_products(self, handle):
                product = self._parse_product(raw, language)
                if product is not None:
                    by_id[product.id] = product
        yield from by_id.values()

    def _parse_product(self, p: dict, language: str | None = None) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        The id/handle/variants guards, the URL, the image and the category are
        the site-agnostic half, handled by ``scraper.shopify.parse_common_fields``
        (``None`` from it means skip this product rather than emit junk).
        Availability, the release date and the price are site-specific: the
        shared helper reads ``variants[0]``, which is the wrong variant on this
        store (spec gotcha #1), so both orderability and price are recomputed
        across *all* variants here.
        """
        common = parse_common_fields(p, self.base_url)
        if common is None:
            return None

        if common.category.strip().lower() in _SKIPPED_PRODUCT_TYPES:
            return None

        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)
        price = _cheapest_price(variants, available)

        # Clean once — both the pre-order signal and the release date read it.
        body = _clean_body(common.body_html)
        m = _RELEASE_RE.search(body)
        release = m.group(1) if m else None

        is_preorder = bool(_PREORDER_RE.search(f"{body} {common.title}")) or (
            release is not None and is_future(release)
        )

        return Product(
            id=common.id,
            name=common.title,
            url=common.url,
            price=price,
            release=release,
            availability=self._availability(available, is_preorder),
            image_url=common.image_url,
            category=common.category,
            # None for the mixed feeds, leaving the name heuristic in charge;
            # set only by the single-language import collections, where it is
            # what keeps Korean/Chinese stock out of the French-only curated
            # deal channel. The runner preserves a language already set here.
            language=language,
        )

    @staticmethod
    def _availability(available: bool, is_preorder: bool) -> Availability:
        """Map (orderable now?) × (is a pre-order?) to an Availability.

        The pre-order signal decides *whether this is a pre-order at all*;
        ``available`` alone decides pending vs orderable-now. Keeping the
        COMING_SOON/PREORDER split is what lets a ``PREORDER_OPEN`` event fire
        when a pending pre-order opens — collapsing both into PREORDER would
        mean that transition never fires.

        The ``PREORDER`` branch has no live example today (no product is both
        orderable and future-dated), but it is the correct forward-looking
        mapping and is covered directly by a unit test. See spec gotcha #4.
        """
        if is_preorder:
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
