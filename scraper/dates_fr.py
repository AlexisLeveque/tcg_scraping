"""Shared French release-date parsing.

Several Shopify sites publish a release date in free text inside ``body_html``
("Date de sortie: 22 Mai 2026"), and each scraper needs the same question
answered: *is that date still ahead of today?* — which is what separates a
pre-order (``PREORDER``/``COMING_SOON``) from an ordinary in-stock/sold-out
item. Keep that parse here once so a new site can't ship a subtly different
copy of it.

What is **not** shared: the regex that finds the date in a site's markup. That
pattern is site-specific (each store words and wraps the label differently), so
each scraper keeps its own ``RELEASE_RE`` and passes the *extracted* date string
to :func:`is_future`.

Two date shapes are understood, both requiring an explicit year:

- ``DD/MM/YYYY`` — ``-``/``.`` separators and a 2-digit year also accepted
- ``DD <mois français> YYYY`` — accent-insensitive via ``normalize``; the
  ordinal first of the month ("1er août 2025") is accepted too

Anything else (a bare "Month YYYY" with no day, markup that split the date
across tags) degrades to "not future" rather than raising, so a scraper falls
back to the plain IN_STOCK/OUT_OF_STOCK branch instead of crashing the run.

A day-less date is deliberately not guessed at: see ``sites/vegastore.py``,
which keeps its own bare-month parse because assuming the current year there
needs a no-rollover policy that would be wrong for these sites.
"""

from __future__ import annotations

import re
from datetime import date

from .filters import normalize

MONTHS_FR = {
    "janvier": 1, "fevrier": 2, "mars": 3, "avril": 4, "mai": 5,
    "juin": 6, "juillet": 7, "aout": 8, "septembre": 9,
    "octobre": 10, "novembre": 11, "decembre": 12,
}

# The two shapes `is_future` can parse. Sites embed these in their own
# label-anchored RELEASE_RE; exported so a scraper's pattern stays consistent
# with what this module can actually parse.
NUMERIC_DATE_RE = re.compile(r"^(\d{1,2})[/\-.](\d{1,2})[/\-.](\d{2,4})$")
# The optional "er" is the French ordinal for the 1st of the month, the one day
# that is never written as a bare number ("1er août 2025", never "1 août").
# Without it the whole date fails to parse and a genuine future release reads as
# past — and the 1st comes round every month.
FRENCH_DATE_RE = re.compile(r"^(\d{1,2})(?:er)?\s+([a-zà-ÿ]+)\s+(\d{4})$", re.I)


def today() -> date:
    """Indirection so tests can freeze "now" (monkeypatch this name)."""
    return date.today()


def is_future(release: str) -> bool:
    """True if ``release`` parses to a date strictly after today.

    ``release`` is the date string a site's ``RELEASE_RE`` captured. Returns
    ``False`` for anything unparseable or impossible (e.g. "31 juin 2026")
    rather than raising.
    """
    release = release.strip()

    m = NUMERIC_DATE_RE.match(release)
    if m:
        day, month, year = int(m.group(1)), int(m.group(2)), int(m.group(3))
        if year < 100:
            year += 2000
    else:
        m = FRENCH_DATE_RE.match(release)
        if not m:
            return False
        day = int(m.group(1))
        month = MONTHS_FR.get(normalize(m.group(2)))
        if month is None:
            return False
        year = int(m.group(3))

    try:
        return date(year, month, day) > today()
    except ValueError:  # e.g. "31 juin 2026"
        return False
