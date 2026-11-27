"""Title classification: set, product type, language, pack count, lots.

**Every product name in this file is verbatim from the live catalogue** — they
were mined out of ``state/history.db`` (11,236 titles across 55 shops), not
invented. That is the whole point: the failure modes this module exists to
survive (423 spellings of a set code, an ``EB`` that means two different sets,
card numbers that look like set codes, seven encodings of "this one is Japanese")
are things real shops do, and a corpus of tidy made-up titles would prove nothing
about any of them.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone

import pytest

import config
from scraper import classify, history
from scraper.classify import ProductType as T
from scraper.filters import normalize
from scraper.models import Availability, Game, Product

T0 = datetime(2026, 8, 21, 10, 0, tzinfo=timezone.utc)
RATES = {"EUR": 1.0}


@pytest.fixture(scope="module")
def index():
    """The real, git-tracked registry — the thing the fleet actually runs on."""
    return classify.load_registry(config.SETS_REGISTRY_PATH)


def _classify(index, name, game="pokemon", category=""):
    return classify.classify(
        {"name": name, "game": game, "category": category}, index
    )


# --- set attribution -------------------------------------------------------

# (name, game, expected code, expected confidence)
SET_CASES: list[tuple[str, str, str | None, str]] = [
    # --- ME05, spelled five ways by five shops. All must land on one code, or
    # the "cheapest Nuit Noire display" board splits into five boards.
    ("Pokémon – ETB – Nuit Noire – ME05 – Coffret Dresseur d’Elite en français",
     "pokemon", "ME05", classify.HIGH),
    ("Pokémon - ETB Coffret Dresseur d'Élite ME5 - Nuit Noire [FR]",
     "pokemon", "ME05", classify.HIGH),
    ("Booster [ME05] - Méga-Évolution Nuit Noire - Pokémon - FR [ME5]",
     "pokemon", "ME05", classify.HIGH),
    ("Pokémon - Display de 36 Boosters ME5 - Nuit Noire [FR]",
     "pokemon", "ME05", classify.HIGH),
    ("Bundle Pokémon - ME05 - Nuit Noire - en français", "pokemon", "ME05", classify.HIGH),
    # No code at all — 5,884 of 11,236 titles. The name registry is what saves
    # them, at medium confidence.
    ("Pokémon Coffret Dresseur d’Elite – Nuit Noire", "pokemon", "ME05", classify.MEDIUM),
    ("Pokemon – Nuit Noire – Mega-evolution – Booster", "pokemon", "ME05", classify.MEDIUM),
    ("Pokémon Coffret Dresseur d’Elite – Chaos Ascendant", "pokemon", "ME04", classify.MEDIUM),
    ("Pokémon: Pack 3 boosters – Méga Evolution – Equilibre Parfait",
     "pokemon", "ME03", classify.MEDIUM),
    ("Pokémon – Mini Tin Héros Transcendants", "pokemon", "ME02.5", classify.MEDIUM),
    ("Pokémon - Bundle (lot de 6 boosters) Flamme Blanche", "pokemon", "EV10.5W",
     classify.MEDIUM),
    ("Pokémon - Bundle (lot de 6 boosters) Evolution Prismatique",
     "pokemon", "EV08.5", classify.MEDIUM),

    # --- the EB collision. Same token, two games, two different sets; only the
    # per-game index tells them apart.
    ("Pokémon - Display - Boite de 36 Boosters - Tempete Argentee [EB12] - FR",
     "pokemon", "EB12", classify.HIGH),
    ("Booster Clash des rebelles -Pokemon Epée et Bouclier-  (EB02)",
     "pokemon", "EB02", classify.HIGH),
    ("One Piece – Display – EB01 – Memorial Collection",
     "one_piece", "EB01", classify.HIGH),
    ("One Piece - Booster Blister - EB02 Anime 25th Collection - FR",
     "one_piece", "EB02", classify.HIGH),
    ("Display EB03 Heroines Edition - One Piece FR", "one_piece", "EB03", classify.HIGH),
    # A game we cannot scope by is not a coin flip: no set at all.
    ("One Piece – Display – EB01 – Memorial Collection", "other", None, classify.LOW),

    # --- One Piece codes, hyphenated and not; the crossover prefers EB.
    ("Display OP16 - L'heure de la bataille décisive - One Piece FR",
     "one_piece", "OP16", classify.HIGH),
    ("One Piece CG - The Time Of Battle - EN - Display de 24 Boosters - [OP-16]",
     "one_piece", "OP16", classify.HIGH),
    ("One piece 16 - OP16 The Moment Of Decisive Battle (Japanese)",
     "one_piece", "OP16", classify.HIGH),
    ("Display OP15-EB04 - EN", "one_piece", "EB04", classify.HIGH),
    ("Display One Piece OP14-EB04 - ENG", "one_piece", "EB04", classify.HIGH),
    ("Display The Best PRB-02 - One Piece ENG", "one_piece", "PRB02", classify.HIGH),
    ("One Piece Booster Box PRB01 (Japanese)", "one_piece", "PRB01", classify.HIGH),
    # "The Best" alone is PRB01; "The Best Vol. 2" must win over it by length.
    ("One Piece - Booster Blister PRB02 - The Best Vol.2 [FR]",
     "one_piece", "PRB02", classify.HIGH),
    ("Deck - One Piece - Starter Deck: Big Mom Pirates – One Piece Card Game ST07 - Anglais",
     "one_piece", "ST07", classify.HIGH),
    ("Deck de Démarrage One Piece Card Game - Uta - ST-16 - Français",
     "one_piece", "ST16", classify.HIGH),
    # A space between the letters and the digits is just another spelling.
    ("One Piece - Booster Blister - PRB 01 - FR", "one_piece", "PRB01", classify.HIGH),
    ("Blister plastique Pokémon Étincelles Déferlantes EV 08 FR – Illustration Aléatoire",
     "pokemon", "EV08", classify.HIGH),

    # --- alternate international numbering aliases the same set.
    ("Display Ecarlate & Violet - Boite de Boosters - FR - [SV1][EV01] - Pokémon",
     "pokemon", "EV01", classify.HIGH),
    ("Pokémon - Stellar Crown SV07 - Elite Trainer Box- EN", "pokemon", "EV07", classify.HIGH),
    ("Artset [EB10] - Boosters Astres Radieux - Pokémon Épée et Bouclier - FR [SWSH10]",
     "pokemon", "EB10", classify.HIGH),
    # ...but only when the alias can name *one* set. The bare "SV11" covers both
    # halves of the Black Bolt / White Flare wave, so it is not in the registry
    # and the title falls through to its set *name* — a deliberate downgrade from
    # high to medium, taken because the alternative is a wrong merge.
    ("Display Pokemon White Flare Sv11 Pokemon", "pokemon", "EV10.5W", classify.MEDIUM),

    # --- Black Bolt and White Flare ship side by side under one number, and
    # are two products: one code for both would answer "cheapest Foudre Noire
    # ETB" with a Flamme Blanche listing. Every regional spelling has to land on
    # the right half.
    ("Pack ETB Foudre Noire EV10.5 + Protection Acrylique Treasure Wise - Pokémon FR",
     "pokemon", "EV10.5B", classify.MEDIUM),
    ("Flamme Blanche - Bundle - Pokémon - FR - [SV10.5][EV10.5]",
     "pokemon", "EV10.5W", classify.MEDIUM),
    ("Pokémon – Display – SV11B « Black Bolt » – JPN", "pokemon", "EV10.5B", classify.HIGH),
    ("Pokémon – Booster – SV11W « White Flare » – JPN", "pokemon", "EV10.5W", classify.HIGH),
    ("Booster Pokémon S11W Coréen – White Flare (Flamme Blanche) (x1)",
     "pokemon", "EV10.5W", classify.HIGH),
    # The bare number identifies neither half, so it identifies nothing. These
    # really are joint-wave products (a Victini poster set, a mini-tin display)
    # and NULL sends them to the review queue instead of into one half's board.
    ("Pokémon JCC – Collection Illustration Victini – EV10.5 – VF",
     "pokemon", None, classify.LOW),
    ("Pokémon Coffret Poster EV10.5 Foudre Noire et Flamme Blanche - Français - Scellé",
     "pokemon", None, classify.LOW),
    ("Duopack - Pokémon - Mascarade Crépusculaire et Flammes Obsidiennes - Scellé - Français",
     "pokemon", None, classify.LOW),

    # --- half-sets keep their decimal.
    ("Pokémon - Coffret Collection Premium Figurine EV08.5 : Évolutions Prismatiques",
     "pokemon", "EV08.5", classify.HIGH),
    ("Pokémon - Bundle ME2.5 - Héros Transcendants [FR]", "pokemon", "ME02.5", classify.HIGH),
    ("Pokémon - Display de 10 Bundle / Lot de Boosters ME02.5 : Héros Transcendants",
     "pokemon", "ME02.5", classify.HIGH),

    # --- the Japanese Méga wave is its own set family, not a regional ME alias.
    ("Pokémon – Display – M3 « Munikis Zero » – JPN", "pokemon", "M03", classify.HIGH),
    ("Display Storm Emeralda - M6 - Japonais", "pokemon", "M06", classify.HIGH),
    ("Display Pokemon Mega Storm Emeralda m6 Pokemon", "pokemon", "M06", classify.HIGH),

    # --- singles still record which set they came from.
    ("OP13-077 Chineses Promo", "one_piece", "OP13", classify.HIGH),
    ("DRACAUFEU EX 223/197 – EV3 – POKEMON FR 2023", "pokemon", "EV03", classify.HIGH),

    # --- the families that used to be the known gap: Sun & Moon, the JP sets
    # with no English set of their own, the Chinese-only sets.
    ("Booster | Pokémon | Soleil et Lune | Légendes Brillantes (SL03.5) | 🇫🇷",
     "pokemon", "SL03.5", classify.HIGH),
    ("Display Pokémon - Raging Surf - SV3a - JPN", "pokemon", "SV03A", classify.HIGH),
    ("Pokémon - Coffret Badges Evolitions CSV9.5C [CN]", "pokemon", "CSV09.5C", classify.HIGH),

    # --- nothing recognisable. NULL is the correct answer, not a guess: these
    # are Phase 5's review queue.
    ("One Piece Card Game Premium Card Collection – Uta", "one_piece", None, classify.LOW),
    ("Pokémon Portfolio 9-Poches Illustré", "pokemon", None, classify.LOW),
    ("Pokémon: Coffre aux Trésors 2025", "pokemon", None, classify.LOW),
]


@pytest.mark.parametrize("name, game, code, confidence", SET_CASES)
def test_set_attribution(index, name, game, code, confidence):
    result = _classify(index, name, game)
    assert (result.set_code, result.confidence) == (code, confidence)


def test_every_me05_title_collapses_onto_one_code(index):
    """The property Phase 3 joins on, stated directly: seven shops, seven ways of
    writing the same set, one code."""
    titles = [name for name, _, code, _ in SET_CASES if code == "ME05"]
    assert len(titles) >= 7
    assert {_classify(index, n).set_code for n in titles} == {"ME05"}


def test_a_short_set_name_is_never_used_as_an_alias(index):
    """EV03.5 is called "151". As a *name* that is a card number, a pack count
    and a price all at once, so the registry's short-alias guard drops it."""
    assert classify._alias_is_safe("151") is False
    result = _classify(index, "Coffret 151 Eaux Florissantes + Coffret Lucario Figurine")
    assert result.set_code is None


