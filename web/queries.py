"""Every SQL statement the site runs. Plain functions, no ORM.

Four things in here are decisions rather than plumbing, and each one is a way
the data would lie if it were done the obvious way.

**1. Observations are change-points, not samples.** ``scraper.history`` appends a
row only when ``(price_amount, price_currency, availability)`` actually moves, so
"the current price" is *the latest observation*, which is routinely days old and
does **not** mean the listing went away. What tells you the listing is still
alive is ``products.last_seen_at``, refreshed on every run the shop actually
served it. Every "current" figure below is therefore ``MAX(observations.id)`` per
product, and staleness is judged on ``last_seen_at`` — never on ``observed_at``.

**2. Money is compared in ``price_eur``, always.** A shop pricing in CHF and one
pricing in EUR are not comparable any other way, and ``price_eur`` was computed
at *observation* time from that day's ECB rate — a historical fact, not a
recomputation (see :mod:`scraper.fx`). The original amount and currency are
carried alongside for display ("49.90 CHF ≈ 52,90 €"), never for ranking. Note
this is website math: the Discord alert thresholds keep their own documented
per-currency behaviour.

**3. "Prix mini" means the cheapest thing you can actually buy.** It is the
minimum ``price_eur`` over the group's members whose *latest* observation is
orderable — pre-order open or in stock. A sold-out listing keeps its last price
in the record, and letting that price win the group would answer "180 €" to
someone who can only pay 210 € today. Groups where nothing is orderable show
"—" and sort last. "Plus bas" is the other question entirely — the lowest
``price_eur`` ever recorded for any member, whatever its availability at the
time — and it is what tells you whether today's price is a good one.

Both are computed over **the same population**: whatever the member filters
(``site``, ``dispo``) selected. Under ``?site=ultrajeux`` the two columns of one
row must both be about ultrajeux, or the page reads "prix mini 219,90 €, plus
bas 195,90 €" for a shop that has never been below 219,90 €. That is why
``bas`` reads the ``member`` CTE rather than re-scanning ``products``.

**4. Every read of a canonical id goes through the tombstone chain.** A merge
does not delete the folded-away group, it points ``merged_into`` at the keeper
(:func:`scraper.history.merge`), so ids stay resolvable and merges stay
reversible. Upwards ("which group is this id really?") reuses
:func:`scraper.history.resolve_canonical`. Downwards ("which products belong to
this group?") has to be a join, so it is the :data:`_FAMILY_CTE` recursive CTE —
the set-based mirror of ``history._merged_into_subtree``. Phase 5 makes merges
routine; a query that reads ``canonical_id = ?`` directly would start silently
losing members the day the owner merges anything.
"""

from __future__ import annotations

import math

from scraper import history, models

from . import images

# --- shared SQL fragments ----------------------------------------------------

#: The latest observation of every product, as ``(product_id, obs_id)``.
#: ``MAX(id)`` and not ``MAX(observed_at)``: two observations can share a
#: timestamp to the microsecond only in a test, but the row id is the insertion
#: order and is what "latest" actually means. Served by ``idx_obs_product``.
_LATEST_CTE = """
latest AS (
  SELECT product_id, MAX(id) AS obs_id FROM observations GROUP BY product_id
)
"""

#: Every canonical id mapped to the live group it resolves to, following
#: ``merged_into`` chains. Anchored on the live heads and walked *downwards*, so
#: a corrupt cycle (impossible by construction, see
#: :func:`scraper.history.resolve_canonical`) is simply never reached rather
#: than looping: it has no live head to start from.
_CANON_CTE = """
canon(id, head) AS (
  SELECT id, id FROM canonical_products WHERE merged_into IS NULL
  UNION
  SELECT cp.id, canon.head
  FROM canonical_products cp JOIN canon ON cp.merged_into = canon.id
)
"""

#: The canonical rows that fold into ``:head`` — the keeper plus everything ever
#: tombstoned into it, transitively. Used to find a group's members.
_FAMILY_CTE = """
family(id) AS (
  SELECT :head
  UNION
  SELECT cp.id FROM canonical_products cp JOIN family ON cp.merged_into = family.id
)
"""

#: A product's canonical id after tombstone resolution. ``COALESCE`` on the raw
#: column so a row pointing into a cycle keeps *a* group rather than vanishing
#: from every listing page.
_RESOLVED_CANONICAL = "COALESCE(canon.head, p.canonical_id)"

# --- history.effective(), expressed in SQL -----------------------------------
#
# These three must agree with :func:`scraper.history.effective` exactly — that
# function is the single place overrides are applied and the single place the
# "French unless the title says otherwise" default lives, and a filter that
# disagreed with the label rendered next to it would be worse than no filter.
# They are duplicated here (and only here) because filtering 11k rows in Python
# to honour an override is not a thing to do per request.
# ``tests/test_web.py::test_sql_effective_matches_history_effective`` walks a
# matrix of NULL / empty / set values through both and asserts they match; that
# test is the contract, so change these two together or not at all.
#
# ``NULLIF(x, '')`` is load-bearing: ``effective`` tests Python truthiness, so an
# empty string falls through to the next rung, while a bare ``COALESCE`` would
# stop on it.
SQL_SET_CODE = "COALESCE(NULLIF(p.set_code_override, ''), NULLIF(p.set_code, ''))"
SQL_PRODUCT_TYPE = (
    "COALESCE(NULLIF(p.product_type_override, ''), NULLIF(p.product_type, ''))"
)
SQL_LANGUAGE = (
    "COALESCE(NULLIF(p.language_override, ''), NULLIF(p.cls_language, ''), "
    "NULLIF(p.language, ''), 'fr')"
)
SQL_PRODUCT_KEY = (
    "COALESCE(NULLIF(p.product_key_override, ''), NULLIF(p.product_key, ''))"
)
SQL_LANGUAGE_CONFIDENCE = """
CASE
  WHEN NULLIF(p.language_override, '') IS NOT NULL THEN 'high'
  WHEN NULLIF(p.cls_language, '') IS NOT NULL THEN 'high'
  WHEN NULLIF(p.language, '') IS NOT NULL THEN 'medium'
  ELSE 'low'
END
"""

# --- vocabulary --------------------------------------------------------------

#: Availability values that mean "you can act on this now", as the strings the
#: recorder stores. **Derived** from :data:`scraper.models.ORDERABLE` rather
#: than restated: this vocabulary is the site's central definition — the
#: ``dispo=disponible`` filter, the "prix mini" aggregate and the "achetable"
#: badge are all the same question — and a second copy of it would let the
#: website disagree with the alert policy the owner already reads on Discord.
ORDERABLE = tuple(sorted(state.value for state in models.ORDERABLE))


#: Everything a value must be made of before it may be inlined as a SQL literal.
_SAFE_LITERAL_CHARS = set("abcdefghijklmnopqrstuvwxyz0123456789_")


def _sql_literals(values) -> str:
    """``("in_stock", "preorder")`` → ``"('in_stock', 'preorder')"``.

    Inlined rather than bound because these sit inside aggregate ``CASE``
    expressions in a CTE whose parameter order is already load-bearing, and one
    stray parameter there shifts every other binding. The guard is what makes
    that safe: nothing but lower-case ``[a-z0-9_]`` gets through, so no value
    from a request could reach it even if someone later pointed this at a
    column that is not an enum.
    """
    for value in values:
        if not set(str(value)) <= _SAFE_LITERAL_CHARS or not value:
            raise ValueError(f"valeur de disponibilité inattendue : {value!r}")
    return "(" + ", ".join(f"'{value}'" for value in values) + ")"


#: The same tuple, ready to drop into ``availability IN …``.
SQL_ORDERABLE = _sql_literals(ORDERABLE)

#: French labels, matching the Discord wording the owner already reads.
AVAILABILITY_LABELS = {
    "preorder": "précommande",
    "in_stock": "en stock",
    "out_of_stock": "rupture",
    "coming_soon": "bientôt disponible",
    "unknown": "inconnu",
}

