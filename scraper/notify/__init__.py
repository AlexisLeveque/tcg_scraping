"""Notification channels. Add a channel = add one Notifier subclass."""

from .base import Notifier
from .console import ConsoleNotifier
from .discord import DiscordNotifier

__all__ = ["Notifier", "ConsoleNotifier", "DiscordNotifier"]
