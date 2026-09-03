"""The Discord gate: what it refuses, what it lets through, and how it fails.

Offline like every other test here. The OAuth flow is exercised end to end
against a fake :class:`web.auth.DiscordOAuth` installed at ``app.state.oauth`` —
the seam exists for this — so nothing in this file touches the network, and what
is under test is the flow's own logic (state matching, guild check, redirect
handling) rather than an HTTP mock library.

Two invariants are worth naming, because they are the ones that would go wrong
silently:

* **Fail closed.** The gate is a middleware that refuses everything not in
  :data:`web.auth.OPEN_PATHS`, so a route nobody remembered — including a path
  with no route at all — is refused rather than answered.
  :func:`test_chemin_inconnu_est_aussi_garde` is the proof: an unknown path must
  redirect to the login page, *not* 404, because a 404 is the app admitting it
  looked.
* **Unconfigured is open, and ``WEB_REQUIRE_AUTH`` forbids that.** Every other
  web test builds an app with no OAuth settings and expects the LAN behaviour,
  so "open when unconfigured" is load-bearing — and it is exactly the state a
  public deployment must never boot in.
"""

from __future__ import annotations

import logging
from types import SimpleNamespace
from urllib.parse import parse_qs, urlparse

import pytest
from fastapi import HTTPException
from fastapi.testclient import TestClient

from scraper import history
from web import API_PREFIX, auth
from web.app import create_app

CLIENT_ID = "111222333444555666"
GUILD = "423632582572376064"
AUTRE_GUILD = "999888777666555444"


@pytest.fixture()
def db(tmp_path):
    """An empty but real history database — the schema, none of the data.

    The gate never reads a row, so a fixture with products in it would only make
    these tests slower and their failures harder to read. It has to be a genuine
    database, though: an authenticated request must reach a 200, and a missing
    file is a 503 that would hide a gate bug behind a database error.
    """
    path = tmp_path / "history.db"
    conn = history.connect(path)
    conn.close()
    return path


def build(db, tmp_path, **overrides):
    """An app with the gate configured, plus a fake Discord in front of it."""
    settings = {
        "WEB_DISCORD_CLIENT_ID": CLIENT_ID,
        "WEB_DISCORD_CLIENT_SECRET": "shhh",
        "WEB_DISCORD_GUILD_ID": GUILD,
        "WEB_SESSION_SECRET": "clef-de-test-stable",
        "WEB_BASE_URL": "https://prix.example",
    }
    settings.update(overrides)
    app = create_app(
        SimpleNamespace(
            HISTORY_DB_PATH=db,
            SETS_REGISTRY_PATH=tmp_path / "aucun-registre.json",
            **settings,
        )
    )
    return app


class FakeOAuth:
    """Discord, as far as the callback can tell.

    Records what it was asked so a test can assert the redirect URI actually
    sent for the code exchange — Discord rejects a mismatch, and a wrong one
    fails only in production.
    """

    def __init__(self, guilds=(GUILD,), viewer=None, boom=None):
        self.guilds = {str(g) for g in guilds}
        self.viewer = viewer or auth.Viewer(id="42", handle="Alexis")
        self.boom = boom
        self.exchanges: list[tuple[str, str]] = []

    def exchange(self, code, redirect_uri):
        if self.boom:
            raise self.boom
        self.exchanges.append((code, redirect_uri))
        return "jeton"

    def identity(self, token):
        return self.viewer

    def guild_ids(self, token):
        return self.guilds


@pytest.fixture()
def client(db, tmp_path):
    app = build(db, tmp_path)
    app.state.oauth = FakeOAuth()
    # ``follow_redirects=False``: half of what this file asserts *is* the
    # redirect, and a client that follows them would report the login page's 200
    # as the answer to ``GET /``.
    #
    # ``base_url`` is **https**, and that is not cosmetic. WEB_BASE_URL is
    # https, so the session cookie is issued ``Secure`` — and a client speaking
    # http never sends a ``Secure`` cookie back, so every request after the
    # login would look anonymous and every assertion here would be standing on a
    # session that was silently dropped in transit.
    return TestClient(
        app,
        base_url="https://testserver",
        follow_redirects=False,
        raise_server_exceptions=False,
    )


def connecte(client, guilds=(GUILD,), viewer=None):
    """Walk the real flow, so a logged-in test is logged in the way a person is.

    Reaching into the session cookie to forge one would test the tests: the
    ``state`` round-trip and the guild check are the two things most likely to
    break, and every "authenticated" assertion here should be standing on them.
    """
    client.app.state.oauth = FakeOAuth(guilds=guilds, viewer=viewer)
    start = client.get("/connexion", params={"demarrer": 1})
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    return client.get("/connexion/discord", params={"code": "abc", "state": state})


