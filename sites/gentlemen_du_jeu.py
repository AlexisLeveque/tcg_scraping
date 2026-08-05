"""Gentlemen du Jeu (PrestaShop) scraper.

Two hardcoded category listings — Pokémon and One Piece — each fetched with
``?resultsPerPage=100``, the largest size the theme's own selector offers, so
in practice a category (28 and 14 products on 2026-08-05) still comes back in
a single response.

The original recon used ``?resultsPerPage=99999`` — at the time the theme's
own "Tout voir" link, and a guarantee that pagination could never be needed.
That stopped working: the site moved behind **Cloudflare** (it was
Hostinger's ``hcdn`` alone before), whose managed WAF reads the oversized
value as a malformed query parameter and answers a 403 "Sorry, you have been
blocked" interstitial *at the edge* — the request never reaches the origin
(no ``x-hcdn-request-id`` on the response). It is the value alone that
trips it, not the client: on 2026-08-05 the bare URL returned 200 to
``requests``, ``curl`` and ``curl_cffi`` alike, while every one of them got
the same 5519-byte 403 on ``99999``. The scraper had been failing every run
since at least 2026-08-03.

Since ``100`` is a real page size rather than "everything", pagination is now
followed via the theme's ``rel="next"`` link. Today that link is absent on
both categories, so this still costs one request each; it only grows if a
category ever passes 100 products, which is exactly the case that would
otherwise be silently truncated.

Availability is the interesting part of this site: PrestaShop exposes a
single badge (``div.product-availability-gdj > span``) whose *class* — not
just its wording — decides whether an announced pre-order is actually
orderable. ``product-unavailable-allow-oosp`` ("allow order out of stock")
means the pre-order is open now (PREORDER); plain ``product-unavailable``
means it isn't orderable yet, which this theme renders identically to a
genuinely sold-out product (OUT_OF_STOCK). See ``specs/gentlemen_du_jeu.md``
for the full evidence table.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

_LISTINGS = [
    ("https://lesgentlemendujeu.com/31-pokemon", "Pokémon"),
    ("https://lesgentlemendujeu.com/147-one-piece", "One Piece"),
]

# The largest option the theme's own "produits par page" selector offers (it
# lists 12/24/36/100). Anything beyond it is rejected by Cloudflare — see the
# module docstring.
_RESULTS_PER_PAGE = 100

# A category is 28 products today against a page size of 100, so the next link
# is never present and this cap is never approached. It is a last-resort bound
# on a pagination loop (a clamping or malformed next link), which at 288 runs a
# day is worth capping even though the three stop conditions in `fetch` should
# all have fired first.
_MAX_PAGES = 10


@register
class GentlemenDuJeu(BaseScraper):
    name = "gentlemen_du_jeu"
    base_url = "https://lesgentlemendujeu.com"

    # Added 2026-07-28, when the site sat behind Hostinger's `hcdn` alone and
    # that CDN fingerprinted the TLS handshake: the same URL, same IP, seconds
    # apart, answered 403 to `requests` (every header set and User-Agent was
    # tried) and 200 to curl and to Chromium.
    #
    # Since the move behind Cloudflare that block is gone — on 2026-08-05 plain
    # `requests` fetched the category fine — so this is no longer load-bearing.
    # Kept anyway, deliberately: it costs nothing, and Cloudflare's bot
    # management is far more likely to start flagging a bare urllib3 handshake
    # than a real browser's. Removing it would be a silent bet against that.
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        for list_url, category in _LISTINGS:
            seen: set[str] = set()
            for page in range(1, _MAX_PAGES + 1):
                soup = self.soup(self.get(self._page_url(list_url, page)))
                blocks = soup.select("article.product-miniature")
                fresh = 0
                for block in blocks:
                    product = self._parse_block(block, category)
                    if product is None or product.id in seen:
                        continue
                    seen.add(product.id)
                    fresh += 1
                    yield product
                # Three independent stop conditions, because the cost of a
                # runaway here is paid 288×/day against a Cloudflare-fronted
                # host that has already 403'd us once:
                #   - no next link (the normal end; verified below),
                #   - an empty page (an out-of-range `?page=N` answers 200 with
                #     zero products and no pagination at all — measured),
                #   - a page that contributed nothing new, which is the guard
                #     against a theme that clamps an out-of-range page back to
                #     the last one and would otherwise loop to _MAX_PAGES.
                if not blocks or not fresh or not self._next_link(soup):
                    break
            else:
                # Only reachable if _MAX_PAGES pages each had a next link — i.e.
                # a category above ~1000 products or a pagination loop. Silence
                # would hide it behind a merely inflated "fetched" count.
                logger.warning(
                    "%s: hit the %d-page cap on %s — listing may be truncated",
                    self.name,
                    _MAX_PAGES,
                    list_url,
                )

    @staticmethod
    def _next_link(soup):
        """The anchor to the next page, or ``None`` on the last page.

        Verified against live markup on 2026-08-05 (see
        ``fixtures/gentlemen_du_jeu_pagination.html``): while a further page
        exists the theme renders ``<a class="next js-search-link" rel="next"
        id="infinity-url-next">``, and on the last page it omits that anchor
        entirely rather than disabling it.

        ``rel`` is a space-separated, multi-valued attribute, hence ``~=``
        rather than ``=``. ``:not(.disabled)`` is belt-and-braces: this theme
        puts ``disabled`` on the *current page number*, never on the next
        anchor, but other PrestaShop themes do disable it in place, and
        excluding it cannot cost us a real next link.
        """
        return soup.select_one(
            "nav.pagination a[rel~=next]:not(.disabled), "
            "nav.pagination a.next:not(.disabled)"
        )

    @staticmethod
    def _page_url(list_url: str, page: int) -> str:
        """URL for one page of a category, always carrying the page size.

        PrestaShop keeps ``resultsPerPage`` as a *session-scoped* preference
        and the theme's own next link omits it, so it is re-sent on every
        page rather than relying on a carried-over preference.
        """
        url = f"{list_url}?resultsPerPage={_RESULTS_PER_PAGE}"
        return url if page == 1 else f"{url}&page={page}"

    def _parse_block(self, block, category: str) -> Product | None:
        pid = block.get("data-id-product")
        title_tag = block.select_one("h2.product-title a")
        if not pid or not title_tag:
            return None
        href = title_tag.get("href", "")
        name = title_tag.get_text(strip=True)

        price_span = block.select_one("span.product-price")
        price = price_span.get_text(strip=True) if price_span else None

        badge = block.select_one(".product-availability-gdj span")
        badge_text = badge.get_text(strip=True) if badge else None
        badge_classes = badge.get("class", []) if badge else []

        availability = self._availability(price, badge_text, badge_classes)
        # The store prefixes many blurbs with "Précommande : <ship date>" — even
        # for in-stock and sold-out items — so only trust that line as a release
        # date when the product is actually an open pre-order. Otherwise release
        # would show a bogus "Sortie" date on products already available or gone.
        release = (
            self._extract_release(block)
            if availability == Availability.PREORDER
            else None
        )

        img_tag = block.select_one("img.product-thumbnail-first")
        image_url = (
            self.absolute(img_tag["data-src"])
            if img_tag and img_tag.get("data-src")
            else None
        )

        return Product(
            id=pid,
            name=name,
            url=self.absolute(href),
            category=category,
            price=price,
            release=release,
            availability=availability,
            image_url=image_url,
        )

    @staticmethod
    def _extract_release(block) -> str | None:
        """Pull the ship/pickup date out of an open pre-order's blurb.

        Called only for open pre-orders (see ``_parse_block``): the store
        prefixes many blurbs with ``"Précommande : <date>"`` regardless of
        stock state, so the caller gates on availability rather than trusting
        this line to mean "pre-order". Returns ``None`` if no such line is found.
        """
        desc = block.select_one(".product-description-short")
        if not desc:
            return None
        # The source HTML uses \r\n line endings inside a single text node;
        # strip=True only trims the ends of the whole string, so strip each
        # line individually to drop stray trailing \r characters.
        lines = [
            line.strip() for line in desc.get_text("\n", strip=True).split("\n")
        ]
        for i, line in enumerate(lines):
            if line.startswith("Précommande") and i + 1 < len(lines):
                return lines[i + 1]
        return None

    @staticmethod
    def _availability(
        price: str | None, badge_text: str | None, badge_classes: list[str]
    ) -> Availability:
        """Derive availability from the price and the badge text/class combo.

        Mapping (per site spec):

        - No price at all → ``COMING_SOON`` (defensive fallback; not observed
          live, every current listing has a price).
        - Badge "Précommande" + class ``product-unavailable-allow-oosp``
          → ``PREORDER`` (backorders enabled — actually orderable now).
        - Badge "Précommande" without ``-allow-oosp``, or badge "Rupture de
          stock" → ``OUT_OF_STOCK`` (not orderable; the theme collapses
          "announced, not yet orderable" and "genuinely sold out" into the
          same wording/class shape).
        - "Derniers articles en stock" badge, or no badge at all, with a
          price → ``IN_STOCK``.
        """
        if not price:
            return Availability.COMING_SOON
        if badge_text and "précommande" in badge_text.lower():
            if "product-unavailable-allow-oosp" in badge_classes:
                return Availability.PREORDER
            return Availability.OUT_OF_STOCK
        if badge_text and "rupture" in badge_text.lower():
            return Availability.OUT_OF_STOCK
        return Availability.IN_STOCK
