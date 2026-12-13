import asyncio
import logging
import os
import re
import shutil
import tempfile

import yt_dlp
from aiogram import Bot, Dispatcher, F
from aiogram.enums import ChatMemberStatus
from aiogram.filters import CommandStart
from aiogram.types import (
    CallbackQuery,
    FSInputFile,
    InlineKeyboardButton,
    InlineKeyboardMarkup,
    Message,
)
from aiohttp import web

logging.basicConfig(level=logging.INFO)

TOKEN = os.environ["BOT_TOKEN"]
CHANNEL = os.environ.get("CHANNEL", "@uzbekiston_quicknews")
CHANNEL_URL = f"https://t.me/{CHANNEL.lstrip('@')}"
PORT = int(os.environ.get("PORT", "10000"))
MAX_SIZE = 49 * 1024 * 1024  # Telegram bot limit ~50 MB

bot = Bot(TOKEN)
dp = Dispatcher()

URL_RE = re.compile(r"https?://\S+")
YT_RE = re.compile(r"(?:youtu\.be/|youtube\.com/(?:watch\?v=|shorts/|embed/))([\w-]{11})")


# ---------- Majburiy obuna ----------
async def is_subscribed(user_id: int) -> bool:
    try:
        m = await bot.get_chat_member(CHANNEL, user_id)
        return m.status in (
            ChatMemberStatus.MEMBER,
            ChatMemberStatus.ADMINISTRATOR,
            ChatMemberStatus.CREATOR,
        )
    except Exception as e:
        logging.warning("Obuna tekshiruvida xato (bot kanalda admin emasmi?): %s", e)
        return False


def sub_kb() -> InlineKeyboardMarkup:
    return InlineKeyboardMarkup(
        inline_keyboard=[
            [InlineKeyboardButton(text="📢 Obuna bo'lish", url=CHANNEL_URL)],
            [InlineKeyboardButton(text="✅ Tekshirish", callback_data="check")],
        ]
    )


async def ask_to_subscribe(message: Message):
    await message.answer(
        "Botdan foydalanish uchun avval kanalimizga obuna bo'ling, so'ng «Tekshirish» tugmasini bosing.",
        reply_markup=sub_kb(),
    )


# ---------- Yuklash va qidirish ----------
def _download(url: str, audio: bool):
    tmp = tempfile.mkdtemp()
    opts = {
        "outtmpl": f"{tmp}/%(id)s.%(ext)s",
        "quiet": True,
        "noplaylist": True,
        "max_filesize": MAX_SIZE,
    }
    if audio:
        opts["format"] = "bestaudio/best"
        opts["postprocessors"] = [
            {"key": "FFmpegExtractAudio", "preferredcodec": "mp3", "preferredquality": "192"}
        ]
    else:
        opts["format"] = "best[ext=mp4][filesize<49M]/best[ext=mp4]/best"
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(url, download=True)
    files = os.listdir(tmp)
    if not files:
        raise RuntimeError("Fayl yuklanmadi")
    return tmp, os.path.join(tmp, files[0]), info


def _search(query: str):
    with yt_dlp.YoutubeDL({"quiet": True, "extract_flat": True}) as ydl:
        info = ydl.extract_info(f"ytsearch10:{query}", download=False)
    return info.get("entries", [])


async def send_media(message: Message, url: str, audio: bool):
    status = await message.answer("⏳ Yuklanmoqda...")
    tmp = None
    try:
        tmp, path, info = await asyncio.to_thread(_download, url, audio)
        if os.path.getsize(path) > MAX_SIZE:
            await message.answer("Fayl 50 MB dan katta, yuborib bo'lmaydi.")
            return
        title = (info.get("title") or "")[:200]
        if audio:
            await message.answer_audio(FSInputFile(path), title=title, caption="@Instagram_teskor_bot")
        else:
            await message.answer_video(FSInputFile(path), caption="@Instagram_teskor_bot")
    except Exception as e:
        logging.exception("Yuklashda xato")
        await message.answer("❌ Yuklab bo'lmadi. Havola noto'g'ri yoki yopiq bo'lishi mumkin.")
    finally:
        if tmp:
            shutil.rmtree(tmp, ignore_errors=True)
        try:
            await status.delete()
        except Exception:
            pass


