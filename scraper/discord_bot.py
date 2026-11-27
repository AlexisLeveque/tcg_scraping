"""Minimal Discord **bot** REST client — the one place a bot token is used.

Every other Discord path in this project is an outbound *webhook* (see
``notify/discord.py``), which is write-only and can only ever append messages.
The status channel needs three things a webhook cannot do:

* **read** what the owner typed (to pick up new keywords),
* **delete** those messages (so the channel self-cleans back to two),
* **edit** its own messages forever (so the dashboard is a live document
  rather than a stream).

All three are plain REST calls with a bot token — no gateway, no persistent
process, no public endpoint. The cron run makes them inline, so this stays
within the "one script, invoked every 5 minutes" architecture.

Everything here is **best-effort**: every call returns ``None``/``False`` on
failure and never raises, so a Discord outage can't turn a good scrape into a
failed run. Callers get enough signal to skip and retry next run.

Setup (one-off, owner only): create an application at
https://discord.com/developers/applications → Bot → copy the token into
``DISCORD_BOT_TOKEN``; enable the **Message Content** privileged intent (needed
to read message text over REST); invite it to the server with the *View
Channel*, *Send Messages*, *Manage Messages* and *Read Message History*
permissions; put the status channel's id in ``DISCORD_STATUS_CHANNEL_ID``
(Discord → right-click the channel → Copy Channel ID, with Developer Mode on).
"""

from __future__ import annotations

import logging
from urllib.parse import quote

import requests

logger = logging.getLogger(__name__)

API = "https://discord.com/api/v10"
TIMEOUT = 10


