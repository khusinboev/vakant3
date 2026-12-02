"""Main keyboard refresh after any private-chat interaction (signed ``bt`` links).

A real aiogram ``Dispatcher`` wired like ``main.py`` (``StatsMiddleware`` then
``KeyboardRefreshMiddleware.install``) with a recording Bot session from
``tests/test_b1_bot_admin.py``: nothing leaves the process. Synthetic ids only.
"""
from __future__ import annotations

import asyncio
import functools
import os
import time
from datetime import datetime
from unittest.mock import AsyncMock, patch
from urllib.parse import parse_qs, urlparse

import aiosqlite
import pytest
from aiogram import Bot, Dispatcher, Router
from aiogram.client.default import DefaultBotProperties
from aiogram.filters import Command
from aiogram.fsm.context import FSMContext
from aiogram.fsm.storage.base import StorageKey
from aiogram.fsm.storage.memory import MemoryStorage
from aiogram.methods import SendMessage
from aiogram.types import CallbackQuery, Chat, Message, ReplyKeyboardMarkup, Update

from src.buttons.buttuns import button_text
from src.db.connection import connect as real_connect
from src.db.migrate import run_migrations
from src.filters import admin as admin_filter
from src.functions import main_menu, referral_gate
from src.functions.webapp_link import BOT_LINK_TTL_SECONDS, verify_bot_link
from src.handlers import admin as admin_handlers
from src.handlers import content as content_handlers
from src.handlers import start as start_handlers
from src.i18n import t
from src.middleware import keyboard_refresh as kr
from src.middleware import middlewares as stats_mod
from tests import test_b1_bot_admin as b1

USER = 900000000301
STAFF = 900000000302  # viewer in the admins table
NEWBIE = 900000000303  # row exists, never pressed /start
BANNED = 900000000304
DAY = 86_400
REFRESHED = t("uz", "menu.refreshed")

boom_router = Router(name="boom")


@boom_router.message(Command("boom"))
async def _boom(message: Message) -> None:
    raise RuntimeError("handler failed")


class FlakySession(b1.RecordingSession):
    """Fails the refresh message only (simulates a Telegram error / blocked bot)."""

    def __init__(self) -> None:
        super().__init__()
        self.fail_refresh = False

    async def make_request(self, bot, method, timeout=None):
        if self.fail_refresh and isinstance(method, SendMessage) and method.text == REFRESHED:
            self.requests.append(method)
            raise RuntimeError("telegram down")
        return await super().make_request(bot, method, timeout)


class Env(b1.Harness):
    async def set_kb(self, user_id, sent_at):
        async with aiosqlite.connect(self.db_path) as conn:
            await conn.execute("UPDATE users SET kb_sent_at = ? WHERE user_id = ?", (sent_at, user_id))
            await conn.commit()

    async def execute(self, sql, params=()):
        async with aiosqlite.connect(self.db_path) as conn:
            await conn.execute(sql, params)
            await conn.commit()

    async def set_referral_gate(self, enabled, required=3):
        await self.execute(
            "INSERT INTO webapp_admin_settings (singleton, referral_enabled, referral_required_count) "
            "VALUES (1, ?, ?) ON CONFLICT(singleton) DO UPDATE SET "
            "referral_enabled = excluded.referral_enabled, referral_required_count = excluded.referral_required_count",
            (int(enabled), required),
        )

    async def kb(self, user_id):
        return (await self.rows("SELECT kb_sent_at FROM users WHERE user_id = ?", (user_id,)))[0][0]

    def sent(self):
        return self.session.of(SendMessage)

    def refreshes(self):
        return [m for m in self.sent() if m.text == REFRESHED]

    async def tap_in(self, user_id, data, chat_type="private"):
        call = CallbackQuery(
            id=str(next(self._update_ids)),
            from_user=self._user(user_id),
            chat_instance="ci",
            data=data,
            message=Message(
                message_id=777, date=datetime.now(),
                chat=Chat(id=user_id if chat_type == "private" else -100500, type=chat_type), text="card",
            ),
        )
        await self.dp.feed_update(self.bot, Update(update_id=next(self._update_ids), callback_query=call))


