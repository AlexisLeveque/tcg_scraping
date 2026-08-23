"""What the record *says*, once you stop looking at one product at a time.

Two things live here, and both are statistics rather than lookups — which is
why they are their own module and not more functions in :mod:`web.queries`.
``queries`` owns the SQL; this owns the honesty around it.

**The shop scorecard** (``GET /boutiques``) ranks the fleet's 55 shops on how
their prices sit against everyone else's. That is a claim about the world, and a
claim about the world made from 11k rows of scraped HTML has exactly two ways to
be worthless: comparing things that are not the same product, and comparing
things that are the same product on a sample of two. The first is Phase 3's
problem and is handled by only ever computing over ``canonical_products``; the
second is handled here, by :data:`MIN_SAMPLE`, and it is the reason this module
exists at all.

**The cross-shop minimum** is the other half of a product page: "what was the
cheapest anyone was asking, on any given day?" is not any one shop's series, and
it cannot be read off the chart by eye once eight shops are on it.

Nothing here writes, and nothing here reads the clock: ``now`` is passed in, the
same instant the page is rendered against (:func:`web.app.create_app` injects
it), so a test dated to a fixed day answers the same way for ever.
"""

from __future__ import annotations

import math
from datetime import timedelta
from typing import NamedTuple

from scraper import models

from . import queries

#: How recently the fleet must have been served a listing for its price to count
#: as *current* — and therefore comparable. Same 48 hours as the "périmée" badge
#: on the product pages, and deliberately the same **constant**:
#: :data:`web.app.STALE_AFTER` is this value, so a listing badged out-of-date on
#: ``/p/{id}`` is exactly one that no longer scores its shop on ``/boutiques``.
#: Two numbers here would let a shop be ranked on a price the product page is
#: already warning the reader not to trust.
#:
#: 48h and not something shorter for the reason the badge gives: ``philibert``
#: is fetched weekdays 08–18h only (``config.SITE_ACTIVE_HOURS``) and would drop
#: out of every Saturday scorecard on a 24h window.
COMPARABLE_WINDOW = timedelta(hours=48)

#: How many comparable products a shop must appear on before it is **ranked**.
#:
#: This is the whole small-sample policy and it is a blunt instrument on purpose.
#: The live catalogue makes the failure concrete: ``lemaitredejeux`` is the
#: cheapest shop on 1 of the 1 products it can be compared on, and ``vcollect``
#: on 3 of 4 — 100% and 75%, against ``destocktcg``'s 45% over 40 products. Sort
#: by "% le moins cher" with those in the same table and the two shops nobody
#: should shop at lead it.
#:
#: A threshold, rather than a confidence interval or a shrunk estimator, because
#: this table is read on a phone: a Wilson lower bound would reorder the same
#: rows correctly and explain itself to nobody, while "not enough data yet" is a
#: sentence. The shops below the line are **still shown**, in their own table,
#: unranked and in alphabetical order — hiding them would misreport the fleet.
#:
#: Ten is chosen against the live distribution: it keeps the 20 shops that carry
#: 88% of the comparisons (649 of 737 cells) and sets aside 24 that carry 88 —
#: a median over fewer than ten overlaps is dominated by *which* products two
#: shops happen to both stock, not by how either prices.
MIN_SAMPLE = 10

#: The games a per-game split may report, in the order the columns are drawn.
#: Derived from :data:`scraper.models.Game` rather than restated, so a third game
#: appears here the day the fleet tracks one.
GAMES = tuple(game.value for game in models.Game)


class GameScore(NamedTuple):
    """One shop's numbers on one game."""

    game: str
    n_produits: int
    ecart_median: float | None
    n_moins_cher: int

    @property
    def part_moins_cher(self) -> float:
        return self.n_moins_cher / self.n_produits if self.n_produits else 0.0


class ShopScore(NamedTuple):
    """One row of the scorecard.

    ``ecart_median`` is a percentage: ``+4.0`` means "on the products this shop
    can be compared on, its price is typically 4% above the middle of the
    market". It is a median of per-product deviations and *not* a deviation of
    medians — a shop that stocks only cheap sets would otherwise score as cheap.

    ``n_produits`` is the sample, and it is a column on the page rather than a
    footnote: every other number in the row is only as good as it is.
    """

    site: str
    n_produits: int
    ecart_median: float | None
    n_moins_cher: int
    par_jeu: tuple

    @property
    def part_moins_cher(self) -> float:
        return self.n_moins_cher / self.n_produits if self.n_produits else 0.0

    @property
    def suffisant(self) -> bool:
        return self.n_produits >= MIN_SAMPLE


