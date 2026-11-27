"""Who may see this site at all, and who may change something.

Until now the answer was "whoever can reach the port": the app was served on the
box, on the LAN, and the only seam was :func:`admin_guard` on the admin router —
a no-op that existed so that the day this went public, "add Discord OAuth" was a
change to this file and to nothing else. This is that day, and this is that
change: the routes, the templates and the queries are untouched.

**The gate is a Discord guild membership check.** The audience for this site is
the people already in the owner's Discord server, so there is no user table, no
password and no invite list to keep in step with anything — Discord already
holds that list, and it is the list that is actually maintained. A caller
completes an OAuth2 code flow with the ``identify guilds`` scopes; if
:data:`GUILD_ID` is not among the guilds Discord says they are in, they are
refused. Nothing about them is stored in a database: the session cookie carries
their id and their handle, signed, and the only other trace is the
``connexion de <handle> (<id>)`` line each sign-in writes to the service's
journal (see :mod:`web.__main__`), which is how sign-ins are counted.

**It gates everything, and it fails closed.** :func:`install` registers one HTTP
middleware that refuses every request without a session except the three
:data:`OPEN_PATHS` (the login page, the OAuth callback, the logout) and the
health check. That is deliberately the *opposite* shape from the middleware this
module's first version argued against: a middleware that *adds* protection by
matching ``/admin`` silently stops matching when a route moves, whereas one that
*removes* protection for an explicitly-named handful of paths cannot be
forgotten by a new route — a route added tomorrow is protected because it is not
in that set. ``/static`` is in neither list and so is gated too: the login page
carries its own styling for exactly that reason.

**Reading and writing are two different questions.** Guild membership answers
the first: everyone in the owner's server may read the price history, which is
what the server is for. It stopped being an answer to the second the day the
review screens went public — those rewrite the curation that
``state/history.db`` holds the only copy of, and soon a record of what was
bought and for how much. So writing takes a second rung,
``WEB_ADMIN_DISCORD_IDS``: an allowlist of Discord ids checked in
:func:`admin_guard`, empty by default so the LAN arrangement is untouched, and
*required* on a public deployment that mounts the screens — see :func:`install`.
It is keyed on the id and never on the handle, because a handle is whatever its
owner last chose and an allowlist a rename can join is not one.

**Unconfigured means open, and there is a switch that refuses to allow it.**
With no client id / secret / guild id, :func:`install` registers nothing at all
and the app behaves exactly as it did on the LAN — which is what keeps
``python -m web`` usable on the box and what keeps every existing test honest
about what it is testing. That default is safe on a LAN and catastrophic on a
public host, so a deployment sets ``WEB_REQUIRE_AUTH=1`` and then a missing
credential, session key or base URL is a refusal to start
(:class:`AuthMisconfigured`) rather than a site anyone can read — or one whose
cookie quietly goes out without ``Secure``. The box's ``.env`` sets both;
see ``docs/web.md``.

**Membership is re-checked by expiry, not by polling.** A session is good for
:data:`DEFAULT_SESSION_HOURS` and then the caller goes through Discord again, so
someone removed from the server loses access within that window. Re-asking
Discord on every request would put a third-party API in the path of every page
load, which is a worse failure mode than a bounded staleness on a hobby site.
"""

from __future__ import annotations

import logging
import secrets
import time
from dataclasses import dataclass
from typing import NamedTuple
from urllib.parse import urlencode, urlparse

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.middleware.sessions import SessionMiddleware

from . import API_PREFIX

logger = logging.getLogger(__name__)

#: Discord's REST base. Pinned to a version: an unversioned URL is a promise
#: someone else gets to break.
API_BASE = "https://discord.com/api/v10"
AUTHORIZE_URL = "https://discord.com/oauth2/authorize"

#: ``identify`` for the handle shown in the header, ``guilds`` for the check
#: itself. Nothing wider: this app never reads a message, and an OAuth consent
#: screen that asks for more than it needs is a reason not to click it.
SCOPES = "identify guilds"

