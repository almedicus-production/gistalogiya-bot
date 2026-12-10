"""
Admin tools, PRO access, forced channel subscription and bans for the Gistologiya bot.
The command set follows the Anatomiya exam bot.

bot.py calls setup() right after creating the Dispatcher, so these handlers are registered
before the bot's own catch-all search handler.

Admin commands (only ADMIN_ID):
  /admin                     panel with buttons
  /bepul, /pulli             whole bot free / paid mode (free users then get the free limits)
  /limit [section N]         free limits per section, e.g. /limit savol 30
  /grant, /revoke            give / take PRO   (ID, @username, or reply to a receipt notice)
  /ban, /unban               block / unblock a user
  /xabar                     broadcast (text after the command, or reply to any message)
  /majburiy [kanal|on|off]   forced channel subscription
  /users (/stats)            user statistics
  /corrections               latest corrections sent by teachers
  /backup                    JSON backup now (a daily one is sent automatically)
  /setcard, /setcontact, /setprice
  /cancel                    cancel the current input
User commands: /pro, /aloqa; a photo of a payment receipt goes to the admin for approval.
"""
import asyncio
import json
import logging
import secrets
import time
from datetime import datetime, timedelta, timezone

from aiogram import Bot, Dispatcher, F
from aiogram.enums import ParseMode
from aiogram.exceptions import TelegramBadRequest, TelegramForbiddenError, TelegramRetryAfter
from aiogram.filters import Command
from aiogram.types import (
    BufferedInputFile,
    CallbackQuery,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)

import admin_settings as rules
from storage import Storage, show_time

logger = logging.getLogger("GistoBot.admin")

DEFAULT_PRO_PRICE = "19990"
DEFAULT_CARD_NUMBER = "9860080128483288"
DEFAULT_CONTACT_USERNAME = "Almedicus"
SUB_OK_TTL = 600            # a confirmed channel member is re-checked after 10 minutes
BACKUP_EVERY = 24 * 3600
BROADCAST_DELAY = 0.05

KIND_NAMES = {"q": "Nazariy savollar", "c": "Vaziyatli masalalar", "p": "Preparatlar", "s": "Sxemalar"}

# ---------------------------------------------------------------- texts for users

