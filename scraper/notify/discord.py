"""Discord webhook notifier: one embed per product.

The webhook URL is supplied per channel (alerts are split by game — see
``cli.py``), loaded from ``.env`` by config. If it's unset the notifier is a
no-op with a warning, so the rest of the run still works (console output,
state) without a webhook.

Two layouts, chosen per channel with ``per_product``:

* **Grouped** (default, the per-game channels) — embeds batched by event type
  under a ``🔔 3 × Précommande ouverte`` header. Right for a channel you scan.
* **Per product** (the curated deal channels) — one message per product, the
  embed alone with no header. Discord's push notification reads the message's
  ``content`` when there is one and falls back to the embed title otherwise, so
  dropping the header is what puts the *product name* on the lock screen instead
  of "Précommande ouverte" — verified live on 2026-08-05. It also keeps the
  channel free of a text line duplicating the card right beneath it.
"""

from __future__ import annotations

import logging
import re
import time
from datetime import datetime, timezone
from typing import Callable
from urllib.parse import urlparse

import requests

from ..deals import format_price
from ..events import Event, EventType
from ..models import Availability, Game, Product
from .base import Notifier

logger = logging.getLogger(__name__)

DEAL_COLOR = 0x2ECC71           # green — overrides the game color for great deals

GAME_COLORS: dict[Game, int] = {
    Game.POKEMON: 0xF1C40F,    # yellow
    Game.ONE_PIECE: 0xE74C3C,  # red
}
DEFAULT_COLOR = 0x3498DB        # blue

MAX_EMBEDS_PER_MESSAGE = 10     # Discord hard limit

# Longest we'll ever sleep on a 429 before retrying once (seconds). Discord's
# webhook bucket is narrow (~5 requests / 2s) and per-product messages can reach
# it, but the run is on a 5-minute cron: a bounded pause is worth it, a long one
# is not — the next run is the real retry.
MAX_RETRY_AFTER = 5.0

