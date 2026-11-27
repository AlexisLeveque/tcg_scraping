"""``python -m web`` must let the app's INFO lines out.

Until 2026-11-28 nothing configured the root logger, so every ``logger.info`` in
``web/`` — each ``connexion de <handle> (<id>)`` among them — was dropped, and
the number of people who had signed in could not be known.
"""

from __future__ import annotations

import logging

import pytest

import web.__main__ as entry


@pytest.fixture()
def bare_root():
    """Undo whatever the test adds to the root logger."""
    root = logging.getLogger()
    saved_handlers, saved_level = root.handlers[:], root.level
    saved = {n: logging.getLogger(n).level for n in entry.APP_LOGGERS}
    yield root
    root.handlers = saved_handlers
    root.setLevel(saved_level)
    for name, level in saved.items():
        logging.getLogger(name).setLevel(level)


def ours(root):
    return [h for h in root.handlers if getattr(h, "_prix_tcg", False)]


def test_main_envoie_les_connexions_sur_stderr(bare_root, monkeypatch, capsys):
    calls = []
    monkeypatch.setattr(entry, "create_app", lambda config: "app")
    monkeypatch.setattr(entry.uvicorn, "run", lambda app, **kw: calls.append(kw))

    assert entry.main(["--host", "127.0.0.1"]) == 0
    logging.getLogger("web.auth").info("connexion de %s (%s)", "quelqu_un", "123")

    assert calls and calls[0]["log_level"] == "info"
    assert "INFO web.auth: connexion de quelqu_un (123)" in capsys.readouterr().err


def test_configure_logging_est_idempotent(bare_root):
    entry.configure_logging("info")
    entry.configure_logging("info")
    assert len(ours(bare_root)) == 1


def test_le_niveau_suit_log_level(bare_root):
    entry.configure_logging("warning")
    assert not logging.getLogger("web.auth").isEnabledFor(logging.INFO)


def test_les_bibliotheques_restent_a_warning(bare_root):
    entry.configure_logging("debug")
    assert logging.getLogger("web.auth").isEnabledFor(logging.DEBUG)
    assert not logging.getLogger("httpx").isEnabledFor(logging.INFO)
    assert not logging.getLogger("multipart").isEnabledFor(logging.DEBUG)
