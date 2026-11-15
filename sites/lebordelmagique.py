"""Le Bordel Magique scraper — Shopify ``products.json`` JSON API.

One store-wide listing (``/products.json?limit=250``, 2 pages / 451 products at
recon, 2026-11-15; see ``specs/lebordelmagique.md``). Nothing structured carries
the game, the type or the language (``product_type`` and ``tags`` are empty on
every product), so all three are read from the title.

**A product is its dearest variant.** Sealed displays are listed as one product
with a ``Booster (unité)`` variant *first* and the ``Display`` variant after
(``[13.99, 399.99]``); ``variants[0]`` would price a display at one booster. Both
price *and* availability come from that single dearest variant — an
``any(available)`` across the split would call a sold-out display orderable
because a loose booster is.

**Availability.** The body banner "PRODUIT EN PRECOMMANDE" is never removed
after release, so it records the past: a release date already behind us
overrides it. Banner with no date or a future date → ``PREORDER`` when
orderable, ``COMING_SOON`` when not; a past date or no banner → ``IN_STOCK`` /
``OUT_OF_STOCK``. Sold-out products stay listed, so
``absence_means_unavailable`` stays False.

Merchandise (Re-Ment, FUNISM, figurines, Pop Mart, sleeves, playmats…) is
scoped out as a class the core cannot tell from sealed TCG; what counts as a
target stays with the core.
"""

from __future__ import annotations

import html
import re
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.classify import extract_language
from scraper.dates_fr import FRENCH_DATE_RE, NUMERIC_DATE_RE, is_future
from scraper.deals import parse_price
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.shopify import iter_collection_products, parse_common_fields

# Same date shapes ``is_future`` parses, so capture and parser cannot disagree.
_DATE_SHAPES = "|".join(r.pattern[1:-1] for r in (NUMERIC_DATE_RE, FRENCH_DATE_RE))
# Every label the shop writes a release under ("Sortie Officielle le : …",
# "Sortie le …", "date de sortie officielle : …", "Livraison / Expédition à
# partir du …"): a banner whose date is missed stays pending for ever.
RELEASE_RE = re.compile(
    r"(?:sortie(?:\s+officielle)?\s+le|date\s+de\s+sortie(?:\s+officielle)?|"
    r"(?:livraison|exp[ée]dition)\s+[àa]\s+partir\s+du)"
    rf"\s*:?\s*((?:{_DATE_SHAPES}))(?!\d)",
    re.I,
)
# The real banner. A bare "précommande" also sits in the shop's shipping footer
# ("Les commandes comportant des produits en précommandes…") on every product.
BANNER_RE = re.compile(r"PRODUIT\s+EN\s+PR[EÉ]COMMANDE", re.I)
# Block tags become a space, inline tags vanish: a date split across <span>s
# must stay whole, while "23/04/26</p><p>2 decks" must not read as year 262.
BLOCK_TAG_RE = re.compile(r"</?(?:p|br|div|li|ul|ol|h\d|tr|td|table)\b[^>]*>", re.I)
TAG_RE = re.compile(r"<[^>]+>")

# Merchandise, scoped out as a class. Anchored on the title's lead noun: a
# "Coffret Collection avec figurine" is still a sealed box.
MERCH_RE = re.compile(
    r"^\s*(?:re-?ment|funism|pop\s*mart|labubu|figurine|magnet|aimant|peluche|"
    r"portfolio|binder|sleeves?|tapis|playmat|eaki)\b",
    re.I,
)
MERCH_ANYWHERE_RE = re.compile(
    r"\b(?:langbowang|badge set|porte-cl[eé]|labubu|re-ment|funism)\b", re.I
)