# --- what is refused ---------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        "/",
        "/?non_classes=1",
        "/boutiques",
        "/p/1",
        "/produit/1",
        "/admin/verifier",
        "/admin/sets",
        "/admin/lignes",
        # Gated too, and on purpose: the login page carries its own CSS so that
        # this can stay closed without looking broken.
        "/static/style.css",
    ],
)
def test_tout_est_garde(client, path):
    response = client.get(path)
    assert response.status_code == 303
    assert response.headers["location"].startswith(auth.LOGIN_PATH)


def test_chemin_inconnu_est_aussi_garde(client):
    """Fail closed: the gate answers before routing, so there is no 404 to leak.

    Not a curiosity — it is the whole argument for a middleware over a
    per-route dependency. A route added next month is behind the gate because it
    is *on this app*, not because someone remembered to decorate it.
    """
    response = client.get("/pas-une-route")
    assert response.status_code == 303
    assert response.headers["location"].startswith(auth.LOGIN_PATH)


def test_la_destination_est_conservee(client):
    """A reader stopped on a deep link lands back on it, query string included."""
    response = client.get("/p/12", params={"tri": "prix"})
    suivant = parse_qs(urlparse(response.headers["location"]).query)["suivant"][0]
    assert suivant == "/p/12?tri=prix"


def test_api_repond_en_json(client):
    """``/api/`` answers JSON however the request was wrong — 401 included."""
    response = client.get("/api/p/1/historique.json")
    assert response.status_code == 401
    assert response.json() == {"erreur": "authentification requise"}


def test_fragment_htmx_repond_hx_redirect(client):
    """HTMX gets a 401 + ``HX-Redirect``, not a login page swapped into a table."""
    response = client.get("/", headers={"HX-Request": "true"})
    assert response.status_code == 401
    assert response.headers["HX-Redirect"] == auth.LOGIN_PATH
    assert "Se connecter" not in response.text


def test_post_admin_est_garde(client):
    """The writes are behind the same door, before the form is even parsed."""
    response = client.post(
        "/admin/produit/1", data={"set_code": "", "type": "", "langue": ""}
    )
    assert response.status_code == 303
    assert response.headers["location"].startswith(auth.LOGIN_PATH)


def test_un_post_refuse_ne_renvoie_pas_vers_une_route_post(client):
    """After logging in, the caller must not land on a POST-only URL.

    The admin forms are deliberately usable with JavaScript off, so an expired
    session mid-correction posts to ``/admin/produit/1``; sending them there as
    a GET afterwards is a bare 405 on top of a lost correction. The referring
    page — the form they were on — is the useful destination.
    """
    response = client.post(
        "/admin/produit/1",
        data={"set_code": "", "type": "", "langue": ""},
        headers={"Referer": "https://testserver/admin/verifier?page=3"},
    )
    suivant = parse_qs(urlparse(response.headers["location"]).query)["suivant"][0]
    assert suivant == "/admin/verifier?page=3"


def test_un_post_sans_referer_repart_de_la_racine(client):
    response = client.post("/admin/produit/1", data={})
    query = parse_qs(urlparse(response.headers["location"]).query)
    # A literal "/" and not an empty value: ``safe_next`` normalises both to the
    # same place, but only one of them reads as an address in a log line.
    assert query["suivant"] == ["/"]


def test_un_post_avec_referer_etranger_repart_de_la_racine(client):
    """A referer from another site must not steer where the reader ends up."""
    response = client.post(
        "/admin/produit/1", data={}, headers={"Referer": "https://evil.example/x"}
    )
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query.get("suivant", ["/"]) == ["/"]


# --- what is open ------------------------------------------------------------


def test_sante_repond_sans_session(client):
    """A platform health check has no cookie jar; making it log in is a false red."""
    response = client.get(auth.HEALTH_PATH)
    assert response.status_code == 200
    assert response.json() == {"statut": "ok"}


def test_sante_existe_meme_sans_authentification(db, tmp_path):
    """It is a route of the app, not of the gate.

    Registered in ``web/app.py`` rather than inside ``auth.install``: a health
    check that exists only when OAuth happens to be configured is a deploy whose
    health check 404s the one time something is misconfigured.
    """
    app = create_app(SimpleNamespace(HISTORY_DB_PATH=db, SETS_REGISTRY_PATH=None))
    client = TestClient(app, follow_redirects=False)
    assert client.get(auth.HEALTH_PATH).status_code == 200


