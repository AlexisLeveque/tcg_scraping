"""The collection screens: what I own, what it cost, what it is worth.

Phase A of ``docs/collection-plan.md`` — the backbone. Orders, the physical
units they brought in, hand-entered valuations, the §5 ladder that turns those
into one number per object, and the four screens that make the whole thing
usable from a phone.

It reuses :mod:`web.admin`'s shape wholesale, because the shape is the part
that has already been argued:

**The guard is on the router, not on the routes.** :func:`web.auth.admin_guard`
is declared once in the ``APIRouter`` below, so a route added here later is
protected because it is *on* this router. And the router is mounted only when
``WEB_ADMIN_ENABLED`` — plan §6 asks for exactly that, for a sharper reason than
the review screens have: this is a record of purchases, and a host reading a
*copy* of the database has no business rendering one.

**No SQL lives in this file.** Every read and every write is a call into
:mod:`scraper.collection`, which owns the schema, the validation, the shipping
allocation and the valuation ladder — so ``tests/test_collection.py`` can test
the rules of money without an HTTP client anywhere near them, and so a second
notion of "what is this worth" cannot grow inside a route handler.

**Writes take their own connection, opened at the top of a POST and closed at
the bottom.** :func:`scraper.collection.connect` attaches ``history.db``
read-only, so these handlers can read a price and are structurally unable to
write one. A transaction is never held open across a template render: cron is
writing the price database every five minutes.

Two things are genuinely this module's own.

**The rates never reach the network.** A hand-entered CHF order has to be
converted, and :func:`scraper.fx.get_rates` would otherwise make an HTTPS call
inside a form POST. The fetch injected here always raises, which walks the rest
of that function's own ladder — a cache of any age, then
``config.FX_FALLBACK_RATES`` — and on the box the cache is never more than five
minutes old because the fleet refreshes it before every run.

**Every total is printed with what it is made of.** Plan §5's honesty rule: a
value is a rung, and the rung is carried into the template beside the number.
The dashboard prints the breakdown under the total for the same reason
``/boutiques`` prints its sample size above its table — a figure whose
provenance is not on the screen is a figure people stop believing.
"""

from __future__ import annotations

import logging
import re

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from scraper import collection as store, fx

from . import db, queries
from .auth import admin_guard

logger = logging.getLogger(__name__)

router = APIRouter(
    prefix="/collection",
    dependencies=[Depends(admin_guard)],
    default_response_class=HTMLResponse,
)


def _no_network():
    """The ``fetch`` :func:`scraper.fx.get_rates` is given here. See the module docstring."""
    raise RuntimeError("pas d'appel réseau depuis une requête web")


def _rates(request: Request) -> dict:
    state = request.app.state
    return fx.get_rates(
        state.fx_cache_path,
        ttl_hours=state.fx_ttl_hours,
        fallback=state.fx_fallback_rates,
        fetch=_no_network,
    )


def _open(request: Request):
    """A collection connection with the price database attached read-only."""
    return store.connect(
        request.app.state.collection_db_path,
        history_db=request.app.state.db_path,
    )


def _templates(request: Request):
    return request.app.state.templates


def _render(request: Request, template: str, context: dict, status: int = 200):
    """Render, with the two vocabularies every one of these screens needs.

    ``ECHELONS`` and ``SENS`` are injected here rather than passed by each route
    because every collection template prints a rung somewhere, and a screen that
    was handed one and not the other renders a bare ``item`` slug where a
    sentence should be. They are the store's own tables, so there is no second
    copy of what a rung is called.
    """
    return _templates(request).TemplateResponse(
        request,
        template,
        {
            "request": request,
            "ECHELONS": store.RUNG_LABELS,
            "SENS": store.RUNG_MEANING,
            # The instant the page's staleness badges are drawn against, so the
            # ``is_stale`` global these templates call is the *same* one the
            # product pages use — one 48h window for the whole site, and one
            # instant per render.
            "now": request.app.state.clock(),
            **context,
        },
        status_code=status,
    )


def _today(request: Request):
    """The day every freshness comparison on this request is made against.

    Off ``app.state.clock`` — the same injected clock the staleness badges use —
    so a test can date its fixture and get the same page forever, and so one
    render cannot straddle midnight and badge two identical valuations
    differently.
    """
    return request.app.state.clock().date()


def _erreur(request: Request, message: str, status: int = 400):
    """Refuse a write in the site's own words, having written nothing.

    Every :class:`scraper.collection.CollectionError` is a statement about what
    somebody typed, so it is shown as a page and not as a 500: the transaction
    was rolled back inside the store before the exception left it.
    """
    return _render(request, "collection/erreur.html", {"message": message}, status)


def _introuvable(request: Request, message: str):
    return _render(request, "introuvable.html", {"message": message}, status=404)


#: Everything that is punctuation rather than number in a pasted French price:
#: the currency sign, and the three spaces used as a thousands separator —
#: ordinary, no-break (U+00A0) and narrow no-break (U+202F). A copy from a shop
#: page or from Cardmarket brings whichever one that site's CSS produced, and
#: which one it was is not something anybody should have to notice.
_PRICE_NOISE = re.compile(r"[\s\u00a0\u202f€$]")


