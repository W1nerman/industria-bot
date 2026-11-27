import asyncio
import random
import time
import urllib.parse
import aiohttp
from aiohttp import web
import aiosqlite
import os

from collections import defaultdict, deque
from dotenv import load_dotenv

from aiogram import Bot, Dispatcher, Router, F
from aiogram.filters import Command
from aiogram.types import Message, ChatPermissions
from aiogram.enums import ChatType

# ==============================
# НАСТРОЙКИ
# ==============================

load_dotenv()

TOKEN = os.getenv("BOT_TOKEN")
ADMIN_IDS = {
    int(x.strip())
    for x in os.getenv("ADMIN_IDS", "").split(",")
    if x.strip().isdigit()
}

DB_NAME = "industria.db"

XP_MIN = 5
XP_MAX = 15
XP_COOLDOWN = 60

SPAM_LIMIT = 5
SPAM_TIME = 10
MUTE_TIME = 600

bot = Bot(token=TOKEN)
dp = Dispatcher()
router = Router()
dp.include_router(router)

spam_messages = defaultdict(deque)
muted_users = {}


# ==============================
# БАЗА ДАННЫХ
# ==============================

async def init_db():
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
        CREATE TABLE IF NOT EXISTS users (
            user_id INTEGER,
            chat_id INTEGER,
            username TEXT,
            name TEXT,
            xp INTEGER DEFAULT 0,
            last_xp INTEGER DEFAULT 0,
            PRIMARY KEY(user_id, chat_id)
        )
        """)
        await db.execute("""
        CREATE TABLE IF NOT EXISTS xp_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id INTEGER,
            chat_id INTEGER,
            amount INTEGER,
            created_at INTEGER
        )
        """)
        await db.commit()


# ==============================
# ПОЛЬЗОВАТЕЛИ
# ==============================

async def register_user(message: Message):
    user = message.from_user
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
        INSERT INTO users (user_id, chat_id, username, name)
        VALUES (?, ?, ?, ?)
        ON CONFLICT(user_id, chat_id)
        DO UPDATE SET username=excluded.username, name=excluded.name
        """, (user.id, message.chat.id, user.username, user.full_name))
        await db.commit()


async def get_user(chat_id: int, user_id: int):
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("""
        SELECT xp, last_xp FROM users WHERE chat_id=? AND user_id=?
        """, (chat_id, user_id))
        return await cursor.fetchone()


# ==============================
# УРОВНИ И ОПЫТ
# ==============================

def get_level(xp: int) -> int:
    return xp // 100 + 1


async def add_xp(chat_id: int, user_id: int, amount: int):
    now = int(time.time())
    async with aiosqlite.connect(DB_NAME) as db:
        await db.execute("""
        UPDATE users SET xp=xp+?, last_xp=? WHERE chat_id=? AND user_id=?
        """, (amount, now, chat_id, user_id))
        await db.execute("""
        INSERT INTO xp_events (user_id, chat_id, amount, created_at)
        VALUES (?, ?, ?, ?)
        """, (user_id, chat_id, amount, now))
        await db.commit()


async def remove_recent_xp(chat_id: int, user_id: int) -> int:
    now = int(time.time())
    cutoff = now - 600
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("""
        SELECT COALESCE(SUM(amount), 0)
        FROM xp_events
        WHERE chat_id=? AND user_id=? AND created_at>=?
        """, (chat_id, user_id, cutoff))
        amount = (await cursor.fetchone())

        await db.execute("""
        UPDATE users SET xp=MAX(0, xp-?) WHERE chat_id=? AND user_id=?
        """, (amount, chat_id, user_id))

        await db.execute("""
        DELETE FROM xp_events WHERE chat_id=? AND user_id=? AND created_at>=?
        """, (chat_id, user_id, cutoff))
        await db.commit()
        return amount


# ==============================
# КОМАНДЫ
# ==============================

