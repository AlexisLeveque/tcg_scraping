"""The review screens: the only part of this site that changes anything.

Three jobs, and they are the three things Phase 3's deliberate timidity leaves
undone. A listing that could not be grouped automatically gets **corrected**
(``/admin/verifier`` → ``POST /admin/produit/{id}``) or **placed by hand**
(``POST /admin/produit/{id}/canonique``); two groups that are really one product
get **merged** (``/admin/fusion``). That is the whole surface.

Four rules shape everything here, and each one is a decision the plan and the
existing code already made — this module only has to not break them.

**No SQL writes live in this file.** Every mutation is a call to a function in
:mod:`scraper.history` — :func:`~scraper.history.set_overrides`,
:func:`~scraper.history.attach_canonical`, :func:`~scraper.history.merge` — which
is what lets ``tests/test_web_admin.py`` test the rules of curation without an
HTTP client, and what stops a second, subtly different notion of "regroup this
row" growing inside a route handler.

**Only the four ``*_override`` columns are writable.** The derived columns are
the classifier's answer and stay that way; the human's answer is stored beside
them. That is the invariant ``--reclassify`` depends on, and the reason the
review screen can show "the machine said ``EV10``, you said ``ME05``" for ever.

**Writes take their own connection.** :func:`web.db.connect` is read-only by
design and stays that way; :func:`web.db.connect_write` is a separate,
short-lived read-write WAL connection, opened at the top of a POST and closed at
the bottom of it. Cron is writing this same file every five minutes, so the one
thing that must never happen is a transaction held open across a template
render.

**The guard is on the router, not on the routes.** :func:`web.auth.admin_guard`
is declared once, in the ``APIRouter`` below, so a route added to this module is
protected because it is *on* this router — there is no per-route decoration to
forget. It is a no-op today (LAN only) and is the single seam Discord OAuth
lands in.

Phase 6 adds a fourth job on the same terms: **editing the set registry**
(``/admin/sets``). Its writes go to a *file* rather than to the database, and
they follow the same rule — no ``json.dump`` in a route handler, everything
through :mod:`web.sets_editor`, which owns the validation, the canonical
serialiser and the atomic replace. It is mounted here, and not on a router of
its own, for exactly the reason the guard is on the router: a second router is a
second place authorisation can be forgotten.
"""

from __future__ import annotations

import logging
import math
import sqlite3

from urllib.parse import quote

from fastapi import APIRouter, Depends, Form, Query, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from scraper import classify, history, products as product_lines

from . import db, discovery, products_editor, queries, sets_editor
from .auth import admin_guard

logger = logging.getLogger(__name__)

#: Everything a curator may put in the language box, in the order they are
#: offered. Taken from :data:`scraper.history.LANGUAGES`, which is also what the
#: write path validates against — a select offering a value the writer would
#: reject is a form that 400s on a click.
LANGUAGES = history.LANGUAGES

#: The router. The guard is part of its construction rather than of the
#: ``include_router`` call, so mounting it *without* authorisation is not
#: something an edit to :mod:`web.app` can do by accident.
router = APIRouter(
    prefix="/admin",
    dependencies=[Depends(admin_guard)],
    default_response_class=HTMLResponse,
)


def _fragment(request: Request) -> bool:
    """True when HTMX asked for a piece of the page rather than the page."""
    return bool(request.headers.get("HX-Request"))


def _templates(request: Request):
    return request.app.state.templates


def _render(request: Request, template: str, context: dict, status: int = 200):
    return _templates(request).TemplateResponse(
        request, template, {"request": request, **context}, status_code=status
    )


def _set_options(request: Request, game: str):
    """``[(code, human name)]`` for one game, from ``data/sets.json``.

    Built once per process and cached on ``app.state``: the registry is loaded
    at startup and never changes under a running app, and the queue renders one
    of these lists per row.

    The human name is fetched through the very same helper the public pages
    print set names with — it is bound to the registry as a template global by
    :func:`web.app.create_app` — so a code cannot read "Nuit noire" on the
    product page and something else in the select that assigns it.
    """
    cached = getattr(request.app.state, "set_options", None)
    if cached is None:
        registry = request.app.state.registry
        name_of = _templates(request).env.globals["set_name"]
        cached = {}
        if registry is not None:
            for entry_game, code in registry.entries:
                cached.setdefault(entry_game, []).append(
                    (code, name_of(entry_game, code))
                )
            for options in cached.values():
                options.sort()
        request.app.state.set_options = cached
    return cached.get(game or "", [])


def _erreur(request: Request, message: str, status: int = 400):
    """Refuse a write, in the shape of whatever asked for it.

    HTMX targets a table row, so it gets a ``<tr>``; a form posted by a browser
    with JavaScript off replaced the whole document, so it gets a page. Same
    message, same status, and in both cases nothing was written — the
    ``history`` functions validate inside their own transaction and roll it
    back before raising.
    """
    template = "admin/_erreur.html" if _fragment(request) else "admin/erreur.html"
    return _render(request, template, {"message": message}, status=status)