def _decimal(value, *, field: str, default=0.0) -> float:
    """A number out of a form field, accepting a price as it was pasted.

    ``"12,34 €"`` is what every French shop prints and what the layout on this
    box types, so refusing it would make the form annoying in exactly the way
    that stops an inventory from being kept up to date. The same latitude
    ``deals.parse_price`` already gives the fleet, and plan §4.7 asks for by
    name.
    """
    text = _PRICE_NOISE.sub("", (value or "")).replace(",", ".")
    if not text:
        return default
    try:
        return float(text)
    except ValueError:
        raise store.CollectionError(f"{field} : montant illisible ({value!r})") from None


# --- the dashboard -----------------------------------------------------------


@router.get("")
@router.get("/")
def tableau(request: Request):
    """Invested, worth, ±, and what the "worth" is actually made of.

    Both totals plan §4.1 insists on, never blended: the **valeur** column is the
    ladder's answer per object (a resale figure where one has been entered, a
    shop price where it has not), and **remplacement** is what it would cost to
    buy the whole thing again today. A dashboard that prints only the second and
    calls it "the value of my collection" flatters the portfolio systematically,
    which is the mistake most trackers make.
    """
    # One instant and one pass over the rows. ``_ITEMS_SQL`` is a recursive walk
    # plus two aggregates over the whole observation table, and ``portfolio``
    # takes ``rows=`` for exactly this reason; calling both without it ran it
    # twice per render and let two halves of one page be dated differently.
    today = _today(request)
    conn = _open(request)
    try:
        rows = store.items(conn, today=today)
        stats = store.portfolio(conn, today=today, rows=rows)
    finally:
        conn.close()
    recents = [(row, store.choose_value(row, today)) for row in rows[:10]]
    return _render(
        request,
        "collection/tableau.html",
        {
            "stats": stats,
            "recents": recents,
            # No separate "plus_value": it is ``stats.latente_eur``, derived from
            # the two figures printed beside it so the three cannot disagree.
            "fenetre_jours": store.VALUATION_FRESH.days,
        },
    )


# --- the inventory -----------------------------------------------------------


def _item_filters(request: Request) -> dict:
    params = request.query_params
    etat = (params.get("etat") or "").strip()
    return {
        "etat": etat if etat in store.ITEM_STATES else "",
        "jeu": (params.get("jeu") or "").strip().lower(),
        "extension": (params.get("extension") or "").strip().upper(),
        "lien": (params.get("lien") or "").strip(),
    }


@router.get("/objets")
def objets(request: Request):
    """The inventory, with the two badges that say what needs attention.

    "Non lié" is an object no canonical group has been chosen for, so nothing
    but its purchase price can value it. "Prix périmé" is one whose hand-entered
    figure has aged past :data:`scraper.collection.VALUATION_FRESH` and has
    therefore *stopped counting* — the number on the row fell back to the shop
    price. Both are work queues rather than decorations, which is why they are
    filters and not just chips.
    """
    filtres = _item_filters(request)
    today = _today(request)
    conn = _open(request)
    try:
        rows = store.items(
            conn,
            states=[filtres["etat"]] if filtres["etat"] else None,
            today=today,
        )
    finally:
        conn.close()

    lignes = []
    for row in rows:
        value = store.choose_value(row, today)
        if filtres["jeu"] and (row["game"] or "") != filtres["jeu"]:
            continue
        if filtres["extension"] and (row["set_code"] or "") != filtres["extension"]:
            continue
        if filtres["lien"] == "non" and row["cid"] is not None:
            continue
        if filtres["lien"] == "oui" and row["cid"] is None:
            continue
        if filtres["lien"] == "perime" and not value.stale:
            continue
        lignes.append((row, value))

    return _render(
        request,
        "collection/objets.html",
        {
            "lignes": lignes,
            "filtres": filtres,
            "etats": store.ITEM_STATES,
            "n_total": len(rows),
            "investi": round(sum(float(r["unit_cost_eur"] or 0) for r, _ in lignes), 2),
            "valeur": round(sum(v.amount_eur or 0 for _, v in lignes), 2),
        },
    )


@router.get("/objet/{item_id}")
def objet(request: Request, item_id: int, message: str = "", erreur: str = ""):
    """One owned unit: what it cost, what it is worth, and on what basis."""
    today = _today(request)
    conn = _open(request)
    try:
        # ``today`` both ways round, and it has to be: it binds the freshness
        # cutoff for the cards rung *inside* the query, while ``choose_value``
        # applies the same cutoff in Python to the other two. Passing it to one
        # and not the other had the object page and its own opening page
        # disagree about whether a card estimate had expired.
        row = store.item(conn, item_id, today=today)
        if row is None:
            return _introuvable(request, "Objet introuvable.")
        value = store.choose_value(row, today)
        estimations = store.valuations(conn, scope="item", target_id=item_id)
        groupe = (
            store.valuations(conn, scope="canonical", target_id=row["cid"])
            if row["cid"] is not None
            else []
        )
        vente = store.sale(conn, item_id)
    finally:
        conn.close()
    return _render(
        request,
        "collection/objet.html",
        {
            "objet": row,
            "valeur": value,
            "vente": vente,
            "estimations": estimations,
            "estimations_groupe": groupe,
            "etats": store.ITEM_STATES,
            "sources": store.VALUATION_SOURCES,
            "fenetre_jours": store.VALUATION_FRESH.days,
            "aujourdhui": today.isoformat(),
            "message": message,
            "erreur": erreur,
        },
    )


