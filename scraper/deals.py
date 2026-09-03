"""Good-deal detection: price per booster + a great-deal flag.

For sealed multi-pack products (displays, boîtes de boosters, cartons, duo/tri-packs)
the useful signal is the **price per booster**, not the sticker price. This module works
out how many boosters an item holds, divides the price by that count, and flags items
whose per-booster price is below a (per-currency) threshold as great deals.

Everything here is pure and offline-testable: no HTTP, no state, no config import.
Config values (thresholds, the pack-default table) are passed in by the runner, mirroring
how :func:`scraper.filters.is_target` takes its keyword lists as arguments.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from functools import lru_cache

from .filters import normalize
from .models import Product

# Numeric pack-count patterns, matched against accent-stripped, lowercased text.
#
# The count must be a *standalone* number, so the leading ``(?<![a-z0-9])`` rejects
# digits glued to a preceding word — which is what set codes look like. Without it,
# "OP09 booster" scores 9 boosters and "EB12" scores 12 (the type often arrives via
# the appended ``category``, making "eb12 booster" adjacent), dividing a single
# ~€5 booster's price by the set number and firing a false great-deal flag.
# The optional ``x?`` keeps the real multiplier notation working ("x4boosters",
# "x 30 boosters"), which appears in several sites' names; a set code ending in a
# letter before the digits still can't sneak through, since the ``x`` itself must
# also sit at a boundary.
# The hyphen is in the lookbehind for the same reason the digits are: shops that
# write set codes hyphenated (cardframes' "OP-18", "EB-05") otherwise have the
# set number read as the pack count, which is the set-code-as-count failure
# reaching the same place by a different road. Measured over the 11,758-title
# live corpus the guard changes no existing count at all, and on cardframes it
# turns "OP-18 Booster Display - 24 Booster" from 18 boosters (6.66 EUR each)
# into 24 (5.00) - which crosses GREAT_DEAL_THRESHOLD, so the bug was also
# suppressing a genuine great deal, not only inventing false ones.
_BOOSTERS_RE = re.compile(r"(?<![a-z0-9-])x?\s*(\d+)\s*boosters?")  # "24 boosters", "x4 boosters"
_BOXES_RE = re.compile(r"(?<![a-z0-9])x?\s*(\d+)\s*boites?")       # "12 boites" (a carton of boxes)

# Word tokens that encode a count directly in the name. Order: most specific first.
# Values are the booster count they imply. (No "single" token: it yields count 1,
# which never produces a deal, and the bare word matches set names like "Single
# Strike" — pure downside. A literal "1 booster" is still caught by _BOOSTERS_RE.)
_WORD_COUNTS: list[tuple[tuple[str, ...], int]] = [
    (("tripack", "tri-pack", "tri pack"), 3),
    (("duopack", "duo-pack", "duo pack"), 2),
]


@lru_cache(maxsize=None)
def _keyword_pattern(keyword: str) -> re.Pattern[str]:
    """Compile a pack-default keyword into a word-boundary matcher.

    Anchors the match at a word boundary (leading ``\\b``) so a short keyword
    like "tin" matches "tin"/"tins" but not set names that merely contain it
    ("destined", "platinum"); the trailing side stays open so plurals/suffixes
    still match ("display" -> "displays"). Between the tokens of a multi-word
    keyword, any run of non-word characters is accepted, so "mini tin" matches
    "mini tin", "mini-tin" and "mini  tin" alike — this keeps the "mini tin"
    (2) rule winning over "tin" (4) no matter how a site punctuates the name.
    """
    tokens = normalize(keyword).split()
    return re.compile(r"\b" + r"\W+".join(re.escape(t) for t in tokens))


@dataclass
class DealInfo:
    """Derived per-booster pricing for a product (never persisted to state)."""

    price_per_pack: float
    currency: str          # "EUR" | "CHF" | "USD"
    pack_count: int        # >= 2 (single-pack items yield no DealInfo)
    estimated: bool        # True when the count came from the type-default table
    is_great_deal: bool
    # True when the per-booster price fell *below* the currency floor — "too good
    # to be true", i.e. an over-derived pack count or bad price data. Such an item
    # is neither flagged 🔥 (is_great_deal stays False) nor routed to a curated
    # deal channel (see is_implausible_deal + scraper.cli).
    implausible: bool = False


def parse_price(raw: str | None) -> tuple[float, str] | None:
    """Parse a raw price string into ``(amount, currency)`` or ``None``.

    Handles every format the sites emit: ``"149,90 €"``, ``"1 799,00 €"``,
    ``"179.99 €"`` (Shopify sites append ``" €"``), ``"120.00 CHF"`` and
    ``"114.99 USD"`` / ``"$114.99"`` (US import stores). Returns ``None`` when
    there is no usable price (``None``, empty, or ``"0,00 €"``).
    """
    if not raw:
        return None

    low = raw.lower()
    if "chf" in low:
        currency = "CHF"
    elif "usd" in low or "$" in low:
        currency = "USD"
    else:
        currency = "EUR"

    # Strip everything except digits and the separators, then remove thousands
    # separators. Python's Unicode ``\s`` covers plain / NBSP / thin spaces.
    num = re.sub(r"[^\d.,\s]", "", raw)
    num = re.sub(r"\s", "", num)
    if not num:
        return None

    if "," in num and "." in num:
        # The rightmost separator is the decimal point; the other is thousands.
        if num.rfind(",") > num.rfind("."):
            num = num.replace(".", "").replace(",", ".")
        else:
            num = num.replace(",", "")
    elif "," in num:
        num = num.replace(",", ".")

    try:
        amount = float(num)
    except ValueError:
        return None
    if amount <= 0:
        return None
    return amount, currency


def pack_count(
    product: Product,
    pack_defaults: list[tuple[object, list[str], int]],
) -> tuple[int, bool] | None:
    """Return ``(count, estimated)`` boosters for a product, or ``None``.

    Precedence:
      1. Explicit number in the name — ``"boîte de 24 boosters"`` -> 24, and a carton
         ``"12 boîtes de 24 boosters"`` -> 12 x 24 = 288. Digits glued to a preceding
         word are *not* a count: a set code like ``"OP09 booster"`` or ``"EB12"`` is
         skipped, so it falls through to the type-default table (or to ``None`` for a
         genuine single booster) instead of scoring 9 / 12 packs.
      2. Word token — ``duopack`` -> 2, ``tripack`` -> 3.
      3. Type-default table (``pack_defaults``) keyed by game + a keyword in the
         name/category, marked ``estimated=True``.
    """
    text = normalize(f"{product.name} {product.category}")

    boosters = _BOOSTERS_RE.search(text)
    boxes = _BOXES_RE.search(text)
    if boosters:
        n = int(boosters.group(1))
        # Carton "N boîtes de M boosters": multiply boxes × boosters-per-box, but
        # only when the box count precedes the booster count. This is the carton
        # word order; requiring it avoids over-counting unrelated boxes mentioned
        # after the boosters (e.g. "4 boosters + 2 boîtes de rangement").
        if boxes and boxes.start() < boosters.start():
            n *= int(boxes.group(1))
        return n, False

    for tokens, count in _WORD_COUNTS:
        if any(tok in text for tok in tokens):
            return count, False

    # Type-default keywords match at a word boundary (see _keyword_pattern),
    # not as bare substrings, so "tin" doesn't fire on "destined"/"platinum".
    for game, keywords, count in pack_defaults:
        if product.game == game and any(
            _keyword_pattern(kw).search(text) for kw in keywords
        ):
            return count, True

    return None


def deal_info(
    product: Product,
    thresholds: dict[str, float],
    pack_defaults: list[tuple[object, list[str], int]],
    floors: dict[str, float] | None = None,
) -> DealInfo | None:
    """Compute per-booster pricing for a product, or ``None`` when not applicable.

    Returns ``None`` unless the product has a usable price and a booster count of at
    least 2 (for a single booster, price-per-booster equals the price — nothing gained).

    A per-booster price below ``floors[currency]`` is treated as implausible (an
    over-derived pack count) and is **not** flagged as a great deal — the DealInfo
    is still returned so the (suspect) per-booster line stays visible, but with
    ``is_great_deal=False``.
    """
    parsed = parse_price(product.price)
    if parsed is None:
        return None
    amount, currency = parsed

    counted = pack_count(product, pack_defaults)
    if counted is None:
        return None
    count, estimated = counted
    if count < 2:
        return None

    ppp = amount / count
    threshold = thresholds.get(currency)
    floor = (floors or {}).get(currency)
    implausible = floor is not None and ppp < floor
    is_great_deal = threshold is not None and ppp < threshold and not implausible
    return DealInfo(
        price_per_pack=ppp,
        currency=currency,
        pack_count=count,
        estimated=estimated,
        is_great_deal=is_great_deal,
        implausible=implausible,
    )


def is_implausible_deal(product: Product) -> bool:
    """True if the product's derived per-booster price is implausibly low.

    Reads the :class:`DealInfo` the runner attaches to ``product.raw["deal"]``:
    ``implausible`` is set by :func:`deal_info` when the price/booster fell below
    the currency floor — the "too good to be true" signal (an over-derived pack
    count or bad price data). Such items are kept out of the curated deal
    channels (see :mod:`scraper.cli`). Returns False when no DealInfo is attached
    (nothing to judge).
    """
    deal = product.raw.get("deal")
    return isinstance(deal, DealInfo) and deal.implausible


def format_price(amount: float, currency: str) -> str:
    """Format a per-booster amount: ``"4,16 €"`` / ``"5.00 CHF"`` / ``"$5.00"``."""
    s = f"{amount:.2f}"
    if currency == "EUR":
        return f"{s.replace('.', ',')} €"
    if currency == "USD":
        return f"${s}"
    return f"{s} {currency}"
