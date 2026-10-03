"""Poké-Geek scraper — Shopify ``products.json`` JSON API, no HTML scraping.

The store carries **7300+ products** (2026-10-03), the overwhelming majority of
them single cards (``cartes`` alone is 5342), so a root ``/products.json`` crawl
would cost 30 requests/run to return mostly items we never alert on. Instead we
read the **first page** of the root listing and of ``nouveautes-restock`` (the
new-listing net) plus eleven targeted collections, **15 requests/run** — see
``_NEWEST_PAGES``, ``_COLLECTIONS`` and ``specs/poke_geek.md`` "Request
budget".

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
from scraper.shopify import (
    cheapest_orderable_price,
    iter_collection_products,
    parse_common_fields,
)

# The safety net for listings the merchant has not yet filed into a sealed
# collection — the brand-new listing this project exists to catch first — is
# two *heads*, one request each, because each one fails where the other holds:
#
# - **Page 1 of the root `/products.json`**, ordered newest-published first
#   (measured 2026-10-03: strictly descending `published_at` over the whole
#   page). It sees anything the moment it is published, filed anywhere or
#   nowhere. Its failure: a bulk single-card import buries it — that day it
#   was 246 "Carte Pokémon" of 250 (the 2026-09-28..30 import).
# - **Page 1 of `nouveautes-restock`**, the merchant's own "Nouveautés &
#   Restock" shelf. Its order is the merchant's (manual or best-selling — it is
#   neither created- nor published-ordered, and `sort_by` is ignored by
#   products.json), but the ~4000 singles filed into it sit at the *tail*
#   (page 18 = 230 singles of 232) while its head stays sealed: 245 of 250
#   non-singles that day, and 12 of the 15 sealed products that only this
#   collection carried were on page 1. So it holds through a singles burst;
#   its failure is a new product the merchant has not promoted to the top.
#
# Reading the whole of `nouveautes-restock` (18 pages) is what this replaced.
_NEWEST_PAGES = 1
_NEWS_HANDLE = "nouveautes-restock"
_NEWS_PAGES = 1

# The collections scraped, as (handle, language) in fetch order.
#
# Until 2026-10-03 `nouveautes-restock` was read in full, and the merchant grew
# it from 453 to 4482 products by filing ~4000 single cards into it: 18 of the
# run's 25 requests (~35 MB, ~170 s) for 47 products of its own, 32 of them
# accessories. The 15 sealed products it alone carried are each in one of the
# five supplementary collections below (checked id by id against that day's
# tracked set: no sealed product lost), so its head (above) is now only the
# net. `restocks-recents` / `derniers-produits` were measured and rejected —
# see specs/poke_geek.md "Request budget"; `precommande` (16 items that day)
# held no Pokémon/One Piece product the sealed collections did not.
#
# **The language is the collection's, and that is why the order matters.** The
# four import collections are single-language *by construction*, which is a
# stronger signal than the name heuristic: `filters._IMPORT_RE` has no term for
# Korean at all, so all 18 Korean displays ("Display Pokémon Coréen SV11B…")
# would otherwise read as French and become eligible for the French-only curated
# deal channel. `fetch()` dedupes last-wins, so the language-bearing collections
# are listed **after** the mixed feeds they overlap — the same ordering trick as
# `sites/hikaru.py`, for the same reason.
#
# The supplementary collections stay `None` even where their name says "JPN":
# `booster-japonais-unite` also holds FR+JP bundles ("Bundle Team Rocket – EV10
# FR + SV10 JPN"), so a forced "jp" would be wrong, and every title they carry
# alone already says "Japonais" for the name heuristic to read.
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
    ("one-piece", None),                 # 156 items, 1 page — mixed language
    # Supplementary: sealed products the merchant never filed into a market
    # collection (counts 2026-10-03; what each one alone covers is noted).
    ("booster-japonais-unite", None),    #  90 items — JP Pokémon boosters (SV2P, SV4K…)
    ("collections-displays-pokemon-japonais", None),  # 49 — SV9a, MEGA 30e displays
    ("boosters-one-piece-jpn", None),    #  27 items — JP OP-13 booster
    ("duopack-tripack-anglais", None),   #   9 items — Battle Styles sleeved booster
    ("me02-5-heros-transcendants", None),  # 89, 77 of them singles — the ME2.5
                                         # "Lot de 6 Boosters" and two FR ME2.5
                                         # items no other listing carries
    ("produits-scelles-fr", None),       # 526 items, 3 pages — the sealed-FR bulk
    ("produit-scelle-japonais", "jp"),   # 200 items, 1 page
    ("produit-scelle-anglais", "en"),    #  77 items, 1 page
    ("produit-scelle-coreen", "kr"),     #  18 items, 1 page
    ("produit-chinois", "cn"),           #  47 items, 1 page
)

# Gift cards are a real, orderable, Pokémon-named product on this store
# ("Carte-Cadeau Poke-Geek – Offrez du TCG Pokémon, One Piece & …"), so they
# pass the central keyword filter and would emit a PRICE_CHANGED into the
# Pokémon channel every time the merchant edits a denomination tier. They are
# never something to buy on a pre-order alert, so drop them at the source.
#
# Single cards are dropped the same way — scoping out a product class the core
# cannot distinguish, as `sites/japondemande.py` does. From 2026-09-27 the
# merchant filed ~4000 singles ("Froussardine 16/103 — M6A – 30th CELEBRATION")
# into the scraped collections, and every one passed the keyword filter and
# alerted as NEW. Their `product_type` is a clean discriminator: all 4007
# "Carte Pokémon" and 9 "Carte gradée Pokémon" rows are singles/promos.
# "Carte One Piece" is deliberately NOT here: all 19 of its live rows are
# Premium Card Collections and similar sealed promo products that
# `data/products.json` groups as product lines.
_SKIPPED_PRODUCT_TYPES = frozenset(
    {"carte cadeau", "carte pokémon", "carte gradée pokémon"}
)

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

        Items overlap heavily between the two heads, the supplementary
        collections and the sealed ones, so accumulate by id and let the last
        listing win. Every *product* field is a property of the item itself, so
        it parses identically whichever endpoint served it; the one thing that
        differs is the **language**, which the listing supplies. The two heads
        are read first and the four single-language import collections last in
        ``_COLLECTIONS``, so their explicit language beats the ``None`` from the
        mixed feeds they overlap.

        The guarded pagination loop — page cap, non-JSON body, non-object body —
        lives in the shared ``scraper.shopify`` helper, so one bad collection
        response degrades to "that collection yielded less" rather than aborting
        the site.
        """
        by_id: dict[str, Product] = {}
        for listing, language in self._listings():
            for raw in listing:
                product = self._parse_product(raw, language)
                if product is not None:
                    by_id[product.id] = product
        yield from by_id.values()

    def _listings(self) -> Iterable[tuple[Iterable[dict], str | None]]:
        """(raw products, language) per listing, in fetch order — lazily, so
        each listing's requests are made only when it is iterated."""
        yield (
            iter_collection_products(self, max_pages=_NEWEST_PAGES, head_only=True),
            None,
        )
        yield (
            iter_collection_products(
                self, _NEWS_HANDLE, max_pages=_NEWS_PAGES, head_only=True
            ),
            None,
        )
        for handle, language in _COLLECTIONS:
            yield iter_collection_products(self, handle), language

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
        price = cheapest_orderable_price(variants)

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
