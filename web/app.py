"""The FastAPI application: four public pages, one JSON endpoint, and the admin router.

``create_app(config)`` takes the configuration as an **argument** rather than
importing ``config`` at module scope. That is the same rule
:mod:`scraper.classify` and :mod:`scraper.deals` follow, and it is what lets
``tests/test_web.py`` point a whole application at a three-row ``tmp_path``
database with a ``SimpleNamespace`` — no network, no secrets, no live state
directory. It is also the seam a host whose database is not under
``STATE_DIR`` needs, where the path comes from an environment variable instead.

Everything defined *here* is still a read. The writes arrived in Phase 5 and
live in :mod:`web.admin`, mounted below — a router with its own read-write
connection (:func:`web.db.connect_write`) and its own authorisation dependency
(:func:`web.auth.admin_guard`, a no-op while the app is LAN/VPN-only). The
split is deliberate: the pages a phone loads cannot write to the database
cron is using, whatever a later edit to a template helper does.

The **clock is injected** for the same reason the configuration is
(``create_app(config, clock=...)``): "is this listing stale?" is a comparison
against *now*, and a page that reads the wall clock while its test fixture is
dated to a fixed day is a test that goes red on its own once enough real time
passes. One clock per request, read once and threaded into the templates.
"""

from __future__ import annotations

import functools
import html
import logging
import math
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from scraper import (
    classify,
    collection as collection_store,
    fx,
    history,
    products as product_lines,
)

from . import (
    API_PREFIX as _API_PREFIX,
    admin,
    auth,
    collection,
    db,
    images,
    insights,
    queries,
    watch as watch_commands,
)

logger = logging.getLogger(__name__)

PACKAGE_DIR = Path(__file__).parent

#: A listing the fleet has not actually been served in this long is flagged.
#: 48 hours and not 6: the fleet runs every 5 minutes, but a site under a
#: cadence band (``philibert`` is weekday-daytime only) legitimately goes
#: quiet all weekend, and badging that as stale would cry wolf every Saturday.
#:
#: **The same constant the shop scorecard compares over**
#: (:data:`web.insights.COMPARABLE_WINDOW`), not a second 48 that happens to
#: match: a listing badged "périmée" here is exactly one whose price no longer
#: scores its shop on ``/boutiques``. Two numbers would let a shop be ranked on
#: a price this page is already warning the reader not to trust.
STALE_AFTER = insights.COMPARABLE_WINDOW

GAME_LABELS = {"pokemon": "Pokémon", "one_piece": "One Piece", "other": "Autre"}

TYPE_LABELS = {
    "upc": "UPC",
    "case": "carton",
    "etb": "coffret dresseur d'élite",
    "display": "display",
    "half_display": "demi-display",
    "booster_box": "boîte de boosters",
    "duopack": "duopack",
    "tripack": "tripack",
    "booster_bundle": "bundle",
    "poster_collection": "coffret poster",
    "pokebox": "pokébox",
    "premium_collection": "collection premium",
    "pin_collection": "coffret pin's",
    "illustration_collection": "collection illustration",
    "ex_box": "coffret ex",
    "coffret": "coffret",
    "tin": "tin",
    "blister": "blister",
    "deck": "deck",
    "booster": "booster",
    "single": "carte à l'unité",
    "accessory": "accessoire",
    "merch": "produit dérivé",
    "other": "autre",
}

LANGUAGE_LABELS = {
    "fr": "français", "en": "anglais", "jp": "japonais",
    "kr": "coréen", "cn": "chinois",
}

#: SQLite stores integers on 64 bits, FastAPI's ``int`` converter is
#: arbitrary-precision, and binding a wider value raises ``OverflowError``
#: rather than simply matching nothing. Ids outside the range are not "not
#: found by accident" — they cannot name a row at all.
SQLITE_INT_MAX = 2**63 - 1
SQLITE_INT_MIN = -(2**63)

#: Re-exported, not redefined: :data:`web.API_PREFIX` is the one definition, so
#: that the gate's 401 in :mod:`web.auth` and the error handlers here cannot
#: disagree about what an API request is. Everything in this module goes on
#: reading it by this name.
API_PREFIX = _API_PREFIX

#: Filters that mean something on one board and nothing on the other. The two
#: vocabularies are disjoint by construction — ``coffret``/``single``/
#: ``accessory``/``other`` are the very types that keep a listing *out* of
#: ``canonical_products`` (see :data:`scraper.history._UNGROUPABLE_TYPES`) — so
#: carrying them across the toggle would land the reader on an empty board.
#: ``game``, ``site``, ``dispo``, the price band and the search text are asked
#: of both populations in the same words, so they travel.
BOARD_SPECIFIC_FILTERS = ("set", "type", "langue")


def _wants_json(request: Request) -> bool:
    """True for the machine endpoints, which must answer JSON even when wrong."""
    return request.url.path.startswith(API_PREFIX)


def _is_storable_id(value) -> bool:
    """True when ``value`` can be bound to a SQLite INTEGER column at all."""
    return SQLITE_INT_MIN <= value <= SQLITE_INT_MAX


# --- formatting helpers (also the Jinja filters) -----------------------------


def format_eur(value) -> str:
    """``52.9`` → ``"52,90 €"``. French decimal comma, narrow no-break space."""
    if value is None:
        return "—"
    return f"{value:,.2f}".replace(",", " ").replace(".", ",") + " €"