def _write(request: Request):
    return db.connect_write(request.app.state.db_path)


def _read(request: Request):
    return db.connect(request.app.state.db_path)


def _queue_filters(request: Request) -> dict:
    """The queue's filter set, whitelisted the same way :mod:`web.app` does it."""
    params = request.query_params
    motif = (params.get("motif") or "").strip().lower()
    return {
        "motif": motif if motif in queries.REVIEW_MOTIFS else "",
        "game": (params.get("game") or "").strip().lower(),
        "site": (params.get("site") or "").strip().lower(),
        "type": (params.get("type") or "").strip().lower(),
        "q": (params.get("q") or "").strip(),
    }


def _queue_querystring(filters, sort, page=None) -> str:
    from urllib.parse import urlencode

    pairs = [(key, value) for key, value in filters.items() if value]
    if sort:
        pairs.append(("tri", sort))
    if page and page > 1:
        pairs.append(("page", page))
    return urlencode(pairs)


def _form_value(value):
    """One field of the correction form → what :func:`set_overrides` expects.

    An empty box means "no override", i.e. hand the field back to the
    classifier, so it maps to ``None`` (clear) rather than to "leave alone".
    The form always posts all four fields, so every save is a complete
    statement of what the human currently believes.
    """
    text = (value or "").strip()
    return text or None


# --- the review queue --------------------------------------------------------


@router.get("")
@router.get("/")
def index():
    """``/admin`` is the queue. 302, because that is where the work is."""
    return RedirectResponse("/admin/verifier", status_code=302)


@router.get("/verifier")
def verifier(request: Request, page: int = Query(1), tri: str = ""):
    """Everything a human still has to rule on, 50 at a time.

    7,752 rows on the live box — two thirds of the catalogue — so this is a
    paginated board like the public ones and not a "few exceptions" screen. The
    ``motif`` chips are the map of that pile: 5,415 listings simply have no set
    code, 1,183 have a type that never auto-groups (``case`` and ``coffret``,
    mostly), 1,052 are only assumed to be French, 102 are lots.

    The ``case`` and ``coffret`` rows deserve their own note, because they are
    not a defect to be corrected: their classification is *right* and they are
    still not comparable SKUs (a carton of ETBs and a carton of blisters are one
    ``case`` type and two products). Nothing a curator types in the three boxes
    will group them — only :func:`scraper.history.attach_canonical`, from the
    "rattacher" screen, can — so they get their own motif, their own chip and
    their own wording rather than being mixed in with the rows that are merely
    missing a code.
    """
    filters = _queue_filters(request)
    sort = tri if tri in queries.REVIEW_SORTS else queries.DEFAULT_REVIEW_SORT
    page = max(1, page)
    fragment = _fragment(request)

    conn = _read(request)
    try:
        rows, total = queries.review_queue(conn, filters, sort, page)
        counts = queries.review_motif_counts(conn, filters)
        # The line select is *inside* the swapped region, so unlike the filter
        # dropdowns it is paid for on a fragment too — one scan for fifty rows.
        lignes = queries.line_keys(conn)
        # Same economy as the public list: the dropdowns live outside the
        # swapped region, so the fragment must not pay for the three
        # SELECT DISTINCT sweeps that fill them.
        options = None if fragment else queries.review_options(conn)
    finally:
        conn.close()

    pages = max(1, math.ceil(total / queries.REVIEW_PER_PAGE))
    context = {
        **_row_context(request, lignes),
        "rows": rows,
        "total": total,
        "page": min(page, pages),
        "pages": pages,
        "filters": filters,
        "counts": counts,
        "options": options,
        "sort": sort,
        "sorts": queries.REVIEW_SORTS,
        "SORT_LABELS": queries.REVIEW_SORT_LABELS,
        "MOTIFS": queries.REVIEW_MOTIFS,
        "qs": lambda p=None: _queue_querystring(filters, sort, p),
        # The motif chips are filters *within* the current view, so each one
        # keeps the shop, game and search the reader already typed. Rebuilt from
        # the same function as the pager's links so the two cannot drift.
        "qs_motif": lambda motif: _queue_querystring(
            {**filters, "motif": motif}, sort
        ),
        "fragment": fragment,
    }
    return _render(
        request, "admin/_file.html" if fragment else "admin/verifier.html", context
    )


