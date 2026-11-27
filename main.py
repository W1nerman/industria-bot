import asyncio
import logging
import os
import random
import sqlite3
import time
import re
from html import escape
from html.parser import HTMLParser
from urllib.parse import parse_qs, unquote, urlparse

import aiohttp
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from aiogram import Bot, Dispatcher, F
from aiogram.filters import Command
from aiogram.types import (
    Message, CallbackQuery, ChatPermissions,
    InlineKeyboardMarkup, InlineKeyboardButton
)
from aiogram.utils.keyboard import InlineKeyboardBuilder
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from dotenv import load_dotenv

try:
    from openai import AsyncOpenAI
except ImportError:
    AsyncOpenAI = None

load_dotenv()
logging.basicConfig(level=logging.INFO)

TOKEN = os.getenv("BOT_TOKEN", "")
GROUP_ID = int(os.getenv("GROUP_ID", "0"))
CHANNEL_ID = int(os.getenv("CHANNEL_ID", "0"))
TIMEZONE = os.getenv("TIMEZONE", "Europe/Amsterdam")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-5.5")
WEB_SEARCH_TIMEOUT = int(os.getenv("WEB_SEARCH_TIMEOUT", "12"))
WEB_SEARCH_RESULTS = int(os.getenv("WEB_SEARCH_RESULTS", "3"))

XP_MIN = int(os.getenv("XP_MIN", "5"))
XP_MAX = int(os.getenv("XP_MAX", "15"))
XP_COOLDOWN = int(os.getenv("XP_COOLDOWN", "60"))
SPAM_LIMIT = int(os.getenv("SPAM_LIMIT", "5"))
SPAM_WINDOW = int(os.getenv("SPAM_WINDOW", "10"))
MUTE_MINUTES = 10
ROLLBACK_MINUTES = 10

if not TOKEN:
    raise RuntimeError("Укажи BOT_TOKEN в .env")

bot = Bot(TOKEN)
dp = Dispatcher()
scheduler = AsyncIOScheduler(timezone=ZoneInfo(TIMEZONE))
ai_client = AsyncOpenAI(api_key=OPENAI_API_KEY) if OPENAI_API_KEY and AsyncOpenAI else None
ai_enabled = True

DB = sqlite3.connect("merzly.db")
DB.row_factory = sqlite3.Row
DB.execute("PRAGMA foreign_keys = ON")

SIGNS = [
    "Овен", "Телец", "Близнецы", "Рак", "Лев", "Дева",
    "Весы", "Скорпион", "Стрелец", "Козерог", "Водолей", "Рыбы"
]
HOROSCOPES = {
    "Овен": "Сегодня действуй смело, но сначала проверь, не строишь ли ты портал в стену.",
    "Телец": "Терпение принесёт результат. Даже печка не плавит руду быстрее, если на неё орать.",
    "Близнецы": "День общения и неожиданных союзов. Не рассказывай двум друзьям две разные версии одной истории.",
    "Рак": "Наведи порядок в сундуках и мыслях. Хаос в инвентаре — не стратегия.",
    "Лев": "Сегодня можно проявить лидерство. Только не командуй крипером — он не в твоём отряде.",
    "Дева": "Внимание к деталям поможет найти решение. Проверь координаты, прежде чем копать вниз.",
    "Весы": "Хороший день для переговоров и совместной стройки. Делить алмазы всё равно придётся честно.",
    "Скорпион": "Не раскрывай все планы сразу. Иногда лучший ход — спокойно подготовить ресурсы.",
    "Стрелец": "Тянет к приключениям. Возьми еду, броню и не уходи в шахту с пустым инвентарём.",
    "Козерог": "Планомерная работа даст результат. Большая постройка начинается с первого блока.",
    "Водолей": "Необычная идея может стать отличным проектом. Главное — чтобы редстоун не взорвал всю базу.",
    "Рыбы": "День творчества и спокойствия. Укрась базу, а потом сделай вид, что это был стратегический план."
}
BUILD_IDEAS = [
    "Средневековый рынок", "Подземная база", "Киберпанк-город",
    "Порт с кораблями", "Горная крепость", "Ферма в японском стиле",
    "Огромная статуя", "Заброшенная лаборатория", "Деревня на деревьях",
    "Станция метро"
]

