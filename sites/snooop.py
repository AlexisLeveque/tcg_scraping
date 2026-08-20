"""Snooop scraper — Shopify storefront JSON API, no HTML scraping.

Snooop (snooop.gg) is a Bayonne pop-culture shop selling far more than the two
tracked games (Magic, Lorcana, Lego, ~900 Rise singles…), so the site-wide
``/products.json`` is deliberately *not* used: the store's two single-game
collections cover everything trackable in **4 requests/run** (Pokémon is 3
pages of 250, One Piece 1). See ``specs/snooop.md`` → "Request budget".

Three things are specific to this store:

- **``variants[0]`` is not safe.** 31/695 products are multi-variant (character
  variants of a mini tin, blister boosters), and the first-listed variant can be
  the sold-out or the dearest one — ``"Booster sous Blister | Pokémon | XY
  Évolutions (XY12) | 🇫🇷"`` lists a sold-out ``Dracaufeu`` at 259,90 € ahead of
  three orderable variants at 229,90 €. Orderability is therefore taken across
  *all* variants and the price is the cheapest **orderable** one (same rule, same
  rationale as ``sites/vcollect.py``).
- **Pre-order state is in the title prefix**, not in a tag or metafield:
  ``"A Paraitre …"`` (announced, price usually still the ``0.00`` placeholder)
  and ``"Précommande …"`` (announced, real price). Both are "announced"; the
  variant flag decides pending (``COMING_SOON``) vs open (``PREORDER``). The
  store's ``rupture`` tag is an exact mirror of "no variant available" (529 ⇔ 529
  at recon), so the authoritative variant flags are used and the tags are ignored.
- **Language is a flag emoji** (🇫🇷/🇯🇵/🇬🇧/🇨🇳/🇩🇪) in an otherwise-French title.
  ``filters.is_french`` looks for language *words* and short codes, so every
  Japanese display here would read as French and could reach the French-only
  curated deal channels; ``Product.language`` is set from the flag instead. A
  title with no flag leaves it ``None`` so the central heuristic still applies.

``category`` carries **both** the game label (from the collection being fetched)
and the store's own per-product ``product_type`` — two consumers read that one
field and each needs a different half: the keyword gate (``filters.is_target``)
needs the game, because 14/695 titles never name it, and deal detection
(``scraper/deals.py``, ``scraper/deal_alert.py``) needs the type. Carrying the
type is also what lets ``config.EXCLUDE_KEYWORDS``' "tournoi" drop the store's
event tickets ("Inscription | Combat de Ligue | …"), whose titles are otherwise
ordinary text.

No live product exercises the ``PREORDER`` branch today (see the spec's
"Availability mapping" — both current ``Précommande`` items are sold out, as is
every ``A Paraitre`` item); it is the forward-looking
mapping for the next pre-order this store opens, unit-tested directly.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import cheapest_orderable_price, iter_collection_products

# "📅 Date de sortie officielle : <strong>28/08/2026</strong>". The markup between
# the label and the date varies with whichever editor wrote the description —
# a bare <strong>, an attributed one (<strong data-start="1300" …>, what Shopify's
# rich-text editor emits: 16/695 products), a <span>, or the <strong> wrapping the
# whole line — so the search runs over a **tag-stripped** copy of the body and the
# pattern only has to tolerate whitespace. Matching the tags themselves is what
# silently dropped every attributed date (found in review, 2026-08-19).
# Values seen: dd/mm/yyyy, "14 novembre 2025", "Juillet 2026" — and "à confirmer",
# which is not a date and must not be shown as one, so it simply doesn't match.
# Kept as a raw display string: this store's release date is informational only
# (the title prefix, not the date, decides availability), so a bare month is
# worth keeping too.
_TAG_RE = re.compile(r"<[^>]*>")
RELEASE_RE = re.compile(
    r"Date de sortie[^0-9]{0,40}?"
    r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4}"
    r"|(?:\d{1,2}\s+)?(?:janvier|f[ée]vrier|mars|avril|mai|juin|juillet"
    r"|ao[uû]t|septembre|octobre|novembre|d[ée]cembre)\s+\d{4})",
    re.I,
)


def _release_of(body_html: str) -> str | None:
    """The release date the description states, or ``None`` if it states none.

    Tags are stripped first (see :data:`RELEASE_RE`) so the label and the date sit
    next to each other whatever markup the description was written with.
    """
    match = RELEASE_RE.search(_TAG_RE.sub(" ", body_html))
    return match.group(1).strip() if match else None

# Title prefixes marking an announced product: "Précommande" once the price is
# known, "A Paraitre"/"A Paraître" while it is still the 0.00 placeholder.
# Anchored at the start — these words lead the title on this store, and an
# unanchored match would catch prose like "à paraître" further along.
ANNOUNCED_RE = re.compile(r"^\s*(?:pr[ée]commande|[aà]\s+para[iî]tre)\b", re.I)

# Regional-indicator flag emoji → the project's language codes. The catalogue is
# written in French whatever the product's language, so the flag is the only
# marker; no flag means "unknown", not "French" (see module docstring).
_FLAG_LANGUAGES: dict[str, str] = {
    "🇫🇷": "fr",
    "🇯🇵": "jp",
    "🇬🇧": "en",
    "🇺🇸": "en",
    "🇨🇳": "cn",
    "🇰🇷": "kr",
    "🇩🇪": "de",
    "🇮🇹": "it",
    "🇪🇸": "es",
}


def _language_of(name: str) -> str | None:
    """The language the title's flag emoji declares, or ``None`` if it has none."""
    for flag, code in _FLAG_LANGUAGES.items():
        if flag in name:
            return code
    return None