def test_page_de_connexion_est_accessible(client):
    response = client.get("/connexion")
    assert response.status_code == 200
    assert "Se connecter avec Discord" in response.text
    # Self-contained: it must not ask for anything behind the gate it fronts.
    assert "/static/" not in response.text


def test_demarrer_redirige_vers_discord(client):
    response = client.get("/connexion", params={"demarrer": 1, "suivant": "/boutiques"})
    assert response.status_code == 303
    url = urlparse(response.headers["location"])
    assert f"{url.scheme}://{url.netloc}{url.path}" == auth.AUTHORIZE_URL
    query = parse_qs(url.query)
    assert query["client_id"] == [CLIENT_ID]
    assert query["scope"] == [auth.SCOPES]
    assert query["response_type"] == ["code"]
    # From WEB_BASE_URL, not from the request: behind a proxy the app only ever
    # sees http, and an http:// redirect URI is one Discord refuses.
    assert query["redirect_uri"] == ["https://prix.example/connexion/discord"]
    assert query["state"][0]
    # No ``prompt``: ``prompt=none`` saves a click on re-login but Discord does
    # not document what a first-time caller gets, and the downside there is that
    # nobody can ever log in once.
    assert "prompt" not in query


# --- the callback ------------------------------------------------------------


def test_connexion_complete_ouvre_le_site(client):
    response = connecte(client)
    assert response.status_code == 303
    assert response.headers["location"] == "/"
    page = client.get("/")
    assert page.status_code == 200
    # The header names who got in — the only place the identity is ever shown.
    assert "Alexis" in page.text
    assert "/deconnexion" in page.text


def test_connexion_ramene_sur_la_page_demandee(client):
    """The deep link survives the round trip through Discord."""
    stopped = client.get("/boutiques")
    suivant = parse_qs(urlparse(stopped.headers["location"]).query)["suivant"][0]
    client.app.state.oauth = FakeOAuth()
    start = client.get("/connexion", params={"demarrer": 1, "suivant": suivant})
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    done = client.get("/connexion/discord", params={"code": "abc", "state": state})
    assert done.headers["location"] == "/boutiques"


def test_le_code_est_echange_avec_le_bon_redirect_uri(client):
    connecte(client)
    assert client.app.state.oauth.exchanges == [
        ("abc", "https://prix.example/connexion/discord")
    ]


def test_admin_est_accessible_une_fois_connecte(client):
    connecte(client)
    assert client.get("/admin/verifier").status_code == 200


def test_non_membre_est_refuse(client):
    """In the OAuth app but not in the server: the whole point of the check."""
    response = connecte(client, guilds=(AUTRE_GUILD,))
    assert response.status_code == 403
    # Not the apostrophe: Jinja escapes it, so match the part that survives.
    assert "pas membre du serveur" in response.text
    # And nothing was let through on the way past.
    assert client.get("/").status_code == 303


def test_sans_aucun_serveur_est_refuse(client):
    assert connecte(client, guilds=()).status_code == 403


def test_etat_invalide_est_refuse(client):
    """A mismatched ``state`` is CSRF or a stale tab, and gets the same answer."""
    client.get("/connexion", params={"demarrer": 1})
    response = client.get(
        "/connexion/discord", params={"code": "abc", "state": "pas-le-bon"}
    )
    assert response.status_code == 400
    assert "expirée" in response.text
    assert client.get("/").status_code == 303


def test_callback_sans_etat_en_session_est_refuse(client):
    """No ``/connexion?demarrer=1`` first ⇒ nothing to compare against."""
    response = client.get(
        "/connexion/discord", params={"code": "abc", "state": "inventé"}
    )
    assert response.status_code == 400


def test_callback_sans_code_est_refuse(client):
    start = client.get("/connexion", params={"demarrer": 1})
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    assert client.get("/connexion/discord", params={"state": state}).status_code == 400


def test_refus_cote_discord_est_une_page(client):
    """``?error=access_denied`` — the reader clicked "Annuler", not a bug."""
    start = client.get("/connexion", params={"demarrer": 1})
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    response = client.get(
        "/connexion/discord", params={"error": "access_denied", "state": state}
    )
    assert response.status_code == 403
    assert "refusée" in response.text


def test_discord_injoignable_est_un_502_lisible(client):
    """Discord being down is a page that says so, never a traceback."""
    response = connecte(client)  # primes the client, then break the next attempt
    client.app.state.oauth = FakeOAuth(boom=RuntimeError("timeout"))
    client.cookies.clear()
    start = client.get("/connexion", params={"demarrer": 1})
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    response = client.get("/connexion/discord", params={"code": "abc", "state": state})
    assert response.status_code == 502
    assert "injoignable" in response.text