def test_the_series_name_is_not_a_set_name(index):
    """"Méga-Évolution" appears in 439 titles across every ME set, so attributing
    it to the base set would mislabel most of the family."""
    result = _classify(index, "Pokemon – Nuit Noire – Mega-evolution – Booster")
    assert result.set_code == "ME05"          # the set name wins
    result = _classify(index, "Display Méga Évolution")
    assert result.set_code is None            # the series name attributes nothing


# --- product type ----------------------------------------------------------

TYPE_CASES: list[tuple[str, str, T]] = [
    ("Coffret Collection Ultra-Premium Amphinobi Ex - Pokémon FR", "", T.UPC),
    ("Coffret 15 Boosters - Collection Ultra Premium : Écarlate et Violet – Évolutions "
     "Prismatiques [SV08.5 - EV08.5] - Pokémon - FR", "", T.UPC),
    ("Coffret Dresseur d'Elite ETB - Flammes Fantasmagoriques - ME02 - FR", "", T.ETB),
    # ETB must beat COFFRET, and the guard has to hold on the ~373 titles that
    # spell the ETB out in French *without* the "ETB" token: "Coffret Dresseur
    # d'Élite" is not a coffret, and if it grades as one it merges with mini
    # tins and pokébox.
    ("Pokémon Coffret Dresseur d’Elite – Nuit Noire", "", T.ETB),
    ("Pokémon - Coffret Dresseur d'Elite - Chaos Ascendant [ME04] - FR", "", T.ETB),
    ("Pokémon - Surging Sparks SV08 - Elite Trainer Box - EN", "", T.ETB),
    ("Display Méga-Evolution - Flammes Fantasmagoriques - ME02 - FR", "", T.DISPLAY),
    ("Pokémon - Display - Boite de 36 Boosters - Tempete Argentee [EB12] - FR", "", T.DISPLAY),
    # "Demi Display" is 18 boosters, not 36 — the fraction must not read as the
    # whole, which is the same guard the curated deal channels rely on.
    ("[SCELLE] Demi Display EB07 - Evolution Céleste [FR]", "", T.HALF_DISPLAY),
    ("Carton de 24 Boosters Blister - OP11 : Des Poings Vifs comme l'Eclair - "
     "One Piece CG -  OP-11 - FR", "", T.CASE),
    # A case names what it contains, so its title also names a display or an
    # ETB — CASE therefore has to outrank both. Phase 3's dispersion audit found
    # all 79 of these graded as one unit of their own contents, which put a
    # €3,161 carton in the group of €60 displays.
    ("One Piece Card Game JP OP-13 Case (12 Displays)", "", T.CASE),
    ("Case de 12 Displays Les Nouveaux Empereurs OP9 - One Piece FR", "", T.CASE),
    ("Carton Display One Piece Card Game OP-08 Two Legends 12Pcs", "", T.CASE),
    ("Pokémon - Case of 10 Prismatic Evolutions Elite Trainer Box - EN", "", T.CASE),
    ("Case ETB - Nuit Noire - ME05", "", T.CASE),
    ("Case scellée de Tripack - EV07 Couronne Stellaire", "", T.CASE),
    ("Pokémon Case x24 boosters blisters EV10 Rivalités Destinées", "", T.CASE),
    ("Pokémon – CASE – Chaos Ascendant – ME04 – Carton 6 Display en français", "", T.CASE),
    # "Caisse" is the French carton. All 26 live titles carrying it were
    # cartons typed as their contents (2026-11-16) — and a "- FRANCAIS" shop
    # gives them an observed language, so a 189 € carton grouped with 15 €
    # tripacks.
    ("CAISSE ETB ME5 - NUIT NOIRE", "", T.CASE),
    ("ME5 - Nuit Noire - Caisse scellée de 12 tripacks - FRANCAIS", "", T.CASE),
    ("CAISSE DE SOLO BLISTER ME02 - FLAMMES FANTASMAGORIQUES", "", T.CASE),
    ("CAISSE 10 ETB EV7 COURONNE STELLAIRE", "", T.CASE),
    ("ME5 - TRIPACK caisse - FRANCAIS", "", T.CASE),
    # English puts the container *before* the token, and reading only forwards
    # left all three of these typed as the unit they contain — which then
    # auto-grouped a 1 229,99 € case into the 214,99 € display group (5,7x) and
    # a 749,99 € one into the 74,99 € ETB group (10,0x).
    ("Pokémon - ME05 - Pitch Black Booster Display Case - EN", "Pokemon", T.CASE),
    ("Pokémon - ME05 - Pitch Black Elite Trainer Box Case - EN", "Pokemon", T.CASE),
    ("Paldean Fates SV 4.5 10 Elite Trainer Case - EN", "Pokemon", T.CASE),
    # ...but bare "case" is not a keyword and must not become one: 93 of the 172
    # titles carrying the token are binders, deck boxes and card cases. The
    # token only counts when what follows it is what the case *contains*.
    ("Pokémon – Ultra Pro – Portfolio – 9 Cases – Pikachu", "", T.ACCESSORY),
    ("Pokémon - Binder 12 cases - Aquali", "Pokémon", T.OTHER),
    ("Valise Pokémon – Team Rocket Attache Case – Glory of Team Rocket (SV10) – "
     "Japonais – Scellé", "Coffret", T.COFFRET),
    # Both of these reach the type loop through their *category*, which is where
    # a looser rule ("a few words, then a container noun") starts inventing
    # cases out of "Deck Box" and "Boites de rangement".
    ("ONE PIECE Clear Card Case - Devil Fruits", "Deck Box", T.ACCESSORY),
    ("One Piece – Dice and dice case", "One Piece Boites de rangement", T.ACCESSORY),
    # Storage that names its own capacity. The count is the case's *capacity*,
    # not its contents, so reading it as contents put a 20 € sleeve in the same
    # canonical product as a 600 € carton. Two independent guards: "pour"/"for"
    # cannot sit inside the count gap, and the storage words lead.
    ("Pokémon EV08 - Clear Case pour 6 Displays - Protection PVC", "", T.ACCESSORY),
    ("One Piece OP-13 - Card Case + 2 boosters offerts", "", T.ACCESSORY),
    ("Pokemon EV08 - Cases de rangement x 12 decks", "", T.ACCESSORY),
    ("Pokemon EV08 - Trading Card Case pour 100 cartes + 2 boosters", "", T.ACCESSORY),
    # A booster box that holds a full display IS the display (see
    # test_a_full_booster_box_is_a_display for the counts).
    ("Pokémon - Temporal Forces SV05 - Booster Box - EN", "", T.DISPLAY),
    ("Pokémon DuoPack EB11 Origine Perdue + EV02 Evolutions à Paldea", "", T.DUOPACK),
    ("Pokémon: Pack 2 boosters Janvier 2026", "", T.DUOPACK),
    ("Pokémon – Tripack – Chaos Ascendant – ME04 – en français", "", T.TRIPACK),
    ("Pokémon – Bundle de 6 Booster – Nuit Noire", "", T.BOOSTER_BUNDLE),
    ("Pokémon – Coffret – Superdofin ex", "", T.EX_BOX),
    ("Mini Tin - Illumis - Q2 26 - [ME04] [ME03] - Pokémon", "", T.TIN),
    ("Booster blister Rivalités Destinées EV10", "", T.BLISTER),
    ("Pokémon – deck combat de ligue gardevoir ex", "", T.DECK),
    ("Pokémon Booster ME04 – Méga Evolution – Chaos Ascendant", "", T.BOOSTER),
    # A "pack de N boosters" is not one booster. _BOOSTER_BOX_RE only knows the
    # "boîte de N boosters" phrasing, so the count in the title has to re-grade
    # these — otherwise a ~150 € display sits in the same group as the ~5 €
    # single and answers "cheapest EV04 booster".
    ("Pokémon Pack de 36 Boosters Ecarlate et Violet EV04 Faille Paradoxe "
     "Version française", "", T.DISPLAY),
    ("One Piece OP-14 Pack de 24 Boosters sleeve Version française", "", T.BOOSTER_BOX),
    # ...but 6 boosters is a bundle, not a box: the next shop lists the very
    # same product as "Bundle (lot de 6 boosters)".
    ("Pokémon - Lot de 6 boosters ME05 : Nuit Noire", "", T.BOOSTER_BUNDLE),
    ("Pokémon Lot 6 Boosters 151 EV3.5 Fr", "", T.BOOSTER_BUNDLE),
    # Below 6 nothing moves — a booster sold with something else is a booster.
    ("Pokémon: Pack 3 boosters – Méga Evolution – Equilibre Parfait", "", T.TRIPACK),
    ("INVITATION D ERIKA  203/165 – 151 – POKEMON FR 2023", "", T.SINGLE),
    ("Monkey D. Luffy OP013-001 L (OP13) - Leader Promo Édition Limitée", "", T.SINGLE),
    ("Nami SP OP01-016 JAP · OP05 · BGS 10 Pristine", "", T.SINGLE),
    # Singles are recognised *before* the type loop, not after it: a graded
    # single names the product it was pulled from, and grading it as that
    # product prices one card against a sealed deck.
    ("[BGS 9.5 - Gem Mint] - Carte Gradée - Monkey.D.Luffy ST01-012 - "
     "Super Pre-Release Starter Deck", "", T.SINGLE),
    ("DRACAUFEU EX 012/052 – STARTER DECK – POKEMON JP 2004", "", T.SINGLE),
    ("Pokémon Portfolio 9-Poches Illustré", "", T.ACCESSORY),
    ("UP- Toploader Pikachu", "", T.ACCESSORY),
    # Position decides: an accessory *named after* the sealed product it protects
    # is the accessory. This has cost the curated channels real money before.
    ("Protection Acrylique Display One Piece OP01 – OP02 First Print", "", T.ACCESSORY),
    ("Pokémon - Deck Case Évolutions Prismatiques EV08.5 + 4 Séparateurs", "", T.ACCESSORY),
    ("Pokémon - Boite Vide ETB - EV10 Ecarlate et Violet - Rivalités Destinées - Deck case",
     "", T.ACCESSORY),
    # ...but a display sold *with* one bundled in is still a display.
    ("Display 36 boosters - EB05 -  Styles de Combat (+acrylique)", "", T.DISPLAY),
    ("Pack Display Astres Radieux EB10 + Protection Acrylique Treasure Wise - Pokémon FR",
     "", T.DISPLAY),
    ("Leafeon", "", T.OTHER),
    # The category is a fallback, never a vote: the title says "Mini Tin", and
    # the shop's "Coffret Pokémon" collection must not overrule it.
    ("Mini Tin Méga-Évolution – Héros Transcendants - Togepi & Kaiminus - Pokémon FR",
     "Coffret Pokémon", T.TIN),
    # It *is* consulted when the title names nothing at all.
    ("Pokémon – Boite Métal – Légendes Tranchantes", "Pokébox & Tin Box", T.TIN),
]