@router.post("/objet/{item_id}")
def modifier(
    request: Request,
    item_id: int,
    label: str = Form(""),
    state: str = Form(""),
    storage: str = Form(""),
    note: str = Form(""),
    opened_on: str = Form(""),
):
    """Edit the handful of fields a human owns on an object.

    Never the cost: that is a fact of the order it came from, and a screen that
    can retype it is a screen where a total quietly stops reconciling with a
    bank statement. Correcting a price means correcting the order.
    """
    conn = _open(request)
    try:
        store.update_item(
            conn,
            item_id,
            label=label,
            state=state,
            storage=storage,
            note=note,
            opened_on=opened_on,
        )
    except store.CollectionError as exc:
        logger.warning("modification refusée sur l'objet %s : %s", item_id, exc)
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse(f"/collection/objet/{item_id}?message=enregistre", 303)


# --- attaching an object to a canonical product ------------------------------


@router.get("/objet/{item_id}/lier")
def lier(request: Request, item_id: int, q: str = "", vides: str = ""):
    """Choose the canonical product an object *is* — search-as-you-type.

    ``/admin/produit/{id}/rattacher`` with a different subject, down to reusing
    :func:`web.queries.search_canonicals` unchanged: the reader is picking one
    group out of many by its identity string, which is the same job. The search
    runs on a **read-only** history connection while the write goes through the
    collection one; nothing here can alter a group.
    """
    today = _today(request)
    conn = _open(request)
    try:
        row = store.item(conn, item_id, today=today)
        if row is None:
            return _introuvable(request, "Objet introuvable.")
        value = store.choose_value(row, today)
    finally:
        conn.close()

    read = db.connect(request.app.state.db_path)
    try:
        candidats = queries.search_canonicals(
            read, q.strip(), include_empty=vides in ("1", "true", "on")
        )
        actuel = (
            queries.canonical_stats(read, row["cid"]) if row["cid"] is not None else None
        )
    finally:
        read.close()

    context = {
        "objet": row,
        "valeur": value,
        "actuel": actuel,
        "candidats": candidats,
        "q": q,
        "vides": vides in ("1", "true", "on"),
    }
    template = (
        "collection/_candidats.html"
        if request.headers.get("HX-Request")
        else "collection/lier.html"
    )
    return _render(request, template, context)


@router.post("/objet/{item_id}/lier")
def relier(request: Request, item_id: int, canonical_id: str = Form("")):
    """Attach the object to a group, or release it with an empty value."""
    conn = _open(request)
    try:
        store.attach_item(conn, item_id, canonical_id.strip() or None)
    except store.CollectionError as exc:
        logger.warning("rattachement refusé sur l'objet %s : %s", item_id, exc)
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse(f"/collection/objet/{item_id}?message=lie", 303)


# --- the money that comes back -----------------------------------------------


@router.post("/objet/{item_id}/vente")
def vendre(
    request: Request,
    item_id: int,
    sold_on: str = Form(""),
    gross: str = Form(""),
    fees: str = Form("0"),
    shipping_paid: str = Form("0"),
    channel: str = Form(""),
    currency: str = Form("EUR"),
    note: str = Form(""),
):
    """Record that this object was sold, which also marks it sold.

    Both facts in one transaction, in the store — an object with a sale and a
    state of "scellé" is a contradiction no screen should be able to create.
    """
    conn = _open(request)
    try:
        store.record_sale(
            conn,
            item_id=item_id,
            sold_on=sold_on,
            gross=_decimal(gross, field="prix de vente"),
            fees=_decimal(fees, field="frais"),
            shipping_paid=_decimal(shipping_paid, field="port payé"),
            channel=channel,
            currency=currency,
            note=note,
            rates=_rates(request),
        )
    except store.CollectionError as exc:
        logger.warning("vente refusée sur l'objet %s : %s", item_id, exc)
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse(f"/collection/objet/{item_id}?message=vendu", 303)


@router.post("/vente/{sale_id}/supprimer")
def annuler_vente(request: Request, sale_id: int, retour: str = Form("/collection")):
    """Undo a mistyped sale, putting the object back in the state it left."""
    conn = _open(request)
    try:
        store.delete_sale(conn, sale_id)
    except store.CollectionError as exc:
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse(_safe_return(retour, "vente-supprimee"), 303)


@router.get("/ventes")
def ventes(request: Request, message: str = ""):
    """What has been sold, and what each one actually returned.

    The realised half of plan §4.3, per sale rather than as one total: a
    portfolio's realised gain is the sum of a handful of decisions, and the
    dashboard figure is only worth believing if the decisions behind it can be
    read one by one.
    """
    conn = _open(request)
    try:
        rows = store.sales(conn)
    finally:
        conn.close()
    return _render(
        request,
        "collection/ventes.html",
        {
            "ventes": rows,
            "net_eur": round(sum(float(r["net_eur"] or 0) for r in rows), 2),
            "gain_eur": round(sum(float(r["gain_eur"] or 0) for r in rows), 2),
            "message": message,
        },
    )


# --- what came out of the box ------------------------------------------------