def test_identite_sans_id_est_un_echec_pas_une_boucle(client):
    """A ``/users/@me`` payload with no id must raise, not be remembered.

    Stored, it passes the guild check and is then refused by ``current_user`` on
    every later request: the reader logs in, is bounced to the login page, logs
    in again, for ever, with nothing in the log but "connexion de". Raising
    turns it into the 502 page the callback already renders.
    """

    # The real method, against the payload that used to slip through.
    oauth = auth.DiscordOAuth(auth.Settings(client_id="x", client_secret="y"))
    oauth._get = lambda path, token: {"username": "personne"}
    with pytest.raises(ValueError):
        oauth.identity("jeton")

    class SansId(FakeOAuth):
        def identity(self, token):
            raise ValueError("réponse Discord sans identifiant d'utilisateur")

    client.app.state.oauth = SansId()
    start = client.get("/connexion", params={"demarrer": 1})
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    response = client.get("/connexion/discord", params={"code": "abc", "state": state})
    assert response.status_code == 502
    assert client.get("/").status_code == 303


def test_etat_a_usage_unique(client):
    """The same ``state`` cannot be replayed: the callback pops it."""
    client.app.state.oauth = FakeOAuth()
    start = client.get("/connexion", params={"demarrer": 1})
    state = parse_qs(urlparse(start.headers["location"]).query)["state"][0]
    first = client.get("/connexion/discord", params={"code": "abc", "state": state})
    assert first.status_code == 303
    replay = client.get("/connexion/discord", params={"code": "abc", "state": state})
    assert replay.status_code == 400


def test_deconnexion_referme_la_porte(client):
    connecte(client)
    assert client.get("/").status_code == 200
    out = client.post("/deconnexion")
    assert out.status_code == 200
    assert "déconnecté" in out.text
    assert client.get("/").status_code == 303


def test_deconnexion_en_get_ne_deconnecte_pas(client):
    """A prefetch, a prerender or a foreign ``<img>`` must not log anyone out.

    It is the one state change on this app a cross-site request could reach, and
    the method is the whole protection: ``SameSite=lax`` withholds the cookie
    from a cross-site POST entirely.
    """
    connecte(client)
    page = client.get("/deconnexion")
    assert page.status_code == 200
    assert "Se déconnecter" in page.text
    # Still in.
    assert client.get("/").status_code == 200


def test_connexion_deja_connecte_repart_vers_le_site(client):
    connecte(client)
    response = client.get("/connexion", params={"suivant": "/boutiques"})
    assert response.status_code == 303
    assert response.headers["location"] == "/boutiques"


# --- the session ------------------------------------------------------------


def test_session_expiree_redemande_discord(client, monkeypatch):
    """Expiry is what re-checks membership, so it has to actually expire.

    Enforced in :func:`web.auth.current_user` against the stored issue time
    rather than left to the cookie's own ``max-age``: the cookie is whatever the
    client chooses to send back, and a client that keeps sending a stale one
    would keep a removed member inside for ever. So the clock is moved, not the
    cookie — that is the code path a departed member actually takes.
    """
    assert connecte(client).status_code == 303
    assert client.get("/").status_code == 200
    plus_tard = auth.time.time() + auth.DEFAULT_SESSION_HOURS * 3600 + 60
    monkeypatch.setattr(auth.time, "time", lambda: plus_tard)
    assert client.get("/").status_code == 303


def test_cookie_de_session_est_durci(client):
    """The cookie's own flags, read off the wire rather than out of a jar."""
    client.app.state.oauth = FakeOAuth()
    entete = client.get("/connexion", params={"demarrer": 1}).headers["set-cookie"]
    assert "prixtcg_session=" in entete
    assert "httponly" in entete.lower()
    assert "samesite=lax" in entete.lower()
    # Secure, because WEB_BASE_URL is https.
    assert "secure" in entete.lower()


def test_cookie_non_secure_en_http(db, tmp_path):
    """``https_only`` follows WEB_BASE_URL: a plain-http box must still work.

    A ``Secure`` cookie over http is never sent back, which looks exactly like a
    login that silently does nothing — so the flag follows the origin the site
    is really served on rather than being hardcoded on.
    """
    app = build(db, tmp_path, WEB_BASE_URL="http://192.168.1.10:8321")
    app.state.oauth = FakeOAuth()
    client = TestClient(app, follow_redirects=False, raise_server_exceptions=False)
    entete = client.get("/connexion", params={"demarrer": 1}).headers["set-cookie"]
    assert "prixtcg_session=" in entete
    assert "secure" not in entete.lower()
    # …and the session survives the round trip over plain http.
    assert connecte(client).status_code == 303


# --- the redirect URI --------------------------------------------------------


