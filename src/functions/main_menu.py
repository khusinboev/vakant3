"""Sending the persistent main reply keyboard, and keeping its links fresh.

The keyboard's Mini App buttons carry a per-user signed ``bt`` login link that
is valid for 60 days (``BOT_LINK_TTL_SECONDS``). Telegram keeps a reply keyboard
on the client until it is replaced, so a stale one would open the app with a
dead link. The bot therefore re-sends it:

* on every /start, /lang change and subscription check (``send_main_menu``);
* after any private-chat interaction once the keyboard is older than
  ``REFRESH_AFTER_SECONDS`` (6 days, far inside the TTL), only for users the
  bot already gave the main menu (``users.kb_sent_at``, migration m022) and
  whose gates are open: ``KeyboardRefreshMiddleware`` in
  ``src/middleware/keyboard_refresh.py`` (it also covers laws/HR taps).

A user who only ever taps the app buttons and never writes to the bot is not
reached (the bot does not push keyboards unprompted); the 60-day TTL covers
that gap, and /start fixes it.
"""
from __future__ import annotations

import logging
import time

from aiogram import Bot
from aiogram.types import Message

from src.buttons.buttuns import main_menu_kb
from src.db.connection import connect
from src.filters.admin import current_admin_role

logger = logging.getLogger(__name__)

#: Re-send long before the 60-day link dies (a keyboard is only replaceable
#: when the user writes, so leave weeks of margin for quiet users).
REFRESH_AFTER_SECONDS = 6 * 86_400


async def _mark_sent(user_id: int) -> None:
    try:
        async with connect() as conn:
            await conn.execute(
                "UPDATE users SET kb_sent_at = ? WHERE user_id = ?", (int(time.time()), int(user_id))
            )
            await conn.commit()
    except Exception as exc:  # column missing on an unmigrated DB: not fatal
        logger.warning("kb_sent_at not written user_id=%s: %s", user_id, exc)


async def send_main_menu(
    message: Message, user_id: int, lang: str, text: str, *, admin_role: str | None = None
) -> Message:
    """Send ``text`` carrying the main keyboard for ``user_id`` and stamp it."""
    role = admin_role if admin_role is not None else await current_admin_role(user_id)
    sent = await message.answer(text, reply_markup=main_menu_kb(lang, user_id, role))
    await _mark_sent(user_id)
    return sent


async def send_main_menu_to_chat(
    bot: Bot, chat_id: int, user_id: int, lang: str, text: str, *, admin_role: str | None = None
) -> Message:
    """Like :func:`send_main_menu` for a chat id (callback queries have no usable Message)."""
    role = admin_role if admin_role is not None else await current_admin_role(user_id)
    sent = await bot.send_message(chat_id, text, reply_markup=main_menu_kb(lang, user_id, role))
    await _mark_sent(user_id)
    return sent