def format_price(row) -> str:
    """The price of one observation, original currency first.

    ``price_eur`` is what everything is *ranked* on, but the number a shop asks
    you for is ``price_amount price_currency``, so that is what leads. A
    non-EUR price gets the conversion appended ("49.90 CHF ≈ 52,90 €") — the
    approximation sign is honest, the rate is the ECB reference rate of the day
    the observation was recorded, not today's.

    A row with an unparseable price still has its ``price_raw``, and showing
    that beats showing "—": the shop did display *something*.
    """
    amount = _get(row, "prix")
    currency = (_get(row, "devise") or "").upper()
    eur = _get(row, "prix_eur")
    if amount is None:
        return _get(row, "price_raw") or "—"
    if currency in ("EUR", ""):
        return format_eur(amount)
    base = f"{amount:,.2f}".replace(",", " ") + f" {currency}"
    if eur is None:
        return base
    return f"{base} ≈ {format_eur(eur)}"


def _get(row, key, default=None):
    try:
        value = row[key]
    except (IndexError, KeyError, TypeError):
        return default
    return default if value is None else value


def parse_dt(value):
    """Parse one of our ISO-8601 timestamps, tolerating anything else.

    Every timestamp the recorder writes is aware UTC, but the backfill read
    naive local ``last_run`` values out of the state files, and a page must not
    500 because one row from 2026-07 is shaped differently.
    """
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def format_date(value) -> str:
    parsed = parse_dt(value)
    return parsed.strftime("%d/%m/%Y %H:%M") if parsed else "—"


def format_day(value) -> str:
    parsed = parse_dt(value)
    return parsed.strftime("%d/%m/%Y") if parsed else "—"


def is_stale(value, now) -> bool:
    """True when the fleet has not been served this listing in 48h.

    Keyed on ``last_seen_at`` and never on ``observed_at``: observations are
    change-points, so a price that has not moved in a week is a *stable* price,
    not a missing one. Conflating the two would badge the whole catalogue.

    ``now`` is **required**, including from the templates, which is the whole
    point: with a default it silently falls back to the wall clock, and then a
    fixture stamped "today" starts growing a "périmée" badge two days after the
    test was written. A missing argument is a ``TypeError`` at render time
    instead — loud, and caught by the first test that renders the page.
    """
    parsed = parse_dt(value)
    if parsed is None:
        return False
    return now - parsed > STALE_AFTER


def availability_label(value) -> str:
    return queries.AVAILABILITY_LABELS.get(value or "", "inconnu")


def game_label(value) -> str:
    return GAME_LABELS.get(value or "", value or "—")


def type_label(value) -> str:
    return TYPE_LABELS.get(value or "", value or "—")


def language_label(value) -> str:
    return LANGUAGE_LABELS.get(value or "", (value or "—").upper())


def product_label(row) -> str:
    """A canonical group's name, in French.

    ``canonical_products.display_name`` is built by
    :func:`scraper.history.canonical_display_name` out of the identity key, so
    it reads "Pokémon ME05 booster_box [FR]" — the enum slug, not a word anyone
    says. It is the right thing to *store* (stable, derived from the key alone,
    and what Phase 5's merge screen will match on), so it is left alone and
    translated here instead.

    The search box still matches ``display_name``: a search is a search for a
    set code far more often than for the French word for a type, and one of the
    two has to be the indexed text.

    A **line-identified** group is the exception, and is returned as stored.
    Those rows have no set and no type to translate — the identity is the
    product registry's own words ("Illustration Box vol. 7"), already written
    into ``display_name`` by
    :func:`scraper.history.canonical_display_name`. Running them through the set
    format would print "One Piece  — [EN]" with two empty cells where the name
    should be.
    """
    if _get(row, "product_key"):
        return _get(row, "display_name") or (
            f"{game_label(_get(row, 'game'))} {_get(row, 'product_key')} "
            f"[{(_get(row, 'language') or '').upper()}]"
        )
    return (
        f"{game_label(_get(row, 'game'))} {_get(row, 'set_code') or ''} "
        f"{type_label(_get(row, 'product_type'))} "
        f"[{(_get(row, 'language') or '').upper()}]"
    )


# --- request parsing ---------------------------------------------------------


def _float_or_none(value):
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", "."))
    except ValueError:
        return None


def _slug(value) -> str:
    """A stored slug as the database holds it: trimmed, lower-case."""
    return (value or "").strip().lower()


def _read_filters(request: Request) -> dict:
    """Pull the filter set out of the query string, dropping empties.

    Everything is validated against a whitelist or coerced to a float; nothing
    from here is ever interpolated into SQL (see :mod:`web.queries`).
    """
    params = request.query_params
    dispo = params.get("dispo") or ""
    # Every one of these is compared against a stored enum-ish slug, all of them
    # lower-case except the set code, which is stored upper-case. Normalising
    # only ``set`` meant ``?type=DISPLAY`` matched nothing while ``?set=me05``
    # worked — a difference no one typing a URL by hand can be expected to know.
    return {
        "game": _slug(params.get("game")),
        "set": (params.get("set") or "").strip().upper(),
        "type": _slug(params.get("type")),
        "langue": _slug(params.get("langue")),
        "site": _slug(params.get("site")),
        "dispo": dispo if dispo in queries.DISPO_FILTERS else "",
        "q": (params.get("q") or "").strip(),
        "prix_min": _float_or_none(params.get("prix_min")),
        "prix_max": _float_or_none(params.get("prix_max")),
    }