@router.get("/ouvertures")
def ouvertures(request: Request):
    """Was it worth opening? — plan §4.4, over every box that was.

    "Ce display m'a coûté 189 €, il a rendu 240 € de cartes", one line per
    opening. The plan calls this the feature the request describes without
    naming it, and the reason is the last column: repeated over ten displays it
    answers *faut-il ouvrir ou garder scellé ?* out of this collection's own
    record rather than out of a forum thread.

    The verdict counts only openings that carry at least one price, and the page
    says how many that is. A box opened and never typed up returns 0 € and would
    otherwise read as the worst purchase ever made — the same sample-size
    honesty ``/boutiques`` prints above its own table.
    """
    today = _today(request)
    conn = _open(request)
    try:
        rapport = store.openings(conn, today=today)
    finally:
        conn.close()
    return _render(
        request,
        "collection/ouvertures.html",
        {"rapport": rapport, "fenetre_jours": store.VALUATION_FRESH.days},
    )


@router.get("/objet/{item_id}/ouverture")
def ouverture(request: Request, item_id: int, message: str = ""):
    """Enter what came out of one box, and see what it gave back.

    Two kinds of line, and the difference is the whole reason this screen gets
    used more than once: the notable cards, one row each because they diverge —
    one gets graded, one gets sold — and **one bulk line** for the remainder,
    because nobody types two hundred commons after every display and everybody
    types "le reste : ~190 cartes, 8 €".
    """
    today = _today(request)
    conn = _open(request)
    try:
        row = store.item(conn, item_id, today=today)
        if row is None:
            return _introuvable(request, "Objet introuvable.")
        lignes = [
            (ligne, store.card_value(ligne, today))
            for ligne in store.cards(conn, item_id=item_id)
        ]
        # Every figure entered on every card, not just the one the ladder is
        # using. Without this the page had no way to *remove* a card price, and
        # since :func:`scraper.collection.delete_card` refuses while one stands,
        # a card typed in wrong and estimated once could never be deleted at
        # all — the button was there and always landed on the error page.
        estimations = {
            ligne["id"]: store.valuations(conn, scope="card", target_id=ligne["id"])
            for ligne, _ in lignes
        }
        rapport = store.opening(conn, item_id, today=today)
    finally:
        conn.close()
    notables = [pair for pair in lignes if not pair[0]["is_bulk"]]
    vrac = next((pair for pair in lignes if pair[0]["is_bulk"]), None)
    return _render(
        request,
        "collection/ouverture.html",
        {
            "objet": row,
            "rapport": rapport,
            "notables": notables,
            "vrac": vrac,
            "estimations": estimations,
            "etats": store.CARD_STATES,
            "sources": store.VALUATION_SOURCES,
            "fenetre_jours": store.VALUATION_FRESH.days,
            "aujourdhui": today.isoformat(),
            "message": message,
        },
    )


@router.post("/objet/{item_id}/carte")
def ajouter_carte(
    request: Request,
    item_id: int,
    name: str = Form(""),
    set_code: str = Form(""),
    number: str = Form(""),
    language: str = Form(""),
    variant: str = Form(""),
    grade: str = Form(""),
    grading_cost: str = Form("0"),
    cardmarket_url: str = Form(""),
    note: str = Form(""),
    opened_on: str = Form(""),
):
    """Record one notable card, opening the box in the same transaction."""
    conn = _open(request)
    try:
        store.add_card(
            conn,
            item_id,
            name=name,
            set_code=set_code,
            number=number,
            language=language,
            variant=variant,
            grade=grade,
            grading_cost=_decimal(grading_cost, field="coût de gradation"),
            cardmarket_url=cardmarket_url,
            note=note,
            opened_on=opened_on or None,
        )
    except store.CollectionError as exc:
        logger.warning("carte refusée sur l'objet %s : %s", item_id, exc)
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse(
        f"/collection/objet/{item_id}/ouverture?message=carte", 303
    )


@router.post("/objet/{item_id}/vrac")
def enregistrer_vrac(
    request: Request,
    item_id: int,
    quantity: str = Form("0"),
    note: str = Form(""),
    opened_on: str = Form(""),
):
    """Create or correct the one bulk line — "le reste : ~190 cartes"."""
    conn = _open(request)
    try:
        store.set_bulk(
            conn,
            item_id,
            quantity=int(_decimal(quantity, field="nombre de cartes")),
            note=note,
            opened_on=opened_on or None,
        )
    except (store.CollectionError, ValueError) as exc:
        logger.warning("vrac refusé sur l'objet %s : %s", item_id, exc)
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse(f"/collection/objet/{item_id}/ouverture?message=vrac", 303)


@router.post("/carte/{card_id}")
def modifier_carte(
    request: Request,
    card_id: int,
    retour: str = Form(""),
    name: str = Form(""),
    set_code: str = Form(""),
    number: str = Form(""),
    language: str = Form(""),
    variant: str = Form(""),
    grade: str = Form(""),
    grading_cost: str = Form("0"),
    state: str = Form(""),
    cardmarket_url: str = Form(""),
    note: str = Form(""),
):
    """Edit one card line. Never its box: a card moves between openings only by
    being deleted and re-entered, because "which product produced this card" is
    the fact plan §4.4's whole report is built on."""
    conn = _open(request)
    try:
        store.update_card(
            conn,
            card_id,
            name=name,
            set_code=set_code,
            number=number,
            language=language,
            variant=variant,
            grade=grade,
            grading_cost=_decimal(grading_cost, field="coût de gradation"),
            state=state,
            cardmarket_url=cardmarket_url,
            note=note,
        )
    except store.CollectionError as exc:
        logger.warning("modification refusée sur la carte %s : %s", card_id, exc)
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse(_safe_return(retour, "carte-modifiee"), 303)