LOGIN_PATH = "/connexion"
CALLBACK_PATH = "/connexion/discord"
LOGOUT_PATH = "/deconnexion"
#: Answered without a session on purpose: a platform health check has no cookie
#: jar, and a check that authenticates is a check that reports the auth
#: provider's outage as this app being down.
HEALTH_PATH = "/sante"

#: Discord's slash-command webhook (:mod:`web.watch`). Called by Discord's
#: servers, which have no session; it is authenticated instead by an Ed25519
#: signature over every body, checked before anything is read. Unconfigured
#: (no ``DISCORD_APP_PUBLIC_KEY``) no route exists and it answers 404.
DISCORD_INTERACTIONS_PATH = "/discord/interactions"

#: The only paths reachable without a session. Everything else — including
#: ``/static`` — is gated. Keep this set tiny; it is the whole attack surface.
OPEN_PATHS = frozenset(
    {LOGIN_PATH, CALLBACK_PATH, LOGOUT_PATH, HEALTH_PATH, DISCORD_INTERACTIONS_PATH}
)

SESSION_KEY = "utilisateur"
STATE_KEY = "oauth_state"
NEXT_KEY = "oauth_suivant"

#: A week. Long enough that the site is not a login screen with a site attached,
#: short enough that a departure from the server takes effect on its own.
DEFAULT_SESSION_HOURS = 168

#: The owner's Discord server. Overridable per deployment, but it has a real
#: default because there is exactly one right answer for this box, and a typo in
#: an env var should not silently open the door to another server's members.
GUILD_ID = "423632582572376064"


class Admin(NamedTuple):
    """The caller, as far as the admin screens are concerned.

    ``source`` says how they were let in: ``"discord"`` once the gate is on,
    ``"lan"`` for the unconfigured LAN-only arrangement this started as. The
    shape has not changed since the seam was a no-op, which is what made this
    file the only one to touch.
    """

    name: str
    source: str


#: The identity every caller gets while the gate is unconfigured. A constant
#: rather than a fresh instance per request: it carries no request state, and
#: one shared value makes it obvious in a log or a template that nobody has
#: actually been identified.
LOCAL = Admin(name="local", source="lan")


class AuthMisconfigured(RuntimeError):
    """``WEB_REQUIRE_AUTH`` is on and something needed is missing.

    Raised from :func:`install`, i.e. from ``create_app``, so the process
    refuses to start rather than serving an open site that was meant to be
    closed. Half-configured is the dangerous state, and this is the only place
    that can see it.
    """


class Viewer(NamedTuple):
    """A signed-in Discord account, as stored in the session cookie."""

    id: str
    handle: str

    @property
    def label(self) -> str:
        return self.handle or self.id


@dataclass(frozen=True)
class Settings:
    """Everything the gate needs, read once at startup.

    Built by :func:`from_config` from the ``WEB_*`` settings in ``config.py``,
    which is where the env vars are read — nothing here calls ``os.getenv``, so
    a test constructs this directly and the application is configured the same
    way everything else in this project is.
    """

    client_id: str | None = None
    client_secret: str | None = None
    guild_id: str = GUILD_ID
    session_secret: str | None = None
    base_url: str | None = None
    session_max_age: int = DEFAULT_SESSION_HOURS * 3600
    required: bool = False
    #: Discord ids allowed to *write*. Empty means "every member of the guild",
    #: which is the arrangement this started as; :func:`install` refuses to
    #: start a public deployment that leaves it empty with the screens mounted.
    admin_ids: frozenset[str] = frozenset()

    @property
    def enabled(self) -> bool:
        """True when there is enough here to actually ask Discord anything."""
        return bool(self.client_id and self.client_secret and self.guild_id)


