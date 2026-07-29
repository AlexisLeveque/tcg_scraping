"""Relic TCG — Shopify ``products.json`` JSON API, no HTML scraping.

A French multi-game store (~5000 published products: Magic, Lorcana, Flesh &
Blood, Riftbound, 1000+ graded singles, 433 accessories) of which only ~221 are
target-game sealed product. A store-wide ``/products.json`` crawl would cost
20+ requests and ~40 MB per run to reach them, so the scraper reads five
hand-picked, **single-game** collections instead — 5 requests/run, one page
each:

- ``pokemon`` (119)                  — the main Pokémon sealed shelf.
- ``pokemon-japonais`` (82)          — JP imports; 68 are in no other collection.
- ``pokemon-display-boosters`` (46)  — adds 2 sealed items the two above miss.
- ``pokemon-coffrets`` (45)          — adds 1 more.
- ``one-piece`` (31)                 — superset of every One Piece sub-collection.

The Pokémon sub-collections overlap heavily (union: 190 items), so ``fetch()``
dedupes by product id. ``nouveautes-*`` / ``precommandes-*`` are fully contained
in the five above and ``a-ne-pas-rater`` adds only graded singles, so both are
skipped for zero coverage loss — see ``specs/relictcg.md`` "Request efficiency".

**``category`` is load-bearing.** Many Pokémon titles here carry no game word at
all (``"Display - Stars Étincelantes [EB09] - FR"``, ``"Pokébox - Méga
Ectoplasma - FR"``), so the central ``config.KEYWORDS`` filter — which matches
on ``name + category`` — would silently drop them. Every scraped collection is
single-game by construction, so the game label is injected into ``category`` and
pinned on ``product.game`` rather than trusted from the title (cf.
``sites/hikaru.py``). See ``specs/relictcg.md`` gotcha #3.

**No pre-order state.** The store exposes no pre-order wording, tag or reliable
shelf (its "Précommandes" collection still lists an item released in March
2026), so availability is the honest two-state mapping of Shopify's own
``available`` flag. An item that opens later fires ``BACK_IN_STOCK``, which
alerts exactly like ``PREORDER_OPEN`` would. See gotcha #1.
"""

from __future__ import annotations

from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.deals import parse_price
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, parse_common_fields

# Collection handle -> the game every product in it belongs to. All five are
# single-game, so there is no mixed feed to fall back to tag detection for.
_LISTINGS: dict[str, Game] = {
    "pokemon": Game.POKEMON,
    "pokemon-japonais": Game.POKEMON,
    "pokemon-display-boosters": Game.POKEMON,
    "pokemon-coffrets": Game.POKEMON,
    "one-piece": Game.ONE_PIECE,
}

_GAME_LABELS: dict[Game, str] = {
    Game.POKEMON: "Pokémon",
    Game.ONE_PIECE: "One Piece",
}


def _cheapest_price(variants: list[dict], available: bool) -> str | None:
    """Price of the cheapest orderable variant (or of any, when none is).

    Mirrors ``sites/vcollect.py``: three live products are split into colour
    variants, so pricing off ``variants[0]`` would quote a colour the buyer may
    not be able to order. Prices are identical across today's splits, but the
    rule costs nothing and stays correct if that changes. A variant whose price
    doesn't parse to a positive amount is skipped, so a Shopify ``"0.00"``
    placeholder reads as "no price yet" rather than a 0 € deal — the same rule
    ``scraper.shopify.parse_common_fields`` applies to single-variant items.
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
class RelicTCG(BaseScraper):
    name = "relictcg"
    base_url = "https://www.relictcg.com"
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
        """Fetch the five collections and yield one Product per unique item.

        The four Pokémon collections overlap (190 unique of 292 rows), so raw
        payloads are accumulated by product id and parsed once. Every listing
        pins the same game for a given product, so the merge order is
        irrelevant — unlike ``sites/hikaru.py``, there is no mixed feed whose
        weaker guess could win. The guarded pagination loop (page cap,
        non-JSON and non-object handling) lives in ``scraper.shopify``.
        """
        raw_by_id: dict[str, tuple[dict, Game]] = {}
        for handle, game in _LISTINGS.items():
            for raw in iter_collection_products(self, handle):
                product_id = str(raw.get("id") or "")
                if product_id:
                    raw_by_id[product_id] = (raw, game)

        for raw, game in raw_by_id.values():
            product = self._parse_product(raw, game)
            if product is not None:
                yield product

    def _parse_product(self, p: dict, game: Game) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        The id/handle/variants guards, the URL and the image are the
        site-agnostic half, handled by ``scraper.shopify.parse_common_fields``
        (``None`` from it means skip this product). Price and availability are
        recomputed across *all* variants (see :func:`_cheapest_price`), which is
        why the helper's single-variant versions of those two fields are not
        used here.
        """
        common = parse_common_fields(p, self.base_url)
        if common is None:
            return None

        variants = p.get("variants") or []
        available = any(v.get("available") for v in variants)

        product = Product(
            id=common.id,
            name=common.title,
            url=common.url,
            price=_cheapest_price(variants, available),
            availability=(
                Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
            ),
            image_url=common.image_url,
            category=self._category(p, game),
        )
        # Single-game collections are unambiguous — pin the game so the central
        # detector (which reads name + category) can't be fooled by a title that
        # names only the set, e.g. "Display - Stars Étincelantes [EB09] - FR".
        product.game = game
        return product

    @staticmethod
    def _category(p: dict, game: Game) -> str:
        """Derive ``category`` as ``"<game label> <product_type>"``.

        The game label is what makes the product visible to
        ``filters.is_target`` / ``detect_game`` when the title never says
        "Pokémon" (gotcha #3). ``product_type`` is the store's own structured
        field — ``""``, ``"Jeux de cartes"``, ``"Cartes à Collectionner"`` or
        ``"Pokémon Japonais"``, none of which contain a ``deal_alert`` type
        keyword — so passing it through adds context without fabricating a
        product-type claim.

        Raw ``tags`` are deliberately **not** included: they are free-form
        merchandising labels (``display``, ``tri-pack``, ``booster``,
        ``premium``) and both ``deals.pack_count`` and ``deal_alert`` read
        ``name + category``, so a tag would assert a product type the item's own
        name never claims. Same rule as ``sites/hikaru.py``.
        """
        product_type = (p.get("product_type") or "").strip()
        # .get, not [game]: if a future listing is ever mapped to a game with no
        # label here (a mixed or third-game shelf), fall back to the bare
        # product_type rather than raising a KeyError out of fetch() and failing
        # the whole site for the run.
        return f"{_GAME_LABELS.get(game, '')} {product_type}".strip()