# Pretty site names for the embed header/footer — the retailer's own spelling,
# which is what a reader recognises when deciding where to buy.
#
# The `name.title()` fallback (see `_site_label`) is only right for a one-word
# name: it renders the separators a scraper id is allowed to contain, so
# `gentlemen_du_jeu` came out as "Gentlemen_Du_Jeu", `poke_geek` as "Poke_Geek"
# and `shop-tcg` as "Shop-Tcg", and it lowercases initialisms ("Eldartcg" for
# EldarTCG). Every registered site is listed here so no alert shows one of
# those; keep adding a line when adding a site, and `tests/test_discord.py`
# fails if one is missed.
SITE_NAMES: dict[str, str] = {
    "2nains": "Les 2 Nains",
    "all4play": "All4Play",
    "allofgeek": "All of Geek",
    "antretemps": "L'Antre Temps",
    "badaboom": "Badaboom Jeux",
    "blazingtail": "BlazingTail",
    "boostrclub": "BoostrClub",
    "bullesdepions": "Bulles de Pions",
    "cardframes": "CardFrames",
    "cardlabtcg": "CardLabTCG",
    "cardsity": "Cardsity",
    "catscollectibles": "Cats Collectibles",
    "curiouspop": "CuriousPop",
    "derivegeek": "DeriveGeek",
    "destocktcg": "DestockTCG",
    "displayz": "Displayz",
    "dracaugames": "DracauGames",
    "ecardstore": "E-Card Store",
    "eldartcg": "EldarTCG",
    "fantasysphere": "Fantasy Sphere",
    "figuyatta": "Figuyatta",
    "fuji-store": "Fuji-Store",
    "gamesavenue": "Games Avenue",
    "gentlemen_du_jeu": "Les Gentlemen du Jeu",
    "givet": "Givet Jouer",
    "gmcardsandtoys": "GM Cards & Toys",
    "hakucards": "HakuCards",
    "hasardludique": "Hasard Ludique",
    "hikaru": "Hikaru Distribution",
    "hitndrop": "Hit'n'Drop",
    "ironshop": "IronShop",
    "japanresell": "JapanResell",
    "japondemande": "Jap'On Demande",
    "kairyu": "Kairyu",
    "kiracartes": "Kira Cartes",
    "konobacards": "Konoba Cards",
    "kurostar": "Kurostar",
    "kyzuna": "Kyzuna",
    "lacryptedujeu": "La Crypte du Jeu",
    "laguildedescartes": "La Guilde des Cartes",
    "lantredepo": "L'Antre Dépôt",
    "lebordelmagique": "Le Bordel Magique",
    "lecercledujeu": "Le Cercle du Jeu",
    "lecoindesbarons": "Le Coin des Barons",
    "lectorshop": "LectorShop",
    "lemaitredejeux": "Le Maître de Jeux",
    "lemantcg": "Léman TCG",
    "lerepairedelexie": "Le Repaire de Lexie",
    "lerepaireducollectionneur": "Le Repaire du Collectionneur",
    "lerepairedudragon": "Le Repaire du Dragon",
    "lerepairetcg": "Le Repaire TCG",
    "lesdesgivres": "Les Dés Givrés",
    "ludifolie": "Ludifolie",
    "ludisphere": "Ludisphere",
    "ludiworld": "LudiWorld",
    "ludotrotter": "Ludotrotter",
    "luxcards": "LuxCards",
    "masterset": "MasterSet",
    "masteryeti": "MasterYeti",
    "mgsshop": "MGS Shop",
    "minotaurejeux": "MinotaureJeux",
    "monpokestore": "MonPokeStore",
    "nexthobby": "NextHobby",
    "nippontcg": "Nippon TCG",
    "onepiece-cards": "OnePiece-Cards",
    "outpost": "Outpost Brussels",
    "parkage": "Parkage",
    "philibert": "Philibert",
    "pika_boutique": "Pika Boutique",
    "play-in": "Play-in",
    "plazatcg": "PlazaTCG",
    "poke_geek": "Poke-Geek",
    "pokecop": "Pokecop",
    "pokemagique": "TanchoCards (ex-PokéMagique)",
    "pokemoms": "PokeMoms",
    "pokemoncarte": "PokemonCarte",
    "pokemonshop": "PokemonShop",
    "pokuji": "Pokuji",
    "relictcg": "RelicTCG",
    "royaltcg": "RoyalTCG",
    "sakuro": "Sakuro",
    "shop-tcg": "Shop-TCG",
    "snooop": "Snooop",
    "sortileges": "Sortilèges",
    "tcgspeed": "TCGSpeed",
    "thal_tcg": "Thal-TCG",
    "tradingcardsxxx": "TradingCardsXXX",
    "troll2jeux": "Troll2Jeux",
    "uchotaku": "Uchotaku",
    "ukiritcg": "UkiriTCG",
    "ultrajeux": "UltraJeux",
    "variantes": "Variantes",
    "vcollect": "Vcollect",
    "vegastore": "VegaStore",
}

# An emoji per event type, shown in the embed title and header.
EVENT_EMOJI: dict[EventType, str] = {
    EventType.NEW: "🆕",
    EventType.PRICE_APPEARED: "💴",
    EventType.PRICE_CHANGED: "💱",
    EventType.PREORDER_OPEN: "🔔",
    EventType.RELEASED: "🎉",
    EventType.BACK_IN_STOCK: "📦",
}

# French availability labels with a status icon, for the "Statut" field.
AVAILABILITY_LABELS: dict[Availability, str] = {
    Availability.PREORDER: "🔔 Précommande",
    Availability.COMING_SOON: "🔜 Bientôt disponible",
    Availability.IN_STOCK: "✅ En stock",
    Availability.OUT_OF_STOCK: "❌ Épuisé",
    Availability.UNKNOWN: "—",
}

# Detect a language flag from the product name (e.g. "… OP08 (EN)", "JCC FR").
_LANG_FLAGS: list[tuple[re.Pattern, str]] = [
    (re.compile(r"\b(FR|VF|FRA|FRANCAIS|FRANÇAIS)\b", re.I), "🇫🇷"),
    (re.compile(r"\b(EN|VO|ENG|ANGLAIS)\b", re.I), "🇬🇧"),
    (re.compile(r"\b(JP|JAP|JPN|JAPONAIS)\b", re.I), "🇯🇵"),
    # Chinese imports are a real share of the import stores' catalogues, tagged
    # either with the full word or a bracketed code ("… : Chinois", "… [CN]").
    # Kept in step with scraper/filters.py, which reads the same strings to
    # decide whether a product is French.
    (re.compile(r"\b(CN|CHN|CHINOIS(?:ES?)?|CHINESE)\b", re.I), "🇨🇳"),
]