@register
class Snooop(BaseScraper):
    name = "snooop"
    base_url = "https://snooop.gg"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"
    # No game_hint: this store sells both games, one collection each, so the
    # game is known per request (and game_hint is one game per scraper anyway).

    # The store's two single-game collections, each paired with the game label
    # its products get. Pre-orders live inside these — there is no pre-order
    # collection on this store — so these two are the whole covering set.
    _collections = [
        ("trading-card-game-pokemon", "Pokémon"),
        ("trading-card-game-one-piece", "One Piece"),
    ]

    def fetch(self) -> Iterable[Product]:
        # The two collections have zero id overlap (each product carries exactly
        # one of the tcg.pokemon / tcg.one-piece tags), but accumulate by id
        # anyway as cheap insurance and to match the repo pattern
        # (hitndrop.py, gamesavenue.py, masterset.py).
        by_id: dict[str, Product] = {}
        for handle, game_label in self._collections:
            for p in iter_collection_products(self, handle):
                product = self._parse_product(p, game_label)
                if product is not None:
                    by_id[product.id] = product
        yield from by_id.values()

    def _parse_product(self, p: dict, game_label: str) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        Returns ``None`` when no stable ``id`` can be derived, when the product
        has no ``handle`` (no working ``/products/`` URL — a dead link on a hot
        pre-order is the worst outcome), or when it has no variants (malformed
        response, nothing to price).
        """
        product_id = str(p.get("id") or "")
        if not product_id:
            return None

        handle = p.get("handle")
        if not handle:
            return None

        variants = p.get("variants") or []
        if not variants:
            return None

        name = (p.get("title") or "").strip()
        # Not variants[0] — see the module docstring and the shared helper.
        #
        # One product in 695 lists a damaged variant ("Pierroteknik blister
        # abimé", 99,90 € beside four intact ones at 119,90 €), so the reported
        # price flips as that variant goes in and out of stock — a redundant
        # PRICE_CHANGED "drop" on a product whose real price never moved.
        # Accepted deliberately (see spec gotcha #6): the cheap price is
        # genuinely buyable, and skipping damage-marked variants would quote an
        # unbuyable price the day only the damaged one is left.
        available = any(v.get("available") for v in variants)
        price = cheapest_orderable_price(variants)

        release = _release_of(p.get("body_html") or "")

        images = p.get("images") or []
        image_url = images[0].get("src") if images and images[0].get("src") else None

        return Product(
            id=product_id,
            name=name,
            url=f"{self.base_url}/products/{handle}",
            price=price,
            release=release,
            availability=self._availability(name, available),
            image_url=image_url,
            # Game label first (keyword gate + routing), product type second
            # (deal detection) — see the module docstring for why both.
            category=f"{game_label} {p.get('product_type') or ''}".strip(),
            language=_language_of(name),
        )

    @staticmethod
    def _availability(name: str, available: bool) -> Availability:
        """Map the title prefix + orderability onto an Availability.

        The title prefix ("Précommande", "A Paraitre") decides *whether this is
        an announced product at all*; the variant flag alone decides pending vs
        orderable-now, so a pre-order opening fires ``PREORDER_OPEN``.
        """
        if ANNOUNCED_RE.match(name):
            return Availability.PREORDER if available else Availability.COMING_SOON
        return Availability.IN_STOCK if available else Availability.OUT_OF_STOCK