def test_redirect_uri_suit_les_en_tetes_de_proxy(db, tmp_path):
    """Without WEB_BASE_URL, trust the forwarded scheme rather than the socket.

    TLS terminates at the proxy — the Tailscale Funnel speaks plain http to
    127.0.0.1 — so ``request.url.scheme`` would register an ``http://`` redirect
    URI that Discord refuses, and the failure would only appear in production.
    """
    app = build(db, tmp_path, WEB_BASE_URL=None)
    app.state.oauth = FakeOAuth()
    client = TestClient(app, follow_redirects=False, raise_server_exceptions=False)
    response = client.get(
        "/connexion",
        params={"demarrer": 1},
        headers={"X-Forwarded-Proto": "https", "X-Forwarded-Host": "prix.fly.dev"},
    )
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query["redirect_uri"] == ["https://prix.fly.dev/connexion/discord"]


def test_redirect_uri_ne_garde_que_le_premier_proxy(db, tmp_path):
    """Both forwarded headers are comma-lists, and both must be read as one.

    Two proxies in front (an edge plus a CDN) send
    ``X-Forwarded-Host: prix.example, internal.fly.dev``. Taken whole that
    builds a redirect URI with a comma and a space in it, which Discord refuses
    as unregistered — and which cannot be reproduced anywhere but in production.
    """
    app = build(db, tmp_path, WEB_BASE_URL=None)
    app.state.oauth = FakeOAuth()
    client = TestClient(app, follow_redirects=False, raise_server_exceptions=False)
    response = client.get(
        "/connexion",
        params={"demarrer": 1},
        headers={
            "X-Forwarded-Proto": "https, http",
            "X-Forwarded-Host": "prix.example, internal.fly.dev",
        },
    )
    query = parse_qs(urlparse(response.headers["location"]).query)
    assert query["redirect_uri"] == ["https://prix.example/connexion/discord"]


# --- open redirects ---------------------------------------------------------


@pytest.mark.parametrize(
    "cible",
    [
        "https://evil.example/",
        "//evil.example/",
        "http://evil.example",
        "",
        None,
        "boutiques",  # not root-relative: would resolve against the login page
    ],
)
def test_suivant_hors_site_est_refuse(cible):
    assert auth.safe_next(cible) == "/"


@pytest.mark.parametrize("cible", ["/", "/boutiques", "/p/12?tri=prix", "/admin/sets"])
def test_suivant_interne_est_conserve(cible):
    assert auth.safe_next(cible) == cible


def test_suivant_ne_boucle_pas_sur_la_connexion(client):
    """``suivant=/connexion`` would land the reader back on the login page."""
    assert auth.safe_next("/connexion") == "/"
    assert auth.safe_next("/deconnexion") == "/"


def test_la_page_de_connexion_ne_renvoie_pas_une_cible_externe(client):
    """The hidden field is normalised on the way *out*, or the form is the hole."""
    response = client.get("/connexion", params={"suivant": "https://evil.example"})
    assert "evil.example" not in response.text
    assert 'name="suivant" value="/"' in response.text


# --- configuration ----------------------------------------------------------


def test_sans_configuration_le_site_reste_ouvert(db, tmp_path):
    """The LAN arrangement, unchanged — and what every other web test relies on."""
    app = create_app(
        SimpleNamespace(HISTORY_DB_PATH=db, SETS_REGISTRY_PATH=None)
    )
    client = TestClient(app, follow_redirects=False, raise_server_exceptions=False)
    assert client.get("/").status_code == 200
    assert client.get("/admin/verifier").status_code == 200
    # No session middleware at all, so nothing to sign and nothing to leak.
    assert "prixtcg_session" not in client.get("/").headers.get("set-cookie", "")


def test_admin_guard_nomme_le_compte_discord(client):
    """The seam's return value carries the identity now, and its shape is unchanged."""
    connecte(client, viewer=auth.Viewer(id="7", handle="Zoro"))
    request = SimpleNamespace(
        app=client.app,
        session={auth.SESSION_KEY: {"id": "7", "handle": "Zoro", "at": 10**10}},
    )
    assert auth.admin_guard(request) == auth.Admin(name="Zoro", source="discord")


def test_admin_guard_sans_session_refuse():
    """A route that somehow escaped the middleware is still refused here."""
    app = SimpleNamespace(state=SimpleNamespace(auth=auth.Settings(
        client_id="x", client_secret="y", guild_id=GUILD
    )))
    request = SimpleNamespace(app=app, session={})
    with pytest.raises(Exception) as raised:
        auth.admin_guard(request)
    assert getattr(raised.value, "status_code", None) == 401