@pytest.mark.parametrize("name, category, expected", TYPE_CASES)
def test_product_type(index, name, category, expected):
    assert _classify(index, name, category=category).product_type is expected


def test_a_brand_containing_a_type_word_does_not_match_it(index):
    """Substring matching is the repo's oldest trap: "Displayz" ⊃ "display"."""
    assert classify.extract_product_type("mystery box displayz") is not T.DISPLAY


# --- pack counts -----------------------------------------------------------

PACK_CASES: list[tuple[str, str, int | None]] = [
    ("Pokémon - Display de 36 Boosters ME5 - Nuit Noire [FR]", "pokemon", 36),
    ("One Piece - Display / Boite de 24 boosters OP-10 : Sang Royal", "one_piece", 24),
    ("Pokémon – Display M5 Abyss Eye – Boîte x30 Boosters – JP", "pokemon", 30),
    # No number in the title: fall back to the per-game type default.
    ("Display - Pokémon - Rivalités Destinées FR", "pokemon", 36),
    ("Display OP16 - The Time of Battle - One Piece EN", "one_piece", 24),
    ("[SCELLE] Demi Display EB07 - Evolution Céleste [FR]", "pokemon", 18),
    ("Pokémon – ETB – Chaos Ascendant – ME04 – Coffret Dresseur d’Elite en français",
     "pokemon", 9),
    ("Pokémon – Tripack – Nuit Noire – ME05 – en français", "pokemon", 3),
    ("Pokémon - Duopack ME2.5 - Héros Transcendants [FR]", "pokemon", 2),
    ("Pokémon Portfolio 9-Poches Illustré", "pokemon", None),
]


@pytest.mark.parametrize("name, game, expected", PACK_CASES)
def test_pack_count(index, name, game, expected):
    assert _classify(index, name, game=game).pack_count == expected


def test_a_set_number_in_front_of_booster_is_not_a_pack_count(index):
    """"151 Booster Bundle" holds six boosters. 151 is the set's name, and a
    number glued to "booster" has fired a false 🔥 great-deal flag before."""
    result = _classify(index, "151 Booster Bundle")
    assert result.product_type is T.BOOSTER_BUNDLE
    assert result.pack_count == 6

    # The same guard, the other way round: a genuine 36 is still 36.
    assert _classify(index, "Display 36 boosters - EB05 -  Styles de Combat "
                            "(+acrylique)").pack_count == 36


def test_a_carton_multiplies_boxes_by_boosters(index):
    result = _classify(
        index,
        "Carton de 6 Boîtes de 36 Boosters Pokémon - ME05/PBL : "
        "Méga-Évolution 05 - Nuit Noire",
    )
    assert result.pack_count == 6 * 36
    # ...and the carton is one SKU, not a lot: it names its own contents.
    assert result.is_lot is False

    result = _classify(
        index,
        "[ANG] LOT de 3 boîtes de 24 boosters OP-16 - One Piece TCG",
        game="one_piece",
    )
    assert (result.pack_count, result.set_code, result.language) == (72, "OP16", "en")


# --- lots ------------------------------------------------------------------