@router.post("/produit/{product_id}")
def corriger(
    request: Request,
    product_id: int,
    set_code: str = Form(""),
    type_: str = Form("", alias="type"),
    langue: str = Form(""),
    ligne: str = Form(""),
):
    """Write one listing's overrides, regroup it, and answer with its new state.

    The reply is the edited ``<tr>``, swapped in place — which is how a row
    leaves the queue the moment it stops belonging there. It is deliberately
    *not* an unconditional "done": a correction can be right and insufficient
    (a code supplied on a ``case``, a language fixed on a listing that still has
    no set), and in that case the row comes back still queued, wearing the next
    motif.

    ``ligne`` is the fourth box, and the only one whose usual answer is "yes,
    that one": a line-identified row arrives with the matcher's own key
    pre-selected, and saving it writes that key as an override, which is what
    retires the row. Correcting it, or choosing "aucune ligne", is how a wrong
    attribution is taken back — the one thing that had no expression at all
    before this field existed. Telling a curator "corrected" and quietly leaving the row for
    tomorrow is the one outcome this screen cannot have.
    """
    conn = _write(request)
    try:
        try:
            canonical_id = history.set_overrides(
                conn,
                product_id,
                set_code=_form_value(set_code),
                product_type=_form_value(type_),
                language=_form_value(langue),
                product_key=_form_value(ligne),
                lines=request.app.state.lines,
            )
        except ValueError as exc:
            logger.warning("correction refusée sur %s: %s", product_id, exc)
            return _erreur(request, str(exc))
        row = queries.review_row(conn, product_id)
        lignes = queries.line_keys(conn)
    finally:
        conn.close()
    return _apres_ecriture(request, row, canonical_id, lignes)


@router.get("/produit/{product_id}/rattacher")
def rattacher(request: Request, product_id: int, q: str = "", vides: str = ""):
    """Pick an existing group for a listing the derivation will never place.

    Search-as-you-type over the canonical products, with the counts that say
    which one is the real group. Confirming posts to ``…/canonique``, which
    locks the row — see :func:`scraper.history.attach_canonical`.
    """
    conn = _read(request)
    try:
        row = queries.review_row(conn, product_id)
        if row is None:
            return _render(
                request,
                "introuvable.html",
                {"message": "Annonce introuvable."},
                status=404,
            )
        candidats = queries.search_canonicals(
            conn, q.strip(), include_empty=vides in ("1", "true", "on")
        )
        actuel = (
            queries.canonical_stats(conn, row["canonical_id"])
            if row["canonical_id"] is not None
            else None
        )
    finally:
        conn.close()

    context = {
        "annonce": row,
        "actuel": actuel,
        "candidats": candidats,
        "q": q,
        "vides": vides in ("1", "true", "on"),
        "mode": "rattacher",
        "produit_id": product_id,
        "autre": "",
    }
    return _render(
        request,
        "admin/_candidats.html" if _fragment(request) else "admin/rattacher.html",
        context,
    )


@router.post("/produit/{product_id}/canonique")
def canonique(request: Request, product_id: int, canonical_id: str = Form("")):
    """Attach a listing to a group by hand — or release it back to the derivation.

    An empty ``canonical_id`` is the undo: it clears ``canonical_locked`` and
    re-derives, which is also how a listing that a merge locked is freed.
    """
    target = (canonical_id or "").strip()
    conn = _write(request)
    try:
        try:
            assigned = history.attach_canonical(
                conn,
                product_id,
                int(target) if target else None,
                lines=request.app.state.lines,
            )
        except (ValueError, OverflowError) as exc:
            logger.warning("rattachement refusé sur %s: %s", product_id, exc)
            return _erreur(request, str(exc))
        row = queries.review_row(conn, product_id)
        lignes = queries.line_keys(conn)
    finally:
        conn.close()
    return _apres_ecriture(request, row, assigned, lignes)


def _row_context(request: Request, lignes=None) -> dict:
    """Everything ``admin/_ligne.html`` needs, wherever it is rendered from.

    The queue page and the reply to a write render the *same* row template, so
    they have to hand it the same vocabulary — including
    :func:`scraper.history.effective`, which is how a row shows what a listing
    currently resolves to without a template re-deriving the override ladder by
    hand.

    ``lignes`` is :func:`web.queries.line_keys`' answer, passed in rather than
    fetched here because this function has no connection and the caller always
    does. It is read once per *response* and the lambda below then serves every
    row from it — the alternative, a query behind the lambda, is fifty scans of
    ``products`` to render one page.
    """
    return {
        "now": request.app.state.clock(),
        "effectif": history.effective,
        "types": list(classify.ProductType),
        "langues": LANGUAGES,
        "set_options": lambda game: _set_options(request, game),
        "line_options": lambda game: _line_options(request, lignes, game),
        "MOTIF_LABELS": queries.REVIEW_MOTIF_LABELS,
    }


def _line_options(request: Request, lignes, game):
    """``[(key, human name)]`` for one game's product lines.

    The name comes from the same function that wrote it into ``display_name``
    (:func:`scraper.products.describe`), so a curator picking "Illustration Box
    vol. 7" in the select and a reader seeing that group on ``/p/{id}`` are
    reading one string derived one way. Falls back to the raw key when no
    registry is loaded — ugly and true, exactly as
    :func:`scraper.history.canonical_display_name` does.
    """
    lines = getattr(request.app.state, "lines", None)
    return [
        (key, product_lines.describe(key, lines) or key)
        for key in (lignes or {}).get(game or "", ())
    ]