def _querystring(filters, sort, *, non_classes, page=None) -> str:
    """Rebuild the query string, so pager links keep the current view."""
    from urllib.parse import urlencode

    pairs = [(k, v) for k, v in filters.items() if v not in (None, "")]
    if sort:
        pairs.append(("tri", sort))
    if non_classes:
        pairs.append(("non_classes", "1"))
    if page and page > 1:
        pairs.append(("page", page))
    return urlencode(pairs)


#: The board filters that have no control on the page any more (2026-11-26:
#: the board is read to find one product). Still honoured from the URL, so a
#: bookmark keeps working — and therefore shown as a removable chip while set,
#: or the board would be narrowed by something the reader cannot see.
URL_ONLY_FILTERS = ("type", "site", "dispo")


def _hidden_filter_chips(filters, sort, *, non_classes: bool) -> list[dict]:
    """One chip per URL-only filter that is set: its label, and the URL without it.

    The URL is the no-JavaScript way out; with JavaScript the chip removes its
    own hidden field and resubmits the form, so filters changed since the page
    loaded are kept.
    """
    def label(key, value):
        if key == "type":
            return f"Type : {type_label(value)}"
        if key == "site":
            return f"Boutique : {value}"
        return "Dispo : " + (
            "achetable" if value == "disponible" else availability_label(value)
        )

    chips = []
    for key in URL_ONLY_FILTERS:
        if filters.get(key):
            without = {**filters, key: ""}
            query = _querystring(without, sort, non_classes=non_classes)
            chips.append({
                "cle": key,
                "valeur": filters[key],
                "libelle": label(key, filters[key]),
                "lien": f"/?{query}" if query else "/",
            })
    return chips


def _board_toggle_url(filters, *, non_classes: bool) -> str:
    """The link to the other board, carrying the filters that mean the same there.

    Reuses :func:`_querystring` rather than growing a second builder — the two
    would drift, and the pager's links and this one describe the same view.
    """
    kept = {
        key: value
        for key, value in filters.items()
        if key not in BOARD_SPECIFIC_FILTERS
    }
    query = _querystring(kept, "", non_classes=non_classes)
    return f"/?{query}" if query else "/"


# --- the app -----------------------------------------------------------------


@functools.lru_cache(maxsize=None)
def _asset_versions(directory: Path) -> dict[str, str]:
    """A short content hash per file in ``web/static``, for cache-busting URLs.

    Cached per process: the files cannot change without the restart every merge
    triggers, and the test suite builds an app per fixture."""
    import hashlib

    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()[:10]
        for path in directory.iterdir()
        if path.is_file()
    }


def _static_url(versions: dict[str, str], name: str) -> str:
    """``/static/<name>?v=<hash>``, or the bare URL for a file not hashed."""
    version = versions.get(name)
    return f"/static/{name}?v={version}" if version else f"/static/{name}"


