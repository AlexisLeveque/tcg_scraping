"""Displayz (Pokémon boutique, PrestaShop) scraper.

Every category is fully server-rendered and honours ``?resultsPerPage=300``,
so each category is scraped with a single request (~30 products total).

Availability combines two independent signals on the listing card:
- the *current* product **name** carrying a "préco" tag (accent-insensitive;
  the URL slug is historical and must NOT be used for this check — PrestaShop
  never rewrites a slug once a product graduates out of pre-order), and
- the presence/absence of ``div.ce-product-badge-out`` ("Rupture de stock").

See ``specs/displayz.md`` for the full field mapping and the worked examples
this scraper's tests are drawn from.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Game, Product
from scraper.registry import register

# The shop stamps its own brand into some product names ("Mystery box 2026
# Displayz"). It has to go before the name reaches the core engine: "displayz"
# *contains* "display", so scraper.deal_alert types any such product as a
# sealed display and scraper.deals hands it the 36-booster display default —
# turning a 29,90 € mystery box into a curated deal alert at "0,83 €/booster 🔥".
_BRAND_RE = re.compile(r"\bdisplayz\b", re.I)


def _strip_accents(text: str) -> str:
    return "".join(
        c for c in unicodedata.normalize("NFD", text) if unicodedata.category(c) != "Mn"
    )


def _clean_name(name: str) -> str:
    """Drop the shop's brand token and collapse the whitespace it leaves."""
    return re.sub(r"\s{2,}", " ", _BRAND_RE.sub("", name)).strip()


@register
class Displayz(BaseScraper):
    name = "displayz"
    base_url = "https://displayz.com"
    game_hint = Game.POKEMON

    # (url, category label).
    #
    # The label is not decorative — the core engine appends it to the name for
    # both the keyword gate (filters.is_target) and language detection
    # (filters.is_french_product), so it must carry the **game** and, for
    # imports, the **language**: the Japanese displays are named by set code
    # only ("Display Japonais sv8a Terastal Fest ex"), with no "Pokémon"
    # anywhere, so a label without it drops all 6 at the gate.
    #
    # It must carry **nothing else**. scraper.deal_alert types a product from
    # name + category, so a product-type word in the label ("display",
    # "presentoir", "etb", "dresseur", "upc", "ultra premium") types *every*
    # product in that listing as that type — including the ones that aren't.
    # Hence bare "Pokémon" for the display category rather than the more
    # descriptive "Display Pokémon": the product names already say what they
    # are, and the mystery box cross-listed there is not a display.
    #
    # The site has a 4th category, `10-protections`, deliberately left out: it
    # is pure accessories (sleeves, toploaders, plexi cases) rather than sealed
    # card product, so scraping it would spend a request per run on items this
    # project never alerts on.
    _listings = [
        ("https://displayz.com/6-display-pok%C3%A9mon?resultsPerPage=300", "Pokémon"),
        ("https://displayz.com/12-coffret-pok%C3%A9mon?resultsPerPage=300", "Pokémon"),
        ("https://displayz.com/13-international?resultsPerPage=300", "Pokémon Japonais"),
    ]

    def fetch(self) -> Iterable[Product]:
        for url, category in self._listings:
            yield from self._scrape_listing(url, category)

    def _scrape_listing(self, url: str, category: str) -> Iterable[Product]:
        """Fetch one category and yield a Product per listing card.

        ``resultsPerPage=300`` returns the whole category in a single request —
        the largest is currently 13 products, so there is ~20x headroom and no
        pagination is needed. (The runner de-duplicates by ``id`` across the
        whole run, so overlapping listings are handled there, not here.)
        """
        soup = self.soup(self.get(url))
        for block in soup.select("article.elementor-section-wrap[data-id-product]"):
            product = self._parse_block(block, category)
            if product is not None:
                yield product

    def _parse_block(self, block, category: str) -> Product | None:
        pid = block.get("data-id-product")
        name_tag = block.select_one("h3.ce-product-name a")
        if not pid or not name_tag:
            return None

        name = _clean_name(name_tag.get_text(strip=True))
        if not name:
            return None
        href = name_tag.get("href", "")

        price = None
        price_div = block.select_one("div.ce-product-price")
        if price_div:
            for span in price_div.find_all("span", recursive=False):
                if "screen-reader-text" not in (span.get("class") or []):
                    price = span.get_text(strip=True)
                    break

        img = block.select_one(".ce-product-image img")
        image_url = img.get("src") if img and img.get("src") else None

        # Live préco signal: the CURRENT name, never the (historical) URL slug.
        # "preco" alone covers "précommande" too — it is a prefix of it.
        is_preco = "preco" in _strip_accents(name.lower())
        is_out = block.select_one(".ce-product-badge-out") is not None
        if is_preco:
            availability = Availability.COMING_SOON if is_out else Availability.PREORDER
        else:
            availability = Availability.OUT_OF_STOCK if is_out else Availability.IN_STOCK

        return Product(
            id=pid,
            name=name,
            url=self.absolute(href),
            price=price,
            release=None,
            availability=availability,
            image_url=image_url,
            category=category,
        )
