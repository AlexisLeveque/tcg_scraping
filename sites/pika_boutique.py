"""Pika-boutique scraper — server-rendered HTML of the Next.js storefront.

The shop left its old e-commerce platform for a custom Next.js app on Vercel (no product feed,
no usable JSON API), so the two sealed-product listings are read as HTML:
``/coffrets`` (displays, ETB, coffrets, tins — every game) and ``/boosters``.
Each lists its whole category on one page, so a run costs exactly 2 requests.
Singles/graded cards live only in other sections and never appear here.
See specs/pika_boutique.md.

Selectors are structural only (``article``, ``/produit/`` links, ``/tcg/`` logo,
``button``): the class names are Tailwind and change with every deploy.

**``category`` is load-bearing.** Titles are often bare set codes (``BOOSTER
EV06.5``), so the game word read from the ``/tcg/`` logo goes into ``category``
for the core filter. Yu-Gi-Oh! and Riftbound items are yielded with their own
game word (never Pokémon); the core drops them.

**Ids are prefixed ``v2-``**: the old store used numeric ids that live
on in ``history.db``; reusing the namespace would merge unrelated products.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from bs4 import Tag

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

LISTINGS = ("/coffrets", "/boosters")

COUNT_RE = re.compile(r"(\d+)\s+produits?", re.I)
PRICE_RE = re.compile(r"\d[\d\s.]*,\d{2}\s*€")


def _norm(price: str) -> str:
    return re.sub(r"\s+", " ", price).strip()


def _amount(price: str) -> float:
    """``"1 234,50 €"`` -> 1234.5."""
    return float(re.sub(r"[^\d,]", "", price).replace(",", "."))

# Logo alt text -> game word carried in ``category``.
GAMES = {"League of Legends": "Riftbound"}

# span[title] badge on the image -> Product.language.
LANGUAGES = {
    "Version japonaise": "jp",
    "Version française": "fr",
    "Version coréenne": "kr",
}


@register
class PikaBoutique(BaseScraper):
    name = "pika_boutique"
    base_url = "https://pika-boutique.fr"
    # Plain requests with the default headers get 200 (Vercel, no challenge):
    # no impersonate and no throttle group apply any more.

    def fetch(self) -> Iterable[Product]:
        """Fetch the two listings and yield one Product per ``article`` card.

        A page that yields no card at all (block page, changed markup) raises,
        so it reads as a failing site rather than an empty shop. Fewer cards
        than the "N produits" header only warns: the shop may have started to
        cap or lazy-load the page.
        """
        seen: set[str] = set()
        for path in LISTINGS:
            soup = self.soup(self.get(self.absolute(path)))
            h1 = soup.find("h1")
            counter = h1.find_next("p") if h1 else None
            m = COUNT_RE.search(counter.get_text()) if counter else None
            announced = int(m.group(1)) if m else None
            cards = no_game = 0
            for article in soup.select("article"):
                product = self._parse_block(article)
                if product is None:
                    continue
                cards += 1
                if product.category is None:
                    no_game += 1
                if product.id in seen:
                    continue
                seen.add(product.id)
                yield product
            if not cards:
                if announced == 0:
                    # The shop really has emptied this category: not a failure,
                    # and it must not throw away the other listing's products.
                    continue
                raise RuntimeError(f"[{self.name}] no product card on {path}")
            if no_game == cards:
                # Titles are often bare set codes: without the /tcg/ logo the
                # core filter would silently drop the whole listing.
                raise RuntimeError(
                    f"[{self.name}] no /tcg/ game logo on any card of {path}; "
                    "the markup probably changed"
                )
            if no_game:
                logger.warning(
                    "[%s] %d card(s) on %s have no /tcg/ game logo; they may go untracked",
                    self.name, no_game, path,
                )
            if announced is not None and cards < announced:
                logger.warning(
                    "[%s] %s shows %s produits but %d cards parsed; "
                    "listing may be capped",
                    self.name, path, announced, cards,
                )

    def _parse_block(self, article: Tag) -> Product | None:
        """Parse one ``article`` card; None when no stable id can be derived."""
        link = article.select_one('a[href^="/produit/"]')
        if link is None:
            return None
        href = link["href"]
        slug = href.split("?")[0].rstrip("/").rsplit("/", 1)[-1]
        if not slug:
            return None

        name = (link.get("aria-label") or "").strip()
        if not name:
            title_link = article.select_one('a[href^="/produit/"]:not([aria-label])')
            name = title_link.get_text(strip=True) if title_link else ""
        if not name:
            return None

        price = None
        for p in article.select("p"):
            # First amount only: a promo card may hold the struck-through price
            # in the same <p> ("29,90 €34,90 €").
            found = PRICE_RE.search(p.get_text(" ", strip=True).replace("\xa0", " "))
            if found:
                price = _norm(found.group(0))
                break
        variant = self._cheapest_orderable_variant(article)
        if variant is not None:
            price = variant

        img = link.select_one("img")
        image_url = self.absolute(img["src"]) if img and img.get("src") else None

        logo = article.select_one('img[src^="/tcg/"]')
        alt = (logo.get("alt") or "").strip() if logo else ""
        category = GAMES.get(alt, alt) or None

        badge = link.select_one("span[title]")
        language = LANGUAGES.get(badge["title"]) if badge else None

        return Product(
            id=f"v2-{slug}",
            name=name,
            url=self.absolute(href),
            price=price,
            availability=self._availability(article, link),
            image_url=image_url,
            category=category,
            language=language,
        )

    @staticmethod
    def _variant_chips(article: Tag) -> list[Tag]:
        """Variant selector buttons ("x1 · 12,90 €"): the ones without an aria-label."""
        return [b for b in article.select("button") if not b.has_attr("aria-label")]

    def _cheapest_orderable_variant(self, article: Tag) -> str | None:
        """Cheapest enabled variant's price, if the card has variant chips.

        The card's own price is its default variant's; a sold-out default with
        a cheaper orderable sibling must not hide the sibling (same reason as
        ``shopify.cheapest_orderable_price``).
        """
        amounts = []
        for chip in self._variant_chips(article):
            if chip.has_attr("disabled"):
                continue
            found = PRICE_RE.search(chip.get_text(" ", strip=True).replace("\xa0", " "))
            if found:
                amounts.append(_norm(found.group(0)))
        return min(amounts, key=_amount) if amounts else None

    def _availability(self, article: Tag, link: Tag) -> Availability:
        """Map the card's cart button (+ variants, stock line, badge) to Availability.

        The cart button is the one ``button[aria-label]`` ("Ajouter au panier :
        X", "Précommander : X", "X épuisé"); variant chips have no aria-label,
        so the cart button is never picked by position.

        - enabled ``Précommander``      -> PREORDER (orderable now)
        - enabled ``Ajouter au panier`` -> IN_STOCK
        - any enabled variant chip      -> IN_STOCK (a restocked variant of a
          sold-out card is orderable)
        - an enabled button with another label: OUT_OF_STOCK if the card's
          stock line reads "Épuisé", else IN_STOCK with a warning
        - otherwise (disabled / none): ``Pré-commande`` badge -> COMING_SOON
          (announced, not orderable; never observed live), else OUT_OF_STOCK.
        Sold-out products stay listed, so absence is not a signal.
        """
        button = article.select_one("button[aria-label]")
        label = (button.get("aria-label") or "").strip().lower() if button else ""
        enabled = button is not None and not button.has_attr("disabled")
        if enabled and label.startswith("précommander"):
            return Availability.PREORDER
        if enabled and label.startswith("ajouter au panier"):
            return Availability.IN_STOCK
        if any(not c.has_attr("disabled") for c in self._variant_chips(article)):
            return Availability.IN_STOCK
        if enabled:
            if any(p.get_text(strip=True) == "Épuisé" for p in article.select("p")):
                return Availability.OUT_OF_STOCK
            logger.warning("[%s] unknown cart button %r; read as in stock", self.name, label)
            return Availability.IN_STOCK
        if "Pré-commande" in link.get_text(" ", strip=True):
            return Availability.COMING_SOON
        return Availability.OUT_OF_STOCK
