"""lerepairetcg.com scraper — WooCommerce Store API (plain permalinks).

Le Repaire TCG is a WordPress/WooCommerce shop with **plain permalinks**: the
pretty ``/wp-json/`` route 404s, the same API answers through
``index.php?rest_route=``. That URL already contains a ``?``, so every further
parameter is joined with ``&`` (the response's ``Link: rel=next`` header is
malformed — it is never followed). Plain browser headers get through; not
Shopify, so no ``throttle_group``.

Two requests per run: the **whole** catalogue (~200 products, 2 pages of 100),
ascending id order (a product added mid-run appends to the last page instead of
shifting every page), ``strict`` so any anomaly raises rather than truncating.
Pokémon and One Piece are told apart by category names, which always carry the
game, so no ``game_hint``. Sold-out products stay listed (about a third), so
**no** ``absence_means_unavailable``.

The shop has no structured pre-order signal (no backorder flag, an empty
``precommandes`` category, stale "précommande" boilerplate in descriptions). The
one trace is a ``Date de sortie : <date>`` line in some descriptions, so a
*future* date grades an orderable product ``PREORDER`` and a sold-out one
``COMING_SOON``. Best effort: nothing carries a future date today.
"""

from __future__ import annotations

import html
import re

from scraper.base import BaseScraper
from scraper.classify import extract_language
from scraper.dates_fr import FRENCH_DATE_RE, NUMERIC_DATE_RE, is_future
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS, iter_products, parse_common_fields

LIST_URL = (
    "https://lerepairetcg.com/index.php?rest_route=/wc/store/v1/products"
    "&orderby=id&order=asc&per_page={page_size}&page={page}"
    f"&_fields={FIELDS},description"
)

# Single cards: a class the core cannot tell apart by title.
_SINGLE_SLUGS = {"cartes-a-lunite"}

# Import category slug -> language, the backup when the title says nothing.
_SLUG_LANGUAGE = {
    "produits-japonais-pokemon": "jp",
    "produits-op-japonais": "jp",
    "produits-chinois": "cn",
    "produits-op-fr": "fr",
}

# Label-anchored, on the two date shapes ``dates_fr.is_future`` can parse.
_DATE_SHAPES = "|".join(r.pattern[1:-1] for r in (NUMERIC_DATE_RE, FRENCH_DATE_RE))
_RELEASE_RE = re.compile(rf"Date de sortie\s*:\s*((?:{_DATE_SHAPES}))(?!\d)", re.I)
# Block tags separate words; inline ones ("<strong>10</strong>er") must not.
_BLOCK_TAG_RE = re.compile(
    r"</?(?:p|br|div|li|ul|ol|h[1-6]|tr|td|th|table)\b[^>]*>", re.I
)
_TAG_RE = re.compile(r"<[^>]+>")


@register
class LeRepaireTCG(BaseScraper):
    name = "lerepairetcg"
    base_url = "https://lerepairetcg.com"
    # Multi-game shop: no game_hint.

    def fetch(self):
        for item in iter_products(
            self, LIST_URL, strict=True, allow_empty=False, what="all"
        ):
            product = self._parse_item(item)
            if product is not None:
                yield product

    def _parse_item(self, item: dict) -> Product | None:
        f = parse_common_fields(item, self)
        if f is None or f.slugs & _SINGLE_SLUGS:
            return None
        name = " ".join(f.name.split())  # stray "\n" inside some titles
        release = _release(item.get("description") or "")
        return Product(
            id=f.id,
            name=name,
            url=f.url,
            price=f.price,
            release=release,
            availability=_availability(item, release),
            image_url=f.image_url,
            category=f.category,  # names already carry the game
            language=_language(name, f.slugs),
        )


def _release(description: str) -> str | None:
    text = _BLOCK_TAG_RE.sub(" ", description)
    text = html.unescape(_TAG_RE.sub("", text)).replace("\xa0", " ")
    m = _RELEASE_RE.search(text)
    return " ".join(m.group(1).split()) if m else None


def _availability(item: dict, release: str | None) -> Availability:
    """``is_in_stock`` decides orderability; a future release date, pre-order.

    A backorder flag alone is **not** a pre-order (spec): the shop could switch
    backorders on for an ordinary restock, and that must not alert as
    "Précommande ouverte".
    """
    in_stock = bool(item.get("is_in_stock"))
    future = bool(release) and is_future(release)
    if in_stock:
        if future:
            return Availability.PREORDER
        return Availability.IN_STOCK
    return Availability.COMING_SOON if future else Availability.OUT_OF_STOCK


def _language(name: str, slugs: set[str]) -> str | None:
    """The title's own tag (the project's one vocabulary), then the category slug."""
    lang = extract_language(name)
    if lang:
        return lang
    # Two import categories that disagree are a shop mistake, not evidence:
    # an unknown is safer than a guess picked by alphabetical order.
    langs = {_SLUG_LANGUAGE[s] for s in slugs if s in _SLUG_LANGUAGE}
    return langs.pop() if len(langs) == 1 else None
