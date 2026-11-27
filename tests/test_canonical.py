"""Canonical products: the grouping, the manual merge, and what stays apart.

Two halves, and the second is the one that matters. Grouping is cheap to get
*generously* right and expensive to get wrong: a group that never forms costs a
human one click in the Phase 5 queue, while a group that forms around two
different products silently answers "what does this display cost across all 55
shops?" with a number nobody can act on. So most of what is asserted here is
what must **not** happen.

Every title is verbatim from the live catalogue, for the reason spelled out at
the top of ``tests/test_classify.py``.
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

import pytest

import config
from scraper import classify, history, products
from scraper.models import Game, Product

T0 = datetime(2026, 8, 21, 10, 0, tzinfo=timezone.utc)
RATES = {"EUR": 1.0}


@pytest.fixture(scope="module")
def index():
    """The real, git-tracked registry — the thing the fleet actually runs on."""
    return classify.load_registry(config.SETS_REGISTRY_PATH)


def _record(path, index, site, products):
    """Run one site's products through the recorder, as the runner would."""
    saved = {p.id: p.snapshot() for p in products}
    with history.connect(path) as conn:
        history.record_run(conn, site, products, saved, T0, RATES, index)


def _rows(path):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM products ORDER BY site, site_product_id"
        ).fetchall()
    finally:
        conn.close()


def _canonical_of(path, site, site_product_id):
    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute(
            "SELECT canonical_id FROM products WHERE site = ? AND site_product_id = ?",
            (site, site_product_id),
        ).fetchone()
    finally:
        conn.close()
    return row[0] if row else None


# --- what groups -------------------------------------------------------------


def test_the_same_display_at_two_shops_shares_one_canonical(tmp_path, index):
    """The whole point of the phase, in the shape it takes on the live data."""
    path = tmp_path / "history.db"
    _record(path, index, "ultrajeux", [Product(
        id="1", name="Display 36 Boosters - ME05 Méga-Évolution - Nuit Noire [FR]",
        url="http://a/1", game=Game.POKEMON, price="219,90 €",
    )])
    _record(path, index, "snooop", [Product(
        id="9",
        name="Display (36 boosters) | Pokémon | Méga Évolution | Nuit Noire (ME05) | 🇫🇷",
        url="http://b/9", game=Game.POKEMON, price="219,90 €",
    )])

    first = _canonical_of(path, "ultrajeux", "1")
    assert first is not None
    assert _canonical_of(path, "snooop", "9") == first

    conn = sqlite3.connect(str(path))
    try:
        row = conn.execute(
            "SELECT game, set_code, product_type, language, display_name, created_by, "
            "merged_into FROM canonical_products WHERE id = ?", (first,)
        ).fetchone()
        # ...and exactly one canonical was created, not one per shop.
        assert conn.execute("SELECT COUNT(*) FROM canonical_products").fetchone()[0] == 1
    finally:
        conn.close()
    assert row[:4] == ("pokemon", "ME05", "display", "fr")
    assert row[4] == "Pokémon ME05 display [FR]"
    assert (row[5], row[6]) == ("auto", None)


def test_a_display_and_an_etb_of_the_same_set_are_different_products(tmp_path, index):
    """The type is part of the identity, not decoration."""
    path = tmp_path / "history.db"
    _record(path, index, "ultrajeux", [
        Product(id="1", name="Display 36 Boosters - ME05 - Nuit Noire [FR]",
                url="http://a/1", game=Game.POKEMON),
        Product(id="2", name="Coffret Dresseur d'Élite ME05 - Nuit Noire [FR]",
                url="http://a/2", game=Game.POKEMON),
    ])
    assert _canonical_of(path, "ultrajeux", "1") != _canonical_of(path, "ultrajeux", "2")


def test_the_same_display_in_two_languages_is_two_products(tmp_path, index):
    """A Japanese display is not a cheap French one — it is a different SKU."""
    path = tmp_path / "history.db"
    _record(path, index, "snooop", [
        Product(id="1", name="Display | One Piece | OP-13 | Carrying on His Will | 🇫🇷",
                url="http://a/1", game=Game.ONE_PIECE),
        Product(id="2", name="Display | One Piece | OP-13 | Carrying on His Will | 🇯🇵",
                url="http://a/2", game=Game.ONE_PIECE),
    ])
    assert _canonical_of(path, "snooop", "1") != _canonical_of(path, "snooop", "2")


# --- what stays a singleton --------------------------------------------------


SINGLETON_CASES = [
    # No set code: half the live catalogue, and a guessed code is a wrong merge.
    pytest.param(
        "Pokémon - Display de 36 boosters - Français", Game.POKEMON,
        id="no set code",
    ),
    # A lot is two products in one SKU; it is nobody's comparable price.
    pytest.param(
        "Pokémon – Pack – 1 Display ME05 + 1 Bundle ME05 – Nuit Noire – en français",
        Game.POKEMON, id="lot",
    ),
    # The four `_UNGROUPABLE_TYPES`. Every title below carries a readable set
    # code *and* an explicit language tag on purpose: without them the row is
    # already held back by the set-code gate or by the low-confidence-language
    # gate, and deleting the type check entirely would still leave the test
    # green — which is exactly how it read before.
    #
    # Singles and accessories are not the sealed SKUs a price board compares.
    pytest.param(
        "OP16-119 Monkey D. Luffy FR", Game.ONE_PIECE,
        id="single",
    ),
    pytest.param(
        "Ultra Pro - Portfolio 9 cases Pokémon - ME05 Nuit Noire - FR",
        Game.POKEMON, id="accessory",
    ),
    # `other` is the classifier saying "no idea what this is"; grouping on it
    # would pool every unrecognised ME05 title into one row.
    pytest.param("Pokémon ME05 Nuit Noire FR", Game.POKEMON, id="untyped"),
    # `coffret` is classified and *still* not a SKU: it is French for "box", so
    # the type collects a set's whole gift-box shelf. These two really are
    # different products, and pooling them makes the cheaper one answer for the
    # dearer one on a cheapest-price board.
    pytest.param(
        "Pokémon - Coffret Pin's Deluxe ME02.5 - FR", Game.POKEMON,
        id="coffret pin's",
    ),
    pytest.param(
        "Coffret Pokébox ME02.5 Pokémon FR", Game.POKEMON, id="coffret pokebox",
    ),
    # `case` is the same failure as `coffret`, one shelf up: the type says
    # "a carton of something", never *of what*, so a carton of 24 blisters and a
    # carton of 6 displays share a key and a 7.3x spread.
    pytest.param(
        "Pokémon - ME05 - Case Display Boosters Nuit Noire - FR", Game.POKEMON,
        id="case",
    ),
]


