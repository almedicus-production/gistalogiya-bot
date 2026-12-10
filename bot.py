import asyncio
import json
import logging
import os
import random
import re
import sys

# Ensure script dir is in sys.path
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if SCRIPT_DIR not in sys.path:
    sys.path.insert(0, SCRIPT_DIR)

from aiogram import Bot, Dispatcher, F, types
from aiogram.enums import ParseMode
from aiogram.filters import Command, CommandStart
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    KeyboardButton,
    Message,
    ReplyKeyboardMarkup,
)

import admin as admin_mod
from helpers import cyr_to_lat, lat_to_cyr, split_message, t
from storage import Storage

# Logging setup
logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")

# Paths and Config
# The token comes only from the environment (Render -> Environment -> BOT_TOKEN), never from the code.
BOT_TOKEN = (os.environ.get("BOT_TOKEN") or "").strip()
if not BOT_TOKEN:
    raise SystemExit("BOT_TOKEN environment variable is not set.")
ADMIN_ID = int(os.environ.get("ADMIN_ID") or 8007230026)  # Muhammadali (@xazratkulovvm)
PENDING_FIX = {}  # In-memory session state for user corrections
BOT_DIR = os.path.dirname(os.path.abspath(__file__))
DATA_PATH = os.path.join(BOT_DIR, "bot_data.json")

# APP_DIR for images: check local images folder first, fallback to ../histology-exam
if os.path.exists(os.path.join(BOT_DIR, "images")):
    APP_DIR = BOT_DIR
else:
    APP_DIR = os.path.abspath(os.path.join(BOT_DIR, "..", "histology-exam"))

# Load Data
with open(DATA_PATH, "r", encoding="utf-8") as f:
    BOT_DATA = json.load(f)

QUESTIONS = {q["id"]: q for q in BOT_DATA.get("questions", [])}
CASES = {c["id"]: c for c in BOT_DATA.get("cases", [])}
PREPARATIONS = {p["id"]: p for p in BOT_DATA.get("preparations", [])}
SCHEMES = {s["id"]: s for s in BOT_DATA.get("schemes", [])}

# Russian texts for questions, cases and preparations (built by build_ru.py from the Mini App).
# They are stored on each item as "<field>_ru" and read with R(item, field, lang).
RU_PATH = os.path.join(BOT_DIR, "bot_data_ru.json")
if os.path.exists(RU_PATH):
    with open(RU_PATH, "r", encoding="utf-8") as f:
        _ru = json.load(f)
    for _items, _key in ((QUESTIONS, "questions"), (CASES, "cases"), (PREPARATIONS, "preparations")):
        for _id, _fields in _ru.get(_key, {}).items():
            _item = _items.get(int(_id))
            if _item:
                for _f, _v in _fields.items():
                    _item[_f + "_ru"] = _v

RU_CATEGORIES = {
    "Sitologiya va Hujayra Biologiyasi": "Цитология и биология клетки",
    "Umumiy Gistologiya Asoslari": "Основы общей гистологии",
    "Epiteliy To'qimasi va Bezlar": "Эпителиальная ткань и железы",
    "Qon va Qon Yaratilishi (Gemopoez)": "Кровь и кроветворение (гемопоэз)",
    "Biriktiruvchi To'qima va Tog'ay": "Соединительная ткань и хрящ",
    "Suyak To'qimasi va Osteogenez": "Костная ткань и остеогенез",
    "Mushak To'qimalari": "Мышечные ткани",
    "Nerv To'qimasi va Neyromorfologiya": "Нервная ткань и нейроморфология",
}


EXTRA_PATH = os.path.join(BOT_DIR, "bot_prep_extra.json")
PREP_EXTRA = {}
if os.path.exists(EXTRA_PATH):
    with open(EXTRA_PATH, "r", encoding="utf-8") as f:
        PREP_EXTRA = json.load(f)


def prep_extra(pid: int, lang: str) -> dict:
    """Extra study notes for a preparation: steps under the microscope, look-alikes, more questions."""
    e = PREP_EXTRA.get(str(pid)) or {}
    return e.get("ru" if lang == "ru" else "uz") or {}


# Full legends for the scheme pictures (built by build_ru.py from the Mini App's js/data_schemes_fix.js)
SCHEME_FIX_PATH = os.path.join(BOT_DIR, "bot_scheme_fix.json")
SCHEME_FIX = {}
if os.path.exists(SCHEME_FIX_PATH):
    with open(SCHEME_FIX_PATH, "r", encoding="utf-8") as f:
        SCHEME_FIX = json.load(f)

# Russian atlas pages (Yushkantseva) per preparation id; preps without a matching page keep the Uzbek atlas.
ATLAS_RU_PATH = os.path.join(BOT_DIR, "atlas_ru_map.json")
ATLAS_RU = {}
if os.path.exists(ATLAS_RU_PATH):
    with open(ATLAS_RU_PATH, "r", encoding="utf-8") as f:
        ATLAS_RU = json.load(f)


def scheme_answer(s: dict, lang: str) -> str:
    """The scheme answer in the user's language: the full legend when there is one, else the old text."""
    key = "ru" if lang == "ru" else "uz"
    fix = SCHEME_FIX.get(str(s.get("id"))) or {}
    if fix.get(key):
        return fix[key]
    ans = (s.get("answer_ru_clean") or s.get("answer_cyr_clean")) if lang == "ru" else s.get("answer_uz_clean")
    return localize_txt(ans or s.get("answer_clean", ""), lang)


def R(item: dict, field: str, lang: str):
    """The Russian version of a field when the user reads in Russian, otherwise the original."""
    if lang == "ru" and item.get(field + "_ru"):
        return item[field + "_ru"]
    return item.get(field, "")


def L(uz: str, ru: str, lang: str) -> str:
    return ru if lang == "ru" else uz

# Storage (Supabase, or a local JSON file when SUPABASE_URL / SUPABASE_SERVICE_KEY are not set)
store = Storage(BOT_DIR)

# Initialize Bot & Dispatcher
bot = Bot(token=BOT_TOKEN)
dp = Dispatcher()

# Admin commands, PRO access, bans and forced subscription. Registered first, so they run
# before the catch-all search handler at the end of this file.
ADMIN = admin_mod.setup(dp, bot, store, ADMIN_ID, PENDING_FIX,
                        {"q": len(QUESTIONS), "c": len(CASES), "p": len(PREPARATIONS), "s": len(SCHEMES)})


def pick(uid: int, kind: str, items: dict) -> int:
    """A random item this user may open (in paid mode free users get the free range only)."""
    return random.choice(ADMIN.allowed_ids(uid, kind, items.keys()))

