import asyncio
import base64
import binascii
import glob
import logging
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import requests
import yt_dlp
from telegram import Update
from telegram.constants import ChatAction
from telegram.ext import Application, ContextTypes, MessageHandler, CommandHandler, filters

TOKEN = os.getenv("BOT_TOKEN", "").strip()
MAX_DURATION = int(os.getenv("MAX_DURATION_SECONDS", "900"))  # 15 minutes
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "49"))
# Optional YouTube cookies: use a mounted file path or a Base64-encoded Netscape cookies.txt secret.
YOUTUBE_COOKIES_FILE = os.getenv("YOUTUBE_COOKIES_FILE", str(Path(__file__).resolve().with_name("cookies.txt"))).strip()
YOUTUBE_COOKIES_BASE64 = os.getenv("YOUTUBE_COOKIES_BASE64", "").strip()
DOWNLOAD_SEMAPHORE = asyncio.Semaphore(2)

logging.basicConfig(
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    level=os.getenv("LOG_LEVEL", "INFO"),
)
log = logging.getLogger("music-bot")


def clean_title(value: str) -> str:
    value = re.sub(r'[\\/:*?"<>|]+', " ", value or "")
    value = re.sub(r"\s+", " ", value).strip(" .-_")
    return (value[:120] or "audio")


def is_supported_url(text: str) -> bool:
    try:
        host = (urlparse(text.strip()).hostname or "").lower()
        return any(domain in host for domain in (
            "youtube.com", "youtu.be", "music.youtube.com", "tiktok.com"
        ))
    except Exception:
        return False


def prepare_cookies(workdir: str):
    """Return a usable cookies.txt path, if configured. Never log cookie contents."""
    if YOUTUBE_COOKIES_BASE64:
        cookie_path = os.path.join(workdir, "youtube_cookies.txt")
        try:
            raw = base64.b64decode(YOUTUBE_COOKIES_BASE64, validate=True)
            if not raw or b"Netscape HTTP Cookie File" not in raw[:500]:
                raise RuntimeError("ملف الكوكيز لازم يكون بصيغة Netscape cookies.txt.")
            with open(cookie_path, "wb") as cookie_file:
                cookie_file.write(raw)
            return cookie_path
        except (binascii.Error, ValueError) as exc:
            raise RuntimeError("قيمة YOUTUBE_COOKIES_BASE64 غير صحيحة. حوّل cookies.txt إلى Base64 من جديد.") from exc

    if YOUTUBE_COOKIES_FILE and os.path.isfile(YOUTUBE_COOKIES_FILE):
        return YOUTUBE_COOKIES_FILE
    return None


def download_audio(query_or_url: str, workdir: str):
    """Download one search result or a supplied YouTube/TikTok URL."""
    outtmpl = os.path.join(workdir, "source.%(ext)s")
    opts = {
        "format": "bestaudio/best",
        "outtmpl": outtmpl,
        "noplaylist": True,
        "quiet": True,
        "no_warnings": True,
        "ignoreerrors": False,
        "restrictfilenames": True,
        "socket_timeout": 25,
        "retries": 2,
        "extractor_retries": 2,
        "max_filesize": MAX_UPLOAD_MB * 1024 * 1024,
    }
    cookie_file = prepare_cookies(workdir)
    if cookie_file:
        opts["cookiefile"] = cookie_file
        log.info("YouTube cookies are configured.")
    target = query_or_url if is_supported_url(query_or_url) else f"ytsearch1:{query_or_url}"
    with yt_dlp.YoutubeDL(opts) as ydl:
        info = ydl.extract_info(target, download=True)
        if info and "entries" in info:
            info = next((entry for entry in info["entries"] if entry), None)
        if not info:
            raise RuntimeError("ما لكيت نتيجة مناسبة.")
        duration = info.get("duration")
        if duration and duration > MAX_DURATION:
            raise RuntimeError(f"مدة المقطع أطول من الحد المسموح ({MAX_DURATION // 60} دقيقة).")
        source = glob.glob(os.path.join(workdir, "source.*"))
        source = [p for p in source if not p.lower().endswith((".part", ".ytdl"))]
        if not source:
            raise RuntimeError("فشل تنزيل الملف الصوتي.")
        return info, source[0]


def fetch_cover(url: str, path: str):
    if not url:
        return None
    try:
        response = requests.get(url, timeout=20, headers={"User-Agent": "Mozilla/5.0"})
        response.raise_for_status()
        if len(response.content) > 8 * 1024 * 1024:
            return None
        with open(path, "wb") as f:
            f.write(response.content)
        return path
    except Exception as exc:
        log.warning("Cover download failed: %s", exc)
        return None