@pytest.fixture
async def env(tmp_path):
    db_path = tmp_path / "kb.sqlite3"
    now = int(time.time())
    async with aiosqlite.connect(db_path) as conn:
        await conn.execute(b1.USERS_DDL)
        await conn.execute(
            "CREATE TABLE IF NOT EXISTS webapp_admin_settings (singleton INTEGER PRIMARY KEY, "
            "referral_enabled INTEGER NOT NULL DEFAULT 0, referral_required_count INTEGER NOT NULL DEFAULT 0)"
        )
        for uid in (USER, STAFF, NEWBIE, BANNED):
            await conn.execute("INSERT INTO users (user_id, lang, date) VALUES (?, 'uz', ?)", (uid, now))
        await conn.commit()
        await run_migrations(conn)
        await conn.execute("UPDATE users SET started_at = ? WHERE user_id != ?", (now, NEWBIE))
        await conn.execute("UPDATE users SET started_at = NULL WHERE user_id = ?", (NEWBIE,))
        await conn.execute("UPDATE users SET banned = 1 WHERE user_id = ?", (BANNED,))
        await conn.execute(
            "INSERT INTO admins (user_id, role, added_by, added_at, disabled) VALUES (?, 'viewer', NULL, 0, 0)",
            (STAFF,),
        )
        await conn.commit()

    session = FlakySession()
    bot = Bot(b1.TOKEN, session=session, default=DefaultBotProperties(parse_mode="HTML"))
    dp = Dispatcher(storage=MemoryStorage())
    stats = stats_mod.StatsMiddleware(str(db_path))
    dp.message.middleware(stats)
    dp.callback_query.middleware(stats)
    refresher = kr.KeyboardRefreshMiddleware(skip_routers=(admin_handlers.router,))
    refresher.install(dp)
    for router in (boom_router, admin_handlers.router, start_handlers.router, content_handlers.router):
        dp.include_router(router)
    bound = functools.partial(real_connect, str(db_path))
    admin_filter.reset_admin_candidates()
    with patch.object(kr, "connect", bound), patch.object(main_menu, "connect", bound), \
            patch.object(admin_filter, "connect", bound), patch.object(admin_handlers, "connect", bound), \
            patch.object(admin_handlers, "bot", bot), patch.object(start_handlers, "connect", bound), \
            patch.object(start_handlers, "bot", bot), \
            patch.object(start_handlers.functions, "check_on_start", AsyncMock(return_value=True)), \
            patch.object(referral_gate, "connect", bound), \
            patch.object(content_handlers, "get_articles", AsyncMock(return_value=[{"id": "a1", "title": "T"}])):
        h = Env(bot, dp, session, db_path)
        h.refresher = refresher
        yield h
    for router in (boom_router, admin_handlers.router, start_handlers.router, content_handlers.router):
        router._parent_router = None
    admin_filter.reset_admin_candidates()


def test_refresh_threshold_is_six_days_far_inside_the_ttl():
    assert main_menu.REFRESH_AFTER_SECONDS == 6 * DAY
    assert main_menu.REFRESH_AFTER_SECONDS * 5 < BOT_LINK_TTL_SECONDS


async def test_stale_keyboard_is_resent_once_after_free_text_and_stamped(env):
    old = int(time.time()) - 7 * DAY
    await env.set_kb(USER, old)
    await env.send(USER, "salom")  # no handler matches free text
    (refresh,) = env.sent()
    assert refresh.text == REFRESHED and int(refresh.chat_id) == USER
    kb = refresh.reply_markup
    assert isinstance(kb, ReplyKeyboardMarkup)
    jobs = kb.keyboard[0][0]
    link = verify_bot_link(parse_qs(urlparse(jobs.web_app.url).query)["bt"][0], secret=os.environ["WEBAPP_SECRET"])
    assert link is not None and link.user_id == USER
    assert abs(await env.kb(USER) - time.time()) < 5
    env.refresher.forget()  # even without the cache the DB stamp keeps it quiet
    await env.send(USER, "yana")
    assert len(env.sent()) == 1