# Explicit product/site language codes (see BaseScraper.language_hint).
_CODE_FLAGS = {
    "fr": "\U0001f1eb\U0001f1f7",
    "en": "\U0001f1ec\U0001f1e7",
    "jp": "\U0001f1ef\U0001f1f5",
    "cn": "\U0001f1e8\U0001f1f3",
    "kr": "\U0001f1f0\U0001f1f7",
    # cardframes is a German shop and sets language="de" on most of its
    # catalogue; without an entry here _flag short-circuits on the truthy
    # language and skips the name heuristic too, so every German product
    # rendered with no flag at all.
    "de": "\U0001f1e9\U0001f1ea",
}


def _flag(product: Product) -> str:
    """Return a language flag emoji for the product, or ''.

    A language set by the scraper/site hint wins over the name heuristic — an
    import store's titles carry no tag at all.
    """
    if product.language:
        return _CODE_FLAGS.get(product.language, "")
    for pattern, flag in _LANG_FLAGS:
        if pattern.search(product.name):
            return flag
    return ""


def _site_label(site: str) -> str:
    return SITE_NAMES.get(site, site.title())


def _domain(url: str) -> str:
    return urlparse(url).netloc.removeprefix("www.")


def _retry_delay(resp) -> float | None:
    """Seconds to wait before retrying a 429, or ``None`` to not retry at all.

    Discord answers a webhook 429 with a JSON ``retry_after``; a *Cloudflare
    edge* 429 answers with HTML and only the standard ``Retry-After`` header, so
    both are read before falling back to a second.

    A delay longer than :data:`MAX_RETRY_AFTER` returns ``None`` rather than a
    clamped one: sleeping less than we were asked earns a second 429 for certain,
    so the "retry" would buy nothing and cost the wait. The next cron run is the
    real retry.
    """
    delay: float | None = None
    try:
        delay = float(resp.json().get("retry_after"))
    except Exception:  # non-JSON body, missing key, unparseable value
        delay = None
    if delay is None:
        try:
            delay = float(resp.headers.get("Retry-After"))
        except (AttributeError, TypeError, ValueError):
            delay = None
    if delay is None:
        delay = 1.0
    if delay > MAX_RETRY_AFTER:
        return None
    return max(0.0, delay)


def send_embeds(
    webhook_url: str,
    username: str,
    embeds: list[dict],
    *,
    content: str | None = None,
) -> None:
    """POST one Discord message (``username`` + up to 10 ``embeds``, optional
    ``content`` header). Raises on HTTP failure — the single place the raw
    webhook call lives, shared by the product notifier and the alarm channel
    (``scraper/alarm.py``), which wraps it best-effort.

    A short 429 is slept off once and retried, because a burst of per-product
    messages can reach Discord's webhook bucket. A long one is left to raise —
    see :func:`_retry_delay`.
    """
    payload: dict = {"username": username, "embeds": embeds}
    if content is not None:
        payload["content"] = content
    resp = requests.post(webhook_url, json=payload, timeout=10)
    if resp.status_code == 429:
        delay = _retry_delay(resp)
        if delay is None:
            logger.warning(
                "Discord rate-limited (429) for longer than %.0fs — not retrying "
                "this run", MAX_RETRY_AFTER,
            )
        else:
            logger.warning("Discord rate-limited (429) — retrying in %.1fs", delay)
            time.sleep(delay)
            resp = requests.post(webhook_url, json=payload, timeout=10)
    resp.raise_for_status()