#: The ``dispo`` filter's accepted values, each mapped to the availability
#: states it keeps. ``dispo=disponible`` is the useful default-ish one: either
#: way you can buy the thing today.
#: ``unknown`` is offered like any other: it is an availability the scraper
#: could not parse, which is exactly the thing worth being able to list.
DISPO_FILTERS = {
    "disponible": ORDERABLE,
    "preorder": ("preorder",),
    "in_stock": ("in_stock",),
    "out_of_stock": ("out_of_stock",),
    "coming_soon": ("coming_soon",),
    "unknown": ("unknown",),
}

#: ``sort=`` values → ORDER BY. A whitelist, because the value comes off a query
#: string; nothing here is ever interpolated from user input.
#:
#: Every price sort pushes NULL last (``x IS NULL`` sorts False before True):
#: a group nobody is currently selling is not "the cheapest", and a group with
#: no priced observation ever is not "the best deal in history".
CANONICAL_SORTS = {
    "nom": "display_name COLLATE NOCASE ASC",
    "prix": "prix_min IS NULL, prix_min ASC",
    "plus_bas": "plus_bas IS NULL, plus_bas ASC",
    "vue": "last_seen_at DESC",
}
DEFAULT_CANONICAL_SORT = "vue"

LISTING_SORTS = {
    "nom": "p.name COLLATE NOCASE ASC",
    "prix": "prix_eur IS NULL, prix_eur ASC",
    "vue": "p.last_seen_at DESC",
}
DEFAULT_LISTING_SORT = "vue"

#: ``prix`` means two different things on the two boards — the cheapest
#: *orderable member* of a group, or this one listing's own price — so the label
#: is per board rather than shared.
CANONICAL_SORT_LABELS = {
    "nom": "Nom",
    "prix": "Prix mini actuel",
    "plus_bas": "Plus bas historique",
    "vue": "Dernière vue",
}
LISTING_SORT_LABELS = {
    "nom": "Nom",
    "prix": "Prix",
    "vue": "Dernière vue",
}

PER_PAGE = 100


def _in_clause(values) -> str:
    """``(?, ?, ?)`` for a fixed-length tuple of literals we control."""
    return "(" + ", ".join("?" for _ in values) + ")"


# --- filter options (the dropdowns) -----------------------------------------


def filter_options(conn, *, singletons: bool = False) -> dict:
    """The distinct values worth offering as filters, in a stable order.

    **Each board offers its own population's values**, which is not a nicety.
    The two boards are disjoint by construction: ``canonical_products`` can
    never hold ``coffret``, ``single``, ``accessory`` or ``other``, because
    :data:`scraper.history._UNGROUPABLE_TYPES` is what put those listings on the
    singleton board in the first place. Offering the groups' dropdown there
    would make 4,381 of the 7,735 ungrouped rows on the live box (57%)
    unreachable by any click — and "nothing may be invisible" is the entire
    reason that board exists. The same asymmetry hides a language and two games
    that only ever appear on ungrouped rows.

    Group options are read off ``canonical_products`` (live heads only, so a
    tombstoned group's key is never offered — it would return nothing). Singleton
    options are read off the ungrouped ``products`` rows, through the SQL mirrors
    of :func:`scraper.history.effective`, so an option matches exactly what the
    filter of the same name will compare against.

    ``sites`` comes from ``products`` on both boards — a shop is a property of a
    listing, not of a group — but scoped to the board's own population, again so
    that no offered option can come back empty.
    """
    def distinct(expression, source, where):
        return [
            row[0]
            for row in conn.execute(
                f"SELECT DISTINCT v FROM "
                f"(SELECT {expression} AS v FROM {source} WHERE {where}) "
                f"WHERE v IS NOT NULL AND v != '' ORDER BY v"
            )
        ]

    if singletons:
        ungrouped = "p.canonical_id IS NULL"
        return {
            "games": distinct("p.game", "products p", ungrouped),
            "sets": distinct(SQL_SET_CODE, "products p", ungrouped),
            "types": distinct(SQL_PRODUCT_TYPE, "products p", ungrouped),
            "languages": distinct(SQL_LANGUAGE, "products p", ungrouped),
            "sites": distinct("p.site", "products p", ungrouped),
        }

    live = "cp.merged_into IS NULL"
    return {
        "games": distinct("cp.game", "canonical_products cp", live),
        "sets": distinct("cp.set_code", "canonical_products cp", live),
        "types": distinct("cp.product_type", "canonical_products cp", live),
        "languages": distinct("cp.language", "canonical_products cp", live),
        "sites": distinct("p.site", "products p", "p.canonical_id IS NOT NULL"),
    }


# --- the canonical list ------------------------------------------------------


#: Canonical ids that have at least one member listing whose **title** matches
#: the search. Only stitched in when there is a search to run.
#:
#: This is what makes the search find the words the board actually prints. A
#: group's ``display_name`` is derived from its key ("Pokémon ME05 display
#: [FR]"), so searching the stored name alone answered *nothing* for "nuit" —
#: while "Nuit noire" was on screen, as the set subtitle, on 92 of the 100 rows
#: of page 1. A shop's own title carries the set name, the character, the
#: promo — everything a person types.
#:
#: A *set* of matching group ids, deliberately not a member-level filter: a
#: search must not change which listings the price columns are computed over,
#: or searching "nuit" would quietly reprice the group to the cheapest shop
#: whose title happens to say "nuit".
_QMATCH_CTE = """
qmatch(cid) AS (
  SELECT DISTINCT COALESCE(canon.head, p.canonical_id)
  FROM products p
  LEFT JOIN canon ON canon.id = p.canonical_id
  WHERE p.canonical_id IS NOT NULL AND p.name LIKE ? ESCAPE '\\'
)
"""


def _canonical_filters(filters) -> tuple[list, list[str], list, list[str], list]:
    """Split the request's filters into the three WHERE clauses they belong in.

    Returns ``(pre_params, group_sql, group_params, member_sql, member_params)``
    — the parameters in the order the SQL text will meet them, which is what
    ``list_canonicals`` binds. The CTE that runs first binds first.

    Three different clauses, because they mean different things. ``game`` /
    ``set`` / ``type`` / ``langue`` are properties of the **group** (they *are*
    its identity key), so they filter ``canonical_products``. ``site`` and
    ``dispo`` are properties of a **member listing**, so they filter the
    membership before it is aggregated — which is what makes "``site=kairyu``"
    mean "groups kairyu sells" rather than "groups whose cheapest shop is
    kairyu". ``q`` is neither: it selects groups (like the first kind) but has
    to look inside the members to do it (see :data:`_QMATCH_CTE`), so it binds
    once up front for the CTE and once at group level for the stored name.
    """
    pre_params = []
    group_sql, group_params = [], []
    member_sql, member_params = [], []

    if filters.get("game"):
        group_sql.append("cp.game = ?")
        group_params.append(filters["game"])
    if filters.get("set"):
        group_sql.append("cp.set_code = ?")
        group_params.append(filters["set"])
    if filters.get("type"):
        group_sql.append("cp.product_type = ?")
        group_params.append(filters["type"])
    if filters.get("langue"):
        group_sql.append("cp.language = ?")
        group_params.append(filters["langue"])
    if filters.get("q"):
        pattern = f"%{_like_escape(filters['q'])}%"
        pre_params.append(pattern)
        group_sql.append(
            "(cp.display_name LIKE ? ESCAPE '\\' "
            "OR cp.id IN (SELECT cid FROM qmatch))"
        )
        group_params.append(pattern)

    if filters.get("site"):
        member_sql.append("p.site = ?")
        member_params.append(filters["site"])
    dispo = DISPO_FILTERS.get(filters.get("dispo") or "")
    if dispo:
        member_sql.append(f"o.availability IN {_in_clause(dispo)}")
        member_params.extend(dispo)

    return pre_params, group_sql, group_params, member_sql, member_params


def _like_escape(text: str) -> str:
    """Neutralise LIKE's wildcards so a search for "100%" finds "100%"."""
    for char in ("\\", "%", "_"):
        text = text.replace(char, "\\" + char)
    return text