@pytest.mark.parametrize("name, game", SINGLETON_CASES)
def test_a_product_the_classifier_is_unsure_about_stays_ungrouped(
    tmp_path, index, name, game
):
    path = tmp_path / "history.db"
    _record(path, index, "stub", [
        Product(id="1", name=name, url="http://a/1", game=game),
    ])
    assert _canonical_of(path, "stub", "1") is None
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute("SELECT COUNT(*) FROM canonical_products").fetchone()[0] == 0
    finally:
        conn.close()


def test_a_sets_whole_gift_box_shelf_does_not_pool_into_one_coffret(tmp_path, index):
    """Why ``coffret`` is ungroupable even though it classifies perfectly well.

    ``coffret`` is French for "box", so the type is a shelf, not a SKU: live,
    ``ME02.5 coffret [FR]`` pooled 43 listings across 15 shops covering at least
    five different products. The others in :data:`_UNGROUPABLE_TYPES` have a
    *price* spread; this one has an **identity** spread, and a cheapest-price
    board would answer "ME02.5 coffret = 13,90 €" to someone looking at the
    94,90 € item. Only 4 of 24 coffret groups were trustworthy, so all of them
    go to the Phase 5 queue — the direction that costs a click, not a wrong
    number.
    """
    path = tmp_path / "history.db"
    _record(path, index, "shopA", [
        Product(id="1", name="Pokémon - Coffret Pin's Deluxe ME02.5 - FR",
                url="http://a/1", game=Game.POKEMON, price="49,90 €"),
        Product(id="2", name="Coffret Pokébox ME02.5 Pokémon FR",
                url="http://a/2", game=Game.POKEMON, price="13,90 €"),
    ])
    assert _canonical_of(path, "shopA", "1") is None
    assert _canonical_of(path, "shopA", "2") is None
    # An ETB of the same set is still a real SKU and still groups, so the
    # exclusion is the type and not the set.
    _record(path, index, "shopA", [Product(
        id="3", name="Coffret Dresseur d'Élite ME02.5 - FR", url="http://a/3",
        game=Game.POKEMON, price="59,90 €",
    )])
    assert _canonical_of(path, "shopA", "3") is not None


def test_a_sets_whole_carton_shelf_does_not_pool_into_one_case(tmp_path, index):
    """Why ``case`` is ungroupable, for the same reason ``coffret`` is.

    A case is a carton *of something*, and the type never records of what — so
    the key ``ME05 case [FR]`` is one shelf, not one SKU. These five titles are
    the live members of canonical 404, three shops deep, and they are at least
    four different products: 168,00 € of blisters, 264,00 € of tripacks, two
    cartons of ETBs at 649,99 € and 799,90 €, and 1 229,99 € of displays — a
    7.3x spread whose top and bottom are not the same thing at a different
    price. As with ``coffret`` the spread is **identity**, so a cheapest-price
    board would answer "ME05 case = 168 €" to someone looking at the carton of
    displays. Only two case groups reached a second shop at all, so the whole
    type goes to the Phase 5 queue — the direction that costs a click.
    """
    path = tmp_path / "history.db"
    _record(path, index, "tcgspeed", [
        Product(id="1", name="Case Scellée Pokémon ME05 Nuit Noire – "
                             "24 Blisters Officiels FR",
                url="http://t/1", game=Game.POKEMON, price="168,00 €"),
        Product(id="2", name="Case Scellée Pokémon ME05 Nuit Noire – "
                             "12 Tripacks Officiels Français",
                url="http://t/2", game=Game.POKEMON, price="264,00 €"),
    ])
    _record(path, index, "outpost", [
        Product(id="3", name="Pokémon - ME05 - Case Coffrets Dresseur d’Élite "
                             "Nuit Noire - FR",
                url="http://o/3", game=Game.POKEMON, price="649,99 €"),
        Product(id="4", name="Pokémon - ME05 - Case Display Boosters "
                             "Nuit Noire - FR",
                url="http://o/4", game=Game.POKEMON, price="1229,99 €"),
    ])
    for site, product_id in (("tcgspeed", "1"), ("tcgspeed", "2"),
                             ("outpost", "3"), ("outpost", "4")):
        assert _canonical_of(path, site, product_id) is None

    # The display *inside* those cartons is a real SKU and still groups, so the
    # exclusion is the type and not the set.
    _record(path, index, "outpost", [Product(
        id="5", name="Pokémon - ME05 - Display 36 Boosters Nuit Noire - FR",
        url="http://o/5", game=Game.POKEMON, price="214,99 €",
    )])
    assert _canonical_of(path, "outpost", "5") is not None


