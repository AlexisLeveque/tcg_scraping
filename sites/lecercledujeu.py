"""lecercledujeu scraper — WooCommerce Store API JSON, no HTML scraping.

lecercledujeu.fr is a WordPress/WooCommerce shop whose public, unauthenticated
Store API (``/wp-json/wc/store/v1/products``) exposes everything we need —
``id``, ``name``, ``permalink``, ``prices``, ``is_in_stock``, ``categories``,
``images`` — so there is no HTML to parse. Same endpoint family as
``sites/lantredepo.py`` / ``sites/all4play.py`` / ``sites/pokemoms.py``.

Like ``lantredepo`` (and unlike ``all4play``, whose combined query was rejected
because two Pokémon accessories carried only a subcategory slug), every one of
this store's 25 Pokémon/One Piece products carries its game's literal category
slug on its own ``categories`` field — so a single combined
``category=pokemon,one-piece`` request covers the whole catalogue in **one
request per run**, and game/category are read per-product rather than fixed per
listing. See specs/lecercledujeu.md.

Two things set this store apart from its siblings:

*Pre-orders are structured data.* Where ``lantredepo`` has to sniff a
``"Précommande – "`` name prefix, this shop runs a real WooCommerce pre-order
plugin, so the state is an explicit field: ``add_to_cart.text`` reads
``"Précommandez maintenant"`` instead of ``"Ajouter au panier"``. Such an item
is orderable *now*, so it maps to PREORDER (never COMING_SOON — this site has
no "announced but unbuyable" state at all).

*Sold-out products are hidden from the catalogue.* WooCommerce's "hide out of
stock items" setting is on: a 400-product store-wide sample returned
``is_in_stock: True`` without a single exception. A product that sells out
therefore *disappears* from the response rather than flipping to OUT_OF_STOCK
(the ``is_in_stock`` fallback below is defensive only).

That inverts the runner's default reading of a missing product. Normally
absence means a *fetch gap*, so ``runner`` carries the last snapshot forward
(``{**previous, **snapshots}``) to protect dedup history — but here it would
make a sell-out invisible **and silence the restock**: a product returning at
its old price diffs equal to its stale ``in_stock`` snapshot and emits nothing
at all, losing the single most valuable alert this project sends. So this
scraper sets ``absence_means_unavailable``, and the runner marks a missing
product OUT_OF_STOCK instead, arming BACK_IN_STOCK for its return. The price of
that flag is that a truncated response would mark the shortfall sold out, which
is why ``fetch`` raises on any malformed or empty page rather than yielding a
partial catalogue. See specs/lecercledujeu.md "Gotchas".
"""

from __future__ import annotations

import html
import logging
import unicodedata
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register
from scraper.woocommerce import iter_products, parse_common_fields

logger = logging.getLogger(__name__)

# The apex host, not www. — www.lecercledujeu.fr 301s here, and paying a
# redirect on every one of ~288 daily runs buys nothing.
LIST_URL = (
    "https://lecercledujeu.fr/wp-json/wc/store/v1/products"
    "?category=pokemon,one-piece&per_page={page_size}&page={page}"
)

# WooCommerce category slug -> Game, read per-product from each item's own
# `categories` field (not fixed per listing, since one combined request
# covers both games — see module docstring).
_SLUG_TO_GAME = {"pokemon": Game.POKEMON, "one-piece": Game.ONE_PIECE}


def _fold_accents(text: str) -> str:
    """Lowercase ``text`` with accents stripped, for accent-insensitive matching."""
    return (
        unicodedata.normalize("NFD", text)
        .encode("ascii", "ignore")
        .decode("ascii")
        .lower()
    )


