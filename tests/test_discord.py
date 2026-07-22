from scraper.events import Event, EventType
from scraper.models import Availability, Game, Product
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
