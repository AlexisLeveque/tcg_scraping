"""Human-readable terminal output, grouped by event type."""

from __future__ import annotations

from ..deals import format_price
from ..events import Event
from .base import Notifier


class ConsoleNotifier(Notifier):
    def notify(self, events: list[Event]) -> None:
        if not events:
            print("No new products or changes found.")
            return

        for event_type, group in self.group_by_type(events).items():
            label = group[0].label
            print(f"\n{'=' * 60}")
            print(f"  {len(group)} × {label.upper()}")
            print(f"{'=' * 60}\n")
            for event in group:
                p = event.product
                print(f"  [{p.site} · {p.category or p.game.value}]")
                print(f"  {p.name}")
                print(f"  Price   : {p.price or 'N/A'}")
                deal = p.raw.get("deal")
                if deal:
                    ppp = format_price(deal.price_per_pack, deal.currency)
                    est = " (≈ est.)" if deal.estimated else ""
                    flag = " 🔥 BON PLAN" if deal.is_great_deal else ""
                    print(f"  Per pack: {ppp} / booster{est}{flag}")
                print(f"  Release : {p.release or 'N/A'}")
                if event.previous and event.type.value.startswith("price"):
                    print(f"  Was     : {event.previous.get('price') or 'N/A'}")
                print(f"  URL     : {p.url}")
                print()
