"""The product-photograph rules: what ``src`` says, and which photo a group gets.

Pure — :mod:`web.images` touches no database, no network and no configuration,
which is the whole reason it is a module and not four lines inside a template.
The rendering half (that the attributes actually reach the page) lives in
``tests/test_web.py``, over the same fixture as every other page.
"""

from __future__ import annotations

from urllib.parse import parse_qs, urlparse

import pytest

from web import images

SHOPIFY = "https://cdn.shopify.com/s/files/1/0607/files/box.png?v=1778678548"
WOO = "https://fuji-store.fr/wp-content/uploads/2026/05/booster.webp"


def _params(url):
    return parse_qs(urlparse(url).query)


# --- thumbnail() -------------------------------------------------------------


def test_shopify_is_asked_for_a_width():
    """The one rewrite this module makes, and the reason it exists.

    Live, the same photograph is 2.5 MB as served and 92 KB at ``width=240``.
    """
    out = images.thumbnail(SHOPIFY)
    assert _params(out)["width"] == ["240"]
    assert _params(out)["v"] == ["1778678548"], "the cache-buster must survive"
    assert out.startswith("https://cdn.shopify.com/s/files/1/0607/files/box.png?")


def test_width_is_replaced_not_appended():
    """54 stored URLs already carry a width — a shop that linked its own
    thumbnail. Two ``width=`` parameters leave the winner up to the CDN."""
    out = images.thumbnail(SHOPIFY + "&width=60")
    assert _params(out)["width"] == ["240"]


def test_rewriting_keeps_a_blank_parameter():
    """``parse_qsl`` discards ``?v=`` by default, so rebuilding the query around
    the width would hand back a URL the shop never wrote — and ``v`` is the
    cache-buster, so a dropped one can serve a stale photograph."""
    out = images.thumbnail("https://cdn.shopify.com/s/files/1/0/box.png?v=&x=1")
    assert "v=" in out and "x=1" in out and "width=240" in out


def test_rewriting_leaves_the_path_alone():
    """A path with a space or an accent must not be re-encoded into a 404 by a
    round trip through the query parser."""
    url = "https://cdn.shopify.com/s/files/1/0/Booster%20Nuit%20Noire.png?v=9"
    assert images.thumbnail(url).startswith(
        "https://cdn.shopify.com/s/files/1/0/Booster%20Nuit%20Noire.png?")


def test_custom_width():
    assert _params(images.thumbnail(SHOPIFY, 480))["width"] == ["480"]
    assert _params(images.thumbnail(SHOPIFY, images.HERO_WIDTH))["width"] == ["480"]


def test_shopify_on_its_own_domain_is_still_shopify():
    """A store on a custom domain serves the same CDN under its own hostname,
    and the only tell is the path Shopify puts every asset under. 25 live."""
    own = "https://boutique.example/cdn/shop/files/box.png?v=1"
    assert _params(images.thumbnail(own))["width"] == ["240"]
    cloud = "https://boutique.example/cdn/shopifycloud/x/box.png"
    assert _params(images.thumbnail(cloud))["width"] == ["240"]


def test_everything_else_is_untouched():
    """WooCommerce publishes ``-300x300`` variants and they were verified
    working on one shop — but only where the theme registered that size, so the
    rewrite is a guess that 404s into a broken tile elsewhere. Emitted verbatim
    instead; the CSS box and ``loading="lazy"`` hold the page together."""
    assert images.thumbnail(WOO) == WOO
    assert images.thumbnail("https://philibertnet.com/a.jpg") == \
        "https://philibertnet.com/a.jpg"


@pytest.mark.parametrize("value", [None, "", "   "])
def test_no_photo_is_none(value):
    assert images.thumbnail(value) is None


def test_a_scheme_relative_url_is_upgraded_not_refused():
    """``//cdn.shopify.com/…`` carries no scheme to be insecure with and
    resolves to https on an https page, so refusing it would blank a photograph
    that needed two characters. Shopify themes emit this shape, and several
    scrapers store ``img["src"]`` as written rather than through
    ``self.absolute()``."""
    out = images.thumbnail("//cdn.shopify.com/s/files/1/0/box.png?v=4")
    assert out.startswith("https://cdn.shopify.com/")
    assert _params(out)["width"] == ["240"]
    assert images.thumbnail("//boutique.example/img/a.jpg") == \
        "https://boutique.example/img/a.jpg"