def test_admin_guard_hors_configuration_reste_local():
    assert auth.admin_guard() == auth.Admin(name="local", source="lan")


def test_require_auth_sans_identifiants_refuse_de_demarrer(db, tmp_path):
    """Half-configured is the dangerous state; this is where it is caught.

    Without this, a deployment that forgot a secret serves the whole site to
    anyone who finds the URL, and nothing anywhere says so.
    """
    with pytest.raises(auth.AuthMisconfigured):
        create_app(
            SimpleNamespace(
                HISTORY_DB_PATH=db,
                SETS_REGISTRY_PATH=None,
                WEB_REQUIRE_AUTH=True,
            )
        )


def test_require_auth_sans_clef_de_session_refuse_de_demarrer(db, tmp_path):
    with pytest.raises(auth.AuthMisconfigured):
        create_app(
            SimpleNamespace(
                HISTORY_DB_PATH=db,
                SETS_REGISTRY_PATH=None,
                WEB_DISCORD_CLIENT_ID=CLIENT_ID,
                WEB_DISCORD_CLIENT_SECRET="shhh",
                WEB_BASE_URL="https://prix.example",
                WEB_REQUIRE_AUTH=True,
            )
        )


def test_require_auth_sans_base_url_refuse_de_demarrer(db, tmp_path):
    """The other half of the guarantee, and the quiet one.

    Without WEB_BASE_URL everything *works* — the redirect URI is built off the
    forwarded headers — while the session cookie goes out without ``Secure``,
    so a single plain-http request to the host leaks it. A deployment that has a
    public origin can say what it is.
    """
    with pytest.raises(auth.AuthMisconfigured):
        create_app(
            SimpleNamespace(
                HISTORY_DB_PATH=db,
                SETS_REGISTRY_PATH=None,
                WEB_DISCORD_CLIENT_ID=CLIENT_ID,
                WEB_DISCORD_CLIENT_SECRET="shhh",
                WEB_SESSION_SECRET="clef",
                WEB_REQUIRE_AUTH=True,
            )
        )


def test_message_de_configuration_ne_designe_pas_le_serveur(db):
    """The guild id can never be the cause, so the message must not name it.

    ``from_config`` falls back to :data:`web.auth.GUILD_ID`, so an operator sent
    to check that variable is being sent to the wrong place while the site is
    down.
    """
    with pytest.raises(auth.AuthMisconfigured) as raised:
        create_app(
            SimpleNamespace(
                HISTORY_DB_PATH=db, SETS_REGISTRY_PATH=None, WEB_REQUIRE_AUTH=True
            )
        )
    assert "WEB_DISCORD_GUILD_ID" not in str(raised.value)


# --- who may write ----------------------------------------------------------
#
# The second rung. Membership of the server is permission to *read*; these
# assert that it stopped being permission to write, and that the day it did, the
# LAN arrangement and every other test in this suite were left alone.


def test_un_membre_de_la_liste_peut_ecrire(db, tmp_path):
    app = build(db, tmp_path, WEB_ADMIN_DISCORD_IDS=("42", "7"))
    client = TestClient(app, base_url="https://testserver", follow_redirects=False)
    connecte(client, viewer=auth.Viewer(id="42", handle="Alexis"))
    assert client.get("/admin/verifier").status_code == 200


def test_un_membre_hors_liste_lit_mais_n_ecrit_pas(db, tmp_path):
    """The whole point: 403 on the screens, 200 on the site.

    A 403 rather than a 404 because the screens do exist here — the 404 is
    reserved for a host where the router is genuinely not mounted, and telling
    the two apart is how the operator knows which knob is wrong.
    """
    app = build(db, tmp_path, WEB_ADMIN_DISCORD_IDS=("42",))
    client = TestClient(
        app,
        base_url="https://testserver",
        follow_redirects=False,
        raise_server_exceptions=False,
    )
    connecte(client, viewer=auth.Viewer(id="99", handle="Nami"))
    assert client.get("/").status_code == 200
    assert client.get("/admin/verifier").status_code == 403
    assert client.post("/admin/produit/1", data={}).status_code == 403


def test_une_liste_vide_laisse_ecrire_tout_le_serveur(db, tmp_path):
    """The default, unchanged — and what every other web test stands on."""
    app = build(db, tmp_path)
    client = TestClient(app, base_url="https://testserver", follow_redirects=False)
    connecte(client, viewer=auth.Viewer(id="99", handle="Nami"))
    assert client.get("/admin/verifier").status_code == 200