LOT_CASES: list[tuple[str, str, bool]] = [
    ("Lot de 3 Pokébox - Pokémon - Team Rocket FR", "pokemon", True),
    ("Lot de 4 Decks Des Championnats du Monde 2025 - Pokémon - FR", "pokemon", True),
    ("Pack : ETB + Display - Nuit Noire - ME05", "pokemon", True),
    ("Pack : 2 Tripacks + 4 Blisters - Nuit Noire - ME05", "pokemon", True),
    ("2 x Tripack - Flammes Fantasmagoriques - ME02 - FR", "pokemon", True),
    # A container word is not a lot marker, however many units it names. "Case"
    # and "carton" are what a shop calls the outermost box, and every one of
    # these is a single SKU spelling out what is inside it — the same "naming a
    # container and its contents" shape as the display-of-bundles below, one
    # shelf up. Live, the two words alone flagged 105 of the 151 case-typed
    # titles, and not one of them was two products in a bag.
    ("Case de 12 Displays Les Nouveaux Empereurs OP9 - One Piece FR",
     "one_piece", False),
    ("Carton de 20 Boosters Blister - PRB01 \"The Best\" - One Piece CG - FR",
     "one_piece", False),
    ("Pokémon – CASE – Chaos Ascendant – ME04 – Carton 10 Coffret Dresseur "
     "d’Elite en français", "pokemon", False),
    # The "+" here joins two *sets*, not two types: twelve identical bipacks,
    # each holding an EV03 booster and an EV06 one.
    ("Pokémon Case de 12 Bipacks EV03 + EV06 VF – Octobre 2025", "pokemon", False),
    # ...while a real lot marker still wins beside a container word, so the
    # relaxation is "case/carton says nothing", not "case/carton says no".
    ("Phoenix Shield – Lot de 5 Protections PVC Clear Case pour Display Pokémon",
     "pokemon", True),
    ("Pokémon - Deck Case & Accessoires Coffret Dresseur d'Élite EV5 "
     "Forces Temporelles - Lot de 2", "pokemon", True),
    # Two different products named in one listing.
    ("Display ME01 + Coffret premium Méga-Florizarre", "pokemon", True),
    ("2 ETB ME01 + 2 bundle Foudre Noire & Flamme Blanche", "pokemon", True),
    # ...and the near-misses that must NOT read as lots.
    ("Coffret Dresseur d'Elite ETB - Flammes Fantasmagoriques - ME02 - FR", "pokemon", False),
    ("Pokémon - Display - Boite de 36 Boosters - Tempete Argentee [EB12] - FR",
     "pokemon", False),
    ("Bundle [ME05] - Lot de 6 Boosters Nuit Noire - Pokémon - FR - Méga-Évolution [ME5]",
     "pokemon", False),
    ("Pokémon - Bundle (lot de 6 boosters) Flamme Blanche", "pokemon", False),
    # Two significant type words with nothing joining them: a display *of*
    # bundles, one SKU. Naming a container and its contents is how the catalogue
    # writes a single product, so co-occurrence alone must not read as a lot —
    # it flagged 116 titles and only ~40% of them were really lots.
    ("Pokémon - Display de 10 Bundle / Lot de Boosters ME02.5 : Héros Transcendants",
     "pokemon", False),
    ("Pokémon - Display de 8 Decks des Championnats du Monde 2024", "pokemon", False),
    ("Display de 12 Tripacks Pokémon EV10.5 Flamme Blanche – Version Française",
     "pokemon", False),
    ("Coffret Découverte | One Piece | Apprenez Ensemble Deck Set | LT-01 | 🇫🇷",
     "one_piece", False),
    # A joiner *elsewhere* in the title cannot manufacture one either: the "et"
    # here belongs to the series name, and the "+" to an accessory.
    ("Display de 10 Bundle - Écarlate et Violet : Flamme Blanche [EV10.5] - FR",
     "pokemon", False),
    ("Bundle Display ME05 Nuit Noire + Protection Acrylique Phoenix Shield – FR",
     "pokemon", False),
    # ...while a joiner *between* the two types still reads as one.
    ("Pokémon – Pack – 1 Display + 1 ETB – Nuit Noire – ME05 – en français",
     "pokemon", True),
    ("Pokémon Bundle ME05 ! Contient ETB, Display, Tri-pack & Bundle boosters !",
     "pokemon", True),
]


@pytest.mark.parametrize("name, game, expected", LOT_CASES)
def test_lot_detection(index, name, game, expected):
    assert _classify(index, name, game=game).is_lot is expected


# --- language --------------------------------------------------------------

LANGUAGE_CASES: list[tuple[str, str | None]] = [
    # bracketed / parenthesised / dashed codes
    ("Pokémon - Bundle ME2.5 - Héros Transcendants [FR]", "fr"),
    ("One Piece Card Game – Display Boîte 24 boosters OP17 : The world’s strongest "
     "warriors (EN)", "en"),
    ("[ANG] Boîte de 24 boosters OP-18 - One Piece Card Game", "en"),
    ("Pokémon – Booster – M2 « Inferno X » – JPN", "jp"),
    ("ST-02 JAP Worst Generation Deck de démarrage", "jp"),
    ("Display One Piece OP14-EB04 - ENG", "en"),
    ("One Piece - Display OP18 - US", "en"),
    ("PIKACHU 010/032 – CP3 – POKEMON KR 2016", "kr"),
    # "KO", not "KR", is how play-in tags its Korean stock — 26 titles, and the
    # shop declares no language_hint, so without this they default to French and
    # a Korean 30-booster display prices the French 36-booster one.
    ("Display de 20 boosters Black Bolt SV11B - Pokémon KO", "kr"),
    ("Display de 24 boosters Paramount War - One Piece KO", "kr"),
    ("Pokémon - Display CSV9.5C Terastal Grand Gathering [CN]", "cn"),
    ("Display Pokémon - Evolution à Paldea - EV02 - Français", "fr"),
    # words, including the feminine/plural forms a plain \b would miss
    ("One Piece Card Game – Ultra Deck The Three Brothers ST-13 – Anglais", "en"),
    ("One Piece Card Game - Deck \"Donquixote Doflamingo\" ST17 Version Française!", "fr"),
    ("BOOSTER SCARLET EX – SV1S – JAPONAIS 2023 POKEMON", "jp"),
    ("Pokémon – Booster Gem Pack Vol.2 chinois", "cn"),
    ("Elite Trainer Box - EB04 Vivid Voltage - Anglais", "en"),
    ("OP08 - Two Legends (Japanese)", "jp"),
    ("Coffret - Mini Tin Collect 151 Hope - CSV07 - CHINOIS - Pokémon", "cn"),
    # VF / VO
    ("Blister Booster [EV10] - Rivalités Destinées - Pokémon Ecarlate et Violet - FR [SV10]", "fr"),
    # flag emoji, including the Clipperton tricolour shops reach for by mistake
    ("Booster | Pokémon | Soleil et Lune | Légendes Brillantes (SL03.5) | 🇫🇷", "fr"),
    ("Booster | One Piece | OP-13 | Carrying on His Will | 🇬🇧", "en"),
    ("Display | Pokémon | Fusion Arts (s8) | 🇯🇵", "jp"),
    ("Carton de 24 Boosters Blister - OP10 \"Sang Royal\" - One Piece CG - FR 🇫🇷", "fr"),
    # untagged: NULL, never a guess. The "French by default" convention lives in
    # history.effective, where it stays distinguishable from a real tag.
    ("Pokémon – deck combat de ligue gardevoir ex", None),
    ("Display ME02 + coffret Méga-Lucario figurine", None),
    ("One Piece Card Game Premium Card Collection – Uta", None),
]


@pytest.mark.parametrize("name, expected", LANGUAGE_CASES)
def test_language(index, name, expected):
    assert _classify(index, name).language == expected


def test_lowercase_language_codes_are_ordinary_french_words(index):
    """"en"/"vo" pepper French titles; only the upper-case tag is a language."""
    assert classify.extract_language("Pokémon – Display – Chaos Ascendant – ME04 – "
                                     "en français") == "fr"
    assert classify.extract_language("Collection Premium- Pouvoirs en Evolution") is None


def test_ko_is_a_language_tag_only_as_a_whole_token(index):
    """"K.O." is a Pokémon *name* ("Collection K.O. Évoli"), and it is only the
    dots that tell it apart from play-in's Korean tag. Matching whole tokens is
    what keeps 3 French coffrets out of the Korean bucket."""
    assert classify.extract_language("Booster Mega Storm Emeralda M6 - Pokémon KO") == "kr"
    assert classify.extract_language(
        "30e Anniversaire - Collection K.O. Évoli - Pokémon - FR") == "fr"
    assert classify.extract_language("Collection K.O. Évoli - 30e Anniversaire") is None


def test_the_french_preposition_de_is_not_german(index):
    """"DE" appears 86 times in the corpus, every one of them French."""
    assert classify.extract_language("BOOSTER BLISTER CLASH DES REBELLES – EB2 – "
                                     "FRANCAIS 2020 POKEMON") == "fr"
    assert classify.extract_language("[ANG] Booster de 12 cartes OP-18 - "
                                     "One Piece Card Game") == "en"


def test_the_category_supplies_a_language_the_title_omits(index):
    result = _classify(index, "Display Méga Évolution", category="Pokémon Français")
    assert result.language == "fr"


def test_the_title_beats_the_category(index):
    result = _classify(
        index,
        "Pokémon – SV7 Stella Miracle – Booster à l'unité JAP",
        category="Pokémon Français",
    )
    assert result.language == "jp"


# --- registry hygiene ------------------------------------------------------