def test_the_french_default_is_not_a_language_anyone_observed(tmp_path, index):
    """The gate that keeps a Japanese import out of a French price board.

    ``history.effective`` falls back to "French unless the title says otherwise"
    because French retailers tag imports and leave French untagged. That is a
    convention, not an observation, and it reports itself as ``low`` confidence
    for exactly this check: 1,197 live rows reach a language that way, and a
    30-booster JP display graded French prices the 36-booster French one.
    """
    path = tmp_path / "history.db"
    _record(path, index, "stub", [
        Product(id="1", name="Display 36 Boosters ME05 Nuit Noire", url="http://a/1",
                game=Game.POKEMON),
    ])
    row = _rows(path)[0]
    assert history.effective(row).language_confidence == "low"
    assert row["canonical_id"] is None

    # The scraper's own collection-level hint is enough, though: it is a real
    # statement about the shop's stock, just a less specific one than the title.
    _record(path, index, "hinted", [
        Product(id="1", name="Display 36 Boosters ME05 Nuit Noire", url="http://b/1",
                game=Game.POKEMON, language="jp"),
    ])
    assert _canonical_of(path, "hinted", "1") is not None


# --- overrides ---------------------------------------------------------------


def test_a_human_override_moves_the_product_into_the_right_group(tmp_path, index):
    """Grouping keys off the *resolved* values, never the raw derived ones.

    Otherwise curation is write-only: a human fixes a set code in Phase 5 and
    the product stays in the wrong group (or in none) regardless.
    """
    path = tmp_path / "history.db"
    _record(path, index, "shopA", [Product(
        id="1", name="Display 36 Boosters - ME05 Nuit Noire [FR]", url="http://a/1",
        game=Game.POKEMON,
    )])
    # A title whose set the classifier cannot read at all — no code, and no set
    # name either, which is 5,413 of the 11,239 live rows.
    _record(path, index, "shopB", [Product(
        id="2", name="Display 36 boosters Pokémon [FR]", url="http://b/2",
        game=Game.POKEMON,
    )])
    grouped = _canonical_of(path, "shopA", "1")
    assert _canonical_of(path, "shopB", "2") is None

    with history.connect(path) as conn:
        conn.execute(
            "UPDATE products SET set_code_override = 'ME05' WHERE site = 'shopB'"
        )
        history.remap(conn)
    assert _canonical_of(path, "shopB", "2") == grouped


# --- merge, tombstones, and locks --------------------------------------------


def _two_groups(tmp_path, index):
    """Two canonicals that a human would look at and call one product."""
    path = tmp_path / "history.db"
    _record(path, index, "shopA", [Product(
        id="1", name="Display 36 Boosters - ME05 Nuit Noire [FR]", url="http://a/1",
        game=Game.POKEMON, price="219,90 €",
    )])
    _record(path, index, "shopB", [Product(
        id="2", name="Demi-Display 18 Boosters ME05 Nuit Noire [FR]", url="http://b/2",
        game=Game.POKEMON, price="209,90 €",
    )])
    keep = _canonical_of(path, "shopA", "1")
    drop = _canonical_of(path, "shopB", "2")
    assert keep is not None and drop is not None and keep != drop
    return path, keep, drop


def test_merge_repoints_locks_and_tombstones(tmp_path, index):
    path, keep, drop = _two_groups(tmp_path, index)
    conn = sqlite3.connect(str(path))
    try:
        observations_before = [
            tuple(row) for row in conn.execute(
                "SELECT product_id, price_amount FROM observations ORDER BY id"
            )
        ]
    finally:
        conn.close()

    with history.connect(path) as conn:
        assert history.merge(conn, keep, drop) == keep

    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        moved = conn.execute(
            "SELECT canonical_id, canonical_locked FROM products WHERE site = 'shopB'"
        ).fetchone()
        # The dropped canonical is tombstoned, not deleted: its id stays
        # resolvable forever, which is what makes the merge reversible.
        tombstone = conn.execute(
            "SELECT merged_into FROM canonical_products WHERE id = ?", (drop,)
        ).fetchone()[0]
        # Observations hang off (site, site_product_id) and never move, so no
        # merge can rewrite history.
        observations_after = [
            tuple(row) for row in conn.execute(
                "SELECT product_id, price_amount FROM observations ORDER BY id"
            )
        ]
    finally:
        conn.close()

    assert (moved["canonical_id"], moved["canonical_locked"]) == (keep, 1)
    assert tombstone == keep
    assert observations_after == observations_before


def test_a_listing_arriving_after_a_merge_lands_on_the_keeper(tmp_path, index):
    """A merge has to hold against tomorrow's scrape, not just today's rows."""
    path, keep, drop = _two_groups(tmp_path, index)
    with history.connect(path) as conn:
        history.merge(conn, keep, drop)

    _record(path, index, "shopC", [Product(
        id="3", name="Demi-Display 18 Boosters ME05 Nuit Noire [FR]", url="http://c/3",
        game=Game.POKEMON,
    )])
    assert _canonical_of(path, "shopC", "3") == keep


def test_merging_a_group_into_itself_is_a_no_op(tmp_path, index):
    path, keep, drop = _two_groups(tmp_path, index)
    with history.connect(path) as conn:
        history.merge(conn, keep, drop)
        assert history.merge(conn, keep, drop) == keep     # already folded in
        assert history.merge(conn, keep, keep) == keep


def test_merge_refuses_a_canonical_that_does_not_exist(tmp_path, index):
    path, keep, _ = _two_groups(tmp_path, index)
    with history.connect(path) as conn:
        with pytest.raises(ValueError):
            history.merge(conn, keep, 9999)


