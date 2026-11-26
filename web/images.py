"""Product photographs: where they come from, and how they are asked for.

The fleet already records one — ``Product.image_url``, persisted into
``products.image_url`` by :func:`scraper.history.record_run`, on 10,647 of the
11,666 listings live. Nothing here fetches, stores or resizes anything: the
pages **hotlink the retailer's own URL**, and this module only decides what
that URL should say.

Not caching them is the deliberate half, and the argument for it is thinner
now than when it was made. It used to be decisive: the site also ran on fly.io,
over a *mirror baked into the Docker image* — 7 MB, replaced wholesale every
night, which is exactly what let that machine suspend at
``min_machines_running = 0``, and a thumbnail cache is a few hundred megabytes
that would have had to be baked in and rebuilt beside it. That host was retired
on 2026-09-01, so what is left is smaller: nothing is fetched, so nothing can be
stale or need invalidating, and no reader has asked. The retailers' CDNs were
checked for hotlink protection before this was written (a cross-origin
``Referer`` against Shopify and four different shop hosts: 200 every time).

There is now a real case for revisiting it, which there was not before: one shop
answers a *browser* 403 on the same URL curl gets a 200 for (``ludiworld``, see
``docs/web.md``), and a cache is the only thing that would fix that tile. Not
urgent — it is 17 tiles on one page — but it is no longer argued away by the
deployment.

What *is* a real problem is that shops serve **originals**. One Shopify tripack
photo in the live catalogue is 2.5 MB, and fifty of those on one page of the
board is not a page. So :func:`thumbnail` asks for a width — but only where the
answer is documented rather than guessed:

* **Shopify** (6,641 of 10,647 stored URLs, 62%) takes a ``width=`` parameter on
  its CDN, and the same 2.5 MB photo comes back at 92 KB. That is the whole
  reason this module exists.
* **WooCommerce** is the second family and is *not* rewritten, though it looks
  like it could be: WordPress publishes ``-300x300`` variants beside the
  original, and one was verified working (66 KB → 11 KB). It only exists when
  the theme registered that size, under a name that varies, so the rewrite is a
  guess that 404s into a broken tile on the shops that do not have it. Same line
  the price-increase policy and the orderability gate draw: only the provable
  case. Everything that is not Shopify is emitted verbatim and held to size by
  the CSS box and ``loading="lazy"`` instead.
"""

from __future__ import annotations

from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

#: The width asked of the CDNs that take one. 240 CSS pixels is twice the
#: widest box any template gives a thumbnail, so it still looks right on a
#: phone's 2× screen — which is the device this site was built for.
THUMB_WIDTH = 240

#: …and for the one photo on ``/p/{id}``, which is shown at ~180px.
HERO_WIDTH = 480

#: The product boards' cards (``/`` and ``/?non_classes=1``), whose photo fills
#: a card ~170–230 CSS pixels wide, so ~400 device pixels on a 2× phone screen.
#: 240 would be upscaled there and read soft.
CARD_WIDTH = 400


def _is_shopify(parsed) -> bool:
    """Is this Shopify's image CDN, under either of the two names it uses?

    Most stores serve from ``cdn.shopify.com`` outright (6,616 live). A store
    on a custom domain serves the same CDN through its own hostname, where the
    only tell is the ``/cdn/shop/`` path Shopify puts every asset under (25
    live) — so the host test alone would miss them.
    """
    host = parsed.netloc.lower()
    if host == "cdn.shopify.com" or host.endswith(".shopify.com"):
        return True
    return "/cdn/shop/" in parsed.path or "/cdn/shopifycloud/" in parsed.path


