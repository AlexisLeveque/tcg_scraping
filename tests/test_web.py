"""The read-only website, over a database built the way the recorder builds one.

Offline by construction: every test writes a fresh SQLite file into ``tmp_path``
through :func:`scraper.history.connect` — same migrations, same schema, same
grouping code as the box — and points a whole application at it with a
``SimpleNamespace`` config. No network, no ``state/``, no secrets.

The fixture is small but it is not simple. Each row in it is a shape the live
catalogue actually produces and that a naive query gets wrong:

* a group whose **cheapest listing is sold out** (gamma at 150 €), so "prix
  mini" and "plus bas" must disagree — 190 € and 150 €;
* a grouped, priced member that is **``coming_soon``** and cheaper than
  everything buyable (epsilon), so every place that means "orderable" has to
  refuse it: it is the shape that, widened on the live board, answers "ME05
  display = 195,90 €" with a listing nobody can buy;
* a group whose only member is a **pre-order**, so "achetable" cannot quietly
  narrow to "in stock";
* a listing priced in **CHF**, so nothing may rank on ``price_amount`` — and a
  second one whose CHF *amount* is the smallest number in the whole singleton
  board while its EUR *price* is not;
* a listing whose **price is unparseable** ("Prix bientôt disponible"), so
  ``price_amount`` is NULL while ``price_raw`` survives;
* a product **never observed at all**, so every join to ``observations`` has to
  be a LEFT one;
* a listing **not seen for five days**, so the staleness badge has something to
  fire on, and one whose availability is **``unknown``**, which is neither
  orderable nor "rupture";
* names containing a literal ``%`` and a literal backslash, so the ``LIKE``
  escaping has something to be wrong about;
* a **merged-away** canonical group, so every read has to follow the tombstone.

Every timestamp comes from :data:`NOW`, and the application is built with
``clock=lambda: NOW`` — the same instant the fixture is dated from. Without that
the staleness assertions here were being decided by the wall clock, which made
them pass in August and fail in October.
"""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from scraper import classify, history, models
from web import images, queries
from web.app import create_app

#: The instant the whole fixture — and the whole application under test — is
#: dated from. Every ``iso(...)`` offset is relative to it and every staleness
#: comparison is made against it, so these tests answer the same way in 2027.
NOW = datetime(2026, 8, 21, 12, 0, tzinfo=timezone.utc)


def iso(offset_hours=0):
    return (NOW + timedelta(hours=offset_hours)).isoformat()


# --- fixture -----------------------------------------------------------------


def _add_product(conn, **kw):
    """Insert one ``products`` row and group it with the real grouping code.

    Deliberately routed through :func:`scraper.history.map_canonical` rather
    than writing ``canonical_id`` by hand: the point of these tests is the site,
    but the site's whole premise is that the grouping means something, and a
    hand-written id would let the fixture disagree with Phase 3.
    """
    row = {
        "site": "alpha", "site_product_id": "x", "name": "Produit",
        "url": "https://exemple.test/x", "game": "pokemon", "category": "",
        "language": None, "image_url": None,
        "first_seen_at": iso(-72), "last_seen_at": iso(),
        "set_code": None, "product_type": None, "cls_language": None,
        "pack_count_est": None, "is_lot": 0, "confidence": "low",
        "classifier_version": 1,
        "set_code_override": None, "product_type_override": None,
        "language_override": None,
    }
    row.update(kw)
    columns = ", ".join(row)
    conn.execute(
        f"INSERT INTO products ({columns}) VALUES ({', '.join('?' * len(row))})",
        list(row.values()),
    )
    product_id = conn.execute("SELECT last_insert_rowid()").fetchone()[0]
    history.map_canonical(conn, product_id)
    return product_id


def _observe(conn, product_id, *, at, raw=None, amount=None, currency=None,
             eur=None, availability="in_stock"):
    conn.execute(
        "INSERT INTO observations (product_id, observed_at, price_raw, "
        "price_amount, price_currency, price_eur, availability) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (product_id, at, raw, amount, currency, eur, availability),
    )


@pytest.fixture()
def db(tmp_path):
    """A miniature but realistically-shaped history database."""
    path = tmp_path / "history.db"
    conn = history.connect(path)

    ids = {}
    display = dict(set_code="ME05", product_type="display", cls_language="fr")

    # --- group A: one display, four shops, four different situations --------
    ids["alpha_me05"] = _add_product(
        conn, site="alpha", site_product_id="me05", name="Display ME05 FR",
        url="https://alpha.test/me05",
        # The lowest id in the group and *not* the photo the board shows: its
        # host cannot be asked for a thumbnail, and beta's Shopify one can.
        image_url="https://alpha.test/img/me05.jpg", **display,
    )
    _observe(conn, ids["alpha_me05"], at=iso(-48), amount=210.0,
             currency="EUR", eur=210.0, raw="210,00 €")
    _observe(conn, ids["alpha_me05"], at=iso(-2), amount=200.0,
             currency="EUR", eur=200.0, raw="200,00 €")

    # last_seen_at == the observation's timestamp: the fleet has not been served
    # this listing since the change it recorded, so the chart must stop there
    # instead of drawing the price forward.
    ids["beta_me05"] = _add_product(
        conn, site="beta", site_product_id="me05", name="ME05 Display Nuit Noire",
        url="https://beta.test/me05", last_seen_at=iso(-5),
        # Resizable, so this is the group's photograph despite a higher id.
        image_url="https://cdn.shopify.com/s/files/1/1/beta.png?v=7", **display,
    )
    _observe(conn, ids["beta_me05"], at=iso(-5), amount=190.0, currency="EUR",
             eur=190.0, raw="190,00 €", availability="preorder")

    # The group's record low, 150 €, is *history*: gamma has since gone out of
    # stock at 175 €. So the cheapest current row is still one nobody can buy
    # (175 € vs beta's buyable 190 €), and the lowest-ever figure is a price no
    # current observation carries at all.
    ids["gamma_me05"] = _add_product(
        conn, site="gamma", site_product_id="me05", name="Display ME05 lot_2",
        url="https://gamma.test/me05",
        image_url="https://gamma.test/img/me05.jpg", **display,
    )
    _observe(conn, ids["gamma_me05"], at=iso(-30), amount=150.0, currency="EUR",
             eur=150.0, raw="150,00 €")
    _observe(conn, ids["gamma_me05"], at=iso(-20), amount=175.0, currency="EUR",
             eur=175.0, raw="175,00 €", availability="out_of_stock")

    # Priced in CHF: nothing may sort or compare on price_amount.
    ids["suisse_me05"] = _add_product(
        conn, site="suisse", site_product_id="me05", name="Display ME05 FR",
        url="https://suisse.test/me05", **display,
    )
    _observe(conn, ids["suisse_me05"], at=iso(-6), amount=180.0, currency="CHF",
             eur=190.80, raw="180.00 CHF")

    # Announced but not open: cheaper than anything buyable (155 €), and its CHF
    # *amount* (145) is below the group's all-time low in euros (150). One row,
    # three traps: "prix mini" must ignore it because you cannot order it,
    # "plus bas" must count it in euros and therefore still answer 150 €, and
    # "n achetables" must not count it either.
    ids["epsilon_me05"] = _add_product(
        conn, site="epsilon", site_product_id="me05", name="Display ME05 FR",
        url="https://epsilon.test/me05", **display,
    )
    _observe(conn, ids["epsilon_me05"], at=iso(-8), amount=145.0, currency="CHF",
             eur=155.0, raw="145.00 CHF", availability="coming_soon")

    # --- group B: one shop, a price that has tripled since its record low ---
    # The group whose "prix mini" and "plus bas" disagree in the *other*
    # direction from ME05's — which is what makes the two sorts distinguishable.
    ids["alpha_op16"] = _add_product(
        conn, site="alpha", site_product_id="op16", name="Booster OP16 EN",
        url="https://alpha.test/op16", game="one_piece",
        # ``booster_box`` and not ``booster``: the underscore in the slug is
        # what a search for "_" must find, and what an unescaped LIKE turns
        # into a wildcard.
        set_code="OP16", product_type="booster_box", cls_language="en",
    )
    _observe(conn, ids["alpha_op16"], at=iso(-60), amount=5.0, currency="EUR",
             eur=5.0, raw="5,00 €")
    _observe(conn, ids["alpha_op16"], at=iso(-1), amount=300.0, currency="EUR",
             eur=300.0, raw="300,00 €")

    # --- group E: one shop, one observation, nothing else -------------------
    # The only group whose single member is a *pre-order*: "achetable" has to
    # mean pre-order-or-in-stock, and a filter that quietly narrowed to "in
    # stock" would drop exactly this row — the one a buyer most wants to see.
    ids["delta_st01"] = _add_product(
        conn, site="delta", site_product_id="st01", name="Deck ST01 FR",
        url="https://delta.test/st01", game="one_piece", last_seen_at=iso(-10),
        set_code="ST01", product_type="deck", cls_language="fr",
    )
    _observe(conn, ids["delta_st01"], at=iso(-10), amount=25.0, currency="EUR",
             eur=25.0, raw="25,00 €", availability="preorder")

    # --- groups C and D: the merge --------------------------------------
    ids["alpha_ev01"] = _add_product(
        conn, site="alpha", site_product_id="ev01", name="ETB EV01 JP",
        url="https://alpha.test/ev01",
        set_code="EV01", product_type="etb", cls_language="jp",
    )
    _observe(conn, ids["alpha_ev01"], at=iso(-4), amount=60.0, currency="EUR",
             eur=60.0, raw="60,00 €")
    ids["beta_ev01"] = _add_product(
        conn, site="beta", site_product_id="ev01", name="ETB EV01 KR",
        url="https://beta.test/ev01",
        set_code="EV01", product_type="etb", cls_language="kr",
    )
    _observe(conn, ids["beta_ev01"], at=iso(-4), amount=40.0, currency="EUR",
             eur=40.0, raw="40,00 €")

    # --- the ungrouped tail -------------------------------------------------
    # The "100%" in the name is load-bearing: it is what a search for "%" must
    # find, and what an unescaped LIKE would drown in the whole catalogue.
    ids["coffret"] = _add_product(
        conn, site="alpha", site_product_id="coffret",
        name="Coffret surprise Pokémon 100% VF", url="https://alpha.test/coffret",
        image_url="https://cdn.shopify.com/s/files/1/1/coffret.png?v=3",
        product_type="coffret", cls_language="fr",
    )
    _observe(conn, ids["coffret"], at=iso(-3), amount=30.0, currency="EUR",
             eur=30.0, raw="30,00 €")

    # An ungrouped CHF listing: 28 is the smallest *number* on the singleton
    # board and 32 € is not the smallest *price*, so the band and the price sort
    # both have something to get wrong.
    ids["suisse_coffret"] = _add_product(
        conn, site="suisse", site_product_id="coffret", name="Coffret suisse",
        url="https://suisse.test/coffret", product_type="coffret",
        cls_language="fr",
    )
    _observe(conn, ids["suisse_coffret"], at=iso(-3), amount=28.0,
             currency="CHF", eur=32.0, raw="28.00 CHF")

    # The backslash is the other half of the LIKE-escaping test: with the
    # ESCAPE clause dropped, "\%" stops meaning "a literal %" and starts
    # meaning "a backslash, then anything" — which finds this row instead.
    ids["sans_prix"] = _add_product(
        conn, site="beta", site_product_id="sansprix",
        name="Display mystère A\\B", url="https://beta.test/sansprix",
    )
    _observe(conn, ids["sans_prix"], at=iso(-3), raw="Prix bientôt disponible",
             availability="coming_soon")

    ids["jamais_vu"] = _add_product(
        conn, site="gamma", site_product_id="jamais",
        name="Produit jamais relevé", url="https://gamma.test/jamais",
    )

    # Availability the scraper could not parse: neither orderable nor "rupture".
    ids["perime"] = _add_product(
        conn, site="gamma", site_product_id="perime", name="Vieille annonce",
        url="https://gamma.test/perime", last_seen_at=iso(-120),
    )
    _observe(conn, ids["perime"], at=iso(-120), amount=99.0, currency="EUR",
             eur=99.0, raw="99,00 €", availability="unknown")

    conn.commit()

    canonicals = {
        name: conn.execute(
            "SELECT canonical_id FROM products WHERE id = ?", (pid,)
        ).fetchone()[0]
        for name, pid in ids.items()
    }
    keep, drop = canonicals["alpha_ev01"], canonicals["beta_ev01"]
    history.merge(conn, keep, drop)
    conn.commit()

    conn.close()
    return SimpleNamespace(
        path=path, ids=ids, canonicals=canonicals, merge_keep=keep, merge_drop=drop
    )


