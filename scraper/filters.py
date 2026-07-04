"""Keyword targeting and game detection, applied centrally by the runner.

Scrapers can return everything they find; this module decides what's a tracked
product and which game it belongs to, driven entirely by ``config``.
"""

from __future__ import annotations

import unicodedata

from .models import Game, Product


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


def is_card_product(product: Product, card_keywords: list[str]) -> bool:
    """True if the product looks like a sealed card product (display, booster,
    ETB, coffret, deck…) rather than a single, accessory, or other item.

    Deliberately broad: used only to route notifications between Discord
    channels (card products split by game; non-card products to the "other"
    channel), so a false positive merely lands an item in a game channel.
    """
    text = normalize(f"{product.name} {product.category}")
    return any(normalize(kw) in text for kw in card_keywords)