def _apres_ecriture(request: Request, row, canonical_id, lignes=None):
    """One reply for both write routes: the row's new state, or a redirect.

    HTMX gets a ``<tr>`` to swap over the one that was edited. A browser with
    JavaScript off gets a 303 back to the queue — the write already happened,
    and a POST left in the history is how a refresh repeats it.
    """
    if not _fragment(request):
        return RedirectResponse("/admin/verifier", status_code=303)
    return _render(
        request,
        "admin/_corrige.html",
        {
            **_row_context(request, lignes),
            "row": row,
            "canonical_id": canonical_id,
        },
    )


# --- merging two groups ------------------------------------------------------


@router.get("/fusion/candidats")
def fusion_candidats(
    request: Request, champ: str = "a", q: str = "", autre: str = "", vides: str = ""
):
    """The search-as-you-type list behind one of the merge screen's two boxes."""
    conn = _read(request)
    try:
        candidats = queries.search_canonicals(
            conn, q.strip(), include_empty=vides in ("1", "true", "on")
        )
    finally:
        conn.close()
    return _render(
        request,
        "admin/_candidats.html",
        {
            "candidats": candidats,
            "mode": "a" if champ != "b" else "b",
            "autre": autre,
            "q": q,
            "vides": vides in ("1", "true", "on"),
            "produit_id": None,
        },
    )


@router.get("/fusion")
def fusion(
    request: Request,
    a: str = "",
    b: str = "",
    inverser: str = "",
    fusionne: str = "",
):
    """Choose two groups, look at both, then fold one into the other.

    **The survivor defaults to the side with more observations**, which is the
    plan's rule and the right one: a merge repoints listings but never moves
    observations (they hang off ``(site, site_product_id)``), so the group with
    the longer record is the one whose id is already the answer to more
    questions — more bookmarks, more chart URLs, more of ``/p/{id}``'s history
    behind it. ``?inverser=1`` overrides it, and the confirmation posts the two
    ids explicitly, so what is merged is exactly what was previewed.

    **Empty groups are offered**, badged ``0 annonce``. ``--remap`` never deletes
    a group its members have all left (2 exist on the live box), and folding one
    of those into the real group is the only tidying anyone can do — hiding them
    would leave shells nothing can reach. They can never win the default: zero
    observations loses every comparison.
    """
    conn = _read(request)
    try:
        gauche = _group_or_none(conn, a)
        droite = _group_or_none(conn, b)
        garde = absorbe = None
        if gauche is not None and droite is not None and gauche["id"] != droite["id"]:
            garde, absorbe = gauche, droite
            if garde["n_releves"] < absorbe["n_releves"]:
                garde, absorbe = absorbe, garde
            if inverser in ("1", "true", "on"):
                garde, absorbe = absorbe, garde
            membres_garde = queries.canonical_members(conn, garde["id"])
            membres_absorbe = queries.canonical_members(conn, absorbe["id"])
        else:
            membres_garde = membres_absorbe = []
        fusionnee = _group_or_none(conn, fusionne)
    finally:
        conn.close()

    return _render(
        request,
        "admin/fusion.html",
        {
            "now": request.app.state.clock(),
            "a": gauche,
            "b": droite,
            "a_id": a,
            "b_id": b,
            "garde": garde,
            "absorbe": absorbe,
            "membres_garde": membres_garde,
            "membres_absorbe": membres_absorbe,
            "inverser": inverser in ("1", "true", "on"),
            "fusionnee": fusionnee,
            "meme_groupe": (
                gauche is not None
                and droite is not None
                and gauche["id"] == droite["id"]
            ),
        },
    )


@router.post("/fusion")
def fusionner(request: Request, garde: str = Form(""), absorbe: str = Form("")):
    """Fold one group into the other, then show the result.

    Straight through to :func:`scraper.history.merge`, which does the whole
    thing in one transaction: repoint and **lock** the absorbed listings so
    ``--remap`` cannot undo the decision, and *tombstone* the absorbed group
    rather than delete it, so its id — and every URL anyone saved — still
    resolves. 303 afterwards, so a refresh does not merge twice; there would be
    nothing left to merge, but the second attempt would be an error page over a
    write that already succeeded.
    """
    try:
        keep, drop = int(garde), int(absorbe)
    except (TypeError, ValueError):
        return _erreur(request, "Choisissez deux produits à fusionner.")

    conn = _write(request)
    try:
        try:
            survivant = history.merge(conn, keep, drop)
        except (ValueError, OverflowError) as exc:
            logger.warning("fusion refusée (%s → %s): %s", drop, keep, exc)
            return _erreur(request, str(exc))
    finally:
        conn.close()
    logger.info("fusion: %s absorbé par %s", drop, survivant)
    return RedirectResponse(f"/admin/fusion?fusionne={survivant}", status_code=303)


