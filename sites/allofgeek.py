"""allofgeek.store scraper — WooCommerce Store API.

All of Geek is a Belgian WordPress/WooCommerce shop (Pokémon, One Piece, Magic,
Yu-Gi-Oh, Lorcana, board games…). Plain browser headers are enough; not Shopify,
so no ``throttle_group``.

One request per run: the **whole** catalogue (~84 products, one page of 100,
``strict``), no category filter — the pre-orders sit in a ``precommandes``
category that names no game, and a category query never returns uncategorised
products. The game is attributed per product (`_game_label`) so the core's
keyword gate can see it. Sold-out products stay listed, so **no**
``absence_means_unavailable``.

Pre-order tell: the name starts with ``Précommande`` or the product is in the
``precommandes`` category — never the slug, which keeps ``precommande-`` for
ever. On release the shop renames and re-categorises, which is what fires
``RELEASED``; the name is therefore kept exactly as the shop writes it.
The release date is a ``Date de sortie: dd/mm/yyyy`` line in ``short_description``.
"""

from __future__ import annotations

import html
import re

from scraper.base import BaseScraper
from scraper.classify import extract_language
from scraper.dates_fr import FRENCH_DATE_RE, NUMERIC_DATE_RE
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS, iter_products, parse_common_fields

LIST_URL = (
    "https://www.allofgeek.store/wp-json/wc/store/v1/products"
    "?orderby=id&order=asc&per_page={page_size}&page={page}"
    f"&_fields={FIELDS},short_description"
)

# Not sealed Pokémon / One Piece product: video & board games, accessories,
# plush, live-stream spots, graded singles.
_SKIP_SLUGS = {"jeux", "accessoires", "pop-peluche", "live", "pca"}
# Slugs of the other games sold here: never relabel those from a stray title word.
_OTHER_GAME_SLUGS = {"magic", "yugioh", "lorcana", "altered", "star-w"}

# Explicit game words win over set codes: "EB" is Pokémon's Épée & Bouclier
# *and* One Piece's Extra Booster, so a bare EB code decides nothing.
_POKEMON_WORD_RE = re.compile(r"\bpokemon\b|\bmega[- ]?evolution\b")
_ONE_PIECE_WORD_RE = re.compile(r"\bone piece\b")
_POKEMON_CODE_RE = re.compile(r"(?:^|\W)(?:me|ev|sv)\s?-?\d")
_ONE_PIECE_CODE_RE = re.compile(r"(?:^|\W)(?:op|prb|st)\s?-?\d")
# Another game named in a pre-order's title: no default label.
_OTHER_GAME_RE = re.compile(
    r"\b(?:lorcana|magic|yu-?gi-?oh|altered|star wars|riftbound|dragon ball|"
    r"digimon|naruto)\b"
)
# "Précommande –", "Precommande", "Pré-commande", after accent-folding.
_PREORDER_PREFIX_RE = re.compile(r"^\W*(?:\w+\s+[-–]\s+)?pre-?commande\b")
_INSURANCE_RE = re.compile(r"\bassurance\b")

_DATE_SHAPES = "|".join(r.pattern[1:-1] for r in (NUMERIC_DATE_RE, FRENCH_DATE_RE))
_RELEASE_RE = re.compile(rf"Date de sortie\s*:\s*((?:{_DATE_SHAPES}))(?!\d)", re.I)
# Block tags separate words; inline ones ("<strong>10</strong>er") must not.
_BLOCK_TAG_RE = re.compile(
    r"</?(?:p|br|div|li|ul|ol|h[1-6]|tr|td|th|table)\b[^>]*>", re.I
)
_TAG_RE = re.compile(r"<[^>]+>")


@register
class Allofgeek(BaseScraper):
    name = "allofgeek"
    base_url = "https://www.allofgeek.store"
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
        if f is None:
            return None
        # A scope-out category drops a product only when no game category says
        # it is TCG stock: the shop multi-tags (the insurance item carries ten).
        if f.slugs & _SKIP_SLUGS and not f.slugs & {"pokemon", "onepiece"}:
            return None
        name = " ".join(f.name.split())
        text = normalize(name)
        if _INSURANCE_RE.search(text):
            return None  # shipping insurance carrying every category
        pre = bool(_PREORDER_PREFIX_RE.search(text)) or "precommandes" in f.slugs
        label = _game_label(f.slugs, text, pre)
        already = label and normalize(label) in normalize(f.category or "")
        category = f"{label}, {f.category}" if label and not already else f.category
        return Product(
            id=f.id,
            name=name,
            url=f.url,
            price=f.price,
            release=_release(item.get("short_description") or ""),
            availability=_availability(item, pre),
            image_url=f.image_url,
            category=category,
            language=extract_language(name),
        )


def _release(short_description: str) -> str | None:
    text = _BLOCK_TAG_RE.sub(" ", short_description)
    text = html.unescape(_TAG_RE.sub("", text)).replace("\xa0", " ")
    m = _RELEASE_RE.search(text)
    return " ".join(m.group(1).split()) if m else None


def _availability(item: dict, pre: bool) -> Availability:
    """Pre-order marker first, then stock: ``is_in_stock`` says whether it is open.

    A backorder is a pre-order too, as at the other WooCommerce shops.
    """
    in_stock = bool(item.get("is_in_stock"))
    if pre or item.get("is_on_backorder"):
        return Availability.PREORDER if in_stock else Availability.COMING_SOON
    return Availability.IN_STOCK if in_stock else Availability.OUT_OF_STOCK


def _game_label(slugs: set[str], text: str, pre: bool = False) -> str | None:
    """Game from the category slug, else from the (normalised) title.

    Pre-orders sit in ``precommandes`` and carry no game category, so a
    pre-order that names neither a game nor a known code ("Coffret Dresseur
    d'Élite – Flammes Obsidiennes") defaults to Pokémon unless another game is
    named: an untracked hot pre-order is the failure this site exists to avoid.
    """
    if "onepiece" in slugs:
        return "One Piece"
    if "pokemon" in slugs:
        return "Pokémon"
    if slugs & _OTHER_GAME_SLUGS:
        return None
    if _ONE_PIECE_WORD_RE.search(text):
        return "One Piece"
    if _POKEMON_WORD_RE.search(text):
        return "Pokémon"
    if _ONE_PIECE_CODE_RE.search(text):
        return "One Piece"
    if _POKEMON_CODE_RE.search(text):
        return "Pokémon"
    if pre and not _OTHER_GAME_RE.search(text):
        return "Pokémon"
    return None