# Keyboards
def get_main_menu(lang: str = "uz") -> ReplyKeyboardMarkup:
    kb = [
        [
            KeyboardButton(text=t("btn_questions", lang)),
            KeyboardButton(text=t("btn_cases", lang)),
        ],
        [
            KeyboardButton(text=t("btn_preps", lang)),
            KeyboardButton(text=t("btn_schemes", lang)),
        ],
        [
            KeyboardButton(text=t("btn_sim", lang)),
            KeyboardButton(text=t("btn_search", lang)),
        ],
        [
            KeyboardButton(text=t("btn_lang", lang)),
            KeyboardButton(text=t("btn_help", lang)),
        ],
    ]
    return ReplyKeyboardMarkup(keyboard=kb, resize_keyboard=True)

def get_lang_inline_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text="🇺🇿 O'zbekcha", callback_data="set_lang:uz"),
            ],
            [
                InlineKeyboardButton(text="🇷🇺 Русский язык", callback_data="set_lang:ru"),
            ],
        ]
    )

def localize_txt(text: str, lang: str) -> str:
    if not text:
        return ""
    if lang == "uz_cyr":
        return lat_to_cyr(text)
    elif lang == "uz":
        return cyr_to_lat(text)
    return text

# -------------------------------------------------------------
# COMMAND HANDLERS
# -------------------------------------------------------------
@dp.message(CommandStart())
async def cmd_start(message: Message):
    lang = store.lang(message.from_user.id)
    await message.answer(
        t("welcome", lang),
        reply_markup=get_main_menu(lang),
        parse_mode=ParseMode.HTML,
    )
    # t.me/<bot>?start=pro (the Mini App's "Get PRO" button) shows the payment details at once
    if (message.text or "").split()[1:2] == ["pro"]:
        await message.answer(ADMIN.pro_text(message.from_user.id, lang), parse_mode=ParseMode.HTML)

@dp.message(Command("til"))
async def cmd_til(message: Message):
    await message.answer(
        "🌐 <b>Iltimos, o'zingizga qulay tilni tanlang / Пожалуйста, выберите язык:</b>",
        reply_markup=get_lang_inline_kb(),
        parse_mode=ParseMode.HTML,
    )

@dp.message(Command("yordam"))
@dp.message(Command("help"))
async def cmd_help(message: Message):
    lang = store.lang(message.from_user.id)
    await message.answer(
        t("help_text", lang) + ADMIN.help_extra(message.from_user.id, lang),
        parse_mode=ParseMode.HTML,
    )

@dp.message(Command("savol"))
async def cmd_savol(message: Message):
    lang = store.lang(message.from_user.id)
    args = message.text.split()
    if len(args) > 1 and args[1].isdigit():
        qid = int(args[1])
        if qid in QUESTIONS:
            await send_question(message.chat.id, qid, lang=lang)
            return
    await send_question(message.chat.id, pick(message.from_user.id, "q", QUESTIONS), lang=lang)

@dp.message(Command("masala"))
async def cmd_masala(message: Message):
    lang = store.lang(message.from_user.id)
    args = message.text.split()
    if len(args) > 1 and args[1].isdigit():
        cid = int(args[1])
        if cid in CASES:
            await send_case(message.chat.id, cid, lang=lang)
            return
    await send_case(message.chat.id, pick(message.from_user.id, "c", CASES), lang=lang)

@dp.message(Command("preparat"))
async def cmd_preparat(message: Message):
    lang = store.lang(message.from_user.id)
    args = message.text.split()
    if len(args) > 1 and args[1].isdigit():
        pid = int(args[1])
        if pid in PREPARATIONS:
            await send_preparation(message.chat.id, pid, lang=lang)
            return
    await send_preparation(message.chat.id, pick(message.from_user.id, "p", PREPARATIONS), lang=lang)

@dp.message(Command("sxema"))
async def cmd_sxema(message: Message):
    lang = store.lang(message.from_user.id)
    args = message.text.split()
    if len(args) > 1 and args[1].isdigit():
        sid = int(args[1])
        if sid in SCHEMES:
            await send_scheme(message.chat.id, sid, lang=lang)
            return
    await send_scheme(message.chat.id, pick(message.from_user.id, "s", SCHEMES), lang=lang)

@dp.message(Command("bilet"))
async def cmd_bilet(message: Message):
    lang = store.lang(message.from_user.id)
    await generate_ticket(message.chat.id, lang=lang)

# -------------------------------------------------------------
# MENU BUTTON HANDLERS
# -------------------------------------------------------------
@dp.message(F.text.contains("Nazariy") | F.text.contains("Назарий") | F.text.contains("Теоретические"))
async def menu_questions(message: Message):
    lang = store.lang(message.from_user.id)
    qid = pick(message.from_user.id, "q", QUESTIONS)
    await send_question(message.chat.id, qid, lang=lang)

@dp.message(F.text.contains("Vaziyatli") | F.text.contains("Вазиятли") | F.text.contains("Ситуационные"))
async def menu_cases(message: Message):
    lang = store.lang(message.from_user.id)
    cid = pick(message.from_user.id, "c", CASES)
    await send_case(message.chat.id, cid, lang=lang)

@dp.message(F.text.contains("Preparat") | F.text.contains("Препарат"))
async def menu_preparations(message: Message):
    lang = store.lang(message.from_user.id)
    pid = pick(message.from_user.id, "p", PREPARATIONS)
    await send_preparation(message.chat.id, pid, lang=lang)

@dp.message(F.text.contains("Sxema") | F.text.contains("Схема"))
async def menu_schemes(message: Message):
    lang = store.lang(message.from_user.id)
    sid = pick(message.from_user.id, "s", SCHEMES)
    await send_scheme(message.chat.id, sid, lang=lang)

@dp.message(F.text.contains("trenajyor") | F.text.contains("тренажёр") | F.text.contains("тренажер"))
async def menu_sim(message: Message):
    lang = store.lang(message.from_user.id)
    await generate_ticket(message.chat.id, lang=lang)

@dp.message(F.text.contains("Qidiruv") | F.text.contains("Қидирув") | F.text.contains("Поиск"))
async def menu_search(message: Message):
    lang = store.lang(message.from_user.id)
    await message.answer(t("search_prompt", lang), parse_mode=ParseMode.HTML)

@dp.message(F.text.contains("Tilni") | F.text.contains("Тилни") | F.text.contains("Выбор языка"))
async def menu_lang(message: Message):
    await cmd_til(message)

@dp.message(F.text.contains("Yordam") | F.text.contains("Ёрдам") | F.text.contains("Справка"))
async def menu_help(message: Message):
    await cmd_help(message)