def _parse_ids(value) -> frozenset[str]:
    """Normalise the allowlist, from ``config`` or straight from a test.

    Accepts the comma-separated string an env var actually is as well as the
    tuple ``config.py`` turns it into: the two differ only in where the split
    happened, and a string handed straight to ``frozenset`` is split *per
    character* — ``frozenset("42")`` is ``{"4", "2"}``, an allowlist that admits
    users 4 and 2 and refuses user 42. Silent both ways, which is the only kind
    of bug an allowlist must not have.
    """
    if isinstance(value, str):
        value = value.split(",")
    return frozenset(
        stripped for item in (value or ()) if (stripped := str(item).strip())
    )


def from_config(config) -> Settings:
    """Read the gate's settings off a config module (or a test's namespace)."""
    hours = getattr(config, "WEB_SESSION_MAX_AGE_HOURS", DEFAULT_SESSION_HOURS)
    return Settings(
        client_id=getattr(config, "WEB_DISCORD_CLIENT_ID", None),
        client_secret=getattr(config, "WEB_DISCORD_CLIENT_SECRET", None),
        guild_id=getattr(config, "WEB_DISCORD_GUILD_ID", None) or GUILD_ID,
        session_secret=getattr(config, "WEB_SESSION_SECRET", None),
        base_url=getattr(config, "WEB_BASE_URL", None),
        session_max_age=int(hours) * 3600,
        required=bool(getattr(config, "WEB_REQUIRE_AUTH", False)),
        admin_ids=_parse_ids(getattr(config, "WEB_ADMIN_DISCORD_IDS", ())),
    )


# --- talking to Discord ------------------------------------------------------


class DiscordOAuth:
    """The three calls the flow makes, and nothing else.

    A class rather than three functions so a test can replace the lot at
    ``app.state.oauth`` — the tests for this module never touch the network, and
    the alternative (patching ``httpx``) tests the mock library instead of the
    flow.
    """

    def __init__(self, settings: Settings, timeout: float = 10.0):
        self.settings = settings
        self.timeout = timeout

    def _post(self, path: str, data: dict) -> dict:
        with httpx.Client(timeout=self.timeout) as client:
            response = client.post(f"{API_BASE}{path}", data=data)
        response.raise_for_status()
        return response.json()

    def _get(self, path: str, token: str):
        with httpx.Client(timeout=self.timeout) as client:
            response = client.get(
                f"{API_BASE}{path}", headers={"Authorization": f"Bearer {token}"}
            )
        response.raise_for_status()
        return response.json()

    def exchange(self, code: str, redirect_uri: str) -> str:
        """Authorisation code → access token."""
        payload = self._post(
            "/oauth2/token",
            {
                "client_id": self.settings.client_id,
                "client_secret": self.settings.client_secret,
                "grant_type": "authorization_code",
                "code": code,
                "redirect_uri": redirect_uri,
            },
        )
        token = payload.get("access_token")
        if not token:
            raise ValueError("réponse OAuth sans access_token")
        return token

    def identity(self, token: str) -> Viewer:
        """Who this token belongs to. ``global_name`` is the display name.

        The missing-``id`` case raises, like :meth:`exchange`'s missing token,
        because the alternative is an *invisible infinite loop*: a ``Viewer``
        with an empty id passes the guild check and is written to the session,
        and :func:`current_user` then refuses it on every subsequent request —
        so the reader logs in, is bounced back to the login page, logs in again,
        for ever, with nothing but a cheerful "connexion de" line in the log.
        Raising turns that into the 502 page the callback already renders.
        """
        user = self._get("/users/@me", token)
        identifier = str((user or {}).get("id") or "")
        if not identifier:
            raise ValueError("réponse Discord sans identifiant d'utilisateur")
        handle = user.get("global_name") or user.get("username") or ""
        return Viewer(id=identifier, handle=handle)

    def guild_ids(self, token: str) -> set[str]:
        """Every guild Discord says this account is a member of."""
        guilds = self._get("/users/@me/guilds", token)
        if not isinstance(guilds, list):
            raise ValueError("réponse inattendue pour /users/@me/guilds")
        return {str(guild.get("id")) for guild in guilds if isinstance(guild, dict)}