class DiscordNotifier(Notifier):
    def __init__(
        self,
        webhook_url: str | None,
        username: str = "TCG Watch",
        event_filter: Callable[[Event], bool] | None = None,
        per_product: bool = False,
        streaming: bool = False,
    ):
        self.webhook_url = webhook_url
        self.username = username
        # Optional predicate to select which events this channel handles. Lets
        # one webhook receive card products and another the rest (see cli.py).
        self.event_filter = event_filter
        # One message per product, no grouping header — see the module docstring
        # for why the curated deal channels want that and the per-game ones don't.
        self.per_product = per_product
        # Called per site as each one finishes rather than once at the end of the
        # run — see Notifier.streaming. Set on the push-notification channels.
        self.streaming = streaming

    def _embed(self, event: Event) -> dict:
        p = event.product
        site = _site_label(p.site)
        emoji = EVENT_EMOJI.get(event.type, "🔔")
        flag = _flag(p)

        # Price: show a strikethrough old → new when it changed. Reads every
        # change the alert stands for, not just the primary one: when a price
        # drop is folded into a pre-order re-opening, that drop is exactly what
        # the reader needs to see.
        old_price = (event.previous or {}).get("price")
        if EventType.PRICE_CHANGED in event.types and old_price and old_price != p.price:
            price = f"~~{old_price}~~ → **{p.price or '—'}**"
        else:
            price = f"**{p.price}**" if p.price else "—"

        fields = [
            {"name": "🏪 Site", "value": site, "inline": True},
            {
                "name": "🏷️ Catégorie",
                "value": p.category or p.game.value.replace("_", " ").title(),
                "inline": True,
            },
            {
                "name": "📦 Statut",
                "value": AVAILABILITY_LABELS.get(p.availability, "—"),
                "inline": True,
            },
            {"name": "💴 Prix", "value": price, "inline": True},
        ]
        deal = p.raw.get("deal")
        if deal:
            ppp = format_price(deal.price_per_pack, deal.currency)
            est = " (≈ est.)" if deal.estimated else ""
            value = f"**{ppp}** / booster{est}"
            if deal.is_great_deal:
                value += " 🔥 **BON PLAN**"
            fields.append(
                {"name": "💰 Prix / booster", "value": value, "inline": True}
            )
        if p.release:
            fields.append({"name": "📅 Sortie", "value": p.release, "inline": True})
        fields.append(
            {"name": "🔗 Lien", "value": f"[Voir le produit]({p.url})", "inline": False}
        )

        great_deal = bool(deal and deal.is_great_deal)
        fire = "🔥 " if great_deal else ""
        title = f"{fire}{emoji} {flag + ' ' if flag else ''}{p.name}".strip()
        embed = {
            # Every change this alert covers: "Précommande ouverte + Baisse de
            # prix !" rather than two separate cards for the same product.
            "author": {"name": f"{site} — {' + '.join(event.labels)} !"},
            "title": title[:256],
            "url": p.url,
            "color": DEAL_COLOR if great_deal else GAME_COLORS.get(p.game, DEFAULT_COLOR),
            "fields": fields,
            "footer": {"text": f"{site} • {_domain(p.url)}"},
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
        if p.image_url:
            embed["thumbnail"] = {"url": p.image_url}
        return embed

    def notify(self, events: list[Event]) -> None:
        if self.event_filter is not None:
            events = [e for e in events if self.event_filter(e)]
        if not events:
            return
        if not self.webhook_url:
            logger.warning(
                "No webhook for %s — skipping Discord notification (%d event(s)).",
                self.username,
                len(events),
            )
            return

        messages = 0
        if self.per_product:
            # No content header: the embed title (which leads with the product
            # name) is what Discord then shows in the push notification.
            for event in events:
                try:
                    send_embeds(
                        self.webhook_url, self.username, [self._embed(event)]
                    )
                except Exception:
                    # One message per product must also mean one *failure* per
                    # product. The runner catches notifier exceptions per
                    # notifier, so letting this propagate would drop every
                    # product still queued behind it — and with a request per
                    # product there are many more chances to hit a 5xx, a reset
                    # or a timeout than the grouped layout ever had.
                    logger.exception(
                        "Discord: failed to send %r — skipping it, continuing "
                        "with the rest", event.product.name,
                    )
                    continue
                messages += 1
            logger.info(
                "Discord: sent %d/%d event(s), one message each.",
                messages, len(events),
            )
            return

        for event_type, group in self.group_by_type(events).items():
            label = group[0].label
            emoji = EVENT_EMOJI.get(event_type, "🔔")
            header = f"{emoji} **{len(group)} × {label}**"
            embeds = [self._embed(e) for e in group]
            for i in range(0, len(embeds), MAX_EMBEDS_PER_MESSAGE):
                chunk = embeds[i : i + MAX_EMBEDS_PER_MESSAGE]
                send_embeds(
                    self.webhook_url, self.username, chunk,
                    content=header if i == 0 else None,
                )
                messages += 1
        logger.info(
            "Discord: sent %d event(s) in %d message(s).", len(events), messages
        )
