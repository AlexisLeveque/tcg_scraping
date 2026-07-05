"""Project configuration.

Edit this file to enable/disable sites, tweak keywords, or choose which change
events fire. Secrets (the Discord webhook) live in ``.env``, never here.
"""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

from scraper.events import EventType
from scraper.models import Game

# Load .env from this file's directory, so it works regardless of the working
# directory (e.g. when run from cron with cwd=/home/alex).
load_dotenv(Path(__file__).parent / ".env")

# --- sites -----------------------------------------------------------------
# Names must match each scraper's `name` attribute. `python run.py --list`
# shows every registered scraper and which are enabled here.
SITES: list[str] = [
    "ultrajeux",
    "kyzuna",
    "ludisphere",
    "ludiworld",
    "outpost",
    "givet",
    "derivegeek",
    # "philibert" disabled 2026-07-05: Akamai placed this host's IP on its
    # client-reputation denylist (even robots.txt 403s from our IP) after the
    # 5-min cadence flagged it. Re-enabling needs a different egress (proxy /
    # unblocker) or a much gentler, decoupled schedule — see specs/philibert.md.
]

# --- what to track ---------------------------------------------------------
KEYWORDS: list[str] = ["one piece", "pokemon"]
EXCLUDE_KEYWORDS: list[str] = ["event", "evenement", "tournoi"]

# Sealed "card" products (displays, boosters, ETBs, coffrets, decks…) versus
# everything else (singles, sleeves, playmats, accessories, plushes…).
# Deliberately BROAD: a product matching any of these is a card product, routed
# to its game's Discord channel; everything else goes to the "other" channel
# (DISCORD_WEBHOOK_OTHER). Accent-insensitive — see scraper.filters.is_card_product.
# Err on the side of including a keyword: a false positive only sends an item to
# a game channel, a miss drops it into "other".
CARD_KEYWORDS: list[str] = [
    # English
    "display", "booster", "box", "etb", "elite trainer", "bundle", "tin",
    "blister", "collection", "deck", "pack", "carton", "premium",
    "upc", "ultra premium", "build deck", "starter",
    # French / generic
    "coffret", "boite", "presentoir", "tri-pack", "tripack", "demarrage",
]

GAME_KEYWORDS: dict[Game, list[str]] = {
    Game.POKEMON: ["pokemon", "pokémon"],
    Game.ONE_PIECE: ["one piece", "one-piece"],
}

# --- deal detection --------------------------------------------------------
# Per-booster price at/below which a multi-pack item is flagged as a great deal
# (🔥 in the alert). Keyed by currency; items in a currency with no entry are
# never flagged. No FX conversion — each item is judged in its own currency.
GREAT_DEAL_THRESHOLD: dict[str, float] = {"EUR": 7.0, "CHF": 7.0}

# Fallback booster counts when the product name carries no explicit number
# (many Pokémon displays are just "Display - Pokémon - <set> FR"). Each rule is
# (game, [type keywords matched in name/category], booster count); first match
# wins. Price/booster from these is shown as an estimate ("≈ est.") in alerts.
DEAL_PACK_DEFAULTS: list[tuple[Game, list[str], int]] = [
    (Game.POKEMON,   ["display", "presentoir", "boite de boosters", "booster box"], 36),
    (Game.ONE_PIECE, ["display", "presentoir", "boite de boosters", "booster box"], 24),
    (Game.POKEMON,   ["etb", "elite trainer"], 9),
    # Tins (Pokémon). "mini tin" must precede "tin" — first match wins, and a
    # mini tin's name also contains "tin". Counts are typical, not exact (tin
    # contents vary), so they surface as estimates ("≈ est.").
    (Game.POKEMON,   ["mini tin"], 2),
    (Game.POKEMON,   ["tin"], 4),
]

# --- curated deal channels -------------------------------------------------
# Two extra Discord channels (one per game) that surface ONLY the products the
# owner actively wants to buy. A product is routed here — in ADDITION to its
# normal per-game card channel — when it is orderable (preorder / in stock),
# French, and matches a rule below. Each rule is (product-type, max price) where
# the type is one of: "display", "etb", "upc", "booster6" (a 6-booster pack),
# "duopack" (a 2-booster pack); a ``None`` max price means "at any price".
# Prices are compared 1:1 across EUR and CHF (no FX). See scraper/deal_alert.py.
DEAL_ALERT_RULES: dict[Game, list[tuple[str, float | None]]] = {
    Game.POKEMON: [
        ("display", 210.0),
        ("etb", 65.0),
        ("upc", None),        # every UPC, at any price
        ("booster6", 37.0),
    ],
    Game.ONE_PIECE: [
        ("display", 160.0),
        ("duopack", 12.0),
    ],
}

# Which change events trigger a notification.
ENABLED_EVENTS: set[EventType] = {
    EventType.NEW,
    EventType.PRICE_APPEARED,
    EventType.PRICE_CHANGED,
    EventType.PREORDER_OPEN,
    EventType.RELEASED,
    EventType.BACK_IN_STOCK,
}

# --- HTTP behaviour --------------------------------------------------------
REQUEST_TIMEOUT = 15      # seconds per request
RETRIES = 3               # retry attempts on 429/5xx
RATE_LIMIT_DELAY = 1.0    # seconds between requests (be polite)

# --- paths -----------------------------------------------------------------
BASE_DIR = Path(__file__).parent
STATE_DIR = BASE_DIR / "state"
LOG_DIR = BASE_DIR / "logs"

# --- logging ---------------------------------------------------------------
LOG_LEVEL = os.environ.get("LOG_LEVEL", "INFO")  # override via .env for debugging
LOG_MAX_BYTES = 1_000_000   # rotate the log file at ~1 MB
LOG_BACKUP_COUNT = 5        # keep this many rotated files

# --- secrets (from .env) ---------------------------------------------------
# Three Discord channels. Card products (CARD_KEYWORDS) are split by game:
# Pokémon → DISCORD_WEBHOOK_POKEMON, One Piece → DISCORD_WEBHOOK_ONE_PIECE.
# Everything else (singles, accessories…) goes to DISCORD_WEBHOOK_OTHER,
# regardless of game. For backward compatibility the Pokémon channel falls back
# to the legacy DISCORD_WEBHOOK if its game-specific var is unset. A channel
# whose webhook is unset is skipped with a warning (the others still work).
DISCORD_WEBHOOK_POKEMON: str | None = os.environ.get(
    "DISCORD_WEBHOOK_POKEMON"
) or os.environ.get("DISCORD_WEBHOOK")
DISCORD_WEBHOOK_ONE_PIECE: str | None = os.environ.get("DISCORD_WEBHOOK_ONE_PIECE")
DISCORD_WEBHOOK_OTHER: str | None = os.environ.get("DISCORD_WEBHOOK_OTHER")
# Two curated "deal" channels (one per game): a matching product (see
# DEAL_ALERT_RULES) is ALSO posted here. Optional — an unset webhook is skipped.
DISCORD_WEBHOOK_POKEMON_DEALS: str | None = os.environ.get(
    "DISCORD_WEBHOOK_POKEMON_DEALS"
)
DISCORD_WEBHOOK_ONE_PIECE_DEALS: str | None = os.environ.get(
    "DISCORD_WEBHOOK_ONE_PIECE_DEALS"
)