class Scorecard(NamedTuple):
    """The whole page's data, sample size included.

    ``lignes`` are the ranked shops and ``insuffisantes`` the ones below
    :data:`MIN_SAMPLE`; they are two lists and never one, because the entire
    point of the threshold is that the two populations must not be sorted
    against each other.
    """

    lignes: tuple
    insuffisantes: tuple
    n_groupes: int
    n_cellules: int
    n_boutiques: int
    n_groupes_total: int
    min_echantillon: int
    fenetre_heures: int


def _key_couverture(row: ShopScore):
    return (-row.n_produits, row.site)


def _key_ecart(row: ShopScore):
    # A shop with no computable median sorts last rather than first: SQL's NULL
    # is "we do not know", and "we do not know" is not "cheapest in France".
    return (math.inf if row.ecart_median is None else row.ecart_median, row.site)


def _key_ecart_desc(row: ShopScore):
    return (-math.inf if row.ecart_median is None else -row.ecart_median, row.site)


def _key_moins_cher(row: ShopScore):
    return (-row.part_moins_cher, -row.n_produits, row.site)


def _key_nom(row: ShopScore):
    return (row.site,)


#: ``?tri=`` → how the ranked table is ordered. A whitelist of *functions* and
#: not of SQL: the rows are 20-odd tuples already in memory by the time this
#: runs, and the ordering has to be applied to the ranked list alone — an
#: ``ORDER BY`` would have had to sort the two populations together, which is
#: exactly what :data:`MIN_SAMPLE` exists to prevent.
SCORECARD_SORTS = {
    "couverture": _key_couverture,
    "ecart": _key_ecart,
    "ecart_desc": _key_ecart_desc,
    "moins_cher": _key_moins_cher,
    "nom": _key_nom,
}
DEFAULT_SCORECARD_SORT = "couverture"

SCORECARD_SORT_LABELS = {
    "couverture": "Couverture",
    "ecart": "Écart médian (moins cher d'abord)",
    "ecart_desc": "Écart médian (plus cher d'abord)",
    "moins_cher": "Le moins cher le plus souvent",
    "nom": "Nom",
}


def cutoff(now) -> str:
    """The oldest ``last_seen_at`` still counted as a current price."""
    return (now - COMPARABLE_WINDOW).isoformat()


