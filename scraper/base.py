"""The scraper contract.

A site is a subclass of :class:`BaseScraper` that sets ``name`` / ``base_url`` and
implements :meth:`fetch`. That is the *only* thing a site author writes — game
detection, filtering, dedup, change detection, and notification are all handled by
the core engine. See ADDING_A_SITE.md for the step-by-step.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Iterable
from urllib.parse import urljoin

from bs4 import BeautifulSoup

from .http import HttpClient
from .models import Game, Product


class SiteClosed(Exception):
    """The site is deliberately serving no catalogue right now.

    Raised by a :meth:`BaseScraper.fetch` that positively identified a shop as
    *temporarily closed by its own owner* — not broken, not blocking us. The
    motivating case is ``hakucards``, a one-person Shopify store whose owner
    re-enables Shopify's merchant password gate whenever he has nothing to sell
    and lifts it when stock lands; while it is up, ``/products.json`` answers
    401 with an empty body. That is a *normal* state for that shop, recurring
    for days at a time, and the runner treats it as such: the run is abandoned
    with no state write, no events, and **no entry in** ``RunResult.reports`` —
    the same shape as the runner's throttle and active-hours skips — so the
    recorded timing is left alone and no alarm can fire. A closure does end an
    outage, though: the alarm side reads it as a recovery, and the status board
    is told separately (``RunResult.closed``) so it shows the shop as closed and
    clears any failure on record (see :func:`scraper.runner._safe_run_one`).

    Why an exception rather than yielding nothing. On a site that sets
    :attr:`BaseScraper.absence_means_unavailable`, an empty yield is *not*
    neutral — the runner reads every previously-seen product as missing and
    rewrites it ``OUT_OF_STOCK``, so each closure would silently mark the whole
    catalogue sold out and the re-opening would alert every product at once as
    ``BACK_IN_STOCK``. Raising abandons the run *before* that bookkeeping, which
    is the only way the two states stay distinct: absence **within a catalogue
    the shop actually served** means sold out, while a closed shop means we
    learned nothing and must touch nothing. It is also what
    ``absence_means_unavailable``'s own contract already demands — that a site
    raise rather than yield a partial list on any fetch problem.

    Since 2026-10-03 the runner also refuses a *wholly* empty yield over a
    non-empty state (``runner.EmptyCatalogue``), so the flood above can no
    longer happen — but that path is a **failure** (red board, alarm). A shop
    that is legitimately empty for a while still has to say so with this.

    Reserve it for a *positively identified* closure (here: HTTP 401 on the
    JSON endpoint). Never raise it as a catch-all: a genuine 403, 500 or
    timeout must still reach the runner's per-site handler and alarm, or a
    site that is truly broken goes quiet instead of going red.
    """


class BaseScraper(ABC):
    #: Unique, stable site id, e.g. "ultrajeux". Used in state files and config.
    name: str = ""
    #: Site root, used to resolve relative links via :meth:`absolute`.
    base_url: str = ""
    #: If the whole site/section is a single game, set this and the runner will
    #: apply it to every product whose game is left as OTHER.
    game_hint: Game | None = None
    #: If the whole site sells one language (e.g. a Japanese-import store), set
    #: this ("fr" / "en" / "jp") and the runner applies it to every product that
    #: doesn't set its own. Without it, an untagged name is assumed French (see
    #: :func:`scraper.filters.is_french`), which would wrongly route imports into
    #: the French-only deal channels.
    language_hint: str | None = None
    #: Sites hosted by the same provider share that provider's *per-IP* rate
    #: limit, so throttling each retailer's own host independently is not enough
    #: once sites are scraped in parallel: 8 workers hitting 8 different Shopify
    #: stores at once still look like one client bursting at Shopify's shared
    #: edge, which answers 429 for *every* store at once. Set this to a provider
    #: id (e.g. ``"shopify"``) and every scraper sharing it queues behind one
    #: rate-limit clock instead of one per host — exactly the pacing a serial run
    #: used to give them for free. Leave ``None`` for a retailer on its own
    #: infrastructure; those keep full parallelism.
    throttle_group: str | None = None
    #: Some CDNs fingerprint the **TLS handshake** and refuse ``requests``
    #: whatever headers it sends — the block is decided before a header is read,
    #: so no User-Agent or header tweak can lift it. Set this to a curl_cffi
    #: browser profile (e.g. ``"chrome"``) and this site alone is fetched with
    #: that browser's real TLS/HTTP2 fingerprint (``curl_cffi``, in
    #: ``requirements.txt``); leave ``None`` for every ordinary site, which then
    #: stays on plain ``requests``. Reach for it only with evidence — the tell is
    #: the *same* URL from the *same* IP answering 403/429 to ``requests`` and 200
    #: to curl seconds apart. It cannot help against an IP-level ban, nor against
    #: a long-window volume counter (there the only lever is fewer requests).
    impersonate: str | None = None
    #: Most sites list a sold-out product as out of stock, so a product missing
    #: from a run is a *fetch gap* (a dropped page, a cache hiccup) and the runner
    #: keeps its last snapshot rather than losing the dedup history. A few shops
    #: instead **hide** unavailable products from the catalogue entirely
    #: (WooCommerce's "hide out of stock items" setting), which inverts that
    #: reading: there, absence is the out-of-stock signal itself. Set this True and
    #: the runner marks any previously-seen product missing from the run as
    #: ``OUT_OF_STOCK`` instead of preserving it verbatim — so the restock alerts
    #: as ``BACK_IN_STOCK`` (or ``PREORDER_OPEN``) when it reappears, which it
    #: otherwise would not do at all if it came back at its old price.
    #:
    #: Only set it on a site whose ``fetch()`` returns the **complete** catalogue
    #: every run and raises (rather than yielding a partial list) on any fetch
    #: problem — otherwise a truncated run silently marks the shortfall sold out.
    absence_means_unavailable: bool = False
    #: Whether this site's products go into ``state/history.db``. Off only for a
    #: site that is not a shop — whose "listings" are links to someone else's
    #: product (``pokecop``'s Amazon invitations) — so it never appears on the
    #: price website as a retailer or fills the review queue.
    record_history: bool = True
    #: Whether an empty ``fetch()`` is a legitimate answer for this site. Off by
    #: default: the runner fails a run that returns nothing while the state knows
    #: products (``runner.EmptyCatalogue``), since a stale selector or an anti-bot
    #: page looks exactly like that. On only for a site whose ``fetch()`` already
    #: validates the payload and whose *content* can genuinely be empty — pokecop
    #: yields only the invitations open right now, and "none open" is real. Such a
    #: site must also mean it the other way: with ``absence_means_unavailable``,
    #: the empty run is what records every invitation as closed.
    empty_catalogue_ok: bool = False

    def __init__(self, http: HttpClient):
        self.http = http
        #: Ids of products the shop has **locked** this run — listed, priced and
        #: even "in stock", but not buyable by the public (a WordPress password
        #: on the product page: the cart refuses it with "Ce produit est protégé
        #: par mot de passe"). Filled by the platform helper that can see the
        #: lock (:func:`scraper.woocommerce.iter_products`), never by a site
        #: plugin; the runner grades these ``COMING_SOON``, so they stay silent
        #: under ``NOTIFY_ONLY_ORDERABLE`` and alert as an ordinary transition
        #: the run the shop lifts the lock. Per instance, and a scraper is
        #: instantiated per run, so nothing carries over between runs.
        self.locked_ids: set[str] = set()

    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__(**kwargs)
        # Catch misconfigured scrapers early (concrete subclasses must set name).
        if not getattr(cls, "__abstractmethods__", None) and not cls.name:
            raise TypeError(f"{cls.__name__} must define a non-empty `name`")

    # --- helpers available to every scraper -------------------------------

    def _fetch_kwargs(self, kwargs: dict) -> dict:
        """Apply this scraper's fetching policy to an outgoing request.

        The two class attributes below are the whole reason a site must fetch
        through these helpers rather than reaching for ``self.http`` directly:
        bypassing them silently drops the browser TLS fingerprint *and* the
        shared throttle clock. That is not a hypothetical — ``onepiece-cards``
        called ``self.http.get_json`` and was the only Shopify site to earn a
        429 in the 2026-07-29 sweep, while twenty peers on ``impersonate``
        fetched fine from the same IP in the same seconds.
        """
        kwargs.setdefault("throttle_group", self.throttle_group)
        kwargs.setdefault("impersonate", self.impersonate)
        return kwargs

    def get(self, url: str, **kwargs) -> str:
        """Fetch a URL and return its text body."""
        return self.http.get_text(url, **self._fetch_kwargs(kwargs))

    def get_json(self, url: str, **kwargs):
        """Fetch a URL and decode it as JSON (same policy as :meth:`get`).

        Prefer this to ``json.loads(self.get(url))`` — it says what it means and
        is one call. The **exception** is a site that needs to *catch* a decode
        failure (a Cloudflare interstitial served with HTTP 200 is the usual
        reason) and treat it as the end of pagination rather than a site
        failure: the error type raised here depends on the transport — plain
        ``requests`` and ``curl_cffi`` (:attr:`impersonate`) do not raise the
        same class — whereas ``json.loads`` always raises
        ``json.JSONDecodeError``. Such a site should decode explicitly and
        guard that one type; ``sites/vcollect.py`` and
        ``sites/pika_boutique.py`` do.
        """
        return self.http.get_json(url, **self._fetch_kwargs(kwargs))

    def soup(self, html: str) -> BeautifulSoup:
        return BeautifulSoup(html, "html.parser")

    def absolute(self, href: str) -> str:
        """Resolve a possibly-relative href against ``base_url``."""
        return urljoin(self.base_url + "/", href)

    # --- the one method site authors implement ----------------------------

    @abstractmethod
    def fetch(self) -> Iterable[Product]:
        """Scrape the site and yield :class:`Product` instances.

        Just scrape and parse. Return everything you find that looks like a
        product; the core engine filters by keyword/game. Set ``id``, ``name``
        and ``url`` at minimum, and ``price`` / ``availability`` when available
        so change detection works.
        """
        raise NotImplementedError
