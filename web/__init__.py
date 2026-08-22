"""The read-only price-insight website over ``state/history.db``.

The scraper fleet exists to *alert*; this package exists to *look back*. It
reads the database :mod:`scraper.history` writes and never writes a byte of its
own — see :mod:`web.db` for why that is enforced at the connection, not by
convention.
"""
