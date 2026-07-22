"""Discord webhook notifier: one embed per product, grouped by event type.

The webhook URL is supplied per channel (alerts are split by game — see
``cli.py``), loaded from ``.env`` by config. If it's unset the notifier is a
no-op with a warning, so the rest of the run still works (console output,
state) without a webhook.
"""

from __future__ import annotations

import logging
import re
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

# Pretty site names for the embed header/footer (fallback: name.title()).
SITE_NAMES: dict[str, str] = {
    "ultrajeux": "UltraJeux",
    "kyzuna": "Kyzuna",
    "ludisphere": "Ludisphere",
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
    (``scraper/alarm.py``), which wraps it best-effort."""
    payload: dict = {"username": username, "embeds": embeds}
    if content is not None:
        payload["content"] = content
    resp = requests.post(webhook_url, json=payload, timeout=10)
    resp.raise_for_status()


class DiscordNotifier(Notifier):
    def __init__(
        self,
        webhook_url: str | None,
        username: str = "TCG Watch",
        event_filter: Callable[[Event], bool] | None = None,
    ):
        self.webhook_url = webhook_url
        self.username = username
        # Optional predicate to select which events this channel handles. Lets
        # one webhook receive card products and another the rest (see cli.py).
        self.event_filter = event_filter

    def _embed(self, event: Event) -> dict:
        p = event.product
        site = _site_label(p.site)
        emoji = EVENT_EMOJI.get(event.type, "🔔")
        flag = _flag(p)

        # Price: show a strikethrough old → new when it changed.
        old_price = (event.previous or {}).get("price")
        if event.type == EventType.PRICE_CHANGED and old_price and old_price != p.price:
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
            "author": {"name": f"{site} — {event.label} !"},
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