def test_a_code_belonging_to_the_other_game_is_not_borrowed(index):
    """The code index is per game, and this is the property that buys: One Piece
    owns OP14, so a Pokémon product must not come back holding it. Today the two
    indexes only *overlap* on EB01-EB06, where both map to the same canonical
    string — so the scoping is invisible until one of them grows a token the
    other already owns, which is exactly what it is here to stop."""
    op = normalize("One Piece OP-14 Pack de 24 Boosters sleeve Version française")
    assert classify.extract_set(op, "one_piece", index) == ("OP14", classify.HIGH)
    assert classify.extract_set(op, "pokemon", index) == (None, classify.LOW)
    assert "OP14" not in index.codes["pokemon"]
    # The crossover title resolves to the Extra Booster, and only for its game.
    crossover = normalize("Display One Piece OP14-EB04 - ENG")
    assert classify.extract_set(crossover, "one_piece", index) == ("EB04", classify.HIGH)


def test_a_set_name_matches_across_missing_punctuation(index):
    r"""``_alias_pattern`` joins its tokens with ``\W*``, not ``\W+``, because
    ``filters.normalize`` turns "L'Héritage" into "lheritage" — the tokens end up
    glued with nothing between them. Five real attributions ride on this, and
    every glued match in the 11,236-title corpus is a legitimate apostrophe or
    hyphen, never two unrelated words running together."""
    for title in (
        "One Piece – Boîte de 24 boosters français – L’Héritage du Maître",
        "One Piece Card Game - L'Heritage du Maitre - OP-12 - Display FR",
    ):
        assert _classify(index, title, game="one_piece").set_code == "OP12"
    assert _classify(
        index, "One Piece The Card Game - Adventure on Kami’s Island - Japanese Booster",
        game="one_piece",
    ).set_code == "OP15"


def test_a_title_naming_two_sets_is_attributed_to_neither(index):
    """50 real titles name two sets side by side. Picking the alphabetically
    luckier one would merge a joint product into a real set's price board, so
    the ambiguity is answered with NULL — under-attribution is a singleton in
    the review queue, over-attribution is a wrong price comparison."""
    both = _classify(index, "Pokémon – Coffret Poster Foudre Noire & Flamme Blanche")
    assert (both.set_code, both.confidence) == (None, classify.LOW)
    # ...but a name *nested* inside the winning one is not a second set: the
    # longest-name-first ordering already resolved it.
    nested = _classify(
        index, "One Piece - Carton de 20 Boosters Blister - PRB02 \"The Best Vol.2\" - FR",
        game="one_piece",
    )
    assert nested.set_code == "PRB02"


def test_the_registry_loads_and_is_game_scoped(index):
    assert index.codes["pokemon"]["EB12"] == "EB12"
    assert index.codes["one_piece"]["EB02"] == "EB02"
    assert ("pokemon", "ME05") in index.entries
    # Both games claim EB01, and they are different sets.
    assert index.entries[("pokemon", "EB01")]["year"] == 2020
    assert index.entries[("one_piece", "EB01")]["year"] == 2024


def test_registry_names_are_stored_pre_normalised():
    """``data/sets.json`` is matched against accent-stripped text, so the file
    holds the normalised form. A stray accent would silently never match."""
    from scraper.filters import normalize

    registry = classify.load_registry(config.SETS_REGISTRY_PATH)
    for entry in registry.entries.values():
        for names in entry["names"].values():
            for name in names:
                assert name == normalize(name), entry["code"]


def test_no_code_spelling_is_claimed_by_two_sets_of_one_game():
    import json

    with open(config.SETS_REGISTRY_PATH, encoding="utf-8") as handle:
        payload = json.load(handle)
    seen: dict[tuple[str, str], str] = {}
    for entry in payload["sets"]:
        spellings = [entry["code"], *entry["code_aliases"]]
        for family in entry["regional_codes"].values():
            spellings.extend(family)
        for spelling in spellings:
            key = (entry["game"], classify._normalise_registry_code(spelling))
            assert key not in seen, f"{spelling} claimed by {seen.get(key)} and {entry['code']}"
            seen[key] = entry["code"]


# --- the database side: migration, recording, reclassify -------------------

V1_NAME = "Pokémon - Display de 36 Boosters ME5 - Nuit Noire [FR]"


def _v1_database(tmp_path, monkeypatch):
    """A populated schema-v1 database, its schema built by ``history.connect``.

    The *schema* is the shipped v1 ladder, run through the real ``connect`` with
    the version pinned back — not a hand-rolled CREATE TABLE that could drift
    from what the fleet's databases actually contain. The row then goes in with
    an explicit v1-shaped INSERT, because ``record_run`` is Phase 2 code and
    reads ``classifier_version``: in production it can never meet a v1 database
    (``connect`` migrates first), so making it tolerate one would be dead code
    guarding a state that does not occur.
    """
    path = tmp_path / "history.db"
    monkeypatch.setattr(history, "SCHEMA_VERSION", 1)
    monkeypatch.setattr(history, "_MIGRATIONS", history._MIGRATIONS[:1])
    with history.connect(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 1
        conn.execute(
            "INSERT INTO products (site, site_product_id, name, url, game, "
            "category, first_seen_at, last_seen_at) VALUES (?,?,?,?,?,?,?,?)",
            ("stub", "42", V1_NAME, "http://stub/42", "pokemon", "", "t", "t"),
        )
        conn.execute(
            "INSERT INTO observations (product_id, observed_at, price_raw, "
            "price_amount, price_currency, price_eur, availability) "
            "VALUES (1, 't', ?, 149.9, 'EUR', 149.9, 'in_stock')",
            ("149,90 €",),
        )
    monkeypatch.undo()
    return path


def _rows(path):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute("SELECT * FROM products ORDER BY id").fetchall()
    finally:
        conn.close()


def test_migration_two_applies_to_a_populated_v1_database(tmp_path, monkeypatch):
    path = _v1_database(tmp_path, monkeypatch)

    with history.connect(path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        columns = {row[1] for row in conn.execute("PRAGMA table_info(products)")}

    assert version == history.SCHEMA_VERSION
    assert {"set_code", "product_type", "cls_language", "pack_count_est", "is_lot",
            "confidence", "classifier_version", "set_code_override",
            "product_type_override", "language_override"} <= columns
    # The existing row survived, with its derived columns still empty — filling
    # them is --reclassify's job, not the migration's.
    rows = _rows(path)
    assert len(rows) == 1
    assert rows[0]["name"] == V1_NAME
    assert rows[0]["set_code"] is None

    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 1
    finally:
        conn.close()


def test_reclassify_fills_in_a_migrated_database(tmp_path, monkeypatch, index):
    path = _v1_database(tmp_path, monkeypatch)

    with history.connect(path) as conn:
        seen, updated = history.reclassify(conn, index, lines=None)
    assert (seen, updated) == (1, 1)

    row = _rows(path)[0]
    assert row["set_code"] == "ME05"
    assert row["product_type"] == "display"
    assert row["cls_language"] == "fr"
    assert row["pack_count_est"] == 36
    assert row["is_lot"] == 0
    assert row["confidence"] == classify.HIGH
    assert row["classifier_version"] == classify.CLASSIFIER_VERSION


def test_reclassify_is_idempotent(tmp_path, index):
    path = tmp_path / "history.db"
    products = [
        Product(id="1", name="Display OP16 - The Time of Battle - One Piece EN",
                url="http://stub/1", game=Game.ONE_PIECE),
        Product(id="2", name="Pokémon – Mini Tin Héros Transcendants",
                url="http://stub/2", game=Game.POKEMON),
    ]
    saved = {p.id: p.snapshot() for p in products}
    with history.connect(path) as conn:
        history.record_run(conn, "stub", products, saved, T0, RATES, index)
        first = history.reclassify(conn, index, lines=None)
        second = history.reclassify(conn, index, lines=None)
    # record_run already classified on insert, so even the first pass changes
    # nothing — and a second pass certainly must not.
    assert first == (2, 0)
    assert second == (2, 0)


def test_reclassify_never_destroys_curation(tmp_path, index):
    path = tmp_path / "history.db"
    product = Product(id="1", name="Lumiose City Mini Tins", url="http://stub/1",
                      game=Game.POKEMON)
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], {product.id: product.snapshot()},
                           T0, RATES, index)
        # Phase 5 will write these; here we stand in for the human.
        conn.execute(
            "UPDATE products SET set_code_override = ?, product_type_override = ?, "
            "language_override = ? WHERE id = 1",
            ("EV11", "tin", "en"),
        )
        history.reclassify(conn, index, lines=None)

    row = _rows(path)[0]
    assert (row["set_code_override"], row["product_type_override"],
            row["language_override"]) == ("EV11", "tin", "en")
    # The derived columns are still the classifier's own (wrong) answer...
    assert row["set_code"] is None
    # ...and the reader sees the human's.
    resolved = history.effective(row)
    assert (resolved.set_code, resolved.product_type, resolved.language) == \
        ("EV11", "tin", "en")