@router.post("/carte/{card_id}/supprimer")
def supprimer_carte(request: Request, card_id: int, retour: str = Form("")):
    conn = _open(request)
    try:
        store.delete_card(conn, card_id)
    except store.CollectionError as exc:
        logger.warning("suppression refusée sur la carte %s : %s", card_id, exc)
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse(_safe_return(retour, "carte-supprimee"), 303)


@router.post("/carte/{card_id}/vente")
def vendre_carte(
    request: Request,
    card_id: int,
    retour: str = Form(""),
    sold_on: str = Form(""),
    gross: str = Form(""),
    fees: str = Form("0"),
    shipping_paid: str = Form("0"),
    channel: str = Form(""),
    currency: str = Form("EUR"),
    note: str = Form(""),
):
    """Sell one card out of an opened box.

    The same store function as an object's sale, with the other target — so the
    card leaves the box's value and enters the realised figure in one
    transaction, and ``/collection/ventes`` lists it beside the displays without
    anything having to remember that cards exist.
    """
    conn = _open(request)
    try:
        store.record_sale(
            conn,
            card_id=card_id,
            sold_on=sold_on,
            gross=_decimal(gross, field="prix de vente"),
            fees=_decimal(fees, field="frais"),
            shipping_paid=_decimal(shipping_paid, field="port payé"),
            channel=channel,
            currency=currency,
            note=note,
            rates=_rates(request),
        )
    except store.CollectionError as exc:
        logger.warning("vente refusée sur la carte %s : %s", card_id, exc)
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse(_safe_return(retour, "carte-vendue"), 303)


# --- hand-entered prices -----------------------------------------------------


@router.post("/estimation")
def estimer(
    request: Request,
    scope: str = Form("canonical"),
    item_id: str = Form(""),
    canonical_id: str = Form(""),
    card_id: str = Form(""),
    retour: str = Form("/collection"),
    amount: str = Form(""),
    currency: str = Form("EUR"),
    source: str = Form("cardmarket"),
    checked_on: str = Form(""),
    url: str = Form(""),
    note: str = Form(""),
):
    """Record what the thing is actually worth, from Cardmarket or a real sale.

    Plan §4.7: Cardmarket has no public API and scraping it is against their
    terms, so this is typed by hand *by design* rather than as a stopgap. What
    the form can do is make it painless — the URL is remembered on the group so
    it is looked up once, the amount accepts ``12,34 €`` as pasted, and the date
    defaults to today because a figure with no date cannot be known to have
    rotted.
    """
    # The two ids are posted separately and the scope chooses between them.
    # A single "target_id" field whose meaning depended on a <select> beside it
    # is how an item valuation gets written against a canonical id: the two are
    # unrelated sequences, so the wrong one is a valid-looking number pointing
    # at a different object, and nothing downstream can tell.
    target_id = {"item": item_id, "card": card_id}.get(scope, canonical_id)
    conn = _open(request)
    try:
        store.set_valuation(
            conn,
            scope=scope,
            target_id=target_id,
            amount=_decimal(amount, field="estimation"),
            currency=currency,
            source=source,
            checked_on=checked_on or None,
            url=url,
            note=note,
            rates=_rates(request),
        )
    except store.CollectionError as exc:
        logger.warning("estimation refusée (%s %s) : %s", scope, target_id, exc)
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse(_safe_return(retour, "estimee"), 303)


@router.post("/estimation/{valuation_id}/supprimer")
def supprimer_estimation(
    request: Request, valuation_id: int, retour: str = Form("/collection")
):
    conn = _open(request)
    try:
        store.delete_valuation(conn, valuation_id)
    except store.CollectionError as exc:
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse(_safe_return(retour, "supprimee"), 303)


def _safe_return(target: str, message: str) -> str:
    r"""Where to send the reader back to, refusing anywhere but this site.

    A ``retour`` that came off a form is attacker-controlled in principle, and a
    redirect that will follow it anywhere is an open redirect. Only a path on
    this site is accepted — never a scheme, a host, or the protocol-relative
    ``//evil.test`` that reads as a path and is not one.

    **A backslash is a second slash here**, which is the part a hand-written
    check misses: the WHATWG URL parser treats ``\`` after the leading ``/`` as
    ``/`` for http(s), so ``/\evil.test/x`` resolves to ``http://evil.test/x``
    in Chrome, Firefox and Safari alike while passing a ``startswith("//")``
    test. Both characters are refused in that position, and a stray control
    character — a CR or LF, which is header injection rather than a redirect —
    with them.
    """
    target = (target or "").strip()
    if (
        not target.startswith("/")
        or target[1:2] in ("/", "\\")
        or any(char in target for char in "\r\n\t\0")
    ):
        target = "/collection"
    joiner = "&" if "?" in target else "?"
    return f"{target}{joiner}message={message}"


