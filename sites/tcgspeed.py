"""TCGSpeed scraper — Shopify storefront JSON API, no HTML scraping.

Covers both target games via the store's single built-in ``all`` collection
(a strict superset of every other collection, including the empty ``pokemon``
hub and the partial ``one-piece`` collection); see ``specs/tcgspeed.md``
"Request budget" for why this one listing is the minimal covering set. The
central ``config.KEYWORDS`` filter narrows the 385-product catalogue down to
Pokémon/One Piece by title.

Availability is a plain ``IN_STOCK``/``OUT_OF_STOCK`` map on
``variants[0]["available"]`` — this site exposes no pre-order-specific signal
at all (no tag, no title prefix, no reliable release-date field; see spec's
Availability mapping). ``PREORDER_OPEN`` will never fire for this site, and
that is intentional, not a gap.

``category`` is never derived from ``tags`` (spec gotcha #1): the same
generic tags (``"Pokémon"``, ``"One Piece Card Game"``) also appear on multi-TCG
accessories tagged for SEO, and half the sealed stock has no tags at all.

What the plugin does instead, since the 2026-10-03 coverage audit found ~90
sealed products (40 in stock: displays EV01/02/03/07, ETBs EV08/EB10, the
Dracaufeu X and Amphinobi UPCs…) never tracked because their title names no
game: when a title names neither game, the game is read off the shop's own
**set-code and product-line vocabulary** (``EV01``, ``EB 10``, ``ME02.5``, "Elite
Trainer Box", "Pokébox", "Coffret Ultra Premium", "Deck de Combat", ``-ex``…; for
One Piece ``OP-02``, ``PRB-01``) and written into ``category`` as the bare game
name — no type word, so the pack-count typing that also reads ``category`` is
unaffected. A title that carries both games' signals, or names another TCG the
shop sells, is left alone. Membership of the shop's ~33 per-set collections
would say the same thing authoritatively, but at 33 extra requests a run.

Accessories are dropped in the plugin — a class the core cannot tell apart, and
~36 of them were tracked because their title says "Pokémon": a title whose
accessory word (portfolio, classeur, sleeves, deck box, protection acrylique,
tapis…) comes before any sealed product's name, plus wall prints and posters
named as such up front. The rule is the plugin's own, on tokens — ``classify``
describes products, it never selects them. ``product_type`` is empty on 397/400 products, so it
cannot carry this. A "Portfolio + Booster" pack is sealed product with a booster
in it and is kept, as is the "Collection Poster" coffret.
"""

from __future__ import annotations

import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products

RELEASE_RE = re.compile(
    r"(?:Date de sortie|sortie le|disponible le)[^0-9]{0,40}?"
    r"(\d{1,2}[/\-.]\d{1,2}[/\-.]\d{2,4})",
    re.I,
)

# Either game's name, read the way `filters.is_target` reads it (accent-folded).
_GAME_RE = re.compile(r"\bpokemon\b|\bone\W*piece\b")

# The other games the shop sells — a title naming one is never labelled.
_OTHER_GAME_RE = re.compile(
    r"\b(?:lorcana|magic|mtg|yu\W*gi\W*oh|my little pony|kayou|dragon ball|"
    r"digimon|riftbound)\b"
)

# One Piece's codes as this shop writes them ("OP-02", "OP16", "PRB-02").
# Deliberately not `EB`: that is One Piece's Extra Booster *and* Pokémon's Épée
# & Bouclier, and every EB title in this catalogue is the latter ("EB02 Clash
# des Rebelles", "EB10 Astres Radieux"). One Piece's is matched on its name.
_ONE_PIECE_RE = re.compile(r"\b(?:op|prb)\W?\d{2}\b|\bextra booster\b")

# Pokémon: a set code ("EV01", "EV 01", "EV3.5", "EB12.5", "ME02.5", "SV9a"),
# or a product line only Pokémon sells. All matched as whole tokens.
_POKEMON_RE = re.compile(
    r"\b(?:ev|eb|me|sv|swsh)\s?\d{1,2}(?:[.,]\d)?[a-z]?\b"
    r"|\belite trainer box\b|\bcoffret (?:du )?dresseur\b|\bpoke\W?box\b"
    r"|\bdecks? (?:de )?combat\b|\bstade strategies\b|\bcoffre aux tresors\b"
    r"|\b(?:ultra|super) premium\b|\bv\W?star\b|\bv\W?max\b|\bv union\b"
    r"|\bex\b|\bcheck\W?lane\b|\bbuild (?:and|&) battle\b"
    r"|\becarlate et violet\b|\bepee et bouclier\b|\bsoleil et lune\b"
    r"|\bchampionnats du monde\b|\bpikachu\b|\bdracaufeu\b|\bevoli\b"
)