def _canonical_body(group_sql, member_sql, *, search: bool = False) -> str:
    """The CTE stack behind both the page query and its count.

    ``prix_min`` and ``plus_bas`` come from two different scans on purpose: the
    first is over each member's *latest* observation (what you can buy), the
    second over *every* observation those members ever produced (what the thing
    has been worth). Computing both in one pass is possible and wrong — the
    latest-only restriction is the whole meaning of the first.

    But both scans start from the same ``member`` CTE, so both honour the member
    filters. ``bas`` used to re-scan ``products`` on its own, which meant that
    under ``?site=ultrajeux`` the row read "prix mini 219,90 € — plus bas
    195,90 €" while 195,90 € was *shop-tcg's* price and ultrajeux had never been
    below 219,90 €. Two columns of one row, drawn from two different
    populations: the honest fix is that ``bas`` reads the members.

    **``member`` LEFT-joins its observation**, for the same reason
    :func:`list_singletons` does: a grouped product with no observation row at
    all is a state the recorder really produces — :func:`scraper.history._record_one`
    inserts the product and groups it *before* it parses the price, and
    :func:`scraper.history.record_run` swallows a per-entry failure and still
    commits — and an inner join dropped it from ``agg``. When it was the group's
    only member the whole group then vanished from this board, while the
    singleton board (``p.canonical_id IS NULL``) had never claimed it either:
    invisible on both, which is the one thing this site may not do. When it was
    one member of several, the group survived but under-counted its shops, so
    the list said "2 boutiques" over a detail page showing three.

    An unobserved member contributes ``NULL`` price and ``NULL`` availability,
    so it is counted as a shop and counted by nothing else: ``prix_min`` and
    ``n_dispo`` ignore it, and ``bas`` simply finds no observation to join. A
    ``dispo`` filter still excludes it — a condition on the right-hand table of
    a LEFT JOIN is what makes that join inner again, which is exactly right:
    "show me what is in stock" is not a question an unobserved listing answers.
    """
    member_where = " AND ".join(["p.canonical_id IS NOT NULL", *member_sql])
    group_where = " AND ".join(["cp.merged_into IS NULL", *group_sql])
    search_cte = f", {_QMATCH_CTE}" if search else ""
    return f"""
WITH RECURSIVE {_CANON_CTE}, {_LATEST_CTE}{search_cte},
member AS (
  SELECT p.id AS pid, {_RESOLVED_CANONICAL} AS cid, p.site, p.last_seen_at,
         o.price_eur, o.availability
  FROM products p
  LEFT JOIN latest l ON l.product_id = p.id
  LEFT JOIN observations o ON o.id = l.obs_id
  LEFT JOIN canon ON canon.id = p.canonical_id
  WHERE {member_where}
),
agg AS (
  SELECT cid,
         COUNT(DISTINCT site) AS n_sites,
         MIN(CASE WHEN availability IN {SQL_ORDERABLE} THEN price_eur END)
           AS prix_min,
         MAX(last_seen_at) AS last_seen_at,
         SUM(CASE WHEN availability IN {SQL_ORDERABLE} THEN 1 ELSE 0 END)
           AS n_dispo
  FROM member GROUP BY cid
),
bas AS (
  SELECT m.cid AS cid, MIN(o.price_eur) AS plus_bas
  FROM member m
  JOIN observations o ON o.product_id = m.pid
  WHERE o.price_eur IS NOT NULL
  GROUP BY m.cid
)
SELECT cp.id, cp.display_name, cp.game, cp.set_code, cp.product_type, cp.language,
       cp.product_key,
       agg.n_sites, agg.prix_min, agg.last_seen_at, agg.n_dispo,
       bas.plus_bas
FROM canonical_products cp
JOIN agg ON agg.cid = cp.id
LEFT JOIN bas ON bas.cid = cp.id
WHERE {group_where}
"""


def _price_bounds(filters) -> tuple[str, list]:
    """The ``prix_min``/``prix_max`` band, applied to the "prix mini" column.

    Deliberately on the orderable minimum and not on ``plus_bas``: the band
    answers "what can I buy for under 60 €", which is a question about today.
    A group with nothing orderable has ``prix_min IS NULL`` and drops out of a
    bounded search — correct, since there is nothing in it to buy at any price.
    """
    sql, params = [], []
    if filters.get("prix_min") is not None:
        sql.append("prix_min >= ?")
        params.append(filters["prix_min"])
    if filters.get("prix_max") is not None:
        sql.append("prix_min <= ?")
        params.append(filters["prix_max"])
    return (" WHERE " + " AND ".join(sql)) if sql else "", params


def _clamp_page(conn, count_sql, params, page, per_page) -> tuple[int, int | None]:
    """Pin the requested page inside the result set **before** querying it.

    Returns ``(page, total)``, where ``total`` is ``None`` when it was not
    needed. Clamping afterwards is what produced the page that says "754
    produits — page 8/8" over the words "Aucun résultat": the header was
    computed from the clamped number while the rows had already been fetched at
    the unclamped offset. A reader cannot tell that from an empty catalogue.

    Only page 2 and beyond pay for it, and they were paying already: the
    first-page shortcut in :func:`_total` never applied to them, so the count
    runs exactly once either way. It also keeps an absurd ``?page=`` off the
    SQL — SQLite's ``OFFSET`` is a 64-bit integer, and a page number with thirty
    digits in it raises ``OverflowError`` rather than returning nothing.
    """
    page = max(1, int(page))
    if page == 1:
        return 1, None
    total = conn.execute(count_sql, params).fetchone()[0]
    pages = max(1, math.ceil(total / per_page))
    return min(page, pages), total


def _total(conn, count_sql, params, rows, per_page) -> int:
    """How many rows the filters match, running the count only when needed.

    The page query already answers it whenever the *first* page came back short:
    it was ``LIMIT per_page`` and returned fewer, so that is the whole result
    set. Skipping the count there halves the cost of every narrow search, which
    is most of them — and the unfiltered board, the one case that genuinely
    needs both, is also the one where SQLite already has the pages cached from
    the first execution.
    """
    if len(rows) < per_page:
        return len(rows)
    return conn.execute(count_sql, params).fetchone()[0]


def list_canonicals(conn, filters=None, sort=None, page=1, per_page=PER_PAGE):
    """One page of canonical products, plus the unpaginated total.

    Returns ``(rows, total)``. ``total`` is what the pager needs and what the
    header shows; it costs a second execution of the same CTE stack, which is
    cheaper than it sounds because SQLite has the pages hot from the first.
    """
    filters = filters or {}
    pre_params, group_sql, group_params, member_sql, member_params = (
        _canonical_filters(filters)
    )
    body = _canonical_body(group_sql, member_sql, search=bool(pre_params))
    where, where_params = _price_bounds(filters)
    # Bound in the order the SQL text meets them: the search CTE runs first,
    # then the member CTE, then the outer group WHERE, then the price band.
    # Swapping any two of these silently answers a different question.
    params = [*pre_params, *member_params, *group_params, *where_params]
    count_sql = f"SELECT COUNT(*) FROM ({body}){where}"

    order = CANONICAL_SORTS.get(sort or "", CANONICAL_SORTS[DEFAULT_CANONICAL_SORT])
    page, total = _clamp_page(conn, count_sql, params, page, per_page)
    rows = conn.execute(
        # The ``id`` tie-break is not decoration: hundreds of groups share
        # ``prix_min IS NULL``, and an ORDER BY that leaves them tied lets
        # SQLite return them in any order it likes — which means page 2 can
        # repeat a row page 1 already showed, and drop another entirely.
        f"SELECT * FROM ({body}){where} ORDER BY {order}, id ASC LIMIT ? OFFSET ?",
        [*params, per_page, (page - 1) * per_page],
    ).fetchall()
    if total is None:
        total = _total(conn, count_sql, params, rows, per_page)
    return rows, total


