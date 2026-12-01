"""Keep the main reply keyboard's signed Mini App links fresh on any interaction.

Telegram keeps a reply keyboard on the client until the bot replaces it, and
its ``web_app`` buttons carry a signed ``bt`` login link (60-day TTL,
``src/functions/webapp_link.py``). This middleware re-sends the main keyboard
(``menu.refreshed`` text) after any private-chat message or callback query
once the stored keyboard is older than ``main_menu.REFRESH_AFTER_SECONDS``
(6 days) or was never sent with signed links (``users.kb_sent_at`` NULL).

Wiring (``main.py``, :meth:`KeyboardRefreshMiddleware.install`): the instance is an OUTER middleware on ``dp.message`` and
``dp.callback_query`` (so it also runs for updates no handler matched, e.g.
free text) and its :meth:`KeyboardRefreshMiddleware.track` is an INNER
middleware registered after ``StatsMiddleware`` (it records which router
handled the update). The refresh runs AFTER the handler, so a handler that
already sent the main menu (/start, /lang, admin "exit") stamped
``kb_sent_at`` and the check finds it fresh: no duplicate.

When it does NOT send:

* non-private chats (groups, channels) and callbacks without a private chat;
* the handler raised (the exception propagates untouched, nothing is sent);
* the update was handled by a skipped router (``admin``): the admin panel
  shows its own reply keyboard and replacing it would throw the admin out of
  the panel; leaving the panel ("exit") sends a fresh main keyboard anyway;
* an FSM state is set (admin wizards: channel add/delete, broadcast drafts):
  a keyboard message would interleave with the wizard's prompts;
* staff (any admin role) on an update NO handler matched: they may be looking
  at the admin panel keyboard; their next handled tap refreshes instead;
* unknown users, banned users, users flagged ``blocked``, and users who never
  pressed /start (``started_at`` NULL): /start sends the keyboard itself.

Cost: an in-process per-user cache remembers "nothing to do until T" (at most
``cache_seconds``, default 10 minutes), so a chatty user costs one indexed
single-row read per 10 minutes; a per-user in-flight guard stops two
concurrent updates from sending two keyboards. Every failure (DB, Telegram)
is logged and swallowed: the refresh never breaks the handler's result.
"""
from __future__ import annotations

import logging
import time
from typing import Any, Awaitable, Callable, Dict, Iterable

from aiogram import BaseMiddleware
from aiogram.enums import ChatType
from aiogram.types import CallbackQuery, Message, TelegramObject

from src.db.connection import connect
from src.filters.admin import current_admin_role
from src.functions import main_menu
from src.i18n import normalize_lang, t

logger = logging.getLogger(__name__)

#: Key under which the outer layer hands its probe to the inner tracker.
PROBE_KEY = "kb_refresh_probe"

# Column sets tried in order: very old databases may lack ``banned`` (m009)
# or ``started_at`` (m006); ``kb_sent_at`` (m022) is required.
_QUERIES = (
    "SELECT kb_sent_at, lang, blocked, banned, started_at FROM users WHERE user_id = ?",
    "SELECT kb_sent_at, lang, blocked, NULL AS banned, started_at FROM users WHERE user_id = ?",
    "SELECT kb_sent_at, lang, blocked, NULL AS banned, 1 AS started_at FROM users WHERE user_id = ?",
)


class _Probe:
    __slots__ = ("handled", "router")

    def __init__(self) -> None:
        self.handled = False
        self.router: Any = None


def _private_target(event: TelegramObject) -> tuple[int, int] | None:
    """(user_id, chat_id) for a private-chat message/callback from a human, else None."""
    user = getattr(event, "from_user", None)
    if user is None or getattr(user, "is_bot", False):
        return None
    if isinstance(event, Message):
        chat = event.chat
    elif isinstance(event, CallbackQuery):
        chat = getattr(event.message, "chat", None)
    else:
        return None
    if chat is None or chat.type != ChatType.PRIVATE:
        return None
    return int(user.id), int(chat.id)


