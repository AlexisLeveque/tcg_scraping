#!/usr/bin/env python3
"""
UltraJeux pre-sale scraper — One Piece, Pokémon, Riftbound.
Tracks seen products in presales_state.json and only prints new ones.
"""

import json
import re
import sys
import unicodedata
from datetime import datetime
from pathlib import Path

import requests
from bs4 import BeautifulSoup

BASE_URL = "https://www.ultrajeux.com"
PRESALE_URL = f"{BASE_URL}/cat.php?cat=0&jeu=0&preco=1"
STATE_FILE = Path(__file__).parent / "presales_state.json"
DISCORD_WEBHOOK = "https://discord.com/api/webhooks/1507393980021739663/9Cp-HFZYT9y7baYGXOCx6NxRVl3xCnebIOTolLDb-cVKuSrjexKz8evgg_VYWj4eeyrK"

KEYWORDS = ["one piece", "pokemon"]
EXCLUDE_KEYWORDS = ["event", "evenement", "tournoi"]

# Embed colour per game
GAME_COLORS = {
    "pokemon":   0xF1C40F,   # yellow
    "one piece": 0xE74C3C,   # red
}

HEADERS = {
    "User-Agent": "Mozilla/5.0 (X11; Linux x86_64; rv:109.0) Gecko/20100101 Firefox/115.0",
}


def load_state() -> dict:
    if STATE_FILE.exists():
        with open(STATE_FILE) as f:
            data = json.load(f)
        # Migrate old format: seen_ids list → products dict
        if "seen_ids" in data and "products" not in data:
            data["products"] = {pid: {"price": None} for pid in data.pop("seen_ids")}
        return data
    return {"products": {}, "last_run": None}


def save_state(state: dict):
    with open(STATE_FILE, "w") as f:
        json.dump(state, f, indent=2, ensure_ascii=False)


def _normalize(text: str) -> str:
    return unicodedata.normalize("NFD", text).encode("ascii", "ignore").decode("ascii").lower()


def is_target(name: str, category: str) -> bool:
    text = _normalize(name + " " + category)
    if any(kw in text for kw in EXCLUDE_KEYWORDS):
        return False
    return any(kw in text for kw in KEYWORDS)


def extract_id(url: str) -> str | None:
    m = re.search(r"produit-(\d+)-", url)
    return m.group(1) if m else None


def parse_page(html: str) -> list[dict]:
    soup = BeautifulSoup(html, "html.parser")
    products = []

    for block in soup.select("div.block_produit"):
        cat_tag = block.select_one("span.main_bloc_article_titre a")
        category = cat_tag.get_text(strip=True) if cat_tag else ""

        title_tag = block.select_one("p.titre a")
        if not title_tag:
            continue
        name = title_tag.get_text(strip=True)
        href = title_tag.get("href", "")
        product_id = extract_id(href)
        if not product_id:
            continue

        if not is_target(name, category):
            continue

        # Price: prefer the actual price span, fall back to "Prix Bientôt Disponible"
        prix_p = block.select_one("p.prix")
        if prix_p:
            price_span = prix_p.select_one("span.prix")
            if price_span:
                price = price_span.get_text(strip=True)
            else:
                tpc = prix_p.select_one("span.titre_pourcent")
                price = tpc.get_text(strip=True) if tpc else prix_p.get_text(strip=True)
        else:
            price = "N/A"

        dispo = block.select_one("p.disponibilite b")
        release = dispo.get_text(strip=True) if dispo else "N/A"

        products.append({
            "id": product_id,
            "name": name,
            "category": category,
            "price": price,
            "release": release,
            "url": f"{BASE_URL}/{href}",
        })

    return products


def has_no_price(price: str | None) -> bool:
    if not price or price == "N/A":
        return True
    n = _normalize(price)
    return "bientot" in n or "disponible" in n


def game_color(name: str, category: str) -> int:
    text = (name + " " + category).lower()
    for kw, color in GAME_COLORS.items():
        if kw in text:
            return color
    return 0x3498DB  # default blue


