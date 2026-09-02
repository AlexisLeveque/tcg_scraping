"""CardFrames scraper — Shopify ``products.json``, whole-store catalogue.

cardframes.de is a mixed-TCG German storefront (Pokémon, One Piece, Yu-Gi-Oh!,
Magic, sports cards, frames/storage accessories all in one catalogue) — the
same shape as ``sites/cardlabtcg.py``. Unlike that store, ``product_type``
here doesn't even try to carry the game (``"TCG Sealed"``, ``"Sammelkarten"``,
``"Zubehör"`` or blank across every game), but the **title** always names
"Pokémon" or "One Piece" explicitly when relevant, so ``category`` is passed
through raw for the pack-count/type consumer and game detection is left to
the core (title + category). See specs/cardframes.md for the full evidence.

Whole-store ``/products.json?limit=250`` (no collection handle) beats the
``pokemon``/``pokemon-tcg``/``one-piece`` collections on coverage — checked in
recon: ``pokemon-tcg`` (49) misses 12 Pokémon-relevant products the store-wide
feed catches (mostly binders/tools tagged ``Zubehör``) — at the same or lower
request cost (2 requests total for 328 products).

**Language.** cardframes.de is the fleet's first German shop, and
``scraper.classify.extract_language`` doesn't know German vocabulary at all
("japanisch" isn't recognised the way "japonais"/"japanese" are, and "DE" is
deliberately absent from its short-code table) — so every untagged title would
fall through ``history.effective``'s "French unless the name says otherwise"
default and get recorded as French. Composed fix, no core module touched:

- ``language_hint = "de"`` — the shop's default, applied by ``runner.py``
  only when ``Product.language`` is still ``None`` ("German unless the title
  says otherwise").
- Per-product: the store's own German vocabulary (title + tags) names an
  import explicitly often enough (14 JP, 4 CN, 0 KR, 3 EN, 26 explicit DE of
  the 70 tracked products) that it's cheap and worth reading rather than
  leaving to the hint. Matched case-insensitively on whole tokens; if two
  different languages match, the plugin names neither.

**What ambiguity resolves to, stated plainly.** Returning ``None`` for an
ambiguous title does *not* leave the product unresolved: ``runner.py`` then
applies ``language_hint``, so it lands on "de" - the shop default - rather
than on whichever of the two refused languages matched first. That is a
weaker guarantee than the SV11 "don't pick a half" precedent it resembles,
and the difference is deliberate: no value ``Product.language`` can carry
means "knowably unknown" *and* survives the hint, and inventing one for a
case with zero instances in the 328-product catalogue would cost more than
it protects. The refusal is still worth making - it stops a two-language
title being filed under a coin-flip - but the fallback is the shop default,
not abstention, so the test asserts that end state, not the bare ``None``.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import (
    cheapest_orderable_price,
    iter_collection_products,
    parse_common_fields,
)

RELEASE_RE = re.compile(r"Erscheinungstermin</strong></td>\s*<td>([^<]+)</td>")

# The shop announces a pre-order three ways and uses no single one reliably: on
# the 328-product catalogue the ``Vorbestellung`` tag covers 15, the 🔔 banner
# at the top of ``body_html`` covers 18, and their union is 24 — each catches
# items the other misses. Reading only the tag graded 4 tracked One Piece
# pre-orders OUT_OF_STOCK ("❌ Épuisé" for a product that does not exist yet)
# and, on the ``available: true`` half, would alert "✅ En stock" for a 2027
# pre-order the first time a Pokémon/One Piece item lands in that state.
#
# The banner is anchored on the 🔔 itself, not the bare word: every product
# carries a boilerplate "<h3>Ablauf der Vorbestellung</h3>" ("how pre-ordering
# works") section, so a plain word search reads the shop's own help text as a
# status claim. Matched with the tags optional in between, since the marker is
# written both as "<strong>🔔 Vorbestellung – …" and "🔔 <strong>Vorbestellung.".
PREORDER_BANNER_RE = re.compile(
    r"\U0001F514\s*(?:<[^>]+>\s*)*Vorbestellung", re.I
)
PREORDER_TITLE_RE = re.compile(r"\bVorbestellung\b", re.I)

# Store's own German-language tells, title+tags, whole-token, case-insensitive.
# Order doesn't matter — every match is collected and a title naming two
# different languages is left unresolved (see module docstring).
# German adjectives inflect, so the bare stem under a plain ``\b`` misses the
# form the shop actually writes: "chinesische Sonderedition" and "deutsche
# Ausgabe" both slip past ``\bchinesisch\b`` / ``\bdeutsch\b``. That is the same
# trap ``classify._LANG_WORDS`` documents for French ("the trailing 'e' of
# 'japonaise' breaks a plain \b after the masculine 'japonais'"), so the
# declension endings (-e/-en/-em/-er/-es) are spelled out here too. The stem
# stays token-bounded, so "Deutschland" is still not a language tag.
_DECL = r"(?:e[nmrs]?)?"
_LANG_RES: list[tuple[str, re.Pattern]] = [
    ("jp", re.compile(rf"\b(japanisch{_DECL}|import\s+japan|jap)\b", re.I)),
    ("cn", re.compile(rf"\bchinesisch{_DECL}\b", re.I)),
    ("kr", re.compile(rf"\bkoreanisch{_DECL}\b", re.I)),
    ("en", re.compile(rf"\b(englisch{_DECL}|english)\b", re.I)),
    ("de", re.compile(rf"\bdeutsch{_DECL}\b", re.I)),
]


def _detect_language(title: str, tags: list[str]) -> str | None:
    """Return "jp"/"cn"/"kr"/"en"/"de", or None to let ``language_hint`` decide."""
    text = f"{title} {' '.join(tags)}"
    matches = {code for code, pattern in _LANG_RES if pattern.search(text)}
    if len(matches) == 1:
        return matches.pop()
    return None


@register
class CardFrames(BaseScraper):
    name = "cardframes"
    base_url = "https://cardframes.de"
    # Shopify rate-limits per client IP across *all* stores it hosts.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake, per every Shopify site here.
    impersonate = "chrome"
    # Untagged titles default to German — see module docstring.
    language_hint = "de"

    def fetch(self) -> Iterable[Product]:
        for p in iter_collection_products(self):  # no handle -> whole store
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        f = parse_common_fields(p, self.base_url)
        if f is None:
            return None

        variants = p.get("variants") or []
        # No ``or f.price`` fallback: that is ``parse_common_fields``'
        # ``variants[0]`` price, and ``cheapest_orderable_price`` already falls
        # back to the cheapest *listed* price when nothing is orderable. It
        # returns None only for Shopify's "0.00" placeholder, which the
        # fallback would put straight back — firing a bogus PRICE_APPEARED now
        # and a bogus drop when the real price lands.
        price = cheapest_orderable_price(variants)
        orderable = any(v.get("available") for v in variants)
        tags = p.get("tags") or []
        preorder = (
            "Vorbestellung" in tags
            or bool(PREORDER_BANNER_RE.search(f.body_html))
            or bool(PREORDER_TITLE_RE.search(f.title))
        )

        m = RELEASE_RE.search(f.body_html)
        release = m.group(1).strip() if m else None

        return Product(
            id=f.id,
            name=f.title,
            url=f.url,
            category=f.category,
            price=price,
            release=release,
            availability=self._availability(preorder, orderable),
            image_url=f.image_url,
            language=_detect_language(f.title, tags),
        )

    @staticmethod
    def _availability(preorder: bool, orderable: bool) -> Availability:
        if preorder:
            return Availability.PREORDER if orderable else Availability.COMING_SOON
        return Availability.IN_STOCK if orderable else Availability.OUT_OF_STOCK
