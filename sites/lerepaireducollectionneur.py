"""Le Repaire du Collectionneur scraper.

Le Repaire du Collectionneur (lerepaireducollectionneur.fr) is a Shopify
storefront selling Pokémon (FR/JP/CN/KR imports) and One Piece Card Game
products, alongside a large Dragon Ball Fusion World sub-catalogue, graded
singles, figurines and other non-card merch that is out of scope here.

The shop has already sorted its own catalogue into five curated collections —
one per game/language — so, unlike ``cardlabtcg``, no title/body_html game
classifier is needed: the collection handle *is* the game+language signal
(see specs/lerepaireducollectionneur.md "Games covered"). A sixth,
``coffrets-premium``, was added on 2026-10-03: the three Japanese "Coffret
Pokémon 30th Celebration" boxes (Kanto / Johto / Hoenn) are in none of the
five, and that Pokémon-only shelf is where the shop files its premium boxes
for good (``pokemon-30e-anniversaire`` holds them too, but only for this one
wave). Each collection fits in a single ``products.json`` page (6
requests/run total). Measured live on 2026-10-03, 34 of its 37 boxes are also
in ``pokemon-japonais`` — whose copy wins, being read first — and the other
three are those 30th Celebration boxes. A box read only from this shelf takes
its language from the product itself (the description's "Langue : Japonais
(JPN)" line, else a language word in the title) and stays ``None`` only when
neither says: the shelf mixes JP, CN and FR, so no collection default is
honest, and ``None`` reads as French downstream.

Two things genuinely differ per collection and stay here:

- **The single-card exclusion.** These collections mix in graded/ungraded
  individual cards whose titles also say "Pokémon"/"One Piece", so the
  central keyword filter can't drop them (the ``japondemande`` precedent).
  Plain ``is_card_product`` alone is too blunt here — it would also drop ~21
  genuinely sealed products that name no container keyword — so a product is
  excluded only when its title *looks like a single* (a numeric fraction or a
  grading-company token) **and** ``is_card_product`` doesn't also match,
  which lets a container word always rescue it. Two shapes are dropped with
  no rescue, since what they name *is* the item (2026-10-03 audit): a title
  that leads with the word "Carte" ("Carte Luffy P-159 Premium Card
  Collection…" — "premium"/"collection" would otherwise rescue it), and a
  figurine ("Figurine ONE PIECE × NBA MASTER STARS…"). Promo numbers
  ("218/XY-P") and card numbers ("ST21-014") count as single-looking.
  Booklets ("Livret … Premium Card Collection 25th") are kept: they are the
  One Piece *Premium Card Collection* line ``data/products.json`` groups.
- **The availability mapping.** Shopify variant ``available`` decides
  orderability; French pre-order wording in ``body_html`` decides which
  non-/orderable sub-state applies (see spec "Availability mapping").

Multi-variant products are common on this store (Sans blister / Avec blister,
character-split boxes) and the unavailable variant is routinely listed first
— see spec "Mandatory Shopify conventions" for four concrete examples — so
orderability and price are read across *all* variants
(``cheapest_orderable_price``), never ``variants[0]``.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable

import config
from scraper.base import BaseScraper
from scraper.filters import is_card_product, normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import cheapest_orderable_price, iter_collection_products

FRACTION_RE = re.compile(
    r"\b\d{1,3}\s*/\s*\d{1,3}\b"
    # A promo number ("218/XY-P") or a set code glued to a card number
    # ("ST21-014", "OP05-119"), both added 2026-10-03.
    r"|\b\d{1,3}\s*/\s*[a-z]{1,4}-p\b|\b[a-z]{1,4}-?\d{2}-\d{3}\b",
    re.I,
)
# Titles that name a single card or a figurine outright — dropped with no
# container-word rescue (see the module docstring).
_NAMED_SINGLE_RE = re.compile(r"^\W*(?:carte|figurines?)\b", re.I)
GRADING_RE = re.compile(
    r"\bPSA\s*\d+|\bBGS\s*\d+|\bCGC\s*\d+|\bCCC\d+|Gold Label|carte grad[ée]e", re.I
)
PREORDER_RE = re.compile(r"pr[eé]-?commande|pre-?order", re.I)
RELEASE_RE = re.compile(
    r"(date de sortie|sortie officiel(?:le)?|expedition et retrait|"
    r"expédition et retrait|disponibilit[ée].{0,4}expedition|"
    r"disponibilit[ée].{0,4}expédition)\s*:?\s*[^\n]{0,120}",
    re.I,
)

# The matched window is trimmed back to this many characters by
# _clean_release, not by the regex itself: RELEASE_RE runs over the
# tag-stripped body, where every tag has already become a space, so a
# character-class bound on `<` is unreachable and only a newline can stop the
# match. On a single-line description it took a flat 60 characters and cut
# mid-word ("... pour la première vague de p") — and that truncated string is
# what the Discord embed prints as the release date.
_RELEASE_MAX = 60


def _clean_release(text: str) -> str:
    """Collapse the whitespace tag-stripping left, stop at the first sentence
    end, and trim to a whole word rather than cutting one in half."""
    text = " ".join(text.split())
    # A tag sitting before the punctuation became a space, so the same
    # sentence renders as both "Décembre 2026." and "Décembre 2026 .".
    # Only `.` and `,`: French typography puts a space *before* `: ; ! ?`,
    # and this shop writes "Date de sortie : ..." that way.
    text = re.sub(r"\s+([.,])", r"\1", text)
    text = re.split(r"(?<=[.!?])\s", text, maxsplit=1)[0]
    if len(text) <= _RELEASE_MAX:
        return text
    return text[:_RELEASE_MAX].rsplit(" ", 1)[0].rstrip(" ,;:-–—")

# Sentinel for a collection whose products state their own language.
READ_LANGUAGE = "?"

# handle -> (category label, Product.language or READ_LANGUAGE)
_COLLECTIONS: dict[str, tuple[str, str | None]] = {
    "pokemon-francais": ("Pokémon Français", "fr"),
    "pokemon-japonais": ("Pokémon Japonais", "jp"),
    "pokemon-chinois": ("Pokémon Chinois", "cn"),
    "pokemon-coreen": ("Pokémon Coréen", "kr"),
    # Genuinely mixed language, mostly untagged (McDonald's Japan promos,
    # Shonen/Saikyo Jump tie-ins, NatsuComi event promos) — left None so the
    # central French-default heuristic applies. See spec gotcha.
    "one-piece": ("One Piece", None),
    # Premium boxes, all Pokémon, mixed JP/CN/FR; 34 of 37 are also in
    # `pokemon-japonais`, whose copy wins (read first). Its own contribution is
    # the JP "Coffret Pokémon 30th Celebration" Kanto/Johto/Hoenn boxes. The
    # language is read off each product (see `_product_language`).
    "coffrets-premium": ("Pokémon", READ_LANGUAGE),
}

# How the shop states a product's language: an explicit "Langue : Japonais
# (JPN)" line in the description, else a language word in the title. Words
# only, matched as tokens — never a bare "Japon", which describes where a set
# was first released, not what is in the box.
_LANGUAGE_WORDS = {
    "japonais": "jp", "japonaise": "jp", "chinois": "cn", "chinoise": "cn",
    "coreen": "kr", "coreenne": "kr", "francais": "fr", "francaise": "fr",
    "anglais": "en", "anglaise": "en",
}
_LANG_LINE_RE = re.compile(r"\blangue\s*:\s*([a-z]+)")
_LANG_WORD_RE = re.compile(r"\b(" + "|".join(_LANGUAGE_WORDS) + r")\b")


def _product_language(title: str, visible_body: str) -> str | None:
    """The language the product itself states, or ``None`` when it does not."""
    m = _LANG_LINE_RE.search(normalize(visible_body))
    if m and m.group(1) in _LANGUAGE_WORDS:
        return _LANGUAGE_WORDS[m.group(1)]
    m = _LANG_WORD_RE.search(normalize(title))
    return _LANGUAGE_WORDS[m.group(1)] if m else None


@register
class Lerepaireducollectionneur(BaseScraper):
    name = "lerepaireducollectionneur"
    base_url = "https://www.lerepaireducollectionneur.fr"
    # Shopify rate-limits per client IP across *all* stores, so every Shopify
    # site here queues behind one shared clock (see BaseScraper.throttle_group).
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake per project policy for every
    # Shopify site (see CLAUDE.md), even though this store answered plain
    # curl/requests with 200 throughout recon.
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        # Flat accumulation by id, first copy wins: the 5 language collections
        # are confirmed disjoint (see spec), but `coffrets-premium` overlaps
        # them, and a product's language is only known from those.
        by_id: dict[str, Product] = {}
        for handle, (category, language) in _COLLECTIONS.items():
            for p in iter_collection_products(self, handle):
                product = self._parse_product(p, category, language)
                if product is not None:
                    by_id.setdefault(product.id, product)
        yield from by_id.values()

    def _parse_product(
        self, p: dict, category: str, language: str | None
    ) -> Product | None:
        """Parse a single Shopify product dict, or ``None`` to skip it.

        Skipped when there's no stable id, no variants, no handle (see
        ``scraper.shopify.parse_common_fields`` for why each of those
        guards matters), or when the title looks like a single card with
        no sealed-product container word to rescue it.
        """
        product_id = str(p.get("id") or "")
        variants = p.get("variants") or []
        handle = p.get("handle")
        if not product_id or not variants or not handle:
            return None

        title = (p.get("title") or "").strip()
        if _NAMED_SINGLE_RE.search(title):
            return None  # names a single card or a figurine outright
        if FRACTION_RE.search(title) or GRADING_RE.search(title):
            dummy = Product(id=product_id, name=title, url="", category=category)
            if not is_card_product(dummy, config.CARD_KEYWORDS):
                return None  # single card, no sealed-product container word

        available = any(v.get("available") for v in variants)
        price = cheapest_orderable_price(variants)

        # Both text regexes read the *visible* copy, never the raw markup: the
        # shop's description template carries an invisible
        # `<!-- Encart de livraison / Précommande (Vert) -->` comment, which on
        # the raw HTML matches PREORDER_RE and announces a plainly buyable
        # display ("Display One Piece Japonais OP-17", both variants
        # available) as a pre-order — and then reads its sell-out as
        # COMING_SOON, so the restock fires PREORDER_OPEN instead of
        # BACK_IN_STOCK.
        body = html.unescape(p.get("body_html") or "")
        stripped_body = re.sub(r"<[^>]+>", " ", body)
        if language == READ_LANGUAGE:
            language = _product_language(title, stripped_body)

        if PREORDER_RE.search(stripped_body):
            availability = (
                Availability.PREORDER if available else Availability.COMING_SOON
            )
        else:
            availability = (
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            )

        m = RELEASE_RE.search(stripped_body)

        images = p.get("images") or []

        return Product(
            id=product_id,
            name=title,
            url=f"{self.base_url}/products/{handle}",
            price=price,
            release=_clean_release(m.group(0)) if m else None,
            availability=availability,
            # `.get`, matching scraper.shopify.parse_common_fields: a Shopify
            # image object with no `src` would otherwise raise out of fetch()
            # and fail all five collections for the run.
            image_url=images[0].get("src") if images else None,
            category=category,
            language=language,
        )