POKEMON_RE = re.compile(r"pok[eé]mon|\b(?:ME|EV)\s?\d", re.I)
ONE_PIECE_RE = re.compile(r"one\s*piece|\b(?:OP|PRB|ST)-?\d", re.I)
# EB is ambiguous (Pokémon Épée & Bouclier / One Piece Extra Booster): decide
# only with a set name of one of the two games in the same title.
EB_RE = re.compile(r"\bEB-?\d", re.I)
POKEMON_EB_SETS = ("origine perdue", "lost origin")
ONE_PIECE_EB_SETS = ("anime 25th", "heroines", "memorial", "extra booster")
# JP / CN code shapes that only Pokémon uses (M4, S6a, SV8a, CSV5C, CS2ac).
POKEMON_ASIA_CODE_RE = re.compile(
    r"\b(?:M\d{1,2}[A-Za-z]?|S\d{1,2}[a-z]|SV\d{1,2}[a-z]?|(?i:CSV\d+(?:\.\d)?[a-z]?)"
    r"|(?i:CS\d+[a-z]{1,2}))\b"
)
# Another game's wording. Everything else defaults to Pokémon (the shop's
# Pokémon titles often name neither the game nor a set code: "Pokebox
# Mega-Dracaufeu EX", "Coffret Victini", "Duopack Raikou"); a wrong game costs
# a misrouted alert, a missing one a silently untracked product.
# Not "gem pack": that is a Chinese *Pokémon* line.
OTHER_GAMES_RE = re.compile(
    r"yu-?gi-?oh|lorcana|disney|trove\s*pack|chapitre|riftbound|league of legends|"
    r"naruto|kayou|dragon\s*ball|fusion\s*world|weiss|saint\s*seiya|palworld|"
    r"topps|limite?\s*over|digimon|star\s*wars|union\s*arena|magic|"
    r"lord of the rings|altered|wankul|wembanyama",
    re.I,
)
# A variant that is a carton / case / multi-unit lot of what the title names.
CASE_VARIANT_RE = re.compile(
    r"\b(?:case|carton|caisse|lot\s+de)\b|\b(?:[2-9]|\d{2,})\s*(?:displays|boxs?|bo[iî]tes|blisters|tins)\b"
    r"|\(\s*\d+",
    re.I,
)

TYPES = (
    (r"duo\s*(?:pack|display)s?", "Duo pack"),
    (r"tri\s*pack", "Tripack"),
    (r"display", "Display"),
    (r"blisters?", "Blister"),
    (r"bundle", "Bundle"),
    (r"etb|dresseur", "ETB"),
    (r"pok[eé]box|coffret", "Coffret"),
    (r"booster", "Booster"),
    (r"tin", "Tin"),
    (r"deck", "Deck"),
    (r"lot", "Lot"),
)
TYPE_RES = tuple((re.compile(rf"\b(?:{pat})\b", re.I), label) for pat, label in TYPES)

# The shop's own language tokens, after ``classify.extract_language``.
LANGUAGE_TOKENS = (
    (re.compile(r"\b(?:jpn|jap|japonais(?:e)?)\b", re.I), "jp"),
    (re.compile(r"\b(?:chinois(?:e)?|chn|csv\d+(?:\.\d)?[a-z]?|cs\d+[a-z]{1,2})\b", re.I), "cn"),
    (re.compile(r"\b(?:cor[ée]en(?:ne)?|kor)\b", re.I), "kr"),
    (re.compile(r"\b(?:anglais|english)\b", re.I), "en"),
)
JP_CODE_RE = re.compile(r"\b(?:M\d{1,2}[A-Za-z]?|S\d{1,2}[a-z]|SV\d{1,2}a)\b")