def test_la_liste_porte_sur_l_identifiant_pas_sur_le_pseudo(db, tmp_path):
    """A handle is whatever its owner last chose.

    An allowlist keyed on one is an allowlist anybody can join by renaming
    themselves, so the id is the key and the handle is never consulted — here
    the handle *is* an allowed id and must not open anything.
    """
    app = build(db, tmp_path, WEB_ADMIN_DISCORD_IDS=("42",))
    client = TestClient(
        app,
        base_url="https://testserver",
        follow_redirects=False,
        raise_server_exceptions=False,
    )
    connecte(client, viewer=auth.Viewer(id="99", handle="42"))
    assert client.get("/admin/verifier").status_code == 403


def test_la_navigation_n_offre_pas_ce_qui_repondrait_403(db, tmp_path):
    """Otherwise the reader is shown three links that all fail.

    ``admin_actif`` is a function of the request for this reason; a boolean
    global cannot answer it, since whether the screens exist and whether *this*
    reader may use them are two different questions.
    """
    app = build(db, tmp_path, WEB_ADMIN_DISCORD_IDS=("42",))

    def nav(viewer):
        # A fresh client per reader: ``connecte`` walks the real flow, and
        # ``/connexion?demarrer=1`` on a client that already has a session
        # short-circuits to a redirect rather than minting a new ``state``.
        client = TestClient(
            app, base_url="https://testserver", follow_redirects=False
        )
        connecte(client, viewer=viewer)
        return client.get("/").text

    assert "/admin/verifier" not in nav(auth.Viewer(id="99", handle="Nami"))
    assert "/admin/verifier" in nav(auth.Viewer(id="42", handle="Alexis"))


def test_admin_guard_refuse_un_compte_hors_liste():
    """Unit-level, so the two status codes stay distinguishable.

    401 means nobody is signed in; 403 means somebody is and it is not enough.
    Collapsing them would send a curator whose account is simply not on the list
    round the login flow for ever, arriving back at the same refusal.
    """
    app = SimpleNamespace(state=SimpleNamespace(auth=auth.Settings(
        client_id="x", client_secret="y", guild_id=GUILD,
        admin_ids=frozenset({"42"}),
    )))
    request = SimpleNamespace(
        app=app,
        session={auth.SESSION_KEY: {"id": "99", "handle": "Nami", "at": 10**10}},
    )
    with pytest.raises(Exception) as raised:
        auth.admin_guard(request)
    assert getattr(raised.value, "status_code", None) == 403


def test_lire_une_page_ne_journalise_pas_un_refus_d_ecriture(db, tmp_path, caplog):
    """"écriture refusée" must mean somebody tried to write.

    ``can_write`` is bound as a Jinja global, so it runs on every render — three
    times on ``/boutiques``, once everywhere else, the 404 page included. Logged
    from the shared core, one read-only reader browsing the site would file more
    refusals per minute than a real write attempt files in a month, and the line
    would stop being worth reading.
    """
    app = build(db, tmp_path, WEB_ADMIN_DISCORD_IDS=("42",))
    client = TestClient(
        app,
        base_url="https://testserver",
        follow_redirects=False,
        raise_server_exceptions=False,
    )
    connecte(client, viewer=auth.Viewer(id="99", handle="Nami"))

    def refus():
        return [r for r in caplog.records if "écriture refusée" in r.getMessage()]

    with caplog.at_level(logging.INFO, logger="web.auth"):
        client.get("/")
        client.get("/boutiques")
        assert refus() == []
        assert client.get("/admin/verifier").status_code == 403
        assert len(refus()) == 1


def test_un_refus_rend_une_page_et_pas_du_json(db, tmp_path):
    """A refusal a human reads is HTML; one a program reads stays JSON.

    FastAPI's default answer to an ``HTTPException`` is ``{"detail": …}``, which
    on a phone is a raw blob in the wrong language — the same complaint that put
    :func:`web.app._bad_request` there. Under ``/api/`` the opposite holds, and
    for the reason already written down: a documented endpoint whose content
    type depends on *which* kind of wrong the request was is a ``.json()`` parse
    error at the other end.
    """
    app = build(db, tmp_path, WEB_ADMIN_DISCORD_IDS=("42",))

    # A route that refuses, on the machine side of the prefix. There is no
    # admin endpoint under ``/api/`` today, and asserting the branch through a
    # real one the day somebody adds it is how it goes untested until then.
    @app.get(f"{API_PREFIX}refus-de-test")
    def _refus_api():
        raise HTTPException(status_code=403, detail="non")

    client = TestClient(
        app,
        base_url="https://testserver",
        follow_redirects=False,
        raise_server_exceptions=False,
    )
    connecte(client, viewer=auth.Viewer(id="99", handle="Nami"))

    page = client.get("/admin/verifier")
    assert page.status_code == 403
    assert page.headers["content-type"].startswith("text/html")
    assert "Accès refusé" in page.text

    machine = client.get("/api/refus-de-test")
    assert machine.status_code == 403
    assert machine.json() == {"detail": "non"}