# -------------------------------------------------------------
# 1. NAZARIY SAVOLLAR (QUESTIONS)
# -------------------------------------------------------------
def get_question_kb(qid: int, show_answer: bool, lang: str) -> InlineKeyboardMarkup:
    total = len(QUESTIONS)
    prev_id = total if qid <= 1 else qid - 1
    next_id = 1 if qid >= total else qid + 1

    ans_btn = InlineKeyboardButton(
        text=t("hide_answer", lang) if show_answer else t("show_answer", lang),
        callback_data=f"q_ans:{qid}:{0 if show_answer else 1}",
    )
    fix_btn = InlineKeyboardButton(
        text="✏️ Javobni to'g'rilash",
        callback_data=f"fix:q:{qid}",
    )
    nav_row = [
        InlineKeyboardButton(text=t("prev_btn", lang), callback_data=f"q_nav:{prev_id}"),
        InlineKeyboardButton(text=f"🎲 {t('random_btn', lang)}", callback_data="q_rand"),
        InlineKeyboardButton(text=t("next_btn", lang), callback_data=f"q_nav:{next_id}"),
    ]
    tools_row = [
        InlineKeyboardButton(text=f"📑 {t('list_btn', lang)} (1-111)", callback_data="q_list:1"),
    ]
    return InlineKeyboardMarkup(inline_keyboard=[[ans_btn, fix_btn], nav_row, tools_row])

async def send_question(chat_id: int, qid: int, show_answer: bool = False, message_to_edit: Message = None, lang: str = "uz"):
    q = QUESTIONS.get(qid)
    if not q:
        return
    if not ADMIN.can_open(chat_id, "q", qid):
        await ADMIN.send_locked(chat_id, "q", qid, lang)
        return

    q_text = q.get("question_uz") if lang == "uz" else R(q, "question", lang)
    if not q_text:
        q_text = q.get("question", "")
    q_text = localize_txt(q_text, lang)

    cat = q.get("category", "")
    cat = RU_CATEGORIES.get(cat, cat) if lang == "ru" else localize_txt(cat, lang)
    ans_text = localize_txt(R(q, "answer_clean", lang), lang)

    msg_text = f"📚 <b>{t('btn_questions', lang).split()[0]} #{q['id']} / {len(QUESTIONS)}</b>\n"
    if cat:
        msg_text += f"🏷️ <i>{cat}</i>\n\n"
    else:
        msg_text += "\n"

    msg_text += f"❓ <b>{q_text}</b>\n"

    if show_answer and ans_text:
        msg_text += f"\n━━━━━━━━━━━━━━━━━━━━\n💡 <b>{t('show_answer', lang).split()[-1]}:</b>\n\n{ans_text}"

    kb = get_question_kb(qid, show_answer, lang)

    # Chunk if message is longer than 4000
    chunks = split_message(msg_text, limit=3900)
    if message_to_edit:
        try:
            if len(chunks) == 1:
                await message_to_edit.edit_text(chunks[0], reply_markup=kb, parse_mode=ParseMode.HTML)
            else:
                await message_to_edit.edit_text(chunks[0], parse_mode=ParseMode.HTML)
                for chunk in chunks[1:-1]:
                    await bot.send_message(chat_id, chunk, parse_mode=ParseMode.HTML)
                await bot.send_message(chat_id, chunks[-1], reply_markup=kb, parse_mode=ParseMode.HTML)
            return
        except Exception as e:
            logging.debug(f"Edit question fallback: {e}")

    if len(chunks) == 1:
        await bot.send_message(chat_id, chunks[0], reply_markup=kb, parse_mode=ParseMode.HTML)
    else:
        for chunk in chunks[:-1]:
            await bot.send_message(chat_id, chunk, parse_mode=ParseMode.HTML)
        await bot.send_message(chat_id, chunks[-1], reply_markup=kb, parse_mode=ParseMode.HTML)

# -------------------------------------------------------------
# 2. VAZIYATLI MASALALAR (CASES)
# -------------------------------------------------------------
def get_case_kb(cid: int, show_solution: bool, lang: str) -> InlineKeyboardMarkup:
    total = len(CASES)
    prev_id = total if cid <= 1 else cid - 1
    next_id = 1 if cid >= total else cid + 1

    sol_btn = InlineKeyboardButton(
        text=t("hide_answer", lang) if show_solution else t("show_solution", lang),
        callback_data=f"c_sol:{cid}:{0 if show_solution else 1}",
    )
    fix_btn = InlineKeyboardButton(
        text="✏️ Javobni to'g'rilash",
        callback_data=f"fix:c:{cid}",
    )
    nav_row = [
        InlineKeyboardButton(text=t("prev_btn", lang), callback_data=f"c_nav:{prev_id}"),
        InlineKeyboardButton(text=f"🎲 {t('random_btn', lang)}", callback_data="c_rand"),
        InlineKeyboardButton(text=t("next_btn", lang), callback_data=f"c_nav:{next_id}"),
    ]
    tools_row = [
        InlineKeyboardButton(text=f"📑 {t('list_btn', lang)} (1-85)", callback_data="c_list:1"),
    ]
    return InlineKeyboardMarkup(inline_keyboard=[[sol_btn, fix_btn], nav_row, tools_row])

async def send_case(chat_id: int, cid: int, show_solution: bool = False, message_to_edit: Message = None, lang: str = "uz"):
    c = CASES.get(cid)
    if not c:
        return
    if not ADMIN.can_open(chat_id, "c", cid):
        await ADMIN.send_locked(chat_id, "c", cid, lang)
        return

    title = c.get("title_uz") if lang == "uz" else R(c, "title", lang)
    title = localize_txt(title or c.get("title", ""), lang)

    text = c.get("case_text_uz") if lang == "uz" else R(c, "case_text", lang)
    text = localize_txt(text or c.get("case_text", ""), lang)

    sub_q = R(c, "sub_questions", lang) or []
    solution = localize_txt(R(c, "solution_clean", lang), lang)

    msg_text = f"🩺 <b>{t('btn_cases', lang).split()[0]} #{c['id']} / {len(CASES)}</b>\n"
    msg_text += f"📌 <b>{title}</b>\n\n"
    msg_text += f"📋 <i>{L('Klinik vaziyat', 'Клиническая ситуация', lang)}:</i>\n{text}\n"

    if sub_q:
        msg_text += f"\n❓ <b>{L('Savollar', 'Вопросы', lang)}:</b>\n"
        for sq in sub_q:
            msg_text += f"• {localize_txt(sq, lang)}\n"

    if show_solution and solution:
        msg_text += f"\n━━━━━━━━━━━━━━━━━━━━\n💡 <b>{t('show_solution', lang)}:</b>\n\n{solution}"

    kb = get_case_kb(cid, show_solution, lang)

    chunks = split_message(msg_text, limit=3900)
    if message_to_edit:
        try:
            if len(chunks) == 1:
                await message_to_edit.edit_text(chunks[0], reply_markup=kb, parse_mode=ParseMode.HTML)
            else:
                await message_to_edit.edit_text(chunks[0], parse_mode=ParseMode.HTML)
                for chunk in chunks[1:-1]:
                    await bot.send_message(chat_id, chunk, parse_mode=ParseMode.HTML)
                await bot.send_message(chat_id, chunks[-1], reply_markup=kb, parse_mode=ParseMode.HTML)
            return
        except Exception as e:
            logging.debug(f"Edit case fallback: {e}")

    if len(chunks) == 1:
        await bot.send_message(chat_id, chunks[0], reply_markup=kb, parse_mode=ParseMode.HTML)
    else:
        for chunk in chunks[:-1]:
            await bot.send_message(chat_id, chunk, parse_mode=ParseMode.HTML)
        await bot.send_message(chat_id, chunks[-1], reply_markup=kb, parse_mode=ParseMode.HTML)

