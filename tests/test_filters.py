from scraper.filters import (
    detect_game,
    is_card_product,
    is_french,
    is_french_product,
    is_target,
    normalize,
)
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


def test_is_french_defaults_true_and_excludes_imports():
    # Untagged (the common case on French retailers) -> French.
    assert is_french("Pokémon EV08 Display 36 boosters")
    assert is_french("Coffret Dresseur d'Élite FR")
    # The French word "en" (lowercase) must NOT read as the English tag "EN".
    assert is_french("Display Pokémon EV08 en français")
    assert is_french("Coffret en stock")
    # Import versions carry a language tag -> not French.
    assert not is_french("Pokémon 151 Booster Bundle (EN)")
    assert not is_french("One Piece OP-09 Display JAP")
    assert not is_french("Display Écarlate & Violet VO")
    assert not is_french("Pokémon EV08 Display en anglais")
    # Feminine and plural forms must be caught too, not just masculine
    # singular ("japonais"/"anglais") — e.g. "Display Japonaise M2A Mega
    # Brave" / category "Displays Pokémon Japonaises" (curiouspop).
    assert not is_french("Display Japonaise M2A Mega Brave")
    assert not is_french("Displays Pokémon Japonaises")
    assert not is_french("Coffret en version anglaise")
    assert not is_french("Cartes anglaises")


def test_is_french_product_respects_explicit_language():
    # No explicit language -> falls back to the name heuristic.
    assert is_french_product(_p("Display Pokémon EV08"))
    assert not is_french_product(_p("Display Pokémon EV08 (EN)"))

    # An import store's titles carry no tag, so only the site language says JP.
    jp = _p("Pokémon Card Game Mega Brave Booster Box")
    assert is_french_product(jp)          # heuristic alone gets this wrong...
    jp.language = "jp"
    assert not is_french_product(jp)      # ...the explicit language fixes it.

    fr = _p("Display Pokémon EV08 (EN)")
    fr.language = "fr"
    assert is_french_product(fr)          # explicit language wins over the tag.


def test_is_target_exclusion_matches_plurals_and_suffixes():
    """The exclusion is anchored at the start of a word only, so the wording
    variants a shop actually uses still exclude."""
    for name in ("Pokémon Tournois", "Pokémon Event", "Pokémon Events",
                 "Pokémon Évènement"):
        assert not is_target(_p(name), ["pokemon"], ["event", "evenement", "tournoi"])


def test_is_target_exclusion_does_not_fire_inside_a_longer_word():
    """"prévente"/"revente" contain "event" once accents are stripped — and a
    pre-sale is the single most valuable thing this project tracks."""
    excludes = ["event", "evenement", "tournoi"]
    assert is_target(_p("One Piece OP-16 - Booster Double Pack FR - PRÉVENTE"),
                     ["one piece"], excludes)
    assert is_target(_p("Pokémon display - revente"), ["pokemon"], excludes)


def test_is_target_multiword_exclusion_tolerates_punctuation():
    assert not is_target(
        _p("Pokémon - Avant Première du set"), ["pokemon"], ["avant premiere"]
    )
