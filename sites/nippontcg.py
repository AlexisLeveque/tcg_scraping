"""Nippon TCG scraper.

Standalone PrestaShop 1.7 shop (o2switch, "child_warehouse"/IQIT theme). Both
listing URLs below are top-level category *parents* that between them cover the
whole catalogue in 2 requests (verified in recon: the per-game child categories
are a strict subset, and one is even missing 2 real products the parent lists
— see specs/nippontcg.md "Redundant listings dropped"). ``/nos-displays`` is the
parent of ``/displays-japonais`` *and* of ``/displays-chinois``, a category
that appeared after recon and held 10 Chinese Pokémon displays nobody saw
(audit 2026-10-03); it replaced ``/displays-japonais`` at no request cost.

The listing pages are mixed-game (Pokémon, One Piece, Yu-Gi-Oh!, Dragon Ball,
Lorcana, Palworld side by side) with no ``game_hint``. Most titles spell out
their own game, so the core's keyword/game detection on ``name`` does the
filtering. ``category`` is the breadcrumb/type ("Coffrets & Éditions
Spéciales", "Nos Displays", "Précommandes") — **plus the game** for every
product the shop files under its One Piece coffrets child (``/one-piece``, one
extra request): "Premium Card Collection …", "Shanks Starter Deck ST-23" and
nine other One Piece titles never name the game, and were fetched and then
dropped by ``filters.is_target`` until 2026-10-03. The child mainly
*annotates* — coverage comes from the parents, so a product the child misses
keeps its title-based detection — but a product only the child lists
(mis-filed at the parent) is yielded too, rather than lost.

Single promo cards, figurines, blind boxes, magazines and guides share the
coffrets listing with sealed product; :func:`is_excluded` drops them on whole
title tokens (a *class* the core cannot tell apart — not a keyword gate).
"""

from __future__ import annotations

import html
import json
import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register

# "Affichage 1-115 de 115 article(s)" — the page's own total-count counter,
# used as a defensive check that a single request already returned everything.
SHOWING_RE = re.compile(r"de\s+(\d+)\s+article")

# Bound on the defensive fallback below, mirroring scraper/shopify.py's cap.
MAX_PAGES = 20

logger = logging.getLogger(__name__)

# Classes the core cannot tell from sealed product, matched on the
# accent-stripped, lowercased title as whole tokens:
_EXCLUDED_RE = re.compile(
    r"(?<![\d.,])\b1\s+carte\b"          # "(1 carte)", "– 1 Carte": a single
    r"|\bcartes?\s+promo\b|\bpromo\s+card\b"  # a promo card, alone or riding along
    r"|\b(?:lot|set)\s+complet\b"         # a complete set of singles
    r"|\bmagazine\b|\bcomplete\s+guide\b|\bguidebook\b"
    r"|\bblind\s+box\b|\bplaymat\b"
)
# A figurine is merch unless it ships inside a sealed container ("Coffret
# Collector Dracaufeu - Figurine").
_FIGURINE_RE = re.compile(r"\bfigurines?\b")
_SEALED_RE = re.compile(r"\b(?:coffrets?|displays?|decks?|boosters?)\b")


def is_excluded(name: str) -> bool:
    """True for a single/promo card, figurine, blind box or magazine."""
    text = normalize(name)
    if _EXCLUDED_RE.search(text):
        return True
    return bool(_FIGURINE_RE.search(text)) and not _SEALED_RE.search(text)


