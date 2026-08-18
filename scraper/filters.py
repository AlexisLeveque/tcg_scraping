"""Keyword targeting and game detection, applied centrally by the runner.

Scrapers can return everything they find; this module decides what's a tracked
product and which game it belongs to, driven entirely by ``config``.
"""

from __future__ import annotations

import re
import unicodedata
from functools import lru_cache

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


@lru_cache(maxsize=None)
def _exclusion_pattern(keyword: str) -> re.Pattern[str]:
    """Compile an exclusion keyword into a word-boundary matcher.

    Anchors the match at a word boundary (leading ``\\b``) so a short keyword
    can't fire from inside a longer, unrelated word, while leaving the trailing
    side open so plurals and suffixes still match ("event" -> "events",
    "tournoi" -> "tournois"). Same construction — and same reasoning — as
    :func:`scraper.deals._keyword_pattern`.

    A plain substring test made ``EXCLUDE_KEYWORDS = ["event", ...]`` reject
    every product whose accent-stripped text contains "event" *anywhere*, and
    French puts it inside two words this project cares about a great deal:
    "pr(event)e" and "r(event)e". A shop that titles its pre-sales "… -
    PRÉVENTE" (ironshop.fr does) therefore had exactly its pre-orders dropped
    — silently, since an untracked product leaves no trace anywhere.

    Only the *exclusion* side is anchored. The inclusion keywords are matched
    as before: they are long, unambiguous game names ("one piece", "pokemon"),
    and a false negative there costs a missed alert.
    """
    tokens = normalize(keyword).split()
    return re.compile(r"\b" + r"\W+".join(re.escape(t) for t in tokens))


def is_target(
    product: Product,
    keywords: list[str],
    exclude_keywords: list[str],
) -> bool:
    """True if the product matches a tracked keyword and no excluded one."""
    text = normalize(f"{product.name} {product.category}")
    if any(_exclusion_pattern(kw).search(text) for kw in exclude_keywords):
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