# --- the session -------------------------------------------------------------


def current_user(request: Request) -> Viewer | None:
    """The signed-in caller, or ``None``.

    Reads the session cookie and enforces the age limit itself rather than
    trusting the cookie's own expiry: the cookie is what a client chooses to
    send back, and the point of the limit is that membership gets re-checked.
    """
    try:
        session = request.session
    except AssertionError:  # no SessionMiddleware — the gate is off
        return None
    stored = session.get(SESSION_KEY)
    if not isinstance(stored, dict):
        return None
    settings = getattr(request.app.state, "auth", None)
    max_age = settings.session_max_age if settings else DEFAULT_SESSION_HOURS * 3600
    issued = stored.get("at")
    if not isinstance(issued, (int, float)) or time.time() - issued > max_age:
        session.pop(SESSION_KEY, None)
        return None
    identifier = stored.get("id")
    if not identifier:
        return None
    return Viewer(id=str(identifier), handle=str(stored.get("handle") or ""))


def _remember(request: Request, viewer: Viewer) -> None:
    request.session[SESSION_KEY] = {
        "id": viewer.id,
        "handle": viewer.handle,
        "at": int(time.time()),
    }


def _authorise_write(request: Request | None, *, log: bool) -> Admin:
    """The rule itself, with the logging made optional.

    One copy, two callers, and they want different noise. A route being refused
    deserves a line; the navigation asking *would this be refused?* does not —
    bound as a Jinja global, :func:`can_write` runs on every render, so the same
    line fired three times per view of ``/boutiques`` and once per view of
    everything else, the 404 page included. That drowns the one line whose whole
    job is to say somebody tried to write, and turns "écriture refusée" into a
    synonym for "somebody looked at a page".
    """
    settings = getattr(request.app.state, "auth", None) if request else None
    if settings is None or not settings.enabled:
        return LOCAL
    viewer = current_user(request)
    if viewer is None:
        raise HTTPException(status_code=401, detail="Connexion Discord requise.")
    if settings.admin_ids and viewer.id not in settings.admin_ids:
        if log:
            logger.info(
                "écriture refusée à %s (%s): absent de WEB_ADMIN_DISCORD_IDS",
                viewer.label,
                viewer.id,
            )
        raise HTTPException(
            status_code=403,
            detail="Ce compte Discord peut consulter le site mais pas le modifier.",
        )
    return Admin(name=viewer.label, source="discord")


def admin_guard(request: Request = None) -> Admin:
    """Authorise a request to the admin screens.

    Two rungs, and they answer different questions. **Authentication**: the
    middleware already refused an anonymous caller, so reaching here without a
    session means a route escaped it — answer 401 rather than assume.
    **Authorisation**: being in the guild is permission to *read* the site, and
    these routes write, so a signed-in caller outside
    :attr:`Settings.admin_ids` is refused with a 403. That is the whole
    difference between the two status codes here: 401 says "nobody is signed
    in", 403 says "you are, and it is not enough".

    An empty allowlist means every member, which is what this did before the
    second rung existed and what keeps the LAN arrangement and the tests
    unchanged. It is only dangerous on a public deployment, and that case is
    caught at startup in :func:`install` rather than guessed at here — a guard
    that decided policy from a missing setting would be deciding it once per
    request, on the request's terms.

    With the gate off entirely it returns :data:`LOCAL`, which is what it always
    did.

    Raise :class:`fastapi.HTTPException` here to refuse — that is the entire
    contract, and ``tests/test_web_admin.py`` exercises it by overriding this
    callable with one that does.
    """
    return _authorise_write(request, log=True)


