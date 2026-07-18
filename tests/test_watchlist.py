import json

from scraper.models import Availability, Game, Product
from scraper.watchlist import (
    WatchRule,
    is_watch_match,
    load_watchlist,
    matched_watchlist,
)


def _p(**kw):
    base = dict(
        id="1",
        name="X",
        url="https://x/p",
        site="s",
        availability=Availability.PREORDER,
    )
    base.update(kw)
    return Product(**base)


# The seeded real-world rule: a specific One Piece promo, any price, any language.
IB07 = [WatchRule(keyword="illustration box", game=Game.ONE_PIECE)]


# --- keyword matching (matched_watchlist: keyword + game only) -------------

def test_keyword_matches_in_name():
    p = _p(game=Game.ONE_PIECE, name="One Piece Card Game – Illustration Box Vol.7 (IB-07)")
    assert matched_watchlist(p, IB07) is IB07[0]


def test_keyword_matches_in_category():
    p = _p(game=Game.ONE_PIECE, name="IB-07", category="Illustration Box")
    assert matched_watchlist(p, IB07) is IB07[0]


def test_keyword_accent_insensitive():
    rules = [WatchRule(keyword="edition speciale")]
    p = _p(game=Game.ONE_PIECE, name="Coffret Édition Spéciale")
    assert matched_watchlist(p, rules) is rules[0]


def test_non_match_returns_none():
    p = _p(game=Game.ONE_PIECE, name="One Piece OP-09 Display")
    assert matched_watchlist(p, IB07) is None
    assert not is_watch_match(p, IB07)


def test_game_filter_excludes_other_game():
    # Same keyword but a Pokémon product: the one_piece-scoped rule must not match.
    p = _p(game=Game.POKEMON, name="Pokémon Illustration Box")
    assert matched_watchlist(p, IB07) is None


def test_game_agnostic_rule_matches_either_game():
    rules = [WatchRule(keyword="illustration box")]  # game=None
    for g in (Game.POKEMON, Game.ONE_PIECE, Game.OTHER):
        assert matched_watchlist(_p(game=g, name="X Illustration Box"), rules) is rules[0]


# --- routing gate (is_watch_match) -----------------------------------------

def test_us_import_matches_when_no_language_filter():
    # The core new behavior vs. the French-only deal channels: a US import qualifies.
    p = _p(
        game=Game.ONE_PIECE,
        name="One Piece Card Game – Illustration Box Vol.7 (IB-07) – US",
    )
    assert is_watch_match(p, IB07)


def test_language_fr_excludes_import():
    rules = [WatchRule(keyword="illustration box", game=Game.ONE_PIECE, language="fr")]
    assert not is_watch_match(
        _p(game=Game.ONE_PIECE, name="Illustration Box (EN)"), rules
    )
    assert not is_watch_match(
        _p(game=Game.ONE_PIECE, name="Illustration Box JAP"), rules
    )
    # A French (untagged) name still passes the fr filter.
    assert is_watch_match(_p(game=Game.ONE_PIECE, name="Illustration Box"), rules)


def test_only_orderable():
    p_kwargs = dict(game=Game.ONE_PIECE, name="Illustration Box")
    for avail in (Availability.PREORDER, Availability.IN_STOCK):
        assert is_watch_match(_p(availability=avail, **p_kwargs), IB07)
    for avail in (
        Availability.COMING_SOON,
        Availability.OUT_OF_STOCK,
        Availability.UNKNOWN,
    ):
        assert not is_watch_match(_p(availability=avail, **p_kwargs), IB07)


def test_max_price_cap_strict_less_than():
    rules = [WatchRule(keyword="illustration box", game=Game.ONE_PIECE, max_price=40.0)]
    assert is_watch_match(
        _p(game=Game.ONE_PIECE, name="Illustration Box", price="39,90 €"), rules
    )
    # Equal is not "below".
    assert not is_watch_match(
        _p(game=Game.ONE_PIECE, name="Illustration Box", price="40,00 €"), rules
    )
    assert not is_watch_match(
        _p(game=Game.ONE_PIECE, name="Illustration Box", price="49,90 €"), rules
    )