# -------------------------------------------------------------
# 3. MIKROSKOPIK PREPARATLAR (PREPARATIONS)
# -------------------------------------------------------------
def get_prep_kb(pid: int, mode: str, show_layers: bool, show_qa: bool, lang: str) -> InlineKeyboardMarkup:
    total = len(PREPARATIONS)
    prev_id = total if pid <= 1 else pid - 1
    next_id = 1 if pid >= total else pid + 1

    toggle_mode = "atlas" if mode == "micro" else "micro"
    toggle_text = t("show_atlas", lang) if mode == "micro" else t("show_micro", lang)

    row1 = [
        InlineKeyboardButton(text=toggle_text, callback_data=f"p_mode:{pid}:{toggle_mode}"),
        InlineKeyboardButton(text=f"📝 {t('show_layers', lang)}", callback_data=f"p_layers:{pid}"),
    ]
    row2 = [
        InlineKeyboardButton(text=f"❓ {t('show_exam_qa', lang)}", callback_data=f"p_qa:{pid}"),
        InlineKeyboardButton(text="✏️ To'g'rilash", callback_data=f"fix:p:{pid}"),
        InlineKeyboardButton(text=f"🎲 {t('random_btn', lang)}", callback_data="p_rand"),
    ]
    row3 = [
        InlineKeyboardButton(text=t("prev_btn", lang), callback_data=f"p_nav:{prev_id}:{mode}"),
        InlineKeyboardButton(text=t("next_btn", lang), callback_data=f"p_nav:{next_id}:{mode}"),
    ]
    row4 = [
        InlineKeyboardButton(text=f"📑 {t('list_btn', lang)} (1-51)", callback_data="p_list:1"),
    ]
    return InlineKeyboardMarkup(inline_keyboard=[row1, row2, row3, row4])

async def send_preparation(chat_id: int, pid: int, mode: str = "micro", lang: str = "uz"):
    p = PREPARATIONS.get(pid)
    if not p:
        return
    if not ADMIN.can_open(chat_id, "p", pid):
        await ADMIN.send_locked(chat_id, "p", pid, lang)
        return

    name = localize_txt(R(p, "name", lang), lang)
    lat_name = p.get("name_lat", "")
    stain = localize_txt(R(p, "staining", lang), lang)
    diag = localize_txt(R(p, "diagnostic_key", lang), lang)

    # Choose image
    img_rel = p.get("micro_image") if mode == "micro" else p.get("atlas_image")
    img_path = os.path.join(APP_DIR, img_rel)
    if mode == "micro" and not os.path.exists(img_path) and p.get("atlas_image"):
        # No microscope photo for this slide yet (e.g. 31, 51): show the atlas picture instead.
        img_path = os.path.join(APP_DIR, p["atlas_image"])
        mode = "atlas"
    if mode == "atlas" and lang == "ru":
        # Russian atlas page (Yushkantseva) for Russian-speaking students, when there is a matching one.
        ru_rel = ATLAS_RU.get(str(p["id"]))
        if ru_rel and os.path.exists(os.path.join(BOT_DIR, ru_rel)):
            img_path = os.path.join(BOT_DIR, ru_rel)

    caption = f"🔬 <b>{t('btn_preps', lang).split()[0]} #{p['id']} / {len(PREPARATIONS)}</b>\n"
    caption += f"🧫 <b>{name}</b>\n"
    if lat_name:
        caption += f"🏛️ <i>{lat_name}</i>\n"
    if stain:
        caption += "🎨 <b>" + L("Bo'yash", "Окраска", lang) + f":</b> {stain}\n"
    if diag:
        caption += f"🔍 <b>{L('Diagnostika belgisi', 'Диагностический признак', lang)}:</b> {diag}\n"

    if mode == "micro":
        mode_label = L("🔬 Haqiqiy mikroskop fotosurati", "🔬 Микрофотография препарата", lang)
    else:
        mode_label = L("📖 O'quv atlas diagrammasi", "📖 Схема из учебного атласа", lang)
    caption += "\n<i>" + L("Ko'rinish", "Вид", lang) + f": {mode_label}</i>"

    kb = get_prep_kb(pid, mode, False, False, lang)

    if os.path.exists(img_path):
        photo = FSInputFile(img_path)
        await bot.send_photo(chat_id, photo, caption=caption[:1020], reply_markup=kb, parse_mode=ParseMode.HTML)
    else:
        await bot.send_message(chat_id, caption, reply_markup=kb, parse_mode=ParseMode.HTML)

# -------------------------------------------------------------
# 4. SXEMALAR VA DIAGRAMMALAR (SCHEMES) - 83 TA
# -------------------------------------------------------------
def get_scheme_kb(sid: int, show_answer: bool, lang: str) -> InlineKeyboardMarkup:
    total = len(SCHEMES)
    prev_id = total if sid <= 1 else sid - 1
    next_id = 1 if sid >= total else sid + 1

    ans_btn = InlineKeyboardButton(
        text=t("hide_answer", lang) if show_answer else t("show_structures", lang),
        callback_data=f"s_ans:{sid}:{0 if show_answer else 1}",
    )
    fix_btn = InlineKeyboardButton(
        text="✏️ Javobni to'g'rilash",
        callback_data=f"fix:s:{sid}",
    )
    nav_row = [
        InlineKeyboardButton(text=t("prev_btn", lang), callback_data=f"s_nav:{prev_id}"),
        InlineKeyboardButton(text=f"🎲 {t('random_btn', lang)}", callback_data="s_rand"),
        InlineKeyboardButton(text=t("next_btn", lang), callback_data=f"s_nav:{next_id}"),
    ]
    tools_row = [
        InlineKeyboardButton(text=f"📑 {t('list_btn', lang)} (1-83)", callback_data="s_list:1"),
    ]
    return InlineKeyboardMarkup(inline_keyboard=[[ans_btn, fix_btn], nav_row, tools_row])