def _send_discord_embeds(products: list[dict], header: str):
    embeds = [
        {
            "title": p["name"],
            "url": p["url"],
            "color": game_color(p["name"], p["category"]),
            "fields": [
                {"name": "Catégorie", "value": p["category"], "inline": True},
                {"name": "Prix",      "value": p["price"],    "inline": True},
                {"name": "Sortie",    "value": p["release"],  "inline": True},
            ],
        }
        for p in products
    ]

    # Discord allows max 10 embeds per message
    for i in range(0, len(embeds), 10):
        chunk = embeds[i:i + 10]
        payload = {"username": "UltraJeux Pre-sales", "embeds": chunk}
        if i == 0:
            payload["content"] = header
        resp = requests.post(DISCORD_WEBHOOK, json=payload, timeout=10)
        resp.raise_for_status()


def send_discord(products: list[dict]):
    _send_discord_embeds(
        products,
        f"**{len(products)} nouvelle(s) pré-commande(s) — One Piece / Pokémon / Riftbound**",
    )


def send_discord_price_appeared(products: list[dict]):
    _send_discord_embeds(
        products,
        f"**{len(products)} pré-commande(s) avec un prix disponible ! — One Piece / Pokémon / Riftbound**",
    )


def scrape_all() -> list[dict]:
    all_products = []
    page = 1

    while True:
        url = f"{PRESALE_URL}&page={page}"
        resp = requests.get(url, headers=HEADERS, timeout=15)
        resp.raise_for_status()

        soup = BeautifulSoup(resp.text, "html.parser")
        if not soup.select("div.block_produit"):
            break

        all_products.extend(parse_page(resp.text))

        if not soup.select_one("a[title='Page Suivante']"):
            break
        page += 1

    return all_products


def main():
    state = load_state()
    products_state = state.get("products", {})
    now = datetime.now().strftime("%Y-%m-%d %H:%M")

    print(f"[{now}] Fetching UltraJeux pre-sales (One Piece / Pokémon / Riftbound)...")

    try:
        products = scrape_all()
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)

    new_products = []
    price_appeared = []

    for p in products:
        pid = p["id"]
        if pid not in products_state:
            new_products.append(p)
        elif has_no_price(products_state[pid].get("price")) and not has_no_price(p["price"]):
            price_appeared.append(p)

    if not new_products and not price_appeared:
        print("No new pre-sale products or price updates found.")

    if new_products:
        print(f"\n{'=' * 60}")
        print(f"  {len(new_products)} NEW PRE-SALE PRODUCT(S)")
        print(f"{'=' * 60}\n")
        for p in new_products:
            print(f"  [{p['category']}]")
            print(f"  {p['name']}")
            print(f"  Price   : {p['price']}")
            print(f"  Release : {p['release']}")
            print(f"  URL     : {p['url']}")
            print()
        try:
            send_discord(new_products)
            print("Discord notification sent (new products).")
        except Exception as e:
            print(f"Discord notification failed: {e}", file=sys.stderr)

    if price_appeared:
        print(f"\n{'=' * 60}")
        print(f"  {len(price_appeared)} PRODUCT(S) NOW HAVE A PRICE")
        print(f"{'=' * 60}\n")
        for p in price_appeared:
            print(f"  [{p['category']}]")
            print(f"  {p['name']}")
            print(f"  Price   : {p['price']}")
            print(f"  Release : {p['release']}")
            print(f"  URL     : {p['url']}")
            print()
        try:
            send_discord_price_appeared(price_appeared)
            print("Discord notification sent (price appeared).")
        except Exception as e:
            print(f"Discord notification failed: {e}", file=sys.stderr)

    # Persist full current product list with their prices
    for p in products:
        products_state[p["id"]] = {"price": p["price"]}
    state["products"] = products_state
    state["last_run"] = datetime.now().isoformat()
    save_state(state)


if __name__ == "__main__":
    main()
