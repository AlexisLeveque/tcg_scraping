"""Pokecop scraper — Amazon "request an invitation" links only, site-wide.

``pokecop.com`` is a French Pokémon aggregator, not a retailer: for each named
product in a set it lists 1-2 affiliate links out to real retailers (Cardmarket,
Amazon), each tagged with its own availability state. This scraper is scoped —
by explicit request — to only the Amazon links whose availability is
``"invitation"`` (Amazon's invite-only "request an invitation" purchase flow
used for high-demand launches). Plain Amazon links and every Cardmarket link
are ignored. This is the one legitimate case of a plugin filtering by more than
``filters.is_target``: it excludes a *link class* the core has no concept of
(this scraper yields one ``Product`` per link, not per physical item), the
same shape as ``sites/japondemande.py`` dropping single cards.

Every set has its own ``/liens/<slug>`` page, but all of them — and the
``/liens`` index itself — embed the same site-wide ``invitations`` index:
games → series → items → suppliers, i.e. every product on the site. The index
page's payload carries that and nothing else, so one request covers the whole
site (verified 2026-09-27: 10 series, 45 invitations, identical to the per-set
pages). ``/liens`` is used rather than a set page because a set page can be
retired; the index cannot without the feature going with it.

The page data ships as a Nuxt 3 SSR "devalue"-encoded JSON payload at a static
sibling path (``<page>/_payload.json``) rather than plain nested JSON: every
value is hoisted into its own flat-array slot and referenced elsewhere by
integer index (handles shared references/cycles that plain JSON can't). See
``specs/pokecop.md`` for the format and the worked example.
"""

from __future__ import annotations

import logging
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register

logger = logging.getLogger(__name__)

# Both long forms Amazon links take; an amzn.to short link carries no ASIN.
ASIN_RE = re.compile(r"/(?:dp|gp/product)/([A-Za-z0-9]{10})(?![A-Za-z0-9])")
SET_CODE_RE = re.compile(r"[A-Z]{2,4}\d{1,2}(?:\.\d)?")

# The only wrapper tag observed in this payload is ShallowReactive; Reactive/
# Ref/ShallowRef are unwrapped the same way (single referenced index) in case a
# future payload uses them, even though nothing here requires it.
_UNWRAP_TAGS = {"ShallowReactive", "Reactive", "Ref", "ShallowRef"}

# devalue encodes the values JSON cannot hold as negative "indices": undefined,
# an array hole, NaN, ±Infinity and -0. One `undefined` field anywhere is
# routine in a Nuxt payload, so these must resolve rather than raise — raising
# would fail the site on every run.
_SPECIAL = {
    -1: None,
    -2: None,
    -3: float("nan"),
    -4: float("inf"),
    -5: float("-inf"),
    -6: -0.0,
}


class PayloadFormatError(ValueError):
    """The Nuxt payload isn't shaped the way this scraper expects."""


def _resolve_devalue(data: list):
    """Resolve a Nuxt devalue-encoded payload (flat array of indexed values).

    ``data`` must be a non-empty list whose slot 0 is the root value; every
    dict/list value elsewhere in the payload holds *indices* into ``data``
    rather than literal values, except for the string that tags a reactivity
    wrapper (``["ShallowReactive", <index>]``). Raises ``PayloadFormatError``
    on a shape this resolver can't make sense of, rather than silently
    returning something that then fails deep inside dict lookups.
    """
    if not isinstance(data, list) or not data:
        raise PayloadFormatError("expected a non-empty devalue array")

    def resolve(idx):
        if isinstance(idx, int) and idx in _SPECIAL:
            return _SPECIAL[idx]
        if not isinstance(idx, int) or not (0 <= idx < len(data)):
            raise PayloadFormatError(f"index {idx!r} out of range")
        return resolve_val(data[idx])

    def resolve_val(v):
        if isinstance(v, dict):
            return {k: resolve(val) for k, val in v.items()}
        if isinstance(v, list):
            if v and isinstance(v[0], str) and v[0] in _UNWRAP_TAGS:
                return resolve(v[1])
            return [resolve(x) for x in v]
        return v

    return resolve(0)