# --- orders ------------------------------------------------------------------


#: The order filters, as the three questions plan §4.2 asks rather than as six
#: raw statuses. "What am I still waiting for?" is a question somebody asks
#: weekly; "which of these orders is in state *expédié*" is not.
ORDER_FILTERS = {
    "engage": store.COMMITTED_STATUSES,
    "attendu": store.AWAITED_STATUSES,
    "depense": store.CHARGED_STATUSES,
    "mort": store.DEAD_ORDER_STATUSES,
}

ORDER_FILTER_LABELS = {
    "": "Toutes",
    "engage": "Engagées (pas encore débitées)",
    "attendu": "Attendues (payées, pas reçues)",
    "depense": "Débitées",
    "mort": "Annulées ou remboursées",
}


@router.get("/commandes")
def commandes(request: Request, message: str = "", etat: str = ""):
    """Every purchase, newest first, with what it brought in.

    The reconciliation column is the plan's §3 "store both and warn": the sum of
    the lines plus postage against the figure typed as the total. They agree on
    every well-entered order, and when they do not it is a typo worth seeing
    rather than a difference to absorb silently.

    ``etat`` filters by plan §4.2's groupings and not by raw status, because the
    groupings are the questions: ``attendu`` is the "what am I still waiting
    for?" list, which is the one worth opening every week.
    """
    etat = etat if etat in ORDER_FILTERS else ""
    conn = _open(request)
    try:
        rows = store.orders(conn)
    finally:
        conn.close()
    lignes = []
    for row in rows:
        if etat and (row["status"] or "") not in ORDER_FILTERS[etat]:
            continue
        attendu = store.order_total(
            row["items_total"] or 0, row["shipping"], row["fees"], row["discount"]
        )
        lignes.append((row, round(attendu - (row["total"] or 0), 2)))
    return _render(
        request,
        "collection/commandes.html",
        {
            "lignes": lignes,
            "etat": etat,
            "filtres_etat": ORDER_FILTER_LABELS,
            "statuts": store.ORDER_STATUSES,
            "morts": store.DEAD_ORDER_STATUSES,
            "n_total": len(rows),
            "total_eur": round(
                sum(float(row["total_eur"] or 0) for row, _ in lignes), 2
            ),
            "message": message,
        },
    )


@router.post("/commandes/{order_id}/etat")
def changer_etat(request: Request, order_id: int, status: str = Form("")):
    """Move an order along — the one control that changes three dashboard figures.

    And, for ``annulé``/``remboursé``, whether its objects are owned at all: a
    cancelled pre-order never delivered anything, so its items leave the totals
    with its money.
    """
    conn = _open(request)
    try:
        store.set_order_status(conn, order_id, status)
    except store.CollectionError as exc:
        logger.warning("état refusé sur la commande %s : %s", order_id, exc)
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse("/collection/commandes?message=etat", 303)


@router.get("/commandes/nouvelle")
def nouvelle(request: Request, canonical_id: int = Query(0), erreur: str = ""):
    """The order form, prefilled from a product page when it came from one.

    Plan §4.8's point, and the reason this button exists on ``/p/{id}``: most
    past purchases came from a shop the fleet already scrapes, so the name, the
    game, the set, the type, the language and today's cheapest price are already
    known. What is left to type is the date and what was actually paid — which
    is the difference between an inventory that gets filled in and one that does
    not.
    """
    prefill = None
    if canonical_id:
        conn = _open(request)
        try:
            prefill = store.canonical_snapshot(conn, canonical_id)
        finally:
            conn.close()
    return _render(
        request,
        "collection/nouvelle.html",
        {
            "prefill": prefill,
            "etats": store.ITEM_STATES,
            "statuts": store.ORDER_STATUSES,
            "aujourdhui": _today(request).isoformat(),
            "erreur": erreur,
        },
    )


@router.post("/commandes")
async def creer_commande(request: Request):
    """Record one purchase and the units it brought in.

    The form posts parallel arrays — one entry per line — rather than a nested
    structure, because that is what an HTML form without JavaScript can express,
    and this site has to keep working with it off (the same reason every htmx
    control here still carries ``method``/``action``).
    """
    form = await request.form()
    labels = form.getlist("label")
    prices = form.getlist("unit_price")
    quantities = form.getlist("quantity")
    canonicals = form.getlist("line_canonical_id")
    games = form.getlist("line_game")
    sets = form.getlist("line_set_code")
    types = form.getlist("line_product_type")
    languages = form.getlist("line_language")

    try:
        lines = []
        for index, label in enumerate(labels):
            if not (label or "").strip():
                # A blank line is an unused row of the form, not an error: the
                # form always offers more rows than an order usually has.
                continue

            def pick(values, default=""):
                return values[index] if index < len(values) else default

            lines.append(
                store.OrderLine(
                    label=label,
                    unit_price=_decimal(pick(prices), field=f"« {label} » : prix"),
                    quantity=int(_decimal(pick(quantities), field="quantité", default=1)),
                    canonical_id=pick(canonicals) or None,
                    game=pick(games) or None,
                    set_code=pick(sets) or None,
                    product_type=pick(types) or None,
                    language=pick(languages) or None,
                )
            )
        if not lines:
            raise store.CollectionError("aucune ligne remplie")

        total_raw = (form.get("total") or "").strip()
        conn = _open(request)
        try:
            result = store.record_order(
                conn,
                placed_on=form.get("placed_on") or "",
                site=form.get("site") or None,
                shop_label=form.get("shop_label") or "",
                external_ref=form.get("external_ref") or None,
                currency=form.get("currency") or "EUR",
                shipping=_decimal(form.get("shipping"), field="port"),
                fees=_decimal(form.get("fees"), field="frais"),
                discount=_decimal(form.get("discount"), field="remise"),
                total=_decimal(total_raw, field="total") if total_raw else None,
                status=form.get("status") or "reçu",
                note=form.get("note") or "",
                lines=lines,
                rates=_rates(request),
            )
        finally:
            conn.close()
    except store.CollectionError as exc:
        logger.warning("commande refusée : %s", exc)
        return _erreur(request, str(exc))
    except ValueError as exc:
        return _erreur(request, f"formulaire illisible : {exc}")

    logger.info(
        "commande %s enregistrée : %d objet(s), %.2f €",
        result.order_id, len(result.item_ids), result.total_eur,
    )
    return RedirectResponse("/collection/commandes?message=enregistree", 303)