def test_resolve_canonical_follows_a_chain_of_tombstones(tmp_path, index):
    """A -> B -> C. Reads follow the whole chain, not just the first hop."""
    path = tmp_path / "history.db"
    _record(path, index, "stub", [
        Product(id="1", name="Display 36 Boosters ME05 Nuit Noire [FR]",
                url="http://a/1", game=Game.POKEMON),
        Product(id="2", name="Coffret Dresseur d'Élite ME05 Nuit Noire [FR]",
                url="http://a/2", game=Game.POKEMON),
        Product(id="3", name="Tripack ME05 Nuit Noire [FR]",
                url="http://a/3", game=Game.POKEMON),
    ])
    a = _canonical_of(path, "stub", "1")
    b = _canonical_of(path, "stub", "2")
    c = _canonical_of(path, "stub", "3")
    assert len({a, b, c}) == 3

    with history.connect(path) as conn:
        history.merge(conn, b, a)          # A -> B
        history.merge(conn, c, b)          # B -> C, so A -> B -> C
        assert history.resolve_canonical(conn, a) == c
        assert history.resolve_canonical(conn, b) == c
        assert history.resolve_canonical(conn, c) == c
        assert history.resolve_canonical(conn, None) is None
        # every member ended up on the surviving head, none stranded mid-chain
        assert conn.execute(
            "SELECT COUNT(*) FROM products WHERE canonical_id = ?", (c,)
        ).fetchone()[0] == 3


def test_resolve_canonical_survives_a_corrupt_cycle(tmp_path, index):
    """merge() cannot write one, but a reader must not spin if something else does."""
    path, keep, drop = _two_groups(tmp_path, index)
    with history.connect(path) as conn:
        conn.execute("UPDATE canonical_products SET merged_into = ? WHERE id = ?",
                     (drop, keep))
        conn.execute("UPDATE canonical_products SET merged_into = ? WHERE id = ?",
                     (keep, drop))
        assert history.resolve_canonical(conn, keep) in (keep, drop)


# --- --remap -----------------------------------------------------------------


def test_remap_regroups_only_unlocked_products(tmp_path, index):
    path, keep, drop = _two_groups(tmp_path, index)
    with history.connect(path) as conn:
        history.merge(conn, keep, drop)
        # Without this the test passes for the wrong reason: the locked row's
        # key still derives to `drop`, and `drop` is now a tombstone pointing at
        # `keep`, so resolving it lands on the keeper anyway and deleting the
        # lock check changes nothing. Overriding the type sends the key to a
        # *third*, un-tombstoned group, so only the lock can hold the row here.
        conn.execute(
            "UPDATE products SET product_type_override = 'etb' WHERE site = 'shopB'"
        )

    with history.connect(path) as conn:
        seen, grouped, changed = history.remap(conn)
    # The locked member would otherwise be pulled straight out of the keeper and
    # into a freshly created `etb` group.
    assert (seen, grouped, changed) == (2, 2, 0)
    assert _canonical_of(path, "shopB", "2") == keep


def test_a_lock_survives_both_remap_and_the_live_scrape(tmp_path, index):
    """``canonical_locked`` is a human's answer, and nothing may re-derive it away.

    The live path is the half that matters: ``record_run`` regroups every listing
    it touches, 288 times a day, so a lock it does not honour undoes a Phase 5
    assignment within five minutes of the human making it — silently, because
    the product still has *a* group.

    So the row is pinned to a group its own key does **not** derive to, and no
    tombstone stands between the two: the ``etb`` group stays live, which is what
    makes the assertion about the lock rather than about
    :func:`~scraper.history.resolve_canonical`.
    """
    path = tmp_path / "history.db"
    etb = Product(id="2", name="Coffret Dresseur d'Élite ME05 - Nuit Noire [FR]",
                  url="http://b/2", game=Game.POKEMON, price="49,90 €")
    _record(path, index, "shopA", [Product(
        id="1", name="Display 36 Boosters - ME05 Nuit Noire [FR]", url="http://a/1",
        game=Game.POKEMON, price="219,90 €",
    )])
    _record(path, index, "shopB", [etb])
    display_group = _canonical_of(path, "shopA", "1")
    etb_group = _canonical_of(path, "shopB", "2")
    assert display_group is not None and etb_group not in (None, display_group)

    # A human looks at shopB's listing and says it is really the display.
    with history.connect(path) as conn:
        conn.execute(
            "UPDATE products SET canonical_id = ?, canonical_locked = 1 "
            "WHERE site = 'shopB'",
            (display_group,),
        )

    with history.connect(path) as conn:
        history.remap(conn)
    assert _canonical_of(path, "shopB", "2") == display_group

    _record(path, index, "shopB", [etb])
    assert _canonical_of(path, "shopB", "2") == display_group
    # ...and the group the key points at is still there to have been chosen.
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute(
            "SELECT merged_into FROM canonical_products WHERE id = ?", (etb_group,)
        ).fetchone()[0] is None
    finally:
        conn.close()


def test_a_language_override_moves_the_product_into_the_right_group(tmp_path, index):
    """The third override, and the one with no other way in.

    ``set_code_override`` and ``product_type_override`` both have a derived
    column behind them that a title can also supply. ``language_override`` is
    how a human corrects the one field that is *guessed* for 1,197 live rows —
    a shop that tagged a Japanese import "[FR]" by copy-paste, say — and if the
    key stopped reading it, that correction would be write-only.
    """
    path = tmp_path / "history.db"
    _record(path, index, "shopA", [Product(
        id="1", name="Display 36 Boosters ME05 Nuit Noire [FR]", url="http://a/1",
        game=Game.POKEMON, price="199,90 €",
    )])
    _record(path, index, "shopB", [Product(
        id="2", name="Display 36 Boosters ME05 Nuit Noire [JP]", url="http://b/2",
        game=Game.POKEMON, price="159,90 €",
    )])
    japanese = _canonical_of(path, "shopB", "2")
    assert japanese is not None
    assert _canonical_of(path, "shopA", "1") != japanese

    with history.connect(path) as conn:
        conn.execute(
            "UPDATE products SET language_override = 'jp' WHERE site = 'shopA'"
        )
        history.remap(conn)
    assert _canonical_of(path, "shopA", "1") == japanese