async def send_scheme(chat_id: int, sid: int, show_answer: bool = False, lang: str = "uz"):
    s = SCHEMES.get(sid)
    if not s:
        return
    if not ADMIN.can_open(chat_id, "s", sid):
        await ADMIN.send_locked(chat_id, "s", sid, lang)
        return

    if lang == "ru":
        title = s.get("title_ru") or s.get("title_cyr") or s.get("title", "")
        question = s.get("question_ru") or s.get("question_cyr") or s.get("question", "")
    else:
        title = localize_txt(s.get("title_uz") or s.get("title", ""), lang)
        question = localize_txt(s.get("question_uz") or s.get("question", ""), lang)

    cat = localize_txt(s.get("category", ""), lang)

    img_rel = s.get("image", f"images/schemes/image{sid}.png")
    img_path = os.path.join(APP_DIR, img_rel)

    caption = f"📊 <b>{t('btn_schemes', lang).split()[0]} #{s['id']} / {len(SCHEMES)}</b>\n"
    if cat:
        caption += f"🏷️ <i>{cat}</i>\n"
    caption += f"📌 <b>{title}</b>\n\n"
    caption += f"🎯 <b>Topshiriq:</b> {question}\n"

    kb = get_scheme_kb(sid, show_answer, lang)

    if not show_answer:
        hint = L("Sxemadagi 1, 2, 3... raqamlarni aniqlang va javobni tekshirish uchun quyidagi tugmani bosing.",
                 "Определите обозначения 1, 2, 3... на схеме и нажмите кнопку ниже, чтобы проверить ответ.", lang)
        caption += f"\n💡 <i>{hint}</i>"

    if os.path.exists(img_path):
        photo = FSInputFile(img_path)
        await bot.send_photo(chat_id, photo, caption=caption[:1020], reply_markup=kb, parse_mode=ParseMode.HTML)
    else:
        await bot.send_message(chat_id, caption, reply_markup=kb, parse_mode=ParseMode.HTML)

    if show_answer:
        ans = scheme_answer(s, lang)
        ans_msg = f"🎯 <b>#{sid}. {title} — {t('show_structures', lang)}:</b>\n\n{ans}"
        chunks = split_message(ans_msg, limit=3900)
        for chunk in chunks:
            await bot.send_message(chat_id, chunk, parse_mode=ParseMode.HTML)

# -------------------------------------------------------------
# 5. IMTIHON TRENAJYORI (EXAM SIMULATOR)
# -------------------------------------------------------------
async def generate_ticket(chat_id: int, lang: str = "uz"):
    ticket_id = random.randint(100, 999)
    q_id = pick(chat_id, "q", QUESTIONS)
    c_id = pick(chat_id, "c", CASES)
    p_id = pick(chat_id, "p", PREPARATIONS)
    s_id = pick(chat_id, "s", SCHEMES)

    q = QUESTIONS[q_id]
    c = CASES[c_id]
    p = PREPARATIONS[p_id]
    s = SCHEMES[s_id]

    q_title = localize_txt(q.get("question_uz") if lang == "uz" else R(q, "question", lang), lang)
    c_title = localize_txt(c.get("title_uz") if lang == "uz" else R(c, "title", lang), lang)
    p_title = localize_txt(R(p, "name", lang), lang)
    if lang == "ru":
        s_title = s.get("title_ru") or s.get("title", "")
    else:
        s_title = localize_txt(s.get("title_uz") if lang == "uz" else s.get("title", ""), lang)

    if lang == "ru":
        text = f"🎯 <b>БИЛЕТ УСТНОГО ЭКЗАМЕНА ПО ГИСТОЛОГИИ #{ticket_id}</b>\n"
        text += "<i>4 задания по требованиям настоящего экзамена:</i>\n\n"
        text += f"1️⃣ <b>Теоретический вопрос #{q_id}:</b>\n{q_title}\n\n"
        text += f"2️⃣ <b>Ситуационная задача #{c_id}:</b>\n{c_title}\n\n"
        text += f"3️⃣ <b>Микропрепарат #{p_id}:</b>\n{p_title} ({p.get('name_lat', '')})\n\n"
        text += f"4️⃣ <b>Экзаменационная схема #{s_id}:</b>\n{s_title}\n\n"
        text += "👇 <i>Откройте каждое задание кнопками ниже и проверьте ответы:</i>"
    else:
        text = f"🎯 <b>GISTOLOGIYA OG'ZAKI IMTIHON BILETI #{ticket_id}</b>\n"
        text += f"<i>Haqiqiy imtihon talablari asosida 4 ta topshiriq:</i>\n\n"
        text += f"1️⃣ <b>Nazariy savol #{q_id}:</b>\n{q_title}\n\n"
        text += f"2️⃣ <b>Vaziyatli masala #{c_id}:</b>\n{c_title}\n\n"
        text += f"3️⃣ <b>Mikroskopik preparat #{p_id}:</b>\n{p_title} ({p.get('name_lat', '')})\n\n"
        text += f"4️⃣ <b>Imtihon sxemasi #{s_id}:</b>\n{s_title}\n\n"
        text += "👇 <i>Har bir topshiriqni ochish va javoblarini tekshirish uchun quyidagi tugmalardan foydalaning:</i>"

    kb = InlineKeyboardMarkup(
        inline_keyboard=[
            [
                InlineKeyboardButton(text=f"1️⃣ {L('Savolni ochish', 'Открыть вопрос', lang)} (#{q_id})", callback_data=f"q_nav:{q_id}"),
            ],
            [
                InlineKeyboardButton(text=f"2️⃣ {L('Masalani ochish', 'Открыть задачу', lang)} (#{c_id})", callback_data=f"c_nav:{c_id}"),
            ],
            [
                InlineKeyboardButton(text=f"3️⃣ {L('Preparatni ochish', 'Открыть препарат', lang)} (#{p_id})", callback_data=f"p_nav:{p_id}:micro"),
            ],
            [
                InlineKeyboardButton(text=f"4️⃣ {L('Sxemani ochish', 'Открыть схему', lang)} (#{s_id})", callback_data=f"s_nav:{s_id}"),
            ],
            [
                InlineKeyboardButton(text=L("🎲 Yangi bilet yaratish", "🎲 Новый билет", lang), callback_data="sim_new"),
            ],
        ]
    )

    await bot.send_message(chat_id, text, reply_markup=kb, parse_mode=ParseMode.HTML)

