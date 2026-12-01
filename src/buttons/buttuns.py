# ============================================================
# src/buttons/buttuns.py - Aiogram 3.x
# Klaviaturalar til bo'yicha quriladi: har bir funksiya `lang` oladi.
# ============================================================
from aiogram.types import (
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    ReplyKeyboardMarkup,
)

from src.functions.admin_roles import has_role
from src.functions.webapp_link import webapp_url
from src.i18n import DEFAULT_LANG, t
from src.ui.emoji import clip, inline_button, labelled, reply_button

#: i18n label key -> icon key (``src/ui/emoji.py``). The dictionaries hold the
#: BARE label; the icon is a custom emoji (``icon_custom_emoji_id``) or a
#: fallback prefix, never both.
BUTTON_ICONS: dict[str, str] = {
    "common.back": "back",
    "menu.laws": "laws",
    "menu.hr": "tips",
    "menu.admin": "admin",
    "btn.admin.exit": "home",
    "start.btn.jobs": "search",
    "start.btn.profile": "profile",
    "start.btn.saves": "saves",
    "start.btn.subscribed": "success",
    "start.btn.open_app": "app",
    "start.btn.open_in_bot": "job",
    "start.btn.apply": "description",
    "referral.btn.share": "share",
    "content.laws.read_more": "link",
    "btn.admin.stats": "stats",
    "btn.admin.channels": "channel",
    "btn.admin.ads": "broadcast",
    "btn.admin.channel_add": "plus",
    "btn.admin.channel_del": "error",
    "btn.admin.channel_list": "list",
    "btn.admin.back": "back",
    "btn.admin.bc_new": "new",
    "btn.admin.bc_list": "list",
    "btn.admin.webapp": "admin",
    "bc.btn.skip": "skip",
    "bc.btn.cancel": "cancel",
    "bc.btn.test": "test",
    "bc.btn.send": "success",
    "bc.btn.pause": "pause",
    "bc.btn.resume": "next",
    "bc.btn.stop": "stop",
    "bc.btn.stop_yes": "stop",
    "bc.btn.stop_no": "back",
    "bc.btn.refresh": "refresh",
}


def button_text(lang: str, key: str, *, plain: bool = False, **kw) -> str:
    """The exact text a button for ``key`` carries (fallback-prefixed label
    when its icon is not a custom emoji)."""
    return labelled(BUTTON_ICONS.get(key), t(lang, key, **kw), plain=plain)["text"]


def key_button(
    lang: str, key: str, *, style: str | None = None, web_app: str | None = None
) -> KeyboardButton:
    """Reply-keyboard button for an i18n label key (``web_app``: opens a Mini App)."""
    return reply_button(BUTTON_ICONS.get(key), t(lang, key), style=style, web_app=web_app)


def key_inline(
    lang: str,
    key: str,
    *,
    style: str | None = None,
    plain: bool = False,
    callback_data: str | None = None,
    url: str | None = None,
    web_app: str | None = None,
    **kw,
) -> InlineKeyboardButton:
    """Inline button for an i18n label key (``kw`` fills the label's variables)."""
    return inline_button(
        BUTTON_ICONS.get(key),
        t(lang, key, **kw),
        callback_data=callback_data,
        url=url,
        web_app=web_app,
        style=style,
        plain=plain,
    )

# ── Admin callback data ──────────────────────────────────────────────────
# Every admin inline button starts with ``adm:`` and stays far below
# Telegram's 64-byte limit:
#   adm:w:<nonce>:<action>[:<arg>]   wizard steps before a draft exists
#   adm:b:<broadcast_id>:<action>    a draft / queued broadcast card
CB_PREFIX = "adm:"
CB_WIZARD = "adm:w:"
CB_BROADCAST = "adm:b:"

#: Audiences offered by the bot wizard: (segment, label key). Every segment
#: is one ``broadcast_worker.is_valid_segment`` accepts.
BROADCAST_SEGMENTS: tuple[tuple[str, str], ...] = (
    ("all", "bc.seg.all"),
    ("pro", "bc.seg.pro"),
    ("free", "bc.seg.free"),
    ("lang:uz", "bc.seg.lang_uz"),
    ("lang:ru", "bc.seg.lang_ru"),
    ("lang:en", "bc.seg.lang_en"),
    ("active_days:7", "bc.seg.active_7"),
    ("active_days:30", "bc.seg.active_30"),
    ("test_admins", "bc.seg.test_admins"),
)
_SEGMENT_LABELS = dict(BROADCAST_SEGMENTS)


