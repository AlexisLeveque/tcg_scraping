"""CuriousPop scraper — bespoke React SPA + JSON API, no HTML scraping.

On 2026-09-11 the site replatformed from WooCommerce (Store API) to a bespoke
React SPA backed by a same-origin JSON API (``/api/articles``); WordPress is
gone (``/wp-json/`` now 404s). This file replaces the old WooCommerce
implementation wholly — see ``specs/curiouspop.md`` for the full recon.

**One unfiltered feed covers the whole catalogue.** ``/api/articles?page=N``
pools Pokémon (category 7), One Piece (category 9) and graded singles
(category 10, empty at recon time) in one paginated, name-agnostic list —
no per-category polling needed (~7 requests/run for 187 products at a fixed
30/page server cap; see spec's "Request budget").

**Sort order: ``SO=CAA`` (created-at ascending), not the frontend's own
``SO=NA`` default.** Verified live 2026-09-11: both orders paginate to the
same 187 unique ids across the same 7 pages. Creation order is preferred
because it keeps earlier pages stable when a product is added mid-run — a
name-sorted list shifts every later page's boundary the moment a product is
added or renamed, which can skip or duplicate an item across two runs;
creation order only ever appends at the end.

**``category`` is deliberately just the category label plus the item's own
game-marker tag ("Pokemon"/"OnePiece"), not every tag** (the spec's own
suggestion). Measured against every item in both fixtures (30 Pokémon + 11
One Piece) with the full label+all-tags string:

- Game detection / ``is_target`` (``scraper.filters``): all 41 items land on
  the right game and are tracked either way — the category *label* alone
  already carries the disambiguating "Cartes One Piece" (real space, matches
  ``GAME_KEYWORDS[Game.ONE_PIECE]``), so tags add nothing there. This mirrors
  CLAUDE.md's project memory "pack_count reads set codes": a tag is not
  cheaper to trust than a title, and here it doesn't even add information.
- Pack-count derivation (``scraper.deals.pack_count``): joining in *every*
  tag changed the pack count for 8 One Piece items whose **name** says only
  "OP09 Booster" / "EB02 Booster" (no quantity word at all) but whose tags
  include "Display" — the type-default table then estimated 24 boosters from
  the tag alone, unconfirmed by the title. That is exactly the tag-read-as-
  quantity-signal failure the project has hit before (pack-count-reads-set-
  codes memory) — the products are plausibly displays, but nothing in the
  title backs it up, and getting it wrong would compute a false 🔥 great-deal
  price/booster. Dropping non-game tags from ``category`` removes the
  ambiguity entirely: with label+game-tag only, pack_count and
  ``scraper.classify`` type derivation are byte-identical to the name-alone
  result for every one of the 41 fixture items.

The category label is still load-bearing on its own for One Piece: see
``GAME_TAG_NAMES``/``CATEGORY_LABELS`` below and the spec's "Game
attribution" for the transcript showing tags-only would misclassify every
One Piece item as ``Game.OTHER``.

**No pre-order concept exists on this platform** (confirmed by string-
searching the frontend bundle — see spec "Availability mapping"): the only
signals are ``quantity`` and ``notforsale``, and there is no
COMING_SOON -> PREORDER split to make here, unlike most other sites in this
project.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

PAGE_SIZE = 30  # fixed server-side cap (tested; an unofficial limit= param is ignored)
MAX_PAGES = 20  # ~3x today's 7 pages (187 products) - warns rather than truncating silently

CATEGORY_LABELS = {
    7: "Scellé Pokémon",
    9: "Cartes One Piece",
    10: "Cartes à l'unité & Gradées",
}
# The only two game-marker tag values seen on any item today (see module
# docstring for why only these two tags are carried into `category`).
GAME_TAG_NAMES = {"Pokemon", "OnePiece"}
# Prefixed onto the API's integer id. The WooCommerce-era scraper keyed on bare
# post ids, and the two number spaces overlap (old 191 was a 29,99 € Palarticho
# coffret, new 191 a 130 € One Piece item) — a bare id would diff one product
# into another and append the new one's prices to the old one's row in
# history.db, which is keyed on (site, site_product_id). "a" for /articles/.
ID_PREFIX = "a"


@register
class CuriousPop(BaseScraper):
    name = "curiouspop"
    base_url = "https://curiouspop.com"
    # No language_hint: the catalogue is mixed French/Japanese-import like
    # every other French shop here (untagged defaults to French).

    def fetch(self) -> Iterable[Product]:
        """Paginate the unfiltered ``/api/articles`` feed and yield one Product per item.

        Stop conditions (mirrors ``sites/blazingtail.py``): an empty page, a
        short page (< ``PAGE_SIZE``), or a page that adds no new id. Bounded by
        ``MAX_PAGES``, which warns rather than looping forever if the endpoint
        ever stops shrinking.

        The response **shape** is guarded separately and more strictly than the
        stop conditions above: a non-JSON body or a non-list JSON body raises
        instead of silently ending pagination. Swallowing it would make a
        broken endpoint look like "no stock" to the diff engine (an empty
        ``fetch()`` here is not neutral — see ``BaseScraper.absence_means_
        unavailable`` and the spec's "Sold-out products stay listed"); raising
        lets the run's per-site exception handling alarm on it instead.
        """
        seen: set[str] = set()
        url = ""
        for page in range(1, MAX_PAGES + 1):
            url = f"{self.base_url}/api/articles?SO=CAA&page={page}"
            raw = self.get(url)
            try:
                data = json.loads(raw)
            except json.JSONDecodeError as exc:
                raise ValueError(f"[{self.name}] non-JSON response from {url}") from exc
            if not isinstance(data, list):
                raise ValueError(
                    f"[{self.name}] expected a JSON array from {url}, "
                    f"got {type(data).__name__}"
                )
            if not data:
                return

            new = 0
            for item in data:
                product = self._parse_item(item)
                if product is None or product.id in seen:
                    continue
                seen.add(product.id)
                new += 1
                yield product

            if len(data) < PAGE_SIZE or new == 0:
                return
        logger.warning(
            "[%s] hit max_pages=%d on %s - listing may be truncated",
            self.name, MAX_PAGES, url,
        )

    def _parse_item(self, item: dict) -> Product | None:
        """Parse a single ``/api/articles`` item dict.

        Returns ``None`` when no stable ``id`` (or the ``slug`` every URL is
        built from) can be derived.
        """
        pid = item.get("id")
        slug = item.get("slug")
        if pid is None or not slug:
            return None

        images = sorted(item.get("images") or [], key=lambda i: i.get("position", 0))
        image_url = (
            self.absolute(f"/uploads/articles/{slug}/{images[0]['slug']}.png")
            if images else None
        )

        tags = item.get("tags") or []
        game_tags = [t["name"] for t in tags if t.get("name") in GAME_TAG_NAMES]
        label = CATEGORY_LABELS.get(item.get("categoryid"), "")
        category = f"{label} {' '.join(game_tags)}".strip()

        return Product(
            id=f"{ID_PREFIX}{pid}",
            name=item.get("name", ""),
            url=self.absolute(f"/articles/{slug}"),
            price=self._format_price(self._effective_price(item)),
            release=None,
            availability=self._availability(item),
            image_url=image_url,
            category=category,
        )

    @staticmethod
    def _effective_price(item: dict):
        """The price the cart charges, per the storefront's own ``nf()`` in
        ``/index.js``: ``promovalue`` (the sale price itself, not a discount)
        when ``promoavailable == 1`` and it is set, else ``price``. Reading
        ``price`` alone would hide every markdown, and a drop is the only
        price change that alerts.
        """
        if item.get("promoavailable") == 1 and item.get("promovalue") is not None:
            return item["promovalue"]
        return item.get("price")

    @staticmethod
    def _format_price(price) -> str | None:
        """French-shop price formatting: two decimals, comma separator.

        ``15`` -> ``"15,00 €"``, ``15.9`` -> ``"15,90 €"``. ``None``/missing
        stays ``None`` (no "coming soon" wording exists on this platform at
        all, per spec — a missing price is just a missing price).
        """
        if price is None:
            return None
        try:
            amount = float(price)
        except (TypeError, ValueError):
            return None
        return f"{amount:.2f} €".replace(".", ",")

    @staticmethod
    def _availability(item: dict) -> Availability:
        """The platform's own stock-badge logic (reverse-engineered from the
        frontend bundle — see spec "Availability mapping"). No pre-order
        state exists on this platform, so this is a plain binary:

        - ``quantity > 0`` and ``notforsale == 0`` -> ``IN_STOCK`` ("Ajouter
          au panier").
        - otherwise -> ``OUT_OF_STOCK`` — both ``quantity == 0`` ("Rupture de
          stock") and the ``quantity > 0`` / ``notforsale == 1`` edge case
          ("Indisponible", admin-pulled despite stock existing) collapse to
          the same non-orderable state; no dedicated enum value fits
          "admin-disabled" and it isn't purchasable either way.
        """
        quantity = item.get("quantity") or 0
        notforsale = item.get("notforsale") or 0
        orderable = quantity > 0 and notforsale == 0
        return Availability.IN_STOCK if orderable else Availability.OUT_OF_STOCK