@pytest.fixture()
def client(db, tmp_path):
    app = create_app(
        SimpleNamespace(
            HISTORY_DB_PATH=db.path,
            SETS_REGISTRY_PATH=tmp_path / "no-such-registry.json",
        ),
        # The fixture's clock, not the machine's. ``is_stale`` is a comparison
        # against *now*, so leaving the templates on the wall clock made
        # "périmée" appear on a fresh fixture row two days after this file was
        # written — a test that fails on a date rather than on a change.
        clock=lambda: NOW,
    )
    return TestClient(app, raise_server_exceptions=False)


def _conn(db):
    from web import db as webdb

    return webdb.connect(db.path)


def _compte(html: str) -> int:
    """The "N produits" figure the list page prints — the number under test."""
    match = re.search(r'class="compte">\s*(\d+)', html)
    assert match, html[:500]
    return int(match.group(1))


def _links(html: str, prefix: str) -> list[int]:
    return [int(n) for n in re.findall(rf'href="{prefix}(\d+)"', html)]


def _bascule(html: str) -> str:
    """The board-toggle link's href."""
    match = re.search(r'id="bascule"[^>]*href="([^"]*)"', html)
    assert match, html[:800]
    return match.group(1)


def _tbody(html: str) -> str:
    """Just the cards (the board's rows).

    The filter form renders every set code and every language as ``<option>``
    text, so "ZZ01 is on the page" is satisfied by the dropdown alone — which is
    how a template reverted to the raw columns kept a green suite. An assertion
    about what a *row* says has to look only at the rows.
    """
    match = re.search(r'<ul class="cartes">(.*?)</ul>', html, re.S)
    assert match, html[:500]
    return match.group(1)


# --- the fixture itself is worth asserting -----------------------------------


def test_fixture_groups_the_way_phase_3_does(db):
    """Four shops' ME05 displays are one group; the coffret is not grouped."""
    assert len({
        db.canonicals[name]
        for name in ("alpha_me05", "beta_me05", "gamma_me05", "suisse_me05")
    }) == 1
    assert db.canonicals["coffret"] is None
    assert db.canonicals["sans_prix"] is None


# --- the list page -----------------------------------------------------------


def test_list_renders_every_group_once(client, db):
    response = client.get("/")
    assert response.status_code == 200
    # 4 live groups; the merged-away one must not appear as a fifth.
    assert _compte(response.text) == 4
    assert sorted(set(_links(response.text, "/p/"))) == sorted(
        {db.canonicals["alpha_me05"], db.canonicals["alpha_op16"],
         db.canonicals["delta_st01"], db.merge_keep}
    )


def test_prix_mini_is_the_cheapest_buyable_not_the_cheapest_row(client, db):
    """The 150 € listing is sold out, so 190 € is the price and 150 € the record.

    This is the assertion the whole "prix mini" definition exists for: a query
    that took ``MIN(price_eur)`` over the group would answer 150 € to someone
    who cannot buy it at any price.
    """
    conn = _conn(db)
    rows, _ = queries.list_canonicals(conn, {}, "prix", 1)
    conn.close()
    group = next(r for r in rows if r["set_code"] == "ME05")
    assert group["prix_min"] == pytest.approx(190.0)
    assert group["plus_bas"] == pytest.approx(150.0)
    assert group["n_sites"] == 5
    # alpha, beta, suisse — not gamma (sold out) and not epsilon (announced).
    assert group["n_dispo"] == 3
    # And the cheapest *current* row is epsilon's 155 €, which is announced but
    # not open: a MIN over all latest observations answers 155 € for a product
    # whose real floor today is 190 €. That is the whole reason the aggregate
    # carries a CASE instead of a bare MIN.
    conn = _conn(db)
    cheapest_row = conn.execute(
        "SELECT MIN(o.price_eur) FROM products p JOIN observations o "
        "ON o.id = (SELECT MAX(id) FROM observations WHERE product_id = p.id) "
        "WHERE p.set_code = 'ME05'"
    ).fetchone()[0]
    conn.close()
    assert cheapest_row == pytest.approx(155.0)


def test_prix_mini_ranks_in_eur_not_in_the_shop_currency(client, db):
    """210 CHF is 222,60 € and must never be read as "210, same as alpha"."""
    conn = _conn(db)
    members = queries.canonical_members(conn, db.canonicals["alpha_me05"])
    conn.close()
    by_site = {row["site"]: row for row in members}
    assert by_site["suisse"]["prix"] == pytest.approx(180.0)
    assert by_site["suisse"]["devise"] == "CHF"
    assert by_site["suisse"]["prix_eur"] == pytest.approx(190.80)
    # 180 is the smallest *number* in the group and 190,80 € the second dearest
    # *price*. Ordering on price_amount would put suisse second; on price_eur it
    # comes third, which is where a buyer's money actually puts it.
    assert [row["site"] for row in members] == [
        "epsilon", "gamma", "beta", "suisse", "alpha"
    ]

    conn = _conn(db)
    rows, _ = queries.list_canonicals(conn, {}, "prix", 1)
    conn.close()
    group = next(r for r in rows if r["set_code"] == "ME05")
    assert group["prix_min"] == pytest.approx(190.0)   # beta, in EUR
    assert group["prix_min"] != pytest.approx(180.0)   # …not suisse's CHF number


def test_detail_shows_the_original_currency_next_to_the_conversion(client, db):
    response = client.get(f"/p/{db.canonicals['alpha_me05']}")
    assert "180.00\u00a0CHF" in response.text
    assert "190,80" in response.text


@pytest.mark.parametrize(
    "query, expected",
    [
        ("", 4),
        ("game=pokemon", 2),
        ("game=one_piece", 2),
        ("type=display", 1),
        ("type=etb", 1),
        ("langue=fr", 2),
        ("langue=jp", 1),
        ("set=ME05", 1),
        ("site=suisse", 1),          # only shop selling into the ME05 group
        ("site=gamma", 1),           # gamma's only grouped listing is the OOS one
        ("dispo=out_of_stock", 1),   # …and it is the only OOS member anywhere
        ("dispo=preorder", 2),       # beta's ME05 and delta's whole ST01 group
        ("dispo=coming_soon", 1),    # epsilon's, inside the ME05 group
        # Every group has something you can order today — including ST01, whose
        # only member is a pre-order. Narrowing "achetable" to "en stock" loses
        # it.
        ("dispo=disponible", 4),
        ("prix_max=30", 1),          # the 25 € deck
        ("prix_min=100", 2),         # the 190 € display and the 300 € booster
        ("prix_min=1000", 0),
        ("q=ME05", 1),
        ("q=inexistant", 0),
    ],
)
def test_filters_narrow_the_list(client, query, expected):
    response = client.get(f"/?{query}")
    assert response.status_code == 200
    assert _compte(response.text) == expected


def test_search_treats_like_wildcards_as_literal_text(client, db):
    """A "%" in the box must find a "%", not everything.

    The search is a ``LIKE``, so an unescaped ``%`` or ``_`` from the query
    string is a wildcard: "%" would return the entire catalogue and "_" every
    ``booster_box`` group, both of them silently — the page still looks like a
    search result. On the live board "_" alone matched 117 groups on the
    underscore in their type slug, which is the correct answer only because the
    escaping is there.
    """
    assert _compte(client.get("/?q=%25").text) == 0
    assert _compte(client.get("/?q=%25ME05%25").text) == 0
    assert _compte(client.get("/?q=ME05").text) == 1

    # "_" is the wildcard nobody notices. Escaped, it finds the two groups that
    # contain a literal underscore — one in its stored name (the ``booster_box``
    # slug, which 117 live groups share) and one only in a shop's title
    # ("lot_2"), so both halves of the search have to be escaped, not just the
    # one the first test happens to exercise.
    underscore = client.get("/?q=_")
    assert _compte(underscore.text) == 2
    assert sorted(_links(underscore.text, "/p/")) == sorted(
        [db.canonicals["alpha_op16"], db.canonicals["alpha_me05"]]
    )
    assert _compte(client.get("/?non_classes=1&q=Coffret").text) == 2

    # A literal "%" finds the listing that literally contains one — and only it.
    # Dropping the ``ESCAPE '\'`` clause while keeping the escaping is the
    # subtle version of this bug: the pattern still *looks* escaped, but "\%"
    # now reads as "a backslash, then any text", so the search silently answers
    # with the row whose name contains a backslash instead.
    percent = client.get("/?non_classes=1&q=%25").text
    assert _compte(percent) == 1
    assert "100% VF" in percent
    assert "myst" not in percent


def test_site_filter_selects_groups_not_cheapest_shops(client, db):
    """``site=gamma`` keeps the group gamma sells, even though it is dearest.

    The naive version of this filter aggregates first and then compares the
    winning shop, which silently answers "gamma sells nothing".
    """
    response = client.get("/?site=gamma")
    assert _compte(response.text) == 1
    assert db.canonicals["alpha_me05"] in _links(response.text, "/p/")


@pytest.mark.parametrize(
    "tri, expected",
    [
        # 25 €, 40 €, 190 €, 300 € — what you can pay today.
        ("prix", ["ST01", "EV01", "ME05", "OP16"]),
        # 5 €, 25 €, 40 €, 150 € — what it has ever gone for. A different
        # question, and deliberately a different answer: OP16 sits at its
        # all-time high, and ME05's record was set by a listing that sold out.
        ("plus_bas", ["OP16", "ST01", "EV01", "ME05"]),
        # display_name, which leads with the game label.
        ("nom", ["OP16", "ST01", "EV01", "ME05"]),
    ],
)
def test_sorts_order_the_list(client, db, tri, expected):
    conn = _conn(db)
    rows, _ = queries.list_canonicals(conn, {}, tri, 1)
    conn.close()
    assert [row["set_code"] for row in rows] == expected


