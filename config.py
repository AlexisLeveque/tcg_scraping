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
]

# --- what to track ---------------------------------------------------------
KEYWORDS: list[str] = ["one piece", "pokemon"]
EXCLUDE_KEYWORDS: list[str] = ["event", "evenement", "tournoi"]

# Sealed "card" products (displays, boosters, ETBs, coffrets, decks…) versus
# everything else (singles, sleeves, playmats, accessories, plushes…).
# Deliberately BROAD: a product matching any of these is treated as a card
# product and routed to the main Discord channel; everything else goes to the
# secondary channel (DISCORD_WEBHOOK_OTHER). Accent-insensitive — see
# scraper.filters.is_card_product. Err on the side of including a keyword: a
# false positive only sends an item to the main channel, a miss loses it there.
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
# Main channel: card products (CARD_KEYWORDS). Secondary channel: everything
# else. If DISCORD_WEBHOOK_OTHER is unset, non-card events are skipped with a
# warning (the main channel still works).
DISCORD_WEBHOOK: str | None = os.environ.get("DISCORD_WEBHOOK")
DISCORD_WEBHOOK_OTHER: str | None = os.environ.get("DISCORD_WEBHOOK_OTHER")