def test_no_cap_matches_any_price():
    p = _p(game=Game.ONE_PIECE, name="Illustration Box", price="999,00 €")
    assert is_watch_match(p, IB07)  # IB07 has no max_price


def test_capped_rule_needs_a_parseable_price():
    rules = [WatchRule(keyword="illustration box", game=Game.ONE_PIECE, max_price=40.0)]
    assert not is_watch_match(
        _p(game=Game.ONE_PIECE, name="Illustration Box", price=None), rules
    )


def test_currency_compared_one_to_one():
    # CHF judged against the same numeric cap 1:1 (no FX).
    rules = [WatchRule(keyword="illustration box", game=Game.ONE_PIECE, max_price=40.0)]
    assert is_watch_match(
        _p(game=Game.ONE_PIECE, name="Illustration Box", price="39.00 CHF"), rules
    )
    assert not is_watch_match(
        _p(game=Game.ONE_PIECE, name="Illustration Box", price="41.00 CHF"), rules
    )


# --- load_watchlist --------------------------------------------------------

def test_load_watchlist_parses_and_maps_game(tmp_path):
    f = tmp_path / "watchlist.json"
    f.write_text(
        json.dumps(
            [
                {"keyword": "illustration box", "game": "one_piece"},
                {"keyword": " dracaufeu ", "game": "pokemon", "max_price": 60, "language": "fr"},
                {"keyword": "any game item"},
            ]
        ),
        encoding="utf-8",
    )
    rules = load_watchlist(f)
    assert len(rules) == 3
    assert rules[0] == WatchRule("illustration box", Game.ONE_PIECE, None, None)
    # max_price coerced to float; keyword stripped.
    assert rules[1] == WatchRule("dracaufeu", Game.POKEMON, 60.0, "fr")
    assert rules[2] == WatchRule("any game item", None, None, None)


def test_load_watchlist_skips_bad_rows(tmp_path):
    f = tmp_path / "watchlist.json"
    f.write_text(
        json.dumps(
            [
                {"keyword": "good"},
                {"game": "one_piece"},          # no keyword -> skipped
                {"keyword": ""},                # empty keyword -> skipped
                "not an object",                # -> skipped
                {"keyword": "bad game", "game": "magic"},   # unknown game -> any game
                {"keyword": "bad price", "max_price": "cheap"},  # bad price -> no cap
            ]
        ),
        encoding="utf-8",
    )
    rules = load_watchlist(f)
    keywords = [r.keyword for r in rules]
    assert keywords == ["good", "bad game", "bad price"]
    assert rules[1].game is None          # unknown game fell back to any
    assert rules[2].max_price is None     # unparseable price fell back to no cap


def test_load_watchlist_survives_non_string_game(tmp_path):
    # A non-string / unhashable game must not raise (dict.get would TypeError):
    # the loader runs at import, so a crash here would take down the whole app.
    f = tmp_path / "watchlist.json"
    f.write_text(
        json.dumps(
            [
                {"keyword": "listy", "game": ["one_piece"]},
                {"keyword": "objy", "game": {"x": 1}},
                {"keyword": "numy", "game": 7},
            ]
        ),
        encoding="utf-8",
    )
    rules = load_watchlist(f)
    assert [r.keyword for r in rules] == ["listy", "objy", "numy"]
    assert all(r.game is None for r in rules)  # unhashable/unknown → any game


def test_load_watchlist_missing_file_is_empty(tmp_path):
    assert load_watchlist(tmp_path / "nope.json") == []


def test_load_watchlist_malformed_json_is_empty(tmp_path):
    f = tmp_path / "watchlist.json"
    f.write_text("{ not json", encoding="utf-8")
    assert load_watchlist(f) == []


def test_load_watchlist_not_an_array_is_empty(tmp_path):
    f = tmp_path / "watchlist.json"
    f.write_text(json.dumps({"keyword": "x"}), encoding="utf-8")
    assert load_watchlist(f) == []