class DiscordBot:
    """Thin wrapper over the handful of REST endpoints the status channel needs."""

    def __init__(self, token: str, *, timeout: int = TIMEOUT):
        self.token = token
        self.timeout = timeout
        self._session = requests.Session()
        self._session.headers.update(
            {
                "Authorization": f"Bot {token}",
                "User-Agent": "card-scraping-status (https://github.com/AlexisLeveque/card_scraping, 1.0)",
            }
        )

    def _call(self, method: str, path: str, **kwargs) -> requests.Response | None:
        """Raw call: the :class:`requests.Response` whatever its status, or
        ``None`` if the request never completed.

        Separate from :meth:`_request` because some callers must distinguish
        *why* a call failed — a 404 ("the message is gone, recreate it") means
        something very different from a 429 ("try again next run"). Collapsing
        both to ``None`` is how a rate-limit ends up orphaning a dashboard.
        """
        try:
            return self._session.request(
                method, f"{API}{path}", timeout=self.timeout, **kwargs
            )
        except requests.RequestException as exc:
            logger.warning("Discord API %s %s failed: %s", method, path, exc)
            return None

    def _request(self, method: str, path: str, **kwargs) -> dict | list | None:
        """Perform one API call. Returns the decoded body, ``{}`` for an empty
        success (204), or ``None`` on any failure — never raises."""
        resp = self._call(method, path, **kwargs)
        if resp is None:
            return None

        if resp.status_code == 429:
            # Rate limited. We deliberately do NOT sleep-and-retry: this runs
            # inside a 5-min cron whose whole point is speed-to-alert, and the
            # status channel is the least urgent thing in the run. Skip it and
            # pick up again next run.
            logger.warning(
                "Discord API rate-limited on %s %s — skipping until next run",
                method, path,
            )
            return None
        if not resp.ok:
            logger.warning(
                "Discord API %s %s -> %s: %s",
                method, path, resp.status_code, resp.text[:300],
            )
            return None
        if resp.status_code == 204 or not resp.content:
            return {}
        try:
            return resp.json()
        except ValueError:
            logger.warning("Discord API %s %s returned non-JSON body", method, path)
            return None

    # --- reading -----------------------------------------------------------

    def fetch_messages(
        self, channel_id: str, *, after: str | None = None, limit: int = 100
    ) -> list[dict] | None:
        """Messages in ``channel_id``, oldest first.

        ``after`` is a message id — only messages posted after it are returned,
        which is how each run picks up just what's new. Returns ``None`` (not
        ``[]``) when the call failed, so the caller can tell "nothing new" apart
        from "couldn't ask" and avoid advancing its cursor over unread messages.
        """
        params: dict = {"limit": min(limit, 100)}
        if after:
            params["after"] = after
        body = self._request(
            "GET", f"/channels/{channel_id}/messages", params=params
        )
        if body is None:
            return None
        if not isinstance(body, list):
            logger.warning("Unexpected messages payload for channel %s", channel_id)
            return None
        # Discord returns newest-first; commands must be applied in the order
        # they were typed (a later "-keyword" must undo an earlier "+keyword").
        return sorted(body, key=lambda m: int(m.get("id", 0)))

    def get_message(self, channel_id: str, message_id: str) -> dict | None:
        body = self._request("GET", f"/channels/{channel_id}/messages/{message_id}")
        return body if isinstance(body, dict) and body else None

    # --- writing -----------------------------------------------------------

    def create_message(self, channel_id: str, *, embeds: list[dict]) -> str | None:
        """Post a message; returns its id (which we persist and edit forever)."""
        body = self._request(
            "POST", f"/channels/{channel_id}/messages", json={"embeds": embeds}
        )
        if isinstance(body, dict):
            return body.get("id")
        return None

    def edit_message(
        self, channel_id: str, message_id: str, *, embeds: list[dict]
    ) -> str:
        """Edit a message. Returns one of:

        * ``"ok"`` — edited;
        * ``"missing"`` — the message is genuinely gone (404/403); the caller
          should recreate it;
        * ``"failed"`` — transient (rate limit, network, 5xx); the caller must
          keep the message id and retry next run.

        The three-way answer is the point: treating a transient failure as
        "missing" makes the run post a *second* dashboard while the first is
        still there, permanently breaking the two-message invariant.
        """
        resp = self._call(
            "PATCH",
            f"/channels/{channel_id}/messages/{message_id}",
            json={"embeds": embeds},
        )
        if resp is None:
            return "failed"
        if resp.ok:
            return "ok"
        if resp.status_code in (403, 404):
            logger.info(
                "Message %s is gone (%s) — will recreate", message_id, resp.status_code
            )
            return "missing"
        logger.warning(
            "Discord API PATCH message %s -> %s: %s",
            message_id, resp.status_code, resp.text[:200],
        )
        return "failed"

    def delete_message(self, channel_id: str, message_id: str) -> bool:
        return self._request(
            "DELETE", f"/channels/{channel_id}/messages/{message_id}"
        ) is not None

    def add_reaction(self, channel_id: str, message_id: str, emoji: str) -> bool:
        return self._request(
            "PUT",
            f"/channels/{channel_id}/messages/{message_id}"
            f"/reactions/{quote(emoji)}/@me",
        ) is not None

    # --- price watch (scraper/watch.py) ------------------------------------
    # What the per-member price channels need beyond the status board: a
    # channel to post into, a post whose failure says *why*, and the one-off
    # registration of the slash commands. Same best-effort contract.

    def create_channel(
        self,
        guild_id: str,
        *,
        name: str,
        topic: str | None = None,
        parent_id: str | None = None,
    ) -> str | None:
        """Create a text channel; returns its id, or ``None`` on failure (the
        usual cause being a bot without *Manage Channels*)."""
        payload: dict = {"name": name, "type": 0}
        if topic:
            payload["topic"] = topic[:1024]
        if parent_id:
            payload["parent_id"] = parent_id
        body = self._request("POST", f"/guilds/{guild_id}/channels", json=payload)
        if isinstance(body, dict) and body.get("id"):
            return str(body["id"])
        return None

    def post_message(
        self,
        channel_id: str,
        *,
        content: str | None = None,
        embeds: list[dict] | None = None,
    ) -> tuple[str, str | None]:
        """Post a message. Returns ``(outcome, message_id)``: ``"ok"``,
        ``"missing"`` (404 — the channel was deleted, so the caller may
        recreate it) or ``"failed"`` (anything else — retry later).
        :meth:`edit_message`'s three-way answer, for the same reason: a
        failure must never read as "recreate the channel" unless the channel
        is provably gone. A **403 is "failed", not "missing"**: it is a
        permission refused on a channel that still exists, and a new channel
        under the same category inherits the same refusal — reading it as
        "missing" opened a fresh channel on every run."""
        payload: dict = {"allowed_mentions": {"parse": []}}
        if content:
            payload["content"] = content
        if embeds:
            payload["embeds"] = embeds
        resp = self._call("POST", f"/channels/{channel_id}/messages", json=payload)
        if resp is None:
            return "failed", None
        if resp.ok:
            try:
                return "ok", resp.json().get("id")
            except ValueError:
                return "ok", None
        if resp.status_code == 404:
            logger.info("Channel %s is gone (404)", channel_id)
            return "missing", None
        logger.warning(
            "Discord API POST to channel %s -> %s: %s",
            channel_id, resp.status_code, resp.text[:200],
        )
        return "failed", None

    def application(self) -> dict | None:
        """The bot's own application (its ``id`` and public ``verify_key``)."""
        body = self._request("GET", "/applications/@me")
        return body if isinstance(body, dict) and body.get("id") else None

    def put_guild_commands(
        self, application_id: str, guild_id: str, commands: list[dict]
    ) -> list | None:
        """Replace the application's slash commands in one guild (a bulk
        overwrite, so idempotent; guild commands appear instantly)."""
        body = self._request(
            "PUT",
            f"/applications/{application_id}/guilds/{guild_id}/commands",
            json=commands,
        )
        return body if isinstance(body, list) else None