DB.executescript("""
CREATE TABLE IF NOT EXISTS users (
  chat_id INTEGER NOT NULL, user_id INTEGER NOT NULL, username TEXT,
  xp INTEGER NOT NULL DEFAULT 0, messages INTEGER NOT NULL DEFAULT 0,
  sign TEXT, PRIMARY KEY(chat_id,user_id)
);
CREATE TABLE IF NOT EXISTS xp_history (
  id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, user_id INTEGER,
  amount INTEGER, created_at REAL, revoked INTEGER DEFAULT 0
);
CREATE TABLE IF NOT EXISTS settings (
  key TEXT PRIMARY KEY, value TEXT
);
CREATE TABLE IF NOT EXISTS polls (
  id INTEGER PRIMARY KEY AUTOINCREMENT, chat_id INTEGER, poll_date TEXT,
  message_id INTEGER, idea TEXT, votes INTEGER DEFAULT 0, status TEXT DEFAULT 'open'
);
CREATE TABLE IF NOT EXISTS votes (
  poll_id INTEGER, user_id INTEGER, PRIMARY KEY(poll_id,user_id)
);
CREATE TABLE IF NOT EXISTS suggestions (
  id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER, username TEXT,
  idea TEXT, status TEXT DEFAULT 'pending'
);
""")
DB.commit()

def is_admin(user_id: int) -> bool:
    ids = {int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()}
    return user_id in ids