def _game_label(title: str) -> str | None:
    """The game a title implies without naming it, or ``None``."""
    norm = normalize(title)
    if _GAME_RE.search(norm) or _OTHER_GAME_RE.search(norm):
        return None
    one_piece = bool(_ONE_PIECE_RE.search(norm))
    pokemon = bool(_POKEMON_RE.search(norm))
    if one_piece == pokemon:  # neither, or both: do not guess
        return None
    return "One Piece" if one_piece else "Pokémon"


# "Portfolio + Booster", "… 180 Cartes + 1 Booster Officiel": a binder sold
# with a sealed booster in it — kept. Only a "+" counts: "Protection acrylique
# pour Bundle 10 Boosters" names what it protects, not what it contains.
_WITH_BOOSTER_RE = re.compile(r"\+\s*(?:\d+\s*)?boosters?\b")
# Decoration, named as such up front ("Poster Pokemon Pikachu Néon", "Tirage
# encadré Pokemon Ronflex") — but never the "Pokémon 30e Anniversaire –
# Collection Poster" coffret, which leads elsewhere.
_DECOR_LEAD_RE = re.compile(r"^\W*(?:posters?|tirage encadre|sac\W*valise)\b")
# The accessory words this shop's titles use, as tokens.
_ACCESSORY_RE = re.compile(
    r"\b(?:portfolio|potfolio|portoflio|zipfolio|album|classeur|binder"
    r"|sleeves?|proteges?\W+cartes|toploaders?|deck\W*box|playmat"
    r"|tapis de jeu|protection acrylique|feuilles de classeur|boulder"
    r"|sidewinder)\b"
)
# A sealed product's own name. An accessory word *before* it is the accessory
# ("Protection Acrylique pour Elite Trainer Box"); after it, the sealed
# product carries the accessory ("Coffret Pokémon Collection Classeur EV10.5").
# A "deck" followed by "box" is the box, never a deck.
_SEALED_RE = re.compile(
    r"\b(?:display|boosters?|coffrets?|coffre|elite trainer box|etb|tri\W?packs?"
    r"|bi\W?packs?|duopack|bundles?|poke\W?box|decks?(?!\W*box)|blisters?"
    r"|mini\W?tins?|case|stade)\b"
)


def _is_accessory(title: str) -> bool:
    """True for an accessory or wall print — a class the core cannot tell apart.

    An accessory word that comes before any sealed product's name (or with
    none at all) — unless the title sells a booster with it ("+ Booster").
    """
    norm = normalize(title)
    if _DECOR_LEAD_RE.search(norm):
        return True
    accessory = _ACCESSORY_RE.search(norm)
    if accessory is None or _WITH_BOOSTER_RE.search(norm):
        return False
    sealed = _SEALED_RE.search(norm)
    return sealed is None or accessory.start() < sealed.start()


@register
class TcgSpeed(BaseScraper):
    name = "tcgspeed"
    base_url = "https://tcgspeed.com"
    # Shopify rate-limits per client IP across *all* stores, so every
    # Shopify site here queues behind one shared clock (see
    # BaseScraper.throttle_group) rather than one per host.
    throttle_group = "shopify"
    # Fetched with a real browser TLS handshake: measured 2026-07-28, the same
    # store seconds apart answered 429 to urllib3 and 200 to a Chrome
    # fingerprint. Not proven across every store (the readings that day were
    # contaminated by probing) but it costs nothing — see CLAUDE.md.
    impersonate = "chrome"

    # The store's built-in "all products" collection is a strict superset of
    # every other collection (including the empty `pokemon` hub and the
    # partial `one-piece` collection) — see spec's "Request budget" for why
    # this single listing is the minimal covering set. The central
    # config.KEYWORDS filter narrows this down to Pokémon/One Piece.
    _collection_handle = "all"

    def fetch(self) -> Iterable[Product]:
        for p in iter_collection_products(self, self._collection_handle):
            product = self._parse_product(p)
            if product is not None:
                yield product

    def _parse_product(self, p: dict) -> Product | None:
        """Parse a single Shopify product dict and return a Product.

        Returns ``None`` when no stable ``id`` can be derived, when the
        product has no variants (malformed API response), or for an accessory.
        """
        product_id = str(p.get("id") or "")
        if not product_id:
            return None
        variants = p.get("variants") or []
        if not variants:
            return None
        v = variants[0]

        name = (p.get("title") or "").strip()
        if _is_accessory(name):
            return None

        raw_price = v.get("price")
        price = f"{raw_price} €" if raw_price else None
        available = bool(v.get("available"))

        m = RELEASE_RE.search(p.get("body_html") or "")
        release = m.group(1) if m else None

        images = p.get("images") or []
        image_url = images[0]["src"] if images and images[0].get("src") else None

        return Product(
            id=product_id,
            name=name,
            url=f"{self.base_url}/products/{p.get('handle', '')}",
            price=price,
            release=release,
            availability=Availability.IN_STOCK if available else Availability.OUT_OF_STOCK,
            image_url=image_url,
            # Never from tags (spec gotcha #1); the bare game name when the
            # title implies one without naming it.
            category=_game_label(name) or "",
        )
