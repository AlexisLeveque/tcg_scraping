"""Parsing the keyword commands typed into the Discord status channel."""

from __future__ import annotations

import pytest

from scraper.control import CommandError, apply_command, parse_command
from scraper.models import Game
from scraper.watchlist import WatchRule


def test_bare_keyword_is_an_unconstrained_add():
    """The common case: type a product name, get a watch on it at any price."""
    cmd = parse_command("dracaufeu ex")
    assert cmd.action == "add"
    assert cmd.rule == WatchRule(keyword="dracaufeu ex")


def test_options_in_any_order():
    cmd = parse_command("display terastal, fr, max 210, pokemon")
    assert cmd.rule == WatchRule(
        keyword="display terastal",
        game=Game.POKEMON,
        max_price=210.0,
        language="fr",
    )


@pytest.mark.parametrize(
    "text,expected",
    [
        ("etb, max 65", 65.0),
        ("etb, <65", 65.0),
        ("etb, 65 €", 65.0),
        ("etb, 65.50", 65.5),
        ("etb, max 210chf", 210.0),
    ],
)
def test_price_spellings(text, expected):
    assert parse_command(text).rule.max_price == expected


def test_decimal_comma_errors_instead_of_silently_halving_the_cap():
    """The comma is the option separator, so "max 65,50" arrives as two price
    options. Taking the last one would set a 50 € cap when 65,50 was meant —
    the owner must be told, not quietly given the wrong budget."""
    with pytest.raises(CommandError, match="deux fois"):
        parse_command("etb, max 65,50")


@pytest.mark.parametrize("word,game", [("op", Game.ONE_PIECE), ("one piece", Game.ONE_PIECE), ("pokemon", Game.POKEMON)])
def test_game_spellings(word, game):
    assert parse_command(f"illustration box, {word}").rule.game is game


def test_accented_game_word_matches():
    """Options are normalised, so "Pokémon" typed with its accent still parses."""
    assert parse_command("coffret, Pokémon").rule.game is Game.POKEMON


@pytest.mark.parametrize("prefix", ["-", "!", "–"])
def test_remove_prefixes(prefix):
    cmd = parse_command(f"{prefix}dracaufeu ex")
    assert cmd.action == "remove"
    assert cmd.rule.keyword == "dracaufeu ex"


def test_unknown_option_is_an_error_not_a_silent_drop():
    """A typo must surface as ❌ rather than quietly creating a rule that does
    something other than what was meant."""
    with pytest.raises(CommandError):
        parse_command("dracaufeu ex, maxx 90")


@pytest.mark.parametrize("text", ["", "   ", "?", "-"])
def test_junk_is_rejected(text):
    """A one-character message would otherwise become a rule matching nearly
    every product and flood the deal channels."""
    with pytest.raises(CommandError):
        parse_command(text)


def test_trailing_comma_tolerated():
    assert parse_command("dracaufeu ex, max 90,").rule.max_price == 90.0


# --- applying ---------------------------------------------------------------

def test_add_is_idempotent_and_updates_in_place():
    """Re-typing a watched item with a new cap must update it, not stack a
    second rule that the first would always shadow."""
    rules = [WatchRule(keyword="dracaufeu ex", max_price=90.0)]
    out = apply_command(rules, parse_command("Dracaufeu EX, max 75"))
    assert len(out) == 1
    assert out[0].max_price == 75.0


def test_apply_does_not_mutate_input():
    rules = [WatchRule(keyword="aa")]
    apply_command(rules, parse_command("bb"))
    assert len(rules) == 1


def test_remove_matches_accent_and_case_insensitively():
    rules = [WatchRule(keyword="Illustration Box")]
    assert apply_command(rules, parse_command("-illustration box")) == []


def test_remove_unknown_keyword_errors():
    with pytest.raises(CommandError):
        apply_command([], parse_command("-nope"))