def create_app(config, *, clock=None) -> FastAPI:
    """Build the application against ``config``.

    ``config`` needs exactly two attributes, both optional-ish:
    ``HISTORY_DB_PATH`` (or a ``STATE_DIR`` to derive it from, which is how the
    real ``config.py`` is shaped — the filename is a constant in
    :mod:`scraper.history`, never a second setting) and ``SETS_REGISTRY_PATH``
    for the human set names.

    ``clock`` returns the aware UTC "now" every staleness comparison is made
    against. It exists so a test can date its fixture to a fixed day and get the
    same page forever.
    """
    database = _database_path(config)
    registry = _load_registry(config)
    clock = clock or (lambda: datetime.now(timezone.utc))

    app = FastAPI(title="Prix TCG", docs_url=None, redoc_url=None)
    app.state.db_path = database
    app.state.registry = registry
    # The *path*, beside the compiled index. Phase 6's registry editor writes
    # this file and then rebuilds ``app.state.registry`` from it, so the path has
    # to survive the load — and it is kept even when the load failed, which is
    # the case the editor most needs to be reachable in.
    app.state.sets_path = getattr(config, "SETS_REGISTRY_PATH", None)
    # The product-line registry, path only: nothing on the read side needs its
    # compiled index (a line group carries its own name), but the background
    # reclassification does — running it without one would blank every
    # ``product_key`` and un-group the line products in place.
    app.state.products_path = getattr(config, "PRODUCTS_REGISTRY_PATH", None)
    # …and the compiled index beside it, for the *write* path. A curator's
    # correction can mint a canonical row, and the display name it is created
    # with is written once and never rewritten — so an admin write that goes in
    # without this registry brands a group with its raw key for ever, and
    # ``search_canonicals`` then cannot find it by the name a human would type.
    app.state.lines = _load_lines(config)
    # Filled lazily by ``admin._set_options`` and dropped whenever the registry
    # is reloaded; declared here so both sides agree it exists.
    app.state.set_options = None
    # The admin router reads the clock off ``app.state`` rather than closing over
    # it, because it is a module-level router and not a closure — same instant,
    # same injection, one place it comes from.
    app.state.clock = clock

    # The collection database (``docs/collection-plan.md``), and it is
    # deliberately *derived from* the price database rather than configured
    # beside it: the collection reads prices across a read-only ATTACH of
    # ``history.db``, so the two files have to be the pair that belong together.
    # Pointing the site at a copy of the history while the collection kept the
    # live one is a way to value a portfolio against prices nothing else on the
    # page came from.
    app.state.collection_db_path = _collection_path(config)
    # What a hand-entered CHF or USD figure is converted with. The collection's
    # POST handlers read this cache and **never** the network — see
    # :func:`web.collection._rates`. Beside the databases for the same reason
    # they are beside each other: it is the file the fleet already refreshes
    # before every run, so on the box it is never more than five minutes old.
    app.state.fx_cache_path = fx.cache_path(database.parent)
    app.state.fx_ttl_hours = getattr(config, "FX_TTL_HOURS", 12)
    app.state.fx_fallback_rates = getattr(config, "FX_FALLBACK_RATES", None)

    app.mount(
        "/static", StaticFiles(directory=PACKAGE_DIR / "static"), name="static"
    )
    # Every page names its assets as ``/static/<file>?v=<content hash>``. A
    # phone kept serving its cached style.css after the 2026-11-26 redesign
    # merged — new templates, old stylesheet, so the cards rendered as a bulleted
    # list — because a bare URL lets the browser reuse a copy heuristically. The
    # hash changes exactly when the file does, and the service restarts on every
    # merge (``prix-tcg-reload.path``), so hashing once at startup is enough.
    asset_versions = _asset_versions(PACKAGE_DIR / "static")
    templates = Jinja2Templates(directory=str(PACKAGE_DIR / "templates"))
    templates.env.filters.update(
        eur=format_eur,
        prix=format_price,
        date=format_date,
        jour=format_day,
        dispo=availability_label,
        jeu=game_label,
        typ=type_label,
        langue=language_label,
        # The ``src`` a product photo is asked for under: identity for most
        # hosts, a width for the CDNs that resize. See :mod:`web.images` for
        # why nothing is cached and why only Shopify is rewritten.
        vignette=images.thumbnail,
    )
    templates.env.globals.update(
        # Called as ``is_stale(row.last_seen_at, now)`` — ``now`` comes from the
        # request context, never from the clock, so one page renders against one
        # instant and a test can choose which.
        is_stale=is_stale,
        # ``app.state.registry`` and not the local ``registry``: the sets editor
        # (``/admin/sets``) rebuilds it in place after a write, and a lambda that
        # closed over the load-time object would go on printing the set names the
        # app started with until someone restarted the process.
        set_name=lambda game, code, langue="fr": _set_name(
            app.state.registry, game, code, langue
        ),
        nom_produit=product_label,
        # The width ``/p/{id}``'s single photo is asked for; the boards use the
        # macro's default. A global rather than a number in the template so the
        # two sizes live beside each other in :mod:`web.images`.
        HERO_WIDTH=images.HERO_WIDTH,
        CARD_WIDTH=images.CARD_WIDTH,
        # ``static("style.css")`` → ``/static/style.css?v=<hash>``; see
        # :func:`_asset_versions`.
        static=lambda name: _static_url(asset_versions, name),
        DISPO_LABELS=queries.AVAILABILITY_LABELS,
        # Who is reading, for the header's "connecté en tant que". A function of
        # the request rather than a value baked into the context: every template
        # here is rendered with ``request`` in scope, and threading a user
        # through forty context dicts is forty places to forget it.
        utilisateur=auth.current_user,
    )
    app.state.templates = templates

    # Phase 5's review screens. They are the only routes here that write, and
    # they carry their own authorisation: :data:`web.admin.router` is built with
    # ``dependencies=[Depends(admin_guard)]``, so mounting it cannot
    # accidentally mount it unguarded. Everything above stays read-only.
    # Not mounted at all when the deployment says so, rather than mounted and
    # refusing: on a host whose database is a *copy* of the box's, a correction
    # written here is destroyed by the next refresh, and `state/history.db`
    # holds the only copy of the human curation. A 404 is also the honest
    # answer — on such a host the screens do not exist. No deployment sets this
    # today; the fly.io mirror was the one that did and it was retired on
    # 2026-09-01. It stays because the failure it prevents is silent data loss,
    # and because it is what keeps /admin's 403 and 404 saying two different
    # things (see web/auth.py).
    admin_enabled = bool(getattr(config, "WEB_ADMIN_ENABLED", True))
    app.state.admin_enabled = admin_enabled
    # A function of the request, like ``utilisateur`` above and for the same
    # reason: whether the screens exist is a property of the deployment, but
    # whether *this* reader may use them is a property of the reader
    # (``WEB_ADMIN_DISCORD_IDS`` — see :mod:`web.auth`). A template asking
    # ``admin_actif(request)`` gets both, so a member who may read but not write
    # is not offered three links that answer 403.
    templates.env.globals["admin_actif"] = (
        lambda request: admin_enabled and auth.can_write(request)
    )
    if admin_enabled:
        app.include_router(admin.router)
        # The collection screens (plan §6). Same gate as the review screens and
        # the same guard, for a sharper reason: these hold a record of
        # purchases, and a host reading a *copy* of the database has no business
        # rendering one — nor could it usefully write to one, since the next
        # refresh would destroy the write.
        app.include_router(collection.router)

    # The /watch slash commands (``docs/watch.md``). Mounted only with a
    # ``DISCORD_APP_PUBLIC_KEY``; its path is in ``auth.OPEN_PATHS`` because
    # Discord's servers carry no session, and the Ed25519 signature over every
    # body is what authenticates it instead. It writes ``state/watch.db`` only,
    # never the price database.
    watch_ctx = watch_commands.from_config(config)
    app.state.watch = watch_ctx
    if watch_ctx is not None:
        app.include_router(watch_commands.build_router(watch_ctx))
        if getattr(config, "WATCH_WARM_CACHE", True):
            # ~1.6 s to load and index the catalogue: paid at startup, not by
            # the first member's keystroke against Discord's 3 s deadline.
            threading.Thread(
                target=watch_ctx.market.get, daemon=True, name="watch-warm"
            ).start()

    # The door, and it is the last thing installed on purpose: the gate is a
    # middleware, so it wraps *everything* mounted above it — the read-only
    # pages, ``/api``, ``/static`` and ``/admin`` alike. Unconfigured it does
    # nothing at all and the site stays the LAN-only site it was; with
    # ``WEB_REQUIRE_AUTH`` set it refuses to start rather than serve open.
    # See :mod:`web.auth`.
    auth.install(app, auth.from_config(config))

    @app.exception_handler(RequestValidationError)
    async def _bad_request(request: Request, exc: RequestValidationError):
        """A malformed path or query renders the site's own page, not raw JSON.

        ``/produit/abc`` and ``?page=zzz`` are the same kind of mistake as an id
        that does not exist, and this is an HTML site read on a phone: FastAPI's
        default 422 body is a JSON dump of the validation error, which is neither
        French nor navigable. 404, because from the reader's side there is
        nothing at that address.

        **Except under** :data:`API_PREFIX`, where the reader is a program.
        ``/api/p/0/historique.json`` already answers ``{"erreur":
        "introuvable"}``; ``/api/p/abc/historique.json`` is the same mistake and
        was answering ``text/html``, so whether ``.json()`` parsed depended on
        which kind of wrong the id was.
        """
        logger.debug("requête invalide: %s", exc)
        if _wants_json(request):
            return JSONResponse({"erreur": "introuvable"}, status_code=404)
        return _not_found(request, app, "Adresse ou paramètre invalide.")

    @app.exception_handler(HTTPException)
    async def _refus(request: Request, exc: HTTPException):
        """A refusal renders the site's own page, not FastAPI's JSON body.

        Same reasoning as :func:`_bad_request` one handler up: this is an HTML
        site read on a phone, and ``{"detail": "…"}`` is neither French nor
        navigable. The reader who sees it is not a hypothetical — it is a guild
        member who bookmarked ``/admin/verifier``, or one whose id has since
        left ``WEB_ADMIN_DISCORD_IDS``.

        Only 401 and 403 are re-rendered, and every other status keeps the exact
        body FastAPI would have sent: this handler exists to translate a
        *refusal* for a human, not to become a second, quieter place where the
        app decides what an error looks like. Under :data:`API_PREFIX` the JSON
        stands whatever the status — the reader there is a program, and the
        content type must not depend on which kind of wrong the request was.

        Registered for :class:`fastapi.HTTPException` specifically, not
        Starlette's: an unmatched path raises the Starlette one, which keeps
        going to FastAPI's own handler and stays a plain 404.
        """
        if exc.status_code in (401, 403) and not _wants_json(request):
            return app.state.templates.TemplateResponse(
                request,
                "interdit.html",
                {"request": request, "message": str(exc.detail)},
                status_code=exc.status_code,
            )
        return JSONResponse(
            {"detail": exc.detail},
            status_code=exc.status_code,
            headers=getattr(exc, "headers", None),
        )

    @app.exception_handler(db.DatabaseUnavailable)
    async def _db_missing(request: Request, exc: db.DatabaseUnavailable):
        logger.error("history database unavailable: %s", exc)
        return _unavailable(request, str(exc))

    @app.exception_handler(sqlite3.Error)
    async def _db_broke_mid_query(request: Request, exc: sqlite3.Error):
        """The other half of "every way it can fail is a 503".

        :func:`web.db.connect` guards the *open*, first statement included, and
        that covers a missing file, a file that is not a database, and a state
        directory the wal-index cannot be written to. It cannot cover a
        ``sqlite3.Error`` raised later, by a query inside a route: corruption
        living in a page deeper than ``sqlite_schema`` (the header and the
        schema read fine, the table scan does not), or a ``SQLITE_BUSY`` that
        outlives :data:`web.db.BUSY_TIMEOUT_MS` while a checkpoint holds the
        file. Both used to escape to Starlette as a bare 500 with a traceback.

        Registered app-wide rather than wrapped around every route body: a route
        added later inherits it, whereas a per-route ``try`` is one more thing
        to remember. Nothing here retries — the reader's refresh is the retry,
        and a database this app cannot read is not a thing it can fix.
        """
        logger.error("history database failed mid-query: %s", exc, exc_info=True)
        return _unavailable(request, f"base de données illisible : {exc}")

    def _open():
        return db.connect(app.state.db_path)

    @app.get(auth.HEALTH_PATH)
    def sante():
        """Liveness — the process answers. Not readiness: it says nothing about
        the database, on purpose.

        Registered here rather than in :mod:`web.auth` even though the gate is
        what makes it reachable without a session: a platform's health check
        must not exist only when authentication happens to be configured, or
        deploying with the gate off is a deploy whose health check 404s.
        """
        return JSONResponse({"statut": "ok"})

    @app.get("/", response_class=HTMLResponse)
    def produits(
        request: Request,
        page: int = Query(1),
        tri: str = "",
        non_classes: str = "",
    ):
        """The list. Groups by default; the raw singletons behind a toggle."""
        filters = _read_filters(request)
        show_singletons = non_classes in ("1", "true", "on")
        # HTMX asks for the table alone. Decided once, up front, because it
        # governs more than which template renders: the dropdowns are part of
        # the page around the table and the fragment throws them away.
        fragment = bool(request.headers.get("HX-Request"))
        # Clamped here *and* in the query, from the same arithmetic: a page
        # number past the end must show the last page's rows, not an empty table
        # under a header claiming 754 products. ``page=0`` and ``page=-1`` are
        # the same question asked from the other side.
        page = max(1, page)
        conn = _open()
        try:
            if show_singletons:
                sort = tri if tri in queries.LISTING_SORTS else queries.DEFAULT_LISTING_SORT
                rows, total = queries.list_singletons(conn, filters, sort, page)
                rows = [_decorate_listing(row) for row in rows]
                # A singleton *is* its own listing, so its photo is on the row
                # the query already returned (``p.image_url``); nothing to look
                # up, and the template reads it directly.
                vignettes = {}
            else:
                sort = (
                    tri if tri in queries.CANONICAL_SORTS
                    else queries.DEFAULT_CANONICAL_SORT
                )
                rows, total = queries.list_canonicals(conn, filters, sort, page)
                # One photograph per group, for the rows on *this* page and
                # never on the board query itself — see
                # :func:`web.queries.group_thumbnails` for why it is asked
                # separately, and why it ignores the filters above.
                vignettes = queries.group_thumbnails(conn, [r["id"] for r in rows])
            # Only the full page has a form to fill. ``filter_options`` runs
            # five ``SELECT DISTINCT`` sweeps — 28.7 ms of a 63 ms request on
            # the live database — and ``_liste.html`` never reads the result,
            # so the fragment paid for it and dropped it. The search box fires
            # on ``keyup changed delay:400ms``, which means once per pause in
            # typing.
            options = None if fragment else queries.filter_options(
                conn, singletons=show_singletons
            )
        finally:
            conn.close()

        pages = max(1, math.ceil(total / queries.PER_PAGE))
        context = {
            "request": request,
            "now": clock(),
            "rows": rows,
            "total": total,
            "page": min(page, pages),
            "pages": pages,
            "filters": filters,
            "options": options,
            "sort": sort,
            "non_classes": show_singletons,
            "vignettes": vignettes,
            "sorts": (
                queries.LISTING_SORTS if show_singletons else queries.CANONICAL_SORTS
            ),
            # "Prix mini actuel" is the cheapest orderable shop of a *group*; on
            # the singleton board the column is one listing's own price, so the
            # label is the board's, not the app's.
            "SORT_LABELS": (
                queries.LISTING_SORT_LABELS if show_singletons
                else queries.CANONICAL_SORT_LABELS
            ),
            "qs": lambda p=None: _querystring(
                filters, sort, non_classes=show_singletons, page=p
            ),
            # The other board, still answering the question the reader asked.
            # A bare ``href="/"`` threw the filters away, so "produits non
            # classés" from ``?site=ultrajeux&dispo=disponible&q=nuit`` landed
            # on all 7,747 ungrouped rows. Only the board-specific keys are
            # dropped (:data:`BOARD_SPECIFIC_FILTERS`), and the sort with them:
            # ``plus_bas`` does not exist on the singleton board and ``prix``
            # means a different column there.
            "lien_bascule": _board_toggle_url(filters, non_classes=not show_singletons),
            "filtres_masques": _hidden_filter_chips(
                filters, sort, non_classes=show_singletons
            ),
            "fragment": fragment,
        }
        # A normal navigation (or a bookmark, or a browser with JS off) gets the
        # whole page from the same handler and the same context, so the two can
        # never disagree.
        template = "_liste.html" if fragment else "produits.html"
        return app.state.templates.TemplateResponse(request, template, context)

    @app.get("/boutiques", response_class=HTMLResponse)
    def boutiques(request: Request, tri: str = ""):
        """Which shops are cheap — over the products that can be compared at all.

        The whole page is three SQL aggregates (:func:`web.insights.scorecard`)
        and no materialised table: the scan is ~60 ms on the live database, and
        a nightly rollup would be a second copy of the comparability rules that
        goes stale the moment someone merges two groups on ``/admin/fusion``.

        The sort is applied to the **ranked** shops only. Shops below
        :data:`web.insights.MIN_SAMPLE` comparable products are rendered under
        them, alphabetically, and never enter the ordering — a shop that is the
        cheapest on the one product it can be compared on is not the cheapest
        shop in France, and sorting the two populations together is the single
        way this page could lie without any of its numbers being wrong.
        """
        sort = tri if tri in insights.SCORECARD_SORTS else insights.DEFAULT_SCORECARD_SORT
        now = clock()
        conn = _open()
        try:
            card = insights.scorecard(conn, now=now, sort=sort)
        finally:
            conn.close()

        return app.state.templates.TemplateResponse(
            request,
            "boutiques.html",
            {
                "request": request,
                "now": now,
                "carte": card,
                "sort": sort,
                "sorts": insights.SCORECARD_SORTS,
                "SORT_LABELS": insights.SCORECARD_SORT_LABELS,
                "GAMES": insights.GAMES,
            },
        )

    @app.get("/p/{canonical_id}", response_class=HTMLResponse)
    def produit(request: Request, canonical_id: int):
        """One canonical product: who sells it, for how much, and how that moved."""
        if not _is_storable_id(canonical_id):
            return _not_found(request, app, "Produit introuvable.")
        conn = _open()
        try:
            head = queries.canonical_head(conn, canonical_id)
            if head is None:
                return _not_found(request, app, "Produit introuvable.")
            if head != canonical_id:
                # A merged-away id resolves to its keeper and we *redirect*
                # rather than render, so the URL in the address bar is the one
                # that will still be right tomorrow. 302, not 301: a merge is
                # reversible by design (clear merged_into and the locks), and a
                # browser that cached a 301 forever would outlive the undo.
                return RedirectResponse(f"/p/{head}", status_code=302)
            group = queries.canonical(conn, head)
            members = queries.canonical_members(conn, head)
            lowest = queries.canonical_lowest_ever(conn, head)
            # Each shop's own record low. The group-wide figure above answers
            # "has anyone ever sold this cheaper"; this answers the question a
            # reader acts on — "has *this* shop?" — and the two disagree for
            # every shop but one.
            lows = queries.canonical_lowest_by_site(conn, head)
        finally:
            conn.close()

        # The group's photograph, off the members already loaded — no query of
        # its own. Deliberately *not* the first row of that table: it is sorted
        # cheapest-first, so the picture would change every time a shop
        # undercut another. :func:`web.images.pick` is the stable rule the
        # board uses, applied to the same membership.
        photo = images.pick(members)

        now = clock()
        return app.state.templates.TemplateResponse(
            request,
            "produit.html",
            {
                "request": request,
                "now": now,
                "produit": group,
                "membres": members,
                "photo": photo,
                "plus_bas": lowest,
                "n_sites": len({row["site"] for row in members}),
                "n_perimes": sum(
                    1 for row in members if is_stale(row["last_seen_at"], now)
                ),
                "bas_par_site": lows,
                # Read off the member rows already fetched rather than from a
                # fourth query, and per *shop* like ``lows`` is, so the two
                # columns of that table are about the same thing.
                "actuel_par_site": insights.current_by_site(members),
                # ``app.state.registry`` for the same reason the ``set_name``
                # template global reads it: the sets editor rebuilds it in place,
                # and a name added a second ago must be on this page now.
                "set_nom": _set_name(
                    app.state.registry, group["game"], group["set_code"],
                    group["language"],
                ),
            },
        )

    @app.get("/api/p/{canonical_id}/historique.json")
    def historique(canonical_id: int):
        """The chart payload: one step-line series per listing.

        A step line, not a smooth one, because the underlying rows are
        **change-points**: the price was 209,90 € from the moment it was
        recorded until the moment the next row says otherwise. Joining two
        change-points with a slope draws a price drift that never happened.

        Each series ends with a synthetic point at the listing's
        ``last_seen_at``, carrying the last known price — that is what extends
        the step to "still true when we last looked". It is deliberately not
        wall-clock ``now``: a listing that vanished from its shop three days ago
        should stop three days ago, not be drawn as if it were still on sale.
        """
        if not _is_storable_id(canonical_id):
            return JSONResponse({"erreur": "introuvable"}, status_code=404)
        conn = _open()
        try:
            head = queries.canonical_head(conn, canonical_id)
            if head is None:
                return JSONResponse({"erreur": "introuvable"}, status_code=404)
            group = queries.canonical(conn, head)
            rows = queries.canonical_history(conn, head)
        finally:
            conn.close()

        series: dict[int, dict] = {}
        for row in rows:
            entry = series.setdefault(
                row["product_id"],
                {
                    "produit_id": row["product_id"],
                    "site": row["site"],
                    "derniere_vue": row["last_seen_at"],
                    "points": [],
                },
            )
            entry["points"].append(
                {
                    "x": row["observed_at"],
                    "y": round(row["prix_eur"], 2),
                    "devise": row["devise"],
                    "montant": row["prix"],
                    "dispo": row["availability"],
                }
            )
        for entry in series.values():
            last = entry["points"][-1]
            seen = parse_dt(entry["derniere_vue"])
            observed = parse_dt(last["x"])
            if seen and observed and seen > observed:
                entry["points"].append({**last, "x": entry["derniere_vue"], "actuel": True})

        return JSONResponse(
            {
                "id": head,
                "nom": group["display_name"] if group else "",
                "devise": "EUR",
                "series": sorted(series.values(), key=lambda e: e["site"]),
                # The one line the per-shop lines do not contain: the cheapest
                # *orderable* price anyone was asking, replayed over the same
                # change-points. ``null`` where no member was buyable, so the
                # sparkline breaks instead of drawing a price across the hole.
                "minimum": insights.cross_site_minimum(rows),
            }
        )

    @app.get("/produit/{product_id}", response_class=HTMLResponse)
    def annonce(request: Request, product_id: int):
        """One raw listing — the page that has no prerequisites.

        Reachable for every row in ``products``, grouped or not, classified or
        not. That is the point: two thirds of the catalogue is ungrouped today,
        and a site where those rows have no URL is a site that hides most of
        what the fleet knows.
        """
        if not _is_storable_id(product_id):
            return _not_found(request, app, "Annonce introuvable.")
        conn = _open()
        try:
            row = queries.listing(conn, product_id)
            if row is None:
                return _not_found(request, app, "Annonce introuvable.")
            observations = queries.listing_history(conn, product_id)
            head = queries.canonical_head(conn, row["canonical_id"])
        finally:
            conn.close()

        return app.state.templates.TemplateResponse(
            request,
            "annonce.html",
            {
                "request": request,
                "now": clock(),
                "annonce": _decorate_listing(row),
                "observations": list(reversed(observations)),
                "canonical_id": head,
            },
        )

    return app