@register
class LeBordelMagique(BaseScraper):
    name = "lebordelmagique"
    base_url = "https://lebordelmagique.com"
    # Shopify rate-limits per client IP across every store (see CLAUDE.md).
    throttle_group = "shopify"
    impersonate = "chrome"

    def fetch(self) -> Iterable[Product]:
        seen: set[str] = set()
        for p in iter_collection_products(self):
            product = self._parse_product(p)
            if product is None or product.id in seen:
                continue
            seen.add(product.id)
            yield product

    def _parse_product(self, p: dict) -> Product | None:
        """Parse one Shopify product dict, or ``None`` to skip it."""
        f = parse_common_fields(p, self.base_url)
        if f is None or not f.title:
            return None
        title = " ".join(f.title.split())
        if MERCH_RE.search(title) or MERCH_ANYWHERE_RE.search(title):
            return None

        variants = [v for v in p.get("variants") or [] if isinstance(v, dict)]
        if not variants:
            return None
        v = _named_variant(title, variants)
        price = f"{v['price']} €" if _amount(v.get("price")) > 0 else None
        available = bool(v.get("available"))

        body = BLOCK_TAG_RE.sub(" ", f.body_html)
        body = " ".join(html.unescape(TAG_RE.sub("", body)).replace("\xa0", " ").split())
        banner = bool(BANNER_RE.search(body))
        m = RELEASE_RE.search(body)
        release = m.group(1) if m else None
        pending = banner and (release is None or is_future(release))

        if available:
            availability = Availability.PREORDER if pending else Availability.IN_STOCK
        else:
            availability = (
                Availability.COMING_SOON if pending else Availability.OUT_OF_STOCK
            )

        return Product(
            id=f.id,
            name=title,
            url=f.url,
            price=price,
            release=release,
            availability=availability,
            image_url=f.image_url,
            category=self._category(title),
            language=self._language(title),
        )

    @staticmethod
    def _game(title: str) -> str | None:
        if OTHER_GAMES_RE.search(title):
            return None
        if ONE_PIECE_RE.search(title):
            return "One Piece"
        if POKEMON_RE.search(title):
            return "Pokémon"
        if EB_RE.search(title):
            norm = normalize(title)
            if any(s in norm for s in ONE_PIECE_EB_SETS):
                return "One Piece"
            if any(s in norm for s in POKEMON_EB_SETS):
                return "Pokémon"
            return None
        return "Pokémon"

    @classmethod
    def _category(cls, title: str) -> str | None:
        """Game + type, the game word left out when the title already says it."""
        game = cls._game(title)
        ptype = next((label for rx, label in TYPE_RES if rx.search(title)), None)
        if game and re.search(
            r"one\s*piece" if game == "One Piece" else r"pok[eé]mon", title, re.I
        ):
            game = None
        return " ".join(x for x in (game, ptype) if x) or None

    @staticmethod
    def _language(title: str) -> str | None:
        lang = extract_language(title)
        if lang:
            return lang
        for rx, code in LANGUAGE_TOKENS:
            if rx.search(title):
                return code
        if JP_CODE_RE.search(title) and not OTHER_GAMES_RE.search(title):
            return "jp"
        return None


def _amount(raw) -> float:
    """A variant price through the project's one price parser (0 when unusable)."""
    parsed = parse_price(f"{raw} €") if raw is not None else None
    return parsed[0] if parsed else 0.0


def _named_variant(title: str, variants: list[dict]) -> dict:
    """The variant that *is* the product the title names.

    The shop folds several SKUs into one product, in no fixed order: a booster
    unit next to the display ("Display EB11" = [Booster 13.99, Display 399.99]),
    and a case next to the display ("Display OP14" = [Display 64.99, Case
    759.99]). So: the variants naming the title's own type, cases and lots
    excluded; failing that any non-case variant; the dearest of what is left.
    Never ``variants[0]``, and never the dearest outright (that is the case).
    """
    ptype = next((rx for rx, _ in TYPE_RES if rx.search(title)), None)

    def name(v):
        return str(v.get("title") or "")

    single = [v for v in variants if not CASE_VARIANT_RE.search(name(v))]
    named = [v for v in single if ptype and ptype.search(name(v))]
    pool = named or single or variants
    return max(pool, key=lambda x: (_amount(x.get("price")), bool(x.get("available"))))