@register
class NipponTCG(BaseScraper):
    name = "nippontcg"
    base_url = "https://www.nippontcg.fr"

    # Both are top-level category *parents* (not the per-game children) — see
    # the spec's "Redundant listings dropped" for why the parent is the
    # correct, leaner and more complete choice. `resultsPerPage=300` gives
    # ~2.6x headroom over the current catalogue (115); deliberately not the
    # theme's own "show all" value (99999) — that exact value got
    # gentlemen_du_jeu blocked by its WAF.
    #
    # `q=1` is mandatory on every request carrying `page=`/`resultsPerPage=` —
    # a site-specific quirk: the bare param 404s, any non-empty `q=` fixes it.
    _list_urls = [
        "https://www.nippontcg.fr/coffrets-editions-speciales",
        "https://www.nippontcg.fr/nos-displays",
    ]

    # Per-game children: they put the game into ``category``, and add what
    # only they list — see the module docstring. ``(game label, url)``.
    _game_urls = [
        ("One Piece", "https://www.nippontcg.fr/one-piece"),
    ]

    # Page size used on every request, fallback pages included.
    _PAGE_SIZE = 300

    def fetch(self) -> Iterable[Product]:
        # 1. The game children first, to learn which ids belong to which game.
        game_of: dict[str, str] = {}
        game_only: dict[str, Product] = {}
        for label, url in self._game_urls:
            for product in self._scrape_listing(url):
                game_of.setdefault(product.id, label)
                game_only.setdefault(product.id, product)

        # 2. The parents carry the coverage; annotate with the game on the way.
        seen: set[str] = set()
        for list_url in self._list_urls:
            for product in self._scrape_listing(list_url):
                seen.add(product.id)
                yield from self._finish(product, game_of)

        # 3. Anything only the game child lists (mis-filed at the parent).
        for pid, product in game_only.items():
            if pid not in seen:
                yield from self._finish(product, game_of)

    @staticmethod
    def _finish(product: Product, game_of: dict[str, str]) -> Iterable[Product]:
        """Add the game to ``category`` and drop the excluded classes."""
        if is_excluded(product.name):
            return
        label = game_of.get(product.id)
        if label:
            product.category = (
                f"{product.category} ({label})" if product.category else label
            )
        yield product

    def _scrape_listing(self, list_url: str) -> Iterable[Product]:
        body = self.get(f"{list_url}?q=1&resultsPerPage={self._PAGE_SIZE}")
        soup = self.soup(body)
        blocks = soup.select("article.js-product-miniature")
        full_names = self._full_names(soup)
        seen_ids = set()
        for block in blocks:
            product = self._parse_block(block, full_names)
            if product is not None:
                seen_ids.add(product.id)
                yield product

        # Defensive fallback: the page's own counter says more products exist
        # than this single request returned (catalogue grew past the 300 cap).
        # Not exercised today (115/91 products, both well under 300).
        total = self._showing_total(soup)
        if total is not None and total > len(blocks):
            yield from self._paginate(list_url, start_page=2, seen_ids=seen_ids)

    def _paginate(self, list_url: str, start_page: int, seen_ids: set) -> Iterable[Product]:
        # `resultsPerPage` must be carried onto every fallback page too. Without
        # it the site falls back to its default ~12-per-page, so page 2 would
        # re-serve products 13-24 (all already seen) and covering a grown
        # catalogue would cost ~34 requests a run instead of one or two — at
        # 288 runs/day that is the difference this parameter makes. Verified
        # live that the two compose: `?q=1&resultsPerPage=36&page=2|3` on
        # /one-piece returns 36 + 36 + 13 = 85, the full catalogue, no overlap.
        # An exhausted page answers 200 with zero product blocks (verified
        # live: /one-piece pages 4 and 5 past its 3 real pages), which is one
        # way this loop ends. The other is the one that actually bounds the
        # *day*: a page that contributes no id we haven't already seen. An
        # endpoint that started ignoring `page=` and re-served page 1 forever
        # would answer 200-with-blocks every time, so the empty-page check
        # alone would spend the full MAX_PAGES on every one of the ~288 daily
        # runs (~10.9k requests/day against a small shared host — the shape of
        # cadence that got philibert IP-blocked twice). Zero *new* ids means
        # the listing is telling us nothing further, whatever it served.
        for page in range(start_page, MAX_PAGES + 1):
            body = self.get(
                f"{list_url}?q=1&resultsPerPage={self._PAGE_SIZE}&page={page}"
            )
            soup = self.soup(body)
            blocks = soup.select("article.js-product-miniature")
            if not blocks:
                return
            full_names = self._full_names(soup)
            fresh = 0
            for block in blocks:
                product = self._parse_block(block, full_names)
                if product is not None and product.id not in seen_ids:
                    seen_ids.add(product.id)
                    fresh += 1
                    yield product
            if not fresh:
                return
        logger.warning(
            "[%s] %s hit the %d-page cap; results may be truncated",
            self.name, list_url, MAX_PAGES,
        )

    @staticmethod
    def _showing_total(soup) -> int | None:
        showing = soup.select_one("span.showing")
        if not showing:
            return None
        m = SHOWING_RE.search(showing.get_text(strip=True))
        return int(m.group(1)) if m else None

    def _full_names(self, soup) -> dict[str, str]:
        """Map product URL -> full product name, from the page's JSON-LD.

        The IQIT theme truncates ``h2.product-title a`` at ~80-90 characters
        and appends an ellipsis — 34 of the 206 products in the two fixtures,
        7 of which lose their trailing language tag ("Japonais", "Chinois").
        That tag is what :func:`scraper.filters.is_french_product` reads, so
        without this a Japanese import reads as French and reaches the
        French-only curated deal channel (measured: id 232, a JP One Piece
        display, did exactly that). The same response already embeds a
        schema.org ``ItemList`` carrying every untruncated name, so recovering
        them costs no extra request.

        Unlike blazingtail's equivalent these names arrive HTML-escaped
        (``Kami&#039;s Island``), hence the unescape — an escaped entity would
        otherwise reach the Discord card and the price history verbatim.
        """
        names: dict[str, str] = {}
        for script in soup.select('script[type="application/ld+json"]'):
            try:
                data = json.loads(script.string or "")
            except (ValueError, TypeError):
                continue  # unrelated/malformed block — never break the run
            if not isinstance(data, dict) or data.get("@type") != "ItemList":
                continue
            for item in data.get("itemListElement") or []:
                if not isinstance(item, dict):
                    continue
                url, name = item.get("url"), item.get("name")
                if url and name:
                    names[self.absolute(url)] = html.unescape(name).strip()
        if not names:
            logger.warning(
                "[%s] no JSON-LD ItemList found; names may be truncated", self.name
            )
        return names

    def _parse_block(self, block, full_names: dict[str, str] | None = None) -> Product | None:
        product_id = block.get("data-id-product")
        title_tag = block.select_one("h2.product-title a")
        if not product_id or not title_tag:
            return None

        href = title_tag.get("href", "")
        # Prefer the untruncated JSON-LD name; fall back to the (possibly
        # truncated) grid title if the ItemList is missing or omits this one.
        name = (full_names or {}).get(self.absolute(href)) or title_tag.get_text(
            strip=True
        )

        price_tag = block.select_one("span.product-price")
        price = price_tag.get_text(strip=True) if price_tag else None

        date_tag = block.select_one(".badge-warning.mb-3")
        release = date_tag.get_text(strip=True) if date_tag else None

        cat_tag = block.select_one(".product-category-name")
        category = cat_tag.get_text(strip=True) if cat_tag else ""

        # `src` is a lazy-load SVG placeholder — the real image lives in
        # `data-src`. A second `img.product-thumbnail-second` (hover image)
        # exists too; ignore it.
        img_tag = block.select_one("img.product-thumbnail-first")
        image_url = (
            self.absolute(img_tag["data-src"])
            if img_tag and img_tag.get("data-src")
            else None
        )

        availability = self._availability(block, price)

        return Product(
            id=product_id,
            name=name,
            url=self.absolute(href),
            category=category,
            price=price,
            release=release,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _availability(block, price: str | None) -> Availability:
        """Derive availability from the add-to-cart button.

        The `disabled` attribute is the sole orderability signal — never the
        button text alone. Product id 283 is a disabled button that still
        reads "Pré commander" (a withdrawn pre-order, badge "Ce produit n'est
        plus disponible à la vente."); it must map to OUT_OF_STOCK, not
        PREORDER.
        """
        if not price:
            return Availability.COMING_SOON
        btn = block.select_one("div.product-add-cart button")
        if btn is None:
            return Availability.UNKNOWN
        if btn.has_attr("disabled"):
            return Availability.OUT_OF_STOCK
        text = btn.get_text(strip=True)
        if "Pré commander" in text:
            return Availability.PREORDER
        if "Ajouter au panier" in text:
            return Availability.IN_STOCK
        return Availability.UNKNOWN