TX = {
    "locked": {
        "uz": "🔒 <b>Bu {what} #{id} PRO foydalanuvchilar uchun.</b>\n\nBepul ochiq: {free}.\n\n💎 PRO bilan barcha savollar, masalalar, preparatlar va sxemalar ochiladi. Narxi: <b>{price}</b>.",
        "uz_cyr": "🔒 <b>Бу {what} #{id} PRO фойдаланувчилар учун.</b>\n\nБепул очиқ: {free}.\n\n💎 PRO билан барча саволлар, масалалар, препаратлар ва схемалар очилади. Нархи: <b>{price}</b>.",
        "ru": "🔒 <b>{what} #{id} доступен только в PRO.</b>\n\nБесплатно: {free}.\n\n💎 PRO открывает все вопросы, задачи, препараты и схемы. Цена: <b>{price}</b>.",
    },
    "what": {
        "uz": {"q": "savol", "c": "masala", "p": "preparat", "s": "sxema"},
        "uz_cyr": {"q": "савол", "c": "масала", "p": "препарат", "s": "схема"},
        "ru": {"q": "Вопрос", "c": "Задача", "p": "Препарат", "s": "Схема"},
    },
    "free_list": {
        "uz": "savollar 1–{q}, masalalar 1–{c}, preparatlar 1–{p}, sxemalar 1–{s}",
        "uz_cyr": "саволлар 1–{q}, масалалар 1–{c}, препаратлар 1–{p}, схемалар 1–{s}",
        "ru": "вопросы 1–{q}, задачи 1–{c}, препараты 1–{p}, схемы 1–{s}",
    },
    "btn_pro": {"uz": "💎 PRO olish", "uz_cyr": "💎 PRO олиш", "ru": "💎 Получить PRO"},
    "pro_info": {
        "uz": "💎 <b>Gistologiya PRO</b>\n\nPRO bilan botdagi barcha 111 savol, 85 masala, 51 preparat va 83 sxema to'liq ochiladi.\n\n💰 Narxi: <b>{price}</b>\n💳 Karta: <code>{card}</code>\n\nTo'lovdan so'ng <b>chek rasmini (skrinshot) shu botga yuboring</b>. Admin tekshirib, PRO'ni yoqib beradi.\n❓ Savollar bo'yicha: @{contact}",
        "uz_cyr": "💎 <b>Гистология PRO</b>\n\nPRO билан ботдаги барча 111 савол, 85 масала, 51 препарат ва 83 схема тўлиқ очилади.\n\n💰 Нархи: <b>{price}</b>\n💳 Карта: <code>{card}</code>\n\nТўловдан сўнг <b>чек расмини (скриншот) шу ботга юборинг</b>. Админ текшириб, PRO'ни ёқиб беради.\n❓ Саволлар бўйича: @{contact}",
        "ru": "💎 <b>Гистология PRO</b>\n\nPRO открывает все 111 вопросов, 85 задач, 51 препарат и 83 схемы.\n\n💰 Цена: <b>{price}</b>\n💳 Карта: <code>{card}</code>\n\nПосле оплаты <b>отправьте фото (скриншот) чека в этот бот</b>. Админ проверит и включит PRO.\n❓ По вопросам: @{contact}",
    },
    "pro_free_now": {
        "uz": "🎁 Hozircha bot to'liq <b>bepul</b>: barcha bo'limlar ochiq.",
        "uz_cyr": "🎁 Ҳозирча бот тўлиқ <b>бепул</b>: барча бўлимлар очиқ.",
        "ru": "🎁 Сейчас бот полностью <b>бесплатный</b>: все разделы открыты.",
    },
    "pro_already": {
        "uz": "✅ Sizda PRO allaqachon yoqilgan. Barcha bo'limlar ochiq.",
        "uz_cyr": "✅ Сизда PRO аллақачон ёқилган. Барча бўлимлар очиқ.",
        "ru": "✅ У вас уже есть PRO. Все разделы открыты.",
    },
    "receipt_ok": {
        "uz": "✅ Chek qabul qilindi va adminga yuborildi. Tekshirilgach, sizga xabar beramiz.",
        "uz_cyr": "✅ Чек қабул қилинди ва админга юборилди. Текширилгач, сизга хабар берамиз.",
        "ru": "✅ Чек получен и отправлен админу. После проверки мы вам сообщим.",
    },
    "pro_granted": {
        "uz": "🎉 <b>Tabriklaymiz! PRO yoqildi.</b>\nEndi botdagi barcha bo'limlar to'liq ochiq.",
        "uz_cyr": "🎉 <b>Табриклаймиз! PRO ёқилди.</b>\nЭнди ботдаги барча бўлимлар тўлиқ очиқ.",
        "ru": "🎉 <b>Поздравляем! PRO включён.</b>\nТеперь все разделы бота открыты.",
    },
    "pro_rejected": {
        "uz": "❌ To'lov cheki tasdiqlanmadi. Savollar bo'lsa: @{contact}",
        "uz_cyr": "❌ Тўлов чеки тасдиқланмади. Саволлар бўлса: @{contact}",
        "ru": "❌ Чек об оплате не подтверждён. Вопросы: @{contact}",
    },
    "pro_revoked": {
        "uz": "ℹ️ Sizning PRO obunangiz o'chirildi.",
        "uz_cyr": "ℹ️ Сизнинг PRO обунангиз ўчирилди.",
        "ru": "ℹ️ Ваша подписка PRO отключена.",
    },
    "contact": {
        "uz": "📞 Admin bilan bog'lanish: @{contact}",
        "uz_cyr": "📞 Админ билан боғланиш: @{contact}",
        "ru": "📞 Связь с админом: @{contact}",
    },
    "banned": {
        "uz": "⛔ Siz botdan foydalanishdan cheklangansiz. Savollar bo'lsa: @{contact}",
        "uz_cyr": "⛔ Сиз ботдан фойдаланишдан чеклангансиз. Саволлар бўлса: @{contact}",
        "ru": "⛔ Вам ограничен доступ к боту. Вопросы: @{contact}",
    },
    "sub_required": {
        "uz": "📢 Botdan foydalanish uchun avval kanalimizga obuna bo'ling: @{channel}\n\nObuna bo'lgach, «✅ Tekshirish» tugmasini bosing.",
        "uz_cyr": "📢 Ботдан фойдаланиш учун аввал каналимизга обуна бўлинг: @{channel}\n\nОбуна бўлгач, «✅ Текшириш» тугмасини босинг.",
        "ru": "📢 Чтобы пользоваться ботом, подпишитесь на наш канал: @{channel}\n\nПосле подписки нажмите «✅ Проверить».",
    },
    "btn_join": {"uz": "📢 Kanalga o'tish", "uz_cyr": "📢 Каналга ўтиш", "ru": "📢 Перейти в канал"},
    "btn_check": {"uz": "✅ Tekshirish", "uz_cyr": "✅ Текшириш", "ru": "✅ Проверить"},
    "sub_still": {
        "uz": "Siz hali kanalga obuna bo'lmagansiz.",
        "uz_cyr": "Сиз ҳали каналга обуна бўлмагансиз.",
        "ru": "Вы ещё не подписались на канал.",
    },
    "sub_thanks": {
        "uz": "✅ Rahmat! Endi botdan foydalanishingiz mumkin: /start",
        "uz_cyr": "✅ Раҳмат! Энди ботдан фойдаланишингиз мумкин: /start",
        "ru": "✅ Спасибо! Теперь можно пользоваться ботом: /start",
    },
    "help_pro": {
        "uz": "\n\n💎 <b>PRO:</b>\n/pro - PRO haqida va to'lov\n/aloqa - Admin bilan bog'lanish",
        "uz_cyr": "\n\n💎 <b>PRO:</b>\n/pro - PRO ҳақида ва тўлов\n/aloqa - Админ билан боғланиш",
        "ru": "\n\n💎 <b>PRO:</b>\n/pro - о PRO и оплата\n/aloqa - связь с админом",
    },
}

ADMIN_HELP = (
    "\n\n🛠 <b>Admin buyruqlari:</b>\n"
    "/admin - Admin panel\n"
    "/bepul - Botni to'liq bepul qilish\n"
    "/pulli - Pulli rejim (bepul chegaralar bilan)\n"
    "/limit [bo'lim son] - Bepul chegaralar, masalan: /limit savol 30\n"
    "/grant [ID|@user] - PRO berish (chek xabariga reply ham bo'ladi)\n"
    "/revoke [ID|@user] - PRO'ni olish\n"
    "/ban [ID|@user] - Bloklash\n"
    "/unban [ID|@user] - Blokdan chiqarish\n"
    "/xabar [matn] - Hammaga xabar (yoki xabarga reply qilib /xabar)\n"
    "/majburiy [@kanal|on|off] - Majburiy obuna\n"
    "/users - Foydalanuvchilar statistikasi\n"
    "/corrections - Oxirgi tuzatishlar\n"
    "/backup - Zaxira nusxa (har kuni avtomatik ham keladi)\n"
    "/setcard [karta] - Karta raqami\n"
    "/setcontact [@user] - Aloqa uchun username\n"
    "/setprice [narx] - PRO narxi\n"
    "/cancel - Joriy amalni bekor qilish"
)


def tx(key: str, lang: str, **kw) -> str:
    entry = TX[key]
    text = entry.get(lang) or entry["uz"]
    return text.format(**kw) if kw else text