@router.message(Command("start"))
async def start(message: Message):
    await message.answer(
        "❄️ Привет! Я Мерзлый.\n\n"
        "Я слежу за активностью чата Industria.\n\n"
        "Команды:\n"
        "/profile — профиль\n"
        "/level — уровень\n"
        "/top — ТОП-3\n"
        "/meme — случайный мем\n\n"
        "Для обращения к Ноксу используй !"
    )


@router.message(Command("profile"))
@router.message(Command("level"))
async def profile(message: Message):
    if message.chat.type == ChatType.PRIVATE:
        return

    await register_user(message)
    user = await get_user(message.chat.id, message.from_user.id)
    xp = user
    level = get_level(xp)
    progress = xp % 100

    await message.answer(
        f"👤 Профиль игрока\n\n"
        f"Имя: {message.from_user.full_name}\n"
        f"⭐ Уровень: {level}\n"
        f"✨ Опыт: {xp} XP\n"
        f"📊 До следующего уровня: {100 - progress} XP"
    )


@router.message(Command("top"))
async def top(message: Message):
    async with aiosqlite.connect(DB_NAME) as db:
        cursor = await db.execute("""
        SELECT name, xp FROM users WHERE chat_id=? ORDER BY xp DESC LIMIT 3
        """, (message.chat.id,))
        users = await cursor.fetchall()

    if not users:
        return await message.answer("Пока игроков в рейтинге нет.")

    medals = ["🥇", "🥈", "🥉"]
    text = "🏆 ТОП-3 ИГРОКОВ INDUSTRIA\n\n"
    for i, (name, xp) in enumerate(users):
        text += (
            f"{medals[i]} {name}\n"
            f"Уровень: {get_level(xp)}\n"
            f"Опыт: {xp} XP\n\n"
        )
    await message.answer(text)


@router.message(Command("meme"))
async def meme(message: Message):
    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(
                "https://meme-api.com",
                timeout=aiohttp.ClientTimeout(total=15)
            ) as response:
                data = await response.json()

        if data.get("nsfw") or not data.get("url"):
            return await message.answer("Не нашёл подходящий мем. Попробуй ещё раз.")

        await message.answer_photo(data["url"], caption="😂 Случайный мем")
    except Exception:
        await message.answer("Не удалось загрузить мем.")


# ==============================
# НОКС: ИНТЕРНЕТ + НЕЙРОСЕТЬ
# ==============================

async def nox(message: Message, question: str):
    if not question:
        return await message.reply("Напиши вопрос или фразу после !")

    answer = ""

    async with aiohttp.ClientSession() as session:
        # 1. Живой ответ от нейросети
        try:
            prompt = urllib.parse.quote(
                f"Ты Нокс, остроумный и умный ИИ-помощник в Telegram-чате Industria. "
                f"Отвечай на русском языке кратко, по делу и дружелюбно: {question}"
            )
            async with session.get(
                f"https://pollinations.ai{prompt}",
                timeout=aiohttp.ClientTimeout(total=15)
            ) as resp:
                if resp.status == 200:
                    text = (await resp.text()).strip()
                    if text and "error" not in text.lower()[:30]:
                        answer = text
        except Exception:
            pass

        # 2. Поиск по русской Википедии (если ИИ недоступен)
        if not answer:
            try:
                wiki_url = "https://wikipedia.org"
                headers = {"User-Agent": "IndustriaBot/1.0"}
                search_params = {
                    "action": "query",
                    "list": "search",
                    "srsearch": question,
                    "format": "json",
                    "srlimit": 1
                }
                async with session.get(
                    wiki_url,
                    params=search_params,
                    headers=headers,
                    timeout=aiohttp.ClientTimeout(total=10)
                ) as s_resp:
                    s_data = await s_resp.json()
                    hits = s_data.get("query", {}).get("search", [])
                    if hits:
                        title = hits["title"]
                        ext_params = {
                            "action": "query",
                            "format": "json",
                            "prop": "extracts",
                            "exintro": "1",
                            "explaintext": "1",
                            "titles": title
                        }
                        async with session.get(
                            wiki_url,
                            params=ext_params,
                            headers=headers,
                            timeout=aiohttp.ClientTimeout(total=10)
                        ) as e_resp:
                            e_data = await e_resp.json()
                            pages = e_data.get("query", {}).get("pages", {})
                            for pid, pinfo in pages.items():
                                if pid != "-1" and pinfo.get("extract"):
                                    answer = pinfo["extract"].strip()
                                    break
            except Exception:
                pass

    if answer:
        await message.reply(f"🤖 Нокс:\n\n{answer[:3500]}")
    else:
        await message.reply("🤖 Нокс: не удалось найти ответ, попробуй переформулировать.")


