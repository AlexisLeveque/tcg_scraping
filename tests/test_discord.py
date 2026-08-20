from types import SimpleNamespace

import pytest

from scraper.events import Event, EventType
from scraper.models import Availability, Game, Product
from scraper.notify import discord as discord_notify
from scraper.notify.discord import DiscordNotifier, _domain, _flag, _site_label


def _p(**kw):
    base = dict(id="1", name="X", url="https://ludisphere.fr/products/x", site="ludisphere")
    base.update(kw)
    return Product(**base)


def test_flag_from_name():
    assert _flag(_p(name="One Piece OP17 Display 24 boosters - JCC FR")) == "🇫🇷"
    assert _flag(_p(name="Boite 24 boosters One Piece OP08 (EN)")) == "🇬🇧"
    assert _flag(_p(name="Booster Box JP")) == "🇯🇵"
    assert _flag(_p(name="Coffret sans langue")) == ""


def test_flag_from_name_recognises_chinese():
    # Sites that sell FR/JP/CN side by side (vcollect) set no language_hint, so
    # the flag has to come from the name — matching scraper/filters.py, which
    # reads the same strings to decide the product isn't French.
    assert _flag(_p(name="Display Gem Pack Vol.5 CBB5C : Chinois")) == "🇨🇳"
    assert _flag(_p(name="Coffret Pokémon Eevee Gift Box [CN]")) == "🇨🇳"
    assert _flag(_p(name="Pokemon First Partner Vol 2 - Chinese")) == "🇨🇳"
    assert _flag(_p(name="Pokémon Import Asie CHN")) == "🇨🇳"


def test_flag_prefers_explicit_language_over_name():
    # An import store's titles carry no tag; the site language supplies it.
    assert _flag(_p(name="Mega Brave Booster Box", language="jp")) == "🇯🇵"


def test_flag_covers_the_asian_import_codes():
    # Figuyatta tags CN/KR variants, which the name heuristic never matched.
    assert _flag(_p(name="Pokémon – Tripack Gem Pack (CN)", language="cn")) == "🇨🇳"
    assert _flag(_p(name="Pokémon – Booster (KR)", language="kr")) == "🇰🇷"


def test_site_label_and_domain():
    assert _site_label("ultrajeux") == "UltraJeux"
    assert _site_label("unknown") == "Unknown"
    assert _domain("https://www.ultrajeux.com/produit-1.html") == "ultrajeux.com"


def test_embed_has_rich_structure():
    p = _p(
        name="One Piece OP17 Display 24 boosters - JCC FR",
        game=Game.ONE_PIECE,
        category="One Piece",
        price="138.00 €",
        availability=Availability.PREORDER,
        image_url="https://img/x.jpg",
    )
    embed = DiscordNotifier(None)._embed(Event(EventType.PREORDER_OPEN, p))

    assert embed["author"]["name"] == "Ludisphere — Précommande ouverte !"
    assert embed["title"].startswith("🔔 🇫🇷")
    assert embed["url"] == p.url
    assert embed["thumbnail"]["url"] == p.image_url
    assert embed["footer"]["text"] == "Ludisphere • ludisphere.fr"
    assert "timestamp" in embed
    names = [f["name"] for f in embed["fields"]]
    assert names == ["🏪 Site", "🏷️ Catégorie", "📦 Statut", "💴 Prix", "🔗 Lien"]
    statut = next(f["value"] for f in embed["fields"] if f["name"] == "📦 Statut")
    assert statut == "🔔 Précommande"
    lien = next(f for f in embed["fields"] if f["name"] == "🔗 Lien")
    assert lien["value"] == f"[Voir le produit]({p.url})" and lien["inline"] is False


def test_embed_price_change_shows_old_and_new():
    p = _p(price="120.00 €")
    embed = DiscordNotifier(None)._embed(
        Event(EventType.PRICE_CHANGED, p, previous={"price": "149.00 €"})
    )
    prix = next(f["value"] for f in embed["fields"] if f["name"] == "💴 Prix")
    assert prix == "~~149.00 €~~ → **120.00 €**"


def test_embed_shows_old_price_when_the_drop_was_merged_in():
    """A product that re-opened *and* dropped is one alert led by the re-opening,
    so the strikethrough has to follow the merged price change — otherwise
    collapsing the pair would quietly cost the reader the old price."""
    p = _p(price="120.00 €", availability=Availability.PREORDER)
    event = Event(
        EventType.PREORDER_OPEN,
        p,
        previous={"price": "149.00 €", "availability": "out_of_stock"},
        merged=(EventType.PRICE_CHANGED,),
    )

    embed = DiscordNotifier(None)._embed(event)

    prix = next(f["value"] for f in embed["fields"] if f["name"] == "💴 Prix")
    assert prix == "~~149.00 €~~ → **120.00 €**"
    assert (
        embed["author"]["name"]
        == "Ludisphere — Précommande ouverte + Changement de prix !"
    )


class _Recorder:
    """Stands in for send_embeds, recording each message posted."""

    def __init__(self):
        self.calls = []

    def __call__(self, url, username, embeds, *, content=None):
        self.calls.append({"embeds": embeds, "content": content})


def _events(n: int) -> list[Event]:
    return [
        Event(EventType.PREORDER_OPEN, _p(id=str(i), name=f"Produit {i}"))
        for i in range(n)
    ]