class KeyboardRefreshMiddleware(BaseMiddleware):
    def __init__(
        self,
        *,
        skip_routers: Iterable[Any] = (),
        cache_seconds: int = 600,
        max_entries: int = 50_000,
    ) -> None:
        self.skip_routers = tuple(skip_routers)
        self.cache_seconds = int(cache_seconds)
        self.max_entries = int(max_entries)
        self._quiet_until: dict[int, float] = {}
        self._inflight: set[int] = set()

    def install(self, dispatcher: Any) -> None:
        """Register on ``dispatcher`` (call AFTER ``StatsMiddleware`` is registered).

        Outer on message + callback_query (sees unhandled updates too), plus
        the inner tracker after the stats middleware, so a banned user (silenced
        by stats) never counts as handled.
        """
        for observer in (dispatcher.message, dispatcher.callback_query):
            observer.outer_middleware(self)
            observer.middleware(self.track)

    # ── inner layer ────────────────────────────────────────────────────
    async def track(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        """Inner middleware: record that a handler matched, and in which router."""
        probe = data.get(PROBE_KEY)
        if isinstance(probe, _Probe):
            probe.handled = True
            probe.router = data.get("event_router")
        return await handler(event, data)

    # ── outer layer ────────────────────────────────────────────────────
    async def __call__(
        self,
        handler: Callable[[TelegramObject, Dict[str, Any]], Awaitable[Any]],
        event: TelegramObject,
        data: Dict[str, Any],
    ) -> Any:
        target = _private_target(event)
        if target is None:
            return await handler(event, data)
        probe = _Probe()
        data[PROBE_KEY] = probe
        result = await handler(event, data)  # a handler exception skips the refresh
        try:
            await self._maybe_refresh(data, target, probe)
        except Exception as exc:  # never let the refresh break the update
            logger.warning("keyboard refresh failed user_id=%s: %s", target[0], exc)
        return result

    def forget(self, user_id: int | None = None) -> None:
        """Drop cached decisions (one user, or all)."""
        if user_id is None:
            self._quiet_until.clear()
        else:
            self._quiet_until.pop(int(user_id), None)

    def _quiet(self, user_id: int, until: float) -> None:
        if len(self._quiet_until) >= self.max_entries:
            now = time.time()
            for key, value in list(self._quiet_until.items()):
                if value <= now:
                    del self._quiet_until[key]
            if len(self._quiet_until) >= self.max_entries:
                self._quiet_until.clear()
        self._quiet_until[user_id] = until

    async def _read(self, user_id: int) -> Any:
        async with connect() as conn:
            last_exc: Exception | None = None
            for sql in _QUERIES:
                try:
                    cursor = await conn.execute(sql, (user_id,))
                    return await cursor.fetchone()
                except Exception as exc:  # missing column: try the narrower query
                    last_exc = exc
            raise last_exc  # type: ignore[misc]

    async def _maybe_refresh(self, data: Dict[str, Any], target: tuple[int, int], probe: _Probe) -> bool:
        user_id, chat_id = target
        bot = data.get("bot")
        if bot is None:
            return False
        if probe.router is not None and any(probe.router is r for r in self.skip_routers):
            return False
        state = data.get("state")
        if state is not None and await state.get_state() is not None:
            return False

        now = time.time()
        if self._quiet_until.get(user_id, 0) > now or user_id in self._inflight:
            return False
        self._inflight.add(user_id)
        try:
            return await self._refresh(bot, user_id, chat_id, probe, now)
        finally:
            self._inflight.discard(user_id)

    async def _refresh(self, bot: Any, user_id: int, chat_id: int, probe: _Probe, now: float) -> bool:
        backoff = now + self.cache_seconds
        try:
            row = await self._read(user_id)
        except Exception as exc:
            logger.warning("kb_sent_at not read user_id=%s: %s", user_id, exc)
            self._quiet(user_id, backoff)
            return False
        if row is None or row[2] or row[3] or row[4] is None:
            # unknown, blocked, banned or never started
            self._quiet(user_id, backoff)
            return False
        sent_at = row[0]
        if sent_at is not None:
            stale_at = int(sent_at) + main_menu.REFRESH_AFTER_SECONDS
            if now < stale_at:
                self._quiet(user_id, min(stale_at, backoff))
                return False

        role = await current_admin_role(user_id)
        if role and not probe.handled:
            self._quiet(user_id, backoff)
            return False

        lang = normalize_lang(row[1])
        self._quiet(user_id, backoff)  # set first: a failed send is not retried every message
        try:
            await main_menu.send_main_menu_to_chat(
                bot, chat_id, user_id, lang, t(lang, "menu.refreshed"), admin_role=role
            )
        except Exception as exc:
            logger.warning("keyboard refresh not sent user_id=%s: %s", user_id, exc)
            return False
        return True