def test_non_https_is_refused():
    """Not paranoia about the shops: the fly.io deployment is https, so an http
    image is blocked as mixed content and draws a broken tile. ``None`` renders
    the empty frame, which is the honest picture of "we have no photo"."""
    assert images.thumbnail("http://boutique.example/a.jpg") is None
    assert images.thumbnail("ftp://boutique.example/a.jpg") is None
    assert images.thumbnail("/wp-content/uploads/a.jpg") is None
    assert images.thumbnail("data:image/png;base64,AAAA") is None


# --- is_resizable() ----------------------------------------------------------


def test_is_resizable():
    assert images.is_resizable(SHOPIFY)
    assert images.is_resizable("https://boutique.example/cdn/shop/files/b.png")
    assert not images.is_resizable(WOO)
    assert not images.is_resizable(None)
    assert not images.is_resizable("")


# --- pick() ------------------------------------------------------------------


def _row(pid, url):
    return {"id": pid, "image_url": url}


def test_pick_prefers_a_resizable_member_over_an_earlier_one():
    """The rule that took one board page from 21.4 MB to 7.7 MB.

    Any member's photograph is a correct photograph of the group, so the choice
    is free to be made on weight — and 94 of 98 live groups have a Shopify
    member to make it with.
    """
    rows = [_row(1, WOO), _row(7, SHOPIFY), _row(9, SHOPIFY)]
    assert images.pick(rows) == SHOPIFY
    assert images.pick(rows)  # …and the *earliest* resizable one, id 7
    rows_two_shopify = [_row(9, SHOPIFY + "&late=1"), _row(7, SHOPIFY)]
    assert images.pick(rows_two_shopify) == SHOPIFY


def test_pick_falls_back_to_the_earliest_listing():
    """No resizable member: the lowest id, which is stable for ever. Ranking on
    anything live — cheapest shop, freshest listing — would move the picture
    every time a price did."""
    late = WOO + "?late=1"
    assert images.pick([_row(9, late), _row(3, WOO)]) == WOO


def test_pick_ignores_members_without_a_photo():
    assert images.pick([_row(1, None), _row(2, ""), _row(5, WOO)]) == WOO


def test_pick_is_none_when_nothing_has_a_photo():
    assert images.pick([]) is None
    assert images.pick([_row(1, None), _row(2, "")]) is None


def test_pick_skips_a_member_thumbnail_would_refuse():
    """``pick`` and ``thumbnail`` have to agree on what is usable.

    Ranking on the *host* alone let a resizable-but-unusable URL outrank a
    perfectly good sibling, and the group then rendered an empty frame — which
    is also what "no photo at all" looks like, so the loss was invisible.
    """
    http_shopify = "http://cdn.shopify.com/s/files/1/0/box.png"
    rows = [_row(1, http_shopify), _row(5, WOO)]
    assert images.pick(rows) == WOO


def test_pick_is_none_when_every_member_is_unusable():
    assert images.pick([_row(1, "http://cdn.shopify.com/s/files/1/0/box.png"),
                        _row(2, "/relative/path.jpg")]) is None


def test_pick_still_takes_a_scheme_relative_shopify_member():
    """The other half of the same agreement: what ``thumbnail`` accepts, this
    must be free to choose."""
    rows = [_row(1, WOO), _row(5, "//cdn.shopify.com/s/files/1/0/box.png")]
    assert images.pick(rows) == "//cdn.shopify.com/s/files/1/0/box.png"
    assert images.thumbnail(images.pick(rows)).startswith("https://")


def test_pick_does_not_depend_on_the_order_rows_arrive_in():
    """``canonical_members`` is sorted cheapest-first, so a pick that depended
    on iteration order would change the photograph every time a shop undercut
    another."""
    rows = [_row(4, WOO), _row(2, SHOPIFY), _row(8, WOO + "?x=1")]
    assert images.pick(rows) == images.pick(list(reversed(rows))) == SHOPIFY