def can_write(request: Request = None) -> bool:
    """Whether this caller would get past :func:`admin_guard`.

    Bound as a Jinja global so the navigation only offers the review screens to
    someone who can actually use them; without it a reader who may look but not
    touch is shown three links that answer 403. Shares
    :func:`_authorise_write` with the guard rather than re-testing the
    allowlist, because a second copy of the rule is a second copy to forget: the
    links and the routes then disagree, and the one that is wrong is whichever
    was not edited last. It asks for the quiet form — see there for why.
    """
    try:
        _authorise_write(request, log=False)
    except HTTPException:
        return False
    return True


# --- URLs --------------------------------------------------------------------


def _first(header: str | None) -> str:
    """The nearest value of a ``X-Forwarded-*`` header, which is a comma list."""
    return (header or "").split(",")[0].strip()


def _external_base(request: Request, settings: Settings) -> str:
    """The origin a browser used to get here, as Discord must be told it.

    ``WEB_BASE_URL`` wins, because the redirect URI has to match the one
    registered in the Discord application byte for byte and a value read off a
    request is a value a proxy gets to decide. Without it, fall back to the
    forwarded headers — TLS terminates at the proxy (the Tailscale Funnel, which
    speaks plain ``http`` to 127.0.0.1), so the app itself never sees the scheme
    the browser used and trusting ``request.url.scheme`` would build an
    ``http://`` redirect URI that Discord rejects.
    """
    if settings.base_url:
        return settings.base_url.rstrip("/")
    scheme = _first(request.headers.get("x-forwarded-proto")) or request.url.scheme
    # Both forwarded headers are comma-lists when more than one proxy is in
    # front (an edge plus a CDN), and both have to be read the same way. Taking
    # ``X-Forwarded-Host`` whole builds "https://prix.example, interne.invalid/…",
    # which Discord refuses as an unregistered redirect — and which, by
    # construction, cannot be reproduced anywhere but in production.
    host = _first(request.headers.get("x-forwarded-host")) or request.headers.get(
        "host"
    )
    return f"{scheme}://{host}" if host else str(request.base_url).rstrip("/")


def redirect_uri(request: Request, settings: Settings) -> str:
    return f"{_external_base(request, settings)}{CALLBACK_PATH}"


def authorize_url(settings: Settings, callback: str, state: str) -> str:
    return AUTHORIZE_URL + "?" + urlencode(
        {
            "client_id": settings.client_id,
            "redirect_uri": callback,
            "response_type": "code",
            "scope": SCOPES,
            "state": state,
            # No ``prompt=none``, deliberately. It would skip the consent screen
            # for someone who has already approved this application — one click
            # saved per weekly re-login — but Discord documents it as "skip the
            # authorization screen and redirect them back … *without requesting
            # their authorization*" and does not say what a **first-time** caller
            # gets. If that is a bare redirect with no code, the very first login
            # is impossible, and the trade is one click against everybody's
            # first login.
        }
    )


def safe_next(target: str | None) -> str:
    """Where to send a caller after login, refusing anything off-site.

    An open redirect is the classic way a login page becomes a phishing tool:
    ``/connexion?suivant=https://evil.example`` would have this site's domain
    send the reader anywhere. Only a same-origin, root-relative path survives —
    and ``//host`` is *not* one, which is the case a bare ``startswith("/")``
    lets through.
    """
    if not target or not target.startswith("/") or target.startswith("//"):
        return "/"
    parsed = urlparse(target)
    if parsed.scheme or parsed.netloc:
        return "/"
    if parsed.path in OPEN_PATHS:
        return "/"
    return target


def _wants_json(path: str) -> bool:
    """Reads :data:`web.API_PREFIX`, never a copy of it — see that constant."""
    return path.startswith(API_PREFIX)


# --- installation ------------------------------------------------------------


