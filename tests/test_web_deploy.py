"""What a host serving a *copy* of the database changes about the app.

Two settings, both cheap to get wrong in a way nothing notices for a while:

* ``WEB_ADMIN_ENABLED=0`` — the review router is not mounted. A correction
  written against a copy is destroyed the next time that copy is refreshed, and
  ``state/history.db`` on the box holds the only copy of the curation. This is
  the one setting whose failure mode is silent data loss, so it is tested from
  both ends: the routes are gone, *and* no page offers a link to them.
* ``HISTORY_DB_PATH`` — where that copy sits. ``web/app.py::_database_path`` has
  always honoured it; what was missing was ``config.py`` reading it from the
  environment, which is what makes such a host possible at all.

**No deployment sets either today.** fly.io did, over a mirror the box rebuilt
nightly, and it was retired on 2026-09-01 when the box became the public host
itself (``docs/web.md`` → *Hosting it on the public internet*). The settings
stay, and so does this file: what they protect against is the only silent data
loss in the project, and ``WEB_ADMIN_ENABLED`` is also what keeps 403 and 404 on
``/admin`` answering two different questions.
"""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from scraper import history
from web.app import create_app


@pytest.fixture()
def db(tmp_path):
    path = tmp_path / "history.db"
    history.connect(path).close()
    return path


def app_with(db, **overrides):
    return create_app(
        SimpleNamespace(HISTORY_DB_PATH=db, SETS_REGISTRY_PATH=None, **overrides)
    )


# --- the admin switch --------------------------------------------------------


def test_admin_est_monte_par_defaut(db):
    """Unset means on: the box is the deployment this app was written for."""
    client = TestClient(app_with(db), raise_server_exceptions=False)
    assert client.get("/admin/verifier").status_code == 200


def test_admin_desactive_repond_404(db):
    """Not mounted, so a 404 — the honest answer, since here they do not exist.

    A 403 would say "you may not", which invites someone to go looking for a
    credential that would not help: the screens are absent, not guarded.
    """
    client = TestClient(app_with(db, WEB_ADMIN_ENABLED=False), raise_server_exceptions=False)
    for path in (
        "/admin/verifier",
        "/admin/sets",
        "/admin/lignes",
        "/admin/fusion",
    ):
        assert client.get(path).status_code == 404, path


def test_aucune_ecriture_ne_subsiste_quand_admin_est_desactive(db):
    """The POSTs go too, not just the pages that show their forms."""
    client = TestClient(app_with(db, WEB_ADMIN_ENABLED=False), raise_server_exceptions=False)
    response = client.post(
        "/admin/produit/1", data={"set_code": "", "type": "", "langue": ""}
    )
    assert response.status_code == 404


def test_la_navigation_ne_propose_pas_de_liens_morts(db):
    """Three links to a 404 in the header is what the flag has to prevent too.

    Tested because the router and the template are two separate places, and the
    version of this that only unmounted the router left the nav pointing at it.
    """
    ouvert = TestClient(app_with(db), raise_server_exceptions=False).get("/").text
    assert "/admin/verifier" in ouvert

    ferme = TestClient(
        app_with(db, WEB_ADMIN_ENABLED=False), raise_server_exceptions=False
    ).get("/").text
    assert "/admin/" not in ferme


def test_boutiques_ne_propose_pas_de_liens_morts(db):
    """``/boutiques`` links into the review queue and the merge screen in prose."""
    page = TestClient(
        app_with(db, WEB_ADMIN_ENABLED=False), raise_server_exceptions=False
    ).get("/boutiques")
    assert page.status_code == 200
    assert "/admin/" not in page.text
    # The sentences still read — the links became plain words, not blanks.
    assert "relecture" in page.text
    assert "fusion" in page.text


def test_un_hote_en_lecture_seule_complet(db, tmp_path):
    """Gate on, admin off, signed in — the combination such a host runs.

    The two settings are independent and their interaction is the one worth
    asserting: an *anonymous* ``/admin`` request is a 303 whichever way the flag
    is set, because the gate answers before routing does. Only an authenticated
    caller can see the difference, and 404 is what they must get — on that host
    the screens do not exist, so there is no credential to go looking for.

    The fake Discord comes from ``tests/test_web_auth.py`` rather than being
    written again here: a second stub of the same seam is a second thing to keep
    in step with the real class.
    """
    from tests.test_web_auth import CLIENT_ID, GUILD, FakeOAuth, connecte

    app = create_app(
        SimpleNamespace(
            HISTORY_DB_PATH=db,
            SETS_REGISTRY_PATH=None,
            WEB_ADMIN_ENABLED=False,
            WEB_DISCORD_CLIENT_ID=CLIENT_ID,
            WEB_DISCORD_CLIENT_SECRET="shhh",
            WEB_DISCORD_GUILD_ID=GUILD,
            WEB_SESSION_SECRET="clef-de-test-stable",
            WEB_BASE_URL="https://prix.example",
            WEB_REQUIRE_AUTH=True,
        )
    )
    app.state.oauth = FakeOAuth()
    client = TestClient(
        app,
        base_url="https://testserver",
        follow_redirects=False,
        raise_server_exceptions=False,
    )
    # Anonymous: the gate, not the missing router.
    assert client.get("/admin/verifier").status_code == 303
    assert connecte(client).status_code == 303
    # Signed in: the pages are there, the review screens are not.
    assert client.get("/").status_code == 200
    assert client.get("/boutiques").status_code == 200
    assert client.get("/admin/verifier").status_code == 404
    assert client.post("/admin/produit/1", data={}).status_code == 404