# -------------------------------------------------------------
# 6. CALLBACK QUERY ROUTER
# -------------------------------------------------------------
@dp.callback_query()
async def handle_callbacks(callback: CallbackQuery):
    data = callback.data
    user_id = callback.from_user.id
    lang = store.lang(user_id)
    chat_id = callback.message.chat.id

    try:
        m = re.match(r"^([qcps])_(?:ans|nav|sol|mode|layers|qa):(\d+)", data or "")
        if m and not ADMIN.can_open(user_id, m.group(1), int(m.group(2))):
            await callback.answer()
            await ADMIN.send_locked(chat_id, m.group(1), int(m.group(2)), lang)
            return

        if data.startswith("set_lang:"):
            new_lang = data.split(":")[1]
            if new_lang not in ("uz", "ru"):
                await callback.answer()
                return
            await store.set_lang(user_id, new_lang)
            await callback.answer("Til o'zgartirildi! / Язык изменён!")
            await callback.message.answer(
                t("welcome", new_lang),
                reply_markup=get_main_menu(new_lang),
                parse_mode=ParseMode.HTML,
            )
            return

        # Fix / Correction callback
        if data.startswith("fix:"):
            parts = data.split(":")
            itype = parts[1]
            iid = int(parts[2])
            type_names = {'q': "Nazariy savol", 'c': "Vaziyatli masala", 'p': "Preparat", 's': "Sxema"}
            tname = type_names.get(itype, "Savol")

            title = ""
            if itype == 'q':
                title = QUESTIONS.get(iid, {}).get("question_uz") or QUESTIONS.get(iid, {}).get("question", "")
            elif itype == 'c':
                title = CASES.get(iid, {}).get("title_uz") or CASES.get(iid, {}).get("title", "")
            elif itype == 'p':
                title = PREPARATIONS.get(iid, {}).get("name", "")
            elif itype == 's':
                title = SCHEMES.get(iid, {}).get("title_uz") or SCHEMES.get(iid, {}).get("title", "")

            PENDING_FIX[user_id] = {
                'type': itype,
                'type_name': tname,
                'id': iid,
                'title': title[:120]
            }
            await callback.answer()
            await callback.message.answer(
                f"✏️ <b>{tname} #{iid} uchun to'g'rilash kiritish:</b>\n\n"
                f"📌 <i>{title[:200]}</i>\n\n"
                f"Iltimos, ushbu savol uchun <b>to'g'ri deb hisoblagan javobingizni yoki ustoz izohini</b> xabar sifatida yozib yuboring:\n\n"
                f"<i>(Bekor qilish uchun /cancel deb yozing)</i>",
                parse_mode=ParseMode.HTML
            )
            return

        # Questions
        if data.startswith("q_ans:"):
            _, qid, show = data.split(":")
            await callback.answer()
            await send_question(chat_id, int(qid), show_answer=(show == "1"), message_to_edit=callback.message, lang=lang)
            return

        if data.startswith("q_nav:"):
            qid = int(data.split(":")[1])
            await callback.answer()
            await send_question(chat_id, qid, show_answer=False, message_to_edit=callback.message, lang=lang)
            return

        if data == "q_rand":
            qid = pick(user_id, "q", QUESTIONS)
            await callback.answer()
            await send_question(chat_id, qid, show_answer=False, message_to_edit=callback.message, lang=lang)
            return

        if data.startswith("q_list:"):
            page = int(data.split(":")[1])
            await callback.answer()
            await show_list_page(callback.message, "q", page, len(QUESTIONS), lang)
            return

        # Cases
        if data.startswith("c_sol:"):
            _, cid, show = data.split(":")
            await callback.answer()
            await send_case(chat_id, int(cid), show_solution=(show == "1"), message_to_edit=callback.message, lang=lang)
            return

        if data.startswith("c_nav:"):
            cid = int(data.split(":")[1])
            await callback.answer()
            await send_case(chat_id, cid, show_solution=False, message_to_edit=callback.message, lang=lang)
            return

        if data == "c_rand":
            cid = pick(user_id, "c", CASES)
            await callback.answer()
            await send_case(chat_id, cid, show_solution=False, message_to_edit=callback.message, lang=lang)
            return

        if data.startswith("c_list:"):
            page = int(data.split(":")[1])
            await callback.answer()
            await show_list_page(callback.message, "c", page, len(CASES), lang)
            return

        # Preparations
        if data.startswith("p_mode:"):
            _, pid, mode = data.split(":")
            await callback.answer()
            await send_preparation(chat_id, int(pid), mode=mode, lang=lang)
            return

        if data.startswith("p_nav:"):
            parts = data.split(":")
            pid = int(parts[1])
            mode = parts[2] if len(parts) > 2 else "micro"
            await callback.answer()
            await send_preparation(chat_id, pid, mode=mode, lang=lang)
            return

        if data == "p_rand":
            pid = pick(user_id, "p", PREPARATIONS)
            await callback.answer()
            await send_preparation(chat_id, pid, mode="micro", lang=lang)
            return

        if data.startswith("p_layers:"):
            pid = int(data.split(":")[1])
            p = PREPARATIONS.get(pid)
            await callback.answer()
            if p:
                layers = localize_txt(R(p, "layers", lang), lang)
                desc = localize_txt(R(p, "atlas_desc", lang), lang)
                msg = f"📝 <b>#{pid}. {R(p, 'name', lang)} — {t('show_layers', lang)}:</b>\n\n{layers}"
                if desc:
                    msg += f"\n\n📖 <i>{L('Atlas tavsifi', 'Описание в атласе', lang)}:</i>\n{desc}"
                ex = prep_extra(pid, lang)
                if ex.get("steps"):
                    msg += f"\n\n🔬 <b>{L('Mikroskopda qanday topiladi', 'Как найти под микроскопом', lang)}:</b>\n{ex['steps']}"
                if ex.get("diff"):
                    diff_title = L("O'xshash preparatlardan farqi", "Отличие от похожих препаратов", lang)
                    msg += f"\n\n🎯 <b>{diff_title}:</b>\n{ex['diff']}"
                chunks = split_message(msg, limit=3900)
                for chunk in chunks:
                    await bot.send_message(chat_id, chunk, parse_mode=ParseMode.HTML)
            return

        if data.startswith("p_qa:"):
            pid = int(data.split(":")[1])
            p = PREPARATIONS.get(pid)
            await callback.answer()
            if p:
                qa = localize_txt(R(p, "exam_questions", lang), lang)
                msg = f"❓ <b>#{pid}. {R(p, 'name', lang)} — {t('show_exam_qa', lang)}:</b>\n\n{qa}"
                extra_qa = prep_extra(pid, lang).get("qa")
                if extra_qa:
                    msg += f"\n{extra_qa}"
                chunks = split_message(msg, limit=3900)
                for chunk in chunks:
                    await bot.send_message(chat_id, chunk, parse_mode=ParseMode.HTML)
            return

        if data.startswith("p_list:"):
            page = int(data.split(":")[1])
            await callback.answer()
            await show_list_page(callback.message, "p", page, len(PREPARATIONS), lang)
            return

        # Schemes
        if data.startswith("s_ans:"):
            _, sid, show = data.split(":")
            await callback.answer()
            if show == "1":
                s = SCHEMES.get(int(sid))
                if s:
                    ans = scheme_answer(s, lang)
                    if lang == "ru":
                        title = s.get("title_ru") or s.get("title", "")
                    else:
                        title = localize_txt(s.get("title_uz") or s.get("title", ""), lang)
                    msg = f"🎯 <b>#{sid}. {title} — {t('show_structures', lang)}:</b>\n\n{ans}"
                    chunks = split_message(msg, limit=3900)
                    for chunk in chunks:
                        await bot.send_message(chat_id, chunk, parse_mode=ParseMode.HTML)
            return

        if data.startswith("s_nav:"):
            sid = int(data.split(":")[1])
            await callback.answer()
            await send_scheme(chat_id, sid, show_answer=False, lang=lang)
            return

        if data == "s_rand":
            sid = pick(user_id, "s", SCHEMES)
            await callback.answer()
            await send_scheme(chat_id, sid, show_answer=False, lang=lang)
            return

        if data.startswith("s_list:"):
            page = int(data.split(":")[1])
            await callback.answer()
            await show_list_page(callback.message, "s", page, len(SCHEMES), lang)
            return

        if data == "sim_new":
            await callback.answer()
            await generate_ticket(chat_id, lang=lang)
            return

    except Exception as e:
        logging.error(f"Error handling callback {data}: {e}", exc_info=True)
        await callback.answer("Xatolik yuz berdi.", show_alert=False)