def test_remap_is_idempotent(tmp_path, index):
    path = tmp_path / "history.db"
    _record(path, index, "shopA", [
        Product(id="1", name="Display 36 Boosters - ME05 Nuit Noire [FR]",
                url="http://a/1", game=Game.POKEMON),
        Product(id="2", name="Leafeon", url="http://a/2", game=Game.POKEMON),
    ])
    with history.connect(path) as conn:
        first = history.remap(conn)
        second = history.remap(conn)
    assert first == (2, 1, 0)          # record_run already grouped them
    assert second == first


def test_remap_ungroups_a_product_whose_title_stopped_saying_what_it_is(
    tmp_path, index
):
    """Grouping is derived data: it has to be able to go away again."""
    path = tmp_path / "history.db"
    _record(path, index, "shopA", [Product(
        id="1", name="Display 36 Boosters - ME05 Nuit Noire [FR]", url="http://a/1",
        game=Game.POKEMON,
    )])
    assert _canonical_of(path, "shopA", "1") is not None

    _record(path, index, "shopA", [Product(
        id="1", name="Pokémon Nuit Noire", url="http://a/1", game=Game.POKEMON,
    )])
    assert _canonical_of(path, "shopA", "1") is None


def test_reclassify_and_remap_in_one_invocation_run_both(tmp_path, index, capsys):
    """``--reclassify --remap`` is the useful sequence, and it has to run both.

    Re-deriving the classification is exactly what moves a row between canonical
    products, so the two belong back to back. Asking for both and silently
    getting only the first leaves the grouping a rule-change behind the
    classification — and says nothing about it.
    """
    path = tmp_path / "history.db"
    _record(path, index, "shopA", [Product(
        id="1", name="Display 36 Boosters - ME05 Nuit Noire [FR]", url="http://a/1",
        game=Game.POKEMON, price="219,90 €",
    )])
    # Wind the row back to what it looks like before a classifier rule lands:
    # no derived classification, and therefore no group.
    with history.connect(path) as conn:
        conn.execute(
            "UPDATE products SET set_code = NULL, product_type = NULL, "
            "cls_language = NULL, classifier_version = 0, canonical_id = NULL"
        )
    assert _canonical_of(path, "shopA", "1") is None

    assert history.main(["--reclassify", "--remap", "--state-dir", str(tmp_path)]) == 0
    out = capsys.readouterr().out
    assert "Reclassified" in out and "Remapped" in out
    assert _canonical_of(path, "shopA", "1") is not None


def test_backfill_runs_whichever_other_flags_came_with_it(tmp_path, index, capsys):
    """Every combination of the three flags has to run every step it names.

    ``--backfill`` is the *first* step of the only sequence that seeds a box
    from scratch: ``backfill_from_state`` goes through ``record_run`` without a
    set registry, so the rows it writes start unclassified and ungrouped and
    need ``--reclassify --remap`` behind them. Ordering it last meant
    ``--backfill --remap`` regrouped an empty database, printed a cheerful
    "0 product(s) read" and exited before backfilling anything.
    """
    (tmp_path / "shopA.json").write_text(json.dumps({
        "last_run": T0.isoformat(),
        "products": {
            "1": Product(
                id="1", name="Display 36 Boosters - ME05 Nuit Noire [FR]",
                url="http://a/1", game=Game.POKEMON, price="219,90 €",
            ).snapshot(),
        },
    }), encoding="utf-8")

    argv = ["--backfill", "--reclassify", "--remap", "--state-dir", str(tmp_path)]
    assert history.main(argv) == 0
    out = capsys.readouterr().out
    assert "Backfilled" in out and "Reclassified" in out and "Remapped" in out

    path = tmp_path / "history.db"
    row = _rows(path)[0]
    assert (row["set_code"], row["product_type"]) == ("ME05", "display")
    assert _canonical_of(path, "shopA", "1") is not None


# --- the migration -----------------------------------------------------------


V2_NAME = "Pokémon - Display de 36 Boosters ME5 - Nuit Noire [FR]"


def _v2_database(tmp_path, monkeypatch):
    """A populated schema-v2 database, its schema built by ``history.connect``.

    Same construction as ``tests/test_classify.py::_v1_database`` and for the
    same reason: the schema has to be the shipped ladder with the version pinned
    back, not a hand-rolled CREATE TABLE that can drift from the databases the
    fleet actually has on disk.
    """
    path = tmp_path / "history.db"
    monkeypatch.setattr(history, "SCHEMA_VERSION", 2)
    monkeypatch.setattr(history, "_MIGRATIONS", history._MIGRATIONS[:2])
    with history.connect(path) as conn:
        assert conn.execute("PRAGMA user_version").fetchone()[0] == 2
        conn.execute(
            "INSERT INTO products (site, site_product_id, name, url, game, category, "
            "first_seen_at, last_seen_at, set_code, product_type, cls_language, "
            "pack_count_est, is_lot, confidence, classifier_version) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            ("stub", "42", V2_NAME, "http://stub/42", "pokemon", "", "t", "t",
             "ME05", "display", "fr", 36, 0, classify.HIGH,
             classify.CLASSIFIER_VERSION),
        )
        conn.execute(
            "INSERT INTO observations (product_id, observed_at, price_raw, "
            "price_amount, price_currency, price_eur, availability) "
            "VALUES (1, 't', ?, 219.9, 'EUR', 219.9, 'in_stock')",
            ("219,90 €",),
        )
    monkeypatch.undo()
    return path