def group_thumbnails(conn, ids) -> dict[int, str]:
    """One photograph per canonical group, for the ids on the page.

    A **second, separate** query rather than a column on
    :func:`list_canonicals`: that board's SQL is wrapped twice — once as
    ``SELECT COUNT(*) FROM (body)`` and once with the ``LIMIT`` on the outside —
    so a subquery in its SELECT list would run for every group the filters match
    and then again for the count, to render fifty. Asking afterwards, by id,
    touches only the rows actually shown.

    Independent of the board's filters on purpose. ``?site=fuji-store`` narrows
    which listings a group is *priced* from, and if it narrowed the photo too
    the same product would wear a different picture depending on the filters the
    reader arrived with. The pick is a property of the group, so it is taken
    over the whole membership — including listings tombstoned into it, which is
    what the ``famille`` walk collects: it is :data:`_FAMILY_CTE` widened from
    one head to the page's, so a merge keeps the photo it had.

    Choosing *which* member is left to :func:`web.images.pick` rather than done
    in SQL. The rule is one line either way, but two copies of it are two rules
    the day one of them is refined, and this one is not on a hot path: the join
    is index-served (``idx_products_canonical``) and the grouping is over the
    handful of rows a page's groups actually have.
    """
    ids = [int(i) for i in ids]
    if not ids:
        return {}
    rows = conn.execute(
        f"""
WITH RECURSIVE famille(head, id) AS (
  SELECT id, id FROM canonical_products WHERE id IN {_in_clause(ids)}
  UNION
  SELECT famille.head, cp.id
  FROM canonical_products cp JOIN famille ON cp.merged_into = famille.id
)
SELECT f.head AS cid, p.id AS id, p.image_url AS image_url
FROM famille f
JOIN products p ON p.canonical_id = f.id
WHERE p.image_url IS NOT NULL AND p.image_url <> ''
""",
        ids,
    ).fetchall()

    par_groupe: dict[int, list] = {}
    for row in rows:
        par_groupe.setdefault(row["cid"], []).append(row)
    choisies = {cid: images.pick(membres) for cid, membres in par_groupe.items()}
    return {cid: url for cid, url in choisies.items() if url}


# --- the singletons (nothing may be invisible) -------------------------------


def list_singletons(conn, filters=None, sort=None, page=1, per_page=PER_PAGE):
    """One page of listings that belong to no group, plus the total.

    Two thirds of the catalogue lives here — 7,735 of 11,244 rows on the live
    box, 5,415 of them simply having no set code — because Phase 3's grouping is
    timid by design. Without this view the site would quietly show a third of
    what the fleet actually tracks, and the missing two thirds would be
    invisible until Phase 5's review queue existed. It is not an edge case; it
    is most of the data.

    Classification is filtered through the SQL mirrors of
    :func:`scraper.history.effective`, so a human's override moves a row here
    too.
    """
    filters = filters or {}
    where, params = ["p.canonical_id IS NULL"], []
    if filters.get("game"):
        where.append("p.game = ?")
        params.append(filters["game"])
    if filters.get("set"):
        where.append(f"{SQL_SET_CODE} = ?")
        params.append(filters["set"])
    if filters.get("type"):
        where.append(f"{SQL_PRODUCT_TYPE} = ?")
        params.append(filters["type"])
    if filters.get("langue"):
        where.append(f"{SQL_LANGUAGE} = ?")
        params.append(filters["langue"])
    if filters.get("site"):
        where.append("p.site = ?")
        params.append(filters["site"])
    if filters.get("q"):
        where.append("p.name LIKE ? ESCAPE '\\'")
        params.append(f"%{_like_escape(filters['q'])}%")
    dispo = DISPO_FILTERS.get(filters.get("dispo") or "")
    if dispo:
        where.append(f"o.availability IN {_in_clause(dispo)}")
        params.extend(dispo)
    if filters.get("prix_min") is not None:
        where.append("o.price_eur >= ?")
        params.append(filters["prix_min"])
    if filters.get("prix_max") is not None:
        where.append("o.price_eur <= ?")
        params.append(filters["prix_max"])

    # LEFT JOIN, not JOIN: a product with no observation at all should still be
    # listed (it is exactly the kind of row the review queue wants to see).
    body = f"""
WITH {_LATEST_CTE}
SELECT p.id, p.site, p.name, p.url, p.game, p.category, p.image_url,
       p.last_seen_at, p.first_seen_at, p.confidence, p.is_lot, p.pack_count_est,
       p.set_code, p.set_code_override, p.product_type, p.product_type_override,
       p.cls_language, p.language, p.language_override,
       o.observed_at, o.price_raw, o.price_amount AS prix, o.price_currency AS devise,
       o.price_eur AS prix_eur, o.availability
FROM products p
LEFT JOIN latest l ON l.product_id = p.id
LEFT JOIN observations o ON o.id = l.obs_id
WHERE {' AND '.join(where)}
"""
    order = LISTING_SORTS.get(sort or "", LISTING_SORTS[DEFAULT_LISTING_SORT])
    count_sql = f"SELECT COUNT(*) FROM ({body})"
    page, total = _clamp_page(conn, count_sql, params, page, per_page)
    rows = conn.execute(
        f"{body} ORDER BY {order}, p.id ASC LIMIT ? OFFSET ?",
        [*params, per_page, (page - 1) * per_page],
    ).fetchall()
    if total is None:
        total = _total(conn, count_sql, params, rows, per_page)
    return rows, total


# --- one canonical product ---------------------------------------------------


def canonical_head(conn, canonical_id) -> int | None:
    """The live group ``canonical_id`` resolves to, or ``None`` if unknown.

    Reuses :func:`scraper.history.resolve_canonical` rather than re-deriving the
    walk — it already handles chains, cycles and depth, and having two
    implementations of "which group is this really" is how the two drift apart.
    """
    row = conn.execute(
        "SELECT id FROM canonical_products WHERE id = ?", (canonical_id,)
    ).fetchone()
    if row is None:
        return None
    return history.resolve_canonical(conn, int(row[0]))


def canonical(conn, head: int):
    """The canonical row itself, or ``None``."""
    return conn.execute(
        "SELECT id, game, set_code, product_type, language, product_key, "
        "display_name, created_by, merged_into FROM canonical_products WHERE id = ?",
        (head,),
    ).fetchone()


def canonical_members(conn, head: int):
    """Every listing in the group, with its current price, cheapest first.

    "Current" is the latest observation, which may predate today by days — that
    is what change-only recording means, and it is not a gap. ``last_seen_at``
    is carried so the template can badge a listing the fleet has not actually
    seen in 48h; those two dates answer different questions and both are shown.

    Ordered by ``price_eur`` with the unpriced last, because the first row of
    this table is the answer to "where do I buy it".
    """
    return conn.execute(
        f"""
WITH RECURSIVE {_FAMILY_CTE}, {_LATEST_CTE}
SELECT p.id, p.site, p.name, p.url, p.image_url, p.last_seen_at, p.first_seen_at,
       p.canonical_locked,
       o.observed_at, o.price_raw, o.price_amount AS prix,
       o.price_currency AS devise, o.price_eur AS prix_eur, o.availability
FROM products p
JOIN family ON family.id = p.canonical_id
LEFT JOIN latest l ON l.product_id = p.id
LEFT JOIN observations o ON o.id = l.obs_id
ORDER BY o.price_eur IS NULL, o.price_eur ASC, p.site ASC
""",
        {"head": head},
    ).fetchall()


def canonical_lowest_ever(conn, head: int):
    """The cheapest observation the group has ever produced, or ``None``.

    Over *every* observation, not only the current ones, and regardless of what
    the availability was at the time: the question "has this ever been cheaper
    than it is now?" is about the price that was displayed, and a price shown
    the day before a sell-out is a real data point about the market.
    """
    return conn.execute(
        f"""
WITH RECURSIVE {_FAMILY_CTE}
SELECT o.price_eur AS prix_eur, o.price_amount AS prix, o.price_currency AS devise,
       o.price_raw, o.observed_at, o.availability, p.site, p.name, p.url
FROM products p
JOIN family ON family.id = p.canonical_id
JOIN observations o ON o.product_id = p.id
WHERE o.price_eur IS NOT NULL
ORDER BY o.price_eur ASC, o.observed_at ASC
LIMIT 1
""",
        {"head": head},
    ).fetchone()


