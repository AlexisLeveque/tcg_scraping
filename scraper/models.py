"""Core data model shared by every scraper.

A site scraper's only job is to produce :class:`Product` instances. Everything
downstream (filtering, dedup, change detection, notification) operates on these.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum


class Game(str, Enum):
    """Which TCG a product belongs to."""

    POKEMON = "pokemon"
    ONE_PIECE = "one_piece"
    OTHER = "other"


class Availability(str, Enum):
    """Normalised availability state, derived from each site's own wording.

    Ordering (roughly): a product is announced (``COMING_SOON``), then opens for
    pre-order (``PREORDER``), then releases (``IN_STOCK``). Transitions between
    these drive availability events in :mod:`scraper.diff`.
    """

    COMING_SOON = "coming_soon"   # listed, no price/date yet ("Prix Bientôt Disponible")
    PREORDER = "preorder"         # pre-order open (has price/date, not released)
    IN_STOCK = "in_stock"         # available to buy now
    OUT_OF_STOCK = "out_of_stock"
    UNKNOWN = "unknown"


@dataclass
class Product:
    """A single product listing scraped from a site.

    Required: ``id``, ``name``, ``url``. ``id`` must be stable and unique *within
    a site* (used as the dedup key). ``site`` and ``game`` are filled in by the
    runner if the scraper leaves them at their defaults.
    """

    id: str
    name: str
    url: str
    game: Game = Game.OTHER
    category: str = ""
    price: str | None = None          # raw, e.g. "29,90 €"; None means no price yet
    release: str | None = None        # raw release/date text, as shown on the site
    availability: Availability = Availability.UNKNOWN
    image_url: str | None = None
    language: str | None = None       # "fr"/"en"/"jp"; None = infer from the name
    site: str = ""                    # set by the runner
    raw: dict = field(default_factory=dict)  # site-specific extras, free-form

    @property
    def key(self) -> str:
        """Globally unique key across all sites."""
        return f"{self.site}:{self.id}"

    def snapshot(self) -> dict:
        """Minimal persisted view used for change detection across runs."""
        return {
            "name": self.name,
            "price": self.price,
            "availability": self.availability.value,
            "release": self.release,
            "url": self.url,
            "game": self.game.value,
            "category": self.category,
        }
