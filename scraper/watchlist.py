"""By-name watchlist: specific one-off items the owner wants to hunt for.

Additive to :mod:`scraper.deal_alert` (the type-based curated shortlist —
display / etb / upc / …). Where deal_alert matches product *types*, this matches
a plain **keyword** the owner drops into ``watchlist.json``, so adding a new item
to watch is a one-line edit rather than a code change. A match is routed into the
same per-game deal channels, in addition to the deal_alert rules.

Each rule (one JSON object per line in ``watchlist.json``) is:
  * ``keyword`` — required substring, matched accent-insensitively against the
    product name + category (see :func:`scraper.filters.normalize`);
  * ``game`` — optional ``"pokemon"`` / ``"one_piece"``; when set, only that game
    matches (and it routes to that game's channel). Absent/``null`` = any game;
  * ``max_price`` — optional ceiling; a match must be strictly below it. Absent/
    ``null`` = alert at any price;
  * ``language`` — optional ``"fr"`` to keep it French-only (like the deal
    channels); absent/``null`` = any language, so US/JP imports qualify.

A product qualifies for the channel when a rule's keyword (and optional game)
matches, the product is **orderable** (preorder / in stock), it satisfies the
rule's language filter, and its price is under the rule's cap. Prices are compared
**1:1 across EUR, CHF and USD** (no FX), like the rest of the code — so a cap set
for a US store is a dollar figure in practice, before shipping and duty.
Everything here is
pure and offline-testable: rules are passed in, mirroring
:func:`scraper.deal_alert.is_deal_alert`.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass
from pathlib import Path

from .deals import parse_price
from .filters import is_french_product, normalize
from .models import Availability, Game, Product

logger = logging.getLogger(__name__)

# Availability states that mean "you can order it now" (preorder or in stock).
_ORDERABLE = frozenset({Availability.PREORDER, Availability.IN_STOCK})

# JSON game strings → Game. Kept explicit (not Game(value)) so a rule reads
# "one_piece", not the enum's raw value, and an unknown string is skipped.
_GAMES: dict[str, Game] = {"pokemon": Game.POKEMON, "one_piece": Game.ONE_PIECE}


@dataclass(frozen=True)
class WatchRule:
    keyword: str
    game: Game | None = None          # None = any game
    max_price: float | None = None    # None = any price
    language: str | None = None       # "fr" = French-only; None = any language


def load_watchlist(path: str | Path) -> list[WatchRule]:
    """Parse ``watchlist.json`` into :class:`WatchRule`s.

    Robust by design: a missing file, malformed JSON, or a bad row is logged and
    skipped — never raised — so a typo in the data file can't turn a run (or CI)
    red. A rule needs at least a non-empty ``keyword``; other fields are optional.
    """
    path = Path(path)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        logger.info("No watchlist file at %s — watchlist empty.", path)
        return []
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("Could not read watchlist %s: %s — watchlist empty.", path, exc)
        return []

    if not isinstance(raw, list):
        logger.warning("Watchlist %s is not a JSON array — watchlist empty.", path)
        return []

    rules: list[WatchRule] = []
    for i, row in enumerate(raw):
        if not isinstance(row, dict):
            logger.warning("Watchlist row %d is not an object — skipped: %r", i, row)
            continue
        keyword = row.get("keyword")
        if not isinstance(keyword, str) or not keyword.strip():
            logger.warning("Watchlist row %d has no keyword — skipped: %r", i, row)
            continue

        game_str = row.get("game")
        game = None
        if game_str is not None:
            # Guard isinstance before dict.get: a non-string (or unhashable list/
            # dict) game would otherwise raise TypeError and defeat this loader's
            # "never raises" contract — and it runs at import, so it'd crash the app.
            game = _GAMES.get(game_str) if isinstance(game_str, str) else None
            if game is None:
                logger.warning(
                    "Watchlist row %d has unknown game %r — matching any game.", i, game_str
                )

        max_price = row.get("max_price")
        try:
            max_price = float(max_price) if max_price is not None else None
        except (TypeError, ValueError):
            logger.warning(
                "Watchlist row %d has bad max_price %r — treating as no cap.", i, max_price
            )
            max_price = None

        language = row.get("language")
        if language is not None and not isinstance(language, str):
            language = None

        rules.append(
            WatchRule(
                keyword=keyword.strip(),
                game=game,
                max_price=max_price,
                language=language,
            )
        )
    return rules


def _to_row(rule: WatchRule) -> dict:
    """A :class:`WatchRule` as the JSON object shape ``load_watchlist`` reads."""
    return {
        "keyword": rule.keyword,
        "game": rule.game.value if rule.game else None,
        "max_price": rule.max_price,
        "language": rule.language,
    }


def save_watchlist(path: str | Path, rules: list[WatchRule]) -> bool:
    """Write ``rules`` to ``path`` as a JSON array, atomically.

    Used by the Discord control channel (:mod:`scraper.control`) to persist a
    keyword the owner typed. Best-effort like the loader: a write failure is
    logged and reported as ``False`` rather than raised, so it can't break a run.
    Written via a temp file + ``os.replace`` so a crash mid-write can never leave
    a truncated watchlist behind — the loader would silently drop every rule.
    """
    path = Path(path)
    tmp = path.with_name(path.name + ".tmp")  # same dir -> os.replace is atomic
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump([_to_row(r) for r in rules], f, indent=2, ensure_ascii=False)
            f.write("\n")
        os.replace(tmp, path)
        return True
    except OSError as exc:
        logger.warning("Could not write watchlist %s: %s", path, exc)
        return False


def matched_watchlist(product: Product, rules: list[WatchRule]) -> WatchRule | None:
    """First rule whose keyword matches the product, honoring an optional game.

    Keyword + game only (ignores price, language and availability): this is the
    *tracking* gate used by the runner, so a watched item is kept — and gains
    price/availability history — from its first sighting, even if it isn't
    orderable or within budget yet.
    """
    text = normalize(f"{product.name} {product.category}")
    for r in rules:
        if r.game is not None and product.game is not r.game:
            continue
        if normalize(r.keyword) in text:
            return r
    return None


def is_watch_match(product: Product, rules: list[WatchRule]) -> bool:
    """True if the product should be routed to its game's deal channel.

    The *routing* gate: a keyword/game match that is also orderable, satisfies the
    rule's language filter, and is under the rule's price cap.
    """
    r = matched_watchlist(product, rules)
    if r is None or product.availability not in _ORDERABLE:
        return False
    if r.language == "fr" and not is_french_product(product):
        return False
    if r.max_price is not None:
        # Currency is ignored — the cap is compared against the bare amount, so
        # EUR/CHF/USD are judged 1:1. Fine for EUR/CHF (near parity, same
        # market), rougher for USD: a `max 65` rule matches a $64.99 US import
        # whose landed cost is higher once shipping and duty are added. Set the
        # cap with that in mind rather than expecting an FX conversion here.
        parsed = parse_price(product.price)
        return parsed is not None and parsed[0] < r.max_price
    return True