# --- the database path -------------------------------------------------------


def test_history_db_path_est_lu_dans_l_environnement(monkeypatch):
    """The one line that makes an out-of-tree database reachable at all.

    ``_database_path`` already preferred an explicit path over ``STATE_DIR``;
    without this setting there was no way to give it one from outside.
    """
    import importlib

    import config as config_module

    monkeypatch.setenv("HISTORY_DB_PATH", "/srv/copie/history.db")
    reloaded = importlib.reload(config_module)
    try:
        assert str(reloaded.HISTORY_DB_PATH) == "/srv/copie/history.db"
    finally:
        monkeypatch.delenv("HISTORY_DB_PATH")
        importlib.reload(config_module)


def reload_config(monkeypatch, **env):
    """Reload ``config`` under a chosen environment, then put it back.

    ``config.py`` calls ``load_dotenv`` at import, so without neutering it these
    assertions would be decided by whatever `.env` the machine happens to have —
    a developer whose own file carries `WEB_ADMIN_ENABLED=0` would get a red
    test about code that is fine. The environment this builds is the whole
    input, and nothing else reaches it.
    """
    import importlib

    import dotenv

    import config as config_module

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: False)
    for name in ("WEB_ADMIN_ENABLED", "HISTORY_DB_PATH", "WEB_ADMIN_DISCORD_IDS"):
        monkeypatch.delenv(name, raising=False)
    for name, value in env.items():
        monkeypatch.setenv(name, value)
    return importlib.reload(config_module)


@pytest.fixture(autouse=True)
def _config_restauree():
    """Whatever a test did to ``config``, the next one sees the real module."""
    yield
    import importlib

    import config as config_module

    importlib.reload(config_module)


@pytest.mark.parametrize("value", ["0", "false", "no", "off", "OFF"])
def test_web_admin_enabled_se_desactive(monkeypatch, value):
    assert reload_config(monkeypatch, WEB_ADMIN_ENABLED=value).WEB_ADMIN_ENABLED is False


@pytest.mark.parametrize("value", ["1", "true", "yes", "on", "ON", " on "])
def test_web_admin_enabled_s_active(monkeypatch, value):
    assert reload_config(monkeypatch, WEB_ADMIN_ENABLED=value).WEB_ADMIN_ENABLED is True


def test_web_admin_enabled_par_defaut(monkeypatch):
    """Unset is on: the box is the deployment this was written for."""
    assert reload_config(monkeypatch).WEB_ADMIN_ENABLED is True


@pytest.mark.parametrize("value", ["", "   ", "0ff", "disabled", "oui", "2"])
def test_une_valeur_inconnue_ferme_les_ecrans(monkeypatch, value):
    """An allowlist, not a denylist, and this is why.

    This is the one flag whose failure mode is silent data loss: mounted on a
    host reading a copy, every correction a curator makes is destroyed the next
    time that copy is refreshed, with no error anywhere. A typo — or an empty
    ``WEB_ADMIN_ENABLED=`` in an env file — must therefore leave the screens
    closed. Written as a denylist of off-values, every one of these opened them.
    """
    assert reload_config(monkeypatch, WEB_ADMIN_ENABLED=value).WEB_ADMIN_ENABLED is False


@pytest.mark.parametrize(
    "brut, attendu",
    [
        ("42", ("42",)),
        ("42,7", ("42", "7")),
        (" 42 , 7 ", ("42", "7")),
        ("42,,7,", ("42", "7")),
        ("", ()),
        ("   ", ()),
        (",", ()),
    ],
)
def test_web_admin_discord_ids_se_lit(monkeypatch, brut, attendu):
    """Whitespace and stray commas are what a hand-edited .env actually contains."""
    assert reload_config(
        monkeypatch, WEB_ADMIN_DISCORD_IDS=brut
    ).WEB_ADMIN_DISCORD_IDS == attendu


def test_web_admin_discord_ids_par_defaut_est_vide(monkeypatch):
    """Unset = every member may write, which is the box on the LAN.

    Safe there and wrong in public, which is why the refusal to start lives in
    ``web.auth.install`` next to ``WEB_REQUIRE_AUTH`` rather than in a default
    here: only the deployment knows which of the two it is.
    """
    assert reload_config(monkeypatch).WEB_ADMIN_DISCORD_IDS == ()