def thumbnail(url: str | None, width: int = THUMB_WIDTH) -> str | None:
    """The URL to put in ``src``, sized where the host allows it.

    Returns ``None`` for a missing image *and for anything not served over
    https*, which is not paranoia about the shops: the public site is https (the
    Funnel terminates TLS), so an http image is blocked as mixed content and
    renders as a broken tile rather than as nothing. A ``None`` renders the empty frame instead,
    which is the honest picture of "we have no photo for this". Every one of the
    10,647 stored URLs is https today, so this refuses nothing live — it is
    there for the site that adds one.

    A **scheme-relative** ``//host/path`` is *upgraded* rather than refused. It
    is not the case the guard is for — it carries no scheme to be insecure with,
    and on an https page it resolves to https — and it is a shape the catalogue
    can really produce: Shopify themes emit it, and several scrapers store
    ``img["src"]`` as the page wrote it rather than through ``self.absolute()``.
    Refusing it would blank a photograph that only needed two characters.

    Anything that is not Shopify comes back untouched; see the module docstring
    for why the WooCommerce rewrite is not attempted.
    """
    if not url:
        return None
    url = url.strip()
    parsed = urlparse(url)
    if parsed.scheme == "" and parsed.netloc:
        parsed = parsed._replace(scheme="https")
        url = urlunparse(parsed)
    if parsed.scheme != "https" or not parsed.netloc:
        return None
    if not _is_shopify(parsed):
        return url
    # ``width`` is *replaced*, never appended: 54 stored URLs already carry one
    # (a shop that linked its own thumbnail), and two ``width=`` parameters
    # leave which one wins up to the CDN. ``v=`` and everything else is kept —
    # it is the cache-busting stamp, and dropping it serves a stale photo.
    # ``keep_blank_values`` for the same reason: ``?v=`` is a parameter the shop
    # wrote, and ``parse_qsl`` discards it by default, so rebuilding the query
    # without it would quietly hand back a *different* URL than the one stored.
    query = [(k, v) for k, v in parse_qsl(parsed.query, keep_blank_values=True)
             if k != "width"]
    query.append(("width", str(width)))
    return urlunparse(parsed._replace(query=urlencode(query)))


def is_resizable(url: str | None) -> bool:
    """Can this host be asked for a thumbnail rather than for the original?

    Today that means Shopify and only Shopify — see :func:`thumbnail` for why
    the WooCommerce equivalent is not attempted. It is a named predicate rather
    than an inline test because :func:`pick` has to *choose* on it, not merely
    rewrite with it.
    """
    if not url:
        return False
    return _is_shopify(urlparse(url.strip()))


def pick(rows) -> str | None:
    """The one photograph that stands for a group of listings.

    A canonical product is the same physical thing at up to 55 shops (median 9
    on the live board), so it has that many photographs of it and the page shows
    one. Any of them is a *correct* photograph by the definition of the group,
    which is what leaves this choice free to be made on other grounds — and it
    earns something on the way: a tile that plainly does not match its
    neighbours is the visible tell of a wrong group, the ``coffret`` / ``case``
    identity failure ``CLAUDE.md`` documents, showing itself for the first time
    rather than being inferred from a price spread.

    The pick is made on **weight**, then on **stability**:

    1. Prefer a member whose host takes a width (:func:`is_resizable`), and this
       is not a nicety. Shops serve originals and one page of the grouped board
       is 100 tiles: choosing the earliest listing regardless put 25 of 98
       groups on a resizable host and weighed **21.4 MB**, median 160 KB a tile.
       94 of those same 98 groups have a Shopify member available, and taking it
       costs nothing, because it is a photograph of the same product.
    2. Then the lowest ``products.id`` — the earliest listing the fleet ever
       recorded for the group. Ranking on anything *live* (the cheapest shop,
       the freshest listing) would move the picture as prices and stock move, so
       the same product would look different from one load to the next.

    Both halves are deterministic, which is the property that matters: the
    photograph changes only when the group's membership does.

    A member :func:`thumbnail` would refuse is **skipped**, not ranked. The two
    functions must agree on what counts as usable or this one can hand back a
    URL the other turns into ``None``, and the group then renders an empty frame
    while a perfectly good photograph sits on the next listing along — the
    failure being invisible, since an empty frame is also what "no photo at all"
    looks like. The test is `thumbnail` itself rather than a second copy of its
    rules, so the two cannot drift: whatever it learns to refuse next, this
    skips.

    ``rows`` is any iterable of mappings carrying ``id`` and ``image_url``.
    """
    # ``not is_resizable`` first, so False (resizable) sorts ahead of True.
    best, best_url = None, None
    for row in rows:
        url = row["image_url"]
        if not url or thumbnail(url) is None:
            continue
        rank = (not is_resizable(url), row["id"])
        if best is None or rank < best:
            best, best_url = rank, url
    return best_url
