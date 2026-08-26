"""The read-only price-insight website over ``state/history.db``.

The scraper fleet exists to *alert*; this package exists to *look back*. It
reads the database :mod:`scraper.history` writes and never writes a byte of its
own — see :mod:`web.db` for why that is enforced at the connection, not by
convention.
"""

#: Everything under here is a machine endpoint and answers in JSON, error
#: bodies included. ``docs/web.md`` documents
#: ``GET /api/p/{id}/historique.json`` as a public route, so a consumer calling
#: ``.json()`` on it must never be handed the site's 404 page instead: the
#: route itself already answers ``{"erreur": "introuvable"}`` for an id it
#: cannot find, and an app-wide handler that rendered HTML for the *same*
#: mistake spelled differently (``/api/p/abc/…``) made the endpoint's content
#: type depend on which kind of wrong the id was.
#:
#: It lives in the package root rather than in :mod:`web.app` because there are
#: now **two** modules that have to agree on it — the error handlers in
#: :mod:`web.app` and the authentication gate's 401 in :mod:`web.auth`, which
#: cannot import ``app`` (``app`` imports *it*). Two copies would drift the
#: first time this is versioned to ``/api/v1/``, and the drift's symptom is
#: precisely the bug the constant exists to prevent: an anonymous ``/api/v1/…``
#: request answered with an HTML login page.
API_PREFIX = "/api/"
