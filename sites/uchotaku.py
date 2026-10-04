"""uchotaku scraper — WooCommerce Store API JSON, behind a hashcash wall.

uchotaku.com is a WordPress.com Atomic / WooCommerce shop. Its public Store API
(``/wp-json/wc/store/v1/products``) carries everything we need, so there is no
HTML to parse. The site sits behind a hashcash proof-of-work interstitial that
``HttpClient.get`` solves transparently (``scraper/hashcash.py``); the plugin
only asks for the browser TLS fingerprint (``impersonate``). See
specs/uchotaku.md.

Three things are specific to this shop:

- **Variable products** (e.g. "30 Ans – Precommande – Fr", id 6765) expose only
  option labels in the listing — no price, no stock. The parent is never
  emitted; one Product per variation is, from ONE bulk
  ``?type=variation`` call made only when the listing has a variable item. That
  call is strict: a failure raises rather than silently dropping the variants.
- **Private customer reservations** (``is_password_protected`` and no
  category) are excluded — a product class the core cannot distinguish.
- **Pre-order tell is the title word** "Précommande"/"Precommande", refined by
  ``is_in_stock``: word + not in stock -> COMING_SOON, word + in stock ->
  PREORDER; otherwise IN_STOCK / OUT_OF_STOCK. Sold-out products stay listed,
  so no ``absence_means_unavailable``.

No ``game_hint``: Riftbound shares the shop and is dropped by the core, and
category names are passed through so Pokémon titles lacking "Pokémon" are
still tracked.
"""

from __future__ import annotations

import html
import re
import logging
from collections.abc import Iterable

from scraper.base import BaseScraper
from scraper.filters import normalize
from scraper.models import Availability, Product
from scraper.registry import register
from scraper.woocommerce import iter_products, parse_common_fields

LIST_URL = (
    "https://uchotaku.com/wp-json/wc/store/v1/products"
    "?orderby=id&order=asc&per_page={page_size}&page={page}"
)
VARIATIONS_URL = (
    "https://uchotaku.com/wp-json/wc/store/v1/products"
    "?type=variation&orderby=id&order=asc&per_page={page_size}&page={page}"
)

# Matched on `filters.normalize`d text: "Précommande", "Pré-commande", "Pre commande".
_PREORDER_RE = re.compile(r"\bpre[- ]?commandes?\b")
_RELEASE_RE = re.compile(
    r"(?:Sortie pr[ée]vue(?: le)?|Envoi [àa] partir du)\s*:?\s*"
    r"(\d{1,2}(?:er)?\s+\w+\s+\d{4})",
    re.IGNORECASE,
)
_TAG_RE = re.compile(r"<[^>]+>")

logger = logging.getLogger(__name__)


def _is_preorder_named(name: str) -> bool:
    return bool(_PREORDER_RE.search(normalize(name)))


def _availability(name: str, in_stock: bool) -> Availability:
    if _is_preorder_named(name):
        return Availability.PREORDER if in_stock else Availability.COMING_SOON
    return Availability.IN_STOCK if in_stock else Availability.OUT_OF_STOCK


def _release(item: dict) -> str | None:
    text = html.unescape(_TAG_RE.sub(" ", item.get("short_description") or ""))
    m = _RELEASE_RE.search(text)
    return m.group(1) if m else None


def _is_reservation(item: dict) -> bool:
    return bool(item.get("is_password_protected")) or not item.get("categories")


@register
class Uchotaku(BaseScraper):
    name = "uchotaku"
    base_url = "https://uchotaku.com"
    impersonate = "chrome"  # hashcash PoW is solved in the core, not here

    def fetch(self) -> Iterable[Product]:
        items = [
            i
            for i in iter_products(self, LIST_URL, allow_empty=False)
            if not _is_reservation(i)
        ]
        variations: list[dict] = []
        if any(i.get("type") == "variable" for i in items):
            # strict + allow_empty=False: a failed or empty call must raise,
            # never drop the variants — a variable item is known to exist.
            variations = list(
                iter_products(
                    self,
                    VARIATIONS_URL,
                    strict=True,
                    allow_empty=False,
                    what="type=variation",
                )
            )
        yield from self._parse_all(items, variations)

    def _parse_all(
        self, items: list[dict], variations: list[dict]
    ) -> Iterable[Product]:
        """Expand variable parents into their variations; parse the rest."""
        by_parent: dict[int, list[dict]] = {}
        for v in variations:
            by_parent.setdefault(v.get("parent"), []).append(v)
        for item in items:
            if item.get("type") == "variable":
                children = by_parent.get(item.get("id"), [])
                if not children:
                    # Visible, not fatal: a parent can legitimately have no
                    # published variation yet, but a misread must not be silent.
                    logger.warning(
                        "[%s] variable product %s has no variations; skipped",
                        self.name, item.get("id"),
                    )
                for v in children:
                    product = self._parse_variation(item, v)
                    if product is not None:
                        yield product
            else:
                product = self._parse_item(item)
                if product is not None:
                    yield product

    def _parse_item(self, item: dict) -> Product | None:
        fields = parse_common_fields(item, self)
        if fields is None:
            return None
        return Product(
            id=fields.id,
            name=fields.name,
            url=fields.url,
            category=fields.category,
            price=fields.price,
            release=_release(item),
            availability=_availability(fields.name, bool(item.get("is_in_stock"))),
            image_url=fields.image_url,
        )

    def _parse_variation(self, parent: dict, var: dict) -> Product | None:
        fields = parse_common_fields(var, self)
        parent_fields = parse_common_fields(parent, self)
        if fields is None or parent_fields is None:
            return None
        # "30 ANS: ETB" -> "ETB"
        label = html.unescape(var.get("variation") or "").split(": ", 1)[-1].strip()
        name = f"{parent_fields.name} – {label}" if label else parent_fields.name
        return Product(
            id=fields.id,
            name=name,
            url=fields.url,
            category=parent_fields.category,
            price=fields.price,
            release=_release(parent) or _release(var),
            # The pre-order word lives in the parent's title.
            availability=_availability(
                parent_fields.name, bool(var.get("is_in_stock"))
            ),
            image_url=fields.image_url or parent_fields.image_url,
        )