# ==============================
# АНТИСПАМ
# ==============================

async def anti_spam(message: Message) -> bool:
    user_id = message.from_user.id
    chat_id = message.chat.id
    now = time.time()
    key = (chat_id, user_id)

    if key in muted_users:
        if now < muted_users[key]:
            return True
        del muted_users[key]

    messages = spam_messages[key]
    while messages and now - messages[0] > SPAM_TIME:
        messages.popleft()
    messages.append(now)

    if len(messages) >= SPAM_LIMIT:
        until = int(now) + MUTE_TIME
        try:
            await bot.restrict_chat_member(
                chat_id=chat_id,
                user_id=user_id,
                permissions=ChatPermissions(can_send_messages=False),
                until_date=until
            )
            muted_users[key] = now + MUTE_TIME
            removed = await remove_recent_xp(chat_id, user_id)
            await message.answer(
                f"🔇 {message.from_user.full_name} получил мут на 10 минут за спам.\n"
                f"Списано {removed} XP."
            )
        except Exception as e:
            print(f"Ошибка антиспама: {e}")

        messages.clear()
        return True

    return False


# ==============================
# АДМИНИСТРАТОРЫ
# ==============================

@router.message(Command("post"))
async def post(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return await message.answer("⛔ Нет доступа.")

    parts = message.text.split(maxsplit=1)
    if len(parts) < 2:
        return await message.answer("Использование: /post текст")

    await message.answer("📢 " + parts[1])


@router.message(Command("unban"))
async def unban(message: Message):
    if message.from_user.id not in ADMIN_IDS:
        return await message.answer("⛔ Нет доступа.")

    parts = message.text.split(maxsplit=1)
    if len(parts) != 2 or not parts[1].isdigit():
        return await message.answer("Использование: /unban ID")

    try:
        await bot.unban_chat_member(message.chat.id, int(parts[1]), only_if_banned=True)
        await message.answer("✅ Пользователь разблокирован.")
    except Exception:
        await message.answer("Не удалось разблокировать пользователя.")


# ==============================
# ОБРАБОТКА СООБЩЕНИЙ
# ==============================

@router.message(F.text)
async def messages(message: Message):
    if message.chat.type == ChatType.PRIVATE or message.from_user.is_bot:
        return

    await register_user(message)
    if await anti_spam(message):
        return

    text = message.text.strip()
    if text.startswith("!"):
        return await nox(message, text[1:].strip())

    user = await get_user(message.chat.id, message.from_user.id)
    now = int(time.time())
    last_xp = user[1] if user else 0
    if now - last_xp >= XP_COOLDOWN:
        xp = random.randint(XP_MIN, XP_MAX)
        await add_xp(message.chat.id, message.from_user.id, xp)


# ==============================
# ВЕБ-СЕРВЕР ДЛЯ RENDER + ЗАПУСК
# ==============================

async def health_check(request):
    return web.Response(text="Bot is running!")


async def start_web_server():
    app = web.Application()
    app.router.add_get("/", health_check)
    runner = web.AppRunner(app)
    await runner.setup()
    port = int(os.environ.get("PORT", 10000))
    site = web.TCPSite(runner, "0.0.0.0", port)
    await site.start()


async def main():
    if not TOKEN:
        raise RuntimeError("Не найден BOT_TOKEN")

    await init_db()
    await start_web_server()
    print("❄️ Мерзлый запущен на Render!")
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
