"""nexthobby scraper — WooCommerce Store API JSON, no HTML scraping.

nexthobby.fr is a WordPress/WooCommerce shop with a large import catalogue
(JP / KR / CN / EN sealed product). Two parent-category listings cover every
sealed Pokémon / One Piece product, one request each plus one extra Pokémon
page (see specs/nexthobby.md): category 1384 (Pokémon) and 1385 (One Piece).

The game is supplied by the listing and prepended to ``category``: names like
"Deck Let's Play Kit du dresseur" or "Starter Deck ... ST-08" do not always say
the game, and ``filters.is_target`` needs the game word.

Scope is sealed product only: singles and merch are also filed under the game
terms and are excluded by slug.

Language: imports must not default to French. The ``produits-scelles-<xx>``
child term carries the language (``-jp``, ``-kr``, ``-cn``, ``-en``, ``-fr``).

Availability: the stock flag decides first, so a sold-out pre-order never reads
as orderable. A product is a pre-order when it carries the ``precommandes``
term (id 1871, matched by id too since only the id was observed), a
``[Précommande]`` / ``[Préco]`` title prefix, or an ``[À Venir]`` one — the
shop announces with ``[À Venir]`` and may open ordering before renaming it.
Any of those + in stock -> PREORDER, + not in stock -> COMING_SOON. Sold-out
items stay listed, so no ``absence_means_unavailable``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS, iter_products, parse_common_fields

LIST_URL = (
    "https://nexthobby.fr/wp-json/wc/store/v1/products"
    "?category={cat}&orderby=id&order=asc&per_page={page_size}&page={page}"
    "&_fields=" + FIELDS
)

# (category id, game word prepended to `category`, game set on the product).
LISTINGS = (
    (1384, "Pokémon", Game.POKEMON),
    (1385, "One Piece", Game.ONE_PIECE),
)

# Product classes outside the sealed scope the core cannot tell apart.
EXCLUDED_SLUGS = frozenset({
    "cartes-a-lunite", "pokemon-jp-cartes-a-lunite", "one-piece-jp-cartes-a-lunite",
    "cartes-gradees",  # single cards / promo cards
    "toys-goodies", "goodies", "papeterie", "accessoires",
    "protections-et-expositions",  # merch and accessories
})

_LANGUAGE_RE = re.compile(r"^produits-scelles-(fr|en|jp|kr|cn)(?:-|$)")
_RUPTURE_RE = re.compile(r"\s*\(Rupture\)\s*$", re.IGNORECASE)
# "[À Venir]", "[Précommande]", "[Précommandes]", "[Pré-commande]", "[Préco]".
_PREORDER_RE = re.compile(
    r"\[\s*(?:(?:à|a)\s+venir|pr[ée]-?co(?:mmandes?)?)\s*\]", re.IGNORECASE
)
PREORDER_TERM_ID = 1871
PREORDER_TERM_SLUG = "precommande"


@register
class NextHobby(BaseScraper):
    name = "nexthobby"
    base_url = "https://nexthobby.fr"

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for cat, label, game in LISTINGS:
            # strict: a 429/WAF page must fail the site, not leave a partial run.
            for item in iter_products(
                self, LIST_URL, params={"cat": cat},
                strict=True, allow_empty=False, what=f"category={cat}",
            ):
                product = self._parse_item(item, label, game)
                if product is None or product.id in seen:
                    continue
                seen.add(product.id)
                yield product

    def _parse_item(self, item: dict, label: str, game: Game) -> Product | None:
        """Parse one Store API product, or ``None`` to skip it."""
        fields = parse_common_fields(item, self)
        if fields is None or fields.slugs & EXCLUDED_SLUGS:
            return None
        return Product(
            id=fields.id,
            name=_RUPTURE_RE.sub("", fields.name),
            url=fields.url,
            price=fields.price,
            availability=self._availability(item, fields.name, fields.slugs),
            image_url=fields.image_url,
            category=f"{label}, {fields.category}",
            game=game,
            language=self._language(fields.slugs),
        )

    @staticmethod
    def _language(slugs: set[str]) -> str | None:
        """The ``produits-scelles-<xx>`` language, or ``None`` when absent or
        contradictory (two codes) — the name then decides, never a guess."""
        codes = {m.group(1) for s in slugs if (m := _LANGUAGE_RE.match(s))}
        return codes.pop() if len(codes) == 1 else None

    @staticmethod
    def _availability(item: dict, name: str, slugs: set[str]) -> Availability:
        term_ids = {c.get("id") for c in item.get("categories") or []}
        preorder = (
            PREORDER_TERM_ID in term_ids
            or any(s.startswith(PREORDER_TERM_SLUG) for s in slugs)
            or bool(_PREORDER_RE.search(name))
        )
        if not item.get("is_in_stock"):
            return Availability.COMING_SOON if preorder else Availability.OUT_OF_STOCK
        if preorder or item.get("is_on_backorder"):
            return Availability.PREORDER
        return Availability.IN_STOCK