def _series(root) -> list[tuple[str, dict]]:
    """Every ``(game, series)`` pair of the site-wide index, or raise."""
    try:
        games = root["data"]["invitations"]["games"]
    except (KeyError, TypeError) as exc:
        raise PayloadFormatError("resolved payload has no data.invitations.games") from exc
    if not isinstance(games, list):
        raise PayloadFormatError("data.invitations.games is not a list")
    pairs = [
        (game.get("game") or "", series)
        for game in games
        if isinstance(game, dict)
        for series in game.get("series") or []
        if isinstance(series, dict)
    ]
    # The site always lists its sets' products, whatever their links say; no
    # item at all is a broken payload, and yielding nothing would mark every
    # open invitation closed (absence_means_unavailable).
    if not any(s.get("items") for _, s in pairs):
        raise PayloadFormatError("invitations index lists no items")
    return pairs


@register
class Pokecop(BaseScraper):
    name = "pokecop"
    base_url = "https://pokecop.com"
    # An invitation that closes (its Amazon link turns into a plain "link", or
    # is removed) simply stops being yielded. Carried verbatim, its PREORDER
    # snapshot would make a later re-opening diff equal and alert nothing —
    # and invitation windows do re-open. Absence is therefore the "closed"
    # signal: marked OUT_OF_STOCK, the re-opening fires PREORDER_OPEN. Safe
    # because fetch() reads the whole site in one request and raises on any
    # malformed or empty payload rather than yielding a partial list.
    absence_means_unavailable = True
    # "No invitation open right now" is real content, not a broken fetch:
    # fetch() raises on an empty or malformed index, and yields nothing only
    # when every listed supplier is a plain link. That empty run is exactly
    # what marks the last open invitations closed (above), so the runner's
    # empty-catalogue guard must not swallow it.
    empty_catalogue_ok = True
    # Not a shop: these are links to Amazon's product, so they stay off the
    # price website and out of its review queue.
    record_history = False

    _PAYLOAD_URL = "https://pokecop.com/liens/_payload.json"

    def fetch(self) -> Iterable[Product]:
        root = _resolve_devalue(self.get_json(self._PAYLOAD_URL))
        for game, series in _series(root):
            for item in series.get("items") or []:
                for supplier in item.get("suppliers") or []:
                    product = self._parse_supplier(game, series, item, supplier)
                    if product is not None:
                        yield product

    @staticmethod
    def _parse_supplier(game: str, series: dict, item: dict, supplier: dict) -> Product | None:
        if supplier.get("name") != "Amazon" or supplier.get("availability") != "invitation":
            return None
        url = supplier.get("url") or ""
        m = ASIN_RE.search(url)
        if not m:
            # No derivable stable id — skip rather than emit junk, but say so:
            # with absence_means_unavailable a skipped invitation would
            # otherwise just read as closed, and nothing would show it.
            logger.warning(
                "[pokecop] invitation without an ASIN skipped: %r (%s)",
                item.get("name"), url,
            )
            return None

        series_name = series.get("name") or ""
        # Item names are per-set ("Bundle 6 boosters" exists in several sets),
        # so the set name leads; the set code is appended for classify.
        name = " — ".join(part for part in (series_name, item.get("name") or "") if part)
        code = series.get("setCode") or ""
        # Only a real expansion code: pokecop fills the field with placeholders
        # for the sets outside an expansion ("30TH", "ME--").
        if SET_CODE_RE.fullmatch(code):
            name = f"{name} [{code}]"
        return Product(
            id=m.group(1).upper(),
            name=name,
            url=url,
            # Carries the game ("Pokemon" as pokecop spells it) so detect_game
            # and filters.is_target match: item names never say it.
            category=f"{game} {series_name}".strip(),
            # No price: item["price"] is pokecop's own reference/RRP figure, not
            # Amazon's (which shows none on an invitation-only listing). Carried
            # as the price, pokecop editing it would alert as an Amazon price
            # drop, and the deal line would judge a price nobody is charging.
            price=None,
            release=series.get("releaseDate"),
            # An Amazon "request an invitation" listing is not, strictly,
            # orderable (per ADDING_A_SITE.md it would map to COMING_SOON). It
            # is deliberately mapped to PREORDER instead:
            # config.NOTIFY_ONLY_ORDERABLE drops every COMING_SOON event before
            # any notifier runs, which would silently suppress the alert this
            # dedicated channel exists to send. Requesting the invitation *is*
            # the actionable state, the way an open pre-order is before the
            # item ships.
            availability=Availability.PREORDER,
            image_url=item.get("image"),
        )
