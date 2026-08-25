"""Product lines: what the second registry recognises, and what it refuses.

Every title here is **verbatim from the live catalogue** — same rule as
``tests/test_classify.py``. The refusals are the important half: a line that
fails to match costs a human one click in the review queue, while a line that
matches the wrong thing prices a 12 € tripack against a 40 € coffret and nobody
ever sees it.
"""

from __future__ import annotations

import json

import pytest

import config
from scraper import products


@pytest.fixture(scope="module")
def index():
    """The real, git-tracked registry — the thing the fleet actually runs on."""
    return products.load_registry(config.PRODUCTS_REGISTRY_PATH)


def key(index, name, game="one_piece"):
    match = products.identify({"name": name, "game": game}, index)
    return match.key if match else None


# --- the same volume, however a shop spells it --------------------------------


@pytest.mark.parametrize("name", [
    # The four notations the catalogue uses for one number, plus the code form.
    "One Piece Card Game ! Illustration Box [IB-05] - Version Anglaise",
    "One Piece – ILLUSTRATION BOX IB-05 - EN",
    "[LIMITE 1] One Piece CG - IB05 Illustration Box - [EN]",
    "Coffret Illustration | One Piece | Vol.5 | 🇬🇧",
    "One Piece Illustration Box 05 (EN)",
    "One Piece : Illustration Box 05 EN",
])
def test_every_spelling_of_volume_five_gives_one_key(index, name):
    assert key(index, name) == "OP-ILLUSTRATION-BOX#05"


def test_a_zero_padded_and_an_unpadded_volume_are_the_same_product(index):
    """``Vol.05`` / ``VOL5`` / ``Vol. 5`` / ``IB-05`` must not be four groups."""
    keys = {
        key(index, f"One Piece Illustration Box {spelling} EN")
        for spelling in ("Vol.05", "VOL5", "Vol. 5", "Volume 5", "IB-05")
    }
    assert keys == {"OP-ILLUSTRATION-BOX#05"}


def test_a_variant_and_an_ordinal_compose(index):
    """``Live Action Edition Vol.2`` is not ``Live Action Edition``.

    And the volume-less title is not a *third* answer either: this variant
    declares ``"ordinal": "required"``, so a listing that never states the volume
    has not named the product and stays a singleton. Answering
    ``…#live-action-edition`` instead would put japondemande's "Netflix Live
    Action Set" and its "…Set Vol.02" in two groups that are one product — the
    split that made ``"optional"`` a value this registry no longer has.
    """
    plain = key(
        index, "One Piece Card Game - Premium Card Collection - Live Action Edition - EN"
    )
    second = key(
        index,
        "[PRECOMMANDE] One Piece CG - Premium Card Collection - "
        "Live Action Edition Vol.2 Baroque Works [EN]",
    )
    assert plain is None
    assert second == "OP-PREMIUM-CARD-COLLECTION#live-action-edition#02"


# --- what must yield nothing --------------------------------------------------


def test_a_title_naming_three_volumes_yields_nothing(index):
    """displayz sells all three Premiers Partenaires coffrets as one listing."""
    assert key(
        index,
        "[Préco]TRIO Coffrets premier partenaires série 1 + série 2 + série 3 "
        "(first partner)",
        game="pokemon",
    ) is None


def test_a_title_naming_two_volumes_yields_nothing(index):
    """destocktcg's real "Lot Illustration Box Vol.5 & Vol.6" listing."""
    assert key(index, "One Piece CG - Lot Illustration Box Vol.5 & Vol.6 - EN") is None


def test_a_line_with_no_ordinal_yields_nothing(index):
    """outpost genuinely does not say which Best Selection this is.

    Guessing would put a 30 € Vol.1 in the same group as a 90 € Vol.6.
    """
    assert key(
        index, "One Piece Card Game - Premium Card Collection - Best Selection - EN"
    ) is None
    assert key(
        index, "Pokémon Coffret 30 Ans Collection Illustration Premiers Partenaires "
               "FR Préco",
        game="pokemon",
    ) is None


def test_a_line_with_an_ordinal_but_no_variant_yields_nothing(index):
    """"Premium Card Collection VOL5" is *probably* Best Selection. Probably."""
    assert key(index, "One Piece Card Game Premium Card Collection VOL5") is None
    assert key(index, "One Piece - Premium Card Collection - Vol 6") is None


def test_two_variants_named_disjointly_yield_nothing(index):
    """poke_geek's Uta listing also says "Film Red" — it is one or the other."""
    assert key(
        index,
        "Premium Card Collection Uta – One Piece Film Red – Édition Limitée – Japonais",
    ) is None


def test_a_nested_variant_alias_is_not_a_conflict(index):
    """"live action" sits inside "live action edition"; longest-first wins.

    Carries a volume because the variant requires one — the point here is that
    two overlapping aliases are one subject and not two, which is a different
    question from whether the title states the volume.
    """
    assert key(
        index, "One Piece – Premium Card Collection – Live Action Edition Vol.1"
    ) == "OP-PREMIUM-CARD-COLLECTION#live-action-edition#01"


def test_a_line_never_matches_the_other_game(index):
    """"Coffret Illustration" is One Piece's box and Pokémon's Amphinobi tin."""
    pokemon_title = "Coffret Illustration Amphinobi Fable Nébuleuse EV6.5 - Pokémon FR"
    assert key(index, pokemon_title, game="pokemon") is None
    assert key(index, "Coffret Illustration | One Piece | Vol.3 | 🇬🇧") == (
        "OP-ILLUSTRATION-BOX#03"
    )
    # ...and the Pokémon line is unreachable from a One Piece title.
    assert key(
        index, "Collection Illustration Premiers Partenaires - Série 2"
    ) is None