async def test_never_given_main_menu_null_is_not_refreshed(env):
    """kb_sent_at NULL = the bot never gave this user the main menu: leave it to /start."""
    await env.send(USER, "salom")
    await env.tap_in(USER, "noop")
    await env.send(USER, t("uz", "menu.laws"))
    assert env.refreshes() == []
    assert await env.kb(USER) is None


async def test_referral_locked_start_and_later_text_get_no_main_menu(env):
    await env.set_referral_gate(True, required=3)
    await env.send(USER, "/start")
    (gate_msg,) = env.sent()  # only the gate prompt
    assert not isinstance(gate_msg.reply_markup, ReplyKeyboardMarkup)
    await env.send(USER, "salom")
    env.refresher.forget()
    await env.send(USER, "salom")
    assert len(env.sent()) == 1 and env.refreshes() == []
    assert await env.kb(USER) is None


async def test_gate_enabled_after_the_menu_blocks_the_refresh_until_unlocked(env):
    await env.set_kb(USER, int(time.time()) - 7 * DAY)
    await env.set_referral_gate(True, required=3)
    await env.send(USER, "salom")
    assert env.refreshes() == []
    await env.set_referral_gate(False)
    env.refresher.forget()
    await env.send(USER, "salom")
    assert len(env.refreshes()) == 1


async def test_cached_not_subscribed_verdict_blocks_the_refresh(env):
    await env.set_kb(USER, int(time.time()) - 7 * DAY)
    await env.execute(
        "INSERT INTO subscription_checks (user_id, checked_at, ok, missing_json) VALUES (?, ?, 0, '[]')",
        (USER, int(time.time())),
    )
    await env.send(USER, "salom")
    assert env.refreshes() == []
    await env.execute("UPDATE subscription_checks SET ok = 1 WHERE user_id = ?", (USER,))
    env.refresher.forget()
    await env.send(USER, "salom")
    assert len(env.refreshes()) == 1


async def test_unsubscribed_start_gets_only_the_prompt(env):
    from aiogram.types import InlineKeyboardButton, InlineKeyboardMarkup

    prompt_kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text="c", url="https://t.me/c")]])
    with patch.object(start_handlers.functions, "check_on_start", AsyncMock(return_value=False)), \
            patch.object(start_handlers, "build_channel_keyboard", AsyncMock(return_value=prompt_kb)):
        await env.send(USER, "/start")
        await env.send(USER, "salom")
    assert [m.text for m in env.sent()] == [t("uz", "start.subscribe_prompt")]


async def test_fresh_keyboard_sends_nothing(env):
    five_days_ago = int(time.time()) - 5 * DAY
    await env.set_kb(USER, five_days_ago)
    await env.send(USER, "salom")
    await env.send(USER, "/developer")
    assert env.refreshes() == []
    assert await env.kb(USER) == five_days_ago


async def test_start_does_not_cause_a_duplicate_keyboard(env):
    await env.send(USER, "/start")  # kb_sent_at NULL before: /start sends and stamps
    sent = env.sent()
    assert len(sent) == 1 and sent[0].text != REFRESHED
    assert isinstance(sent[0].reply_markup, ReplyKeyboardMarkup)


async def test_laws_tap_on_stale_keyboard_sends_one_menu_only(env):
    await env.set_kb(USER, int(time.time()) - 7 * DAY)
    await env.send(USER, t("uz", "menu.laws"))
    assert [m.text for m in env.sent()] == [t("uz", "content.laws.header"), REFRESHED]