@register
class LeCercleDuJeu(BaseScraper):
    name = "lecercledujeu"
    base_url = "https://lecercledujeu.fr"
    # No game_hint (one request covers both games; game is read per-product).
    # No throttle_group/impersonate — self-hosted WooCommerce on its own
    # infrastructure, plain requests gets a 200 (see spec).
    #
    # This shop hides sold-out products from the catalogue, so a product missing
    # from a run has sold out rather than been missed. fetch() upholds the
    # attribute's contract: it returns the complete catalogue or raises.
    absence_means_unavailable = True

    def fetch(self) -> Iterable[Product]:
        """Yield the site's whole Pokémon/One Piece catalogue, or raise.

        Never yields a *partial* catalogue: because this scraper sets
        ``absence_means_unavailable``, a product missing from the run is recorded
        as sold out, so a silently-truncated response would mark the shortfall
        OUT_OF_STOCK and alert the lot as BACK_IN_STOCK next run. Any malformed
        or empty response therefore raises, which fails the site loudly (red on
        the status board, and the alarm channel after
        ``ALARM_MIN_CONSECUTIVE_FAILURES`` runs) instead of going quietly dark.

        This is deliberately stricter than the sibling ``lantredepo`` /
        ``all4play`` scrapers, which treat a non-JSON body as the end of
        pagination — a reading that is only safe for a site whose state does not
        depend on the catalogue being complete. ``allow_empty=False`` covers the
        remaining case: a TCG shop with zero Pokémon *and* zero One Piece
        products is a broken query or a cold cache, never a real catalogue.
        """
        for item in iter_products(
            self,
            LIST_URL,
            strict=True,
            allow_empty=False,
            what="category=pokemon,one-piece",
        ):
            product = self._parse_item(item)
            if product is not None:
                yield product

    def _parse_item(self, item: dict) -> Product | None:
        """Parse a single WooCommerce Store API product dict.

        Returns ``None`` when no stable ``id`` can be derived, or when the
        product carries neither target game's category slug (shouldn't
        happen given the query, but guarded defensively).
        """
        fields = parse_common_fields(item, self)
        if fields is None:
            return None

        game = Game.OTHER
        for c in fields.categories:
            mapped = _SLUG_TO_GAME.get(c.get("slug"))
            if mapped is None:
                continue
            if game is Game.OTHER:
                game = mapped  # first game slug wins, regardless of ordering
            elif mapped is not game:
                logger.warning(
                    "[%s] product %s carries conflicting game slugs; keeping %s",
                    self.name, item.get("id"), game.name,
                )
        if game is Game.OTHER:
            return None

        return Product(
            id=fields.id,
            name=fields.name,
            url=fields.url,
            game=game,
            category=fields.category,
            price=fields.price,
            release=None,  # not exposed anywhere in the Store API
            availability=self._availability(item),
            image_url=fields.image_url,
        )

    def _availability(self, item: dict) -> Availability:
        """Map one Store API item to an :class:`Availability`.

        The pre-order plugin swaps the cart button's label, so
        ``add_to_cart.text`` is the pre-order signal — a structured field, unlike
        the sibling stores' name-prefix conventions. It is checked first: a
        pre-order also reports ``is_in_stock: True``, so the plain stock check
        below would otherwise swallow it.

        ``stock_availability.text`` is deliberately *not* matched on — it is
        presentational and varies with the count ("En stock", "Plus que 1 en
        stock", "En stock (peut être commandé)", and one product with ""). The
        booleans are the stable half.
        """
        cart_text = (item.get("add_to_cart") or {}).get("text") or ""
        if "precommand" in _fold_accents(html.unescape(cart_text)):
            # Refined by is_in_stock, like lantredepo does with its name prefix:
            # if the plugin keeps rendering the pre-order button after the
            # allocation is exhausted, the item is announced but not buyable.
            # Reporting PREORDER there would push an unbuyable product into the
            # curated deal channels, which the COMING_SOON gate exists to prevent.
            return (
                Availability.PREORDER
                if item.get("is_in_stock")
                else Availability.COMING_SOON
            )

        # Backorder ("Disponible sur commande", is_on_backorder: True) also
        # reports is_in_stock True and is genuinely buyable now, so it lands on
        # IN_STOCK here — correct: the reader can act on it, and nothing about
        # it concerns an unreleased product.
        if item.get("is_in_stock"):
            return Availability.IN_STOCK
        # Defensive only: this store hides sold-out products from the catalogue
        # rather than listing them out of stock (see module docstring).
        return Availability.OUT_OF_STOCK