def canonical_history(conn, head: int):
    """Every priced observation in the group, oldest first, for the chart."""
    return conn.execute(
        f"""
WITH RECURSIVE {_FAMILY_CTE}
SELECT p.id AS product_id, p.site, p.last_seen_at,
       o.observed_at, o.price_eur AS prix_eur, o.price_amount AS prix,
       o.price_currency AS devise, o.availability
FROM products p
JOIN family ON family.id = p.canonical_id
JOIN observations o ON o.product_id = p.id
WHERE o.price_eur IS NOT NULL
ORDER BY p.site ASC, p.id ASC, o.observed_at ASC, o.id ASC
""",
        {"head": head},
    ).fetchall()


# --- one raw listing ---------------------------------------------------------


def listing(conn, product_id: int):
    """One ``products`` row with its current observation, or ``None``.

    This is the page that makes a singleton reachable: it needs no group, no set
    code and no classification, so there is no product in the database the site
    cannot show.
    """
    return conn.execute(
        f"""
WITH {_LATEST_CTE}
SELECT p.*, o.observed_at, o.price_raw, o.price_amount AS prix,
       o.price_currency AS devise, o.price_eur AS prix_eur, o.availability
FROM products p
LEFT JOIN latest l ON l.product_id = p.id
LEFT JOIN observations o ON o.id = l.obs_id
WHERE p.id = ?
""",
        (product_id,),
    ).fetchone()


def listing_history(conn, product_id: int):
    """Every observation of one listing, oldest first."""
    return conn.execute(
        "SELECT observed_at, price_raw, price_amount AS prix, "
        "price_currency AS devise, price_eur AS prix_eur, availability "
        "FROM observations WHERE product_id = ? ORDER BY observed_at ASC, id ASC",
        (product_id,),
    ).fetchall()


# --- the review queue (Phase 5) ----------------------------------------------
#
# Everything below is read-only, like the rest of this module; the *writes* the
# review screens perform live in :mod:`scraper.history`, so they can be tested
# without an HTTP client.

#: The product types that never auto-group, as a SQL tuple. Derived from
#: :data:`scraper.history._UNGROUPABLE_TYPES` rather than restated, for the same
#: reason :data:`ORDERABLE` is derived from :data:`scraper.models.ORDERABLE`: the
#: day ``case`` was added to that set, 111 listings moved into this queue, and a
#: second hand-written copy of the list here would have gone on claiming they
#: were groupable.
SQL_UNGROUPABLE = _sql_literals(sorted(history._UNGROUPABLE_TYPES))

#: The same, for the listings identified by :mod:`scraper.products` instead of
#: by a set code — a shorter list, because the registry has already named the
#: SKU and only a *different physical object* is refused. Derived from
#: :data:`scraper.history._LINE_UNGROUPABLE_TYPES` for the same reason.
SQL_LINE_UNGROUPABLE = _sql_literals(sorted(history._LINE_UNGROUPABLE_TYPES))

#: Listings the queue never asks a human about: the owner's scope is sealed
#: product, so merchandise, accessories and single cards are not curated, and a
#: lot (two different products sold together) is *correctly* a singleton --
#: ``canonical_key`` refuses it for good, so queueing it implied a fix that does
#: not exist. Still scraped, still alerting, still in the price history.
OUT_OF_SCOPE_TYPES = ("accessory", "merch", "single")
SQL_OUT_OF_SCOPE = _sql_literals(list(OUT_OF_SCOPE_TYPES))

#: What a queued listing needs from a human, named by the **first** thing that
#: is missing — in the order :func:`scraper.history.canonical_key` checks them,
#: so the motif is literally the test that refused the row. Fixing it is not
#: always enough (a listing can fail two of these), which is why the row stays
#: in the queue until it actually leaves the population.
REVIEW_MOTIFS = (
    "lot", "hors_perimetre", "langue_supposee", "ligne_auto", "sans_code",
    "sans_type", "ingroupable", "confiance_faible", "a_verifier",
)

#: The motifs of the rows :data:`SQL_IN_SCOPE` keeps off the default queue.
#: They are still reachable — by their chip — because the classifier's own
#: mistakes land here too (a sealed box typed ``merch``, a false lot), and the
#: queue row is the only screen that offers an override or a hand attachment.
#: Hidden by default, never unreachable.
OUT_OF_SCOPE_MOTIFS = frozenset({"lot", "hors_perimetre"})

REVIEW_MOTIF_LABELS = {
    "lot": "lot de produits différents",
    "hors_perimetre": "hors périmètre (goodies, accessoire, carte)",
    "langue_supposee": "langue supposée",
    "ligne_auto": "ligne reconnue, à confirmer",
    "sans_code": "extension inconnue",
    "sans_type": "type inconnu",
    "ingroupable": "type jamais regroupé",
    "confiance_faible": "classement peu sûr",
    "a_verifier": "à vérifier",
}

#: The motif, in SQL. Reads through the :func:`scraper.history.effective`
#: mirrors, so a human's override changes the answer here exactly as it does in
#: the grouping code — a row whose ``set_code_override`` is filled in must never
#: still be labelled "extension inconnue".
#:
#: **The branch order is** :func:`scraper.history.canonical_key`'s **own order**,
#: because the motif claims to name the first test that refused the row, and a
#: claim that is only approximately true is worse than no claim: a lot with no
#: set code used to read "extension inconnue", so a curator would supply the
#: code, watch the row stay exactly where it was, and learn to distrust the chip.
#: So ``is_lot`` and the assumed language come first here, as they do there,
#: before either route's own tests.
#:
#: The ``product_key`` branches then come before the set ones for the same reason
#: :func:`~scraper.history.canonical_key` checks the key first: a line-identified
#: row has no set code and no stable type *by construction*, so "extension
#: inconnue" would be the wrong thing to ask a human about.
#:
#: ``ligne_auto`` is the one motif that is not a refusal. It marks a row the
#: registry matched and the grouping accepted — the machine's answer, awaiting a
#: human's yes. It is in the queue precisely because it is the newest and least
#: proven derivation in the system, and the way out of it is to confirm the key
#: (or correct it) in the row's own form.
SQL_REVIEW_MOTIF = f"""
CASE
  WHEN p.is_lot = 1 THEN 'lot'
  WHEN COALESCE({SQL_PRODUCT_TYPE}, '') IN {SQL_OUT_OF_SCOPE} THEN 'hors_perimetre'
  WHEN {SQL_LANGUAGE_CONFIDENCE} = 'low' THEN 'langue_supposee'
  WHEN {SQL_PRODUCT_KEY} IS NOT NULL AND p.canonical_id IS NULL
       AND {SQL_PRODUCT_TYPE} IN {SQL_LINE_UNGROUPABLE} THEN 'ingroupable'
  WHEN {SQL_PRODUCT_KEY} IS NOT NULL THEN 'ligne_auto'
  WHEN {SQL_SET_CODE} IS NULL THEN 'sans_code'
  WHEN {SQL_PRODUCT_TYPE} IS NULL THEN 'sans_type'
  WHEN {SQL_PRODUCT_TYPE} IN {SQL_UNGROUPABLE} THEN 'ingroupable'
  WHEN p.confidence = 'low' THEN 'confiance_faible'
  ELSE 'a_verifier'
END
"""

