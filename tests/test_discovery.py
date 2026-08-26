"""The discovery board: which product lines the registry is still missing.

Two halves, like ``tests/test_web_admin.py``. The *mining rules* are tested
against :mod:`web.discovery` directly — they are rules about wording, and an
HTTP client between them and the assertion only makes the failure harder to
read. The *screens* and the *file writes* are then tested through ``TestClient``
and :mod:`web.products_editor`, for the things only those layers can get wrong.

Every title here is verbatim from the live catalogue, same rule as
``tests/test_classify.py`` and ``tests/test_products.py``: this module exists to
find real products in real shop wording, and a fixture written to suit the
algorithm proves only that the algorithm agrees with itself.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from bs4 import BeautifulSoup
from fastapi.testclient import TestClient

from scraper import classify, history, products
from web import admin, discovery, products_editor
from web.app import create_app

NOW = datetime(2026, 8, 25, 12, 0, tzinfo=timezone.utc)


def iso(hours=0):
    return (NOW + timedelta(hours=hours)).isoformat()


# --- fixtures -----------------------------------------------------------------


def add(conn, site, name, *, game="one_piece", product_type="coffret",
        set_code=None, product_key=None, canonical_id=None, seen=0):
    """One ungrouped listing, written straight in.

    Deliberately *not* routed through ``record_run``: this suite is about which
    wording recurs, and going through the classifier would mean every fixture
    title also had to survive rules that have their own tests.
    """
    conn.execute(
        "INSERT INTO products (site, site_product_id, name, url, game, category, "
        "first_seen_at, last_seen_at, set_code, product_type, cls_language, "
        "is_lot, confidence, canonical_id, canonical_locked, product_key) "
        "VALUES (?, ?, ?, ?, ?, '', ?, ?, ?, ?, 'fr', 0, 'low', ?, 0, ?)",
        (site, f"{site}-{abs(hash(name)) % 10**8}", name,
         f"https://{site}.test/x", game, iso(-72), iso(seen), set_code,
         product_type, canonical_id, product_key),
    )
    return conn.execute("SELECT last_insert_rowid()").fetchone()[0]


#: Six shops' wording for one product — the Illustration Box shape, with the
#: volume written five different ways. Verbatim from the live catalogue.
TIN_PACK = [
    ("alpha", "One Piece TCG - Tin pack set vol.2 Anglais"),
    ("beta", "Tin Pack Set Vol.1 One Piece Card Game TS-01 - Français"),
    ("gamma", "One Piece CG - TS02 - Lot de 3 Tin Pack Set Vol.2 - EN"),
    ("delta", "One Piece Card Game - Tin Pack Set Vol. 1 - EN"),
    ("epsilon", "[PRECOMMANDE] One Piece - Tin Pack Set Volume 2"),
]


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "history.db"
    conn = history.connect(path)
    for site, name in TIN_PACK:
        add(conn, site, name)
    conn.commit()
    conn.close()
    return path


@pytest.fixture()
def conn(db):
    connection = sqlite3.connect(db)
    connection.row_factory = sqlite3.Row
    yield connection
    connection.close()


@pytest.fixture()
def registry(tmp_path):
    """An empty-but-valid product registry the editor can write into."""
    path = tmp_path / "products.json"
    path.write_text(
        json.dumps({"version": 1, "lines": []}, indent=2) + "\n", encoding="utf-8"
    )
    return path


@pytest.fixture()
def sets_registry(tmp_path):
    path = tmp_path / "sets.json"
    path.write_text(json.dumps({"version": 1, "sets": []}), encoding="utf-8")
    return path


@pytest.fixture()
def client(db, registry, sets_registry):
    app = create_app(
        SimpleNamespace(
            HISTORY_DB_PATH=db,
            SETS_REGISTRY_PATH=sets_registry,
            PRODUCTS_REGISTRY_PATH=registry,
        ),
        clock=lambda: NOW,
    )
    return TestClient(app, raise_server_exceptions=False)


def alias_of(found, alias):
    return next((c for c in found if c.alias == alias), None)


# --- the mining rules ---------------------------------------------------------


def test_five_shops_wording_becomes_one_candidate(conn):
    """The whole point: five shops, five spellings, one product."""
    found = discovery.candidates(conn)
    tin = alias_of(found, "tin pack set")
    assert tin is not None
    assert tin.n_shops == 5
    assert tin.n_listings == 5
    assert tin.game == "one_piece"


def test_the_volume_is_lifted_off_the_name(conn):
    """"tin pack set vol 1" and "…vol 2" are one line at two volumes.

    Two candidates here would be the same split ``"optional"`` ordinals caused
    in ``data/products.json``: one SKU answering two different price boards
    depending on which half a reader landed on. So they merge, and the volumes
    that were seen become the evidence that the ordinal belongs in the key.
    """
    found = discovery.candidates(conn)
    tin = alias_of(found, "tin pack set")
    assert tin.has_ordinal is True
    assert tin.ordinals == (1, 2)
    assert not any(c.alias.startswith("tin pack set vol") for c in found)


def test_the_volume_spelling_does_not_split_a_line(tmp_path):
    """"Vol.1", "Volume 3" and "Série 4" are one line, not three.

    A phrase is a *window* over the words, so a shop writing "Vol." and one
    writing "Volume" produce different windows and would never meet however
    plainly they name the same product. That is why the volume comes out of the
    title before the windowing rather than out of the phrase afterwards — and it
    costs nothing, since the volume never belongs in an alias.
    """
    path = tmp_path / "vol.db"
    conn = history.connect(path)
    for site, spelling in [("alpha", "Vol.1"), ("beta", "Vol.2"),
                           ("gamma", "Volume 3"), ("delta", "Serie 4")]:
        add(conn, site, f"One Piece Devil Fruits Collection {spelling} - FR")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        found = discovery.candidates(connection)
        assert len(found) == 1, [c.alias for c in found]
        assert found[0].alias == "devil fruits collection"
        assert found[0].n_shops == 4
        # And every spelling's number is recovered, because the volumes are read
        # back off the titles with the matcher's own regex rather than off the
        # phrase, which keeps only what fitted inside the window.
        assert found[0].ordinals == (1, 2, 3, 4)
    finally:
        connection.close()


def test_no_proposed_alias_ever_carries_a_volume_number(tmp_path):
    """An alias containing "vol 1" would only ever match volume 1.

    :func:`_trim` reaches a volume only at the *end* of a phrase, so a title
    carrying anything after the number — a code, a language, the shop's own
    suffix — leaves a window spanning it and the number is welded in. Live, that
    is what produced ``gem pack vol 1 cbb1c`` and ``gem pack vol 2 cbb2c`` as
    proposed aliases: seeded, each would be a "line" that matches exactly one
    volume and misses every other. Stripping the volume out of the title before
    the windowing is what reaches those.

    Note what this does *not* claim. These titles still fragment — into
    ``display gem pack cbb1c`` and ``…cbb2c`` — because the **code** differs per
    volume, and no amount of volume handling merges those. That is a human's
    call on the board, and the fix is to seed the line once with the shared name.
    What the stripping guarantees is narrower and is the part that must hold: no
    alias this board proposes carries a number that would pin it to one volume.
    """
    path = tmp_path / "interior.db"
    conn = history.connect(path)
    for volume, sites in ((1, "abc"), (2, "def")):
        for site in sites:
            add(conn, site,
                f"Pokémon Display Gem Pack Vol.{volume} CBB{volume}C - Chinois",
                game="pokemon", product_type="display")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        found = discovery.candidates(connection)
        assert found, "expected candidates"
        markers = {"vol", "vols", "volume", "volumes", "serie", "series", "part"}
        for candidate in found:
            words = set(candidate.alias.split())
            assert not (words & markers), candidate.alias
            assert not any(w.isdigit() for w in words), candidate.alias
        # The volumes are still recovered, off the titles rather than the alias.
        assert {o for c in found for o in c.ordinals} == {1, 2}
    finally:
        connection.close()


def test_a_bucket_smaller_than_its_phrases_reach_is_dropped(tmp_path):
    """Reaching three shops as a *phrase* is not reaching three shops as a *candidate*.

    Five shops here write "Grand Battle Deluxe", so that phrase clears the bar and
    the two shops with no longer wording vote for it. But the other three vote for
    something more specific, so the bucket left behind is two shops calling two
    different things by a generic name — which is the under-evidenced guess this
    board exists not to make. The final site count is over the rows that actually
    voted, and it is what drops 306 such buckets on the live catalogue.
    """
    path = tmp_path / "bucket.db"
    conn = history.connect(path)
    for site in ("alpha", "beta", "gamma"):
        add(conn, site, "One Piece Grand Battle Deluxe Collector Edition Speciale")
    add(conn, "delta", "One Piece Grand Battle Deluxe Poster Anniversaire")
    add(conn, "epsilon", "One Piece Grand Battle Deluxe Figurine Exclusive")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        found = discovery.candidates(connection)
        assert [c.alias for c in found] == ["grand battle deluxe collector edition"]
        assert found[0].n_shops == 3
    finally:
        connection.close()


def test_a_bucket_is_counted_in_shops_even_when_one_shop_repeats(tmp_path):
    """Two shops with two listings each are still two shops.

    The bucket left over when the specific wording wins is counted on distinct
    *sites*, not on rows — otherwise a shop that lists the same thing twice
    (a pre-order page and a restock page, which the live catalogue does) lifts a
    two-shop guess over the bar and puts "grand battle deluxe" on the board as
    if three retailers had agreed on it.
    """
    path = tmp_path / "repeat.db"
    conn = history.connect(path)
    for site in ("alpha", "beta", "gamma"):
        add(conn, site, "One Piece Grand Battle Deluxe Collector Edition Speciale")
    add(conn, "delta", "One Piece Grand Battle Deluxe Poster Anniversaire")
    add(conn, "delta", "One Piece Grand Battle Deluxe Poster Geant")
    add(conn, "epsilon", "One Piece Grand Battle Deluxe Figurine Exclusive")
    add(conn, "epsilon", "One Piece Grand Battle Deluxe Figurine Speciale")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        found = discovery.candidates(connection)
        assert [c.alias for c in found] == ["grand battle deluxe collector edition"]
    finally:
        connection.close()


def test_the_alias_is_chosen_on_its_trimmed_form(tmp_path):
    """Two windows of equal width can trim to different aliases.

    "one piece devil fruits collection" and "piece devil fruits collection
    deluxe" are both five words over the same title, and trim to three words and
    four. Ranking on raw width made that a coin flip decided by window position,
    and half the time it dropped a real word off the product's name.
    """
    path = tmp_path / "pick.db"
    conn = history.connect(path)
    for site in ("alpha", "beta", "gamma"):
        add(conn, site, "One Piece Devil Fruits Collection Deluxe")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        found = discovery.candidates(connection)
        assert [c.alias for c in found] == ["devil fruits collection deluxe"]
    finally:
        connection.close()


def test_a_candidate_is_the_longest_phrase_that_is_still_cross_shop(conn):
    """Each listing votes once, so one product cannot appear as five candidates.

    Ranking phrases directly returned "mega amphinobi", "amphinobi ex", "premium
    mega amphinobi" and two more for a single coffret. Here the shorter phrases
    that "tin pack set" contains must not also be candidates in their own right.
    """
    found = discovery.candidates(conn)
    aliases = {c.alias for c in found}
    assert "tin pack set" in aliases
    assert "tin pack" not in aliases
    assert "pack set" not in aliases


def test_the_project_vocabulary_is_not_a_candidate(conn):
    """A phrase has to carry two words the fleet does not already know.

    "one piece" reached 44 shops in the first sweep and "mini tin" 27 — a game
    and a *type*. Both would head the board for ever and neither names a
    product.
    """
    found = discovery.candidates(conn)
    aliases = {c.alias for c in found}
    assert "one piece" not in aliases
    assert "one piece card" not in aliases
    assert "card game" not in aliases


def test_one_shop_saying_it_four_times_is_not_a_candidate(tmp_path):
    """The unit is shops, not listings.

    A shop that lists the same product four times — a pre-order page, a restock
    page, two languages, all of which the live catalogue does — says nothing
    about whether anybody else calls it the same thing, and cross-shop agreement
    is the entire signal being mined.
    """
    path = tmp_path / "one.db"
    conn = history.connect(path)
    for n in range(4):
        add(conn, "alpha", f"One Piece Devil Fruits Collection Vol.{n} - FR")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        assert discovery.candidates(connection) == []
    finally:
        connection.close()


def test_a_grouped_listing_is_not_in_the_population(db, conn):
    """The board mines what no registry reaches, not the review queue.

    A queued row may be there for an untagged language and already have a set
    code; what is wanted here is narrower and is the definition of "nothing in
    either registry explains this".
    """
    before = alias_of(discovery.candidates(conn), "tin pack set").n_shops
    conn.execute(
        "UPDATE products SET set_code = 'OP01' WHERE site IN ('alpha', 'beta')"
    )
    conn.commit()
    after = alias_of(discovery.candidates(conn), "tin pack set")
    assert before == 5
    assert after.n_shops == 3


def test_a_listing_with_a_line_key_is_not_in_the_population(conn):
    """A line the registry already knows must not be proposed again."""
    conn.execute("UPDATE products SET product_key = 'OP-TIN-PACK-SET#01'")
    conn.commit()
    assert discovery.candidates(conn) == []


def test_singles_and_accessories_are_out_of_the_population(tmp_path):
    """Their most distinctive wording is a character or a brand, never a line.

    "monkey d luffy" (8 shops), "ultra pro" (10) and "pokemon trading card game
    classic" (7) were all top-20 candidates before this filter, and seeding any
    of them as a line would pull real sealed products into an accessory's group.
    """
    path = tmp_path / "acc.db"
    conn = history.connect(path)
    for site in ("alpha", "beta", "gamma", "delta"):
        add(conn, site, "Ultra Pro 65 Sleeves - Pokémon Shimmering Skyline",
            game="pokemon", product_type="accessory")
        add(conn, site, "Carte Gradée PSA 10 - Roronoa Zoro Pre-Release Winner",
            product_type="single")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        assert discovery.candidates(connection) == []
    finally:
        connection.close()


def test_a_candidate_never_crosses_games(tmp_path):
    """"coffret illustration" is One Piece's box and Pokémon's Amphinobi tin.

    The same game scoping :mod:`scraper.products` and :mod:`scraper.classify`
    both apply, for the same reason: only the game separates them. Identical
    wording in the two catalogues must therefore be *two* candidates of three
    shops each, never one of six.
    """
    path = tmp_path / "games.db"
    conn = history.connect(path)
    for site in ("alpha", "beta", "gamma"):
        add(conn, site, "Coffret Illustration Deluxe - One Piece")
        add(conn, site, "Coffret Illustration Deluxe - Pokémon", game="pokemon")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        found = discovery.candidates(connection)
        # The game's own name is trimmed off the alias; the shop's type word is
        # not, because "Tin Pack Set" proves a type word can be part of a name.
        # What is left is one candidate per game, each seeing only its own shops.
        pair = [c for c in found if c.alias == "coffret illustration deluxe"]
        assert {c.game for c in pair} == {"one_piece", "pokemon"}
        assert all(c.n_shops == 3 for c in pair)
    finally:
        connection.close()


def test_a_candidate_carrying_a_set_code_is_flagged_not_hidden(tmp_path):
    """"SV5K Wild Force" is a JP set, and belongs in the *other* registry.

    A real finding — the JP families are the known gap CLAUDE.md records — and
    real work, so hiding it would make the gap harder to find, not easier. But
    seeded here it would become a line whose key competes with the set route for
    the same listings, so it is flagged and the screen says where it belongs.

    The flag looks for a code-shaped token *anywhere* in the phrase rather than
    at its head: the shop's own type word routinely comes first, and this alias
    keeps it.
    """
    path = tmp_path / "sets.db"
    conn = history.connect(path)
    for site in ("alpha", "beta", "gamma"):
        add(conn, site, "Pokémon – Booster – SV5K « Wild Force » – JPN",
            game="pokemon", product_type="booster")
        add(conn, site, "One Piece Devil Fruits Collection Deluxe")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        found = discovery.candidates(connection)
        flagged = [c for c in found if c.looks_like_set]
        assert len(flagged) == 1, [c.alias for c in found]
        assert "sv5k" in flagged[0].alias
        # And a phrase with no code in it is not flagged, or the warning would
        # be on every card and mean nothing.
        assert alias_of(found, "devil fruits collection deluxe").looks_like_set is False
    finally:
        connection.close()


def test_candidates_are_ranked_by_shop_count(tmp_path):
    path = tmp_path / "rank.db"
    conn = history.connect(path)
    for site in ("a", "b", "c"):
        add(conn, site, "One Piece Devil Fruits Collection Deluxe")
    for site in ("a", "b", "c", "d", "e"):
        add(conn, site, "One Piece Tin Pack Set Anglais")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        found = discovery.candidates(connection)
        assert [c.n_shops for c in found] == sorted(
            [c.n_shops for c in found], reverse=True
        )
        assert found[0].n_shops == 5
    finally:
        connection.close()


def test_a_dismissed_candidate_is_gone(conn):
    found = discovery.candidates(conn)
    assert alias_of(found, "tin pack set") is not None
    after = discovery.candidates(conn, dismissed=[("one_piece", "tin pack set")])
    assert alias_of(after, "tin pack set") is None


def test_a_dismissal_is_scoped_to_its_game(conn):
    after = discovery.candidates(conn, dismissed=[("pokemon", "tin pack set")])
    assert alias_of(after, "tin pack set") is not None


def test_the_token_round_trips(conn):
    tin = alias_of(discovery.candidates(conn), "tin pack set")
    assert discovery.parse_token(tin.token) == ("one_piece", "tin pack set")
    assert discovery.make_token("one_piece", "tin pack set") == tin.token


@pytest.mark.parametrize("junk", ["", "nogame", "~", "~alias", "game~"])
def test_a_junk_token_raises(junk):
    with pytest.raises(ValueError):
        discovery.parse_token(junk)


def test_find_returns_the_same_candidate_as_the_board(conn):
    """The seeding form and the board must select the same listings."""
    tin = alias_of(discovery.candidates(conn), "tin pack set")
    again = discovery.find(conn, "one_piece", "tin pack set")
    assert again.n_shops == tin.n_shops
    assert again.n_listings == tin.n_listings
    assert len(again.examples) == tin.n_listings  # find() carries them all


def test_find_answers_none_for_a_phrase_nobody_writes(conn):
    assert discovery.find(conn, "one_piece", "quelque chose inexistant") is None


def test_population_size_matches_the_population(conn):
    assert discovery.population_size(conn) == len(discovery.population(conn))


# --- the registry editor ------------------------------------------------------


def test_the_serialiser_reproduces_the_committed_registry_byte_for_byte():
    """The property the "the owner commits this by hand" workflow rests on.

    A file this module rewrites has to differ from the committed one only where
    the edit was, or every addition is a whole-file diff the owner has to take
    on trust instead of read.
    """
    import config
    raw = config.PRODUCTS_REGISTRY_PATH.read_text(encoding="utf-8")
    assert products_editor.dumps(products_editor.load(config.PRODUCTS_REGISTRY_PATH)) == raw


def test_a_seeded_line_matches_the_titles_it_was_mined_from(registry, conn):
    """The loop closes, and this is the test that proves it.

    The five shop spellings that produced the candidate must be exactly what the
    seeded line then matches — including the ``TS-01`` code form, which supplies
    the line and the volume in one token.
    """
    tin = alias_of(discovery.candidates(conn), "tin pack set")
    products_editor.apply(registry, "ligne", {
        "game": tin.game, "line_id": "OP-TIN-PACK-SET",
        "display_name": "Tin Pack Set", "alias": tin.alias,
        "ordinal": "required", "codes": "TS",
    })
    index = products.load_registry(registry)
    keys = {
        products.identify({"name": name, "game": "one_piece"}, index).key
        for _, name in TIN_PACK
    }
    assert keys == {"OP-TIN-PACK-SET#01", "OP-TIN-PACK-SET#02"}


def test_a_seeded_line_refuses_a_title_that_states_no_volume(registry):
    """``required`` means required — the whole reason ``optional`` is gone."""
    products_editor.apply(registry, "ligne", {
        "game": "one_piece", "line_id": "OP-TIN-PACK-SET",
        "display_name": "Tin Pack Set", "alias": "tin pack set",
        "ordinal": "required",
    })
    index = products.load_registry(registry)
    assert products.identify(
        {"name": "One Piece Tin Pack Set - EN", "game": "one_piece"}, index
    ) is None


def test_an_alias_another_line_claims_is_refused(registry):
    """The ``SV11`` rule one level down: an alias naming two things is not one."""
    products_editor.apply(registry, "ligne", {
        "game": "one_piece", "line_id": "OP-ONE", "display_name": "One",
        "alias": "tin pack set",
    })
    with pytest.raises(products_editor.RegistryError, match="revendiqué"):
        products_editor.apply(registry, "ligne", {
            "game": "one_piece", "line_id": "OP-TWO", "display_name": "Two",
            "alias": "tin pack set",
        })


def test_an_alias_a_variant_claims_is_refused_too(registry):
    """Both halves are searched, because the loader flattens them into one table.

    :func:`scraper.products.load_registry` compiles line aliases per game and
    variant aliases per line, and resolves a phrase claimed on both sides by
    *span overlap* rather than by ownership — so the collision does not raise, it
    quietly answers with whichever matched. That is the failure this refuses.
    """
    products_editor.apply(registry, "ligne", {
        "game": "one_piece", "line_id": "OP-ONE", "display_name": "One",
        "alias": "premium card collection",
    })
    products_editor.apply(registry, "variante", {
        "line_id": "OP-ONE", "variant_id": "best-selection",
        "display_name": "Best Selection", "alias": "best selection",
        "ordinal": "required",
    })
    with pytest.raises(products_editor.RegistryError, match="revendiqué"):
        products_editor.apply(registry, "ligne", {
            "game": "one_piece", "line_id": "OP-TWO", "display_name": "Two",
            "alias": "best selection",
        })


def test_an_unsafe_alias_is_refused(registry):
    """The same floor that refuses "151" in ``data/sets.json``."""
    with pytest.raises(products_editor.RegistryError, match="trop court"):
        products_editor.apply(registry, "ligne", {
            "game": "one_piece", "line_id": "OP-UTA", "display_name": "Uta",
            "alias": "uta",
        })


def test_an_optional_ordinal_cannot_be_written(registry):
    """It is not a value the registry has, and this is the door it would come in by."""
    with pytest.raises(products_editor.RegistryError):
        products_editor.apply(registry, "ligne", {
            "game": "one_piece", "line_id": "OP-X", "display_name": "X",
            "alias": "some real name", "ordinal": "optional",
        })


def test_a_line_id_may_not_contain_the_key_separator(registry):
    """``#`` separates the parts of a ``product_key``.

    An id carrying one would build a key that reads back as a different line and
    a variant that does not exist.
    """
    with pytest.raises(products_editor.RegistryError, match="identifiant"):
        products_editor.apply(registry, "ligne", {
            "game": "one_piece", "line_id": "OP#X", "display_name": "X",
            "alias": "some real name",
        })


def test_a_refused_edit_leaves_the_file_untouched(registry):
    before = registry.read_text(encoding="utf-8")
    with pytest.raises(products_editor.RegistryError):
        products_editor.apply(registry, "ligne", {
            "game": "magic", "line_id": "MTG-X", "display_name": "X",
            "alias": "some real name",
        })
    assert registry.read_text(encoding="utf-8") == before


def test_a_payload_that_would_not_load_is_never_written(registry, monkeypatch):
    """The recompile is not belt and braces.

    A set registry that fails to build costs the site its pretty names; a
    *product* registry that fails to build makes the runner record every product
    with no ``product_key`` and un-groups the lot. So the payload is proved
    loadable before it replaces a file that works.
    """
    before = registry.read_text(encoding="utf-8")
    payload = products_editor.load(registry)
    # A line the validators would have caught, smuggled past them.
    payload["lines"].append({
        "game": "one_piece", "id": "OP-BAD", "display_name": "Bad",
        "aliases": [], "codes": [], "ordinal": "none", "bare_ordinal": False,
        "variant": "none", "variants": [],
    })
    with pytest.raises(products_editor.RegistryError, match="invalide"):
        products_editor.save(registry, payload)
    assert registry.read_text(encoding="utf-8") == before


def test_declaring_a_variant_makes_one_required(registry):
    """A line with variants that does not require one splits its own SKU.

    Any title naming no variant would answer with the bare line, which is the
    same one-product-two-groups shape ``"optional"`` ordinals caused.
    """
    products_editor.apply(registry, "ligne", {
        "game": "one_piece", "line_id": "OP-PCC",
        "display_name": "Premium Card Collection",
        "alias": "premium card collection",
    })
    entry = products_editor.apply(registry, "variante", {
        "line_id": "OP-PCC", "variant_id": "best-selection",
        "display_name": "Best Selection", "alias": "best selection",
        "ordinal": "required",
    })
    assert entry["variant"] == "required"
    assert products.load_registry(registry).lines["OP-PCC"].variant == "required"


def test_suggest_id_proposes_a_usable_id():
    assert products_editor.suggest_id("one_piece", "tin pack set") == "OP-TIN-PACK-SET"
    assert products_editor.suggest_id("pokemon", "devil fruits") == "PKM-DEVIL-FRUITS"
    # Whatever it proposes must be something ``clean_id`` accepts, or the form
    # arrives pre-filled with a value its own validator refuses.
    for alias in ("tin pack set", "méga-amphinobi ex", "25th anniversary"):
        for game in ("one_piece", "pokemon"):
            proposed = products_editor.suggest_id(game, alias)
            assert products_editor.clean_id(proposed) == proposed


# --- the screens --------------------------------------------------------------


def test_the_board_lists_the_candidate(client):
    response = client.get("/admin/lignes")
    assert response.status_code == 200
    assert "tin pack set" in response.text
    assert "5</strong> boutiques" in response.text


def test_the_board_reads_without_a_products_registry(db, sets_registry):
    """The registry is optional to ``create_app``, so the board must say so.

    Reading the gap is useful even on a box that cannot write the answer, and a
    500 here would be a screen that breaks because a setting is absent.
    """
    app = create_app(
        SimpleNamespace(HISTORY_DB_PATH=db, SETS_REGISTRY_PATH=sets_registry),
        clock=lambda: NOW,
    )
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/admin/lignes")
    assert response.status_code == 200
    assert "Aucun registre de lignes" in response.text
    assert "Créer la ligne" not in response.text


def test_creating_without_a_registry_is_a_404_not_a_crash(db, sets_registry):
    app = create_app(
        SimpleNamespace(HISTORY_DB_PATH=db, SETS_REGISTRY_PATH=sets_registry),
        clock=lambda: NOW,
    )
    client = TestClient(app, raise_server_exceptions=False)
    response = client.post("/admin/lignes/creer", data={
        "game": "one_piece", "line_id": "OP-X", "display_name": "X",
        "alias": "some real name",
    })
    assert response.status_code == 404


def test_the_members_view_shows_every_listing(client, conn):
    tin = alias_of(discovery.candidates(conn), "tin pack set")
    response = client.get(f"/admin/lignes/{tin.token}/annonces")
    assert response.status_code == 200
    for _, name in TIN_PACK:
        assert name in response.text


def test_a_stale_candidate_link_is_a_404_not_a_500(client):
    """A candidate has no row to point at — it can simply stop existing."""
    assert client.get("/admin/lignes/one_piece~plus rien/annonces").status_code == 404
    assert client.get("/admin/lignes/junk/annonces").status_code == 404


def test_seeding_from_the_board_writes_the_registry_and_reloads_it(
    client, registry, conn
):
    """The write lands on disk *and* in the running app.

    ``app.state.lines`` is what names a canonical group at the moment a
    curator's correction mints it, and a group's ``display_name`` is written
    once and never rewritten — so an edit invisible until the next restart would
    brand every group created in between with its raw key.
    """
    tin = alias_of(discovery.candidates(conn), "tin pack set")
    response = client.post("/admin/lignes/creer", data={
        "game": tin.game, "line_id": "OP-TIN-PACK-SET",
        "display_name": "Tin Pack Set", "alias": tin.alias,
        "aliases": "", "ordinal": "required", "bare_ordinal": "", "codes": "TS",
    }, follow_redirects=False)
    assert response.status_code == 303
    assert "OP-TIN-PACK-SET" in registry.read_text(encoding="utf-8")
    assert "OP-TIN-PACK-SET" in client.app.state.lines.lines


def test_a_refused_creation_comes_back_as_a_sentence(client, conn):
    """Typing a bad id is the normal outcome, not a server error."""
    tin = alias_of(discovery.candidates(conn), "tin pack set")
    client.post("/admin/lignes/creer", data={
        "game": tin.game, "line_id": "OP-TIN-PACK-SET",
        "display_name": "Tin Pack Set", "alias": tin.alias, "ordinal": "required",
    }, follow_redirects=False)
    response = client.post("/admin/lignes/creer", data={
        "game": tin.game, "line_id": "OP-OTHER", "display_name": "Other",
        "alias": tin.alias, "ordinal": "required",
    }, follow_redirects=False)
    assert response.status_code == 303
    assert "erreur=" in response.headers["location"]


def test_dismissing_removes_a_candidate_and_restoring_brings_it_back(client, db):
    """Reversible, for :func:`scraper.history.merge`'s reason.

    Every refusal on this board is a judgement made from three example titles.
    """
    token = discovery.make_token("one_piece", "tin pack set")
    assert client.post(
        "/admin/lignes/ignorer", data={"token": token}, follow_redirects=False
    ).status_code == 303
    assert "tin pack set" not in client.get("/admin/lignes").text
    assert "tin pack set" in client.get("/admin/lignes/ignorees").text

    assert client.post(
        "/admin/lignes/restaurer", data={"token": token}, follow_redirects=False
    ).status_code == 303
    assert "tin pack set" in client.get("/admin/lignes").text


def test_dismissing_twice_keeps_the_first_ruling(db):
    """Idempotent: the same statement made twice is not a new decision."""
    conn = history.connect(db)
    try:
        history.dismiss_line(conn, "one_piece", "tin pack set", NOW)
        first = conn.execute(
            "SELECT dismissed_at FROM dismissed_lines"
        ).fetchone()[0]
        history.dismiss_line(conn, "one_piece", "tin pack set", NOW + timedelta(days=1))
        rows = conn.execute("SELECT dismissed_at FROM dismissed_lines").fetchall()
        assert len(rows) == 1
        assert rows[0][0] == first
    finally:
        conn.close()


def test_restoring_something_that_was_never_dismissed_is_not_an_error(db):
    conn = history.connect(db)
    try:
        assert history.restore_line(conn, "one_piece", "jamais vu") is False
    finally:
        conn.close()


@pytest.mark.parametrize("game,alias", [("", "x y"), ("one_piece", "")])
def test_dismiss_refuses_half_a_key(db, game, alias):
    conn = history.connect(db)
    try:
        with pytest.raises(ValueError):
            history.dismiss_line(conn, game, alias, NOW)
    finally:
        conn.close()


def test_the_board_is_reachable_from_the_nav(client):
    assert '/admin/lignes' in client.get("/").text


def test_the_board_is_behind_the_admin_guard(client):
    """Mounted on :data:`web.admin.router`, so it is guarded by construction."""
    from web import auth

    def refuse():
        raise RuntimeError("guard ran")

    client.app.dependency_overrides[auth.admin_guard] = refuse
    try:
        assert client.get("/admin/lignes").status_code == 500
    finally:
        client.app.dependency_overrides.clear()


def test_a_short_letter_digit_token_is_not_read_as_a_set_code(tmp_path):
    """"V3" is a shop's revision, not an expansion.

    The flag steers a curator to the other registry, so a false one sends them
    to edit ``data/sets.json`` for a product that has no set. Two letters
    minimum is what separates "SV5K" from "Coffret Académie de Combat V3" —
    which is a real live title, at seven shops.
    """
    path = tmp_path / "v3.db"
    conn = history.connect(path)
    for site in ("alpha", "beta", "gamma"):
        add(conn, site, "Pokémon: Coffret Académie de Combat V3",
            game="pokemon", product_type="coffret")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        found = discovery.candidates(connection)
        assert found, "expected a candidate"
        assert not any(c.looks_like_set for c in found), [c.alias for c in found]
    finally:
        connection.close()


def test_trimming_cannot_propose_a_phrase_that_would_not_have_qualified(tmp_path):
    """The bar is applied to the *trimmed* alias too, and it has to be.

    "pokemon mini tin 2" passes as a four-word window and trims to "mini tin",
    which is a product *type* — 14 shops on the live catalogue, naming nothing.
    A board that proposed it would be proposing its own noise back.
    """
    path = tmp_path / "trim.db"
    conn = history.connect(path)
    for n, site in enumerate(("alpha", "beta", "gamma", "delta")):
        add(conn, site, f"Pokémon - Mini-tin {n}", game="pokemon",
            product_type="tin")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        assert alias_of(discovery.candidates(connection), "mini tin") is None
    finally:
        connection.close()


# --- what the review found ----------------------------------------------------


def test_suggest_id_never_raises_however_long_the_alias(tmp_path):
    """It is a Jinja global, so an exception here is a 500 on the whole board.

    Not hypothetical: of 406 live candidates, "coffret pokemon collection
    speciale dracaufeu" proposed a 54-character id, ``clean_id`` refused it, and
    page 13 of the board — every card on it — returned 500.
    """
    long_alias = "coffret pokemon collection speciale dracaufeu"
    for game in ("one_piece", "pokemon"):
        proposed = products_editor.suggest_id(game, long_alias)
        # Whatever comes back must be something the validator accepts, or the
        # form arrives pre-filled with a value its own POST would refuse.
        assert products_editor.clean_id(proposed) == proposed
    # Degenerate input has an answer too, rather than an exception.
    assert products_editor.suggest_id("one_piece", "") == "OP"
    assert products_editor.suggest_id("pokemon", "!!! ??? ***") == "PKM"


def test_the_board_renders_every_candidate_it_found(db, registry, sets_registry,
                                                    tmp_path):
    """One card that cannot render its own id must not take the page with it."""
    path = tmp_path / "long.db"
    conn = history.connect(path)
    for site in ("alpha", "beta", "gamma"):
        add(conn, site,
            "Pokémon Coffret Collection Speciale Dracaufeu Edition Limitee",
            game="pokemon", product_type="coffret")
    conn.commit()
    conn.close()
    app = create_app(
        SimpleNamespace(HISTORY_DB_PATH=path, SETS_REGISTRY_PATH=sets_registry,
                        PRODUCTS_REGISTRY_PATH=registry),
        clock=lambda: NOW,
    )
    client = TestClient(app, raise_server_exceptions=False)
    assert client.get("/admin/lignes").status_code == 200


def test_a_punctuation_variant_of_an_existing_alias_is_refused(registry):
    r"""``illustration-box`` and ``illustration box`` compile to one regex.

    :func:`scraper.classify._alias_pattern` splits on ``[^a-z0-9]+`` and rejoins
    with ``\W*``, so the two are the same matcher. Comparing the normalised
    *strings* saw two different aliases and let the second in — after which
    every "Illustration Box Vol.7" listing re-keyed onto the new line, volume
    dropped and twenty shops' price board gone. The comparison is on tokens.
    """
    products_editor.apply(registry, "ligne", {
        "game": "one_piece", "line_id": "OP-IB", "display_name": "Illustration Box",
        "alias": "illustration box", "ordinal": "required",
    })
    for variant in ("illustration-box", "illustration_box", "Illustration  Box",
                    "illustration.box"):
        with pytest.raises(products_editor.RegistryError, match="revendiqué"):
            products_editor.apply(registry, "ligne", {
                "game": "one_piece", "line_id": "OP-FAKE", "display_name": "Fake",
                "alias": variant, "ordinal": "required",
            })
    # And the original line still owns its titles.
    index = products.load_registry(registry)
    match = products.identify(
        {"name": "One Piece Illustration Box Vol.7 [JP]", "game": "one_piece"}, index
    )
    assert match.key == "OP-IB#07"


def test_an_orphaned_listing_falls_back_to_its_next_phrase(tmp_path):
    """A refused bucket hands its listings back rather than dropping them.

    Verbatim from the live catalogue, and this candidate exists *only* because
    of the re-vote. Every one of these four titles first votes for a longer
    phrase built around "combat" — the catalogue is full of "Deck Combat de
    Ligue", "Académie de Combat", "Deck de Combat" — and each of those buckets
    collects fewer than three of *these* shops, so each is refused. Struck off,
    the four fall back to "combat rivalite", which is the actual product.

    Stopping after one round discarded 492 live listings, a fifth of the board's
    own coverage, and lost eight real candidates outright.
    """
    path = tmp_path / "orphan.db"
    conn = history.connect(path)
    for site, name in [
        ("poke_geek",
         "Pokémon JCC - Deck Combat Rivalité : Pierre et Rosemary "
         "(1 deck aléatoire) - FR"),
        ("masterset", "Deck Combat Rivalité - Pierre"),
        ("dracaugames",
         "Pokémon - Lot de 2 Decks Combat Rivalité : Morpeko de Rosemary "
         "& Terhal de Pierre"),
        ("snooop", "Deck | Pokémon | Combat Rivalité | Pierre | 🇫🇷"),
        # The competition: shops that put "deck de combat" in a title without
        # ever selling this product. They are what the four vote for first.
        ("alpha", "Pokémon - Deck de Combat Écarlate et Violet"),
        ("beta", "Pokémon - Deck de Combat Épée et Bouclier"),
        ("gamma", "Pokémon - Deck de Combat Soleil et Lune"),
    ]:
        add(conn, site, name, game="pokemon", product_type="deck")
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        found = discovery.candidates(connection)
        # Every listing lands somewhere, and no candidate is under the bar.
        assert sum(c.n_listings for c in found) == 6
        assert all(c.n_shops >= discovery.MIN_SHOPS for c in found)
        rivalite = [c for c in found if "rivalite" in c.alias]
        assert len(rivalite) == 1, [c.alias for c in found]
        assert rivalite[0].n_shops == 3
    finally:
        connection.close()


def test_a_row_with_no_product_type_is_still_in_the_population(tmp_path):
    """``NULL NOT IN (…)`` is NULL, not TRUE — the row would be dropped.

    Reachable: ``record_run`` inserts with every derived column NULL when
    ``classify.load_registry`` fails, which the runner catches and logs. The
    board would then be blank for exactly the rows a broken ``data/sets.json``
    produced, with nothing on the page saying why.
    """
    path = tmp_path / "nulltype.db"
    conn = history.connect(path)
    for site in ("alpha", "beta", "gamma"):
        conn.execute(
            "INSERT INTO products (site, site_product_id, name, url, game, "
            "category, first_seen_at, last_seen_at, cls_language, is_lot, "
            "confidence) VALUES (?, ?, ?, 'https://x.test', 'one_piece', '', "
            "?, ?, 'fr', 0, 'low')",
            (site, f"{site}-1", "One Piece Devil Fruits Collection Deluxe",
             iso(-72), iso()),
        )
    conn.commit()
    conn.close()
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        assert len(discovery.population(connection)) == 3
        assert discovery.population_size(connection) == 3
        assert alias_of(discovery.candidates(connection),
                        "devil fruits collection deluxe") is not None
    finally:
        connection.close()


def test_the_headline_count_follows_the_game_filter(tmp_path, registry,
                                                    sets_registry):
    """The denominator and the numerator have to be the same population.

    Filtered by ``jeu``, the page read "36 candidates … covering 250 of 4,177
    listings", where the 4,177 was Pokémon and One Piece together.
    """
    path = tmp_path / "games.db"
    conn = history.connect(path)
    for site in ("alpha", "beta", "gamma"):
        add(conn, site, "One Piece Devil Fruits Collection Deluxe")
        add(conn, site, "Pokémon Coffret Mega Latias Ex", game="pokemon")
    conn.commit()
    conn.close()
    assert discovery.population_size(sqlite3.connect(path)) == 6
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        assert discovery.population_size(connection, "one_piece") == 3
        assert discovery.population_size(connection, "pokemon") == 3
    finally:
        connection.close()

    app = create_app(
        SimpleNamespace(HISTORY_DB_PATH=path, SETS_REGISTRY_PATH=sets_registry,
                        PRODUCTS_REGISTRY_PATH=registry),
        clock=lambda: NOW,
    )
    client = TestClient(app, raise_server_exceptions=False)
    body = client.get("/admin/lignes?jeu=one_piece").text
    assert "<strong>3</strong> annonces" in body, body[body.index("lede"):][:400]


def test_the_board_survives_a_database_that_predates_the_migration(
    tmp_path, registry, sets_registry
):
    """Read-only connections cannot migrate, and this page must not 503 for it.

    Every earlier migration added only *columns*, so a page could read a v(n-1)
    database and simply see NULLs. This is the first one whose absence removes a
    whole table — and the live database sits at v4 until a scrape happens to
    open it read-write.
    """
    path = tmp_path / "v4.db"
    conn = history.connect(path)
    for site in ("alpha", "beta", "gamma"):
        add(conn, site, "One Piece Devil Fruits Collection Deluxe")
    conn.execute("DROP TABLE dismissed_lines")
    conn.execute("PRAGMA user_version = 4")
    conn.commit()
    conn.close()

    app = create_app(
        SimpleNamespace(HISTORY_DB_PATH=path, SETS_REGISTRY_PATH=sets_registry,
                        PRODUCTS_REGISTRY_PATH=registry),
        clock=lambda: NOW,
    )
    client = TestClient(app, raise_server_exceptions=False)
    response = client.get("/admin/lignes")
    assert response.status_code == 200
    assert "devil fruits collection deluxe" in response.text


def test_seeding_a_set_code_candidate_needs_an_explicit_confirmation(
    tmp_path, registry, sets_registry
):
    """A banner is something a curator working through a list skims past.

    So the refusal is on the write, where skimming cannot get past it: a line
    built on a set code would compete with the set route for the same listings.
    """
    path = tmp_path / "sv.db"
    conn = history.connect(path)
    for site in ("alpha", "beta", "gamma"):
        add(conn, site, "Pokémon – Booster – SV5K « Wild Force » – JPN",
            game="pokemon", product_type="booster")
    conn.commit()
    conn.close()
    app = create_app(
        SimpleNamespace(HISTORY_DB_PATH=path, SETS_REGISTRY_PATH=sets_registry,
                        PRODUCTS_REGISTRY_PATH=registry),
        clock=lambda: NOW,
    )
    client = TestClient(app, raise_server_exceptions=False)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    candidate = next(c for c in discovery.candidates(connection) if c.looks_like_set)
    connection.close()

    fields = {
        "game": candidate.game, "line_id": "PKM-WILD-FORCE",
        "display_name": "Wild Force", "alias": candidate.alias,
        "ordinal": "none",
    }
    refused = client.post("/admin/lignes/creer", data=fields, follow_redirects=False)
    assert refused.status_code == 303
    assert "erreur=" in refused.headers["location"]
    assert "PKM-WILD-FORCE" not in registry.read_text(encoding="utf-8")

    # The checkbox is the way through — a human may still overrule it.
    allowed = client.post(
        "/admin/lignes/creer", data={**fields, "confirme_code": "1"},
        follow_redirects=False,
    )
    assert allowed.status_code == 303
    assert "PKM-WILD-FORCE" in registry.read_text(encoding="utf-8")


def test_the_warning_and_the_refusal_use_one_predicate():
    """A banner saying one thing while the POST allows another teaches a curator
    to ignore the banner."""
    assert discovery.looks_like_set_code("booster sv5k wild force") is True
    assert discovery.looks_like_set_code("coffret academie de combat v3") is False
    assert discovery.looks_like_set_code("") is False


# --- a seeded line stops being a question -------------------------------------


@pytest.fixture(autouse=True)
def _no_stray_job():
    """No reclassification may outlive the test that started it.

    Seeding a line now launches one, so this suite needs the guard
    ``tests/test_insights.py`` has: ``admin.reclassement`` is a module global,
    and a daemon thread left running here would go on writing into the
    *previous* test's ``tmp_path`` database while the next one runs.
    """
    yield
    assert admin.reclassement.join(30), "reclassement toujours en cours"


def seed_tin(client, conn, **overrides):
    tin = alias_of(discovery.candidates(conn), "tin pack set")
    fields = {
        "game": tin.game, "line_id": "OP-TIN-PACK-SET",
        "display_name": "Tin Pack Set", "alias": tin.alias,
        "aliases": "", "ordinal": "required", "bare_ordinal": "", "codes": "TS",
        "token": tin.token,
    }
    fields.update(overrides)
    return tin, client.post(
        "/admin/lignes/creer", data=fields, follow_redirects=False
    )


def test_a_seeded_line_leaves_the_board_at_once(client, conn):
    """The board answers "which line should I add next?" — not "again?".

    The population query reads ``product_key`` **out of the database**, and that
    column is only re-derived on a title change or a stale
    ``CLASSIFIER_VERSION``. Seeding causes neither, so the phrase a curator had
    just written into the registry headed the board again on the very next
    render, asking to be added a second time.
    """
    _, response = seed_tin(client, conn)
    assert response.status_code == 303

    board = client.get("/admin/lignes")
    assert "tin pack set" not in board.text


def test_a_named_listing_leaves_the_board_with_its_key_still_null(conn, registry):
    """It leaves because the *registry* names it, not because rows moved.

    Stated without touching the background job on purpose: the re-derivation
    takes an indeterminate time, and a board that only cleared once it had
    landed would offer every candidate back for the seconds in between — which
    is exactly the window a curator is looking at. So the rows here keep the
    NULL ``product_key`` they were inserted with, and the candidate has to be
    gone anyway.
    """
    before = alias_of(discovery.candidates(conn), "tin pack set")
    assert before is not None

    products_editor.apply(registry, "ligne", {
        "game": "one_piece", "line_id": "OP-TIN-PACK-SET",
        "display_name": "Tin Pack Set", "alias": "tin pack set",
        "aliases": "", "ordinal": "required", "bare_ordinal": False, "codes": "",
    })
    index = products.load_registry(registry)

    assert conn.execute(
        "SELECT COUNT(*) FROM products WHERE product_key IS NOT NULL"
    ).fetchone()[0] == 0
    assert alias_of(discovery.candidates(conn, known=index), "tin pack set") is None


def test_seeding_re_derives_the_listings_without_being_asked(client, conn, db):
    """Nothing else would.

    ``record_run`` re-classifies a row whose title moved or whose
    ``classifier_version`` is stale; adding a line to the registry is neither,
    so no scrape ever picks it up. A curator who seeded ten lines and never
    knew to press "Reclassifier maintenant" on /admin/sets had ten registry
    entries and not one grouped listing.
    """
    seed_tin(client, conn)
    assert admin.reclassement.join(30)
    assert admin.reclassement.etat == "terminé", admin.reclassement.message

    with sqlite3.connect(db) as check:
        keys = [
            row[0] for row in check.execute(
                "SELECT product_key FROM products ORDER BY product_key"
            )
        ]
    assert all(key and key.startswith("OP-TIN-PACK-SET#") for key in keys), keys


def test_a_listing_the_registry_names_does_not_vote_for_something_else(
    client, conn, db
):
    """A row on its way out of the population must not prop up a neighbour.

    It is about to be keyed and to leave, so a vote it casts for some shorter
    wording inflates a different candidate with listings that will not be there
    to support it — a candidate that shrinks or vanishes the moment the job
    lands.
    """
    add(conn, "zeta", "One Piece - Tin Pack Set Vol.2 - Edition Speciale")
    add(conn, "eta", "One Piece - Tin Pack Set Vol.1 - Edition Speciale")
    add(conn, "theta", "One Piece - Tin Pack Set Vol.1 - Edition Speciale")
    conn.commit()

    seed_tin(client, conn)

    board = client.get("/admin/lignes").text
    assert "tin pack set" not in board
    assert "edition speciale" not in board


# --- acting on a card must not move the page ----------------------------------


def test_seeding_swaps_the_card_instead_of_reloading_the_board(client, conn):
    """The board is a long list worked down from the top.

    Every action on it was a 303 back to ``/admin/lignes``, which recomputes
    every candidate and returns the reader to the top of the page having lost
    the one they were looking at.
    """
    tin = alias_of(discovery.candidates(conn), "tin pack set")
    response = client.post(
        "/admin/lignes/creer",
        data={
            "game": tin.game, "line_id": "OP-TIN-PACK-SET",
            "display_name": "Tin Pack Set", "alias": tin.alias,
            "ordinal": "required", "token": tin.token,
        },
        headers={"HX-Request": "true"},
        follow_redirects=False,
    )
    assert response.status_code == 200
    assert f'id="{discovery.make_handle(tin.token)}"' in response.text
    assert "OP-TIN-PACK-SET enregistré" in response.text
    # A fragment, not the page: swapping a whole document into one card is how
    # a board ends up with a second copy of itself nested inside it.
    assert "<h1>" not in response.text
    assert "Créer la ligne" not in response.text


def test_a_refused_creation_swaps_the_card_back_with_its_form(client, conn):
    """A refused id is the normal outcome of typing one.

    The next thing the curator does is type a better one, so the form has to
    come back with the sentence — a dead-end confirmation would send them to
    reload the board, which is the thing this avoids.
    """
    seed_tin(client, conn)
    tin = discovery.make_token("one_piece", "tin pack set")
    response = client.post(
        "/admin/lignes/creer",
        data={
            "game": "one_piece", "line_id": "OP-OTHER", "display_name": "Other",
            "alias": "tin pack set", "ordinal": "required", "token": tin,
        },
        headers={"HX-Request": "true"},
        follow_redirects=False,
    )
    assert response.status_code == 200
    assert "bandeau-non" in response.text


def test_dismissing_swaps_the_card_instead_of_reloading_the_board(client):
    token = discovery.make_token("one_piece", "tin pack set")
    response = client.post(
        "/admin/lignes/ignorer", data={"token": token},
        headers={"HX-Request": "true"}, follow_redirects=False,
    )
    assert response.status_code == 200
    assert f'id="{discovery.make_handle(token)}"' in response.text
    assert "ignoré" in response.text
    assert "<h1>" not in response.text


def test_without_javascript_the_forms_still_redirect(client, conn):
    """Progressive enhancement: the swap is an addition, not a replacement."""
    _, response = seed_tin(client, conn)
    assert response.status_code == 303
    assert response.headers["location"].startswith("/admin/lignes?message=")


def test_every_swap_target_actually_matches_its_card(client):
    """The assertion the first version of this feature was missing.

    A card's ``id`` used to be built from :attr:`Candidate.token`, which is
    ``game~alias`` — and an alias always carries spaces. So the board emitted
    ``id="cand-one_piece~tin pack set"``: forbidden by HTML5, and as a CSS
    selector it parses **without error** into four combined selectors that match
    nothing. htmx resolved the target to nothing, fired ``htmx:targetError`` and
    issued no request, so every button on every card did nothing in any browser
    with JavaScript on — while the tests, which only checked that the id string
    appeared in the HTML, stayed green.

    So this resolves each ``hx-target`` as a real selector, the way a browser
    will, and insists it finds the card it names.
    """
    soup = BeautifulSoup(client.get("/admin/lignes").text, "html.parser")
    cards = soup.select("article.candidat-ligne")
    assert cards, "le tableau doit afficher au moins un candidat"

    targets = 0
    for card in cards:
        assert " " not in card["id"], card["id"]
        for form in card.select("form[hx-target]"):
            targets += 1
            selector = form["hx-target"]
            assert selector == f"#{card['id']}"
            assert soup.select(selector) == [card], selector
    assert targets >= 2, "les deux formulaires doivent viser la carte"


def test_a_refused_card_shows_three_examples_not_two_hundred(client, conn, registry):
    """``find``'s default is 200, for the "toutes les annonces" page.

    The card renders ``c.examples`` unsliced, so borrowing that default handed a
    curator who typed a duplicate id a card carrying a 200-item bullet list
    where the board had shown three.
    """
    for i in range(12):
        add(conn, f"shop{i}", f"One Piece - Tin Pack Set Vol.1 - lot {i}")
    conn.commit()

    tin = alias_of(discovery.candidates(conn), "tin pack set")
    assert tin.n_listings > 3

    response = client.post(
        "/admin/lignes/creer",
        data={
            "game": tin.game, "line_id": "pas un identifiant valide !",
            "display_name": "X", "alias": tin.alias, "ordinal": "required",
            "token": tin.token,
        },
        headers={"HX-Request": "true"}, follow_redirects=False,
    )
    assert response.status_code == 200
    card = BeautifulSoup(response.text, "html.parser")
    assert card.select("form"), "le formulaire doit revenir"
    assert len(card.select("ul.exemples li")) == 3


def test_the_page_banner_is_not_repeated_inside_every_card(client, conn):
    """An {% include %} inherits the surrounding context.

    The card's error slot was called ``erreur``, the same name the board uses
    for its own top-of-page banner — so on the no-JS path, where the 303 puts
    the sentence in ``?erreur=``, every one of the 25 cards printed it again.
    """
    for i in range(4):
        add(conn, f"shop{i}", f"One Piece - Devil Fruits Collection Vol.{i} - FR")
    conn.commit()

    response = client.get("/admin/lignes?erreur=BOOM-UNIQUE")
    assert response.status_code == 200
    assert len(BeautifulSoup(response.text, "html.parser")
               .select("article.candidat-ligne")) >= 2
    assert response.text.count("BOOM-UNIQUE") == 1


def test_an_unwritable_registry_is_reported_on_the_card(client, conn, registry):
    """htmx does not swap a non-2xx response.

    ``_erreur`` renders a ``<tr>`` for the review queue's table *and* a 4xx/5xx,
    so once these forms post over HTMX a failed write showed the curator
    nothing at all — strictly worse than the error page it replaced.
    """
    tin = alias_of(discovery.candidates(conn), "tin pack set")
    registry.chmod(0o444)
    registry.parent.chmod(0o555)
    try:
        response = client.post(
            "/admin/lignes/creer",
            data={
                "game": tin.game, "line_id": "OP-TIN-PACK-SET",
                "display_name": "Tin Pack Set", "alias": tin.alias,
                "ordinal": "required", "token": tin.token,
            },
            headers={"HX-Request": "true"}, follow_redirects=False,
        )
    finally:
        registry.parent.chmod(0o755)
        registry.chmod(0o644)
    assert response.status_code == 200, "un non-2xx ne serait pas affiché"
    assert "bandeau-non" in response.text


def test_a_bad_token_is_reported_on_the_card_too(client):
    response = client.post(
        "/admin/lignes/ignorer", data={"token": "n-importe-quoi"},
        headers={"HX-Request": "true"}, follow_redirects=False,
    )
    assert response.status_code == 200
    assert "bandeau-non" in response.text