# -------------------------------------------------------------
# 7. LIST PAGINATION HELPER
# -------------------------------------------------------------
async def show_list_page(message: Message, item_type: str, page: int, total_items: int, lang: str):
    per_page = 15
    total_pages = (total_items + per_page - 1) // per_page
    page = max(1, min(page, total_pages))

    start_idx = (page - 1) * per_page + 1
    end_idx = min(page * per_page, total_items)

    type_titles = {
        "q": "📚 Nazariy savollar ro'yxati",
        "c": "🩺 Vaziyatli masalalar ro'yxati",
        "p": "🔬 Mikroskopik preparatlar ro'yxati",
        "s": "📊 Sxemalar ro'yxati",
    }
    title = localize_txt(type_titles.get(item_type, "Ro'yxat"), lang)

    text = f"📑 <b>{title}</b>\n<i>Sahifa: {page} / {total_pages} ({start_idx} - {end_idx})</i>\n\n"
    text += "Kerakli raqamni bosing:"

    keyboard = []
    # 5 buttons per row
    row = []
    for num in range(start_idx, end_idx + 1):
        label = f"{num}" if ADMIN.can_open(message.chat.id, item_type, num) else f"🔒{num}"
        row.append(InlineKeyboardButton(text=label, callback_data=f"{item_type}_nav:{num}"))
        if len(row) == 5:
            keyboard.append(row)
            row = []
    if row:
        keyboard.append(row)

    # Nav row
    nav_row = []
    if page > 1:
        nav_row.append(InlineKeyboardButton(text="⬅️ Oldingi 15", callback_data=f"{item_type}_list:{page - 1}"))
    if page < total_pages:
        nav_row.append(InlineKeyboardButton(text="Keyingi 15 ➡️", callback_data=f"{item_type}_list:{page + 1}"))
    if nav_row:
        keyboard.append(nav_row)

    kb = InlineKeyboardMarkup(inline_keyboard=keyboard)
    try:
        await message.edit_text(text, reply_markup=kb, parse_mode=ParseMode.HTML)
    except Exception:
        await message.answer(text, reply_markup=kb, parse_mode=ParseMode.HTML)

# -------------------------------------------------------------
# 8. TEXT SEARCH HANDLER
# -------------------------------------------------------------
@dp.message()
async def handle_search_query(message: Message):
    text = (message.text or "").strip()
    if not text or text.startswith("/"):
        return

    user_id = message.from_user.id
    if user_id in PENDING_FIX:
        data = PENDING_FIX.pop(user_id)
        user_name = f"{message.from_user.first_name or ''} {message.from_user.last_name or ''}".strip()
        if message.from_user.username:
            user_name += f" (@{message.from_user.username})"

        await store.add_correction(
            user_id=user_id,
            user_name=user_name,
            item_type=data['type_name'],
            item_id=data['id'],
            item_title=data['title'],
            text=text
        )

        await message.answer(
            "✅ <b>Katta rahmat!</b> Siz kiritgan to'g'rilash muvaffaqiyatli qabul qilindi va adminga yuborildi.\n"
            "Tez orada ko'rib chiqilib, platformada yangilanadi.",
            parse_mode=ParseMode.HTML
        )

        try:
            admin_msg = (
                f"🔔 <b>YANGI TUZATISH / USTOZ TAHRIRI!</b>\n\n"
                f"📌 <b>Bo'lim:</b> {data['type_name']} #{data['id']}\n"
                f"🏷 <b>Mavzu:</b> {data['title']}\n"
                f"👤 <b>Kimdan:</b> {user_name} (ID: <code>{user_id}</code>)\n\n"
                f"📝 <b>Taklif qilingan to'g'ri javob:</b>\n{text}"
            )
            await bot.send_message(ADMIN_ID, admin_msg, parse_mode=ParseMode.HTML)
        except Exception as e:
            logging.warning(f"Could not notify admin: {e}")
        return


    lang = store.lang(message.from_user.id)
    query = text.lower()

    # Search in Questions
    q_matches = []
    for q in QUESTIONS.values():
        haystack = f"{q.get('question', '')} {q.get('question_uz', '')} {q.get('keywords', '')} {q.get('question_ru', '')}".lower()
        if query in haystack:
            q_matches.append(q)

    # Search in Cases
    c_matches = []
    for c in CASES.values():
        haystack = f"{c.get('title', '')} {c.get('title_uz', '')} {c.get('case_text', '')} {c.get('title_ru', '')} {c.get('case_text_ru', '')}".lower()
        if query in haystack:
            c_matches.append(c)

    # Search in Preparations
    p_matches = []
    for p in PREPARATIONS.values():
        haystack = f"{p.get('name', '')} {p.get('name_lat', '')} {p.get('diagnostic_key', '')} {p.get('name_ru', '')} {p.get('diagnostic_key_ru', '')}".lower()
        if query in haystack:
            p_matches.append(p)

    # Search in Schemes
    s_matches = []
    for s in SCHEMES.values():
        haystack = f"{s.get('title', '')} {s.get('title_uz', '')} {s.get('question', '')} {s.get('category', '')}".lower()
        if query in haystack:
            s_matches.append(s)

    total_matches = len(q_matches) + len(c_matches) + len(p_matches) + len(s_matches)

    if total_matches == 0:
        await message.answer(
            t("search_empty", lang).format(query=text),
            parse_mode=ParseMode.HTML,
        )
        return

    res_text = t("search_results", lang).format(query=text)
    buttons = []

    if q_matches:
        res_text += f"\n📚 <b>Nazariy savollar ({len(q_matches)} ta):</b>\n"
        for q in q_matches[:4]:
            q_title = (R(q, "question", lang) if lang == "ru" else localize_txt(q.get("question_uz") or q.get("question", ""), lang))[:60]
            res_text += f"• #{q['id']}. {q_title}...\n"
            buttons.append([InlineKeyboardButton(text=f"📚 Savol #{q['id']}", callback_data=f"q_nav:{q['id']}")])

    if c_matches:
        res_text += f"\n🩺 <b>Vaziyatli masalalar ({len(c_matches)} ta):</b>\n"
        for c in c_matches[:3]:
            c_title = (R(c, "title", lang) if lang == "ru" else localize_txt(c.get("title_uz") or c.get("title", ""), lang))[:60]
            res_text += f"• #{c['id']}. {c_title}...\n"
            buttons.append([InlineKeyboardButton(text=f"🩺 Masala #{c['id']}", callback_data=f"c_nav:{c['id']}")])

    if p_matches:
        res_text += f"\n🔬 <b>Mikroskopik preparatlar ({len(p_matches)} ta):</b>\n"
        for p in p_matches[:3]:
            p_title = localize_txt(R(p, "name", lang), lang)[:60]
            res_text += f"• #{p['id']}. {p_title} ({p.get('name_lat', '')})\n"
            buttons.append([InlineKeyboardButton(text=f"🔬 Preparat #{p['id']}", callback_data=f"p_nav:{p['id']}:micro")])

    if s_matches:
        res_text += f"\n📊 <b>Sxemalar ({len(s_matches)} ta):</b>\n"
        for s in s_matches[:3]:
            s_title = localize_txt(s.get("title_uz") or s.get("title", ""), lang)[:60]
            res_text += f"• #{s['id']}. {s_title}...\n"
            buttons.append([InlineKeyboardButton(text=f"📊 Sxema #{s['id']}", callback_data=f"s_nav:{s['id']}")])

    kb = InlineKeyboardMarkup(inline_keyboard=buttons) if buttons else None
    await message.answer(res_text, reply_markup=kb, parse_mode=ParseMode.HTML)