def test_per_product_sends_one_message_each_with_no_header(monkeypatch):
    """The deal channels react to a push notification, and Discord reads the
    message content when there is one — a "3 × Précommande ouverte" header would
    put the event type on the lock screen instead of the product name. With no
    content, the push falls back to the embed title, which leads with the name."""
    recorder = _Recorder()
    monkeypatch.setattr(discord_notify, "send_embeds", recorder)

    DiscordNotifier("http://hook", per_product=True).notify(_events(3))

    assert len(recorder.calls) == 3
    assert all(call["content"] is None for call in recorder.calls)
    assert all(len(call["embeds"]) == 1 for call in recorder.calls)
    titles = [call["embeds"][0]["title"] for call in recorder.calls]
    assert [t.split()[-1] for t in titles] == ["0", "1", "2"]


def test_grouped_mode_still_batches_under_a_header(monkeypatch):
    """The per-game channels are scanned, not reacted to, and far too
    high-volume for a message per product — they keep the grouped layout."""
    recorder = _Recorder()
    monkeypatch.setattr(discord_notify, "send_embeds", recorder)

    DiscordNotifier("http://hook").notify(_events(3))

    assert len(recorder.calls) == 1
    assert recorder.calls[0]["content"] == "🔔 **3 × Précommande ouverte**"
    assert len(recorder.calls[0]["embeds"]) == 3


def test_one_failed_message_does_not_drop_the_rest(monkeypatch):
    """A request per product is many more chances to hit a 5xx / reset / timeout,
    and the runner catches notifier exceptions per *notifier* — so an unguarded
    loop would drop every product still queued behind the first failure."""
    sent: list[str] = []

    def flaky(url, username, embeds, *, content=None):
        title = embeds[0]["title"]
        if "1" in title:
            raise RuntimeError("connection reset")
        sent.append(title)

    monkeypatch.setattr(discord_notify, "send_embeds", flaky)

    DiscordNotifier("http://hook", per_product=True).notify(_events(3))

    # Products 0 and 2 still went out; only the broken one was lost.
    assert [t.split()[-1] for t in sent] == ["0", "2"]


def test_rate_limited_message_is_retried_once(monkeypatch):
    """A short 429 is worth sleeping off inside the run."""
    slept: list[float] = []
    responses = [
        SimpleNamespace(
            status_code=429,
            headers={},
            json=lambda: {"retry_after": 0.7},
            raise_for_status=lambda: None,
        ),
        SimpleNamespace(status_code=204, raise_for_status=lambda: None),
    ]
    posted: list[dict] = []

    def fake_post(url, json, timeout):
        posted.append(json)
        return responses[len(posted) - 1]

    monkeypatch.setattr(discord_notify.requests, "post", fake_post)
    monkeypatch.setattr(discord_notify.time, "sleep", slept.append)

    discord_notify.send_embeds("http://hook", "TCG Watch", [{"title": "x"}])

    assert len(posted) == 2 and posted[0] == posted[1]
    assert slept == [0.7]


def test_a_long_rate_limit_is_not_retried_at_all(monkeypatch):
    """Sleeping less than Discord asked earns a second 429 for certain: the retry
    would buy nothing and cost the wait. The next cron run is the retry."""
    resp = SimpleNamespace(
        status_code=429, headers={}, json=lambda: {"retry_after": 600}
    )
    assert discord_notify._retry_delay(resp) is None

    slept: list[float] = []
    posted: list[dict] = []

    def fake_post(url, json, timeout):
        posted.append(json)
        return SimpleNamespace(
            status_code=429,
            headers={},
            json=lambda: {"retry_after": 600},
            raise_for_status=lambda: (_ for _ in ()).throw(RuntimeError("429")),
        )

    monkeypatch.setattr(discord_notify.requests, "post", fake_post)
    monkeypatch.setattr(discord_notify.time, "sleep", slept.append)

    with pytest.raises(RuntimeError):
        discord_notify.send_embeds("http://hook", "TCG Watch", [{"title": "x"}])

    assert len(posted) == 1, "no pointless second POST"
    assert slept == [], "and no pointless sleep"


def test_retry_delay_falls_back_to_the_header(monkeypatch):
    """A Cloudflare edge 429 answers with HTML, not Discord's JSON — the standard
    Retry-After header is all there is to read."""
    html = SimpleNamespace(
        status_code=429,
        headers={"Retry-After": "2"},
        json=lambda: (_ for _ in ()).throw(ValueError("not json")),
    )
    assert discord_notify._retry_delay(html) == 2.0

    nothing = SimpleNamespace(
        status_code=429,
        headers={},
        json=lambda: (_ for _ in ()).throw(ValueError("not json")),
    )
    assert discord_notify._retry_delay(nothing) == 1.0


def test_every_registered_site_has_a_pretty_name():
    """SITE_NAMES must cover every scraper, so no alert falls back to .title().

    The fallback only reads well for a one-word name: it renders the separators
    a scraper id may contain ("Gentlemen_Du_Jeu", "Shop-Tcg") and lowercases
    initialisms ("Eldartcg"), and this label leads the embed's author line and
    footer on every alert. Adding a site therefore means adding a line to
    SITE_NAMES; this is what says so when it is forgotten.
    """
    from scraper.registry import all_scrapers

    missing = sorted(set(all_scrapers()) - set(discord_notify.SITE_NAMES))
    assert not missing, f"add these to SITE_NAMES: {missing}"


def test_pretty_names_do_not_outlive_their_scraper():
    """And the table must not accumulate names for sites that no longer exist."""
    from scraper.registry import all_scrapers

    stale = sorted(set(discord_notify.SITE_NAMES) - set(all_scrapers()))
    assert not stale, f"remove these from SITE_NAMES: {stale}"