def test_record_run_classifies_on_insert(tmp_path, index):
    path = tmp_path / "history.db"
    product = Product(
        id="1", name="Display OP15-EB04 - EN", url="http://stub/1",
        game=Game.ONE_PIECE, availability=Availability.PREORDER,
    )
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], {product.id: product.snapshot()},
                           T0, RATES, index)
    row = _rows(path)[0]
    assert (row["set_code"], row["product_type"], row["cls_language"]) == \
        ("EB04", "display", "en")


def test_record_run_reclassifies_when_the_title_changes(tmp_path, index):
    path = tmp_path / "history.db"
    before = Product(id="1", name="Display OP16 - The Time of Battle - One Piece EN",
                     url="http://stub/1", game=Game.ONE_PIECE)
    after = Product(id="1", name="One Piece OP17 - The World’s Strongest Warriors : Booster EN",
                    url="http://stub/1", game=Game.ONE_PIECE)
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [before], {"1": before.snapshot()},
                           T0, RATES, index)
        assert _rows(path)[0]["set_code"] == "OP16"
        history.record_run(conn, "stub", [after], {"1": after.snapshot()},
                           T0, RATES, index)
    assert _rows(path)[0]["set_code"] == "OP17"


def test_the_classifier_version_is_pinned_to_a_literal():
    """A rule change only reaches recorded rows if this constant moves.

    ``record_run`` re-derives a row when its stored ``classifier_version`` is
    stale, so the bump *is* the migration: without it a fixed rule sits in the
    code while the 11k rows already in the database keep the old answer until
    each one's title happens to change. Every other assertion here compares
    against :data:`~scraper.classify.CLASSIFIER_VERSION` itself and so passes
    whatever its value, which means nothing else in the suite notices a rule
    change that forgot to bump it. Pinning the literal makes the bump a
    deliberate edit — update this number in the same commit as the rule.
    """
    assert classify.CLASSIFIER_VERSION == 8


def test_record_run_reclassifies_when_the_classifier_version_moves(
    tmp_path, index, monkeypatch
):
    path = tmp_path / "history.db"
    product = Product(id="1", name="Display OP16 - The Time of Battle - One Piece EN",
                      url="http://stub/1", game=Game.ONE_PIECE)
    saved = {"1": product.snapshot()}
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], saved, T0, RATES, index)
    assert _rows(path)[0]["classifier_version"] == classify.CLASSIFIER_VERSION

    monkeypatch.setattr(classify, "CLASSIFIER_VERSION", classify.CLASSIFIER_VERSION + 1)
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], saved, T0, RATES, index)
    assert _rows(path)[0]["classifier_version"] == classify.CLASSIFIER_VERSION


def test_record_run_without_a_registry_records_but_does_not_classify(tmp_path):
    """A box whose data/sets.json is missing still records prices."""
    path = tmp_path / "history.db"
    product = Product(id="1", name="Display OP16 - The Time of Battle - One Piece EN",
                      url="http://stub/1", game=Game.ONE_PIECE)
    with history.connect(path) as conn:
        products, observations = history.record_run(
            conn, "stub", [product], {"1": product.snapshot()}, T0, RATES
        )
    assert (products, observations) == (1, 1)
    assert _rows(path)[0]["set_code"] is None


# --- effective(): overrides, then the title, then the hint, then French -----

def _row(**fields):
    base = {
        "set_code": None, "product_type": None, "cls_language": None,
        "language": None, "set_code_override": None,
        "product_type_override": None, "language_override": None,
    }
    base.update(fields)
    return base


def test_effective_prefers_the_title_over_the_scraper_hint():
    resolved = history.effective(_row(cls_language="jp", language="fr"))
    assert (resolved.language, resolved.language_confidence) == ("jp", "high")


def test_effective_falls_back_to_the_scraper_hint():
    """Jap'On Demande lists Japanese product untagged; its language_hint is the
    only thing that says so."""
    resolved = history.effective(_row(language="jp"))
    assert (resolved.language, resolved.language_confidence) == ("jp", "medium")


def test_effective_defaults_to_french_at_low_confidence():
    """The default is an inference about French retailers, not an observation —
    which is exactly why it is not written into cls_language."""
    resolved = history.effective(_row())
    assert (resolved.language, resolved.language_confidence) == ("fr", "low")


def test_effective_lets_an_override_win_over_everything():
    resolved = history.effective(
        _row(cls_language="jp", language="jp", language_override="fr",
             set_code="EV10", set_code_override="EV10.5")
    )
    assert resolved.language == "fr"
    assert resolved.language_confidence == "high"
    assert resolved.set_code == "EV10.5"


def test_reclassify_never_names_an_override_column(tmp_path, index):
    """The guarantee stated as a property, not just a docstring: the UPDATE
    ``--reclassify`` runs cannot touch curation because it never mentions it."""
    assert set(history._DERIVED_COLUMNS).isdisjoint(history._OVERRIDE_COLUMNS)

    statements: list[str] = []
    path = tmp_path / "history.db"
    product = Product(id="1", name="Display OP16 - The Time of Battle - One Piece EN",
                      url="http://stub/1", game=Game.ONE_PIECE)
    with history.connect(path) as conn:
        history.record_run(conn, "stub", [product], {"1": product.snapshot()}, T0, RATES)
        conn.set_trace_callback(statements.append)
        history.reclassify(conn, index, lines=None)
        conn.set_trace_callback(None)

    written = " ".join(s for s in statements if s.lstrip().upper().startswith("UPDATE"))
    assert written
    for column in history._OVERRIDE_COLUMNS:
        assert column not in written


def test_migration_two_creates_the_override_columns(tmp_path, monkeypatch):
    path = _v1_database(tmp_path, monkeypatch)
    with history.connect(path) as conn:
        columns = {row[1] for row in conn.execute("PRAGMA table_info(products)")}
    assert set(history._OVERRIDE_COLUMNS) <= columns


def test_prb03_is_its_own_set_not_prb01(index):
    """A missing registry entry is not a NULL — it is a wrong answer.

    ``PRB03`` was absent, so "PRB-03 The Best Premium Booster" fell through to
    name matching and hit PRB01's alias "the best" at medium confidence. Type
    ``booster``, ``is_lot`` 0 and an observed ``jp`` all pass the canonical
    gate, so a PRB-03 booster was auto-grouped onto PRB01's price board — a
    wrong code producing a wrong price comparison, the one outcome the set
    index exists to avoid. The volumes must stay distinguishable in both
    directions: "the best" alone is still PRB01.
    """
    assert _classify(
        index,
        "One Piece TCG PRB-03 The Best Premium Booster Japanisch (JAP)",
        game="one_piece",
    ).set_code == "PRB03"
    assert _classify(
        index, "One Piece TCG PRB-01 The Best Premium Booster", game="one_piece"
    ).set_code == "PRB01"
    assert _classify(
        index, "One Piece The Best Vol. 2", game="one_piece"
    ).set_code == "PRB02"


# --- rule: a full booster box is a display ----------------------------------

