"""Monpokestore — Shopify ``products.json`` JSON API, no HTML scraping.

A French Pokémon-first shop (361 published products: 276 tagged ``POKEMON``, 6
``One Piece``, the rest other games and its own "Phoenix Shield" accessory
line). The whole catalogue is two pages of 250 on the store-wide
``/products.json``, so the scraper reads that rather than a handful of
collections — **2 requests/run**, fewer than any per-collection split could
manage while covering strictly more. See ``specs/monpokestore.md`` "Request
efficiency".

**``category`` carries the game label and nothing else.** The feed is
mixed-game, so the game can't be pinned per site; but 39 of the 276
Pokémon-tagged titles never say "Pokémon" (``[DEFAUT]-Coffret Méga-Zygarde-Ex -
VF``), and the central ``config.KEYWORDS`` filter matches on ``name +
category``, so those would be silently dropped. The store's ``tags`` are a
reliable per-product game claim, so the matched game's label goes into
``category`` and is pinned on ``product.game``; an item with no target-game tag
gets no label and falls back to name detection, which is what keeps Magic /
Yu-Gi-Oh / Force of Will out.

The store's ``product_type`` is deliberately **not** passed through, unlike
``sites/relictcg.py`` — here the vocabulary *is* deal-rule type keywords
(``Display``, ``ETB``, ``Duopack/Tripack``) and it is imprecise: four bundles
are typed ``Display``, which would earn a 34,90 € bundle the 36-booster default
(a false 🔥 and a slot in the curated deals channel), and ``Duopack/Tripack``
asserts both word tokens on every one of its 35 items. The names here already
say what each product is. See ``specs/monpokestore.md`` gotcha #1.

**No pre-order state.** The store exposes no pre-order wording, tag or shelf, so
availability is the honest two-state mapping of Shopify's own ``available``
flag. An item that opens later fires ``BACK_IN_STOCK``, which alerts exactly
like ``PREORDER_OPEN`` would. See gotcha #2.
"""

from __future__ import annotations

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.deals import parse_price
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, parse_common_fields

# Store tag (lowercased) -> the game it claims. Rival-game tags (magic,
# yu-gi-oh, fow, lol, lorcana, altered) are deliberately absent: an unmapped tag
# means "no label", which lets the central name-based detection drop the item.
_GAME_TAGS: dict[str, Game] = {
    "pokemon": Game.POKEMON,
    "one piece": Game.ONE_PIECE,
}

_GAME_LABELS: dict[Game, str] = {
    Game.POKEMON: "Pokémon",
    Game.ONE_PIECE: "One Piece",
}


def _tagged_game(p: dict) -> Game | None:
    """The target game the store's own tags claim for ``p``, if exactly one.

    Returns ``None`` when no tag maps to a target game *or* when several do: a
    product tagged both games names neither unambiguously, and injecting the
    wrong label would route it to the wrong channel. Falling back to ``None``
    leaves the decision to the central name-based detector, which is the safe
    default — worst case the item is dropped, never mislabelled.
    """
    tags = p.get("tags") or []
    games = {_GAME_TAGS[t] for tag in tags if (t := str(tag).strip().lower()) in _GAME_TAGS}
    if len(games) != 1:
        return None
    return games.pop()


def _cheapest_price(variants: list[dict], available: bool) -> str | None:
    """Price of the cheapest orderable variant (or of any, when none is).

    Three live products are split into option variants (plush characters,
    Re-Ment figures) whose availability differs per option, so pricing off
    ``variants[0]`` could quote an option the buyer can't order. Prices are
    uniform across today's splits, but the rule costs nothing and stays correct
    if that changes — same reasoning as ``sites/relictcg.py`` and
    ``sites/vcollect.py``. A variant whose price doesn't parse to a positive
    amount is skipped, so a Shopify ``"0.00"`` placeholder reads as "no price
    yet" rather than a 0 € deal.
    """
    prices = [
        parsed[0]
        for v in variants
        if not (available and not v.get("available"))
        and (parsed := parse_price(str(v.get("price") or ""))) is not None
    ]
    if not prices:
        return None
    return f"{min(prices):.2f} €"


@register
class Monpokestore(BaseScraper):
    name = "monpokestore"
    base_url = "https://www.monpokestore.fr"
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
        """Yield one Product per item of the store-wide catalogue.

        The guarded pagination loop (page cap, non-JSON and non-object
        handling) lives in ``scraper.shopify``; passing no handle reads the root
        ``/products.json``, which is the whole catalogue in two pages.
        """
        for raw in iter_collection_products(self):
            product = self._parse_product(raw)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        The id/handle/variants guards, the URL and the image are the
        site-agnostic half, handled by ``scraper.shopify.parse_common_fields``
        (``None`` from it means skip this product). Price and availability are
        recomputed across *all* variants (see :func:`_cheapest_price`), which is
        why the helper's single-variant versions of those two fields are unused.
        """
        common = parse_common_fields(p, self.base_url)
        if common is None:
            return None

        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)
        game = _tagged_game(p)

        product = Product(
            id=common.id,
            name=common.title,
            url=common.url,
            price=_cheapest_price(variants, available),
            availability=(
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            ),
            image_url=common.image_url,
            # Game label only — never product_type (see the module docstring).
            # Empty when the tags name no target game, so the central detector
            # decides and rival-game items fall out of the keyword gate.
            category=_GAME_LABELS[game] if game is not None else "",
        )
        if game is not None:
            # The store's tag is a per-product game claim, so pin it: the
            # central detector reads name + category and would miss the 39
            # Pokémon titles that never spell the game out.
            product.game = game
        return product
