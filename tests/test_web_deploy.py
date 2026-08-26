"""What the fly.io deployment changes about the app, and the file that says so.

Two settings and one file, all of them cheap to get wrong in a way nothing
notices for a while:

* ``WEB_ADMIN_ENABLED=0`` — the review router is not mounted. On fly.io the
  database is a *mirror* the box overwrites hourly, so a correction written
  there is destroyed by the next sync and ``state/history.db`` on the box holds
  the only copy of the curation. This is the one setting whose failure mode is
  silent data loss, so it is tested from both ends: the routes are gone, *and*
  no page offers a link to them.
* ``HISTORY_DB_PATH`` — the volume's path. ``web/app.py::_database_path`` has
  always honoured it; what was missing was ``config.py`` reading it from the
  environment, which is what makes the deployment possible at all.
* ``fly.toml`` — asserted against, because two of its lines are load-bearing
  (``WEB_REQUIRE_AUTH=1`` and ``WEB_ADMIN_ENABLED=0``) and a silent edit to
  either turns a private read-only site into a public writable one.
"""

from __future__ import annotations

import re
import tomllib
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from scraper import history
from web.app import create_app

PROJECT = Path(__file__).resolve().parent.parent
FLY_TOML = PROJECT / "fly.toml"
DOCKERFILE = PROJECT / "Dockerfile"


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


def test_la_configuration_fly_complete(db, tmp_path):
    """Gate on, admin off, signed in — the combination fly.io actually runs.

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
    """The one line the fly.io volume needs, and it is in ``config.py``.

    ``_database_path`` already preferred an explicit path over ``STATE_DIR``;
    without this setting there was no way to give it one from outside.
    """
    import importlib

    import config as config_module

    monkeypatch.setenv("HISTORY_DB_PATH", "/data/history.db")
    reloaded = importlib.reload(config_module)
    try:
        assert str(reloaded.HISTORY_DB_PATH) == "/data/history.db"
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
    for name in ("WEB_ADMIN_ENABLED", "HISTORY_DB_PATH"):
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

    This is the one flag whose failure mode is silent data loss: mounted on the
    fly.io mirror, every correction a curator makes is destroyed by the next
    hourly sync with no error anywhere. A typo — or an empty
    ``WEB_ADMIN_ENABLED=`` in an env file — must therefore leave the screens
    closed. Written as a denylist of off-values, every one of these opened them.
    """
    assert reload_config(monkeypatch, WEB_ADMIN_ENABLED=value).WEB_ADMIN_ENABLED is False


# --- the deployment files ----------------------------------------------------


def test_fly_toml_garde_les_deux_lignes_qui_protegent(db):
    """The two settings whose loss is invisible until it matters.

    ``WEB_REQUIRE_AUTH`` off ⇒ a deploy that lost its secrets serves the whole
    price history to anyone who finds the URL. ``WEB_ADMIN_ENABLED`` on ⇒ every
    correction made there is destroyed by the next database sync. Neither
    failure raises anything anywhere, which is why they are asserted in a test
    rather than trusted to review.
    """
    fly = tomllib.loads(FLY_TOML.read_text())
    env = fly["env"]
    assert env["WEB_REQUIRE_AUTH"] == "1"
    assert env["WEB_ADMIN_ENABLED"] == "0"
    assert env["HISTORY_DB_PATH"] == "/data/history.db"
    assert env["WEB_BASE_URL"].startswith("https://")


def test_fly_toml_ne_contient_aucun_secret():
    """Secrets go in with ``flyctl secrets set``; this file is committed.

    Asserted against the parsed ``[env]`` table and not against the text: the
    file *names* the secrets in a comment, on purpose, to say where they go
    instead — and a test that cannot tell an explanation from an assignment is
    a test that punishes the documentation.
    """
    env = tomllib.loads(FLY_TOML.read_text())["env"]
    for interdit in (
        "WEB_SESSION_SECRET",
        "WEB_DISCORD_CLIENT_SECRET",
        "WEB_DISCORD_CLIENT_ID",
        "DISCORD_BOT_TOKEN",
        "DISCORD_WEBHOOK",
    ):
        assert interdit not in env, interdit


def test_fly_toml_monte_le_volume_ou_la_base_est_attendue():
    """The mount point and the database path have to agree, or the site is empty."""
    fly = tomllib.loads(FLY_TOML.read_text())
    destination = fly["mounts"]["destination"]
    assert fly["env"]["HISTORY_DB_PATH"].startswith(destination + "/")


def test_fly_toml_verifie_la_sante_sur_une_route_ouverte():
    """The health check must hit a path the gate lets through unauthenticated."""
    from web import auth

    fly = tomllib.loads(FLY_TOML.read_text())
    checks = fly["http_service"]["checks"]
    assert [c["path"] for c in checks] == [auth.HEALTH_PATH]


def test_fly_toml_expose_le_port_que_le_conteneur_ecoute():
    fly = tomllib.loads(FLY_TOML.read_text())
    port = fly["http_service"]["internal_port"]
    assert f"--port\", \"{port}\"" in DOCKERFILE.read_text()


def test_le_conteneur_n_embarque_ni_etat_ni_secret():
    """`COPY . .` would ship state/history.db and .env into a public image."""
    # Directives only. The file explains *why* it is not `COPY . .`, and a
    # substring search over the prose reads that explanation as the mistake.
    directives = [
        line for line in DOCKERFILE.read_text().splitlines()
        if line.strip() and not line.lstrip().startswith("#")
    ]
    text = "\n".join(directives)
    assert "COPY . ." not in text
    copied = set(re.findall(r"^COPY (\S+)", text, re.MULTILINE))
    assert copied == {"requirements.txt", "config.py", "scraper/", "web/", "data/"}


def test_dockerignore_exclut_l_etat_et_les_secrets():
    ignored = (PROJECT / ".dockerignore").read_text().splitlines()
    for entree in (".env", "state/", "logs/", "watchlist.json"):
        assert entree in ignored, entree