def _refuse(request: Request):
    """The answer to an anonymous request, in the dialect the caller speaks.

    Three, because the three callers are different programs. A browser
    navigation gets a redirect to the login page, carrying where it was going.
    An HTMX fragment gets a 401 with ``HX-Redirect``, because swapping a login
    page into a table cell renders a login form the reader cannot use. And
    ``/api/`` gets JSON, for the same reason the 404 and the 503 there do: a
    documented endpoint whose content type depends on how the request was wrong
    is a ``.json()`` parse error at the other end.
    """
    path = request.url.path
    if request.headers.get("HX-Request"):
        return HTMLResponse("", status_code=401, headers={"HX-Redirect": LOGIN_PATH})
    if _wants_json(path):
        return JSONResponse({"erreur": "authentification requise"}, status_code=401)
    return RedirectResponse(
        f"{LOGIN_PATH}?{urlencode({'suivant': _after_login(request)})}",
        status_code=303,
    )


def _after_login(request: Request) -> str:
    """Where to send this caller once they are in.

    For a GET, where they were going. For anything else, **not** that: the
    project deliberately keeps the admin forms working with JavaScript off, so a
    curator whose session expired mid-correction posts to ``/admin/produit/1``,
    logs in, and would land on a ``GET`` of a POST-only route — a bare 405, on
    top of the correction that was already lost. The referring page is the form
    they were on and is the useful answer; ``safe_next`` still gets the last
    word, so a referer from another site cannot steer the redirect.
    """
    if request.method in ("GET", "HEAD"):
        query = request.url.query
        return f"{request.url.path}?{query}" if query else request.url.path
    referer = urlparse(request.headers.get("referer", ""))
    host = request.headers.get("host")
    if not referer.path or (referer.netloc and host and referer.netloc != host):
        return "/"
    return f"{referer.path}?{referer.query}" if referer.query else referer.path