class Admin:
    def __init__(self, bot: Bot, store: Storage, admin_id: int, pending_fix: dict, counts: dict):
        self.bot = bot
        self.store = store
        self.admin_id = int(admin_id)
        self.pending_fix = pending_fix          # bot.py's correction-intake state, cleared by /cancel
        self.counts = counts                    # {"q": 111, ...}
        self.pending: dict[int, str] = {}       # admin input awaited: card / contact / price
        self.broadcasts: dict[str, dict] = {}
        self._sub_ok: dict[int, float] = {}
        self._sub_warned = 0.0
        self._ban_told: dict[int, float] = {}
        self._backup_task = None

    # ------------------------------------------------------------ settings

    def is_admin(self, uid) -> bool:
        return uid is not None and int(uid) == self.admin_id

    def free_mode(self) -> bool:
        return bool(self.store.get_setting("free_mode", True))

    def limits(self) -> dict:
        return rules.free_limits(self.store.get_setting("free_limits"))

    def price(self) -> str:
        return rules.normalize_price(str(self.store.get_setting("pro_price") or "")) or DEFAULT_PRO_PRICE

    def card(self) -> str:
        return rules.normalize_card(str(self.store.get_setting("card_number") or "")) or DEFAULT_CARD_NUMBER

    def contact(self) -> str:
        return rules.normalize_username(str(self.store.get_setting("contact_username") or "")) or DEFAULT_CONTACT_USERNAME

    def force_sub(self) -> dict:
        cfg = self.store.get_setting("force_sub")
        return cfg if isinstance(cfg, dict) else {}

    # ------------------------------------------------------------ access (used by bot.py)

    def is_pro(self, uid) -> bool:
        u = self.store.get_user(uid)
        return bool(u and u.get("is_pro"))

    def can_open(self, uid, kind: str, item_id) -> bool:
        if self.free_mode() or self.is_admin(uid) or self.is_pro(uid):
            return True
        return rules.is_free_item(kind, item_id, self.limits())

    def allowed_ids(self, uid, kind: str, ids) -> list:
        ids = list(ids)
        allowed = [i for i in ids if self.can_open(uid, kind, i)]
        return allowed or ids[:1]

    def free_text(self, lang: str) -> str:
        return tx("free_list", lang, **self.limits())

    async def send_locked(self, chat_id: int, kind: str, item_id, lang: str):
        what = TX["what"].get(lang, TX["what"]["uz"]).get(kind, "")
        text = tx("locked", lang, what=what, id=item_id, free=self.free_text(lang),
                  price=rules.format_price(self.price()))
        kb = InlineKeyboardMarkup(inline_keyboard=[[InlineKeyboardButton(text=tx("btn_pro", lang), callback_data="pro_info")]])
        await self.bot.send_message(chat_id, text, reply_markup=kb, parse_mode=ParseMode.HTML)

    def help_extra(self, uid, lang: str) -> str:
        return tx("help_pro", lang) + (ADMIN_HELP if self.is_admin(uid) else "")

    def pro_text(self, uid, lang: str) -> str:
        if self.is_pro(uid):
            return tx("pro_already", lang)
        text = tx("pro_info", lang, price=rules.format_price(self.price()),
                  card=rules.format_card(self.card()), contact=self.contact())
        if self.free_mode():
            text = tx("pro_free_now", lang) + "\n\n" + text
        return text

    def access_payload(self, uid=None) -> dict:
        """What the Mini App may show. uid comes only from Telegram-signed initData (None = unknown visitor)."""
        free = self.free_mode()
        u = self.store.get_user(uid) if uid is not None else None
        banned = bool(u and u.get("is_banned"))
        full = free or (uid is not None and not banned and (self.is_admin(uid) or self.is_pro(uid)))
        return {
            "ok": True,
            "free_mode": free,
            "is_pro": bool(uid is not None and self.is_pro(uid)),
            "full_access": full,
            "limits": self.limits(),
            "price": rules.format_price(self.price()),
            "contact": self.contact(),
            "signed": uid is not None,
        }

    async def notify_admin(self, text: str, **kw):
        try:
            await self.bot.send_message(self.admin_id, text, parse_mode=ParseMode.HTML, **kw)
        except Exception as exc:
            logger.warning(f"Could not notify admin: {exc}")

    async def notify_user(self, uid: int, text: str) -> bool:
        try:
            await self.bot.send_message(uid, text, parse_mode=ParseMode.HTML)
            return True
        except Exception as exc:
            logger.info(f"Could not message {uid}: {exc}")
            return False

    @staticmethod
    def saved_note(ok: bool) -> str:
        return "" if ok else "\n\n⚠️ <b>Diqqat:</b> bazaga (Supabase) saqlanmadi. Bot qayta ishga tushsa, bu o'zgarish yo'qoladi. Birozdan keyin qayta urinib ko'ring."

    # ------------------------------------------------------------ forced subscription

    async def channel_member(self, channel: str, uid: int):
        """True / False, or None when Telegram cannot tell (bot is not a channel admin, etc.)."""
        try:
            m = await self.bot.get_chat_member("@" + channel, uid)
        except Exception as exc:
            logger.warning(f"getChatMember @{channel} {uid}: {exc}")
            return None
        st = getattr(m, "status", "")
        st = getattr(st, "value", st)
        return st in ("creator", "administrator", "member") or (st == "restricted" and bool(getattr(m, "is_member", False)))

    async def needs_subscription(self, uid: int, fresh: bool = False) -> bool:
        cfg = self.force_sub()
        channel = cfg.get("channel")
        if not cfg.get("on") or not channel:
            return False
        uid = int(uid)
        if self.is_admin(uid) or uid in set(cfg.get("exempt") or ()) or self.is_pro(uid):
            return False
        now = time.time()
        if not fresh and now - self._sub_ok.get(uid, 0) < SUB_OK_TTL:
            return False
        ok = await self.channel_member(channel, uid)
        if ok is None:
            if now - self._sub_warned > 3600:
                self._sub_warned = now
                await self.notify_admin(
                    f"⚠️ Majburiy obuna: bot @{channel} a'zolarini tekshira olmayapti. "
                    "Botni kanalga admin qilib qo'shing. Hozircha hech kim to'xtatilmayapti."
                )
            return False
        if ok:
            self._sub_ok[uid] = now
            return False
        return True

    def sub_kb(self, channel: str, lang: str) -> InlineKeyboardMarkup:
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=tx("btn_join", lang), url=f"https://t.me/{channel}")],
            [InlineKeyboardButton(text=tx("btn_check", lang), callback_data="sub_check")],
        ])

    # ------------------------------------------------------------ middleware

    async def gate(self, handler, event, data):
        """Outer middleware for messages and callbacks: registers users, enforces bans and forced subscription."""
        user = getattr(event, "from_user", None)
        if user is None or user.is_bot:
            return await handler(event, data)
        uid = user.id
        try:
            full_name = " ".join(x for x in (user.first_name, user.last_name) if x)
            await self.store.touch_user(uid, user.username or "", full_name)
        except Exception as exc:
            logger.warning(f"touch_user failed: {exc}")
        if self.is_admin(uid):
            return await handler(event, data)
        lang = self.store.lang(uid)
        u = self.store.get_user(uid) or {}
        if u.get("is_banned"):
            now = time.time()
            if now - self._ban_told.get(uid, 0) > 600:
                self._ban_told[uid] = now
                try:
                    await self.bot.send_message(uid, tx("banned", lang, contact=self.contact()))
                except Exception:
                    pass
            if isinstance(event, CallbackQuery):
                try:
                    await event.answer()
                except Exception:
                    pass
            return None
        # receipts and /pro stay reachable for people who want to pay
        if isinstance(event, CallbackQuery) and event.data == "sub_check":
            channel = self.force_sub().get("channel", "")
            if await self.needs_subscription(uid, fresh=True):
                await event.answer(tx("sub_still", lang), show_alert=True)
            else:
                await event.answer()
                try:
                    await event.message.edit_text(tx("sub_thanks", lang))
                except Exception:
                    await self.bot.send_message(uid, tx("sub_thanks", lang))
            return None
        if await self.needs_subscription(uid):
            channel = self.force_sub().get("channel", "")
            if isinstance(event, CallbackQuery):
                await event.answer(tx("sub_still", lang), show_alert=True)
            else:
                await self.bot.send_message(uid, tx("sub_required", lang, channel=channel),
                                            reply_markup=self.sub_kb(channel, lang))
            return None
        return await handler(event, data)

    # ------------------------------------------------------------ target resolving

    def resolve_target(self, message: Message):
        """User id from '/cmd 123', '/cmd @username', or a reply to a receipt / correction notice."""
        arg = rules.parse_target(message.text or "")
        if arg:
            if arg.lstrip("-").isdigit():
                return int(arg)
            name = rules.normalize_username(arg)
            if name:
                for uid, u in self.store.all_users().items():
                    if (u.get("username") or "").lower() == name.lower():
                        return int(uid)
            return None
        r = message.reply_to_message
        if r is not None:
            fwd = getattr(r, "forward_from", None)
            if fwd is not None:
                return fwd.id
            return rules.id_from_text((r.text or "") + " " + (r.caption or ""))
        return None

    def user_label(self, uid) -> str:
        u = self.store.get_user(uid) or {}
        name = u.get("full_name") or "—"
        un = f" @{u['username']}" if u.get("username") else ""
        return f"{name}{un} (ID: <code>{uid}</code>)"

    # ------------------------------------------------------------ admin panel

    def panel_kb(self) -> InlineKeyboardMarkup:
        mode = "🟢 Bepul rejim (o'chirish)" if self.free_mode() else "🔴 Pulli rejim (bepul qilish)"
        return InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text=mode, callback_data="adm:mode")],
            [InlineKeyboardButton(text="👥 Foydalanuvchilar", callback_data="adm:users"),
             InlineKeyboardButton(text="💾 Backup", callback_data="adm:backup")],
            [InlineKeyboardButton(text="💳 Karta", callback_data="adm:card"),
             InlineKeyboardButton(text="📞 Aloqa", callback_data="adm:contact"),
             InlineKeyboardButton(text="💰 Narx", callback_data="adm:price")],
            [InlineKeyboardButton(text="📋 Tuzatishlar", callback_data="adm:corr")],
        ])

    def panel_text(self) -> str:
        fs = self.force_sub()
        sub = f"✅ @{fs.get('channel')}" if fs.get("on") and fs.get("channel") else "o'chiq"
        mode = "🟢 BEPUL (hamma narsa ochiq)" if self.free_mode() else f"🔴 PULLI (bepul: {self.free_text('uz')})"
        storage = "Supabase ✅" if self.store.remote else "⚠️ lokal fayl (Supabase ulanmagan)"
        return (
            "🛠 <b>Admin panel</b>\n\n"
            f"Rejim: {mode}\n"
            f"💰 PRO narxi: {rules.format_price(self.price())}\n"
            f"💳 Karta: <code>{rules.format_card(self.card())}</code>\n"
            f"📞 Aloqa: @{self.contact()}\n"
            f"📢 Majburiy obuna: {sub}\n"
            f"🗄 Baza: {storage}"
            + ADMIN_HELP
        )

    def users_pages(self) -> list:
        """The statistics, then every user numbered 1, 2, 3 ... (oldest first), split into Telegram-sized messages."""
        users = self.store.all_users()
        now = datetime.now(timezone.utc)
        day = now - timedelta(days=1)

        def ts(v):
            try:
                return datetime.fromisoformat(str(v).replace("Z", "+00:00"))
            except ValueError:
                return None

        new24 = sum(1 for u in users.values() if (ts(u.get("created_at")) or now - timedelta(days=9999)) >= day)
        act24 = sum(1 for u in users.values() if (ts(u.get("last_active")) or now - timedelta(days=9999)) >= day)
        pro = [k for k, u in users.items() if u.get("is_pro")]
        banned = sum(1 for u in users.values() if u.get("is_banned"))
        langs = {}
        for u in users.values():
            langs[u.get("lang") or "uz"] = langs.get(u.get("lang") or "uz", 0) + 1
        ordered = sorted(users.items(), key=lambda kv: (str(kv[1].get("created_at") or "9999"), kv[0]))
        lines = [
            "👥 <b>Foydalanuvchilar</b>\n",
            f"Jami: <b>{len(users)}</b>",
            f"🆕 Oxirgi 24 soatda qo'shilgan: {new24}",
            f"🔥 Oxirgi 24 soatda faol: {act24}",
            f"💎 PRO: {len(pro)}",
            f"⛔ Bloklangan: {banned}",
            f"🌐 Tillar: lotin {langs.get('uz', 0)}, kirill {langs.get('uz_cyr', 0)}, rus {langs.get('ru', 0)}",
            "\n<b>Barcha foydalanuvchilar:</b>",
        ]
        pages, cur = [], "\n".join(lines)
        for n, (uid, u) in enumerate(ordered, 1):
            status = "💎 PRO" if u.get("is_pro") else "Bepul"
            if u.get("is_banned"):
                status += " · ⛔ bloklangan"
            un = f"@{escape(u['username'])}" if u.get("username") else "usernamesiz"
            entry = (f"\n{n}. <b>{escape(u.get('full_name') or 'Nomaʼlum')}</b> ({un})\n"
                     f"   ID: <code>{uid}</code> | {status}\n"
                     f"   Qo'shilgan: {show_time(u.get('created_at'))}\n")
            if len(cur) + len(entry) > 3900:
                pages.append(cur)
                cur = ""
            cur += entry
        pages.append(cur)
        return pages

    async def corrections_text(self) -> str:
        rows = await self.store.recent_corrections(10)
        if not rows:
            return "📭 Hozircha hech qanday tuzatish kelmagan."
        out = ["📋 <b>Oxirgi tuzatishlar (10 ta):</b>\n"]
        for r in rows:
            txt = (r.get("correction_text") or "")[:160]
            out.append(f"🔹 <b>{r.get('item_type', '')} #{r.get('item_id', '')}</b> — {r.get('user_name') or '—'}\n"
                       f"<i>{escape(txt)}</i>\n📅 {show_time(r.get('created_at'))}\n")
        return "\n".join(out)

    # ------------------------------------------------------------ backup

    async def send_backup(self, auto: bool = False) -> bool:
        try:
            data = await self.store.export_all()
        except Exception as exc:
            await self.notify_admin(f"⚠️ Backup olinmadi: {escape(str(exc))[:300]}")
            return False
        stamp = datetime.now(timezone(timedelta(hours=5))).strftime("%Y-%m-%d_%H-%M")
        raw = json.dumps(data, ensure_ascii=False, indent=1, default=str).encode("utf-8")
        caption = (f"💾 {'Kunlik avtomatik' if auto else 'Qo‘lda olingan'} backup\n"
                   f"👥 {len(data.get('users', []))} foydalanuvchi, 🧾 {len(data.get('payments', []))} to'lov, "
                   f"📋 {len(data.get('corrections', []))} tuzatish")
        try:
            await self.bot.send_document(self.admin_id, BufferedInputFile(raw, filename=f"gisto_backup_{stamp}.json"),
                                         caption=caption)
        except Exception as exc:
            logger.warning(f"Backup send failed: {exc}")
            return False
        await self.store.set_setting("last_backup_at", time.time())
        return True

    async def backup_loop(self):
        await asyncio.sleep(120)
        while True:
            try:
                last = float(self.store.get_setting("last_backup_at") or 0)
                if time.time() - last >= BACKUP_EVERY:
                    await self.send_backup(auto=True)
            except Exception as exc:
                logger.warning(f"Daily backup failed: {exc}")
            await asyncio.sleep(1800)

    def start_background(self):
        if self._backup_task is None:
            self._backup_task = asyncio.create_task(self.backup_loop())

    # ------------------------------------------------------------ broadcast

    async def run_broadcast(self, job: dict):
        users = [int(k) for k, u in self.store.all_users().items() if not u.get("is_banned")]
        sent = failed = blocked = 0
        started = time.time()
        for uid in users:
            for _ in range(3):
                try:
                    if job.get("from_chat"):
                        await self.bot.copy_message(uid, job["from_chat"], job["message_id"])
                    else:
                        await self.bot.send_message(uid, job["text"])
                    sent += 1
                    break
                except TelegramRetryAfter as exc:
                    await asyncio.sleep(exc.retry_after + 1)
                except TelegramForbiddenError:
                    blocked += 1
                    break
                except Exception:
                    failed += 1
                    break
            await asyncio.sleep(BROADCAST_DELAY)
        await self.notify_admin(
            "📣 <b>Xabar yuborish tugadi</b>\n\n"
            f"✅ Yetkazildi: {sent}\n🚫 Botni bloklaganlar: {blocked}\n⚠️ Xatolik: {failed}\n"
            f"⏱ {int(time.time() - started)} soniya"
        )

    # ------------------------------------------------------------ registering handlers

    def register(self, dp: Dispatcher):
        dp.message.outer_middleware(self.gate)
        dp.callback_query.outer_middleware(self.gate)

        is_admin = F.from_user.id == self.admin_id

        @dp.message(Command("cancel"))
        async def cmd_cancel(message: Message):
            uid = message.from_user.id
            done = False
            if self.is_admin(uid) and self.pending.pop(uid, None):
                done = True
            if self.pending_fix.pop(uid, None):
                done = True
            await message.answer("❌ Bekor qilindi." if done else "Bekor qilinadigan amal yo'q.")

        # ---------------- user commands

        @dp.message(Command("pro"))
        async def cmd_pro(message: Message):
            lang = self.store.lang(message.from_user.id)
            await message.answer(self.pro_text(message.from_user.id, lang), parse_mode=ParseMode.HTML)

        @dp.callback_query(F.data == "pro_info")
        async def cb_pro(callback: CallbackQuery):
            lang = self.store.lang(callback.from_user.id)
            await callback.answer()
            await self.bot.send_message(callback.from_user.id, self.pro_text(callback.from_user.id, lang),
                                        parse_mode=ParseMode.HTML)

        @dp.message(Command("aloqa", "contact"))
        async def cmd_contact(message: Message):
            lang = self.store.lang(message.from_user.id)
            await message.answer(tx("contact", lang, contact=self.contact()))

        @dp.message((F.photo | F.document) & ~is_admin)
        async def on_receipt(message: Message):
            uid = message.from_user.id
            lang = self.store.lang(uid)
            if self.is_pro(uid):
                await message.answer(tx("pro_already", lang))
                return
            if message.photo:
                file_id = message.photo[-1].file_id
            else:
                mime = (message.document.mime_type or "")
                if not (mime.startswith("image/") or mime == "application/pdf"):
                    return
                file_id = message.document.file_id
            u = message.from_user
            full_name = " ".join(x for x in (u.first_name, u.last_name) if x)
            ok = await self.store.add_payment(uid, u.username or "", full_name, file_id)
            caption = (
                "🧾 <b>Yangi to'lov cheki</b>\n\n"
                f"👤 {escape(full_name) or '—'}{(' @' + u.username) if u.username else ''}\n"
                f"ID: <code>{uid}</code>\n"
                f"💰 Narx: {rules.format_price(self.price())}"
                + self.saved_note(ok)
            )
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text="✅ PRO berish", callback_data=f"adm_ok_{uid}"),
                InlineKeyboardButton(text="❌ Rad etish", callback_data=f"adm_no_{uid}"),
            ]])
            try:
                if message.photo:
                    await self.bot.send_photo(self.admin_id, file_id, caption=caption, reply_markup=kb, parse_mode=ParseMode.HTML)
                else:
                    await self.bot.send_document(self.admin_id, file_id, caption=caption, reply_markup=kb, parse_mode=ParseMode.HTML)
            except Exception as exc:
                logger.warning(f"Could not forward receipt: {exc}")
            await message.answer(tx("receipt_ok", lang))

        # ---------------- receipt decisions

        @dp.callback_query(F.data.startswith("adm_ok_") | F.data.startswith("adm_no_"))
        async def cb_receipt(callback: CallbackQuery):
            if not self.is_admin(callback.from_user.id):
                await callback.answer()
                return
            approve = callback.data.startswith("adm_ok_")
            uid = int(callback.data.split("_")[-1])
            ok = True
            if approve:
                ok = await self.store.set_pro(uid, True)
            ok = await self.store.decide_payment(uid, approve) and ok
            lang = self.store.lang(uid)
            told = await self.notify_user(uid, tx("pro_granted", lang) if approve
                                          else tx("pro_rejected", lang, contact=self.contact()))
            status = "✅ PRO berildi" if approve else "❌ Rad etildi"
            if not told:
                status += " (foydalanuvchiga xabar yetmadi)"
            await callback.answer(status)
            try:
                base = callback.message.html_text if callback.message.caption else ""
                await callback.message.edit_caption(caption=f"{base}\n\n<b>{status}</b>{self.saved_note(ok)}",
                                                    parse_mode=ParseMode.HTML, reply_markup=None)
            except Exception:
                await self.notify_admin(f"{status}: {self.user_label(uid)}{self.saved_note(ok)}")

        # ---------------- admin commands

        @dp.message(Command("admin", "panel"), is_admin)
        async def cmd_admin(message: Message):
            await message.answer(self.panel_text(), reply_markup=self.panel_kb(), parse_mode=ParseMode.HTML)

        @dp.message(Command("admin", "panel"))
        async def cmd_admin_denied(message: Message):
            await message.answer(f"⛔ Bu buyruq faqat admin uchun.\nSizning ID: <code>{message.from_user.id}</code>",
                                 parse_mode=ParseMode.HTML)

        @dp.callback_query(F.data.startswith("adm:"))
        async def cb_panel(callback: CallbackQuery):
            if not self.is_admin(callback.from_user.id):
                await callback.answer()
                return
            action = callback.data.split(":", 1)[1]
            await callback.answer()
            if action == "mode":
                ok = await self.store.set_setting("free_mode", not self.free_mode())
                try:
                    await callback.message.edit_text(self.panel_text() + self.saved_note(ok),
                                                     reply_markup=self.panel_kb(), parse_mode=ParseMode.HTML)
                except TelegramBadRequest:
                    pass
            elif action == "users":
                for page in self.users_pages():
                    await self.notify_admin(page)
            elif action == "backup":
                await self.send_backup()
            elif action == "corr":
                await self.notify_admin(await self.corrections_text())
            elif action in ("card", "contact", "price"):
                self.pending[self.admin_id] = action
                prompts = {
                    "card": "💳 Yangi karta raqamini yuboring (16 ta raqam).",
                    "contact": "📞 Aloqa uchun yangi username yuboring (masalan: @Almedicus).",
                    "price": "💰 Yangi PRO narxini yuboring (so'mda, masalan: 19990).",
                }
                await self.notify_admin(prompts[action] + "\n<i>Bekor qilish: /cancel</i>")

        async def apply_setting(kind: str, value: str) -> str:
            if kind == "card":
                card = rules.normalize_card(value)
                if not card:
                    return "❗ Karta raqami 16 ta raqamdan iborat bo'lishi kerak."
                ok = await self.store.set_setting("card_number", card)
                return f"✅ Karta saqlandi: <code>{rules.format_card(card)}</code>" + self.saved_note(ok)
            if kind == "contact":
                name = rules.normalize_username(value)
                if not name:
                    return "❗ Username noto'g'ri. Masalan: @Almedicus"
                ok = await self.store.set_setting("contact_username", name)
                return f"✅ Aloqa saqlandi: @{name}" + self.saved_note(ok)
            price = rules.normalize_price(value)
            if not price:
                return f"❗ Narx {rules.PRICE_MIN:,} dan {rules.PRICE_MAX:,} so'mgacha bo'lishi kerak.".replace(",", " ")
            ok = await self.store.set_setting("pro_price", price)
            return f"✅ PRO narxi: {rules.format_price(price)}" + self.saved_note(ok)

        def arg_of(message: Message) -> str:
            parts = (message.text or "").split(maxsplit=1)
            return parts[1].strip() if len(parts) > 1 else ""

        @dp.message(Command("setcard"), is_admin)
        async def cmd_setcard(message: Message):
            if not arg_of(message):
                self.pending[self.admin_id] = "card"
                await message.answer("💳 Yangi karta raqamini yuboring (16 ta raqam). /cancel - bekor qilish")
                return
            await message.answer(await apply_setting("card", arg_of(message)), parse_mode=ParseMode.HTML)

        @dp.message(Command("setcontact"), is_admin)
        async def cmd_setcontact(message: Message):
            if not arg_of(message):
                self.pending[self.admin_id] = "contact"
                await message.answer("📞 Yangi username yuboring (masalan: @Almedicus). /cancel - bekor qilish")
                return
            await message.answer(await apply_setting("contact", arg_of(message)), parse_mode=ParseMode.HTML)

        @dp.message(Command("setprice"), is_admin)
        async def cmd_setprice(message: Message):
            if not arg_of(message):
                self.pending[self.admin_id] = "price"
                await message.answer("💰 Yangi narxni yuboring (masalan: 19990). /cancel - bekor qilish")
                return
            await message.answer(await apply_setting("price", arg_of(message)), parse_mode=ParseMode.HTML)

        @dp.message(is_admin, F.text, ~F.text.startswith("/"), lambda m: m.from_user.id in self.pending)
        async def on_admin_input(message: Message):
            kind = self.pending.pop(self.admin_id)
            await message.answer(await apply_setting(kind, message.text), parse_mode=ParseMode.HTML)

        @dp.message(Command("bepul", "free"), is_admin)
        async def cmd_free(message: Message):
            ok = await self.store.set_setting("free_mode", True)
            await message.answer("🟢 <b>Bepul rejim yoqildi.</b> Botdagi barcha bo'limlar hamma uchun ochiq." + self.saved_note(ok),
                                 parse_mode=ParseMode.HTML)

        @dp.message(Command("pulli", "paid"), is_admin)
        async def cmd_paid(message: Message):
            ok = await self.store.set_setting("free_mode", False)
            await message.answer(
                "🔴 <b>Pulli rejim yoqildi.</b>\n"
                f"PRO bo'lmaganlar uchun bepul: {self.free_text('uz')}.\n"
                "Chegaralarni o'zgartirish: /limit savol 30" + self.saved_note(ok),
                parse_mode=ParseMode.HTML)

        @dp.message(Command("limit", "limits"), is_admin)
        async def cmd_limit(message: Message):
            args = arg_of(message).split()
            if args:
                kind, num = rules.parse_limit_args(args)
                if kind is None:
                    await message.answer("❗ Masalan: /limit savol 30 (bo'limlar: savol, masala, preparat, sxema)")
                    return
                limits = self.limits()
                limits[kind] = min(num, self.counts.get(kind, num))
                ok = await self.store.set_setting("free_limits", limits)
                await message.answer(f"✅ {KIND_NAMES[kind]}: bepul 1–{limits[kind]}" + self.saved_note(ok),
                                     parse_mode=ParseMode.HTML)
                return
            lim = self.limits()
            lines = [f"• {KIND_NAMES[k]}: 1–{lim[k]} (jami {self.counts.get(k, '?')})" for k in rules.KINDS]
            await message.answer("🔓 <b>Bepul chegaralar</b> (faqat pulli rejimda ishlaydi):\n" + "\n".join(lines)
                                 + "\n\nO'zgartirish: /limit savol 30", parse_mode=ParseMode.HTML)

        async def set_flag(message: Message, action: str):
            uid = self.resolve_target(message)
            if uid is None:
                await message.answer(f"❗ Kimga? Masalan: /{action} 123456789, /{action} @username "
                                     "yoki chek xabariga reply qilib yozing.")
                return
            if self.is_admin(uid) and action in ("ban", "revoke"):
                await message.answer("❗ O'zingizga buni qila olmaysiz.")
                return
            lang = self.store.lang(uid)
            if action == "grant":
                ok = await self.store.set_pro(uid, True)
                await self.store.decide_payment(uid, True)
                told = await self.notify_user(uid, tx("pro_granted", lang))
                head = "💎 PRO berildi"
            elif action == "revoke":
                ok = await self.store.set_pro(uid, False)
                told = await self.notify_user(uid, tx("pro_revoked", lang))
                head = "↩️ PRO olindi"
            elif action == "ban":
                ok = await self.store.set_banned(uid, True)
                told = True
                head = "⛔ Bloklandi"
            else:
                ok = await self.store.set_banned(uid, False)
                self._ban_told.pop(uid, None)
                told = True
                head = "✅ Blokdan chiqarildi"
            note = "" if told else "\n(foydalanuvchiga xabar yetmadi: botni bloklagan yoki hali /start bosmagan)"
            await message.answer(f"{head}: {self.user_label(uid)}{note}{self.saved_note(ok)}", parse_mode=ParseMode.HTML)

        @dp.message(Command("grant", "grand"), is_admin)
        async def cmd_grant(message: Message):
            await set_flag(message, "grant")

        @dp.message(Command("revoke"), is_admin)
        async def cmd_revoke(message: Message):
            await set_flag(message, "revoke")

        @dp.message(Command("ban", "kick", "block"), is_admin)
        async def cmd_ban(message: Message):
            await set_flag(message, "ban")

        @dp.message(Command("unban", "unblock"), is_admin)
        async def cmd_unban(message: Message):
            await set_flag(message, "unban")

        @dp.message(Command("users", "stats", "statistika"), is_admin)
        async def cmd_users(message: Message):
            for page in self.users_pages():
                await message.answer(page, parse_mode=ParseMode.HTML)

        @dp.message(Command("corrections", "tahrirlar", "tuzatishlar"), is_admin)
        async def cmd_corrections(message: Message):
            await message.answer(await self.corrections_text(), parse_mode=ParseMode.HTML)

        @dp.message(Command("backup"), is_admin)
        async def cmd_backup(message: Message):
            await message.answer("⏳ Backup tayyorlanmoqda...")
            await self.send_backup()

        @dp.message(Command("xabar", "broadcast"), is_admin)
        async def cmd_broadcast(message: Message):
            text = arg_of(message)
            reply = message.reply_to_message
            if reply is not None:
                job = {"from_chat": reply.chat.id, "message_id": reply.message_id}
            elif text:
                job = {"text": text}
            else:
                await message.answer("📣 Hammaga xabar yuborish:\n• /xabar matn\n• yoki istalgan xabarga (rasm, video...) reply qilib /xabar")
                return
            token = secrets.token_hex(4)
            self.broadcasts[token] = job
            count = sum(1 for u in self.store.all_users().values() if not u.get("is_banned"))
            await message.answer("👁 <b>Ko'rinishi:</b>", parse_mode=ParseMode.HTML)
            if "text" in job:
                await message.answer(job["text"])
            else:
                await self.bot.copy_message(message.chat.id, job["from_chat"], job["message_id"])
            kb = InlineKeyboardMarkup(inline_keyboard=[[
                InlineKeyboardButton(text=f"✅ {count} kishiga yuborish", callback_data=f"bc:go:{token}"),
                InlineKeyboardButton(text="❌ Bekor", callback_data=f"bc:no:{token}"),
            ]])
            await message.answer(f"Yuqoridagi xabar {count} foydalanuvchiga yuborilsinmi?", reply_markup=kb)

        @dp.callback_query(F.data.startswith("bc:"))
        async def cb_broadcast(callback: CallbackQuery):
            if not self.is_admin(callback.from_user.id):
                await callback.answer()
                return
            _, action, token = callback.data.split(":", 2)
            job = self.broadcasts.pop(token, None)
            if job is None:
                await callback.answer("Eskirgan so'rov.", show_alert=True)
                return
            await callback.answer()
            if action == "no":
                await callback.message.edit_text("❌ Xabar yuborish bekor qilindi.")
                return
            await callback.message.edit_text("📣 Yuborilmoqda... Tugagach hisobot keladi.")
            asyncio.create_task(self.run_broadcast(job))

        @dp.message(Command("majburiy", "forcesub"), is_admin)
        async def cmd_forcesub(message: Message):
            arg = arg_of(message).split()[0] if arg_of(message) else ""
            cfg = dict(self.force_sub())
            if not arg:
                state = f"✅ yoqilgan: @{cfg.get('channel')}" if cfg.get("on") and cfg.get("channel") else "o'chiq"
                await message.answer(
                    f"📢 <b>Majburiy obuna:</b> {state}\n\n"
                    "• /majburiy @kanal - yoqish (hozirgi foydalanuvchilar ozod qilinadi)\n"
                    "• /majburiy off - o'chirish\n• /majburiy on - qayta yoqish\n\n"
                    "PRO foydalanuvchilardan obuna so'ralmaydi. Bot kanalda admin bo'lishi shart.",
                    parse_mode=ParseMode.HTML)
                return
            if arg.lower() == "off":
                cfg["on"] = False
                ok = await self.store.set_setting("force_sub", cfg)
                await message.answer("📢 Majburiy obuna o'chirildi." + self.saved_note(ok), parse_mode=ParseMode.HTML)
                return
            if arg.lower() == "on":
                if not cfg.get("channel"):
                    await message.answer("❗ Avval kanalni kiriting: /majburiy @kanal")
                    return
                channel = cfg["channel"]
            else:
                channel = rules.normalize_channel(arg)
                if not channel:
                    await message.answer("❗ Kanal noto'g'ri. Masalan: /majburiy @almedicus")
                    return
            cfg.update({"on": True, "channel": channel,
                        "exempt": [int(k) for k in self.store.all_users().keys()]})
            ok = await self.store.set_setting("force_sub", cfg)
            self._sub_ok.clear()
            warn = ""
            try:
                me = await self.bot.get_me()
                member = await self.bot.get_chat_member("@" + channel, me.id)
                st = getattr(member.status, "value", member.status)
                if st not in ("administrator", "creator"):
                    warn = f"\n\n⚠️ Bot @{channel} kanalida admin emas: obunani tekshira olmaydi. Botni kanalga admin qiling."
            except Exception:
                warn = f"\n\n⚠️ @{channel} kanalini tekshirib bo'lmadi. Kanal ochiq ekanini va bot unda admin ekanini tekshiring."
            await message.answer(
                f"📢 <b>Majburiy obuna yoqildi:</b> @{channel}\n"
                f"Hozirgi {len(cfg['exempt'])} foydalanuvchi ozod qilindi; yangi kelganlardan obuna so'raladi."
                + warn + self.saved_note(ok), parse_mode=ParseMode.HTML)


def escape(text: str) -> str:
    return (text or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def setup(dp: Dispatcher, bot: Bot, store: Storage, admin_id: int, pending_fix: dict, counts: dict) -> Admin:
    admin = Admin(bot, store, admin_id, pending_fix, counts)
    admin.register(dp)
    return admin
