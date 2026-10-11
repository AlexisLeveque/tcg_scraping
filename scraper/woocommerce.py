"""Shared WooCommerce **Store API** helper.

A WordPress/WooCommerce shop exposes a public, unauthenticated Store API at
``/wp-json/wc/store/v1/products`` that returns everything a
:class:`~scraper.models.Product` needs as JSON — so those sites parse no HTML at
all. Thirteen of them are implemented here (``lecercledujeu``, ``lantredepo``,
``all4play``, ``lecoindesbarons``, ``2nains``, ``lemaitredejeux``, …), and every
one needs the same guarded pagination loop and the same minor-unit price
conversion. Keep both here once, exactly as :mod:`scraper.shopify` does for the
other big family, so a new WooCommerce site cannot ship without the guards:

- **``max_pages`` bound** — an endpoint that ignores ``?page`` and keeps
  answering a full page (WAF, edge cache) would otherwise spin an unbounded
  request loop.
- **non-JSON guard** — a 200 whose body is a Cloudflare challenge or a cached
  HTML error page is never an empty catalogue, and must not be read as one.
- **non-array guard** — the Store API answers with a JSON *array*; a body that
  parses but isn't one (an error object, an API change) would raise
  ``AttributeError`` deep in a site's parser.
- **empty-first-page guard** — for a listing that is never legitimately empty,
  an empty page 1 is a broken query or a cold cache, not a state.

Usage — one listing, or several::

    for item in iter_products(self, LIST_URL, strict=True, allow_empty=False):
        product = self._parse_item(item)

What stays in each site: which listings to fetch (and why those cover the
catalogue), the availability mapping — the pre-order tell differs per shop, see
below — and how the game is attributed.

Strict and lenient sites
------------------------
``strict`` is not a style preference, it follows from
:attr:`~scraper.base.BaseScraper.absence_means_unavailable`. A shop that *hides*
sold-out products makes absence the out-of-stock signal, so the runner records
any product missing from a run as ``OUT_OF_STOCK``. A silently-truncated
response would then mark the shortfall sold out and alert the lot as
``BACK_IN_STOCK`` next run — so those sites must fail loudly (red on the status
board, alarm after ``ALARM_MIN_FAILING_HOURS``) rather than yield a
partial catalogue. ``strict=True`` raises on everything above; ``strict=False``
logs and stops paginating, which is only safe where the site's state does not
depend on the catalogue being complete.

Availability is deliberately *not* shared
-----------------------------------------
Every shop signals a pre-order differently and the difference is load-bearing:
``lecercledujeu`` swaps ``add_to_cart.text`` to "Précommandez maintenant" (a
pre-order plugin), ``lecoindesbarons`` renders a "Précommande <date>" badge on
exactly its ``is_on_backorder`` items, ``2nains`` marks them with a bare
``pre-commandes`` category term and nothing else, and ``lantredepo`` has only a
name prefix. The one rule they share — check the pre-order signal *before*
``is_in_stock``, since a backordered or pre-orderable item also reports
``is_in_stock: True`` — is documented on each ``_availability``.
"""

from __future__ import annotations

import html
import json
import logging
from collections.abc import Iterable
from dataclasses import dataclass, field

from .base import BaseScraper

logger = logging.getLogger(__name__)

# The Store API's server-enforced cap (per_page=200 is rejected with HTTP 400
# rest_invalid_param); also our stop signal — a page shorter than this is the
# last one, so a single-page listing costs exactly one request.
PAGE_SIZE = 100

# Hard ceiling on pages *per listing*. The biggest listing in the project is a
# couple of hundred products, so this is generous headroom while still bounding
# the loop if the endpoint ever ignores ?page.
MAX_PAGES = 10

# The fields a Product actually uses. Trimming matters at 288 runs/day — the
# untrimmed payload runs ~11.5 KB per product, nearly all of it `description`.
#
# `images` is requested WHOLE on purpose: the nested form `images.src` is
# accepted and then returns "images": [] for every product, which is a silent
# way to lose every alert thumbnail rather than a saving.
#
# `is_password_protected` is read by `iter_products` itself, not by a site: see
# `_note_lock`.
FIELDS = (
    "id,name,permalink,prices,is_in_stock,is_on_backorder,categories,images,"
    "is_password_protected"
)