def test_une_liste_sans_authentification_previent(caplog):
    """Set but inert is the state nothing else would have mentioned.

    With no Discord sign-in there is no id to compare against, so ``admin_guard``
    returns ``LOCAL`` before it reads the allowlist and every caller may write.
    An operator who set the allowlist and typo'd the client id has configured a
    restriction that does nothing, and the symptom is silence.
    """
    app = SimpleNamespace(state=SimpleNamespace())
    with caplog.at_level(logging.WARNING, logger="web.auth"):
        auth.install(app, auth.Settings(admin_ids=frozenset({"42"})))
    assert any(
        "WEB_ADMIN_DISCORD_IDS est ignoré" in r.getMessage() for r in caplog.records
    )


def test_sans_liste_la_boite_en_lan_ne_previent_de_rien(caplog):
    """The other half: the ordinary LAN box gains no new noise."""
    app = SimpleNamespace(state=SimpleNamespace())
    with caplog.at_level(logging.WARNING, logger="web.auth"):
        auth.install(app, auth.Settings())
    assert not any(
        "WEB_ADMIN_DISCORD_IDS" in r.getMessage() for r in caplog.records
    )


@pytest.mark.parametrize(
    "brut, attendu",
    [
        ("42,7", {"42", "7"}),
        (" 42 , 7 ,", {"42", "7"}),
        ("42", {"42"}),
        (("42", "7"), {"42", "7"}),
        ("", set()),
        ("  ", set()),
        (None, set()),
    ],
)
def test_la_liste_se_lit_en_chaine_comme_en_tuple(brut, attendu):
    """A bare string is one id, never one id per character.

    ``config.py`` splits the env var into a tuple, but a test — and a hand-edited
    settings object — writes the string, and ``frozenset("42")`` is ``{"4",
    "2"}``: an allowlist that admits user 4 and user 2 and refuses user 42.
    """
    settings = auth.from_config(SimpleNamespace(WEB_ADMIN_DISCORD_IDS=brut))
    assert settings.admin_ids == attendu


def test_require_auth_avec_les_ecrans_montes_et_liste_vide_refuse_de_demarrer(
    db, tmp_path
):
    """The public host that would let the whole server rewrite the curation.

    It looks exactly like it working, which is why it is a refusal to start and
    not a warning: nothing downstream ever reports it.
    """
    with pytest.raises(auth.AuthMisconfigured) as raised:
        create_app(
            SimpleNamespace(
                HISTORY_DB_PATH=db,
                SETS_REGISTRY_PATH=None,
                WEB_DISCORD_CLIENT_ID=CLIENT_ID,
                WEB_DISCORD_CLIENT_SECRET="shhh",
                WEB_SESSION_SECRET="clef",
                WEB_BASE_URL="https://prix.example",
                WEB_ADMIN_ENABLED=True,
                WEB_REQUIRE_AUTH=True,
            )
        )
    assert "WEB_ADMIN_DISCORD_IDS" in str(raised.value)


def test_sans_les_ecrans_la_liste_vide_ne_bloque_pas_le_demarrage(db, tmp_path):
    """A read-only public host has nothing to protect with an allowlist.

    This is the shape of any host serving a copy of the database — fly.io was
    one until 2026-09-01 — and it must keep booting: the refusal is about
    screens that are mounted, not about the setting being unset.
    """
    app = create_app(
        SimpleNamespace(
            HISTORY_DB_PATH=db,
            SETS_REGISTRY_PATH=None,
            WEB_DISCORD_CLIENT_ID=CLIENT_ID,
            WEB_DISCORD_CLIENT_SECRET="shhh",
            WEB_SESSION_SECRET="clef",
            WEB_BASE_URL="https://prix.example",
            WEB_ADMIN_ENABLED=False,
            WEB_REQUIRE_AUTH=True,
        )
    )
    assert app.state.admin_enabled is False


def test_la_liste_vide_ne_bloque_pas_la_boite_en_lan(db, tmp_path):
    """No ``WEB_REQUIRE_AUTH`` ⇒ no refusal. The box has always worked this way."""
    app = build(db, tmp_path, WEB_ADMIN_ENABLED=True)
    assert app.state.admin_enabled is True


def test_serveur_par_defaut_si_la_variable_est_vide():
    """An empty env var must not read as "any server"."""
    settings = auth.from_config(SimpleNamespace(WEB_DISCORD_GUILD_ID=""))
    assert settings.guild_id == auth.GUILD_ID == GUILD