async def test_group_chat_sends_nothing(env):
    await env.set_kb(USER, int(time.time()) - 30 * DAY)
    await env.send(USER, "salom", chat_type="group")
    await env.tap_in(USER, "noop", chat_type="group")
    assert env.sent() == []
    assert await env.kb(USER) is not None and await env.kb(USER) < time.time() - 29 * DAY


async def test_callback_in_private_chat_refreshes_into_that_chat(env):
    await env.set_kb(USER, int(time.time()) - 7 * DAY)
    await env.tap_in(USER, "noop")
    (refresh,) = env.refreshes()
    assert int(refresh.chat_id) == USER


async def test_handler_exception_propagates_and_nothing_is_sent(env):
    await env.set_kb(USER, int(time.time()) - 7 * DAY)
    with pytest.raises(RuntimeError, match="handler failed"):
        await env.send(USER, "/boom")
    assert env.sent() == []


async def test_send_failure_is_swallowed_and_not_retried_each_message(env):
    env.session.fail_refresh = True
    await env.set_kb(USER, int(time.time()) - 7 * DAY)
    await env.send(USER, "/developer")  # must not raise
    assert [m.text for m in env.sent()] == [t("uz", "start.developer"), REFRESHED]
    assert await env.kb(USER) < time.time() - 6 * DAY  # not stamped
    await env.send(USER, "/developer")
    assert len(env.refreshes()) == 1  # backoff: no retry within the cache window


async def test_cache_skips_the_db_within_the_window(env):
    await env.set_kb(USER, int(time.time()) - DAY)
    await env.send(USER, "salom")  # fresh: decision cached
    await env.set_kb(USER, int(time.time()) - 7 * DAY)
    await env.send(USER, "salom")
    assert env.refreshes() == []  # cached "quiet", no re-read
    env.refresher.forget(USER)
    await env.send(USER, "salom")
    assert len(env.refreshes()) == 1


async def test_concurrent_updates_send_one_keyboard(env):
    await env.set_kb(USER, int(time.time()) - 7 * DAY)
    real_read = env.refresher._read

    async def slow_read(user_id):  # a slow disk: all three updates overlap in the read
        await asyncio.sleep(0.05)
        return await real_read(user_id)

    env.refresher._read = slow_read
    await asyncio.gather(env.send(USER, "a"), env.send(USER, "b"), env.send(USER, "c"))
    assert len(env.refreshes()) == 1


async def test_banned_unknown_and_unstarted_users_get_nothing(env):
    for uid in (BANNED, NEWBIE, 900000000399):  # last: not in users
        await env.set_kb(uid, int(time.time()) - 7 * DAY)
        await env.send(uid, "salom")
    assert env.refreshes() == []


async def test_any_fsm_state_blocks_the_refresh(env):
    await env.set_kb(USER, int(time.time()) - 7 * DAY)
    state = FSMContext(env.dp.storage, StorageKey(bot_id=env.bot.id, chat_id=USER, user_id=USER))
    await state.set_state(admin_handlers.BroadcastWizard.content)
    await env.send(USER, "salom")
    assert env.refreshes() == []
    await state.clear()
    await env.send(USER, "salom")
    assert len(env.refreshes()) == 1


async def test_admin_panel_router_and_unhandled_staff_updates_are_skipped(env):
    await env.set_kb(STAFF, int(time.time()) - 7 * DAY)
    await env.send(STAFF, button_text("uz", "btn.admin.back"))  # admin router: panel keyboard stays
    await env.send(STAFF, "salom")  # unhandled: staff may be inside the panel
    assert env.refreshes() == []
    assert len(env.sent()) == 1
    env.refresher.forget()
    await env.send(STAFF, "/developer")  # handled by the start router: refresh
    (refresh,) = env.refreshes()
    labels = [b.text for row in refresh.reply_markup.keyboard for b in row]
    assert labels[-1] == button_text("uz", "menu.admin")  # staff keep their admin row