def _montant(value) -> str:
    """A stored amount as the form should show it: two decimals, or blank.

    The route formats and the template echoes, rather than the other way round.
    A rejected form has to come back carrying **what the human actually typed**,
    including the "beaucoup" that got it rejected, and a template applying
    ``%.2f`` to that raises inside the error page.
    """
    return "" if value is None else f"{float(value):.2f}"


def _lignes_formulaire(lignes) -> list[dict]:
    """Store lines as the edit form's rows."""
    return [
        {
            "lot_key": ligne["lot_key"],
            "label": ligne["label"],
            "unit_price": _montant(ligne["unit_price"]),
            "quantity": ligne["quantity"],
            "canonical_id": ligne["canonical_id"],
            "game": ligne["game"],
            "set_code": ligne["set_code"],
            "product_type": ligne["product_type"],
            "language": ligne["language"],
            "n_locked": ligne["n_locked"],
        }
        for ligne in lignes
    ]


def _total_saisi(commande) -> str:
    """The total, prefilled *only* when somebody typed it.

    ``orders.total`` is NOT NULL, so a total nobody typed is stored as the
    computed one and the database cannot tell the two apart — but the list
    page's own gap can: no gap means the parts already say it. Prefilling
    regardless turns every computed total into a typed one, so correcting a
    postage would re-allocate onto the *old* total and open the very "écart"
    the correction was made to close. Blank ⇒ recomputed, which reproduces the
    same number when nothing else changed.
    """
    ecart = round(
        store.order_total(
            commande["items_total"] or 0,
            commande["shipping"],
            commande["fees"],
            commande["discount"],
        )
        - (commande["total"] or 0),
        2,
    )
    return _montant(commande["total"]) if ecart else ""


def _reafficher(request: Request, order_id: int, form, message: str):
    """The edit form again, carrying the submission that was just refused.

    Rows come back **as they were typed** — the store refused them, so they are
    not necessarily parseable, and formatting them here is what would turn a
    refusal into a 500. The encumbrance counts are re-read from the database by
    ``lot_key``, since those are facts about the order rather than about the
    form; a row whose lot is unknown (a new line) simply has none.
    """
    conn = _open(request)
    try:
        commande = store.order(conn, order_id)
        stockees = store.order_lines(conn, order_id) if commande else []
    finally:
        conn.close()
    if commande is None:
        return _introuvable(request, f"commande introuvable : {order_id}")

    verrous = {ligne["lot_key"]: ligne["n_locked"] for ligne in stockees}
    champs = (
        ("label", "label"),
        ("unit_price", "unit_price"),
        ("quantity", "quantity"),
        ("lot_key", "lot_key"),
        ("line_canonical_id", "canonical_id"),
        ("line_game", "game"),
        ("line_set_code", "set_code"),
        ("line_product_type", "product_type"),
        ("line_language", "language"),
    )
    colonnes = {cle: form.getlist(champ) for champ, cle in champs}
    lignes = []
    for index, label in enumerate(colonnes["label"]):
        if not (label or "").strip():
            continue
        ligne = {
            cle: (valeurs[index] if index < len(valeurs) else "")
            for cle, valeurs in colonnes.items()
        }
        ligne["n_locked"] = verrous.get(ligne["lot_key"], 0)
        lignes.append(ligne)

    return _render(
        request,
        "collection/modifier.html",
        {
            "commande": {
                "id": order_id,
                "placed_on": form.get("placed_on") or "",
                "shop_label": form.get("shop_label") or "",
                "site": form.get("site") or "",
                "external_ref": form.get("external_ref") or "",
                "currency": form.get("currency") or "EUR",
                "status": form.get("status") or "reçu",
                "shipping": form.get("shipping") or "",
                "fees": form.get("fees") or "",
                "discount": form.get("discount") or "",
                "total": form.get("total") or "",
                "note": form.get("note") or "",
            },
            "lignes": lignes,
            "statuts": store.ORDER_STATUSES,
            "avertir_realise": any(ligne["n_sold"] for ligne in stockees),
            "erreur": message,
        },
        status=400,
    )


