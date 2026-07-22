"""Keyword targeting and game detection, applied centrally by the runner.

Scrapers can return everything they find; this module decides what's a tracked
product and which game it belongs to, driven entirely by ``config``.
"""

from __future__ import annotations

import re
import unicodedata

from .models import Game, Product

# Tags that mark a listing as *not* French (import versions). These French
# retailers list French products by default and only tag foreign ones, so the
# absence of a tag means French.
# Short codes (EN, VO, JP…) are matched CASE-SENSITIVELY on purpose: their
# lowercase forms are ordinary French words ("en", "vo") that pepper product
# names ("en français", "en stock"), while the real language tags are uppercase.
_LANG_CODE_RE = re.compile(r"\b(EN|VO|ENG|JP|JAP|JPN|CN|CHN)\b")
# Full language words are unambiguous, so match them case-insensitively.
# Covers the feminine/plural forms too ("japonaise(s)"/"anglaise(s)") — the
# trailing "e" of the feminine form breaks the plain \b word boundary after
# the masculine "japonais"/"anglais", so it must be matched explicitly.
_LANG_WORD_RE = re.compile(
    r"\b(english|anglais(?:es?)?|japanese|japonais(?:es?)?"
    r"|chinese|chinois(?:es?)?)\b",
    re.I,
)


def normalize(text: str) -> str:
    """Lowercase + strip accents, so "Pokémon" matches "pokemon"."""
    return (
        unicodedata.normalize("NFD", text)
        .encode("ascii", "ignore")
        .decode("ascii")
        .lower()
    )


def detect_game(text: str, game_keywords: dict[Game, list[str]]) -> Game:
    """Map free text (name + category) to a :class:`Game` via keyword lists."""
    norm = normalize(text)
    for game, keywords in game_keywords.items():
        if any(normalize(kw) in norm for kw in keywords):
            return game
    return Game.OTHER


def is_target(
    product: Product,
    keywords: list[str],
    exclude_keywords: list[str],
) -> bool:
    """True if the product matches a tracked keyword and no excluded one."""
    text = normalize(f"{product.name} {product.category}")
    if any(normalize(kw) in text for kw in exclude_keywords):
        return False
    return any(normalize(kw) in text for kw in keywords)


def is_french(text: str) -> bool:
    """True unless the text explicitly tags a non-French language (EN/JP…).

    Heuristic for French retailers: they list French products untagged and only
    mark import versions, so a product is French unless its name/category says
    otherwise. Used to keep the curated deal channels French-only.
    """
    return _LANG_CODE_RE.search(text) is None and _LANG_WORD_RE.search(text) is None


def is_french_product(product: Product) -> bool:
    """True if the product is French — the check the French-only channels use.

    An explicit ``product.language`` (set by the scraper, or by the runner from
    :attr:`BaseScraper.language_hint`) wins: a whole-catalogue import store like
    Jap'On Demande lists Japanese products *untagged*, so the name-based
    :func:`is_french` heuristic would read every one of them as French. Falls
    back to that heuristic when the language is unknown.
    """
    if product.language is not None:
        return product.language == "fr"
    return is_french(f"{product.name} {product.category}")


def is_card_product(product: Product, card_keywords: list[str]) -> bool:
    """True if the product looks like a sealed card product (display, booster,
    ETB, coffret, deck…) rather than a single, accessory, or other item.

    Deliberately broad: used only to route notifications between Discord
    channels (card products split by game; non-card products to the "other"
    channel), so a false positive merely lands an item in a game channel.
    """
    text = normalize(f"{product.name} {product.category}")
    return any(normalize(kw) in text for kw in card_keywords)
