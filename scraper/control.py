"""Parse the keyword commands the owner types into the Discord status channel.

The workflow this serves: the status channel holds exactly **two** permanent
messages (site status, then the tracked-keyword list). To watch a new item you
just type it into the channel; the next run reads it, adds it to the watchlist
right above, and deletes what you typed — so the channel always settles back to
those two messages.

Syntax is deliberately forgiving, because the common case is typing a product
name on a phone::

    dracaufeu ex                          # watch it, any price, any game
    -dracaufeu ex                         # stop watching it
    coffret dresseur d'elite, max 65      # only alert under 65
    illustration box, one piece, fr       # scope to a game / French-only
    display terastal, max 210, pokemon, fr

The keyword comes first; anything after a comma is an option, in any order:

* ``max 65`` / ``<65`` / ``65 €`` — a price ceiling (strict ``<``, EUR/CHF 1:1);
* ``pokemon`` / ``one piece`` (``op``) — scope to one game, and route to that
  game's deal channel;
* ``fr`` — French-only, like the type-based rules; omit to include imports.

An unrecognised option is an **error**, not a silently-dropped token: the run
reacts ❌ and leaves the message in place, so a typo is visible instead of
vanishing into a watchlist that doesn't do what you meant.

Everything here is pure string handling — no I/O, no Discord — so it is fully
testable offline.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass

from .filters import normalize
from .models import Game
from .watchlist import WatchRule

logger = logging.getLogger(__name__)

# Option spellings -> Game. Normalised (lowercase, accent-stripped) before lookup.
_GAME_WORDS: dict[str, Game] = {
    "pokemon": Game.POKEMON,
    "pkmn": Game.POKEMON,
    "pk": Game.POKEMON,
    "one piece": Game.ONE_PIECE,
    "one-piece": Game.ONE_PIECE,
    "onepiece": Game.ONE_PIECE,
    "op": Game.ONE_PIECE,
}

_FRENCH_WORDS = {"fr", "vf", "francais", "french"}

# "max 65", "max65", "< 65", "65 €", "65eur", "65.50" -> 65.0 / 65.5
# Decimals use a POINT, not a comma: the comma is the option separator, so
# "max 65,50" would arrive here as two separate options (see `claim` below).
_PRICE_RE = re.compile(
    r"^(?:max\s*|<\s*|<=\s*)?(\d+(?:\.\d+)?)\s*(?:€|eur|euros?|chf|frs?)?$"
)

# Prefixes that mean "remove this keyword" rather than "add it".
_REMOVE_PREFIXES = ("-", "−", "–", "—", "!")


@dataclass(frozen=True)
class Command:
    """One parsed instruction from a channel message."""

    action: str                  # "add" | "remove"
    rule: WatchRule


class CommandError(ValueError):
    """Raised for a message that doesn't parse into a usable command."""


def parse_command(text: str) -> Command:
    """Parse one message body into a :class:`Command`.

    Raises :class:`CommandError` with a human-readable French reason when the
    message can't be understood — the caller surfaces that as a ❌ reaction.
    """
    text = (text or "").strip()
    if not text:
        raise CommandError("message vide")

    action = "add"
    for prefix in _REMOVE_PREFIXES:
        if text.startswith(prefix):
            action = "remove"
            text = text[len(prefix):].strip()
            break

    parts = [p.strip() for p in text.split(",")]
    keyword = parts[0]
    if not keyword:
        raise CommandError("aucun mot-clé avant la virgule")
    # Guard against a stray one-character message ("?", ".") becoming a rule that
    # matches essentially every product and floods the deal channels.
    if len(keyword) < 2:
        raise CommandError(f"mot-clé trop court : {keyword!r} (2 caractères minimum)")

    game: Game | None = None
    max_price: float | None = None
    language: str | None = None

    seen: set[str] = set()

    def claim(kind: str) -> None:
        """Reject a repeated option instead of letting the last one win.

        This is what catches the decimal-comma trap: the comma is the option
        separator, so "max 65,50" arrives as the two options "max 65" and "50",
        both of which look like valid prices. Silently keeping the second would
        set a 50 € cap when 65,50 was meant — so we error and let the owner
        retype it as "max 65.50".
        """
        if kind in seen:
            raise CommandError(
                f"option « {kind} » indiquée deux fois — pour les centimes, "
                "utilisez un point : « max 65.50 »"
            )
        seen.add(kind)

    for opt in parts[1:]:
        if not opt:
            continue  # tolerate a trailing comma
        norm = normalize(opt)
        if norm in _GAME_WORDS:
            claim("jeu")
            game = _GAME_WORDS[norm]
            continue
        if norm in _FRENCH_WORDS:
            claim("langue")
            language = "fr"
            continue
        price = _PRICE_RE.match(norm)
        if price:
            claim("prix")
            max_price = float(price.group(1))
            continue
        raise CommandError(
            f"option incomprise : {opt!r} "
            "(attendu : « max 65 », « pokemon », « one piece » ou « fr »)"
        )

    return Command(
        action=action,
        rule=WatchRule(
            keyword=keyword, game=game, max_price=max_price, language=language
        ),
    )


def apply_command(rules: list[WatchRule], command: Command) -> list[WatchRule]:
    """Return ``rules`` with ``command`` applied — never mutates the input.

    Adding a keyword that's already watched **replaces** the existing rule, so
    re-typing an item with a new price cap updates it instead of stacking a
    second rule the first one would always shadow. Matching is on the normalised
    keyword, so "Dracaufeu EX" and "dracaufeu ex" are the same watch.
    """
    target = normalize(command.rule.keyword)
    kept = [r for r in rules if normalize(r.keyword) != target]
    if command.action == "remove":
        if len(kept) == len(rules):
            raise CommandError(f"« {command.rule.keyword} » n'est pas dans la liste")
        return kept
    return kept + [command.rule]