def _unavailable(request: Request, message: str):
    """The 503 page — or its JSON equivalent under :data:`API_PREFIX`.

    One body for both ways the database can be unreadable (it would not open,
    or a query on it blew up mid-request), so a reader cannot tell the two
    apart and does not need to.
    """
    if _wants_json(request):
        return JSONResponse(
            {"erreur": "base de données indisponible", "detail": message},
            status_code=503,
        )
    return HTMLResponse(
        "<h1>Base de données indisponible</h1>"
        f"<p>{html.escape(message)}</p>"
        "<p>Le site est en lecture seule&nbsp;: il ne peut pas la créer.</p>",
        status_code=503,
    )


def _not_found(request: Request, app, message: str) -> HTMLResponse:
    return app.state.templates.TemplateResponse(
        request, "introuvable.html", {"request": request, "message": message},
        status_code=404,
    )


def _decorate_listing(row) -> dict:
    """A ``products`` row plus its resolved classification, as a dict.

    Resolution goes through :func:`scraper.history.effective` — the one place
    overrides are applied and the "French unless the title says otherwise"
    default lives. Reading ``products.set_code`` and showing it as the truth
    would display the classifier's guess over a human's correction, which is the
    exact failure Phase 5 exists to prevent.
    """
    data = dict(row)
    resolved = history.effective(row)
    data["set_code_eff"] = resolved.set_code
    data["type_eff"] = resolved.product_type
    data["langue_eff"] = resolved.language
    data["langue_confiance"] = resolved.language_confidence
    return data


