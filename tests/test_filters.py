from scraper.filters import detect_game, is_card_product, is_target, normalize
from scraper.models import Game, Product

CARD_KEYWORDS = [
    "display", "booster", "box", "etb", "coffret", "deck", "tin", "presentoir",
]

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


def test_is_card_product_matches_sealed():
    assert is_card_product(_p("Pokémon EV08 Display 36 boosters"), CARD_KEYWORDS)
    assert is_card_product(_p("Coffret Dresseur d'Élite"), CARD_KEYWORDS)
    assert is_card_product(_p("One Piece OP-09 Booster Box"), CARD_KEYWORDS)
    assert is_card_product(_p("Présentoir vide"), CARD_KEYWORDS)
    # matches via category, not just name
    assert is_card_product(_p("Surprise", category="Displays"), CARD_KEYWORDS)


def test_is_card_product_rejects_non_card():
    assert not is_card_product(_p("Pokémon Pikachu single card"), CARD_KEYWORDS)
    assert not is_card_product(_p("Tapis de jeu One Piece"), CARD_KEYWORDS)
    assert not is_card_product(_p("Protège-cartes (sleeves)"), CARD_KEYWORDS)
