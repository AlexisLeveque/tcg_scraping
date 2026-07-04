from scraper.filters import detect_game, is_target, normalize
from scraper.models import Game, Product

GAME_KEYWORDS = {
    Game.POKEMON: ["pokemon", "pokémon"],
    Game.ONE_PIECE: ["one piece"],
}


def test_normalize_strips_accents_and_case():
    assert normalize("Pokémon ÉVÉNEMENT") == "pokemon evenement"


def test_detect_game():
    assert detect_game("Pokémon EV08 booster", GAME_KEYWORDS) == Game.POKEMON
    assert detect_game("One Piece OP-09", GAME_KEYWORDS) == Game.ONE_PIECE
    assert detect_game("Magic the Gathering", GAME_KEYWORDS) == Game.OTHER


def _p(name, category=""):
    return Product(id="1", name=name, url="http://x", category=category)


def test_is_target_matches_keyword():
    assert is_target(_p("Pokémon booster"), ["pokemon"], [])


def test_is_target_excludes():
    assert not is_target(
        _p("Pokémon Tournoi"), ["pokemon"], ["tournoi"]
    )


def test_is_target_rejects_unrelated():
    assert not is_target(_p("Magic booster"), ["pokemon", "one piece"], [])