def test_migration_three_applies_to_a_populated_v2_database(tmp_path, monkeypatch):
    path = _v2_database(tmp_path, monkeypatch)

    with history.connect(path) as conn:
        version = conn.execute("PRAGMA user_version").fetchone()[0]
        columns = {row[1] for row in conn.execute("PRAGMA table_info(products)")}
        tables = {
            row[0] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }

    assert version == history.SCHEMA_VERSION == 6
    assert "canonical_products" in tables
    assert {"canonical_id", "canonical_locked"} <= columns

    row = _rows(path)[0]
    # The existing row survived intact and starts out ungrouped — filling that
    # in is --remap's job, not the migration's, exactly as v2 left the derived
    # columns to --reclassify.
    assert row["name"] == V2_NAME
    assert row["set_code"] == "ME05"
    assert (row["canonical_id"], row["canonical_locked"]) == (None, 0)

    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute("SELECT COUNT(*) FROM observations").fetchone()[0] == 1
    finally:
        conn.close()


def test_remap_fills_in_a_migrated_database(tmp_path, monkeypatch):
    path = _v2_database(tmp_path, monkeypatch)
    with history.connect(path) as conn:
        assert history.remap(conn) == (1, 1, 1)
    assert _canonical_of(path, "stub", "42") is not None


def test_the_identity_key_ignores_the_pack_count():
    """Deliberate: counts are the least reliable field the classifier derives.

    The containers that genuinely differ (half_display, case, booster_box) are
    already distinct *types*, so a count in the key adds nothing but a way to
    split one product across two groups the moment a shop omits the number —
    and shops omit it constantly.
    """
    base = {
        "game": "pokemon", "set_code": "ME05", "product_type": "display",
        "cls_language": "fr", "is_lot": 0,
    }
    assert history.canonical_key({**base, "pack_count_est": 36}) == (
        history.canonical_key({**base, "pack_count_est": None})
    ) == ("pokemon", "ME05", "display", "fr", None)


# --- the line route: products that belong to no expansion ---------------------
#
# The second identity route (schema v4). Everything below uses the real
# ``data/products.json`` and titles taken verbatim from the live catalogue.


@pytest.fixture(scope="module")
def lines():
    """The real, git-tracked product-line registry."""
    return products.load_registry(config.PRODUCTS_REGISTRY_PATH)


def _record_lines(path, index, lines, site, items):
    saved = {p.id: p.snapshot() for p in items}
    with history.connect(path) as conn:
        history.record_run(conn, site, items, saved, T0, RATES, index, lines)


def _canonical_row(path, canonical_id):
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    try:
        return conn.execute(
            "SELECT * FROM canonical_products WHERE id = ?", (canonical_id,)
        ).fetchone()
    finally:
        conn.close()


def test_one_line_product_groups_across_shops_whatever_its_type(tmp_path, index, lines):
    """The failure this route exists for: the same box, typed three ways.

    ``coffret`` at poke_geek, ``other`` at gamesavenue, ``booster`` at play-in —
    every one of those types is either ungroupable or a different group under
    the set key, and none of the three titles carries a set code at all.
    """
    path = tmp_path / "history.db"
    _record_lines(path, index, lines, "poke_geek", [Product(
        id="1", name="Coffret One Piece Illustration Box Vol.7 [IB-07] – Anglais",
        url="http://a/1", game=Game.ONE_PIECE, price="29,90 €",
    )])
    _record_lines(path, index, lines, "gamesavenue", [Product(
        id="2", name="One Piece Card Game ! Illustration Box [IB-07] - Version Anglaise",
        url="http://b/2", game=Game.ONE_PIECE, price="34,90 €",
    )])
    _record_lines(path, index, lines, "play-in", [Product(
        id="3", name="Illustration Box Vol.7 IB-07 - One Piece EN",
        url="http://c/3", game=Game.ONE_PIECE, price="27,90 €",
    )])

    first = _canonical_of(path, "poke_geek", "1")
    assert first is not None
    assert _canonical_of(path, "gamesavenue", "2") == first
    assert _canonical_of(path, "play-in", "3") == first

    row = _canonical_row(path, first)
    # The set and the type are NULL by construction: the registry named the SKU.
    assert (row["set_code"], row["product_type"]) == (None, None)
    assert row["product_key"] == "OP-ILLUSTRATION-BOX#07"
    assert row["display_name"] == "One Piece Illustration Box vol. 7 [EN]"


def test_two_volumes_of_a_line_are_two_products(tmp_path, index, lines):
    """The ordinal *is* the identity — Vol.7 and Vol.8 are different boxes."""
    path = tmp_path / "history.db"
    _record_lines(path, index, lines, "ultrajeux", [
        Product(id="7", name="Illustration Box [IB-07] - Rayleigh/Shakuyaku EN",
                url="http://a/7", game=Game.ONE_PIECE, price="24,95 €"),
        Product(id="8", name="Illustration Box [IB-08] - Kid/Killer EN",
                url="http://a/8", game=Game.ONE_PIECE, price="24,95 €"),
    ])
    assert _canonical_of(path, "ultrajeux", "7") != _canonical_of(path, "ultrajeux", "8")