def _group_or_none(conn, value):
    """A canonical group from a query-string id, tolerating every kind of junk.

    A hand-typed or stale id is a normal event on this screen — the merge one
    was picked for may have been folded away by the previous merge — so it
    renders "pick again", never a 500. Resolved through the tombstone chain for
    the same reason.
    """
    text = str(value or "").strip()
    if not text.lstrip("-").isdigit():
        return None
    number = int(text)
    if not -(2**63) <= number <= 2**63 - 1:
        return None
    head = queries.canonical_head(conn, number)
    if head is None:
        return None
    return queries.canonical_stats(conn, head)


# --- the set registry (Phase 6) ----------------------------------------------
#
# The write side of ``data/sets.json``. Everything that touches the file is in
# :mod:`web.sets_editor`; what is here is the form, the reload, and the button
# that re-derives the catalogue afterwards.

#: The one in-flight reclassification, shared by the whole process. A module
#: global rather than app state because it guards a *machine* resource — one
#: database, one CPU — and two applications in one process would be two of them.
reclassement = sets_editor.Reclassification()


def _registry_path(request: Request):
    """Where ``data/sets.json`` is, or ``None`` when the app was built without it.

    ``create_app`` treats a missing registry as survivable (the pages lose the
    human set name and nothing else), so this screen has to say "not configured"
    rather than 500 — and ``tests/test_web.py`` builds an app with a path that
    does not exist, which is exactly that case.
    """
    return getattr(request.app.state, "sets_path", None)


def _reload_registry(request: Request) -> None:
    """Re-read the registry into the running app, after the file changed.

    Without this the edit is invisible until a restart: ``create_app`` loads the
    registry once, and both the set-name filter and the correction form's
    ``<select>`` read that one object. ``set_options`` is a cache derived from
    it and is dropped with it.
    """
    path = _registry_path(request)
    try:
        request.app.state.registry = classify.load_registry(path)
    except Exception:
        logger.exception("registre des sets illisible après édition: %s", path)
        request.app.state.registry = None
    request.app.state.set_options = None


def _sets_context(request: Request, path, *, message="", erreur="") -> dict:
    payload = sets_editor.load(path)
    entries = sorted(
        payload.get("sets", []),
        key=lambda entry: (str(entry.get("game")), str(entry.get("code"))),
    )
    conn = _read(request)
    try:
        manquants = queries.review_motif_counts(conn, None).get("sans_code", 0)
    finally:
        conn.close()
    return {
        "sets": entries,
        "n_sets": len(entries),
        "chemin": str(path),
        "games": sets_editor.GAMES,
        "langues": sets_editor.LANGUAGES,
        "message": message,
        "erreur": erreur,
        "manquants": manquants,
        "reclassement": reclassement,
    }


@router.get("/sets")
def sets(request: Request, message: str = "", erreur: str = ""):
    """The registry, and the three forms that add to it.

    Read straight off the file rather than out of ``app.state.registry``: the
    compiled index drops everything an editor needs to show — the aliases it
    could not use, the year, the names it refused — and a screen that renders the
    *index* would quietly hide the entries that are not working.
    """
    path = _registry_path(request)
    if path is None:
        return _erreur(request, "Aucun registre d'extensions configuré.", status=404)
    try:
        context = _sets_context(request, path, message=message, erreur=erreur)
    except (OSError, ValueError) as exc:
        # A registry that is absent or unparseable is "there is nothing here to
        # edit", not "the server broke": 404, naming the path, so a mistyped
        # ``SETS_REGISTRY_PATH`` is diagnosable from the page itself.
        logger.warning("registre illisible: %s", exc)
        return _erreur(request, f"Registre indisponible : {exc}", status=404)
    return _render(request, "admin/sets.html", context)


@router.post("/sets")
def enregistrer_set(
    request: Request,
    action: str = Form(""),
    game: str = Form(""),
    code: str = Form(""),
    year: str = Form(""),
    name: str = Form(""),
    language: str = Form("fr"),
    alias: str = Form(""),
    aliases: str = Form(""),
):
    """Apply one edit, then reload the registry into the running app.

    303 afterwards rather than a rendered page: this is a plain form post (no
    HTMX), and a POST left in the history is how a refresh adds the same alias
    twice — which the validator would then refuse, showing an error over a write
    that had actually succeeded.
    """
    path = _registry_path(request)
    if path is None:
        return _erreur(request, "Aucun registre d'extensions configuré.", status=404)
    fields = {
        "set": {"game": game, "code": code, "year": year, "name": name,
                "language": language, "aliases": aliases},
        "code": {"game": game, "code": code, "alias": alias},
        "nom": {"game": game, "code": code, "language": language, "name": name},
    }.get(action)
    if fields is None:
        return _erreur(request, f"Action inconnue : {action!r}")
    try:
        entry = sets_editor.apply(path, action, fields)
    except sets_editor.RegistryError as exc:
        # Back to the form with the sentence, not an error page: a refused edit
        # is the normal outcome of typing a code, and the next thing the curator
        # does is type a better one. 303 for the same reason the success path
        # takes one — a POST left in the history repeats on refresh.
        logger.warning("édition du registre refusée (%s): %s", action, exc)
        return RedirectResponse(
            f"/admin/sets?erreur={quote(str(exc))}", status_code=303
        )
    except OSError as exc:
        logger.exception("écriture du registre impossible")
        return _erreur(request, f"Écriture impossible : {exc}", status=500)

    _reload_registry(request)
    note = (
        f"{entry['code']} enregistré. Le fichier {path} est modifié : "
        "pensez à le committer. Les annonces déjà en base ne bougeront qu'après "
        "un reclassement."
    )
    return RedirectResponse(f"/admin/sets?message={quote(note)}", status_code=303)