# -------------------------------------------------------------
# MAIN RUNNER
# -------------------------------------------------------------
async def keep_awake_task():
    """Pings external Render URL every 10 minutes to prevent sleep."""
    import aiohttp
    render_url = os.environ.get("RENDER_EXTERNAL_URL", "https://gistalogiya-bot.onrender.com")
    health_url = f"{render_url.rstrip('/')}/health"
    await asyncio.sleep(45)
    logging.info(f"Keep-alive watcher activated for {health_url}")
    while True:
        try:
            async with aiohttp.ClientSession() as session:
                async with session.get(health_url, timeout=20) as resp:
                    logging.info(f"Keep-alive self-ping: status {resp.status}")
        except Exception as e:
            logging.warning(f"Keep-alive ping warning: {e}")
        await asyncio.sleep(600)

async def main():
    logging.info("Starting Gistologiya Telegram Bot (@Gistalogiya_bot)...")
    try:
        await store.load()
    except Exception as e:
        store.remote = False
        store.load_error = str(e)[:300]
        logging.error(f"Storage load failed, using the local file: {e}")
    if store.load_error:
        try:
            await bot.send_message(
                ADMIN_ID,
                "⚠️ Bot ishga tushdi, lekin Supabase'ga ulanib bo'lmadi: ma'lumotlar vaqtincha lokal "
                "saqlanmoqda va qayta deployda yo'qoladi.\n\nSabab: " + store.load_error +
                "\n\nTekshiring: SUPABASE_URL, SUPABASE_SERVICE_KEY va supabase_schema.sql ishga tushirilganmi.",
            )
        except Exception as e:
            logging.warning(f"Could not notify admin about storage: {e}")
    ADMIN.start_background()

    # Optional HTTP server for Render / Cloud Web Service health checks and API
    port = os.environ.get("PORT")
    if port:
        try:
            from aiohttp import web
            async def ping(request):
                return web.json_response(
                    {"status": "ok", "version": "v2.1-access", "service": "Gistalogiya Bot and Corrections API"},
                    headers={"Access-Control-Allow-Origin": "*"}
                )

            async def api_correction_options(request):
                return web.Response(
                    headers={
                        "Access-Control-Allow-Origin": "*",
                        "Access-Control-Allow-Methods": "POST, OPTIONS",
                        "Access-Control-Allow-Headers": "Content-Type",
                    }
                )

            async def api_correction_post(request):
                headers = {"Access-Control-Allow-Origin": "*"}
                try:
                    body = await request.json()
                    user_name = body.get("user_name", "Ustoz / Web foydalanuvchisi")
                    item_type = body.get("item_type", "Savol")
                    item_id = int(body.get("item_id", 0))
                    item_title = body.get("item_title", "")
                    text = (body.get("text") or "").strip()

                    if not text:
                        return web.json_response({"ok": False, "error": "Matn bo'sh"}, status=400, headers=headers)

                    await store.add_correction(
                        user_id=0,
                        user_name=user_name,
                        item_type=item_type,
                        item_id=item_id,
                        item_title=item_title,
                        text=text
                    )

                    try:
                        admin_msg = (
                            f"🌐 <b>PLATFORMA SAYTDAN YANGI TUZATISH!</b>\n\n"
                            f"📌 <b>Bo'lim:</b> {item_type} #{item_id}\n"
                            f"🏷 <b>Mavzu:</b> {item_title}\n"
                            f"👤 <b>Kimdan:</b> {user_name}\n\n"
                            f"📝 <b>Taklif qilingan to'g'ri javob:</b>\n{text}"
                        )
                        await bot.send_message(ADMIN_ID, admin_msg, parse_mode=ParseMode.HTML)
                    except Exception as ex:
                        logging.warning(f"Could not notify admin from web: {ex}")

                    return web.json_response({"ok": True, "message": "Qabul qilindi"}, headers=headers)
                except Exception as e:
                    logging.error(f"Error handling api correction: {e}")
                    return web.json_response({"ok": False, "error": str(e)}, status=500, headers=headers)

            app = web.Application()
            app.router.add_get("/", ping)
            app.router.add_get("/health", ping)
            app.router.add_options("/api/correction", api_correction_options)
            app.router.add_post("/api/correction", api_correction_post)

            async def api_access_options(request):
                return web.Response(headers={
                    "Access-Control-Allow-Origin": "*",
                    "Access-Control-Allow-Methods": "POST, OPTIONS",
                    "Access-Control-Allow-Headers": "Content-Type",
                })

            async def api_access_post(request):
                # Who is asking comes only from Telegram's signed initData, never from a plain user id.
                headers = {"Access-Control-Allow-Origin": "*", "Cache-Control": "no-store"}
                try:
                    body = await request.json()
                except Exception:
                    body = {}
                tg_user = admin_mod.rules.verify_init_data(str((body or {}).get("init_data") or ""), BOT_TOKEN)
                uid = None
                if tg_user:
                    uid = int(tg_user["id"])
                    full_name = " ".join(x for x in (tg_user.get("first_name"), tg_user.get("last_name")) if x)
                    try:
                        await store.touch_user(uid, tg_user.get("username") or "", full_name)
                    except Exception as ex:
                        logging.warning(f"touch_user from Mini App failed: {ex}")
                return web.json_response(ADMIN.access_payload(uid), headers=headers)

            app.router.add_options("/api/access", api_access_options)
            app.router.add_post("/api/access", api_access_post)

            runner = web.AppRunner(app)
            await runner.setup()
            site = web.TCPSite(runner, "0.0.0.0", int(port))
            await site.start()
            logging.info(f"Health check and API server started on port {port}")
            # Start background keep-awake self-ping
            asyncio.create_task(keep_awake_task())
        except Exception as e:
            logging.warning(f"Could not start health check server: {e}")

    # Delete webhook to ensure polling works cleanly
    await bot.delete_webhook(drop_pending_updates=True)
    try:
        await dp.start_polling(bot)
    finally:
        await store.close()

if __name__ == "__main__":
    try:
        asyncio.run(main())
    except (KeyboardInterrupt, SystemExit):
        logging.info("Bot stopped.")
