"""EldarTcg scraper — WooCommerce Store API JSON, no HTML scraping.

Not Shopify — this is WordPress + WooCommerce, scraped via the public,
unauthenticated WooCommerce Store API (``/wp-json/wc/store/v1/products``),
the same endpoint family as ``sites/pokemoms.py`` / ``sites/all4play.py`` /
``sites/figuyatta.py`` / ``sites/konobacards.py``. Confirmed via plain
``requests`` returning a clean ``200`` + valid JSON, no TLS-fingerprint block
— do **not** set ``throttle_group``/``impersonate`` here.

Both games are fetched via their site's own top-level, cumulative category id
(Pokémon ``159``, One Piece CG ``173``) — confirmed structurally to already
include every descendant subcategory (boosters, displays, decks, accessories,
sleeves, binders, ...), so one request per game (paginated) covers the whole
catalogue with no per-leaf fan-out — see ``specs/eldartcg.md`` "Request
budget".

**Availability has no clean structural "open pre-order" signal on this site**
(same dead end documented for figuyatta/konobacards/pokemoms):
``is_purchasable`` is ``true`` on every sampled product regardless of stock,
and ``is_on_backorder`` was ``False`` on every one of the 420+500 products
sampled during recon — this site doesn't even have a pre-order plugin
installed. So ``is_in_stock and is_on_backorder`` is shipped as the
structurally-correct PREORDER signal per WooCommerce's own core semantics,
even though it is completely unverified against a live example — see
``specs/eldartcg.md`` "Availability mapping". Out-of-stock free-text
release-date mentions exist but are too sparse (4 of 420 products, three
different inconsistent phrasings) to build a reliable COMING_SOON split the
way pokemoms.fr's fairly consistent line allowed — every out-of-stock product
here maps uniformly to ``OUT_OF_STOCK``.
"""

from __future__ import annotations

import html
import json
import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Game, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# The Store API's confirmed hard cap (per_page=150/250 returns HTTP 400);
# also our stop signal — a short page is the last one.
PAGE_SIZE = 100

# Hard ceiling on pages per category, in case the endpoint ever ignores ?page
# and keeps returning a full page (WAF, edge cache). Both target categories
# fit in 2-3 pages today (132, 288 items), so this is generous headroom.
MAX_PAGES = 10

# Both are the site's own top-level, cumulative game categories — see
# specs/eldartcg.md "Request budget" for how this was confirmed to already
# include every subcategory (boosters/displays/decks/accessories/...).
# The game label is carried alongside the id (hardcoded per listing, not read
# from the product's own leaf category) so it can be folded back into
# Product.category — see _combine_category / the CATEGORIES-note below.
CATEGORIES: list[tuple[int, Game, str]] = [
    (159, Game.POKEMON, "Pokémon"),
    (173, Game.ONE_PIECE, "One Piece"),
]


def _combine_category(game_label: str, product_type: str) -> str:
    """Fold the (hardcoded, per-listing) game label into the per-product leaf
    type, e.g. ``("Pokémon", "Boosters")`` -> ``"Pokémon Boosters"``.

    `filters.is_target` gates tracking on name+category text against KEYWORDS
    (``"pokemon"``/``"one piece"``) and ignores ``product.game`` — so a leaf
    category of just ``"Boosters"`` on a product whose *name* happens not to
    spell out the game (e.g. ``"Booster EB08 – FR"``) would be silently
    dropped from tracking. All 420 fixture names do carry the game word today,
    but folding the label in closes that latent silent-miss, matching
    ``sites/pokemoms.py`` and the ``category-carries-game-and-type`` note.
    Skips the prefix when the leaf already names the game (e.g. a
    ``"One Piece CG"`` leaf) to avoid an awkward doubled label.
    """
    if not product_type:
        return game_label
    if normalize(game_label) in normalize(product_type):
        return product_type
    return f"{game_label} {product_type}"