def test_an_unknown_game_matches_nothing(index):
    """kyzuna files these under no game at all, and the title alone would match.

    Deliberately a title the Pokémon line *does* recognise, so the assertion is
    about the game scoping and not about the alias.
    """
    title = "Coffret Collection illustration premiers partenaires - Série 1"
    assert key(index, title, game="pokemon") == "PKM-FIRST-PARTNER-ILLUSTRATION#01"
    assert key(index, title, game="other") is None
    assert key(index, title, game=None) is None


def test_a_count_of_the_contents_is_not_a_volume(index):
    """"Illustration Box [IB-03] 4 Boosters" holds four boosters, not volume 4."""
    assert key(
        index, "Illustration Box [IB-03] 4 Boosters + 2 cartes promos ENG"
    ) == "OP-ILLUSTRATION-BOX#03"


def test_the_bare_ordinal_form_is_opt_in(index):
    """The Pokémon line does not declare it, so a trailing number is not a série."""
    assert key(
        index, "Collection Illustration Premiers Partenaires 3 boosters",
        game="pokemon",
    ) is None


# --- the registry itself ------------------------------------------------------


def test_a_short_alias_is_refused_at_load_time(tmp_path):
    """"uta" is three characters; as a token it fires from unrelated titles.

    Loud at load rather than silent at match: the same floor
    (:func:`scraper.classify._alias_is_safe`) that refuses "151" in
    ``data/sets.json``.
    """
    path = tmp_path / "products.json"
    path.write_text(json.dumps({"lines": [{
        "id": "X", "game": "one_piece", "display_name": "X", "aliases": ["uta"],
        "ordinal": "none", "variant": "none", "variants": [],
    }]}), encoding="utf-8")
    with pytest.raises(products.RegistryError, match="too short"):
        products.load_registry(path)


def test_a_variant_required_line_must_declare_variants(tmp_path):
    path = tmp_path / "products.json"
    path.write_text(json.dumps({"lines": [{
        "id": "X", "game": "one_piece", "display_name": "X",
        "aliases": ["some product line"],
        "ordinal": "none", "variant": "required", "variants": [],
    }]}), encoding="utf-8")
    with pytest.raises(products.RegistryError):
        products.load_registry(path)


def test_a_duplicate_line_id_is_refused(tmp_path):
    path = tmp_path / "products.json"
    entry = {
        "id": "X", "game": "one_piece", "display_name": "X",
        "aliases": ["some product line"],
        "ordinal": "none", "variant": "none", "variants": [],
    }
    path.write_text(json.dumps({"lines": [entry, dict(entry)]}), encoding="utf-8")
    with pytest.raises(products.RegistryError, match="duplicate"):
        products.load_registry(path)


def test_the_shipped_registry_loads_and_every_line_is_reachable(index):
    """A line nobody can match is dead weight in a file edited by hand."""
    reachable = {
        line.id for pairs in index.aliases.values() for line, _ in pairs
    }
    assert reachable == set(index.lines)
    assert {line.game for line in index.lines.values()} <= {"pokemon", "one_piece"}


def test_describe_reads_a_key_back(index):
    assert products.describe("OP-ILLUSTRATION-BOX#07", index) == "Illustration Box vol. 7"
    assert products.describe(
        "OP-PREMIUM-CARD-COLLECTION#live-action-edition#02", index
    ) == "Premium Card Collection Live Action Edition vol. 2"
    assert products.describe("OP-PREMIUM-CARD-COLLECTION#uta-set", index) == (
        "Premium Card Collection Uta Set"
    )
    # A key naming a line the registry no longer carries is unreadable, not a
    # crash — the caller prints the key itself.
    assert products.describe("GONE#01", index) is None
    assert products.describe(None, index) is None
    assert products.describe("OP-ILLUSTRATION-BOX#07", None) is None


def test_every_key_round_trips_through_describe(index):
    """``build_key`` and ``describe`` are each other's inverse on the ids."""
    for line in index.lines.values():
        for variant_id in [None, *line.variants]:
            built = products.build_key(line.id, variant_id, 3)
            assert products.describe(built, index)


# --- the alias that ends latest, not the one that is longest ------------------


def test_a_longer_alias_that_ends_earlier_does_not_hide_the_volume(index):
    """"coffret illustration" is longer than "illustration box" and ends sooner.

    A bare volume number is only read immediately after the line's name, so the
    anchor has to be where the line *stops being named* — the latest of its
    aliases' ends — and not where the longest one happens to stop. Taking the
    winner's own end read "05" as part of a title it had not finished parsing
    and answered nothing at all, on a shape three shops use.
    """
    assert key(index, "One Piece Coffret Illustration Box 05 (EN)") == (
        "OP-ILLUSTRATION-BOX#05"
    )
    # The same title without the redundant word already worked; both spellings
    # are the same product and must land on the same key.
    assert key(index, "One Piece Illustration Box 05 (EN)") == (
        "OP-ILLUSTRATION-BOX#05"
    )


def test_the_registry_declares_no_optional_ordinal():
    """``"optional"`` is not a value this schema has, and the file must not use it.

    It reads like the tolerant setting and is the opposite: a volume that is in
    the key when a shop spells it out and absent when the next shop does not is
    one SKU in two groups. Guarded here as well as in the loader because the
    registry is edited by hand.
    """
    assert "optional" not in products.REQUIREMENTS
    raw = json.loads(config.PRODUCTS_REGISTRY_PATH.read_text(encoding="utf-8"))
    declared = set()
    for line in raw["lines"]:
        declared.add(line.get("ordinal"))
        for variant in line.get("variants", ()):
            declared.add(variant.get("ordinal"))
    assert declared <= set(products.REQUIREMENTS)