def test_a_line_beats_the_set_code_the_shop_printed(tmp_path, index, lines):
    """destocktcg tags its Série 1 coffret ``[ME01]`` — the *boosters* inside it.

    Keyed on that code the coffret joins the ME01 display's price board. The
    line route wins, and the Série 1 coffrets from two shops meet instead.
    """
    path = tmp_path / "history.db"
    _record_lines(path, index, lines, "destocktcg", [Product(
        id="1",
        name="Coffret - Premiers Partenaires - Collection Illustration - Série 1 "
             "- FR - Pokémon [ME01] [ME02]",
        url="http://a/1", game=Game.POKEMON, price="39,90 €",
    )])
    _record_lines(path, index, lines, "play-in", [Product(
        id="2",
        name="Coffret Collection Illustration Premiers Partenaires Série 1 - Pokémon FR",
        url="http://b/2", game=Game.POKEMON, price="34,90 €",
    )])
    # The ME01 display, which the destocktcg coffret must NOT join.
    _record_lines(path, index, lines, "ultrajeux", [Product(
        id="3", name="Display 36 Boosters ME01 - Pokémon FR",
        url="http://c/3", game=Game.POKEMON, price="164,90 €",
    )])

    coffret = _canonical_of(path, "destocktcg", "1")
    assert coffret is not None
    assert _canonical_of(path, "play-in", "2") == coffret
    assert _canonical_of(path, "ultrajeux", "3") not in (None, coffret)
    assert _canonical_row(path, coffret)["product_key"] == (
        "PKM-FIRST-PARTNER-ILLUSTRATION#01"
    )


def test_a_different_packaging_of_a_line_stays_out(tmp_path, index, lines):
    """A tripack of three boosters is not the coffret, at a third of the price.

    The line key carries no type, so the only thing that can keep these apart is
    the refusal — :data:`scraper.history._LINE_UNGROUPABLE_TYPES`.
    """
    path = tmp_path / "history.db"
    _record_lines(path, index, lines, "fantasysphere", [Product(
        id="1",
        name="Tri-Pack - 3 Boosters - Collection Illustration Premiers Partenaires "
             "- Série 1 - Pokémon - FR",
        url="http://a/1", game=Game.POKEMON, price="12,90 €",
    )])
    _record_lines(path, index, lines, "play-in", [Product(
        id="2",
        name="Coffret Collection Illustration Premiers Partenaires Série 1 - Pokémon FR",
        url="http://b/2", game=Game.POKEMON, price="34,90 €",
    )])
    assert _canonical_of(path, "fantasysphere", "1") is None
    assert _canonical_of(path, "play-in", "2") is not None


def test_a_case_of_a_line_stays_out(tmp_path, index, lines):
    """A carton of twelve Illustration Boxes is not an Illustration Box."""
    path = tmp_path / "history.db"
    _record_lines(path, index, lines, "stub", [Product(
        id="1", name="Case de 12 Coffrets - Illustration Box Vol.7 - One Piece EN",
        url="http://a/1", game=Game.ONE_PIECE, price="299,90 €",
    )])
    row = _rows(path)[0]
    assert row["product_type"] == "case"
    assert row["canonical_id"] is None


def test_a_line_with_no_observed_language_stays_out(tmp_path, index, lines):
    """The "French unless stated otherwise" default is refused here as elsewhere.

    ultrajeux tags none of its One Piece titles, and a French default on an
    English-only product line would price it against nothing.
    """
    path = tmp_path / "history.db"
    _record_lines(path, index, lines, "ultrajeux", [Product(
        id="1", name="Illustration Box [IB-07] - Rayleigh/Shakuyaku",
        url="http://a/1", game=Game.ONE_PIECE, price="24,95 €",
    )])
    row = _rows(path)[0]
    assert row["product_key"] == "OP-ILLUSTRATION-BOX#07"
    assert row["canonical_id"] is None


def test_a_lot_of_a_line_stays_out(tmp_path, index, lines):
    path = tmp_path / "history.db"
    _record_lines(path, index, lines, "stub", [Product(
        id="1", name="Lot - Illustration Box Vol.7 EN + Protection Acrylique",
        url="http://a/1", game=Game.ONE_PIECE, price="59,90 €",
    )])
    row = _rows(path)[0]
    assert row["is_lot"] == 1
    assert row["canonical_id"] is None


def test_a_product_key_override_moves_a_listing_and_survives_reclassify(
    tmp_path, index, lines
):
    """The Phase-5 escape hatch, and the rule that keeps ``--reclassify`` safe."""
    path = tmp_path / "history.db"
    _record_lines(path, index, lines, "snooop", [Product(
        id="1", name="Coffret Illustration | One Piece | Vol.7 | 🇬🇧",
        url="http://a/1", game=Game.ONE_PIECE, price="25,90 €",
    )])
    _record_lines(path, index, lines, "royaltcg", [Product(
        id="2", name="One Piece Card Game Illustration Box - EN",
        url="http://b/2", game=Game.ONE_PIECE, price="29,90 €",
    )])
    # royaltcg's title names no volume, so it is a singleton...
    assert _canonical_of(path, "royaltcg", "2") is None
    product_id = [r["id"] for r in _rows(path) if r["site"] == "royaltcg"][0]

    with history.connect(path) as conn:
        target = history.set_overrides(
            conn, product_id, product_key="OP-ILLUSTRATION-BOX#07", lines=lines
        )
    assert target == _canonical_of(path, "snooop", "1")

    # ...and a full re-derivation leaves the human's answer alone.
    with history.connect(path) as conn:
        history.reclassify(conn, index, lines)
    with history.connect(path) as conn:
        history.remap(conn, lines)
    row = [r for r in _rows(path) if r["site"] == "royaltcg"][0]
    assert row["product_key"] is None
    assert row["product_key_override"] == "OP-ILLUSTRATION-BOX#07"
    assert _canonical_of(path, "royaltcg", "2") == target