@router.post("/sets/reclassifier")
def reclassifier(request: Request):
    """Re-derive every listing's classification, in the background.

    **Not in the request.** It is 1.7 s on the live catalogue and grows with it,
    and the reader would be staring at a blank tab for all of it. The job runs on
    its own thread with its own read-write connection and reports back on this
    page; a second click while one is in flight is refused rather than queued,
    because the job is idempotent and a queue of them has nothing to do.

    **Not a long transaction either.** ``history.reclassify`` and
    ``history.remap`` commit in batches of 500, each its own short
    ``BEGIN IMMEDIATE``, so a scrape landing in the middle of it waits
    milliseconds for one batch — never for the job.
    """
    path = _registry_path(request)
    if path is None:
        return _erreur(request, "Aucun registre d'extensions configuré.", status=404)
    db_path = request.app.state.db_path
    started = reclassement.start(
        lambda: db.connect_write(db_path), path,
        getattr(request.app.state, "products_path", None),
    )
    note = (
        "Reclassement lancé — cette page se rafraîchit pour en donner le résultat."
        if started
        else "Un reclassement est déjà en cours."
    )
    return RedirectResponse(f"/admin/sets?message={quote(note)}", status_code=303)


# --- discovering the lines the registry is still missing -----------------------


def _products_path(request: Request):
    """Where ``data/products.json`` is, or ``None`` when it was not configured.

    Same contract as :func:`_registry_path`: ``create_app`` survives without it
    (only the *write* path loses the ability to name a new group), so this
    screen says "not configured" rather than 500.
    """
    return getattr(request.app.state, "products_path", None)


def _reload_lines(request: Request) -> None:
    """Re-read ``data/products.json`` into the running app after an edit.

    The counterpart of :func:`_reload_registry`, and needed for the same reason
    one level down: ``app.state.lines`` is what names a canonical group at the
    moment a curator's correction mints it, and a group's ``display_name`` is
    written once and never rewritten. An edit invisible until the next restart
    would brand every group created in between with its raw key.
    """
    path = _products_path(request)
    try:
        request.app.state.lines = product_lines.load_registry(path) if path else None
    except Exception:
        logger.exception("registre des lignes illisible après édition: %s", path)
        request.app.state.lines = None


@router.get("/lignes")
def lignes(request: Request, page: int = Query(1), jeu: str = "",
           message: str = "", erreur: str = ""):
    """Wording that recurs across shops and that no registry explains.

    The board that answers "which line should I add next?" — see
    :mod:`web.discovery` for how a candidate is arrived at and why each listing
    votes exactly once. Computed per request (~150 ms over the live catalogue)
    and materialising nothing, for :mod:`web.insights`' reason: a rollup is a
    second copy of these rules that goes stale the next time anyone edits either
    registry, and *this* board's whole job is to be a live reading of the gap.
    """
    page = max(1, page)
    conn = _read(request)
    try:
        try:
            dismissed = history.dismissed_lines(conn)
        except sqlite3.OperationalError:
            # Schema v5 has not been applied yet. This connection is read-only
            # by design and cannot run the migration ladder, and every earlier
            # migration only added *columns* — so this is the first one whose
            # absence could take a page out entirely. "Nothing has been
            # dismissed" is true of a database that has never been able to
            # record a dismissal, and it beats a 503 on the whole feature until
            # the next scrape happens to migrate the file.
            logger.warning("dismissed_lines absente: base pas encore en v5")
            dismissed = []
        found = discovery.candidates(
            conn, dismissed=dismissed, game=jeu,
            known=getattr(request.app.state, "lines", None),
        )
        # Filtered by the same game as the candidates: this is the denominator
        # of "N candidates covering M of these listings", and a whole-catalogue
        # count under a filtered numerator is simply a wrong sentence.
        n_ungrouped = discovery.population_size(conn, jeu)
    finally:
        conn.close()

    pages = max(1, math.ceil(len(found) / discovery.PER_PAGE))
    page = min(page, pages)
    start = (page - 1) * discovery.PER_PAGE
    shown = found[start:start + discovery.PER_PAGE]

    return _render(request, "admin/lignes.html", {
        "candidats": shown,
        "total": len(found),
        "couvert": sum(c.n_listings for c in found),
        "restant": n_ungrouped,
        "page": page,
        "pages": pages,
        "jeu": jeu,
        "games": products_editor.GAMES,
        "message": message,
        "erreur": erreur,
        "min_shops": discovery.MIN_SHOPS,
        "suggest_id": products_editor.suggest_id,
        "configure": _products_path(request) is not None,
    })