#: Who is in the queue. Three ways in, and one way out that is not obvious.
#:
#: The three ways in are the plan's: the listing belongs to no group, or the
#: classifier was not confident, or its language is the "French unless the title
#: says otherwise" convention rather than something a shop actually wrote. On
#: the live database the last two add **nothing** to the first — 7,752 rows
#: either way — and that is not a coincidence: a low confidence means no set was
#: matched and an assumed language is refused by :func:`scraper.history.canonical_key`,
#: so both already imply "not grouped". They are kept because the implication
#: only runs one way *at a point in time*: ``--reclassify`` without ``--remap``
#: leaves rows grouped on a classification that has since gone soft, and a
#: hand-attached listing is grouped no matter what the classifier thinks of it.
#:
#: The way out is the interesting half. Two of the three conditions are written
#: so that a human's answer clears them — ``canonical_id`` because the write path
#: regroups immediately, and the language because
#: :data:`SQL_LANGUAGE_CONFIDENCE` already reports an override as ``high``. The
#: confidence column would **not** clear on its own: it is derived, overrides
#: deliberately never touch a derived column, and a curator who supplies the set
#: code the classifier missed would watch the row they just fixed stay in the
#: queue for ever. So that condition is qualified by "and nobody has written a
#: code or a line key here", which is the same statement of intent expressed the
#: only way it can be without corrupting the derived half.
#:
#: **A line-identified row stays in the queue until a human says so**, and this
#: is the one place that costs something. Those rows *are* grouped, so the first
#: condition lets them out; their confidence is ``low`` (no set matched — by
#: construction, these products belong to no expansion), so the second holds
#: them. Excusing them on ``product_key IS NOT NULL`` instead — which is what
#: this clause first said — retired 165 of the 166 line listings from the queue
#: the moment they were grouped, and that is exactly backwards: the line matcher
#: is the newest derivation here and its mistakes are invisible ones. A wrong
#: attribution puts a shop's promo card in a coffret's price board and no page
#: ever says so. So the escape is a human's ``product_key_override`` — writing
#: the key the machine already chose *is* the confirmation — or
#: :func:`scraper.history.attach_canonical`, which locks the row outright.
#:
#: ``canonical_locked = 0`` is the fourth, unconditional filter, and it is what
#: makes :func:`scraper.history.attach_canonical` mean something: a listing a
#: human placed by hand has been ruled on. Without it the ``case`` and
#: ``coffret`` rows — the ones that *only* a human can group — would come back
#: to the queue the moment they were dealt with, since the reason they were
#: ungroupable is still true and always will be.
SQL_REVIEW_QUEUE = f"""
p.canonical_locked = 0
AND (
  p.canonical_id IS NULL
  OR (p.confidence = 'low' AND NULLIF(p.set_code_override, '') IS NULL
      AND NULLIF(p.product_key_override, '') IS NULL)
  OR {SQL_LANGUAGE_CONFIDENCE} = 'low'
)
"""

#: The default view's scope (see :data:`SQL_OUT_OF_SCOPE`). Applied unless the
#: reader picked one of :data:`OUT_OF_SCOPE_MOTIFS`, which is how those rows
#: stay reachable.
SQL_IN_SCOPE = f"""
p.is_lot = 0
AND COALESCE({SQL_PRODUCT_TYPE}, '') NOT IN {SQL_OUT_OF_SCOPE}
"""

REVIEW_SORTS = {
    # The default, and not ``vue`` like the public boards. The queue is worked
    # in batches — the same display at eleven shops is eleven rows needing the
    # same code — and sorting by title is what puts those eleven next to each
    # other. Chronological order scatters them across 78 pages.
    "nom": "p.name COLLATE NOCASE ASC",
    "boutique": "p.site ASC, p.name COLLATE NOCASE ASC",
    "vue": "p.last_seen_at DESC",
}
DEFAULT_REVIEW_SORT = "nom"

REVIEW_SORT_LABELS = {
    "nom": "Titre",
    "boutique": "Boutique",
    "vue": "Dernière vue",
}

#: Half the public boards' page size: every row here carries three ``<select>``
#: elements and a form, so 100 of them is 300 controls in one document.
REVIEW_PER_PAGE = 50


def _review_filters(filters, *, scoped=True) -> tuple[list[str], list]:
    """The queue's own WHERE clauses. Same whitelisting rules as everywhere else.

    ``scoped`` applies :data:`SQL_IN_SCOPE` unless the motif filter asks for an
    out-of-scope motif; the chip counts pass ``scoped=False`` so the two hidden
    chips can say how many rows they would show.
    """
    where, params = [SQL_REVIEW_QUEUE], []
    motif = filters.get("motif")
    # The type dropdown is built over the whole population (review_options), so
    # choosing one of the out-of-scope types is asking for those rows too —
    # scoping them away would make an offered option a dead end.
    asked_out_of_scope = (
        motif in OUT_OF_SCOPE_MOTIFS or filters.get("type") in OUT_OF_SCOPE_TYPES
    )
    if scoped and not asked_out_of_scope:
        where.append(SQL_IN_SCOPE)
    if motif in REVIEW_MOTIFS:
        where.append(f"{SQL_REVIEW_MOTIF} = ?")
        params.append(filters["motif"])
    if filters.get("game"):
        where.append("p.game = ?")
        params.append(filters["game"])
    if filters.get("site"):
        where.append("p.site = ?")
        params.append(filters["site"])
    if filters.get("type"):
        where.append(f"{SQL_PRODUCT_TYPE} = ?")
        params.append(filters["type"])
    if filters.get("q"):
        where.append("p.name LIKE ? ESCAPE '\\'")
        params.append(f"%{_like_escape(filters['q'])}%")
    return where, params


def review_queue(conn, filters=None, sort=None, page=1, per_page=REVIEW_PER_PAGE):
    """One page of listings a human still has to rule on, plus the total.

    7,752 rows on the live box, so this paginates like every other board and for
    the same reason. The columns are wider than the public list's because the
    page renders a *form*: both halves of every curated field come back (the
    derived value and the override) so the row can show what the machine thought
    next to what the human said.
    """
    filters = filters or {}
    where, params = _review_filters(filters)

    body = f"""
WITH {_LATEST_CTE}
SELECT p.id, p.site, p.name, p.url, p.game, p.category, p.image_url,
       p.first_seen_at, p.last_seen_at, p.confidence, p.is_lot, p.pack_count_est,
       p.set_code, p.set_code_override, p.product_type, p.product_type_override,
       p.cls_language, p.language, p.language_override,
       p.product_key, p.product_key_override,
       p.canonical_id, p.canonical_locked,
       {SQL_REVIEW_MOTIF} AS motif,
       o.observed_at, o.price_raw, o.price_amount AS prix,
       o.price_currency AS devise, o.price_eur AS prix_eur, o.availability
FROM products p
LEFT JOIN latest l ON l.product_id = p.id
LEFT JOIN observations o ON o.id = l.obs_id
WHERE {' AND '.join(where)}
"""
    order = REVIEW_SORTS.get(sort or "", REVIEW_SORTS[DEFAULT_REVIEW_SORT])
    count_sql = f"SELECT COUNT(*) FROM ({body})"
    page, total = _clamp_page(conn, count_sql, params, page, per_page)
    rows = conn.execute(
        f"{body} ORDER BY {order}, p.id ASC LIMIT ? OFFSET ?",
        [*params, per_page, (page - 1) * per_page],
    ).fetchall()
    if total is None:
        total = _total(conn, count_sql, params, rows, per_page)
    return rows, total


def review_motif_counts(conn, filters=None) -> dict:
    """How much work of each kind is left, under the current filters.

    Deliberately computed with the ``motif`` filter itself removed: these are the
    chips you click *to* choose a motif, so each one has to say how many rows it
    would show, not how many are showing.
    """
    filters = dict(filters or {})
    filters.pop("motif", None)
    # Unscoped: every out-of-scope row carries one of the two hidden motifs, so
    # the in-scope chips count exactly what they did, and the hidden ones count
    # what a click on them would show.
    where, params = _review_filters(filters, scoped=False)
    rows = conn.execute(
        f"SELECT {SQL_REVIEW_MOTIF} AS motif, COUNT(*) FROM products p "
        f"WHERE {' AND '.join(where)} GROUP BY motif",
        params,
    ).fetchall()
    return {row[0]: row[1] for row in rows}


def review_options(conn) -> dict:
    """The queue's dropdowns, scoped to the queue's own population.

    Same rule as :func:`filter_options`: an option that comes back empty is a
    worse dead end here than anywhere else, because the reader is working
    through a list and needs to trust that a filter narrows rather than hides.
    """
    def distinct(expression):
        return [
            row[0]
            for row in conn.execute(
                f"SELECT DISTINCT v FROM (SELECT {expression} AS v FROM products p "
                f"WHERE {SQL_REVIEW_QUEUE}) WHERE v IS NOT NULL AND v != '' ORDER BY v"
            )
        ]

    return {
        "games": distinct("p.game"),
        "types": distinct(SQL_PRODUCT_TYPE),
        "sites": distinct("p.site"),
    }