def segment_label(lang: str, segment: str) -> str | None:
    """Localized audience name, or None for a segment the bot does not offer."""
    key = _SEGMENT_LABELS.get(segment)
    return t(lang, key) if key else None


def cb_wizard(nonce: str, action: str, arg: str | None = None) -> str:
    return f"{CB_WIZARD}{nonce}:{action}" + (f":{arg}" if arg else "")


def cb_broadcast(broadcast_id: int, action: str) -> str:
    return f"{CB_BROADCAST}{int(broadcast_id)}:{action}"


def _inline(text: str, data: str) -> InlineKeyboardButton:
    return InlineKeyboardButton(text=text, callback_data=data)


def _kb(lang: str, key: str, data: str, *, style: str | None = None, **kw) -> InlineKeyboardButton:
    return key_inline(lang, key, callback_data=data, style=style, **kw)


# ── Admin reply keyboards ────────────────────────────────────────────────

def main_btn(lang: str = DEFAULT_LANG, role: str | None = "owner") -> ReplyKeyboardMarkup:
    """Admin panelining bosh menyusi. Broadcasts are shown to admin+ only."""
    rows = [
        [
            key_button(lang, "btn.admin.stats"),
            key_button(lang, "btn.admin.channels"),
        ]
    ]
    if has_role(role, "admin"):
        rows.append([key_button(lang, "btn.admin.ads")])
    rows.append([key_button(lang, "btn.admin.exit")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def channel_btn(lang: str = DEFAULT_LANG, role: str | None = "owner") -> ReplyKeyboardMarkup:
    """Channel menu; adding and removing channels is admin+ (as in the API)."""
    rows = []
    if has_role(role, "admin"):
        rows.append(
            [
                key_button(lang, "btn.admin.channel_add"),
                key_button(lang, "btn.admin.channel_del"),
            ]
        )
    rows.append(
        [
            key_button(lang, "btn.admin.channel_list"),
            key_button(lang, "btn.admin.back"),
        ]
    )
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True)


def reklama_btn(lang: str = DEFAULT_LANG) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[
            [
                key_button(lang, "btn.admin.bc_new"),
                key_button(lang, "btn.admin.bc_list"),
            ],
            [key_button(lang, "btn.admin.back")],
        ],
        resize_keyboard=True,
    )


def back_btn(lang: str = DEFAULT_LANG) -> ReplyKeyboardMarkup:
    return ReplyKeyboardMarkup(
        keyboard=[[key_button(lang, "btn.admin.back")]],
        resize_keyboard=True,
    )


# ── Admin inline keyboards ───────────────────────────────────────────────

def admin_webapp_kb(lang: str, url: str) -> InlineKeyboardMarkup:
    """Opens the Mini App admin panel (an inline web_app button carries initData)."""
    return InlineKeyboardMarkup(
        inline_keyboard=[[key_inline(lang, "btn.admin.webapp", web_app=url, style="primary")]]
    )


def bc_button_step_kb(lang: str, nonce: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                _kb(lang, "bc.btn.skip", cb_wizard(nonce, "skip")),
                _kb(lang, "bc.btn.cancel", cb_wizard(nonce, "x")),
            ]
        ]
    )


def bc_audience_kb(lang: str, nonce: str) -> InlineKeyboardMarkup:
    def seg(segment: str) -> InlineKeyboardButton:
        return _inline(segment_label(lang, segment), cb_wizard(nonce, "seg", segment))

    return InlineKeyboardMarkup(
        inline_keyboard=[
            [seg("all")],
            [seg("pro"), seg("free")],
            [seg("lang:uz"), seg("lang:ru"), seg("lang:en")],
            [seg("active_days:7"), seg("active_days:30")],
            [seg("test_admins")],
            [_kb(lang, "bc.btn.cancel", cb_wizard(nonce, "x"))],
        ]
    )


def bc_preview_kb(lang: str, broadcast_id: int, count: int) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [_kb(lang, "bc.btn.test", cb_broadcast(broadcast_id, "test"))],
            [_kb(lang, "bc.btn.send", cb_broadcast(broadcast_id, "send"), style="success", count=count)],
            [_kb(lang, "bc.btn.cancel", cb_broadcast(broadcast_id, "drop"))],
        ]
    )