@router.get("/lignes/ignorees")
def lignes_ignorees(request: Request):
    """What has been ruled out, and the way back.

    Every refusal on this board is a judgement made from three example titles,
    so none of them is allowed to be final — the same reason
    :func:`scraper.history.merge` tombstones instead of deleting.
    """
    conn = _read(request)
    try:
        rows = history.dismissed_lines(conn)
    finally:
        conn.close()
    return _render(request, "admin/lignes_ignorees.html", {
        # The token is built here rather than in the template: it is the same
        # handle the board posts, and a second place that knows how to join its
        # two halves is a second place that can get the separator wrong.
        "ignorees": [
            (game, alias, discovery.make_token(game, alias))
            for game, alias in rows
        ],
    })


@router.get("/lignes/{token}/annonces")
def lignes_annonces(request: Request, token: str):
    """Every listing behind one candidate — the "is this really one product?" view.

    The board shows three examples, which is enough to recognise a product and
    not enough to rule on one. Nothing here links to a group, because a candidate
    *is not* one yet: these are the listings that would be attributed if the line
    were seeded.
    """
    try:
        game, alias = discovery.parse_token(token)
    except ValueError as exc:
        return _erreur(request, str(exc), status=404)
    conn = _read(request)
    try:
        # Same population the board was rendered from — a detail view computed
        # over a different one answers about a different candidate.
        candidate = discovery.find(
            conn, game, alias,
            known=getattr(request.app.state, "lines", None),
        )
    finally:
        conn.close()
    if candidate is None:
        return _render(
            request, "introuvable.html",
            {"message": "Ce candidat n'existe plus : les annonces ont bougé."},
            status=404,
        )
    return _render(request, "admin/candidat.html", {
        "candidat": candidate,
        "suggest_id": products_editor.suggest_id,
        "configure": _products_path(request) is not None,
    })


def _carte(request: Request, token: str, *, erreur: str = "", message: str = "",
           parti: bool = False):
    """One candidate card's new state, swapped over the card that was acted on.

    The board is a long scrolling list a curator works down, and every action on
    it was a 303 back to ``/admin/lignes`` — which recomputes 442 candidates and
    returns the reader to the top of the page, having lost the one they were
    looking at. So the two forms on a card post with HTMX and swap the card,
    exactly as :file:`admin/_ligne.html` has always done for a queue row.

    ``parti`` is the card leaving: seeded or dismissed, either way it is no
    longer a question. On the refusal path the card comes **back**, form and all,
    because the next thing a curator does with a rejected id is type a better
    one — and a swap that replaced the form with a sentence would make them
    reload the page to get it again, which is the very thing this avoids.
    """
    candidate = None
    if not parti:
        try:
            game, alias = discovery.parse_token(token)
        except ValueError:
            game = alias = ""
        if game:
            conn = _read(request)
            try:
                # ``examples=3`` to match the board, not ``find``'s default of
                # 200 — that one is for the "toutes les annonces" page, and the
                # card renders its examples unsliced, so a curator who typed a
                # duplicate id got the card back carrying a 200-item list where
                # it had shown three. ``known`` for the same reason the board
                # passes it: the two must be looking at one population.
                candidate = discovery.find(
                    conn, game, alias, examples=3,
                    known=getattr(request.app.state, "lines", None),
                )
            finally:
                conn.close()
    return _render(request, "admin/_candidat_traite.html", {
        "c": candidate,
        "token": token,
        "handle": discovery.make_handle(token),
        "erreur_carte": erreur,
        "message": message,
        "min_shops": discovery.MIN_SHOPS,
        "suggest_id": products_editor.suggest_id,
        "configure": _products_path(request) is not None,
    })


@router.post("/lignes/ignorer")
def ignorer_ligne(request: Request, token: str = Form("")):
    """Rule a candidate out, for good.

    Seeding a candidate takes it off the board on its own — its listings stop
    being ungrouped — but refusing one has no other expression, so without this
    an accessory brand heads the board for ever and the board stops being worth
    opening. Reversible: see ``/admin/lignes/ignorees``.
    """
    try:
        game, alias = discovery.parse_token(token)
    except ValueError as exc:
        # Not ``_erreur`` on the HTMX path: that renders a ``<tr>`` for the
        # review queue's table with a 4xx, and htmx does not swap a non-2xx
        # response at all — so a failed action showed the curator nothing
        # whatsoever, which is worse than the error page it replaced.
        if _fragment(request):
            return _carte(request, token, erreur=str(exc))
        return _erreur(request, str(exc))
    conn = _write(request)
    try:
        history.dismiss_line(conn, game, alias, request.app.state.clock())
    finally:
        conn.close()
    note = f"« {alias} » ignoré."
    if _fragment(request):
        return _carte(request, token, message=note, parti=True)
    return RedirectResponse(
        f"/admin/lignes?message={quote(note)}", status_code=303
    )