def install(app, settings: Settings) -> Settings:
    """Put the gate on ``app``. Returns the settings actually in force.

    Everything the feature is lives here: the session middleware, the one
    refusing middleware, and the four routes. Called from ``create_app`` after
    the routers are mounted, so ``/admin`` is behind it too — a route cannot opt
    out, because opting out would mean not being on this app.
    """
    app.state.auth = settings
    if not settings.enabled:
        if settings.required:
            # Not WEB_DISCORD_GUILD_ID: ``from_config`` falls back to
            # :data:`GUILD_ID`, so it is never the cause and naming it here only
            # sends whoever reads this message looking in the wrong place.
            raise AuthMisconfigured(
                "WEB_REQUIRE_AUTH est actif mais WEB_DISCORD_CLIENT_ID ou "
                "WEB_DISCORD_CLIENT_SECRET manque."
            )
        logger.warning(
            "site sans authentification (WEB_DISCORD_CLIENT_ID absent) — "
            "à ne servir que sur le LAN ou derrière un VPN"
        )
        if settings.admin_ids:
            # The allowlist keys on a Discord id, so with no Discord sign-in
            # there is nobody to compare against and ``admin_guard`` returns
            # ``LOCAL`` before it ever reads it. Said out loud because the
            # symptom is *nothing*: an operator who set WEB_ADMIN_DISCORD_IDS
            # and typo'd WEB_DISCORD_CLIENT_ID gets a site where every caller
            # can write and a boot log that mentions the restriction nowhere.
            # A warning and not a refusal — WEB_REQUIRE_AUTH is the switch that
            # makes this fatal, and a box on the LAN is allowed to be open.
            logger.warning(
                "WEB_ADMIN_DISCORD_IDS est ignoré sans authentification "
                "Discord : tout appelant peut écrire"
            )
        return settings

    if settings.required and not settings.base_url:
        # The other half of "half-configured is caught at startup". Without a
        # base URL the app still works — ``_external_base`` reads the forwarded
        # headers and builds the right https redirect URI — so nothing looks
        # wrong, and yet ``https_only`` below is False and every session cookie
        # goes out without ``Secure``: one plain-http request to the host then
        # leaks it. A public deployment has a public origin; requiring it here
        # is what makes that guarantee true rather than nearly true.
        raise AuthMisconfigured(
            "WEB_REQUIRE_AUTH est actif mais WEB_BASE_URL manque : sans elle le "
            "cookie de session ne peut pas être marqué Secure."
        )

    secret = settings.session_secret
    if not secret:
        if settings.required:
            raise AuthMisconfigured(
                "WEB_REQUIRE_AUTH est actif mais WEB_SESSION_SECRET manque : "
                "sans clé stable, chaque redémarrage déconnecte tout le monde."
            )
        # Usable, but every restart invalidates every session. Loud, because the
        # symptom (being logged out at random) does not point at its cause.
        secret = secrets.token_urlsafe(32)
        logger.warning(
            "WEB_SESSION_SECRET absent : clé de session éphémère, les sessions "
            "ne survivront pas à un redémarrage"
        )

    if settings.required and not settings.admin_ids and getattr(
        app.state, "admin_enabled", False
    ):
        # The third half-configured state, and the newest. The other two are
        # about the gate itself; this one is about what is behind it. A public
        # host that mounts the review screens with an empty allowlist lets every
        # member of the Discord server rewrite the curation — and the collection
        # — from a phone, which looks exactly like it working. Read off
        # ``app.state`` rather than ``config`` because that is the flag the mount
        # decision itself used a few lines earlier in ``create_app``: asking the
        # config a second question is how the answer drifts from the mount.
        # Absent (an app assembled by hand in a test) counts as not mounted —
        # there are no screens to protect. Last of the three refusals, also on
        # purpose: a deployment missing several settings should be told about
        # the one nearest the door, and a check that jumped the queue would
        # answer "the allowlist is empty" to someone whose actual problem is a
        # session secret they never set.
        raise AuthMisconfigured(
            "WEB_REQUIRE_AUTH est actif et les écrans de relecture sont montés, "
            "mais WEB_ADMIN_DISCORD_IDS est vide : tout membre du serveur "
            "Discord pourrait écrire."
        )

    app.state.oauth = DiscordOAuth(settings)

    @app.middleware("http")
    async def _gate(request: Request, call_next):
        if request.url.path in OPEN_PATHS or current_user(request):
            return await call_next(request)
        return _refuse(request)

    # **After** the gate, and that ordering is load-bearing. Starlette inserts
    # each new middleware at the *front* of the stack, so the last one added is
    # the outermost — and the session has to be decoded before anything asks
    # whether there is one. Added first, ``request.session`` inside the gate
    # would raise, every caller would look anonymous, and the login page itself
    # would 500 on the way to Discord.
    https_only = (settings.base_url or "").startswith("https://")
    app.add_middleware(
        SessionMiddleware,
        secret_key=secret,
        session_cookie="prixtcg_session",
        max_age=settings.session_max_age,
        same_site="lax",
        https_only=https_only,
    )

    def _login_page(
        request: Request,
        message: str = "",
        status: int = 200,
        suivant: str = "/",
        confirmer_deconnexion: bool = False,
    ):
        return app.state.templates.TemplateResponse(
            request,
            "connexion.html",
            # ``suivant`` is normalised on the way in, not on the way out: the
            # page echoes it into a hidden field, so an unchecked value would
            # make this form the open redirect ``safe_next`` exists to prevent.
            {
                "request": request,
                "message": message,
                "suivant": safe_next(suivant),
                "confirmer_deconnexion": confirmer_deconnexion,
            },
            status_code=status,
        )

    @app.get(LOGIN_PATH, response_class=HTMLResponse)
    def connexion(request: Request, suivant: str = "/", demarrer: int = 0):
        """The login page, and the start of the flow when its button is used.

        A page with a button rather than an immediate redirect: a bare redirect
        makes every stray request (a link preview, a prefetch, a bookmark hit
        while logged out) mint a fresh ``state`` and burn the one the reader is
        in the middle of using.
        """
        if current_user(request):
            return RedirectResponse(safe_next(suivant), status_code=303)
        if not demarrer:
            return _login_page(request, suivant=suivant)
        state = secrets.token_urlsafe(24)
        request.session[STATE_KEY] = state
        request.session[NEXT_KEY] = safe_next(suivant)
        callback = redirect_uri(request, settings)
        return RedirectResponse(
            authorize_url(settings, callback, state), status_code=303
        )

    @app.get(CALLBACK_PATH, response_class=HTMLResponse)
    def callback(request: Request, code: str = "", state: str = "", error: str = ""):
        """Discord sends the reader back here. Every failure is a page, not a 500."""
        expected = request.session.pop(STATE_KEY, None)
        target = safe_next(request.session.pop(NEXT_KEY, None))
        if error:
            logger.info("connexion Discord refusée côté Discord: %s", error)
            return _login_page(
                request, "Connexion refusée par Discord.", status=403,
                suivant=target,
            )
        if not code or not state or not expected or state != expected:
            # A mismatched state is either CSRF or a stale tab. Both get the
            # same answer, and neither is told which.
            # The tokens themselves stay out of the journal: whether each was
            # present is all a reader of the log needs.
            logger.info(
                "état OAuth invalide (attendu: %s, reçu: %s, code: %s)",
                "oui" if expected else "non",
                "oui" if state else "non",
                "oui" if code else "non",
            )
            return _login_page(
                request, "Session de connexion expirée. Réessayez.", status=400,
                suivant=target,
            )
        oauth = app.state.oauth
        try:
            token = oauth.exchange(code, redirect_uri(request, settings))
            viewer = oauth.identity(token)
            guilds = oauth.guild_ids(token)
        except Exception as exc:  # network, HTTP status, malformed payload
            logger.warning("échange OAuth Discord échoué: %s", exc, exc_info=True)
            return _login_page(
                request, "Discord est injoignable pour le moment. Réessayez.",
                status=502, suivant=target,
            )
        if settings.guild_id not in guilds:
            logger.info(
                "accès refusé à %s (%s): pas membre du serveur",
                viewer.label,
                viewer.id,
            )
            return _login_page(
                request,
                "Ce compte Discord n'est pas membre du serveur autorisé.",
                status=403,
                suivant=target,
            )
        _remember(request, viewer)
        logger.info("connexion de %s (%s)", viewer.label, viewer.id)
        return RedirectResponse(target, status_code=303)

    @app.post(LOGOUT_PATH, response_class=HTMLResponse)
    def deconnexion(request: Request):
        """POST, because it changes state.

        As a GET it was the one thing on this app a cross-site request could
        do: a link prefetcher, a prerender hint or someone else's
        ``<img src=".../deconnexion">`` would silently log the reader out
        mid-session. ``SameSite=lax`` withholds the cookie from a cross-site
        POST entirely, so the method *is* the protection here and no token is
        needed. The header's link is a one-button form for the same reason.
        """
        request.session.clear()
        return _login_page(request, "Vous êtes déconnecté.")

    @app.get(LOGOUT_PATH, response_class=HTMLResponse)
    def page_deconnexion(request: Request):
        """A bookmarked or prefetched ``/deconnexion`` shows the button; it does
        not press it."""
        if current_user(request) is None:
            return _login_page(request)
        return _login_page(
            request, "Confirmez la déconnexion.", confirmer_deconnexion=True
        )

    logger.info(
        "authentification Discord active (serveur %s, session %sh, écriture: %s)",
        settings.guild_id,
        settings.session_max_age // 3600,
        # Said at boot because the alternative is finding out from a 403: the
        # count, not the ids, since a log is not the place to publish an
        # allowlist.
        f"{len(settings.admin_ids)} compte(s)"
        if settings.admin_ids
        else "tout membre du serveur",
    )
    return settings