@register
class EldarTcg(BaseScraper):
    name = "eldartcg"
    # www.eldartcg.com 301s to the bare host — call the API on the bare host
    # to skip the extra hop (see spec).
    base_url = "https://eldartcg.com"
    # Not Shopify: no throttle_group/impersonate needed (plain requests works
    # cleanly — see spec).

    def fetch(self) -> Iterable[Product]:
        for category_id, game, game_label in CATEGORIES:
            yield from self._scrape_category(category_id, game, game_label)

    def _scrape_category(
        self, category_id: int, game: Game, game_label: str
    ) -> Iterable[Product]:
        """Paginate ``category=category_id`` and yield one Product per item.

        Plain REST offset pagination: loop until a page returns fewer than
        ``PAGE_SIZE`` items (or an empty array) — no "next page" link to
        follow. Bounded by ``MAX_PAGES``, and a non-JSON/non-list body ends
        this category cleanly rather than aborting the whole site run — the
        runner materialises ``fetch()`` with ``list()``, so an exception here
        would discard every product already yielded, not just the failed
        page.
        """
        for page in range(1, MAX_PAGES + 1):
            url = (
                f"{self.base_url}/wp-json/wc/store/v1/products"
                f"?category={category_id}&per_page={PAGE_SIZE}&page={page}"
            )
            try:
                data = json.loads(self.get(url))
            except json.JSONDecodeError:
                logger.warning(
                    "[%s] non-JSON response for %s; skipping rest of category",
                    self.name, url,
                )
                return
            # A valid-JSON but non-list 200 body (a WooCommerce error object
            # served with status 200, or an edge/WAF error page as JSON)
            # slips past the JSONDecodeError guard above; iterating it would
            # hand _parse_item a bare string key and raise out of the whole
            # site fetch. Treat it as the end of the category instead.
            if not isinstance(data, list):
                logger.warning(
                    "[%s] expected a JSON array from %s, got %s; skipping "
                    "rest of category", self.name, url, type(data).__name__,
                )
                return
            if not data:
                return

            for item in data:
                product = self._parse_item(item, game, game_label)
                if product is not None:
                    yield product

            if len(data) < PAGE_SIZE:
                return
        logger.warning(
            "[%s] hit the %d-page cap on category %s; results may be truncated",
            self.name, MAX_PAGES, category_id,
        )

    def _parse_item(
        self, item: dict, game: Game, game_label: str
    ) -> Product | None:
        """Parse a single WooCommerce Store API product dict.

        Returns ``None`` when no stable ``id`` can be derived.
        """
        product_id = item.get("id")
        if not product_id:
            return None

        # url is load-bearing (the Discord alert links to it). An empty
        # permalink would resolve via self.absolute("") to the site
        # homepage, so skip the product entirely rather than emit a link
        # that points nowhere useful. The Store API always populates
        # permalink; this is a defensive guard, not a live case.
        permalink = item.get("permalink") or ""
        if not permalink:
            return None

        # `item.get("name", "")` returns None (not "") when the key is present
        # with a JSON null, and html.unescape(None) raises — the API always
        # populates name, so `or ""` is a defensive guard.
        name = html.unescape(item.get("name") or "")

        price = None
        prices = item.get("prices") or {}
        minor = prices.get("price")
        # WooCommerce serves the price as a minor-units *string* ("1500"); guard
        # both the string and integer forms of an empty/zero price so a bogus
        # "0,00 €" never gets emitted (which would trigger a PRICE_APPEARED).
        if minor not in (None, "", "0", 0):
            unit = prices.get("currency_minor_unit", 2)
            euros, cents = divmod(int(minor), 10 ** unit)
            price = f"{euros},{cents:0{unit}d} €"

        is_in_stock = bool(item.get("is_in_stock"))
        is_on_backorder = bool(item.get("is_on_backorder"))
        availability = self._availability(is_in_stock, is_on_backorder)

        images = item.get("images") or []
        # src is already absolute, but guard the None case: an image entry
        # lacking "src" would make self.absolute(None) -> urljoin(base, None)
        # raise TypeError and abort the whole site fetch.
        src = images[0].get("src") if images else None
        image_url = self.absolute(src) if src else None

        # Every sampled product (420/420) has exactly one categories entry —
        # no generic "Pokémon"/"One Piece CG" umbrella tag alongside it, so
        # there is no alphabetical-ordering trap to handle here (unlike
        # pokemoms/all4play): just take the sole entry. The game label is then
        # folded in (see _combine_category) so filters.is_target keeps tracking
        # products whose name alone doesn't spell out the game.
        categories = item.get("categories") or []
        leaf = html.unescape(categories[0].get("name", "")) if categories else ""
        category = _combine_category(game_label, leaf)

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(permalink),
            game=game,
            category=category,
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _availability(is_in_stock: bool, is_on_backorder: bool) -> Availability:
        if is_in_stock and is_on_backorder:
            # Structurally derived from WooCommerce's native "Allow
            # backorders" setting; unverified live at recon time
            # (is_on_backorder is False on every sampled product, and no
            # pre-order plugin is even installed) — see specs/eldartcg.md
            # "Availability mapping". Shipped anyway: cheap, correct per
            # WooCommerce semantics, and self-corrects the day a real
            # backorder-flagged product appears.
            return Availability.PREORDER
        if is_in_stock:
            return Availability.IN_STOCK
        # No structural signal distinguishes "announced, not yet released"
        # from "sold out" on this site — see spec. Uniformly OUT_OF_STOCK.
        return Availability.OUT_OF_STOCK
