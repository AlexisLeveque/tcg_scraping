"""Philibert scraper.

Two hardcoded parent-category listings (Pokémon, One Piece) — each is a strict
superset of its own subcategories (see ``specs/philibert.md``), so only the
parent URLs are fetched. Server-rendered PrestaShop HTML; no JSON API exists
at the listing level (only per product-detail page), so we parse the
category listing markup directly.

**Sold-out products are hidden, so absence is the sell-out signal**
(``absence_means_unavailable``, verified live 2026-10-03). The full catalogue
that day was 172 products and **none** was out of stock; the 28 products state
still carried as in-stock / pre-order were simply gone from the listings, and
the two product pages probed (ETB ME05 Nuit Noire 177323, OP13 display 163428)
no longer exist — they redirect to their category listing. Without the flag a
restock at the old price diffed equal to the stale snapshot and alerted
nothing.

The flag's contract is that ``fetch()`` returns the **complete** catalogue or
raises: a page with no product cards (an Akamai interstitial served as 200, an
error page), a missing paginator, or running into :data:`MAX_PAGES` all raise
rather than end the listing early, since a truncated run would otherwise mark
every product past the gap as sold out. An HTTP error (the 403 of a live block)
already raises from ``self.get``. The one empty page accepted is a first page
that is recognisably the shop's own category template with a zero product
count: with sold-out items hidden, a fully sold-out category looks like that,
and it must record its products as sold out rather than fail the whole site.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

PRODUCT_ID_RE = re.compile(r"/(\d+)-")

# Pages per listing (48 products each). Pokémon is 3 pages today, One Piece 1.
# Reaching the cap raises: under absence_means_unavailable a truncated
# catalogue would read as a mass sell-out.
MAX_PAGES = 8


@register
class Philibert(BaseScraper):
    name = "philibert"
    base_url = "https://www.philibertnet.com"

    # Kept because it is free, not because it is proven: during the 2026-07-27
    # block Akamai refused *every* client tried — curl, urllib3, curl_cffi with a
    # perfect Chrome fingerprint, and a real headless Chromium — including the
    # bare homepage, which points at an IP-level decision no fingerprint undoes.
    # The block decayed on its own (as the 2026-07-05 one had), so what got us
    # back is cadence, not this line. Cadence is therefore where any future fix
    # goes too: SITE_MIN_INTERVAL + SITE_ACTIVE_HOURS in config.py (2026-08-05:
    # ~25–35 min, Mon–Fri 08–18h).
    impersonate = "chrome"

    # The shop hides sold-out products: see the module docstring for the
    # evidence and for why fetch() raises on every kind of partial read.
    absence_means_unavailable = True

    # (category path, game, static category label) — both are parent categories,
    # confirmed supersets of their respective subcategories (see spec).
    _listings = [
        ("/fr/212-pokemon", Game.POKEMON, "Pokémon"),
        ("/fr/15860-one-piece-le-jeu-de-cartes", Game.ONE_PIECE, "One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        for path, game, category in self._listings:
            yield from self._scrape_listing(path, game, category)

    def _scrape_listing(self, path: str, game: Game, category: str) -> Iterable[Product]:
        """Paginate through ``path`` (fixed 48/page) and yield one Product per block.

        Stops as soon as the current page is the last one, rather than fetching
        one extra page to confirm an empty result — this keeps the run at the
        budgeted 4 requests (3 Pokémon pages + 1 One Piece page) instead of 6.
        The paginator's own "next" control carries ``aria-disabled="true"`` on
        the last page (absent otherwise) — rendered as an ``<a>`` until
        2026-11-30, a ``<span>`` since.

        Strict, because of ``absence_means_unavailable``: a page with no
        product cards (other than a first page that is recognisably the shop's
        own empty category, see :meth:`_is_empty_category_page`), a page with
        no paginator at all, and the page cap each
        raise ``ValueError`` instead of ending the listing — the paginator is
        rendered on every page including a single-page listing, so its absence
        means this is not the page we asked for.
        """
        url = f"{self.base_url}{path}"
        for page in range(1, MAX_PAGES + 1):
            html = self.get(f"{url}?p={page}")
            soup = self.soup(html)

            blocks = soup.select("div.product-card")
            if not blocks:
                # A category whose products are *all* sold out is a real empty
                # page here (sold-out items are hidden), and must end the
                # listing — raising would fail the whole site every run and
                # never record those products as sold out.
                if page == 1 and self._is_empty_category_page(soup):
                    return
                raise ValueError(
                    f"philibert: no product cards on page {page} of {url} — "
                    "refusing a partial catalogue (absence_means_unavailable)"
                )

            for block in blocks:
                product = self._parse_block(block, game, category)
                if product is not None:
                    yield product

            # Any tag, not just <a>: since 2026-11-30 the disabled "next" on
            # the last page is a <span aria-disabled="true"> (it was an <a>
            # before), and an a-only selector read that as no paginator.
            next_link = soup.select_one(".paginator-item.paginator-item__next")
            if next_link is None:
                raise ValueError(
                    f"philibert: no paginator on page {page} of {url} — cannot "
                    "tell the last page from a truncated one"
                )
            if next_link.get("aria-disabled") == "true":
                return
        raise ValueError(
            f"philibert: {url} hit the {MAX_PAGES}-page cap — refusing a "
            "possibly truncated catalogue"
        )

    @staticmethod
    def _is_empty_category_page(soup) -> bool:
        """True for the shop's own category template, rendered with no products.

        No legitimately empty page has been observed, so this rests on
        structure seen on every normal listing (fixtures, 2026-10-03 live):
        ``<body id="category">``, the ``h1.category-header__title`` category
        header, and the ``#cat-filter-total-products`` counter. An Akamai block
        or interstitial carries none of them. The page counts as empty only if
        the template is there **and** the counter, when rendered, reads 0 — a
        template claiming products while showing no cards is a rendering fault
        and still raises. (Assumption: an empty category keeps this template;
        if Philibert renders it otherwise, the site fails loudly, which is the
        safe direction.)
        """
        if soup.select_one("body#category") is None:
            return False
        if soup.select_one("h1.category-header__title") is None:
            return False
        counter = soup.select_one("#cat-filter-total-products")
        if counter is None:
            return True
        return counter.get_text(strip=True) == "0"

    def _parse_block(self, block, game: Game, category: str) -> Product | None:
        title_tag = block.select_one("p.product-card__content-title a.product-card__title")
        if not title_tag:
            return None
        href = title_tag.get("href", "")
        product_id = block.get("data-pid") or self._extract_id(href)
        if not product_id:
            return None

        name = title_tag.get_text(strip=True)

        price_tag = block.select_one("p.product-card__price")
        price = price_tag.get_text(strip=True) if price_tag else None

        release_tag = block.select_one(
            ".badge.bg-badge-comingsoon.badge-bottom .badge-label, "
            ".badge.bg-badge-preorder.badge-bottom .badge-label"
        )
        release = release_tag.get_text(strip=True) if release_tag else None

        img_tag = block.select_one(".product-card__thumbs img.product-card__thumb")
        image_url = self.absolute(img_tag["src"]) if img_tag and img_tag.get("src") else None

        return Product(
            id=str(product_id),
            name=name,
            url=self.absolute(href),
            game=game,
            category=category,
            price=price,
            release=release,
            availability=self._availability(block),
            image_url=image_url,
        )

    @staticmethod
    def _extract_id(href: str) -> str | None:
        m = PRODUCT_ID_RE.search(href)
        return m.group(1) if m else None

    @staticmethod
    def _availability(block) -> Availability:
        """Derive availability from the exact badge/stock-label class present.

        Sale/discount badges (``bg-badge-sale``, ``bg-badge-redprice``) share
        the same *position* classes as availability badges — always match the
        specific ``bg-badge-comingsoon``/``bg-badge-preorder`` class, never
        position alone, or a discounted in-stock item gets misread.
        """
        if block.select_one(".badge.bg-badge-comingsoon"):
            return Availability.COMING_SOON
        if block.select_one(".badge.bg-badge-preorder"):
            return Availability.PREORDER
        if block.select_one(".stock-label.out-of-stock"):
            return Availability.OUT_OF_STOCK
        if block.select_one("p.product-card__price"):
            return Availability.IN_STOCK
        return Availability.UNKNOWN