def test_an_invalid_product_key_override_is_refused(tmp_path, index, lines):
    path = tmp_path / "history.db"
    _record_lines(path, index, lines, "stub", [Product(
        id="1", name="Illustration Box Vol.7 EN", url="http://a/1",
        game=Game.ONE_PIECE, price="25,90 €",
    )])
    with history.connect(path) as conn:
        with pytest.raises(ValueError, match="cl\u00e9 produit"):
            history.set_overrides(conn, 1, product_key="a title someone pasted")


def test_the_two_routes_share_one_table_without_colliding(tmp_path, index, lines):
    """A five-column UNIQUE over NULLable columns is a trap SQLite lets you set.

    NULL is distinct from NULL in a SQLite index, so a plain constraint would
    insert a fresh row for the same line on every single run. The migration uses
    a COALESCE expression index instead; this is what proves it holds.
    """
    path = tmp_path / "history.db"
    for run in range(3):
        _record_lines(path, index, lines, "poke_geek", [Product(
            id="1", name="Coffret One Piece Illustration Box Vol.7 [IB-07] – Anglais",
            url="http://a/1", game=Game.ONE_PIECE, price=f"2{run},90 \u20ac",
        )])
    conn = sqlite3.connect(str(path))
    try:
        assert conn.execute(
            "SELECT COUNT(*) FROM canonical_products"
        ).fetchone()[0] == 1
    finally:
        conn.close()


# --- the guards the review found ---------------------------------------------


def test_reclassify_refuses_to_run_without_an_explicit_registry(tmp_path):
    """Omitting ``lines`` blanks every ``product_key``. It has to be said out loud.

    Two callers reached this by accident — the "Reclassifier maintenant" button
    on ``/admin/sets`` when the app was built without the setting, and
    ``python -m scraper.history --reclassify`` on a box with no
    ``PRODUCTS_REGISTRY_PATH`` — and neither had any way to notice: the command
    reports success, and the un-grouping only shows up as a price board that
    quietly lost half its shops. There is no safe default, so there is no
    default.
    """
    conn = history.connect(tmp_path / "history.db")
    index = classify.load_registry(config.SETS_REGISTRY_PATH)
    try:
        with pytest.raises(ValueError, match="explicit"):
            history.reclassify(conn, index)
        # Passing it — even as ``None`` — is a statement, and is allowed.
        assert history.reclassify(conn, index, lines=None) == (0, 0)
    finally:
        conn.close()


def test_a_canonical_row_that_cannot_be_read_back_leaves_the_row_ungrouped(tmp_path):
    """The insert's conflict target and the read-back must agree, or we say so.

    ``ON CONFLICT (…, COALESCE(set_code, ''), …)`` folds ``''`` onto NULL while
    ``WHERE set_code IS ?`` does not, so a key carrying an empty string would
    insert a row this SELECT cannot see. :func:`scraper.history.canonical_key`
    never produces one, which is why this is reached only by calling the helper
    directly — but the failure mode if it ever were is a ``TypeError`` thrown
    from inside ``record_run``, losing a whole site's history write to a
    subscript on ``None``. Ungrouped is the honest answer.
    """
    conn = history.connect(tmp_path / "history.db")
    try:
        # The NULL-set-code row takes the conflict slot both keys hash to…
        history._canonical_for_key(conn, ("pokemon", None, None, "fr", "SOME-LINE"))
        conn.execute(
            "UPDATE canonical_products SET product_type = 'display', "
            "product_key = NULL WHERE id = 1"
        )
        # …so this INSERT does nothing and its own SELECT then matches no row.
        assert history._canonical_for_key(
            conn, ("pokemon", "", "display", "fr", None)
        ) is None
    finally:
        conn.close()


def test_line_keyed_rows_of_every_coffret_kind_still_group(tmp_path, index, lines):
    """The coffret split must not cost the line route a single member.

    ``coffret`` was never in ``_LINE_UNGROUPABLE_TYPES``, so a line's box typed
    as any of its subtypes has to be admitted too: an ex box, a premium
    collection and an illustration box are all registry lines, and two shops
    typing the same SKU differently (the failure the route exists for) must
    still meet. Even the set-route-ungroupable kinds group here, because the
    registry has already named the SKU.
    """
    path = tmp_path / "history.db"
    cases = [
        ("Coffret Dogrino Ex - Pokémon - FR", "Coffret Dogrino Ex Officiel FR", "ex_box"),
        ("Coffret Collection Premium Ogerpon Ex - Pokémon - FR",
         "Pokémon - Collection Premium Ogerpon Ex - FR", "premium_collection"),
        ("Coffret Illustration One Piece Vol.7 [IB-07] - EN",
         "One Piece Illustration Box Vol.7 IB-07 - EN", "illustration_collection"),
    ]
    for n, (title_a, title_b, kind) in enumerate(cases, start=1):
        game = Game.ONE_PIECE if "One Piece" in title_a else Game.POKEMON
        _record_lines(path, index, lines, "shopA", [Product(
            id=str(n), name=title_a, url=f"http://a/{n}", game=game, price="30,00 €")])
        _record_lines(path, index, lines, "shopB", [Product(
            id=str(n), name=title_b, url=f"http://b/{n}", game=game, price="32,00 €")])
        first = _canonical_of(path, "shopA", str(n))
        assert first is not None, (kind, title_a)
        assert _canonical_of(path, "shopB", str(n)) == first, (kind, title_b)
        row = _canonical_row(path, first)
        assert row["product_key"] and row["product_type"] is None