def iter_products(
    scraper: BaseScraper,
    url_template: str,
    *,
    params: dict | None = None,
    strict: bool = False,
    allow_empty: bool = True,
    page_size: int = PAGE_SIZE,
    max_pages: int = MAX_PAGES,
    what: str | None = None,
) -> Iterable[dict]:
    """Yield raw Store API product dicts from one listing, page by page.

    ``url_template`` is formatted with ``page_size``, ``page`` and anything in
    ``params`` — the latter for a site that fetches several listings off one
    template (``params={"slug": "pokemon"}``), e.g.::

        "https://shop.example/wp-json/wc/store/v1/products?category={slug}"
        "&orderby=id&order=asc&per_page={page_size}&page={page}"

    ``orderby=id&order=asc`` is worth including on any listing that can exceed
    one page: the default ordering is by date/menu-order, which a merchant edit
    can shift *between* two page requests, silently moving a product across the
    page boundary. Ids are immutable, so consecutive pages can neither overlap
    nor leave a gap.

    Stops at the first short page. ``what`` names the listing in log and error
    messages ("category=pokemon"); it defaults to the URL template.

    With ``strict=True`` every anomaly raises :class:`ValueError`; otherwise
    they are logged and end the listing cleanly — see the module docstring for
    which a site should choose.

    ``allow_empty=False`` additionally rejects an empty first page, for a
    listing that is never legitimately empty. It raises **regardless of**
    ``strict``: the caller is asserting this listing always has products, so an
    empty one is a broken query or a cold cache rather than the partial read
    ``strict`` arbitrates. A lenient site can therefore still fail hard here —
    that is the point of passing the flag.
    """
    label = what or url_template

    def fail(message: str, suffix: str, cause: Exception | None = None) -> None:
        """Raise (``strict``) or log, per the module docstring."""
        if strict:
            raise ValueError(f"{scraper.name}: {message}") from cause
        logger.warning("[%s] %s; %s", scraper.name, message, suffix)

    for page in range(1, max_pages + 1):
        url = url_template.format(page_size=page_size, page=page, **(params or {}))
        try:
            data = json.loads(scraper.get(url))
        except json.JSONDecodeError as exc:
            # A 200 that isn't JSON is a WAF challenge or a cached HTML error
            # page, never an empty catalogue.
            fail(f"non-JSON response for {url}", "stopping pagination", exc)
            return
        if not isinstance(data, list):
            fail(
                f"expected a JSON array from {url}, got {type(data).__name__}",
                "stopping pagination",
            )
            return
        if not data:
            if page == 1 and not allow_empty:
                # Unconditional: the caller has told us this listing always has
                # products, so an empty one is a broken query or a cold cache.
                raise ValueError(
                    f"{scraper.name}: empty catalogue for {label} from {url}"
                )
            return  # a later page running out is ordinary pagination

        for item in data:
            _note_lock(scraper, item)
            yield item

        if len(data) < page_size:
            return

    fail(
        f"{label} hit the {max_pages}-page cap",
        "catalogue may be truncated",
    )


def _note_lock(scraper: BaseScraper, item: dict) -> None:
    """Record ``item`` in ``scraper.locked_ids`` if the shop has locked it.

    A product behind a WordPress password is served by the Store API exactly
    like any other — ``is_in_stock: true``, ``is_purchasable: true``, a price —
    and the cart then refuses it to anyone without the password. minotaurejeux's
    30 ans Ultra Premium alerted as an in-stock deal that way (2026-10-11), so
    the lock is read here, once, for every WooCommerce site, rather than in each
    site's own availability mapping. The runner turns it into ``COMING_SOON``.

    A site may still *drop* locked items it knows are not products at all —
    ``uchotaku`` password-protects per-customer reservation pages and filters
    them out in ``_is_reservation``. That is scoping out a class, which a plugin
    may do; everything else locked is a real product held back, and is kept and
    graded here.

    Matched against ``Product.id`` by the runner, so it relies on the site using
    the Store API id unchanged as its product id — every WooCommerce site does
    (``parse_common_fields`` builds it that way).

    An absent field (an older WooCommerce, or a site whose ``_fields`` does not
    build on :data:`FIELDS`) reads as unlocked — exactly the behaviour before
    this existed, so it can only ever silence a product, never a whole shop.
    """
    locked = getattr(scraper, "locked_ids", None)
    if locked is None:
        return
    product_id = item.get("id")
    if product_id and item.get("is_password_protected") is True:
        locked.add(str(product_id))