def make_mp3(source: str, output: str, cover: str | None, title: str, bot_username: str):
    if not shutil.which("ffmpeg"):
        raise RuntimeError("FFmpeg غير موجود على الاستضافة.")
    cmd = ["ffmpeg", "-y", "-i", source]
    if cover:
        cmd += ["-i", cover, "-map", "0:a:0", "-map", "1:v:0"]
    else:
        cmd += ["-map", "0:a:0"]
    cmd += ["-c:a", "libmp3lame", "-b:a", "192k"]
    if cover:
        cmd += ["-c:v", "mjpeg", "-disposition:v:0", "attached_pic"]
    cmd += [
        "-id3v2_version", "3",
        "-metadata", f"title={title}",
        "-metadata", f"artist=@{bot_username}",
        "-metadata", "album=",
        "-metadata", "comment=",
        output,
    ]
    result = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    if result.returncode != 0:
        log.error("FFmpeg error: %s", result.stderr[-2500:])
        raise RuntimeError("تعذر تحويل الصوت إلى MP3.")
    return output


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🎵 أهلاً بيك ببوت الميوزك!\n\n"
        "اكتب:\n"
        "يوت اسم الأغنية\n"
        "أو جزء من اسمها.\n\n"
        "وتكدر تدز رابط يوتيوب أو تيك توك مباشرة.\n"
        "راح يوصلك ملف MP3 وداخله صورة الغلاف، "
        "واسم الأغنية واسم يوزر البوت فقط."
    )


async def handle_music(update: Update, context: ContextTypes.DEFAULT_TYPE):
    message = update.effective_message
    if not message or not message.text:
        return

    text = message.text.strip()
    if text.startswith("يوت"):
        query = text[3:].strip(" :：-")
    elif is_supported_url(text):
        query = text
    else:
        return

    if not query:
        await message.reply_text("اكتب اسم الأغنية بعد كلمة يوت، أو دز رابط يوتيوب/تيك توك.")
        return

    status = await message.reply_text("🔎 دا أبحث وأجهز الملف الصوتي...")
    await context.bot.send_chat_action(chat_id=message.chat_id, action=ChatAction.UPLOAD_VOICE)

    async with DOWNLOAD_SEMAPHORE:
        workdir = tempfile.mkdtemp(prefix="music_")
        try:
            info, source = await asyncio.to_thread(download_audio, query, workdir)
            title = clean_title(info.get("title") or query)
            username = (await context.bot.get_me()).username or "MusicBot"
            cover_path = os.path.join(workdir, "cover.jpg")
            cover = await asyncio.to_thread(fetch_cover, info.get("thumbnail"), cover_path)
            output = os.path.join(workdir, f"{title}.mp3")
            await asyncio.to_thread(make_mp3, source, output, cover, title, username)

            size_mb = os.path.getsize(output) / (1024 * 1024)
            if size_mb > MAX_UPLOAD_MB:
                raise RuntimeError(
                    f"حجم الملف {size_mb:.1f}MB ويتجاوز حد الإرسال المحدد ({MAX_UPLOAD_MB}MB)."
                )

            with open(output, "rb") as audio:
                await message.reply_audio(
                    audio=audio,
                    title=title,
                    performer=f"@{username}",
                    filename=f"{title}.mp3",
                    caption=None,
                    read_timeout=120,
                    write_timeout=120,
                    connect_timeout=30,
                )
            await status.delete()
        except Exception as exc:
            log.exception("Music request failed")
            error = str(exc)
            if "Sign in to confirm" in error or "not a bot" in error.lower():
                error = (
                    "يوتيوب طلب تسجيل دخول للتحقق. أضف ملف cookies.txt صالحاً "
                    "من حسابك إلى Railway عبر YOUTUBE_COOKIES_BASE64 أو "
                    "اربطه كملف على /data/cookies.txt. قد تنتهي صلاحية الكوكيز؛ "
                    "ولا تشاركها مع أي شخص."
                )
            if len(error) > 700:
                error = error[:700]
            try:
                await status.edit_text(f"❌ ما كدرت أجهز الأغنية.\n{error}")
            except Exception:
                await message.reply_text(f"❌ ما كدرت أجهز الأغنية.\n{error}")
        finally:
            shutil.rmtree(workdir, ignore_errors=True)


def main():
    if not TOKEN:
        raise RuntimeError("BOT_TOKEN مو مضبوط. أضفه ضمن Variables في Railway.")
    app = Application.builder().token(TOKEN).build()
    app.add_handler(CommandHandler("start", start))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_music))
    log.info("Music bot is running.")
    app.run_polling(drop_pending_updates=True)


if __name__ == "__main__":
    main()