def _database_path(config) -> Path:
    """Where the history database is, following the project's own convention.

    ``config.py`` deliberately does not hold a ``HISTORY_DB_PATH``: the filename
    is a constant in :mod:`scraper.history` and the path is derived from
    ``STATE_DIR`` at call time, so a test that redirects ``STATE_DIR`` moves the
    database with it. An explicit ``HISTORY_DB_PATH`` is still honoured — that
    is what a host serving a copy of the database from somewhere else sets.
    """
    explicit = getattr(config, "HISTORY_DB_PATH", None)
    if explicit:
        return Path(explicit)
    state_dir = getattr(config, "STATE_DIR", None)
    if state_dir:
        return history.db_path(state_dir)
    raise RuntimeError("config needs HISTORY_DB_PATH or STATE_DIR")


def _collection_path(config) -> Path:
    """Where ``state/collection.db`` lives for this deployment.

    ``COLLECTION_DB_PATH`` overrides, the way ``HISTORY_DB_PATH`` does for the
    price database; unset — which is every deployment today — it sits beside the
    history database it reads prices out of. Derived rather than defaulted from
    ``STATE_DIR`` so that a host pointed at a database somewhere else keeps the
    two together: they are joined in one SQL statement, and a pair drawn from
    two different directories is a portfolio valued against prices nothing else
    on the site came from.
    """
    configured = getattr(config, "COLLECTION_DB_PATH", None)
    if configured:
        return Path(configured)
    return _database_path(config).parent / collection_store.DB_FILENAME