def line_keys(conn) -> dict:
    """``{game: [product_key]}`` — every line key the catalogue carries.

    What fills the "ligne" select on a queue row, and it is drawn from the
    *database* rather than from ``data/products.json`` for the same reason
    :func:`review_options` draws its dropdowns from the queue's own population:
    the registry can name volumes nobody stocks, and a select offering keys that
    match nothing is a list a curator has to read past. It is scoped by game
    because the two catalogues share no lines and never will.

    Both halves of the field are read, through :data:`SQL_PRODUCT_KEY`, so a key
    a human wrote is offered to the next row as readily as one the matcher
    derived — which is how the first correction of a line the registry has not
    been taught yet spreads to its siblings by clicking rather than by typing.
    """
    rows = conn.execute(
        f"SELECT DISTINCT p.game, {SQL_PRODUCT_KEY} AS v FROM products p "
        "WHERE v IS NOT NULL AND v != '' ORDER BY p.game, v"
    ).fetchall()
    keys: dict[str, list[str]] = {}
    for row in rows:
        keys.setdefault(str(row[0] or ""), []).append(str(row[1]))
    return keys


def review_row(conn, product_id: int):
    """One queue row by id, in the queue's own shape — or ``None``.

    What a POST re-renders after writing. It answers for *any* product, queued
    or not: a row that has just been corrected is by construction no longer in
    the queue, and the reply has to be able to say so.

    That last part is what ``en_file`` is for. The reply after a write has to
    decide between "still to do" and "done", and the only honest way to decide
    it is to ask the *same* predicate the queue is built from — evaluated as a
    column here rather than re-stated in Python, because a second copy of
    :data:`SQL_REVIEW_QUEUE` that disagreed by one clause would tell a curator a
    row was finished while the list went on showing it.
    """
    return conn.execute(
        f"""
WITH {_LATEST_CTE}
SELECT p.id, p.site, p.name, p.url, p.game, p.category, p.image_url,
       p.first_seen_at, p.last_seen_at, p.confidence, p.is_lot, p.pack_count_est,
       p.set_code, p.set_code_override, p.product_type, p.product_type_override,
       p.cls_language, p.language, p.language_override,
       p.product_key, p.product_key_override,
       p.canonical_id, p.canonical_locked,
       ({SQL_REVIEW_QUEUE}) AS en_file,
       {SQL_REVIEW_MOTIF} AS motif,
       o.observed_at, o.price_raw, o.price_amount AS prix,
       o.price_currency AS devise, o.price_eur AS prix_eur, o.availability
FROM products p
LEFT JOIN latest l ON l.product_id = p.id
LEFT JOIN observations o ON o.id = l.obs_id
WHERE p.id = ?
""",
        (product_id,),
    ).fetchone()


# --- picking a canonical product (merge, and manual attachment) --------------

#: Per-group totals, resolved through tombstones so a merged-away group's
#: listings are counted on the keeper. Written once and used by both the search
#: list and the merge preview, because "which side has more observations" is the
#: question the merge screen answers with and it must be the same number the
#: search list showed.
_GROUP_STATS_CTE = f"""
{_CANON_CTE},
stats AS (
  SELECT {_RESOLVED_CANONICAL} AS cid,
         COUNT(*) AS n_annonces,
         COUNT(DISTINCT p.site) AS n_sites
  FROM products p
  LEFT JOIN canon ON canon.id = p.canonical_id
  WHERE p.canonical_id IS NOT NULL
  GROUP BY cid
),
releves AS (
  SELECT {_RESOLVED_CANONICAL} AS cid, COUNT(o.id) AS n_releves
  FROM products p
  JOIN observations o ON o.product_id = p.id
  LEFT JOIN canon ON canon.id = p.canonical_id
  WHERE p.canonical_id IS NOT NULL
  GROUP BY cid
)
"""

#: ``cp.product_key`` is not decoration: it is what tells
#: :func:`web.app.product_label` which of the two identity shapes it is looking
#: at. Without it every line group renders through the set format and forty-one
#: candidates read "One Piece None — [Anglais]" on the two screens where a human
#: picks one group out of many — which is to say, ten volumes of Illustration Box
#: as ten identical rows.
_GROUP_COLUMNS = """
SELECT cp.id, cp.display_name, cp.game, cp.set_code, cp.product_type, cp.language,
       cp.product_key,
       cp.created_by, COALESCE(stats.n_annonces, 0) AS n_annonces,
       COALESCE(stats.n_sites, 0) AS n_sites,
       COALESCE(releves.n_releves, 0) AS n_releves
FROM canonical_products cp
LEFT JOIN stats ON stats.cid = cp.id
LEFT JOIN releves ON releves.cid = cp.id
"""

#: How many candidates a search-as-you-type list shows. Small on purpose: the
#: list is scanned by eye between keystrokes, and a search that needs more than
#: this many rows to contain the answer needs a better search term.
SEARCH_LIMIT = 20


def search_canonicals(conn, q="", *, limit=SEARCH_LIMIT, include_empty=False):
    """Canonical products whose name matches ``q``, busiest first.

    Matched on ``display_name``, which is derived from the identity key
    ("Pokémon ME05 display [FR]") and therefore contains exactly the four things
    that decide whether two groups are the same product. That is the right text
    for *this* search, even though the public board searches member titles: here
    the reader is choosing between groups, not looking for a shop's wording.

    **Empty groups are listed, and badged.** ``--remap`` never deletes a group
    whose members have all left, so shells exist (2 on the live box today) — and
    they are precisely what a housekeeping merge is for, so hiding them would
    remove the only way to tidy them up from the only screen that can. They can
    never be *chosen* as the survivor by default, because the default keeps the
    side with more observations and an empty group has none. ``include_empty``
    is off by default all the same: when the reader is looking for the group to
    put something *into*, a shell is never the answer.
    """
    where, params = ["cp.merged_into IS NULL"], []
    if q:
        where.append("cp.display_name LIKE ? ESCAPE '\\'")
        params.append(f"%{_like_escape(q)}%")
    if not include_empty:
        where.append("COALESCE(stats.n_annonces, 0) > 0")
    return conn.execute(
        f"WITH RECURSIVE {_GROUP_STATS_CTE}{_GROUP_COLUMNS}"
        f"WHERE {' AND '.join(where)} "
        "ORDER BY n_annonces DESC, cp.display_name COLLATE NOCASE ASC LIMIT ?",
        [*params, limit],
    ).fetchall()


def canonical_stats(conn, canonical_id):
    """One group with its member/shop/observation counts, or ``None``.

    The merge screen's whole basis: ``n_releves`` is what decides which side
    survives by default, and it counts the *family* — a group that has already
    absorbed another keeps the observations it inherited, which is what makes
    repeated merges converge on one row instead of ping-ponging.
    """
    return conn.execute(
        f"WITH RECURSIVE {_GROUP_STATS_CTE}{_GROUP_COLUMNS}WHERE cp.id = ?",
        (canonical_id,),
    ).fetchone()


# --- per-site records on one product (Phase 6) -------------------------------


def canonical_lowest_by_site(conn, head: int):
    """Each shop's own record low on this group, cheapest shop first.

    The group-wide "plus bas" answers "has anyone ever sold this cheaper?"; this
    answers the question a reader actually acts on — *"has **this** shop ever
    sold it cheaper than it is asking today?"* One shop's 195 € beside its own
    180 € of three weeks ago is a reason to wait; the same 195 € beside another
    shop's long-gone 180 € is not.

    Per **shop**, not per listing, because a shop that lists the same display
    twice (a pre-order page and a restock page, which several do) has one record
    low, not two. The window picks the whole row of the minimum rather than a
    bare ``MIN`` so the date and the listing behind it come with it — a number
    with no date is not a record, it is a rumour.

    Over *every* observation whatever the availability was at the time, exactly
    like :func:`canonical_lowest_ever`: the price a shop displayed the day
    before it sold out is a real data point about that shop.
    """
    return conn.execute(
        f"""
WITH RECURSIVE {_FAMILY_CTE},
bas AS (
  SELECT p.site AS site, p.id AS product_id, p.name AS name, p.url AS url,
         o.price_eur AS prix_eur, o.price_amount AS prix,
         o.price_currency AS devise, o.price_raw AS price_raw,
         o.observed_at AS observed_at, o.availability AS availability,
         ROW_NUMBER() OVER (
           PARTITION BY p.site ORDER BY o.price_eur ASC, o.observed_at ASC, o.id ASC
         ) AS rang
  FROM products p
  JOIN family ON family.id = p.canonical_id
  JOIN observations o ON o.product_id = p.id
  WHERE o.price_eur IS NOT NULL
)
SELECT site, product_id, name, url, prix_eur, prix, devise, price_raw,
       observed_at, availability
FROM bas WHERE rang = 1
ORDER BY prix_eur ASC, site ASC
""",
        {"head": head},
    ).fetchall()


