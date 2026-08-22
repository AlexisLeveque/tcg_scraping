"""Who is allowed to change something. Today: whoever can reach the port.

The site is served on the box, on the LAN, behind the same door as everything
else here — so there is no login, no session and no password, and inventing one
now would be security theatre with a cost. What there *is* is a single seam:
every route that writes hangs off :func:`admin_guard`, declared once on the
admin router, so the day this moves to fly.io (Phase 6) "add Discord OAuth" is a
change to this file and to nothing else.

That is only true if the seam is real, which is why the guard returns an
:class:`Admin` rather than ``None``: the shape of what an authenticated caller
looks like exists from the start, and a route that later needs to record *who*
made a correction asks for it the ordinary way
(``admin: Admin = Depends(admin_guard)``) instead of the signature having to
change everywhere at once. ``tests/test_web_admin.py`` overrides this dependency
with one that refuses, and asserts that every admin route then answers 401 —
which is what makes this a seam and not a comment promising one.

**Deliberately not a middleware.** A middleware matching on path prefixes is a
second place the answer to "is /admin protected?" lives, and it is the place
that silently stops matching when a route moves. A router-level dependency
cannot be forgotten by a new route: the route is *on* the router or it is not an
admin route at all.
"""

from __future__ import annotations

from typing import NamedTuple


class Admin(NamedTuple):
    """The caller, as far as the admin screens are concerned.

    ``source`` says how they were let in — ``"lan"`` is "the network is the
    authentication", the honest description of today's arrangement. A future
    OAuth guard returns ``Admin(name=<discord handle>, source="discord")`` and
    nothing downstream changes shape.
    """

    name: str
    source: str


#: The identity every caller gets while the app is LAN-only. A constant rather
#: than a fresh instance per request: it carries no request state, and one
#: shared value makes it obvious in a log or a template that nobody has actually
#: been identified.
LOCAL = Admin(name="local", source="lan")


def admin_guard() -> Admin:
    """Authorise a request to the admin screens. A no-op, on purpose.

    Raise :class:`fastapi.HTTPException` here to refuse — that is the entire
    contract, and the tests exercise it by overriding this callable with one
    that does.
    """
    return LOCAL