def format_price(prices: dict | None, *, default_currency: str = "EUR") -> str | None:
    """Format a Store API ``prices`` block, or ``None`` when there is no price.

    The API reports money in **minor units as a string**, with the scale in the
    same block: ``{"price": "2750", "currency_minor_unit": 2}`` is 27,50. The
    currency is taken from ``currency_code`` when present, else
    ``default_currency`` — pass the shop's own (``"CHF"`` for the Swiss shops)
    so a trimmed or partial ``prices`` block can't silently relabel francs as
    euros.

    The string carries the currency because :func:`scraper.deals.parse_price`
    reads it back off there to judge the item against the right threshold — a
    Swiss item must be measured against the CHF figures, not the euro ones —
    and each currency is written the way its shops write it: ``"27,50 €"``,
    ``"49.90 CHF"``.

    ``price`` is the *current* price: already the discounted one on a sale item,
    with the original left in ``regular_price``.

    An absent or non-positive amount yields ``None`` — "no price yet" rather
    than a 0 € deal. That keeps :mod:`scraper.diff` and :mod:`scraper.deals`
    agreeing about what counts as a price; passing a zero through would fire a
    bogus PRICE_APPEARED now and a bogus "drop" when the real price lands.

    An amount that is *present but unparseable* deliberately **raises** instead
    (as the thirteen hand-rolled copies this replaced all did, via an unguarded
    ``int()``). Swallowing it would be the worse failure by far: every product
    on the site would quietly report "no price yet" — no price events, no deal
    detection, no per-booster line — while the status board stayed green and
    nothing alarmed. A shop that starts serving decimal prices or has its price
    field corrupted by a plugin should show red, which is exactly what the
    ``strict`` sites' ``fetch()`` contract is for.
    """
    prices = prices or {}
    minor = prices.get("price")
    # The Store API's documented "no price set" forms. Checked before the parse
    # so they stay a state rather than an error.
    if minor in (None, "", "0", 0):
        return None
    # Anything else must be a number; see the docstring on why this may raise.
    minor = int(minor)
    # A zero written some other way ("000"), or a negative amount, is not a
    # price anyone can act on.
    if minor <= 0:
        return None

    try:
        minor_unit = int(prices.get("currency_minor_unit", 2))
    except (TypeError, ValueError):
        minor_unit = 2
    if minor_unit < 0:
        minor_unit = 2

    currency = prices.get("currency_code") or default_currency
    major, fraction = divmod(minor, 10 ** minor_unit)
    if currency == "EUR":
        return f"{major},{fraction:0{minor_unit}d} €"
    return f"{major}.{fraction:0{minor_unit}d} {currency}"


@dataclass
class CommonFields:
    """The site-agnostic half of a Store API product, extracted and validated."""

    id: str
    name: str
    url: str
    price: str | None
    #: Every category name, joined — never just ``categories[0]``. A product
    #: routinely carries several ("Accessoires, Dés, …, One Piece (TCG)"), and
    #: two different consumers read this one field: the keyword gate
    #: (:func:`scraper.filters.is_target`) needs the game and deal detection
    #: needs the product type, so dropping either half breaks one of them.
    category: str
    image_url: str | None
    #: The raw ``categories`` entries, for the attribution and exclusion rules
    #: that stay with the site.
    categories: list[dict] = field(default_factory=list)
    #: Their slugs, which is what those rules actually match on.
    slugs: set[str] = field(default_factory=set)


def parse_common_fields(
    item: dict,
    scraper: BaseScraper,
    *,
    default_currency: str = "EUR",
) -> CommonFields | None:
    """Extract the fields every WooCommerce site reads, or ``None`` to skip.

    Returns ``None`` — skip the product rather than emit junk — when:

    - there is no ``id``: nothing stable to dedup on, or
    - there is no ``permalink``. It would resolve to ``base_url + "/"``, the
      shop homepage, so the product would alert with a link that goes nowhere
      useful — the worst outcome for a hot pre-order the reader is trying to
      buy within minutes, and the same call
      :func:`scraper.shopify.parse_common_fields` makes about a missing
      ``handle``. The Store API always populates it, so this is a defensive
      guard rather than a live case.

    Names and category names are **HTML-unescaped**: the Store API escapes them
    (``&#8211;`` for the en dash, ``&rsquo;``, ``&amp;``), and an escaped name
    reaches the keyword gate, the deal rules and the Discord card alike.

    Every string field is read as ``x or ""``, not ``x, ""``: a key present
    with a JSON ``null`` returns ``None`` from ``.get(k, "")``, and
    ``html.unescape(None)`` / ``urljoin(base, None)`` both raise — out of
    ``fetch()``, discarding every product already yielded for that site. The
    API always populates these, so it is a defensive guard rather than a live
    case.

    What stays with the site is everything that genuinely differs: the
    availability mapping, the game attribution, the release date (most shops
    bury it in ``description``, which doubles the payload and is unreliable
    where it exists) and the language.
    """
    product_id = item.get("id")
    if not product_id:
        return None

    permalink = item.get("permalink")
    if not permalink:
        return None

    categories = item.get("categories") or []
    images = item.get("images") or []
    src = images[0].get("src") if images else None

    return CommonFields(
        id=str(product_id),
        name=html.unescape(item.get("name") or ""),
        url=scraper.absolute(permalink),
        price=format_price(item.get("prices"), default_currency=default_currency),
        category=", ".join(
            html.unescape(c.get("name") or "") for c in categories
        ),
        image_url=scraper.absolute(src) if src else None,
        categories=categories,
        slugs={c.get("slug") or "" for c in categories},
    )