# (title, game, expected type) - verbatim corpus titles.
BOOSTER_BOX_CASES = [
    # No count, or the game's full-display count: the display itself.
    ("Pokémon - Temporal Forces SV05 - Booster Box - EN", "pokemon", T.DISPLAY),
    ("Boite de 36 Boosters - Mega-Evolution : Nuit Noire [ME05][PBL] - Pokémon - FR",
     "pokemon", T.DISPLAY),
    ("Boite de 24 Boosters - OP16 : L'Heure de la Bataille Décisive - One Piece CG - OP-16 - FR",
     "one_piece", T.DISPLAY),
    ("Pokémon [Japonais] - Boîte de 30 Boosters - sv9a Heat Wave Arena", "pokemon", T.DISPLAY),
    ("Boite 20 boosters Premium The Best PRB02 (FR)", "one_piece", T.DISPLAY),
    ("Pokémon [CN] - Boîte de 15 Boosters - csv9C Starlight Crystal", "pokemon", T.DISPLAY),
    # Any other spelled-out count stays a booster box.
    ("Pokémon – Boîte de 18 boosters Clash des Rebelles", "pokemon", T.BOOSTER_BOX),
    ("Pokémon [Japonais] - Boîte de 10 Boosters - sv8a Terastal Festival ex",
     "pokemon", T.BOOSTER_BOX),
    ("Pokémon [Japonais] - Boîte de 20 Boosters - sv11b Black Bolt", "pokemon", T.BOOSTER_BOX),
    ("Pack de 24 Boosters Pokémon EV10 Rivalités Destinées Version française",
     "pokemon", T.BOOSTER_BOX),
    ("One Piece - Boîte de 10 Boosters - The Best - PRB01 - Japonais",
     "one_piece", T.BOOSTER_BOX),
    # 15 is a full display for Chinese Pokémon only: untagged and with no
    # Chinese-only set to imply the language, it stays a booster box…
    ("Pokémon – Boîte de 15 Boosters - Dark Crystal Blaze", "pokemon", T.BOOSTER_BOX),
    # 30 is a full display only in a JP/KR box, 20 only in a PRB one, and a
    # "lot de N boosters" is loose packs whatever N is.
    ("Lot de 30 boosters EV04 Pokemon Francais", "pokemon", T.BOOSTER_BOX),
    ("Boîte de 30 boosters EV04 Pokémon FR", "pokemon", T.BOOSTER_BOX),
    ("Pokémon – Boîte de 30 boosters japonais – SV8 – Superelectric Breaker",
     "pokemon", T.DISPLAY),
    ("One Piece OP-02 Boîte de 20 boosters FR", "one_piece", T.BOOSTER_BOX),
    ("Boite de 20 Boosters - PRB02 \"The Best\" Vol.2 - One Piece CG - FR",
     "one_piece", T.DISPLAY),
    # A retailer's own re-sleeving is not the manufacturer's display.
    ("Pack de 20 Boosters OP-02 Premium – Sous Sleeves Scellés", "one_piece", T.BOOSTER_BOX),
    # Several boxes together are not one display (and not a promotion).
    ("[ANG] LOT de 3 boîtes de 24 boosters OP-16 - One Piece TCG", "one_piece", T.BOOSTER_BOX),
    # A case of booster boxes is still a case: CASE outranks both.
    ("Case de 12 Booster Box ME05 Nuit Noire", "pokemon", T.CASE),
    # Other games' boxes are not ours to promote.
    ("Boîte de 36 Boosters Yu-Gi-Oh", "yugioh", T.BOOSTER_BOX),
]


@pytest.mark.parametrize("name, game, expected", BOOSTER_BOX_CASES)
def test_a_full_booster_box_is_a_display(index, name, game, expected):
    assert _classify(index, name, game=game).product_type is expected


def test_a_chinese_only_code_makes_a_15_booster_box_a_display(index):
    """…whereas its Chinese-only code (``CSV05C``, ``region: cn``) gives the
    untagged title its language, and 15 is then a full display. The two rules
    compose: the language comes first, the display size is read in it."""
    result = _classify(index, "Pokémon – Boîte de 15 Boosters -Dark Crystal Blaze csv5C")
    assert (result.set_code, result.language, result.product_type) == (
        "CSV05C", "cn", classify.ProductType.DISPLAY)


def test_a_promoted_box_gets_the_displays_pack_count(index):
    assert _classify(index, "Pokémon - Temporal Forces SV05 - Booster Box - EN").pack_count == 36


# --- rule: a region-only set implies its language ---------------------------

def _region_index(tmp_path):
    import json

    path = tmp_path / "sets.json"
    path.write_text(json.dumps({"version": 1, "sets": [
        {"game": "pokemon", "code": "EV99", "code_aliases": [],
         "regional_codes": {"jp": ["SV99A"], "kr": ["S99A"]},
         "names": {"en": ["shared expansion"], "fr": ["extension partagee"]}, "year": 2026},
        {"game": "pokemon", "code": "M99", "code_aliases": [], "region": "jp",
         "regional_codes": {}, "names": {"en": ["mega oddity"]}, "year": 2026},
        {"game": "pokemon", "code": "EV98", "code_aliases": ["SV98"],
         "regional_codes": {}, "names": {"fr": ["extension intl"]}, "year": 2026},
    ]}), encoding="utf-8")
    return classify.load_registry(path)


@pytest.mark.parametrize("region", ["JP", "ja", "fr", ""])
def test_a_region_outside_the_known_families_is_refused_at_load(tmp_path, region):
    """The value becomes a stored language, so a typo must not load. An empty
    value is the absence of a region, not a typo, and loads."""
    import json

    path = tmp_path / "sets.json"
    path.write_text(json.dumps({"version": 1, "sets": [
        {"game": "pokemon", "code": "M99", "code_aliases": [], "region": region,
         "regional_codes": {}, "names": {}, "year": 2026},
    ]}), encoding="utf-8")
    if not region:
        classify.load_registry(path)
        return
    with pytest.raises(ValueError, match="region"):
        classify.load_registry(path)


REGION_CASES = [
    # An untagged title reached through a regional spelling is that language.
    ("Pokémon - Boite de 30 Boosters - SV99A Display", "jp"),
    # An explicit tag always wins: Korean shops reuse JP codes and say so.
    ("Pokémon [KO] - Boîte de 30 Boosters - SV99A Display", "kr"),
    ("Pokémon [Coréen] - SV99A Display", "kr"),
    ("Pokémon [Français] - SV99A Display", "fr"),
    # The KR spelling implies Korean.
    ("Pokémon - Display - S99A", "kr"),
    # A set that only exists in one region implies it through any route.
    ("Pokémon - Display - M99", "jp"),
    ("Pokémon - Display - Mega Oddity", "jp"),
    # An international code, alias or name implies nothing.
    ("Pokémon - Display - EV98", None),
    ("Pokémon - Display - SV98", None),
    ("Pokémon - Display - Extension Intl", None),
    # A dual-printed title carries the international code beside the regional
    # one (French shops write "[SV3][EV03]"): not evidence of the JP printing.
    ("Pokémon - Display - [SV99A][EV99]", None),
]


@pytest.mark.parametrize("name, expected", REGION_CASES)
def test_a_region_only_set_implies_its_language(tmp_path, name, expected):
    assert _classify(_region_index(tmp_path), name).language == expected


def test_the_real_registrys_regional_spelling_implies_the_language(index):
    """SV11W is Japanese Pokémon (White Flare); "KO" still beats it."""
    assert _classify(index, "Pokémon - SV11W - White Flare - Booster").language == "jp"
    assert _classify(index, "Pokémon KO - SV11W - White Flare - Booster").language == "kr"
    assert _classify(index, "Pokémon - Display - Flamme Blanche EV10.5W").language is None


# --- rule: MERCH ------------------------------------------------------------

MERCH_CASES = [
    # Head noun first, or no sealed word at all: merchandise.
    ("Poster Pikachu A2", T.MERCH),
    ("Pokémon Peluche Dracaufeu 30 cm", T.MERCH),
    ("Funko Pop - Pikachu (Silver)", T.MERCH),
    ("Figurine Pokémon Funism - Prime Figure : Pyroli", T.MERCH),
    ("Pokemon Mega Keychain Venusaur", T.MERCH),
    ("Re-Ment - Lot de 6 boîtes mystères - Pokémon Romantic Collection", T.MERCH),
    ("Puzzle Pokémon XXL - Portraits de Pokémon - 100 Pièces", T.MERCH),
    ("Mug One Piece Chibi", T.MERCH),
    ("Casquette Pokemon Ronflex", T.MERCH),
    ("Sac à dos Pokémon - LoungeFly - Pikachu & Evoli", T.MERCH),
    ("Pokémon Pin's - Arène de Skifford", T.MERCH),
    # A merch noun *after* a sealed type is a sealed product that mentions it.
    ("Coffret Poster Évolutions Prismatiques EV8.5", T.POSTER_COLLECTION),
    ("Coffret Collection Classeur - Foudre Noire [SV10.5 - EV10.5]", T.COFFRET),
    ("Display Pokémon ME05 + Peluche Pikachu", T.DISPLAY),
    # "Poster Collection" / "Collection Poster" is a sealed box, not a poster.
    ("Pokémon ! Collection Poster Premium ME02.5 Héros Transcendants Méga Gardevoir "
     "Français !", T.POSTER_COLLECTION),
    ("Ascended Heroes - Poster Collection - SPANISH", T.POSTER_COLLECTION),
    # French word order puts a qualifier and a preposition in between.
    ("Collection Premium avec Figurine Mega Dracaufeu ex", T.PREMIUM_COLLECTION),
    # A spelled-out booster count marks a product that holds boosters.
    ("Tech Sticker 3 Boosters Foudre Noire", T.BOOSTER),
    # Card-play accessories keep their own type.
    ("Pokémon Portfolio 9-Poches Illustré", T.ACCESSORY),
    ("Ultra Pro – 65 Sleeves Pikachu", T.ACCESSORY),
    # A card number wins first, as for every other type.
    ("Peluche Pikachu 025/165", T.SINGLE),
]


@pytest.mark.parametrize("name, expected", MERCH_CASES)
def test_merch_is_a_head_noun_not_a_substring(index, name, expected):
    assert _classify(index, name).product_type is expected