def get_setting(key, default=""):
    row = DB.execute("SELECT value FROM settings WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default

def set_setting(key, value):
    DB.execute("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value", (key, str(value)))
    DB.commit()

def level_data(xp):
    level = 1
    remaining = xp
    while remaining >= level * 100:
        remaining -= level * 100
        level += 1
    return level, remaining, level * 100

def display_name(user):
    return ("@" + user.username) if user.username else user.full_name

def ensure_user(chat_id, user):
    DB.execute("INSERT OR IGNORE INTO users(chat_id,user_id,username) VALUES(?,?,?)",
               (chat_id, user.id, display_name(user)))
    DB.execute("UPDATE users SET username=? WHERE chat_id=? AND user_id=?",
               (display_name(user), chat_id, user.id))
    DB.commit()

def grant_xp(chat_id, user):
    ensure_user(chat_id, user)
    now = time.time()
    last = DB.execute(
        "SELECT created_at FROM xp_history WHERE chat_id=? AND user_id=? AND revoked=0 ORDER BY created_at DESC LIMIT 1",
        (chat_id, user.id)
    ).fetchone()
    if last and now - last["created_at"] < XP_COOLDOWN:
        DB.execute("UPDATE users SET messages=messages+1 WHERE chat_id=? AND user_id=?", (chat_id, user.id))
        DB.commit()
        return 0, False
    amount = random.randint(XP_MIN, XP_MAX)
    before = DB.execute("SELECT xp FROM users WHERE chat_id=? AND user_id=?", (chat_id, user.id)).fetchone()["xp"]
    old_level = level_data(before)[0]
    DB.execute("UPDATE users SET xp=xp+?, messages=messages+1 WHERE chat_id=? AND user_id=?",
               (amount, chat_id, user.id))
    DB.execute("INSERT INTO xp_history(chat_id,user_id,amount,created_at) VALUES(?,?,?,?)",
               (chat_id, user.id, amount, now))
    DB.commit()
    after = before + amount
    return amount, level_data(after)[0] > old_level

def revoke_recent_xp(chat_id, user_id):
    cutoff = time.time() - ROLLBACK_MINUTES * 60
    rows = DB.execute(
        "SELECT id,amount FROM xp_history WHERE chat_id=? AND user_id=? AND created_at>=? AND revoked=0",
        (chat_id, user_id, cutoff)
    ).fetchall()
    total = sum(r["amount"] for r in rows)
    DB.execute("UPDATE users SET xp=MAX(0,xp-?) WHERE chat_id=? AND user_id=?", (total, chat_id, user_id))
    DB.execute(
        "UPDATE xp_history SET revoked=1 WHERE chat_id=? AND user_id=? AND created_at>=? AND revoked=0",
        (chat_id, user_id, cutoff)
    )
    DB.commit()
    return total

def sign_keyboard():
    kb = InlineKeyboardBuilder()
    for i in range(0, len(SIGNS), 2):
        kb.button(text=SIGNS[i], callback_data=f"sign:{SIGNS[i]}")
        if i + 1 < len(SIGNS):
            kb.button(text=SIGNS[i+1], callback_data=f"sign:{SIGNS[i+1]}")
    kb.adjust(2)
    return kb.as_markup()

def ideas_keyboard(poll_id):
    kb = InlineKeyboardBuilder()
    kb.button(text="👍 Голосовать", callback_data=f"vote:{poll_id}")
    kb.adjust(1)
    return kb.as_markup()

async def publish_horoscope():
    if not CHANNEL_ID:
        logging.warning("CHANNEL_ID не задан — гороскоп пропущен")
        return
    date = datetime.now(ZoneInfo(TIMEZONE)).strftime("%d.%m.%Y")
    text = f"🥶 <b>Мерзлый | Гороскоп на {date}</b>\n\n"
    text += "\n\n".join(f"♈ <b>{s}</b>\n{HOROSCOPES[s]}" for s in SIGNS)
    await bot.send_message(CHANNEL_ID, text)

async def publish_winning_build():
    row = DB.execute(
        "SELECT id,idea,votes FROM polls WHERE status='open' ORDER BY poll_date DESC LIMIT 1"
    ).fetchone()
    if not row or not CHANNEL_ID:
        return
    text = f"🏗 <b>Постройка дня от Мерзлого</b>\n\nПобедила идея: <b>{row['idea']}</b>\nГолосов: {row['votes']}\n\nПокажите, что умеет Industria!"
    msg = await bot.send_message(CHANNEL_ID, text)
    try:
        await bot.pin_chat_message(CHANNEL_ID, msg.message_id, disable_notification=True)
    except Exception:
        logging.exception("Не удалось закрепить пост")
    DB.execute("UPDATE polls SET status='closed' WHERE id=?", (row["id"],))
    DB.commit()

async def create_build_poll(target_chat=None):
    chat_id = target_chat or GROUP_ID
    if not chat_id:
        return "Не задан GROUP_ID в .env."
    today = datetime.now(ZoneInfo(TIMEZONE)).date().isoformat()
    existing = DB.execute("SELECT id FROM polls WHERE chat_id=? AND poll_date=?",
                          (chat_id, today)).fetchone()
    if existing:
        return "Голосование на сегодня уже создано."
    idea = random.choice(BUILD_IDEAS)
    msg = await bot.send_message(
        chat_id,
        f"🥶 <b>Мерзлый предлагает постройку!</b>\n\n"
        f"🏗 Сегодня строим: <b>{idea}</b>\n\n"
        f"Нажми кнопку, чтобы поддержать идею.",
        reply_markup=InlineKeyboardMarkup(inline_keyboard=[
            [InlineKeyboardButton(text="👍 Голосовать", callback_data="vote:new")]
        ])
    )
    cur = DB.execute("INSERT INTO polls(chat_id,poll_date,message_id,idea) VALUES(?,?,?,?)",
                     (chat_id, today, msg.message_id, idea))
    poll_id = cur.lastrowid
    DB.execute("UPDATE polls SET message_id=? WHERE id=?", (msg.message_id, poll_id))
    # Replace generic callback with poll id by editing markup
    await bot.edit_message_reply_markup(
        chat_id, msg.message_id,
        reply_markup=ideas_keyboard(poll_id)
    )
    DB.commit()
    return f"Голосование создано: {idea}"

@dp.message(Command("start", "help"))
async def cmd_start(message: Message):
    await message.answer(
        "🥶 <b>Мерзлый</b> на связи!\n\n"
        "⛏ /profile — профиль и уровень\n"
        "🏆 /top — рейтинг игроков\n"
        "♈ /sign — выбрать знак зодиака\n"
        "🔮 /horoscope — личный гороскоп\n"
        "🏗 /idea — предложить постройку дня\n"
        "💡 /suggest текст — предложить идею для бота\n"
        "🤖 /ai вопрос — задать вопрос ИИ\n"
        "🌐 ! вопрос — найти информацию в интернете\n"
        "😂 /meme — мем"
    )

@dp.message(Command("sign"))
async def cmd_sign(message: Message):
    await message.answer("Выбери свой знак зодиака:", reply_markup=sign_keyboard())

@dp.callback_query(F.data.startswith("sign:"))
async def choose_sign(call: CallbackQuery):
    sign = call.data.split(":", 1)[1]
    DB.execute("INSERT OR IGNORE INTO users(chat_id,user_id,username) VALUES(?,?,?)",
               (call.message.chat.id, call.from_user.id, display_name(call.from_user)))
    DB.execute("UPDATE users SET sign=? WHERE chat_id=? AND user_id=?",
               (sign, call.message.chat.id, call.from_user.id))
    DB.commit()
    await call.answer("Знак сохранён!")
    await call.message.edit_text(f"🥶 Мерзлый запомнил: <b>{sign}</b>.")

@dp.message(Command("horoscope"))
async def cmd_horoscope(message: Message):
    row = DB.execute("SELECT sign FROM users WHERE chat_id=? AND user_id=?",
                      (message.chat.id, message.from_user.id)).fetchone()
    if not row or not row["sign"]:
        await message.answer("Сначала выбери знак командой /sign.")
        return
    sign = row["sign"]
    await message.answer(f"🔮 <b>{sign}</b>\n{HOROSCOPES[sign]}")

@dp.message(Command("profile", "level"))
async def cmd_profile(message: Message):
    row = DB.execute("SELECT xp,messages FROM users WHERE chat_id=? AND user_id=?",
                      (message.chat.id, message.from_user.id)).fetchone()
    xp, count = (row["xp"], row["messages"]) if row else (0, 0)
    level, progress, needed = level_data(xp)
    await message.answer(
        f"🥶 <b>Профиль Мерзлого</b>\n\n"
        f"👤 {display_name(message.from_user)}\n"
        f"🏆 Уровень: {level}\n⭐ XP: {progress}/{needed}\n"
        f"💬 Сообщений: {count}"
    )

@dp.message(Command("top"))
async def cmd_top(message: Message):
    rows = DB.execute("SELECT username,xp FROM users WHERE chat_id=? ORDER BY xp DESC LIMIT 10",
                      (message.chat.id,)).fetchall()
    if not rows:
        await message.answer("Рейтинг пока пуст.")
        return
    text = "🥶 <b>ТОП игроков Industria</b>\n\n"
    for i, row in enumerate(rows, 1):
        level, _, _ = level_data(row["xp"])
        text += f"{i}. {row['username']} — уровень {level} ({row['xp']} XP)\n"
    await message.answer(text)

@dp.message(Command("rank"))
async def cmd_rank(message: Message):
    row = DB.execute(
        "SELECT COUNT(*)+1 AS place FROM users WHERE chat_id=? AND xp > COALESCE((SELECT xp FROM users WHERE chat_id=? AND user_id=?),-1)",
        (message.chat.id, message.chat.id, message.from_user.id)
    ).fetchone()
    await message.answer(f"🥶 Твоё место в рейтинге: <b>{row['place']}</b>")

@dp.message(Command("idea"))
async def cmd_idea(message: Message):
    result = await create_build_poll(message.chat.id if message.chat.type in ("group", "supergroup") else GROUP_ID)
    await message.answer("🥶 " + result)

@dp.callback_query(F.data.startswith("vote:"))
async def vote_build(call: CallbackQuery):
    poll_id = int(call.data.split(":")[1])
    row = DB.execute("SELECT chat_id,status FROM polls WHERE id=?", (poll_id,)).fetchone()
    if not row or row["status"] != "open":
        await call.answer("Голосование уже закрыто.", show_alert=True)
        return
    try:
        DB.execute("INSERT INTO votes(poll_id,user_id) VALUES(?,?)", (poll_id, call.from_user.id))
        DB.execute("UPDATE polls SET votes=votes+1 WHERE id=?", (poll_id,))
        DB.commit()
        await call.answer("Голос принят!")
    except sqlite3.IntegrityError:
        await call.answer("Ты уже голосовал!", show_alert=True)

@dp.message(Command("suggest"))
async def cmd_suggest(message: Message):
    idea = (message.text or "").partition(" ")[2].strip()
    if not idea:
        await message.answer("Напиши так: /suggest твоя идея")
        return
    cur = DB.execute("INSERT INTO suggestions(user_id,username,idea) VALUES(?,?,?)",
                     (message.from_user.id, display_name(message.from_user), idea))
    DB.commit()
    sid = cur.lastrowid
    kb = InlineKeyboardMarkup(inline_keyboard=[[
        InlineKeyboardButton(text="✅ Принять", callback_data=f"suggest:yes:{sid}"),
        InlineKeyboardButton(text="❌ Отклонить", callback_data=f"suggest:no:{sid}")
    ]])
    admins = [int(x) for x in os.getenv("ADMIN_IDS", "").split(",") if x.strip().isdigit()]
    for admin in admins:
        try:
            await bot.send_message(admin, f"💡 Предложение от {display_name(message.from_user)}:\n{idea}", reply_markup=kb)
        except Exception:
            pass
    await message.answer("🥶 Предложение отправлено администрации.")

@dp.callback_query(F.data.startswith("suggest:"))
async def moderate_suggestion(call: CallbackQuery):
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа.", show_alert=True)
        return
    _, action, sid = call.data.split(":")
    status = "approved" if action == "yes" else "rejected"
    DB.execute("UPDATE suggestions SET status=? WHERE id=?", (status, int(sid)))
    DB.commit()
    await call.message.edit_reply_markup(reply_markup=None)
    await call.answer("Решение сохранено.")

@dp.message(Command("meme"))
async def cmd_meme(message: Message):
    memes = [
        "Когда сказал «ещё 5 минут» и просидел в шахте до рассвета.",
        "Крипер: я просто обниму. Игрок: МЕРЗЛЫЙ, ВЫЗЫВАЙ АДМИНА.",
        "Инвентарь забит булыжником. Важные вещи? Не, не слышал.",
        "Поставил один блок не туда — перестраиваешь весь дом."
    ]
    await message.answer("😂 " + random.choice(memes))

class DuckDuckGoParser(HTMLParser):
    """Небольшой HTML-парсер результатов DuckDuckGo без сторонних библиотек."""
    def __init__(self):
        super().__init__()
        self.results = []
        self._current = None
        self._capture = None
        self._buffer = []

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        classes = attrs.get("class", "").split()
        if tag == "a" and "result__a" in classes:
            self._current = {"url": attrs.get("href", ""), "title": ""}
            self._capture = "title"
            self._buffer = []
        elif "result__snippet" in classes:
            self._capture = "snippet"
            self._buffer = []

    def handle_data(self, data):
        if self._capture:
            self._buffer.append(data)

    def handle_endtag(self, tag):
        if tag == "a" and self._capture == "title" and self._current:
            self._current["title"] = " ".join("".join(self._buffer).split())
            self.results.append(self._current)
            self._current = None
            self._capture = None
            self._buffer = []
        elif tag in ("a", "div", "td") and self._capture == "snippet":
            snippet = " ".join("".join(self._buffer).split())
            if snippet and self.results and not self.results[-1].get("snippet"):
                self.results[-1]["snippet"] = snippet
            self._capture = None
            self._buffer = []


async def search_internet(query: str, limit: int = WEB_SEARCH_RESULTS):
    """Ищет в интернете и возвращает заголовки, выдержки и ссылки."""
    timeout = aiohttp.ClientTimeout(total=WEB_SEARCH_TIMEOUT)
    headers = {"User-Agent": "Mozilla/5.0 (compatible; MerzlyBot/2.0; +https://duckduckgo.com/)"}
    async with aiohttp.ClientSession(timeout=timeout, headers=headers) as session:
        # Основной поиск — DuckDuckGo HTML.
        try:
            async with session.get(
                "https://html.duckduckgo.com/html/",
                params={"q": query, "kl": "ru-ru"}
            ) as response:
                response.raise_for_status()
                html = await response.text()
            parser = DuckDuckGoParser()
            parser.feed(html)
            results = []
            for item in parser.results:
                url = item.get("url", "")
                if url.startswith("//"):
                    url = "https:" + url
                # DuckDuckGo иногда оборачивает адрес источника в redirect-ссылку.
                parsed = urlparse(url)
                redirected = parse_qs(parsed.query).get("uddg", [])
                if redirected:
                    url = unquote(redirected[0])
                if not url.startswith("http"):
                    continue
                host = urlparse(url).netloc.lower()
                if "duckduckgo.com" in host:
                    continue
                title = item.get("title", "").strip()
                snippet = item.get("snippet", "").strip()
                if title:
                    results.append({"title": title, "snippet": snippet, "url": url})
                if len(results) >= limit:
                    break
            if results and any(item.get("snippet") for item in results):
                return results
        except Exception:
            logging.exception("DuckDuckGo search failed")

        # Резервный поиск через MediaWiki API — полезен для определений и справок.
        try:
            async with session.get(
                "https://ru.wikipedia.org/w/api.php",
                params={"action": "query", "generator": "search", "gsrsearch": query,
                        "gsrlimit": limit, "prop": "extracts|info", "exintro": 1,
                        "explaintext": 1, "inprop": "url", "format": "json"}
            ) as response:
                response.raise_for_status()
                data = await response.json(content_type=None)
            pages = (data.get("query") or {}).get("pages") or {}
            results = []
            for page in sorted(pages.values(), key=lambda item: item.get("index", 999)):
                results.append({
                    "title": page.get("title", "Статья"),
                    "snippet": (page.get("extract") or "Статья в русской Википедии.")[:900],
                    "url": page.get("fullurl") or "https://ru.wikipedia.org/"
                })
            return results
        except Exception:
            logging.exception("Wikipedia fallback search failed")
            return []


def format_search_results(query: str, results):
    if not results:
        return (
            "🥶 <b>Нокс не смог найти результаты.</b>\n"
            "Попробуй переформулировать запрос или повторить позже."
        )
    lines = [f"🥶 <b>Нокс нашёл информацию по запросу:</b> {escape(query)}", ""]
    for index, item in enumerate(results, 1):
        title = escape(item.get("title") or "Без названия")
        snippet = escape(item.get("snippet") or "Открой источник, чтобы прочитать подробности.")
        url = escape(item.get("url", ""), quote=True)
        lines.append(f"<b>{index}. {title}</b>")
        lines.append(snippet[:650])
        if url:
            lines.append(f'🌐 <a href="{url}">Открыть источник</a>')
        lines.append("")
    lines.append("<i>Информация собрана из открытых интернет-источников. Проверяй важные факты по ссылкам.</i>")
    return "\n".join(lines)[:3900]


async def answer_web_question(message: Message, query: str):
    if not query:
        await message.reply("🥶 Напиши вопрос после восклицательного знака. Например: <code>! Формула воды</code>")
        return
    status = await message.reply("🥶 Нокс ищет информацию в интернете...")
    try:
        results = await search_internet(query)
        answer = format_search_results(query, results)
        await status.edit_text(answer, disable_web_page_preview=True)
    except Exception:
        logging.exception("Ошибка интернет-поиска Нокса")
        await status.edit_text("🥶 Не получилось выполнить поиск. Попробуй немного позже.")


async def ask_ai(prompt, user_name):
    if not ai_client:
        return "ИИ пока не подключён. Добавь OPENAI_API_KEY в .env."
    response = await ai_client.responses.create(
        model=OPENAI_MODEL,
        instructions=(
            "Ты Мерзлый — язвительный и саркастичный Telegram-бот Minecraft-чата Industria. "
            "Отвечай по-русски, остроумно, дерзко и с жёстким, но дружеским юмором. "
            "Можно подшучивать над игровыми ошибками и нелепыми вопросами. "
            "Не унижай человека, не используй травлю, угрозы, дискриминационные оскорбления, "
            "не цепляйся к внешности, здоровью или уязвимостям. Если вопрос серьёзный — отвечай полезно."
        ),
        input=f"Игрок {user_name} спрашивает: {prompt}"
    )
    return response.output_text[:3500]

@dp.message(Command("ai"))
async def cmd_ai(message: Message):
    prompt = (message.text or "").partition(" ")[2].strip()
    if not prompt:
        await message.answer("Напиши вопрос: /ai как найти алмазы?")
        return
    await message.answer(await ask_ai(prompt, display_name(message.from_user)))

@dp.message(Command("admin"))
async def cmd_admin(message: Message):
    if not is_admin(message.from_user.id):
        return await message.answer("Доступ запрещён.")
    kb = InlineKeyboardMarkup(inline_keyboard=[
        [InlineKeyboardButton(text="📊 Статистика", callback_data="admin:stats")],
        [InlineKeyboardButton(text="🔮 Опубликовать гороскоп", callback_data="admin:horoscope")],
        [InlineKeyboardButton(text="🏗 Создать голосование", callback_data="admin:idea")],
        [InlineKeyboardButton(text="🤖 Переключить ИИ", callback_data="admin:ai")]
    ])
    await message.answer("⚙️ <b>Панель Мерзлого</b>", reply_markup=kb)

@dp.callback_query(F.data.startswith("admin:"))
async def admin_actions(call: CallbackQuery):
    global ai_enabled
    if not is_admin(call.from_user.id):
        await call.answer("Нет доступа.", show_alert=True)
        return
    action = call.data.split(":")[1]
    if action == "stats":
        users = DB.execute("SELECT COUNT(*) AS n FROM users").fetchone()["n"]
        await call.message.answer(f"📊 Игроков в базе: {users}")
    elif action == "horoscope":
        await publish_horoscope()
        await call.message.answer("Гороскоп отправлен в канал.")
    elif action == "idea":
        await call.message.answer(await create_build_poll())
    elif action == "ai":
        ai_enabled = not ai_enabled
        await call.message.answer(f"ИИ {'включён' if ai_enabled else 'выключен'}.")
    await call.answer()

@dp.message(F.chat.type.in_({"group", "supergroup"}))
async def group_messages(message: Message):
    if not message.from_user or message.from_user.is_bot or not message.text:
        return
    if message.text.startswith("/"):
        return
    # Запросы к Ноксу через ! не считаются флудом для системы XP.
    if message.text.lstrip().startswith("!"):
        query = message.text.lstrip()[1:].strip()
        await answer_web_question(message, query)
        return
    key = (message.chat.id, message.from_user.id)
    now = time.time()
    # Сохраняем скользящее окно сообщений для антиспама
    if not hasattr(group_messages, "history"):
        group_messages.history = {}
    history = group_messages.history.setdefault(key, [])
    history.append(now)
    history[:] = [t for t in history if now - t <= SPAM_WINDOW]
    if len(history) >= SPAM_LIMIT:
        history.clear()
        try:
            member = await bot.get_chat_member(message.chat.id, message.from_user.id)
            if member.status not in ("administrator", "creator"):
                removed = revoke_recent_xp(message.chat.id, message.from_user.id)
                until = datetime.now(timezone.utc) + timedelta(minutes=MUTE_MINUTES)
                await bot.restrict_chat_member(
                    message.chat.id, message.from_user.id,
                    permissions=ChatPermissions(can_send_messages=False),
                    until_date=until
                )
                await message.answer(
                    f"🥶 <b>Мерзлый</b>\n\n"
                    f"🚨 {display_name(message.from_user)} получил мут на 10 минут.\n"
                    f"Причина: подозрение на накрутку опыта.\n"
                    f"📉 Аннулировано XP за последние 10 минут: {removed}."
                )
        except Exception:
            logging.exception("Не удалось применить антиспам")
        return

    before = DB.execute("SELECT xp FROM users WHERE chat_id=? AND user_id=?",
                        (message.chat.id, message.from_user.id)).fetchone()
    old_level = level_data(before["xp"])[0] if before else 1
    grant_xp(message.chat.id, message.from_user)
    after = DB.execute("SELECT xp FROM users WHERE chat_id=? AND user_id=?",
                       (message.chat.id, message.from_user.id)).fetchone()
    new_level = level_data(after["xp"])[0]
    if new_level > old_level:
        await message.answer(f"🥶 Мерзлый: {display_name(message.from_user)} достиг уровня {new_level}!")

    # Дополнительный ИИ-ответ по упоминанию или ответу на сообщение бота (если API настроен).
    me = await bot.get_me()
    mentioned = f"@{me.username}".lower() in message.text.lower()
    replied = message.reply_to_message and message.reply_to_message.from_user and message.reply_to_message.from_user.id == me.id
    if ai_enabled and ai_client and (mentioned or replied):
        prompt = message.text.replace(f"@{me.username}", "").strip()
        try:
            await message.reply(await ask_ai(prompt, display_name(message.from_user)))
        except Exception:
            logging.exception("Ошибка ИИ")
            await message.reply("🥶 ИИ сейчас задумался. Попробуй позже.")

async def scheduled_build_poll():
    await create_build_poll()

async def main():
    scheduler.add_job(publish_horoscope, "cron", hour=7, minute=0, id="daily_horoscope", replace_existing=True)
    scheduler.add_job(publish_winning_build, "cron", hour=7, minute=5, id="daily_winner", replace_existing=True)
    scheduler.add_job(scheduled_build_poll, "cron", hour=7, minute=10, id="daily_build_poll", replace_existing=True)
    scheduler.start()
    logging.info("Мерзлый запущен")
    try:
        await dp.start_polling(bot)
    finally:
        scheduler.shutdown(wait=False)
        DB.close()
        await bot.session.close()

if __name__ == "__main__":
    asyncio.run(main())

    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