# --- the shop scorecard (Phase 6) --------------------------------------------
#
# One statistic, computed per request over ~11k listings and ~750 groups. No
# materialised table: the whole scan is milliseconds on the live database (see
# ``docs/web.md``), and a nightly rollup would be a second copy of these rules
# that goes stale the moment someone merges two groups.

#: A shop's cheapest *orderable, recently-served, priced* listing on one
#: canonical product — the atom everything below is computed from, and the one
#: place the population is defined.
#:
#: Four conditions, and each one is a way the comparison would otherwise lie:
#:
#: * ``price_eur IS NOT NULL`` and ``> 0`` — a listing whose price the scraper
#:   could not parse is not a data point, and a zero would make the deviation
#:   against the group median a division by zero rather than an outlier;
#: * ``availability IN`` the orderable set — a sold-out listing keeps its last
#:   price in the record, and letting it into a "who is cheapest" statistic
#:   scores a shop on a price nobody can pay;
#: * ``last_seen_at >= :cutoff`` — the same 48h window the "périmée" badge uses
#:   (:data:`web.insights.COMPARABLE_WINDOW`). A listing the fleet has not been
#:   served in two days may not be a current price at all, and a shop that went
#:   quiet in June must not go on winning today's comparisons with June's prices;
#: * ``MIN(price_eur)`` per ``(group, shop)`` — a shop with two listings on one
#:   product is one shop with one price, its cheapest.
#:
#: The join to ``latest`` is inner here where :func:`_canonical_body` needs the
#: opposite, and the difference is the point: a member with no observation at
#: all is a real state the recorder produces, and it is a *shop* worth counting
#: on the product page but not a *price* that can be compared. What matters is
#: that it must not remove its group — ``n_sites`` below counts *cells*, so a
#: group of three members one of which was never observed is still compared
#: across its two priced shops.
_SCORECARD_CELLS = f"""
{_CANON_CTE}, {_LATEST_CTE},
cell AS (
  SELECT {_RESOLVED_CANONICAL} AS gid, p.site AS site, MIN(o.price_eur) AS prix
  FROM products p
  LEFT JOIN canon ON canon.id = p.canonical_id
  JOIN latest l ON l.product_id = p.id
  JOIN observations o ON o.id = l.obs_id
  WHERE p.canonical_id IS NOT NULL
    AND o.price_eur IS NOT NULL
    AND o.price_eur > 0
    AND o.availability IN {SQL_ORDERABLE}
    AND p.last_seen_at >= :cutoff
  GROUP BY gid, p.site
),
comparable AS (
  SELECT gid, site, prix,
         COUNT(*) OVER (PARTITION BY gid) AS n_sites,
         MIN(prix) OVER (PARTITION BY gid) AS mini,
         ROW_NUMBER() OVER (PARTITION BY gid ORDER BY prix, site) AS rang
  FROM cell
)
"""

#: A group is only *comparable* when at least two shops answer for it. One shop
#: alone has no median to deviate from and nobody to be cheaper than.
MIN_SHOPS_PER_GROUP = 2

#: The grains the scorecard is aggregated at. Whitelisted **and** inlined: these
#: are column lists, not values, so they cannot be bound — and nothing outside
#: this dict ever reaches the string.
SCORECARD_GRAINS = {"site": "site", "site_game": "site, game"}


def _scorecard_sql(grain: str) -> str:
    """The aggregate, at one of :data:`SCORECARD_GRAINS`.

    The median is taken twice, the same way both times, because SQLite has no
    ``median()``: number the rows of a partition by the value, then average the
    middle one (odd ``n``: ``(n+1)/2 == (n+2)/2``, one row) or the middle two
    (even ``n``: integer division picks ``n/2`` and ``n/2+1``). ``AVG`` over a
    ``CASE`` that yields ``NULL`` elsewhere is what turns that into a single
    aggregate pass — ``AVG`` ignores NULLs.

    The deviation is against the **median** and not the mean for the reason the
    dispersion audit in ``CLAUDE.md`` gives: a group's tail is where the bad
    merges are, and one 1 229 € case mis-grouped with 214 € displays drags a
    mean far enough to score every honest shop in that group as "cheap".

    Ties on the minimum count for **every** shop holding them, so two shops at
    the same price are both "le moins cher" — the reader can buy at either. The
    comparison is exact rather than epsilon'd on purpose: ``mini`` is one of the
    ``prix`` values themselves (``MIN() OVER``), not a computed number, so the
    row it came from always matches it bit for bit.
    """
    cols = SCORECARD_GRAINS[grain]
    return f"""
WITH RECURSIVE {_SCORECARD_CELLS},
med AS (
  SELECT gid, AVG(prix) AS mediane
  FROM comparable
  WHERE n_sites >= {MIN_SHOPS_PER_GROUP}
    AND rang IN ((n_sites + 1) / 2, (n_sites + 2) / 2)
  GROUP BY gid
),
ecart AS (
  SELECT c.site AS site, cp.game AS game,
         (c.prix - m.mediane) / m.mediane * 100.0 AS ecart,
         CASE WHEN c.prix <= c.mini THEN 1 ELSE 0 END AS moins_cher
  FROM comparable c
  JOIN med m ON m.gid = c.gid
  JOIN canonical_products cp ON cp.id = c.gid
  WHERE c.n_sites >= {MIN_SHOPS_PER_GROUP}
),
classe AS (
  SELECT {cols}, ecart, moins_cher,
         ROW_NUMBER() OVER (PARTITION BY {cols} ORDER BY ecart) AS rang,
         COUNT(*) OVER (PARTITION BY {cols}) AS n
  FROM ecart
)
SELECT {cols}, MAX(n) AS n_produits,
       AVG(CASE WHEN rang IN ((n + 1) / 2, (n + 2) / 2) THEN ecart END) AS ecart_median,
       SUM(moins_cher) AS n_moins_cher
FROM classe
GROUP BY {cols}
"""


def scorecard_rows(conn, cutoff: str, *, grain: str = "site"):
    """The scorecard's aggregate rows at one grain. ``cutoff`` is an ISO instant.

    Every timestamp the recorder writes is aware UTC in the same ``+00:00`` form
    (verified over all 11,256 live rows), so the window is a string comparison
    in SQL rather than 11k ``datetime.fromisoformat`` calls in Python. The
    backfill's naive values are all from July and fall outside any 48h window
    whichever way they are read.
    """
    return conn.execute(_scorecard_sql(grain), {"cutoff": cutoff}).fetchall()


def scorecard_scope(conn, cutoff: str):
    """How much the scorecard is actually computed over: groups, cells, shops.

    Rendered on the page rather than left to the docs, because the honest
    reading of a shop's median deviation depends entirely on it: 178 comparable
    groups out of 754 canonical products is a real statistic about a *slice* of
    the catalogue, and a table that did not say so would read as a statement
    about all of it.
    """
    return conn.execute(
        f"""
WITH RECURSIVE {_SCORECARD_CELLS}
SELECT COUNT(DISTINCT gid) AS n_groupes, COUNT(*) AS n_cellules,
       COUNT(DISTINCT site) AS n_boutiques
FROM comparable WHERE n_sites >= {MIN_SHOPS_PER_GROUP}
""",
        {"cutoff": cutoff},
    ).fetchone()