def test_merch_never_groups():
    assert T.MERCH.value in history._UNGROUPABLE_TYPES
    assert T.MERCH.value in history._LINE_UNGROUPABLE_TYPES
    assert history.canonical_key({
        "game": "pokemon", "set_code": "EV10", "product_type": "merch",
        "cls_language": "fr", "language": "", "is_lot": 0,
    }) is None


# --- rule: the coffret family (classifier v8) -------------------------------
#
# "Coffret" is French for "box", so it used to be the one type for a whole
# gift-box shelf. These are the kinds that are a recognisable SKU kind; each
# title is verbatim from the live catalogue unless noted.

COFFRET_KIND_CASES = [
    # POKEBOX, in every spelling.
    ("Pokémon Pokébox Choc Paradoxe Lot x2 FR", T.POKEBOX),
    ("[SCELLE] Pokebox Flamigator [FR]", T.POKEBOX),
    ("Pokémon – Pokébox – Méga Dracolosse ex – 2026 – en français", T.POKEBOX),
    ("Pokémon - Poke Box Mewtwo - FR", T.POKEBOX),
    # ...but a mini tin or a tin-shaped one is not a Pokébox: it stays the
    # residual, exactly as before, so no TIN board gains them.
    ("Mini Pokébox | Scellé Pokémon Pokemon", T.COFFRET),
    ("Mini Tin Pokebox - Pouvoirs de Kanto - Reprint 2022 - FR - Pokémon", T.COFFRET),
    ("Pokebox V Strikers Tin Pingoleon V Version anglaise V1", T.COFFRET),
    # PREMIUM_COLLECTION, in the word orders shops use.
    ("[SCELLE] Coffret Premium Mega Amphinobi [FR]", T.PREMIUM_COLLECTION),
    ("Pokémon - Coffret Collection Premium EV04.5 Destinées de Paldea : Miascarade ex",
     T.PREMIUM_COLLECTION),
    ("Pokémon – Cofrfet Mega Zygarde ex Premium Collection (FR)", T.PREMIUM_COLLECTION),
    ("Pokémon Coffret Premium Méga-Zygarde EX", T.PREMIUM_COLLECTION),
    ("Coffret Collection Avec Figurine - Mega Lucario Ex - Pokémon - FR",
     T.PREMIUM_COLLECTION),
    ("Pokémon : Coffret Super Premium Collection EV8.5 - 2025 - Français",
     T.PREMIUM_COLLECTION),
    # An *Ultra* Premium Collection is UPC and stays one.
    ("Coffret Collection Ultra-Premium Amphinobi Ex - Pokémon FR", T.UPC),
    # One Piece's Premium Card Collection is a product line, not this kind: its
    # "box plus accessories" listing must stay an accessory.
    ("Premium Card Collection - Uta ENG + 1 Card case + 70 sleeves", T.ACCESSORY),
    # POSTER_COLLECTION beats the "Premium" in its own name.
    ("Pokémon - Coffret Collection Poster Premium Héros Transcendants - Méga-Lucario",
     T.POSTER_COLLECTION),
    ("Coffret Poster 30e Anniversaire", T.POSTER_COLLECTION),
    # PIN_COLLECTION.
    ("[LIMITE 2] Coffret Pin's deluxe  - ME2.5 Héros Transcendants", T.PIN_COLLECTION),
    ("Coffret Pokémon Collection avec Pin's - Tokorico", T.PIN_COLLECTION),
    # ILLUSTRATION_COLLECTION - the Pokémon and One Piece boxes are one kind.
    ("Coffret Pokémon Collection Illustration Premiers Partenaires Série 3 – Français",
     T.ILLUSTRATION_COLLECTION),
    ("Coffret Illustration | One Piece | Vol.7 | 🇬🇧 | One Piece Coffret",
     T.ILLUSTRATION_COLLECTION),
    ("One Piece - Illustration Box Vol.3", T.ILLUSTRATION_COLLECTION),
    # A mini tin that says "illustration" is a tin, not a collection.
    ("MINI TIN BOX ILLUSTRATION ALÉATOIRE - EV04.5 Ecarlate et Violet", T.TIN),
    # EX_BOX: the standard character coffret.
    ("Coffret Mewtwo EX", T.EX_BOX),
    ("Pokémon - Coffret 4 Boosters - Tag-Tag EX - FR", T.EX_BOX),
    ("Coffret Pikachu V-MAX Zénith Suprême", T.EX_BOX),
    # ...not a suitcase, an advent calendar or a Chinese gift box.
    ("Coffret de collection - Valisette Gardevoir & Lucario EX - Méga-évolution",
     T.COFFRET),
    ("Coffret Pyroli Vmax Gift Box Chinois", T.COFFRET),
    # What stays the residual: no kind is confidently named.
    ("Pokémon - Coffret - Académie de Combat - FR", T.COFFRET),
    ("Coffret Classeur Pokémon EV10.5 Foudre Noire - Français - Scellé", T.COFFRET),
]


@pytest.mark.parametrize("name, expected", COFFRET_KIND_CASES)
def test_the_coffret_family_splits_by_kind(index, name, expected):
    assert _classify(index, name).product_type is expected


PRECEDENCE_OVER_THE_FAMILY = [
    # An ETB is natively a "Coffret Dresseur d'Élite" and beats every kind.
    ("Pokémon - Coffret Dresseur d'Élite Premium ex - ME02.5", T.ETB),
    # A case of Pokébox is a carton, not a Pokébox.
    ("Carton de 6 Pokébox Méga Dracolosse ex - FR", T.CASE),
    ("Carton de 6 Coffret Poster Premium ME02.5", T.CASE),
    # Packaging types above the family keep their titles.
    ("Tripack Collection Illustration Premiers Partenaires Série 1 - FR", T.TRIPACK),
]


@pytest.mark.parametrize("name, expected", PRECEDENCE_OVER_THE_FAMILY)
def test_the_family_sits_below_the_packaging_types(index, name, expected):
    assert _classify(index, name).product_type is expected


def test_a_lot_of_boxes_is_still_a_lot_whatever_the_kinds(index):
    # A display plus a box is two products, whichever kind the box is...
    assert _classify(index, "Display ME01 + Coffret premium Méga-Florizarre").is_lot
    assert _classify(index, "Lot de 2 Pokébox Légendes Tranchantes – Zacian-ex").is_lot
    # ...while one box's own words never make a lot of it.
    assert not _classify(index, "Coffret Collection Premium Poster ME02.5").is_lot
    assert not _classify(index, "Pokémon - Coffret Collection Pin's Deluxe").is_lot


def test_no_kind_of_the_family_groups_on_the_set_route():
    """The verdict, written down (see history.py): every kind has several SKUs
    per set — even poster_collection, whose spread passed but whose two ME02.5
    characters are priced differently — so only the line route groups them."""
    for kind in classify.COFFRET_FAMILY:
        grouped = history.canonical_key({
            "game": "pokemon", "set_code": "ME02.5", "product_type": kind.value,
            "cls_language": "fr", "language": "", "is_lot": 0,
        })
        assert grouped is None, kind
        # The line route admits every one of them, as it admitted "coffret".
        assert kind.value not in history._LINE_UNGROUPABLE_TYPES


@pytest.mark.parametrize("name, game, expected", [
    # A card rarity is not the box kind.
    ("Pokémon [Chinois] - Coffret - Illustration Rare Metal Deck Box Set", "pokemon", T.COFFRET),
    # A binder coffret is not an ex box, whatever mechanic it names.
    ("Pokémon – Coffret classeur Aquali VMAX – Chinois", "pokemon", T.COFFRET),
    # One SKU, two word orders, one kind.
    ("Pokémon - Coffret figurine Méga Lucario EX", "pokemon", T.PREMIUM_COLLECTION),
    ("Coffret Collection Avec Figurine - Mega Lucario Ex", "pokemon", T.PREMIUM_COLLECTION),
    # One Piece's Premium Card Collection is a line, never this kind.
    ("One Piece CG - Coffret - Premium Card Collection - Best Selection Vol.1 - EN",
     "one_piece", T.COFFRET),
    ("COLLECTION PREMIUM UTA", "one_piece", T.COFFRET),
    # The family's own earliest word decides whether an accessory leads.
    ("Pokémon – Pack – 1 Coffret Classeur 30 ans + 1 Pokébox Méga-Dracaufeu", "pokemon",
     T.POKEBOX),
])
def test_review_fixes_on_the_coffret_kinds(index, name, game, expected):
    assert _classify(index, name, game=game).product_type is expected


def test_the_coffret_kinds_do_not_become_noise_words():
    """``discovery.NOISE`` is built from ProductType: "premium" or "illustration"
    in it would make "Illustration Box" / "Premium Card Collection" unminable."""
    from web import discovery

    for word in ("illustration", "premium", "pin", "ex", "poster", "pokebox"):
        assert word not in discovery.NOISE, word