def test_sort_by_last_seen_puts_the_quietest_group_last(db):
    conn = _conn(db)
    rows, _ = queries.list_canonicals(conn, {}, "vue", 1)
    conn.close()
    assert rows[-1]["set_code"] == "ST01"


def test_price_sorts_put_unpriced_groups_last(db):
    """A group with nothing buyable is not "the cheapest at NULL €"."""
    conn = _conn(db)
    # Sell out the whole ME05 group so its prix_min goes NULL.
    write = history.connect(db.path)
    write.execute(
        "UPDATE observations SET availability = 'out_of_stock' "
        "WHERE product_id IN (SELECT id FROM products WHERE set_code = 'ME05')"
    )
    write.commit()
    write.close()
    rows, _ = queries.list_canonicals(conn, {}, "prix", 1)
    conn.close()
    assert rows[-1]["set_code"] == "ME05"
    assert rows[-1]["prix_min"] is None
    assert rows[-1]["plus_bas"] == pytest.approx(150.0)


def test_pagination_splits_and_keeps_the_total(client, db):
    conn = _conn(db)
    rows, total = queries.list_canonicals(conn, {}, "nom", 1, per_page=3)
    page2, total2 = queries.list_canonicals(conn, {}, "nom", 2, per_page=3)
    conn.close()
    assert total == total2 == 4
    assert len(rows) == 3 and len(page2) == 1
    assert {r["id"] for r in rows}.isdisjoint({r["id"] for r in page2})


# --- the singletons ----------------------------------------------------------


def test_singleton_toggle_lists_what_the_groups_hide(client, db):
    response = client.get("/?non_classes=1")
    assert response.status_code == 200
    # coffret, suisse_coffret, sans_prix, jamais_vu, perime
    assert _compte(response.text) == 5
    listed = set(_links(response.text, "/produit/"))
    assert db.ids["coffret"] in listed
    assert db.ids["jamais_vu"] in listed


def test_singleton_with_no_observation_still_renders(client, db):
    """A LEFT JOIN, not a JOIN — a never-priced product is review-queue fodder."""
    response = client.get("/?non_classes=1")
    assert "Produit jamais relevé" in response.text
    assert client.get(f"/produit/{db.ids['jamais_vu']}").status_code == 200


def test_unparseable_price_shows_what_the_shop_displayed(client, db):
    response = client.get(f"/produit/{db.ids['sans_prix']}")
    assert response.status_code == 200
    assert "Prix bientôt disponible" in response.text
    assert "bientôt disponible" in response.text  # the availability label


def test_stale_listing_is_badged(client, db):
    fresh = client.get(f"/produit/{db.ids['coffret']}").text
    old = client.get(f"/produit/{db.ids['perime']}").text
    assert "périmée" not in fresh
    assert "périmée" in old


def test_singleton_filters_use_the_resolved_classification(client, db):
    """An override moves a row between filter buckets, exactly like the label."""
    # All four singletons read as French: one because its title said so, three
    # because of effective()'s "French unless the title says otherwise" default.
    assert _compte(client.get("/?non_classes=1&langue=fr").text) == 5
    assert _compte(client.get("/?non_classes=1&langue=jp").text) == 0
    write = history.connect(db.path)
    write.execute(
        "UPDATE products SET language_override = 'jp' WHERE id = ?",
        (db.ids["coffret"],),
    )
    write.commit()
    write.close()
    assert _compte(client.get("/?non_classes=1&langue=fr").text) == 4
    assert _compte(client.get("/?non_classes=1&langue=jp").text) == 1


def test_sql_effective_matches_history_effective():
    """The SQL mirrors of ``history.effective`` agree with it, cell for cell.

    ``web/queries.py`` cannot call ``effective`` from inside a WHERE clause, so
    it restates the ladder in SQL. This walks the whole NULL / empty / present
    matrix through both and fails the moment they diverge — which is what makes
    the duplication safe rather than a time bomb.
    """
    import sqlite3

    conn = sqlite3.connect(":memory:")
    conn.row_factory = sqlite3.Row
    try:
        _assert_effective_matrix(conn)
    finally:
        conn.close()


def _assert_effective_matrix(conn):
    import itertools

    conn.execute(
        "CREATE TABLE products (set_code TEXT, set_code_override TEXT, "
        "product_type TEXT, product_type_override TEXT, cls_language TEXT, "
        "language TEXT, language_override TEXT, product_key TEXT, "
        "product_key_override TEXT)"
    )
    values = (None, "", "x")
    # The language ladder has four rungs and needs the full cross-product; the
    # key pair is an independent two-rung ladder, so it is walked alongside
    # rather than multiplied into it — 3**9 combinations is 20k round-trips for
    # nothing.
    # Distinct sentinels for the key pair, not the shared "x": with the same
    # string in both columns a COALESCE written the wrong way round returns the
    # right answer and the mirror drifts unnoticed. "curated" must win.
    for combo in itertools.product(values, repeat=7):
        for keys in itertools.product((None, "", "derive"), (None, "", "curated")):
            conn.execute("DELETE FROM products")
            conn.execute(
                "INSERT INTO products VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (*combo, *keys),
            )
            row = conn.execute("SELECT * FROM products p").fetchone()
            got = conn.execute(
                f"SELECT {queries.SQL_SET_CODE} AS s, "
                f"{queries.SQL_PRODUCT_TYPE} AS t, "
                f"{queries.SQL_LANGUAGE} AS l, "
                f"({queries.SQL_LANGUAGE_CONFIDENCE}) AS c, "
                f"{queries.SQL_PRODUCT_KEY} AS k FROM products p"
            ).fetchone()
            want = history.effective(row)
            assert (got["s"], got["t"], got["l"], got["c"], got["k"]) == (
                want.set_code or None, want.product_type or None,
                want.language, want.language_confidence,
                want.product_key or None,
            ), (combo, keys)


# --- the detail page ---------------------------------------------------------


def test_detail_lists_every_shop_with_its_own_price(client, db):
    response = client.get(f"/p/{db.canonicals['alpha_me05']}")
    assert response.status_code == 200
    for site in ("alpha", "beta", "gamma", "suisse"):
        assert site in response.text
    assert "190,00" in response.text
    assert "200,00" in response.text


def test_detail_reports_the_lowest_ever_with_its_shop_and_date(client, db):
    """150 € at gamma — a price recorded while the item was already sold out.

    Excluding sold-out observations from this figure was considered and
    rejected: the shop *displayed* that price, and "has it ever been cheaper?"
    is a question about the market, not about today's stock.
    """
    conn = _conn(db)
    lowest = queries.canonical_lowest_ever(conn, db.canonicals["alpha_me05"])
    conn.close()
    assert lowest["prix_eur"] == pytest.approx(150.0)
    assert lowest["site"] == "gamma"
    assert lowest["observed_at"] == iso(-30)
    assert "150,00" in client.get(f"/p/{db.canonicals['alpha_me05']}").text


def test_detail_of_a_group_with_one_shop_and_one_price_renders(client, db):
    response = client.get(f"/p/{db.canonicals['delta_st01']}")
    assert response.status_code == 200
    assert "25,00" in response.text
    assert "1 boutique" in response.text


def test_unknown_canonical_is_a_404(client):
    response = client.get("/p/999999")
    assert response.status_code == 404
    assert "Introuvable" in response.text


# --- the tombstone chain -----------------------------------------------------