def _load_registry(config):
    """The set registry, for human set names. Absent is fine, not fatal.

    A missing or broken ``data/sets.json`` costs the site the pretty name next
    to "ME05" and nothing else — the codes, the prices and the grouping are all
    in the database already. Refusing to start over it would be a worse trade.
    """
    path = getattr(config, "SETS_REGISTRY_PATH", None)
    if not path or not Path(path).exists():
        return None
    try:
        return classify.load_registry(path)
    except Exception:
        logger.exception("registre des sets illisible: %s", path)
        return None


def _load_lines(config):
    """The product-line registry, compiled. Absent is fine, not fatal.

    Same trade as :func:`_load_registry`, but for a different consumer: nothing
    on the read side needs it (a line group's name is already written into
    ``display_name``), and the one thing that does is the admin write path,
    which passes it to :func:`scraper.history.map_canonical` so that a group
    minted by a curator's correction is named "Illustration Box vol. 7" rather
    than "OP-ILLUSTRATION-BOX#07". Without it the write still succeeds and the
    grouping is still right — only the label is ugly — so a broken file must not
    stop the site from starting.
    """
    path = getattr(config, "PRODUCTS_REGISTRY_PATH", None)
    if not path or not Path(path).exists():
        return None
    try:
        return product_lines.load_registry(path)
    except Exception:
        logger.exception("registre des lignes de produits illisible: %s", path)
        return None


def _set_name(registry, game, set_code, language="fr") -> str | None:
    """The human name of a set ("ME05" → "Nuit noire"), if the registry knows it.

    Read out of ``SetIndex.entries`` — the half of the index built for exactly
    this and never consulted by the matcher. The names there are stored
    **pre-normalised** (lowercased, accents stripped) because that is the form
    :func:`scraper.classify.extract_set` matches against, so what comes back is
    "l'heure de la bataille decisive" and not "L'Heure de la Bataille Décisive".
    Capitalised here rather than fixed in the registry: adding a second,
    display-only copy of every name is Phase 6's registry-editor problem, and a
    de-accented subtitle beside a correct code costs nothing today.
    """
    if registry is None or not set_code:
        return None
    entry = registry.entries.get((str(game or ""), str(set_code)))
    if not entry:
        return None
    names = entry.get("names") or {}
    for key in (language, "fr", "en"):
        found = names.get(key)
        if found:
            return found[0][:1].upper() + found[0][1:]
    return None