def bc_progress_kb(
    lang: str, broadcast_id: int, status: str, *, confirm_stop: bool = False
) -> InlineKeyboardMarkup | None:
    """Controls for a queued/running/paused broadcast; None once it has ended."""
    if status not in ("queued", "running", "paused"):
        return None
    if confirm_stop:
        return InlineKeyboardMarkup(
            inline_keyboard=[
                [
                    _kb(lang, "bc.btn.stop_yes", cb_broadcast(broadcast_id, "stopok"), style="danger"),
                    _kb(lang, "bc.btn.stop_no", cb_broadcast(broadcast_id, "view")),
                ]
            ]
        )
    toggle = (
        _kb(lang, "bc.btn.resume", cb_broadcast(broadcast_id, "resume"))
        if status == "paused"
        else _kb(lang, "bc.btn.pause", cb_broadcast(broadcast_id, "pause"))
    )
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [toggle, _kb(lang, "bc.btn.stop", cb_broadcast(broadcast_id, "stop"))],
            [_kb(lang, "bc.btn.refresh", cb_broadcast(broadcast_id, "view"))],
        ]
    )


def bc_list_kb(rows: list[tuple[int, str]]) -> InlineKeyboardMarkup | None:
    """One button per listed broadcast: ``(id, label)``."""
    if not rows:
        return None
    return InlineKeyboardMarkup(
        inline_keyboard=[[_inline(clip(label, 60), cb_broadcast(bid, "open"))] for bid, label in rows]
    )


# ── User keyboard ────────────────────────────────────────────────────────

def main_menu_kb(
    lang: str = DEFAULT_LANG, user_id: int | None = None, admin_role: str | None = None
) -> ReplyKeyboardMarkup:
    """The ONE persistent user keyboard.

    Jobs / Profile / Saved are reply-keyboard ``web_app`` buttons: they open the
    Mini App WITHOUT initData, so each URL carries the user's signed ``bt``
    login link (``src/functions/webapp_link.py``; valid 60 days, refreshed after 6). Laws and HR are
    plain text buttons routed by ``TextKey``. Admins (any role, viewer+) get a
    last row with the single Admin button; everybody else never sees it.
    """
    def app(key: str, go: str | None = None, *, style: str | None = None) -> KeyboardButton:
        return key_button(lang, key, style=style, web_app=webapp_url(user_id or 0, "/app", go=go))

    rows = [
        [app("start.btn.jobs", style="primary")],
        [app("start.btn.profile", "profile"), app("start.btn.saves", "saves")],
        [key_button(lang, "menu.laws"), key_button(lang, "menu.hr")],
    ]
    if has_role(admin_role, "viewer"):
        rows.append([key_button(lang, "menu.admin")])
    return ReplyKeyboardMarkup(keyboard=rows, resize_keyboard=True, is_persistent=True)


# ── Vacancy / app keyboards ──────────────────────────────────────────────
# The Mini App has no per-vacancy entry yet (App.tsx only knows ?go=profile|saves
# and start_param profile|saves|home), so "open in app" opens its home screen.

def _apply_button(lang: str, apply_url: str | None, *, plain: bool) -> InlineKeyboardButton | None:
    """The neutral "Apply" URL button, or ``None`` without an https link."""
    if apply_url and apply_url.startswith("https://"):
        return key_inline(lang, "start.btn.apply", url=apply_url, plain=plain)
    return None


def open_app_kb(lang: str, webapp_url: str, apply_url: str | None = None) -> InlineKeyboardMarkup:
    """Primary inline web_app button (private chats only: carries initData).

    ``apply_url`` (an https link to the vacancy page) adds the neutral "Apply"
    button in a second row; the source site is never named.
    """
    rows = [[key_inline(lang, "start.btn.open_app", web_app=webapp_url, style="primary")]]
    apply_button = _apply_button(lang, apply_url, plain=False)
    if apply_button is not None:
        rows.append([apply_button])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def channel_vacancy_kb(lang: str, deeplink: str, apply_url: str | None = None) -> InlineKeyboardMarkup:
    """URL buttons under a channel post: plain emoji (no custom emoji in channels).

    ``apply_url`` (an https link to the vacancy page) adds a second row with the
    neutral "Apply" button, for every source.
    """
    rows = [[key_inline(lang, "start.btn.open_in_bot", url=deeplink, plain=True)]]
    apply_button = _apply_button(lang, apply_url, plain=True)
    if apply_button is not None:
        rows.append([apply_button])
    return InlineKeyboardMarkup(inline_keyboard=rows)


def referral_share_kb(lang: str, share_url: str) -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[[key_inline(lang, "referral.btn.share", url=share_url, style="primary")]]
    )