def test_merged_away_id_redirects_to_the_keeper(client, db):
    response = client.get(f"/p/{db.merge_drop}", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"/p/{db.merge_keep}"


def test_merged_group_shows_both_shops(client, db):
    """The KR listing followed its group into the JP one and must be listed.

    A query reading ``canonical_id = :head`` passes every other test in this
    file and silently loses this row.
    """
    conn = _conn(db)
    members = queries.canonical_members(conn, db.merge_keep)
    lowest = queries.canonical_lowest_ever(conn, db.merge_keep)
    conn.close()
    assert sorted(row["site"] for row in members) == ["alpha", "beta"]
    assert lowest["prix_eur"] == pytest.approx(40.0)
    assert lowest["site"] == "beta"

    response = client.get(f"/p/{db.merge_keep}")
    assert "beta" in response.text and "40,00" in response.text


def test_merged_group_counts_as_one_row_on_the_list(client, db):
    conn = _conn(db)
    rows, total = queries.list_canonicals(conn, {}, "nom", 1)
    conn.close()
    ids = [row["id"] for row in rows]
    assert db.merge_drop not in ids
    assert db.merge_keep in ids
    keeper = next(row for row in rows if row["id"] == db.merge_keep)
    assert keeper["n_sites"] == 2
    assert keeper["plus_bas"] == pytest.approx(40.0)
    assert total == 4


def test_a_listing_left_pointing_at_a_tombstone_lands_on_the_keeper(client, db):
    """The race ``merge`` cannot close, and the reason reads go through the chain.

    ``history.merge`` repoints the dropped group's members inside its own
    transaction — so immediately afterwards nothing points at the tombstone, and
    a query reading ``canonical_id = :head`` looks correct. But the eight
    recorder threads are outside that transaction: a worker that resolved this
    key a moment before the merge lands its ``UPDATE products SET canonical_id``
    a moment after it, and that listing now hangs off a dead group. It must
    still show up under the keeper — and the next ``--remap`` is not soon
    enough, because the price board is read every day and remapped rarely.
    """
    write = history.connect(db.path)
    product_id = _add_product(
        write, site="gamma", site_product_id="ev01", name="ETB EV01",
        url="https://gamma.test/ev01",
        set_code="EV01", product_type="etb", cls_language="jp",
    )
    write.execute(
        "UPDATE products SET canonical_id = ? WHERE id = ?",
        (db.merge_drop, product_id),
    )
    _observe(write, product_id, at=iso(-2), amount=15.0, currency="EUR",
             eur=15.0, raw="15,00 €")
    write.commit()
    write.close()

    conn = _conn(db)
    members = queries.canonical_members(conn, db.merge_keep)
    lowest = queries.canonical_lowest_ever(conn, db.merge_keep)
    rows, total = queries.list_canonicals(conn, {}, "nom", 1)
    conn.close()

    assert sorted(row["site"] for row in members) == ["alpha", "beta", "gamma"]
    assert lowest["prix_eur"] == pytest.approx(15.0)

    keeper = next(row for row in rows if row["id"] == db.merge_keep)
    assert keeper["n_sites"] == 3
    assert keeper["plus_bas"] == pytest.approx(15.0)
    assert db.merge_drop not in [row["id"] for row in rows]
    assert total == 4

    assert "gamma" in client.get(f"/p/{db.merge_keep}").text


def test_a_corrupt_merge_cycle_does_not_reach_the_board(client, db):
    """Two canonicals tombstoned into each other: neither is a product.

    ``merge`` cannot write this (it resolves both ends first) and
    ``resolve_canonical`` refuses to loop on it, but a hand-edited or
    half-restored database can hold it. The list must neither hang nor show a
    tombstone as if it were a live product — hence the explicit
    ``merged_into IS NULL`` on the outer query, which is the only thing standing
    between a cycle and a phantom row.
    """
    write = history.connect(db.path)
    write.execute(
        "UPDATE canonical_products SET merged_into = ? WHERE id = ?",
        (db.merge_keep, db.canonicals["alpha_op16"]),
    )
    write.execute(
        "UPDATE canonical_products SET merged_into = ? WHERE id = ?",
        (db.canonicals["alpha_op16"], db.merge_keep),
    )
    write.commit()
    write.close()

    conn = _conn(db)
    rows, _ = queries.list_canonicals(conn, {}, "nom", 1)
    conn.close()
    listed = {row["id"] for row in rows}
    assert db.merge_keep not in listed
    assert db.canonicals["alpha_op16"] not in listed
    assert client.get("/").status_code == 200


def test_chained_merge_resolves_to_the_final_keeper(client, db):
    """A → B → C: an id merged twice still lands on the survivor."""
    write = history.connect(db.path)
    write.execute(
        "INSERT INTO canonical_products (game, set_code, product_type, language, "
        "display_name, created_by) VALUES ('pokemon', 'ZZ99', 'display', 'fr', "
        "'Pokémon ZZ99 display [FR]', 'auto')"
    )
    third = write.execute("SELECT last_insert_rowid()").fetchone()[0]
    history.merge(write, third, db.merge_keep)
    write.commit()
    write.close()

    response = client.get(f"/p/{db.merge_drop}", follow_redirects=False)
    assert response.status_code == 302
    assert response.headers["location"] == f"/p/{third}"

    conn = _conn(db)
    members = queries.canonical_members(conn, third)
    conn.close()
    assert sorted(row["site"] for row in members) == ["alpha", "beta"]


# --- the chart payload -------------------------------------------------------


def test_history_json_is_one_step_series_per_listing(client, db):
    response = client.get(f"/api/p/{db.canonicals['alpha_me05']}/historique.json")
    assert response.status_code == 200
    payload = response.json()
    assert payload["id"] == db.canonicals["alpha_me05"]
    assert payload["devise"] == "EUR"
    sites = [entry["site"] for entry in payload["series"]]
    assert sites == ["alpha", "beta", "epsilon", "gamma", "suisse"]

    alpha = next(e for e in payload["series"] if e["site"] == "alpha")
    # Two real change-points, plus the synthetic "still true when last seen" one.
    assert [point["y"] for point in alpha["points"]] == [210.0, 200.0, 200.0]
    assert alpha["points"][-1]["actuel"] is True
    assert alpha["points"][-1]["x"] == alpha["derniere_vue"]


def test_history_json_carries_eur_for_a_chf_listing(client, db):
    payload = client.get(
        f"/api/p/{db.canonicals['alpha_me05']}/historique.json"
    ).json()
    suisse = next(e for e in payload["series"] if e["site"] == "suisse")
    assert suisse["points"][0]["y"] == pytest.approx(190.80)
    assert suisse["points"][0]["devise"] == "CHF"
    assert suisse["points"][0]["montant"] == pytest.approx(180.0)


def test_history_json_does_not_extend_a_listing_past_its_last_sighting(client, db):
    """No synthetic "now" point when the fleet has not seen the listing since.

    alpha was served this morning, so its 200 € step is carried forward to
    ``last_seen_at``. beta was last served at the moment of its own observation,
    so its series ends there — drawing it to today would claim we still see a
    190 € pre-order we have no evidence for.
    """
    payload = client.get(
        f"/api/p/{db.canonicals['alpha_me05']}/historique.json"
    ).json()
    alpha = next(e for e in payload["series"] if e["site"] == "alpha")
    beta = next(e for e in payload["series"] if e["site"] == "beta")
    assert alpha["points"][-1].get("actuel") is True
    assert len(beta["points"]) == 1
    assert "actuel" not in beta["points"][0]


def test_history_json_404s_for_an_unknown_product(client):
    response = client.get("/api/p/999999/historique.json")
    assert response.status_code == 404
    assert response.json() == {"erreur": "introuvable"}


def test_history_json_follows_the_tombstone(client, db):
    payload = client.get(f"/api/p/{db.merge_drop}/historique.json").json()
    assert payload["id"] == db.merge_keep
    assert sorted(e["site"] for e in payload["series"]) == ["alpha", "beta"]


# --- the raw listing page ----------------------------------------------------


def test_listing_page_links_back_to_its_group(client, db):
    response = client.get(f"/produit/{db.ids['beta_me05']}")
    assert response.status_code == 200
    assert f'/p/{db.canonicals["alpha_me05"]}' in response.text
    assert "précommande" in response.text


def test_listing_page_of_a_singleton_says_so(client, db):
    response = client.get(f"/produit/{db.ids['coffret']}")
    assert response.status_code == 200
    assert "non regroupée" in response.text


def test_listing_page_shows_every_observation(client, db):
    response = client.get(f"/produit/{db.ids['alpha_me05']}")
    assert "210,00" in response.text and "200,00" in response.text


def test_unknown_listing_is_a_404(client):
    assert client.get("/produit/999999").status_code == 404


# --- HTMX --------------------------------------------------------------------


def test_assets_are_named_by_their_content(client):
    """A phone kept its cached style.css after a redesign merged, so the new
    cards rendered unstyled as a bulleted list. Every asset URL carries a hash
    of the file, which changes exactly when the file does — and still serves."""
    import hashlib
    from pathlib import Path

    page = client.get("/").text
    static = Path(__file__).resolve().parent.parent / "web" / "static"
    for name in ("style.css", "htmx.min.js"):
        digest = hashlib.sha256((static / name).read_bytes()).hexdigest()[:10]
        url = f"/static/{name}?v={digest}"
        assert url in page, name
        assert client.get(url).status_code == 200
    assert 'href="/static/style.css"' not in page
    # The font is the one exception: its preload must match the stylesheet's
    # @font-face url() byte for byte, or the browser downloads it twice.
    css = (static / "style.css").read_text()
    assert 'url("/static/inter-latin.woff2")' in css
    assert 'rel="preload" href="/static/inter-latin.woff2"' in page


def test_htmx_request_returns_the_fragment_only(client):
    full = client.get("/")
    fragment = client.get("/", headers={"HX-Request": "true"})
    assert fragment.status_code == 200
    assert "<html" in full.text and "<html" not in fragment.text
    assert 'class="cartes"' in fragment.text
    # Same data, both ways round: the fragment is not a second implementation.
    assert _compte(full.text) == _compte(fragment.text)


def test_htmx_fragment_honours_the_filters(client):
    fragment = client.get("/?game=one_piece", headers={"HX-Request": "true"})
    assert _compte(fragment.text) == 2
    assert _compte(client.get("/", headers={"HX-Request": "true"}).text) == 4


# --- degenerate databases ----------------------------------------------------


def test_empty_database_renders_instead_of_500ing(tmp_path):
    path = tmp_path / "vide.db"
    history.connect(path).close()
    client = TestClient(
        create_app(SimpleNamespace(HISTORY_DB_PATH=path, SETS_REGISTRY_PATH=None))
    )
    response = client.get("/")
    assert response.status_code == 200
    assert _compte(response.text) == 0
    assert "Aucun résultat" in response.text
    assert client.get("/?non_classes=1").status_code == 200


def test_missing_database_says_so_rather_than_pretending_to_be_empty(tmp_path):
    client = TestClient(
        create_app(
            SimpleNamespace(
                HISTORY_DB_PATH=tmp_path / "nulle-part.db", SETS_REGISTRY_PATH=None
            )
        )
    )
    response = client.get("/")
    assert response.status_code == 503
    assert "indisponible" in response.text


def test_the_connection_is_read_only(db):
    import sqlite3

    conn = _conn(db)
    with pytest.raises(sqlite3.OperationalError, match="readonly"):
        conn.execute("DELETE FROM observations")
    conn.close()


def test_config_may_derive_the_path_from_state_dir(db, tmp_path):
    """The project's own convention: the filename is history.py's, not a setting."""
    state = tmp_path / "state"
    state.mkdir()
    db.path.rename(state / history.DB_FILENAME)
    client = TestClient(
        create_app(SimpleNamespace(STATE_DIR=state, SETS_REGISTRY_PATH=None))
    )
    assert client.get("/").status_code == 200


# --- the set registry is a nicety, never a dependency ------------------------


def test_set_names_appear_when_the_registry_has_them(db, tmp_path):
    registry = tmp_path / "sets.json"
    registry.write_text(
        json.dumps(
            {
                "version": 1,
                "sets": [
                    {
                        "game": "pokemon", "code": "ME05", "code_aliases": [],
                        "regional_codes": {}, "names": {"fr": ["nuit noire"]},
                        "year": 2026,
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    client = TestClient(
        create_app(
            SimpleNamespace(HISTORY_DB_PATH=db.path, SETS_REGISTRY_PATH=registry)
        )
    )
    assert "Nuit noire" in client.get("/").text
    assert "Nuit noire" in client.get(f"/p/{db.canonicals['alpha_me05']}").text


def test_a_broken_registry_costs_the_names_and_nothing_else(db, tmp_path):
    registry = tmp_path / "sets.json"
    registry.write_text("{ not json", encoding="utf-8")
    client = TestClient(
        create_app(
            SimpleNamespace(HISTORY_DB_PATH=db.path, SETS_REGISTRY_PATH=registry)
        )
    )
    assert client.get("/").status_code == 200


# --- formatting --------------------------------------------------------------


@pytest.mark.parametrize(
    "row, expected",
    [
        ({"prix": 52.9, "devise": "EUR", "prix_eur": 52.9}, "52,90 €"),
        ({"prix": 49.9, "devise": "CHF", "prix_eur": 52.9}, "49.90 CHF ≈ 52,90 €"),
        ({"prix": 10.0, "devise": "USD", "prix_eur": None}, "10.00 USD"),
        ({"prix": None, "devise": None, "price_raw": "Nous consulter"},
         "Nous consulter"),
        ({"prix": None, "devise": None, "price_raw": None}, "—"),
    ],
)
def test_price_rendering_leads_with_what_the_shop_asks(row, expected):
    from web.app import format_price

    assert format_price(row).replace(" ", " ").replace("\xa0", " ") == expected


def test_staleness_is_measured_on_last_seen_not_on_the_observation():
    from web.app import STALE_AFTER, is_stale

    now = datetime(2026, 8, 21, tzinfo=timezone.utc)
    assert not is_stale((now - STALE_AFTER + timedelta(minutes=1)).isoformat(), now)
    assert is_stale((now - STALE_AFTER - timedelta(minutes=1)).isoformat(), now)
    assert not is_stale(None, now)
    assert not is_stale("pas une date", now)


# --- what "achetable" means --------------------------------------------------
#
# One vocabulary with four consumers — the ``dispo=disponible`` filter, the
# "prix mini" aggregate, the "n achetables" badge and the sort that pushes
# unbuyable groups last. Widening any one of them alone is the failure this
# section exists to catch: on the live board it turns "ME05 display FR = 199 €"
# into "= 195,90 €", a shop-tcg listing that says *bientôt disponible*.


def test_the_orderable_vocabulary_is_the_one_the_alerts_use():
    """``queries.ORDERABLE`` is ``models.ORDERABLE``, not a second opinion.

    The website and the Discord alert policy answer the same question — "can
    the owner act on this right now?" — and two hand-maintained lists would
    eventually disagree about ``coming_soon``, which is precisely the state
    that looks buyable and is not.
    """
    assert set(queries.ORDERABLE) == {state.value for state in models.ORDERABLE}
    assert set(queries.DISPO_FILTERS["disponible"]) == set(queries.ORDERABLE)
    # And the SQL the aggregates use is generated from it, not typed again.
    for state in queries.ORDERABLE:
        assert f"'{state}'" in queries.SQL_ORDERABLE
    assert "coming_soon" not in queries.SQL_ORDERABLE
    assert "unknown" not in queries.SQL_ORDERABLE


def test_an_announced_listing_never_becomes_the_price(client, db):
    """epsilon's 155 € is the cheapest current row in the group and irrelevant.

    "Bientôt disponible" is not a price you can pay. It is the cheapest number
    in the ME05 group's current observations, so every aggregate that means
    "orderable" has to step over it — and the all-time low still has to count
    it, in euros, which is why 150 € (gamma's) survives and 145 (epsilon's CHF
    *amount*) never appears.
    """
    conn = _conn(db)
    rows, _ = queries.list_canonicals(conn, {}, "prix", 1)
    conn.close()
    group = next(r for r in rows if r["set_code"] == "ME05")
    assert group["prix_min"] == pytest.approx(190.0)
    assert group["n_dispo"] == 3
    assert group["plus_bas"] == pytest.approx(150.0)

    page = client.get("/").text
    assert "190,00" in page
    assert "155,00" not in page
    assert "145" not in page


def test_a_group_with_nothing_orderable_leaves_the_disponible_filter(client, db):
    """Sell the ME05 group out and it stops being an answer to "achetable"."""
    assert _compte(client.get("/?dispo=disponible").text) == 4
    write = history.connect(db.path)
    write.execute(
        "UPDATE observations SET availability = 'coming_soon' "
        "WHERE product_id IN (SELECT id FROM products WHERE set_code = 'ME05')"
    )
    write.commit()
    write.close()

    assert _compte(client.get("/?dispo=disponible").text) == 3
    conn = _conn(db)
    rows, _ = queries.list_canonicals(conn, {}, "prix", 1)
    conn.close()
    group = next(r for r in rows if r["set_code"] == "ME05")
    assert group["prix_min"] is None
    assert group["n_dispo"] == 0
    # …but the record of what it cost is untouched.
    assert group["plus_bas"] == pytest.approx(150.0)


def test_unknown_availability_is_its_own_bucket(client, db):
    """An unparsed availability is neither "rupture" nor buyable.

    ``perime`` carries ``unknown``. Folding it into ``out_of_stock`` would
    answer "sold out" for a listing whose stock nobody managed to read, and
    folding it into "achetable" would send the owner to a shop on a guess.
    """
    assert _compte(client.get("/?non_classes=1&dispo=unknown").text) == 1
    assert _compte(client.get("/?non_classes=1&dispo=out_of_stock").text) == 0
    assert _compte(client.get("/?non_classes=1&dispo=disponible").text) == 2
    # The board no longer offers a dispo dropdown (2026-11-26: the board is
    # read to find one product); the bucket stays reachable by its URL.


# --- the effective() ladder has to reach the page ----------------------------


def test_an_override_moves_every_label_on_every_page(client, db):
    """A human's correction is what the page prints, on the board and the detail.

    ``history.effective`` is the single place overrides win, and reading the raw
    ``products`` columns anywhere downstream shows the classifier's guess over a
    human's answer — silently, and exactly where a human went to look because
    the guess was wrong.
    """
    write = history.connect(db.path)
    write.execute(
        "UPDATE products SET set_code_override = 'ZZ01', language_override = 'jp' "
        "WHERE id = ?",
        (db.ids["coffret"],),
    )
    write.commit()
    write.close()

    conn = _conn(db)
    raw = conn.execute(
        "SELECT set_code, cls_language FROM products WHERE id = ?",
        (db.ids["coffret"],),
    ).fetchone()
    conn.close()
    # Nothing but the override can be the source of what follows.
    assert raw["set_code"] is None and raw["cls_language"] == "fr"

    board = _tbody(client.get("/?non_classes=1").text)
    assert "ZZ01" in board
    assert "japonais" in board
    assert board.count("fran\u00e7ais") == 4  # the other four singletons

    detail = client.get(f"/produit/{db.ids['coffret']}").text
    assert "ZZ01" in detail
    assert "japonais" in detail
    # …and the row moved buckets, not just labels.
    assert _compte(client.get("/?non_classes=1&set=ZZ01").text) == 1


# --- member filters and group filters compose --------------------------------


@pytest.mark.parametrize(
    "query, expected",
    [
        ("site=alpha", 3),                    # ME05, OP16, EV01
        ("site=alpha&game=one_piece", 1),     # …only OP16 of those
        ("site=alpha&game=pokemon", 2),
        ("site=alpha&type=display&langue=fr", 1),
        ("site=epsilon&game=pokemon", 1),
        ("site=epsilon&game=one_piece", 0),
        ("site=gamma&dispo=out_of_stock", 1),
        ("site=gamma&dispo=preorder", 0),
        ("dispo=preorder&game=one_piece", 1),
        ("dispo=disponible&langue=fr", 2),
        ("q=nuit&game=pokemon", 1),
        ("q=nuit&game=one_piece", 0),
        ("q=nuit&site=alpha", 1),
        ("q=nuit&site=delta", 0),
    ],
)
def test_a_member_filter_and_a_group_filter_are_both_applied(client, query, expected):
    """The two WHERE clauses are bound in the order the SQL text meets them.

    ``site``/``dispo`` filter the membership inside a CTE; ``game``/``set``/
    ``type``/``langue`` filter the groups in the outer query; ``q`` binds in
    both. Every one of those is a positional ``?``, so binding them in the wrong
    order does not raise — it silently asks a different question ("is there a
    shop called one_piece?") and answers zero.
    """
    assert _compte(client.get(f"/?{query}").text) == expected


# --- the search finds the words the page prints ------------------------------


def test_the_search_matches_the_shop_titles_not_only_the_stored_name(client, db):
    """"nuit" is on screen as the set subtitle and in no ``display_name``.

    A group's stored name is derived from its key ("Pokémon ME05 display [FR]"),
    so matching it alone answered nothing for the words a person actually types.
    The shops' own titles carry the set name, and one of them says "Nuit Noire".
    """
    conn = _conn(db)
    names = [row[0] for row in conn.execute("SELECT display_name FROM canonical_products")]
    conn.close()
    assert not any("nuit" in name.lower() for name in names)

    response = client.get("/?q=nuit")
    assert _compte(response.text) == 1
    assert db.canonicals["alpha_me05"] in _links(response.text, "/p/")


def test_the_search_does_not_reprice_the_group_it_finds(client, db):
    """``q`` selects groups; it must not select *members*.

    Matching titles inside the member CTE would have been the shorter patch and
    would mean "cheapest shop whose title happens to contain the word", which is
    a different — and wrong — number.
    """
    conn = _conn(db)
    plain, _ = queries.list_canonicals(conn, {}, "nom", 1)
    found, _ = queries.list_canonicals(conn, {"q": "nuit"}, "nom", 1)
    conn.close()
    me05 = next(r for r in plain if r["set_code"] == "ME05")
    hit = next(r for r in found if r["set_code"] == "ME05")
    assert hit["prix_min"] == me05["prix_min"] == pytest.approx(190.0)
    assert hit["n_sites"] == me05["n_sites"] == 5


# --- the singleton board is a board, not a list ------------------------------


@pytest.mark.parametrize(
    "query, expected",
    [
        ("site=gamma", 2),           # jamais_vu, perime
        ("site=suisse", 1),
        ("site=inexistant", 0),
        ("dispo=coming_soon", 1),
        ("dispo=in_stock", 2),
        ("type=coffret", 2),
        ("prix_max=31", 1),          # 30 €; the 28 CHF listing is 32 €
        ("prix_min=31", 2),          # 32 € and 99 €
        ("game=pokemon&site=alpha", 1),
    ],
)
def test_the_singleton_board_filters_too(client, query, expected):
    """Every filter the form offers has to work on both boards.

    Two thirds of the catalogue is here; a filter that is silently a no-op on
    this board is a filter that lies about most of the data.
    """
    assert _compte(client.get(f"/?non_classes=1&{query}").text) == expected


def test_the_singleton_price_sort_and_band_rank_in_euros(client, db):
    """28.00 CHF is the smallest number on this board and not the lowest price."""
    response = client.get("/?non_classes=1&tri=prix")
    listed = _links(response.text, "/produit/")
    assert listed[0] == db.ids["coffret"]          # 30,00 €
    assert listed[1] == db.ids["suisse_coffret"]   # 28.00 CHF ≈ 32,00 €


def test_the_dropdowns_offer_what_the_board_they_are_on_can_show(client, db):
    """The two boards hold disjoint vocabularies, so they get disjoint options.

    ``canonical_products`` can never contain ``coffret`` — that type is why
    those listings are ungrouped — so offering the groups' dropdown on the
    singleton board made 57% of it unreachable by any click.
    """
    conn = _conn(db)
    groups = queries.filter_options(conn)
    singles = queries.filter_options(conn, singletons=True)
    conn.close()

    assert "coffret" in singles["types"] and "coffret" not in groups["types"]
    assert "display" in groups["types"] and "display" not in singles["types"]
    assert "epsilon" in groups["sites"] and "epsilon" not in singles["sites"]
    # The boards themselves no longer offer type or shop dropdowns
    # (2026-11-26); these vocabularies still back the query-string filters.


def test_the_dropdowns_never_offer_a_merged_away_key(client, db):
    """The KR group was folded into the JP one, so "coréen" is not an option.

    Its ``canonical_products`` row still exists — that is what makes the merge
    reversible — and reading the table without ``merged_into IS NULL`` offers a
    filter whose only possible answer is an empty page.
    """
    conn = _conn(db)
    languages = queries.filter_options(conn)["languages"]
    conn.close()
    assert "jp" in languages
    assert "kr" not in languages
    assert _compte(client.get("/?langue=kr").text) == 0


# --- paging tells the truth --------------------------------------------------


def test_a_page_past_the_end_shows_the_last_page(client, db):
    """"754 produits — page 8/8" over "Aucun résultat" is a bug, not a page.

    The header was computed from the clamped page number while the rows had
    already been fetched at the unclamped offset, so the two halves of the same
    response disagreed — and from the reader's side it looks exactly like an
    empty catalogue.
    """
    conn = _conn(db)
    rows, total = queries.list_canonicals(conn, {}, "nom", 9, per_page=3)
    singles, singles_total = queries.list_singletons(conn, {}, "nom", 99, per_page=2)
    conn.close()
    assert total == 4 and len(rows) == 1        # page 2 of 2
    assert singles_total == 5 and len(singles) == 1

    body = client.get("/?page=9").text
    assert _compte(body) == 4
    assert "Aucun r" not in body
    assert len(_links(body, "/p/")) == 4


@pytest.mark.parametrize("page", ["0", "-1", "99999999999999999999999999"])
def test_an_absurd_page_number_still_renders_a_board(client, page):
    """Including one wider than SQLite's OFFSET, which raises rather than misses."""
    response = client.get(f"/?page={page}")
    assert response.status_code == 200
    assert _compte(response.text) == 4


def test_the_pager_keeps_the_non_classes_toggle():
    """"Next page" must not silently switch board.

    The toggle is not a filter — it chooses which of two boards is being paged —
    so dropping it from the pager's query string sends page 2 of the singletons
    to page 2 of the groups.
    """
    from web.app import _querystring

    query = _querystring({"game": "pokemon"}, "vue", non_classes=True, page=2)
    assert "non_classes=1" in query
    assert "game=pokemon" in query and "tri=vue" in query and "page=2" in query
    assert "non_classes" not in _querystring({}, "vue", non_classes=False, page=2)


def test_a_tie_in_the_sort_key_still_pages_consistently(client, db):
    """Hundreds of live groups share ``prix_min IS NULL``; ties need an order.

    Without the ``id`` tie-break SQLite may return tied rows in any order it
    likes, and "any order it likes" is per execution — so page 2 can repeat a
    row page 1 already showed and drop another entirely.
    """
    write = history.connect(db.path)
    write.execute("UPDATE observations SET availability = 'out_of_stock'")
    write.commit()
    write.close()

    conn = _conn(db)
    everything, total = queries.list_canonicals(conn, {}, "prix", 1)
    assert total == 4
    assert all(row["prix_min"] is None for row in everything)
    assert [row["id"] for row in everything] == sorted(row["id"] for row in everything)

    paged = []
    for page in range(1, 5):
        rows, _ = queries.list_canonicals(conn, {}, "prix", page, per_page=1)
        paged.extend(row["id"] for row in rows)
    conn.close()
    assert paged == [row["id"] for row in everything]


# --- defaults and normalisation ----------------------------------------------


def test_the_default_sort_is_the_most_recently_seen(db):
    """Landing on the board answers "what moved?", not "what is alphabetical?"."""
    conn = _conn(db)
    default = [row["set_code"] for row in queries.list_canonicals(conn, {}, None, 1)[0]]
    by_vue = [row["set_code"] for row in queries.list_canonicals(conn, {}, "vue", 1)[0]]
    by_nom = [row["set_code"] for row in queries.list_canonicals(conn, {}, "nom", 1)[0]]
    conn.close()
    assert default == by_vue
    assert default != by_nom
    assert default[-1] == "ST01"


@pytest.mark.parametrize(
    "query, expected",
    [
        ("set=me05", 1),
        ("set=ME05", 1),
        ("set= me05 ", 1),
        ("type=DISPLAY", 1),
        ("type=display", 1),
        ("game=Pokemon", 2),
        ("langue=FR", 2),
        ("site=ALPHA", 3),
    ],
)
def test_filters_accept_the_case_a_human_types(client, query, expected):
    """Set codes are stored upper-case and everything else lower-case.

    Normalising only ``set`` left ``?type=DISPLAY`` matching nothing while
    ``?set=me05`` worked — a distinction nobody typing a URL can be expected to
    know, and one the dropdowns hide right up until someone shares a link.
    """
    assert _compte(client.get(f"/?{query}").text) == expected


def test_the_price_sort_is_labelled_for_the_board_it_is_on(client):
    """On the singleton board that column is one listing's own price."""
    assert "Prix mini actuel" in client.get("/").text
    assert "Prix mini actuel" not in client.get("/?non_classes=1").text


# --- both price columns describe the same shops ------------------------------


def test_a_shop_filter_narrows_the_history_as_well_as_the_price(client, db):
    """``?site=alpha`` must not show alpha's price beside another shop's record.

    Live, this rendered "prix mini 219,90 € — plus bas 195,90 €" for ultrajeux,
    where 195,90 € was shop-tcg's price and ultrajeux had never been below
    219,90 €. Two columns of one row, drawn from two different populations.
    """
    conn = _conn(db)
    everywhere, _ = queries.list_canonicals(conn, {}, "nom", 1)
    at_alpha, _ = queries.list_canonicals(conn, {"site": "alpha"}, "nom", 1)
    at_gamma, _ = queries.list_canonicals(conn, {"site": "gamma"}, "nom", 1)
    conn.close()

    unfiltered = next(r for r in everywhere if r["set_code"] == "ME05")
    assert (unfiltered["prix_min"], unfiltered["plus_bas"]) == (
        pytest.approx(190.0), pytest.approx(150.0)
    )
    # alpha alone: 210 € then 200 €, and it is still in stock.
    alpha = next(r for r in at_alpha if r["set_code"] == "ME05")
    assert alpha["prix_min"] == pytest.approx(200.0)
    assert alpha["plus_bas"] == pytest.approx(200.0)
    # gamma alone: nothing to buy, and the group's record low is gamma's own.
    gamma = next(r for r in at_gamma if r["set_code"] == "ME05")
    assert gamma["prix_min"] is None
    assert gamma["plus_bas"] == pytest.approx(150.0)


# --- ids SQLite cannot hold --------------------------------------------------


@pytest.mark.parametrize(
    "url",
    [
        "/p/99999999999999999999",
        "/p/9223372036854775808",
        "/produit/99999999999999999999",
    ],
)
def test_an_id_too_wide_for_sqlite_is_a_404(client, url):
    """FastAPI's ``int`` is arbitrary-precision; SQLite's is 64 bits.

    Binding a wider value raises ``OverflowError`` from inside the query rather
    than matching nothing, so these URLs returned 500. They are not "not found
    by accident" — no such row can exist.
    """
    response = client.get(url)
    assert response.status_code == 404
    assert "Introuvable" in response.text


def test_the_chart_endpoint_404s_on_an_id_too_wide_for_sqlite(client):
    response = client.get("/api/p/99999999999999999999/historique.json")
    assert response.status_code == 404
    assert response.json() == {"erreur": "introuvable"}


def test_the_widest_id_sqlite_can_hold_is_merely_absent(client):
    """The boundary is a 404 from the query, not from the guard."""
    assert client.get("/p/9223372036854775807").status_code == 404


@pytest.mark.parametrize("url", ["/?page=abc", "/produit/abc", "/p/abc"])
def test_a_malformed_request_renders_the_site_and_not_a_json_dump(client, url):
    """This is an HTML site read on a phone; FastAPI's 422 body is neither."""
    response = client.get(url)
    assert response.status_code == 404
    assert "Introuvable" in response.text
    assert "<html" in response.text


# --- staleness is measured against a clock the app owns ----------------------


def test_the_staleness_badge_follows_the_apps_clock(db, tmp_path):
    """Same database, same row, two clocks — and only the badge differs.

    The templates used to call ``is_stale`` with no reference time, so the badge
    was decided by the wall clock while the fixture was dated to a fixed day:
    the assertions here passed for two days after they were written and then
    started failing on their own.
    """
    def page(at):
        app = create_app(
            SimpleNamespace(HISTORY_DB_PATH=db.path, SETS_REGISTRY_PATH=None),
            clock=lambda: at,
        )
        client = TestClient(app)
        return (
            client.get(f"/produit/{db.ids['coffret']}").text,
            client.get("/?non_classes=1").text,
        )

    fresh_detail, fresh_board = page(NOW)
    assert "périmée" not in fresh_detail
    assert fresh_board.count("périmée") == 1  # only the five-day-old listing

    later_detail, later_board = page(NOW + timedelta(hours=49))
    assert "périmée" in later_detail
    assert later_board.count("périmée") > 1


def test_the_stale_threshold_is_forty_eight_hours(db):
    """Pinned in hours, not in terms of the constant it is testing.

    ``STALE_AFTER`` is a judgement call — 48h because ``philibert`` runs
    weekdays 08–18h and anything shorter badges it every weekend — so the test
    has to state the number, or it agrees with whatever the constant becomes.
    """
    from web.app import STALE_AFTER, is_stale

    assert STALE_AFTER == timedelta(hours=48)
    assert not is_stale(iso(-47), NOW)
    assert is_stale(iso(-49), NOW)


def test_a_listing_seen_exactly_at_the_threshold_is_not_stale():
    """The comparison is strictly greater: 48h old is not yet "over 48h"."""
    from web.app import STALE_AFTER, is_stale

    assert not is_stale((NOW - STALE_AFTER).isoformat(), NOW)
    assert is_stale((NOW - STALE_AFTER - timedelta(seconds=1)).isoformat(), NOW)


def test_is_stale_refuses_to_invent_a_clock():
    """No default for ``now``: a template that forgets it must fail loudly.

    A default is what let the rendered pages quietly fall back to wall-clock
    time in the first place.
    """
    from web.app import is_stale

    with pytest.raises(TypeError):
        is_stale(iso())


# --- the database can be unreadable in more ways than "absent" ---------------


def test_a_corrupt_database_is_a_503_and_not_a_500(tmp_path):
    """``sqlite3.connect`` is lazy, so "not a database" surfaces on the first
    statement — which used to be outside the guard, and outside the ``close``."""
    bad = tmp_path / "history.db"
    bad.write_bytes(b"ceci n'est pas une base sqlite" * 50)
    client = TestClient(
        create_app(SimpleNamespace(HISTORY_DB_PATH=bad, SETS_REGISTRY_PATH=None)),
        raise_server_exceptions=False,
    )
    response = client.get("/")
    assert response.status_code == 503
    assert "indisponible" in response.text


@pytest.mark.skipif(
    hasattr(__import__("os"), "geteuid") and __import__("os").geteuid() == 0,
    reason="root ignores directory permissions",
)
def test_a_database_in_an_unwritable_directory_is_a_503(tmp_path):
    """A read-only WAL connection still writes the ``-shm`` wal-index.

    So ``ProtectSystem=strict`` with no ``ReadWritePaths`` — the systemd unit
    this app ships with — fails with "attempt to write a readonly database".
    That is a deployment mistake and must render the page that says so.
    """
    import os

    directory = tmp_path / "verrouille"
    directory.mkdir()
    path = directory / "history.db"
    history.connect(path).close()
    os.chmod(directory, 0o555)
    try:
        client = TestClient(
            create_app(SimpleNamespace(HISTORY_DB_PATH=path, SETS_REGISTRY_PATH=None)),
            raise_server_exceptions=False,
        )
        response = client.get("/")
    finally:
        os.chmod(directory, 0o755)
    assert response.status_code == 503
    assert "indisponible" in response.text


def test_a_failed_open_does_not_leak_the_connection(tmp_path):
    """The failure path ran once per request on a broken deployment."""
    from web import db as webdb

    bad = tmp_path / "history.db"
    bad.write_bytes(b"toujours pas une base" * 50)
    for _ in range(50):
        with pytest.raises(webdb.DatabaseUnavailable):
            webdb.connect(bad)


# --- a grouped product the recorder never observed ----------------------------
#
# Not a hypothetical shape. ``history._record_one`` inserts the product and
# groups it (``_upsert_product`` then ``map_canonical``) *before* it parses the
# price, and ``record_run`` catches a per-entry failure and still COMMITs — so a
# snapshot whose ``price`` is not a string leaves a grouped row behind with no
# observation. These build that state with the recorder itself rather than with
# hand-written SQL, because the whole point is that the fleet can produce it.


def _recorded_db(tmp_path, *, unobserved_only: bool):
    """A history database built by :func:`scraper.history.record_run`.

    One ME05 display, listed by ``beta`` with a price the recorder chokes on
    (``parse_price`` does ``raw.lower()``, so a float raises inside the entry)
    — and, unless ``unobserved_only``, a second shop whose listing records
    normally and puts them both in one canonical group.
    """
    import config

    path = tmp_path / "history.db"
    index = classify.load_registry(config.SETS_REGISTRY_PATH)
    rates = {"EUR": 1.0}

    def product(site_product_id, url):
        return models.Product(
            id=site_product_id, name="Display Pokémon ME05 FR", url=url,
            price="149,90 €", availability=models.Availability.IN_STOCK,
            game=models.Game.POKEMON,
        )

    with history.connect(path) as conn:
        if not unobserved_only:
            good = product("me05", "https://alpha.test/me05")
            history.record_run(
                conn, "alpha", [good], {good.id: good.snapshot()}, NOW, rates, index,
            )
        bad = product("me05", "https://beta.test/me05")
        counts = history.record_run(
            conn, "beta", [bad],
            # A float, not a string: the failure the per-entry guard swallows.
            {bad.id: {**bad.snapshot(), "price": 12.5}},
            NOW, rates, index,
        )
        assert counts == (1, 0), counts
        rows = conn.execute(
            "SELECT canonical_id, "
            "(SELECT COUNT(*) FROM observations o WHERE o.product_id = p.id) "
            "FROM products p WHERE p.site = 'beta'"
        ).fetchall()
    # The premise: grouped, and never observed.
    assert [tuple(row) for row in rows] == [(1, 0)], rows
    return path


def _client_over(path):
    """The whole application, over one database file, on the fixture's clock."""
    return TestClient(
        create_app(
            SimpleNamespace(HISTORY_DB_PATH=path, SETS_REGISTRY_PATH=None),
            clock=lambda: NOW,
        ),
        raise_server_exceptions=False,
    )


def test_a_group_whose_only_member_was_never_observed_still_appears(tmp_path):
    """Otherwise it is on neither board — and nothing may be invisible.

    The group is dropped by ``JOIN agg`` when its only member has no
    observation, and the singleton board will not have it either: that board is
    ``p.canonical_id IS NULL``, and this row *is* grouped.
    """
    client = _client_over(_recorded_db(tmp_path, unobserved_only=True))

    groups = client.get("/")
    assert _compte(groups.text) == 1
    assert "/p/1" in _tbody(groups.text)
    # And it is genuinely not hiding on the other board.
    assert _compte(client.get("/?non_classes=1").text) == 0
    # No price and no crash: the empty state, not a 500 or a "0,00 €". Both
    # price columns are aggregates over an empty set of observations.
    row = _tbody(groups.text)
    assert "rien d\'achetable" in row
    assert re.findall(r'class="prix">([^<]*)<', row) == ["—"]
    assert "plus bas" not in row


def test_the_shop_count_on_the_list_matches_the_detail_page(tmp_path):
    """Two shops, one of them never observed. Both pages must say two."""
    client = _client_over(_recorded_db(tmp_path, unobserved_only=False))

    row = _tbody(client.get("/").text)
    detail = client.get("/p/1").text
    assert detail.count("alpha.test") and detail.count("beta.test")
    assert "2 boutiques" in detail or ">2<" in detail
    # The card's shop count.
    assert re.search(r"\b2 boutiques\b", row), row
    # ...and counted as a shop is the *only* thing it is counted as: it carries
    # no price, so neither aggregate moves, and it is not buyable.
    assert "149,90" in row and "1 achetable" in row


# --- the fragment does not pay for the page around it ------------------------


def test_the_htmx_fragment_does_not_build_the_dropdowns(client, monkeypatch):
    """``_liste.html`` never reads ``options``; the search box fires per keystroke.

    Five ``SELECT DISTINCT`` sweeps, 28.7 ms of a 63 ms request on the live
    database, discarded.
    """
    calls = []
    real = queries.filter_options

    def counted(*args, **kwargs):
        calls.append(kwargs.get("singletons"))
        return real(*args, **kwargs)

    monkeypatch.setattr(queries, "filter_options", counted)

    assert client.get("/", headers={"HX-Request": "true"}).status_code == 200
    assert client.get(
        "/?non_classes=1&q=display", headers={"HX-Request": "true"}
    ).status_code == 200
    assert calls == []

    # ...and the full page, which does render them, still asks.
    assert client.get("/").status_code == 200
    assert calls == [False]


# --- the JSON endpoint answers JSON, including when it says no ---------------


def test_the_chart_endpoint_answers_json_for_a_malformed_id(client):
    """``/api/p/0/…`` already answered JSON; ``/api/p/abc/…`` answered HTML.

    Same mistake, two content types, so a consumer calling ``.json()`` broke on
    one of them.
    """
    bad = client.get("/api/p/abc/historique.json")
    absent = client.get("/api/p/0/historique.json")
    assert bad.status_code == absent.status_code == 404
    assert bad.headers["content-type"].startswith("application/json")
    assert bad.json() == absent.json() == {"erreur": "introuvable"}

    # ...and the carve-out does not take the HTML pages with it.
    page = client.get("/produit/abc")
    assert page.status_code == 404
    assert page.headers["content-type"].startswith("text/html")
    assert "Introuvable" in page.text


# --- a database that breaks *after* it opened --------------------------------


def _corrupted_beyond_the_schema(tmp_path):
    """A real database whose header and schema read, and whose tables do not.

    ``web.db.connect`` issues ``SELECT 1 FROM sqlite_schema LIMIT 1`` to force
    the open, and that succeeds here: page 1 is intact. Everything past page 20
    is not, so the first table scan raises ``sqlite3.DatabaseError`` from inside
    a route — the case the connect-time guard structurally cannot catch.
    """
    path = tmp_path / "history.db"
    conn = history.connect(path)
    for n in range(2000):
        conn.execute(
            "INSERT INTO products (site, site_product_id, name, url, game, "
            "category, first_seen_at, last_seen_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            ("alpha", str(n), "Display " * 20 + str(n), f"https://alpha.test/{n}",
             "pokemon", "", iso(-72), iso()),
        )
    # One canonical group, so the API route gets past ``canonical_products``
    # (small and intact) and into the table scan that is not.
    conn.execute(
        "INSERT INTO canonical_products (id, game, set_code, product_type, "
        "language, display_name, created_by) "
        "VALUES (1, 'pokemon', 'ME05', 'display', 'fr', "
        "'Pokémon ME05 display [FR]', 'auto')"
    )
    conn.execute("UPDATE products SET canonical_id = 1 WHERE id = 1")
    conn.commit()
    conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
    conn.close()

    page = 4096
    data = bytearray(path.read_bytes())
    for index in range(20, len(data) // page):
        data[index * page:(index + 1) * page] = b"\xff" * page
    path.write_bytes(bytes(data))
    return path


def test_a_query_that_blows_up_mid_request_is_a_503_and_not_a_500(tmp_path):
    """"Every way it can fail is a 503" was only true of the *open*.

    Corruption deeper than ``sqlite_schema`` sails through ``web.db.connect``
    and raises on the table scan, which used to reach Starlette as an uncaught
    500 with a traceback instead of the French page.
    """
    path = _corrupted_beyond_the_schema(tmp_path)

    import sqlite3

    from web import db as webdb

    # The premise: it opens, and then it does not work.
    conn = webdb.connect(path)
    try:
        with pytest.raises(sqlite3.Error):
            conn.execute("SELECT COUNT(*) FROM products").fetchone()
    finally:
        conn.close()

    client = _client_over(path)
    response = client.get("/")
    assert response.status_code == 503
    assert "indisponible" in response.text
    assert response.headers["content-type"].startswith("text/html")


def test_a_broken_database_answers_json_on_the_api(tmp_path):
    """Same rule as the 404s: a machine endpoint stays machine-readable."""
    client = _client_over(_corrupted_beyond_the_schema(tmp_path))
    # An id the (intact) canonical_products table cannot answer for would be a
    # plain 404; this one exists, so the route reaches the broken pages.
    response = client.get("/api/p/1/historique.json")
    assert response.status_code == 503
    assert response.headers["content-type"].startswith("application/json")
    assert response.json()["erreur"] == "base de données indisponible"


# --- the board toggle keeps the question the reader was asking ---------------


def test_the_board_toggle_carries_the_filters_that_mean_the_same_thing(client):
    """A bare ``href="/"`` landed on the unfiltered board of 7,747 rows.

    ``set``/``type``/``langue`` are the exception and are dropped on purpose:
    the two boards' vocabularies are disjoint by construction — ``coffret`` is
    a type ``canonical_products`` can never hold — so carrying them across
    would land the reader on an empty board instead of an unfiltered one.
    """
    query = "?site=alpha&dispo=disponible&q=display&prix_max=250&game=pokemon"
    link = _bascule(client.get(f"/{query}").text)

    for expected in ("site=alpha", "dispo=disponible", "q=display",
                     "prix_max=250.0", "game=pokemon", "non_classes=1"):
        assert expected in link, link

    # Back the other way, the toggle drops ``non_classes`` and the board's own
    # vocabulary, and keeps everything else.
    back = _bascule(client.get(f"/{query}&non_classes=1&type=coffret&set=ME05").text)
    assert "non_classes" not in back
    assert "type=" not in back and "set=" not in back and "langue=" not in back
    assert "site=alpha" in back and "q=display" in back and "game=pokemon" in back


def test_the_toggle_follows_an_htmx_filter_change(client):
    """The link lives outside the swapped region, so the fragment re-sends it.

    Without that, typing in the search box (which never reloads the form)
    leaves the toggle pointing at whatever the page was first loaded with.
    """
    fragment = client.get("/?q=display&site=alpha", headers={"HX-Request": "true"})
    link = _bascule(fragment.text)
    assert 'hx-swap-oob="true"' in fragment.text
    assert "q=display" in link and "site=alpha" in link
    # The full page renders exactly one, and never an out-of-band copy.
    full = client.get("/?q=display").text
    assert full.count('id="bascule"') == 1
    assert "hx-swap-oob" not in full


def test_the_reader_waits_for_a_checkpoint_instead_of_failing(db):
    """WAL removes the contention on the data, not the checkpoint's brief lock."""
    from web import db as webdb

    conn = _conn(db)
    try:
        timeout = conn.execute("PRAGMA busy_timeout").fetchone()[0]
    finally:
        conn.close()
    assert timeout == webdb.BUSY_TIMEOUT_MS


# --- product photographs reach the page --------------------------------------
#
# The rules themselves are unit-tested in ``tests/test_web_images.py``; what is
# asserted here is that they survive the templates. Every one of these failed at
# least once while this was being written, and each failure is invisible in a
# passing suite: an image is either there or it is not, and nobody notices a
# missing ``loading="lazy"`` until a phone downloads a hundred originals.


def _images(html: str):
    """Every ``<img>`` on the page, as ``(class, src)``."""
    return re.findall(r'<img class="([^"]*)" src="([^"]+)"', html)


def test_the_board_shows_one_photo_per_group(client, db):
    page = client.get("/").text
    srcs = [src for _, src in _images(page)]
    assert any("beta.png" in src for src in srcs), \
        "group A's photograph is missing from the board"


def test_the_board_prefers_the_resizable_member_not_the_earliest(client, db):
    """alpha is the group's earliest listing and beta is its Shopify one.

    Live, taking the earliest regardless weighed 21.4 MB a page against 7.7 MB
    — and both photographs are of the same product, which is the only reason
    this choice is free to be made on weight at all.
    """
    srcs = [src for _, src in _images(client.get("/").text)]
    assert any("beta.png" in src for src in srcs)
    assert not any("alpha.test/img/me05" in src for src in srcs)


def test_the_boards_photo_does_not_follow_the_filters(client, db):
    """``?site=…`` narrows which listings a group is *priced* from. If it
    narrowed the photograph too, one product would wear different pictures
    depending on how the reader arrived at it."""
    plain = [src for _, src in _images(client.get("/").text)]
    filtered = [src for _, src in _images(client.get("/?site=alpha").text)]
    beta = [s for s in plain if "beta.png" in s]
    assert beta and beta == [s for s in filtered if "beta.png" in s]


def test_shopify_photos_are_asked_for_a_width(client, db):
    srcs = [src for _, src in _images(client.get("/").text)]
    shopify = [s for s in srcs if "cdn.shopify.com" in s]
    assert shopify, "the fixture's Shopify photographs did not render"
    assert all(f"width={images.CARD_WIDTH}" in s for s in shopify)


def test_every_photo_is_lazy_and_sends_no_referrer(client, db):
    """The reader's browser goes out to 36 retailer hosts to draw these. It
    tells none of them which page it was on, and it fetches none of them until
    they are scrolled to."""
    for path in ("/", "/?non_classes=1", f"/p/{db.canonicals['alpha_me05']}"):
        page = client.get(path).text
        for tag in re.findall(r"<img [^>]+>", page):
            assert 'loading="lazy"' in tag, (path, tag)
            assert 'referrerpolicy="no-referrer"' in tag, (path, tag)
            assert 'decoding="async"' in tag, (path, tag)


def test_a_group_with_no_photo_at_all_keeps_its_cell(client, db):
    """Group B (OP16) has no member with a photograph — 9% of listings have
    none. An empty frame and not an absent cell: a row that loses its first
    column takes the grid's alignment with it."""
    page = client.get("/").text
    assert "vignette-vide" in page
    assert page.count("<td") == page.count("</td>")


def test_the_singleton_board_shows_the_listings_own_photo(client, db):
    """No pick to make here — a singleton *is* its own listing, and its photo
    is on the row the board query already returned."""
    srcs = [src for _, src in _images(client.get("/?non_classes=1").text)]
    assert any(
        "coffret.png" in src and f"width={images.CARD_WIDTH}" in src for src in srcs
    )


def test_the_detail_page_leads_with_the_groups_photo(client, db):
    """…at the hero width, and with the product's name as its alt text: here
    the photograph is the page's subject rather than a garnish beside a link."""
    page = client.get(f"/p/{db.canonicals['alpha_me05']}").text
    hero = [(cls, src) for cls, src in _images(page) if "photo" in cls.split()]
    assert len(hero) == 1
    assert "beta.png" in hero[0][1]
    assert f"width={images.HERO_WIDTH}" in hero[0][1]
    assert re.search(r'<img class="photo"[^>]*alt="[^"]+"', page)


def test_the_detail_page_shows_each_shops_own_photo(client, db):
    """The cheapest audit this page can run: these are all meant to be the same
    product, so the odd tile out is either a mis-grouped listing or a shop that
    illustrated its page with the wrong box."""
    page = client.get(f"/p/{db.canonicals['alpha_me05']}").text
    srcs = [src for _, src in _images(page)]
    assert any("alpha.test/img/me05" in s for s in srcs)
    assert any("gamma.test/img/me05" in s for s in srcs)
    # suisse and epsilon have no photograph; their cells are still there.
    assert page.count("vignette-vide") >= 2


def test_a_listing_served_over_http_draws_the_empty_frame(client, db, tmp_path):
    """Mixed content: the public site is https, so an http photograph is
    blocked by the browser and draws a broken tile. The empty frame is the
    honest answer, and it is decided in ``web.images`` rather than per template."""
    import sqlite3

    conn = sqlite3.connect(db.path)
    conn.execute(
        "UPDATE products SET image_url = ? WHERE id = ?",
        ("http://alpha.test/img/coffret.jpg", db.ids["coffret"]),
    )
    conn.commit()
    conn.close()
    srcs = [src for _, src in _images(client.get("/?non_classes=1").text)]
    assert not any(src.startswith("http://") for src in srcs)


def test_each_card_leads_with_its_photo_and_carries_one_link(client, db):
    """The boards are cards read to find one product: the photo comes first,
    and the name is the card's *only* link (stretched over the card by CSS),
    so a screen reader hears one link per product rather than two."""
    for path, prefix in (("/", "/p/"), ("/?non_classes=1", "/produit/")):
        cards = re.findall(r'<li class="carte">(.*?)</li>', _tbody(client.get(path).text), re.S)
        assert cards, path
        for card in cards:
            assert card.index("carte-photo") < card.index("carte-nom"), path
            assert len(re.findall(r"<a\b", card)) == 1, (path, card)
            assert re.search(rf'<a class="carte-nom" href="{prefix}\d+"', card), card


def test_the_dropped_filters_still_apply_and_survive_a_change(client):
    """Type, boutique and dispo left the board's form, not the query string: a
    bookmarked URL still narrows, and the value rides along as a hidden field
    so the next filter change does not widen the board under the reader."""
    page = client.get("/?dispo=disponible&site=alpha").text
    assert 'name="dispo" aria-label' not in page
    assert '<input type="hidden" name="dispo" value="disponible">' in page
    assert '<input type="hidden" name="site" value="alpha">' in page
    plain = client.get("/").text
    assert '<input type="hidden" name="type"' not in plain
    assert 'class="puce-filtre"' not in plain


def test_a_url_only_filter_is_shown_and_removable(client):
    """…and visible while it narrows the board: a chip per filter, whose ✕
    (without JavaScript) leads to the same board minus that one filter."""
    page = client.get("/?dispo=disponible&site=alpha&q=ME05").text
    assert "Boutique : alpha" in page and "Dispo : achetable" in page
    links = re.findall(r'href="([^"]*)" class="puce-retirer"', page)
    assert len(links) == 2
    without_site = next(link for link in links if "dispo=" in link)
    assert "site=" not in without_site and "q=ME05" in without_site


def test_the_nav_marks_the_board_the_route_actually_shows(client):
    """``non_classes=0`` is the grouped board, so "Produits" is the current page."""
    page = client.get("/?non_classes=0").text
    assert re.search(r'<a href="/" class="actif" aria-current="page">Produits</a>', page)
    assert 'aria-current="page">Non classés' not in page
    page = client.get("/?non_classes=1").text
    assert 'class="actif" aria-current="page">Non classés</a>' in page


# --- group_thumbnails: which listings a group's photo may come from ----------


def test_group_thumbnails_answers_per_group(db):
    conn = _conn(db)
    try:
        out = queries.group_thumbnails(
            conn, [db.canonicals["alpha_me05"], db.canonicals["alpha_op16"]]
        )
    finally:
        conn.close()
    assert "beta.png" in out[db.canonicals["alpha_me05"]]
    # OP16's only member has no photograph, so the group is simply absent —
    # the template renders the empty frame from a missing key.
    assert db.canonicals["alpha_op16"] not in out


def test_group_thumbnails_of_nothing_asks_nothing(db):
    conn = _conn(db)
    try:
        assert queries.group_thumbnails(conn, []) == {}
    finally:
        conn.close()


def test_group_thumbnails_follows_the_tombstone_chain(db):
    """A listing that arrives carrying a merged-away key still belongs to the
    keeper — that is the whole contract of ``merged_into``, and a photo lookup
    that stopped at ``canonical_id`` would drop it. Here it is the *only*
    member with a photograph, so the keeper has one or it has none.
    """
    import sqlite3

    conn = sqlite3.connect(db.path)
    conn.execute(
        "INSERT INTO products (site, site_product_id, name, url, game, "
        "canonical_id, image_url, first_seen_at, last_seen_at) "
        "VALUES ('zeta', 'ev01', 'ETB EV01', 'https://zeta.test/ev01', "
        "'pokemon', ?, 'https://zeta.test/img/ev01.jpg', ?, ?)",
        (db.merge_drop, iso(-72), iso()),
    )
    conn.commit()
    conn.close()

    conn = _conn(db)
    try:
        out = queries.group_thumbnails(conn, [db.merge_keep])
    finally:
        conn.close()
    assert out[db.merge_keep] == "https://zeta.test/img/ev01.jpg"


def test_group_thumbnails_ignores_an_empty_string(db):
    """``image_url`` is NULL for a listing whose scraper found no photo, but a
    plugin that yields ``""`` writes an empty string, and ``<img src="">``
    re-requests the page itself."""
    import sqlite3

    conn = sqlite3.connect(db.path)
    conn.execute("UPDATE products SET image_url = '' WHERE id = ?",
                 (db.ids["beta_me05"],))
    conn.commit()
    conn.close()

    conn = _conn(db)
    try:
        out = queries.group_thumbnails(conn, [db.canonicals["alpha_me05"]])
    finally:
        conn.close()
    # Falls back to alpha's — not to the empty string, and not to nothing.
    assert out[db.canonicals["alpha_me05"]] == "https://alpha.test/img/me05.jpg"


def test_a_refused_photo_falls_back_to_the_empty_frame(client, db):
    """Some shops refuse to serve their photographs to a page that is not
    theirs. Measured: ``ludiworld`` answers **403 text/html** to a browser while
    serving the same URL to curl with a 200, and Chrome then blocks it (ORB) —
    17 of 33 tiles on one live review page. Nothing in the database can predict
    that, so the page has to handle it at render time.

    A document-level listener in ``base.html`` and not an ``onerror`` per tag:
    image errors do not bubble (hence the capture phase), there are up to a
    hundred tiles on a board, and a listener on the document also covers the
    rows HTMX swaps in afterwards, which a per-page hook would not.
    """
    page = client.get("/").text
    assert 'document.addEventListener("error"' in page
    assert "vignette-vide" in page.split("<script>")[-1], \
        "the fallback must produce the same empty frame the server renders"
    assert '}, true);' in page, "image errors do not bubble; the listener captures"