def scorecard(conn, *, now, sort: str = DEFAULT_SCORECARD_SORT) -> Scorecard:
    """Rank the shops over the products at least two of them currently price.

    Three queries, all of them aggregates in SQL over the same ``comparable``
    CTE: the per-shop numbers, the per-shop-per-game split, and the scope. What
    is done in Python is only what SQL should not decide — which rows have a
    big enough sample to be ranked, and in what order the ranked ones go.
    """
    since = cutoff(now)
    overall = queries.scorecard_rows(conn, since, grain="site")
    per_game = queries.scorecard_rows(conn, since, grain="site_game")
    scope = queries.scorecard_scope(conn, since)
    total = conn.execute(
        "SELECT COUNT(*) FROM canonical_products WHERE merged_into IS NULL"
    ).fetchone()[0]

    splits: dict[str, list] = {}
    for row in per_game:
        splits.setdefault(row["site"], []).append(
            GameScore(
                game=row["game"],
                n_produits=int(row["n_produits"] or 0),
                ecart_median=row["ecart_median"],
                n_moins_cher=int(row["n_moins_cher"] or 0),
            )
        )

    rows = []
    for row in overall:
        site = row["site"]
        by_game = splits.get(site, [])
        order = {game: i for i, game in enumerate(GAMES)}
        by_game.sort(key=lambda score: (order.get(score.game, len(order)), score.game))
        rows.append(
            ShopScore(
                site=site,
                n_produits=int(row["n_produits"] or 0),
                ecart_median=row["ecart_median"],
                n_moins_cher=int(row["n_moins_cher"] or 0),
                par_jeu=tuple(by_game),
            )
        )

    ranked = [row for row in rows if row.suffisant]
    thin = [row for row in rows if not row.suffisant]
    ranked.sort(key=SCORECARD_SORTS.get(sort, _key_couverture))
    thin.sort(key=_key_nom)

    return Scorecard(
        lignes=tuple(ranked),
        insuffisantes=tuple(thin),
        n_groupes=int(scope["n_groupes"] or 0) if scope else 0,
        n_cellules=int(scope["n_cellules"] or 0) if scope else 0,
        n_boutiques=int(scope["n_boutiques"] or 0) if scope else 0,
        n_groupes_total=int(total or 0),
        min_echantillon=MIN_SAMPLE,
        fenetre_heures=int(COMPARABLE_WINDOW.total_seconds() // 3600),
    )


# --- the cross-shop minimum, over time ---------------------------------------

#: The availabilities the minimum is computed over — the same "you can act on
#: this now" vocabulary as "prix mini" on the boards, derived from
#: :data:`web.queries.ORDERABLE` so the site cannot hold two opinions of it.
ORDERABLE = frozenset(queries.ORDERABLE)


def cross_site_minimum(rows) -> list[dict]:
    """The cheapest orderable price across all shops, as a step series.

    Fed :func:`web.queries.canonical_history` — every priced observation of
    every member, which is what the per-shop chart already draws. Replaying them
    in time order while holding each listing's last known state gives the one
    line the eight per-shop lines do not: *what the product actually cost, at
    its best, on any given day.*

    Three decisions, each of them the same one the rest of the site makes:

    * **Orderable only.** A sold-out listing keeps its last price in the record
      and would otherwise hold the minimum down for weeks at a price nobody
      could pay. When no member is orderable the series carries a ``None`` — a
      *gap* in the line, not a zero and not a straight segment across the hole.
    * **A listing keeps its last known state until it says otherwise**, because
      observations are change-points; it is not dropped when it goes quiet, for
      the same reason ``/p/{id}`` still shows a stale member's last price and
      badges it rather than hiding it.
    * **One point per change**, so the array is short enough to inline and the
      step line is drawn from the changes themselves rather than resampled.

    The series is extended to the last moment the fleet was served *any* member,
    carrying the last value — the same terminal point the per-shop series get,
    and for the same reason: the price held until we last looked.
    """
    events = sorted(rows, key=lambda row: str(row["observed_at"]))
    state: dict[int, tuple[float, str]] = {}
    points: list[dict] = []
    for row in events:
        price = row["prix_eur"]
        if price is None:
            continue
        state[row["product_id"]] = (float(price), row["availability"])
        buyable = [
            value for value, availability in state.values()
            if availability in ORDERABLE
        ]
        value = round(min(buyable), 2) if buyable else None
        if points and points[-1]["y"] == value:
            continue
        if points and points[-1]["x"] == row["observed_at"]:
            # Two observations bearing the *same* instant are one moment, and a
            # step series has one value per moment. Overwriting rather than
            # appending is what keeps the leading edge honest after a backfill,
            # which stamps every listing it seeds with a single timestamp: the
            # replay would otherwise walk down them one shop at a time and draw
            # a vertical plunge that never happened. Live on ME05 display FR
            # (``/p/51``, 28 listings) the series opened at 1 000 € and fell to
            # 220 € at the same instant — 8 of 716 groups showed the artefact.
            points[-1]["y"] = value
            continue
        points.append({"x": row["observed_at"], "y": value})

    if points:
        last_seen = max(str(row["last_seen_at"] or "") for row in rows)
        if last_seen > str(points[-1]["x"]):
            points.append({"x": last_seen, "y": points[-1]["y"], "actuel": True})
    return points


def current_by_site(members) -> dict:
    """``{site: cheapest current orderable price}`` over a group's members.

    Computed from the member rows the page already fetched rather than from a
    fourth query, and per **shop** rather than per listing, so it lines up with
    :func:`web.queries.canonical_lowest_by_site` and the two columns of the
    "plus bas par boutique" table are about the same thing.
    """
    current: dict = {}
    for row in members:
        if row["prix_eur"] is None or row["availability"] not in ORDERABLE:
            continue
        price = float(row["prix_eur"])
        site = row["site"]
        if site not in current or price < current[site]:
            current[site] = price
    return current