@router.get("/commandes/{order_id}/modifier")
def modification(request: Request, order_id: int):
    """The order form, prefilled from the order and its units.

    Reachable from the ``modifier`` link on every row of ``/commandes``, and the
    answer to a typo in a postage or a total: delete-and-re-enter is refused the
    moment a unit has been sold, opened or valued, so an order acted on could
    otherwise never be corrected at all.
    """
    conn = _open(request)
    try:
        commande = store.order(conn, order_id)
        lignes = store.order_lines(conn, order_id) if commande else []
    finally:
        conn.close()
    if commande is None:
        return _introuvable(request, f"commande introuvable : {order_id}")
    return _render(
        request,
        "collection/modifier.html",
        {
            "commande": {
                "id": order_id,
                "placed_on": commande["placed_on"],
                "shop_label": commande["shop_label"],
                "site": commande["site"],
                "external_ref": commande["external_ref"],
                "currency": commande["currency"],
                "status": commande["status"],
                "shipping": _montant(commande["shipping"] or 0),
                "fees": _montant(commande["fees"] or 0),
                "discount": _montant(commande["discount"] or 0),
                "total": _total_saisi(commande),
                "note": commande["note"],
            },
            "lignes": _lignes_formulaire(lignes),
            "statuts": store.ORDER_STATUSES,
            # A re-cost moves the cost basis of anything already sold out of the
            # order, so the realised gain shifts — say so before it does. Keyed
            # on the sold count and not on ``n_locked``: that one is the union
            # with opened and hand-valued units, and warning about money that
            # came in, on an order where none did, is a claim the page cannot
            # support. ``n_locked`` stays the per-line minimum-quantity note.
            "avertir_realise": any(ligne["n_sold"] for ligne in lignes),
            "erreur": "",
        },
    )


@router.post("/commandes/{order_id}")
async def modifier_commande(request: Request, order_id: int):
    """Save an edited order — header, line prices, and units added or removed.

    Parses the same parallel arrays :func:`creer_commande` does, plus a
    ``lot_key`` per line: a line carrying one resizes that existing lot, a line
    without one is new. The rest is :func:`scraper.collection.update_order`.
    """
    form = await request.form()
    labels = form.getlist("label")
    prices = form.getlist("unit_price")
    quantities = form.getlist("quantity")
    lot_keys = form.getlist("lot_key")
    canonicals = form.getlist("line_canonical_id")
    games = form.getlist("line_game")
    sets = form.getlist("line_set_code")
    types = form.getlist("line_product_type")
    languages = form.getlist("line_language")

    try:
        lines = []
        for index, label in enumerate(labels):
            if not (label or "").strip():
                continue

            def pick(values, default=""):
                return values[index] if index < len(values) else default

            lines.append(
                store.OrderLine(
                    label=label,
                    unit_price=_decimal(pick(prices), field=f"« {label} » : prix"),
                    quantity=int(_decimal(pick(quantities), field="quantité", default=1)),
                    canonical_id=pick(canonicals) or None,
                    game=pick(games) or None,
                    set_code=pick(sets) or None,
                    product_type=pick(types) or None,
                    language=pick(languages) or None,
                    lot_key=pick(lot_keys) or None,
                )
            )
        if not lines:
            raise store.CollectionError("aucune ligne remplie")

        total_raw = (form.get("total") or "").strip()
        conn = _open(request)
        try:
            store.update_order(
                conn,
                order_id,
                placed_on=form.get("placed_on") or "",
                site=form.get("site") or None,
                shop_label=form.get("shop_label") or "",
                external_ref=form.get("external_ref") or None,
                currency=form.get("currency") or "EUR",
                shipping=_decimal(form.get("shipping"), field="port"),
                fees=_decimal(form.get("fees"), field="frais"),
                discount=_decimal(form.get("discount"), field="remise"),
                total=_decimal(total_raw, field="total") if total_raw else None,
                status=form.get("status") or "reçu",
                note=form.get("note") or "",
                lines=lines,
                rates=_rates(request),
            )
        finally:
            conn.close()
    except (store.CollectionError, ValueError) as exc:
        message = (
            str(exc)
            if isinstance(exc, store.CollectionError)
            else f"formulaire illisible : {exc}"
        )
        logger.warning("commande %s refusée à la modification : %s", order_id, message)
        # Back to the form carrying what was typed, not to a bare refusal page.
        # This form arrives prefilled with a whole order, so a reader correcting
        # four fields and tripping one refusal on the fifth would otherwise lose
        # the other three and have to read them off the list again. That is the
        # difference from ``creer_commande``, whose form is empty rows.
        return _reafficher(request, order_id, form, message)

    logger.info("commande %s modifiée", order_id)
    return RedirectResponse("/collection/commandes?message=modifiee", 303)


@router.post("/commandes/{order_id}/supprimer")
def supprimer_commande(request: Request, order_id: int):
    """Delete a mistyped order. Not a cancellation — see the store's own note."""
    conn = _open(request)
    try:
        store.delete_order(conn, order_id)
    except store.CollectionError as exc:
        return _erreur(request, str(exc))
    finally:
        conn.close()
    return RedirectResponse("/collection/commandes?message=supprimee", 303)
