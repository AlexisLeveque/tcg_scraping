"""pokemagique scraper — WooCommerce Store API JSON, no HTML scraping.

The shop was PokeMagique (pokemagique.fr) and now lives at tanchocards.fr; the old
domain only 301s there, so ``base_url`` is the new host. The ``name`` stays
``pokemagique`` so existing state and history keep their key.

One request per run returns the whole catalogue (~51 products, see
specs/pokemagique.md). Three things differ per shop:

- Game: names mostly omit "Pokémon" ("Display Nuit Noire | ME05"), so the game
  comes from the category slugs. Only TCG shelves (``pokemon-*``, ``booster-*``,
  set-named categories) get the "Pokémon" word prefixed into ``category`` and
  ``Product.game`` set; plush, figurines, accessories and other games (Riftbound,
  Naruto) get nothing and are dropped by the core. A generic shelf (``booster-*``,
  ``jap``) only counts as Pokémon when no other game's term is on the product,
  and a One Piece product never gets the Pokémon word. The generic shelf names
  ("Booster FR", "Pokémon JAP", …) are removed from ``category`` so a display is
  not also typed "booster".
- Language: titles carry no tag; it is read from the language shelves and the
  ``short_description`` ("x1 booster | JAP 🇯🇵"), so imports are not defaulted to
  French. ``None`` when absent or contradictory.
- ``short_description`` and ``is_purchasable`` are hand-added to ``_fields``; the
  Store API drops an unknown field silently, so their absence fails the run
  rather than defaulting every import to French.
- Availability: ``is_on_backorder`` -> PREORDER (never observed on this shop),
  price 0 + not purchasable -> COMING_SOON (placeholder awaiting a price),
  else ``is_in_stock``. Sold-out items stay listed, so no
  ``absence_means_unavailable``.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.classify import extract_language
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import FIELDS, iter_products, parse_common_fields

# `short_description` (language) and `is_purchasable` (placeholder tell) are not
# in the shared FIELDS; `description` stays out — it is nearly all of the payload.
LIST_URL = (
    "https://tanchocards.fr/wp-json/wc/store/v1/products"
    "?orderby=id&order=asc&per_page={page_size}&page={page}"
    "&_fields=" + FIELDS + ",short_description,is_purchasable"
)

# Category slugs that mark a Pokémon TCG product. Shelf slugs carry a flag emoji
# percent-encoded after the code, hence prefixes.
_SHELF_PREFIXES = ("pokemon-", "booster-")
_POKEMON_SLUGS = frozenset({
    "nuit-noire", "chaos-ascendant", "equilibre-parfait", "jap",
    "storm-emeralda", "chasing-glory-together",
})
# Generic shelves dropped from `category` (they also say "Booster"/"Pokémon").
_SHELF_SLUGS = frozenset({"jap"})
# Terms of the other games the shop sells: a product carrying one is never
# attributed to Pokémon off a generic shelf.
_OTHER_GAME_SLUGS = frozenset({"one-piece", "riftbound", "naruto-mythos"})
_EXTRA_FIELDS = ("short_description", "is_purchasable")
_LANG_SLUG = re.compile(r"^(?:pokemon|booster)-(fr|jap|chn)(?:-|$)")
_SLUG_LANG = {"fr": "fr", "jap": "jp", "chn": "cn"}
_TAGS = re.compile(r"<[^>]+>")


def _clean(text: str | None) -> str:
    """Collapse whitespace (names are already unescaped by parse_common_fields)."""
    return " ".join((text or "").split())


@register
class Pokemagique(BaseScraper):
    name = "pokemagique"
    base_url = "https://tanchocards.fr"

    def fetch(self) -> Iterable[Product]:
        # strict: a WAF page must fail the site, not read as an empty shop.
        for item in iter_products(self, LIST_URL, strict=True, allow_empty=False):
            product = self._parse_item(item)
            if product is not None:
                yield product

    def _parse_item(self, item: dict) -> Product | None:
        """Parse one Store API product, or ``None`` to skip it."""
        missing = [k for k in _EXTRA_FIELDS if k not in item]
        if missing:
            raise ValueError(f"{self.name}: _fields dropped {', '.join(missing)}")
        fields = parse_common_fields(item, self)
        if fields is None:
            return None

        slugs = fields.slugs
        is_op = "one-piece" in slugs
        is_pokemon = not (slugs & _OTHER_GAME_SLUGS) and any(
            s.startswith(_SHELF_PREFIXES) or s in _POKEMON_SLUGS for s in slugs
        )
        names = [
            _clean(c.get("name"))
            for c in fields.categories
            if not (
                (c.get("slug") or "").startswith(_SHELF_PREFIXES)
                or c.get("slug") in _SHELF_SLUGS
            )
        ]
        if is_pokemon:
            names.insert(0, "Pokémon")
        game = Game.ONE_PIECE if is_op else Game.POKEMON if is_pokemon else Game.OTHER

        return Product(
            id=fields.id,
            name=_clean(fields.name),
            url=fields.url,
            price=fields.price,
            availability=self._availability(item),
            image_url=fields.image_url,
            category=", ".join(n for n in names if n),
            language=self._language(item, slugs),
            game=game,
        )

    @staticmethod
    def _availability(item: dict) -> Availability:
        # Backorder first: a backordered item also reports in stock.
        if item.get("is_on_backorder"):
            return Availability.PREORDER
        price = (item.get("prices") or {}).get("price")
        if price in (None, "", "0", 0) and not item.get("is_purchasable"):
            return Availability.COMING_SOON  # placeholder awaiting a price
        if item.get("is_in_stock"):
            return Availability.IN_STOCK
        return Availability.OUT_OF_STOCK

    @staticmethod
    def _language(item: dict, slugs: set[str]) -> str | None:
        """fr/jp/cn from the language shelves and short_description, else None."""
        found: set[str] = set()
        for slug in slugs:
            m = _LANG_SLUG.match(slug)
            if m:
                found.add(_SLUG_LANG[m.group(1)])
        # Raw HTML from the API (not unescaped by parse_common_fields).
        text = _clean(html.unescape(_TAGS.sub(" ", item.get("short_description") or "")))
        lang = extract_language(text)
        if lang:
            found.add(lang)
        return found.pop() if len(found) == 1 else None