@router.post("/lignes/restaurer")
def restaurer_ligne(request: Request, token: str = Form("")):
    """Put a dismissed candidate back on the board."""
    try:
        game, alias = discovery.parse_token(token)
    except ValueError as exc:
        return _erreur(request, str(exc))
    conn = _write(request)
    try:
        history.restore_line(conn, game, alias)
    finally:
        conn.close()
    return RedirectResponse("/admin/lignes/ignorees", status_code=303)


@router.post("/lignes/creer")
def creer_ligne(
    request: Request,
    game: str = Form(""),
    line_id: str = Form(""),
    display_name: str = Form(""),
    alias: str = Form(""),
    aliases: str = Form(""),
    ordinal: str = Form("none"),
    bare_ordinal: str = Form(""),
    codes: str = Form(""),
    confirme_code: str = Form(""),
    token: str = Form(""),
):
    """Seed one product line into ``data/products.json``.

    The write is :mod:`web.products_editor`'s, so the validation is the matcher's
    own and the file is proved loadable before it replaces one that works.

    **The re-derivation is launched from here**, and that is not a convenience.
    It used to say the line would reach the catalogue "on the next scrape, the
    registry being re-read every run", which is false: the registry is indeed
    re-read, but :func:`scraper.history.record_run` only re-classifies a row
    whose *title* changed or whose ``classifier_version`` is stale, and adding a
    line to ``data/products.json`` does neither. So nothing ever picked the new
    line up, and a curator who seeded ten of them without knowing to visit
    ``/admin/sets`` afterwards had ten registry entries, no grouped listing, and
    a board still offering the same ten candidates back.
    """
    path = _products_path(request)
    if path is None:
        note = "Aucun registre de lignes configuré."
        if _fragment(request):
            return _carte(request, token, erreur=note)
        return _erreur(request, note, status=404)
    # The set-code warning on the card is a *banner*, and a banner is something
    # a curator working through a list skims past. The alias that carries a code
    # is the one that must not be seeded casually — it would create a line whose
    # key competes with the set route for the same listings — so the refusal is
    # here, on the write, where skimming cannot get past it.
    if discovery.looks_like_set_code(alias) and confirme_code not in ("1", "true", "on"):
        note = (
            f"« {alias} » contient ce qui ressemble à un code d'extension. "
            "Cette ligne relève probablement du registre des extensions "
            "(/admin/sets). Cochez la confirmation si vous voulez malgré tout "
            "la créer ici."
        )
        logger.warning("création de ligne refusée (code d'extension): %s", alias)
        if _fragment(request):
            return _carte(request, token, erreur=note)
        return RedirectResponse(
            f"/admin/lignes?erreur={quote(note)}", status_code=303
        )
    try:
        entry = products_editor.apply(path, "ligne", {
            "game": game,
            "line_id": line_id,
            "display_name": display_name,
            "alias": alias,
            "aliases": aliases,
            "ordinal": ordinal,
            "bare_ordinal": bare_ordinal in ("1", "true", "on"),
            "codes": codes,
        })
    except products_editor.RegistryError as exc:
        # Back to the board with the sentence, not an error page: a refused edit
        # is the normal outcome of typing an id, and the next thing the curator
        # does is type a better one.
        logger.warning("création de ligne refusée: %s", exc)
        if _fragment(request):
            return _carte(request, token, erreur=str(exc))
        return RedirectResponse(
            f"/admin/lignes?erreur={quote(str(exc))}", status_code=303
        )
    except OSError as exc:
        logger.exception("écriture du registre des lignes impossible")
        note = f"Écriture impossible : {exc}"
        # See ignorer_ligne: a non-2xx is not swapped, so this is the one branch
        # where a curator must be *told* something and would have seen nothing.
        if _fragment(request):
            return _carte(request, token, erreur=note)
        return _erreur(request, note, status=500)

    _reload_lines(request)
    # **Re-derive, here, without being asked.** Nothing else will: `record_run`
    # only re-classifies a row whose title moved or whose `classifier_version`
    # is stale, and seeding a line does neither — so a curator who added ten
    # lines and never visited /admin/sets to press "Reclassifier maintenant"
    # got ten registry entries and not one grouped listing, while this page
    # kept offering the same candidates back. `rerun_if_busy` because the
    # in-flight run may have loaded the registry before this line was in it.
    registry_path = _registry_path(request)
    relance = registry_path is not None
    if relance:
        # Started, or coalesced onto the run already going — either way the
        # re-derivation will see this line, which is what the message claims.
        reclassement.start(
            lambda: db.connect_write(request.app.state.db_path),
            registry_path, path, rerun_if_busy=True,
        )
    note = (
        f"{entry['id']} enregistré. Le fichier {path} est modifié : pensez à le "
        "committer. "
        + ("Reclassement des annonces lancé." if relance
           else "Les annonces déjà en base ne bougeront qu'après un reclassement.")
    )
    if _fragment(request):
        return _carte(request, token, message=note, parti=True)
    return RedirectResponse(f"/admin/lignes?message={quote(note)}", status_code=303)