def fmt_dur(sec):
    if not sec:
        return ""
    sec = int(sec)
    return f" ({sec // 60}:{sec % 60:02d})"


# ---------- Handlerlar ----------
@dp.message(CommandStart())
async def start(message: Message):
    if not await is_subscribed(message.from_user.id):
        return await ask_to_subscribe(message)
    await message.answer(
        "👋 Salom! Men musiqa qidiraman va video yuklayman.\n\n"
        "🎵 Qo'shiq nomi yoki ijrochini yozing\n"
        "🔗 Instagram / TikTok / YouTube havolasini yuboring"
    )


@dp.callback_query(F.data == "check")
async def check(call: CallbackQuery):
    if await is_subscribed(call.from_user.id):
        await call.message.edit_text("✅ Rahmat! Endi qo'shiq nomini yoki havolani yuboring.")
    else:
        await call.answer("Hali obuna bo'lmagansiz ❌", show_alert=True)


@dp.message(F.text)
async def on_text(message: Message):
    if not await is_subscribed(message.from_user.id):
        return await ask_to_subscribe(message)

    text = message.text.strip()
    m = URL_RE.search(text)
    if m:
        url = m.group(0)
        yt = YT_RE.search(url)
        if yt:
            vid = yt.group(1)
            kb = InlineKeyboardMarkup(
                inline_keyboard=[
                    [
                        InlineKeyboardButton(text="🎬 Video", callback_data=f"v:{vid}"),
                        InlineKeyboardButton(text="🎵 MP3", callback_data=f"a:{vid}"),
                    ]
                ]
            )
            return await message.answer("Qaysi formatda yuklay?", reply_markup=kb)
        return await send_media(message, url, audio=False)

    # Matn bo'yicha qidiruv
    wait = await message.answer("🔎 Qidirilmoqda...")
    try:
        results = await asyncio.to_thread(_search, text)
    except Exception:
        logging.exception("Qidiruvda xato")
        results = []
    await wait.delete()
    if not results:
        return await message.answer("Hech narsa topilmadi 😕")

    lines, rows, row = [], [], []
    for i, r in enumerate(results, 1):
        lines.append(f"{i}. {r.get('title', '?')}{fmt_dur(r.get('duration'))}")
        row.append(InlineKeyboardButton(text=str(i), callback_data=f"a:{r['id']}"))
        if len(row) == 5:
            rows.append(row)
            row = []
    if row:
        rows.append(row)
    await message.answer("\n".join(lines), reply_markup=InlineKeyboardMarkup(inline_keyboard=rows))


@dp.callback_query(F.data.regexp(r"^[av]:[\w-]{11}$"))
async def on_download(call: CallbackQuery):
    if not await is_subscribed(call.from_user.id):
        await call.answer("Avval kanalga obuna bo'ling", show_alert=True)
        return
    kind, vid = call.data.split(":")
    await call.answer()
    await send_media(call.message, f"https://www.youtube.com/watch?v={vid}", audio=(kind == "a"))


# ---------- Render uchun veb-server (UptimeRobot shuni ping qiladi) ----------
async def health(_):
    return web.Response(text="OK")


async def main():
    app = web.Application()
    app.router.add_get("/", health)
    app.router.add_get("/health", health)
    runner = web.AppRunner(app)
    await runner.setup()
    await web.TCPSite(runner, "0.0.0.0", PORT).start()

    await bot.delete_webhook(drop_pending_updates=True)
    await dp.start_polling(bot)


if __name__ == "__main__":
    asyncio.run(main())
