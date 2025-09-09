#!/usr/bin/env python3
"""
Celery tasks for handling the music download workflow.

v16 - Refactor to use File ID for All Downloads
- Replaces local downloading for albums/playlists with a file_id forwarding mechanism.
- Increases wait times and reliability for Telethon interactions.
- Fixes minor bugs like missing imports.
"""

import asyncio
import re
import io
import logging
import os
import json
import random
import redis
import httpx
import yt_dlp
from mutagen.id3 import ID3, TIT2, TPE1, TALB, APIC
from mutagen.mp4 import MP4, MP4Cover

from celery import Celery
from kombu import Queue
from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.tl.types import Message as TelethonMessage
from telegram import Bot, InputFile
from telegram.error import TelegramError
from rapidfuzz import fuzz
from database import SessionLocal, init_db
try:
    # Robust Persian → Finglish transliteration (local module)
    from translit import persian_to_finglish as _p2f
except Exception:
    _p2f = None
from models import Track, CollectionItem

# --- Initial Setup ---
load_dotenv()
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger(__name__)

# --- Celery & Redis Configuration ---
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
celery_app = Celery("tasks", broker=REDIS_URL)
redis_client = redis.from_url(REDIS_URL, decode_responses=True)

# Ensure DB tables exist (safe to call multiple times)
try:
    init_db()
except Exception:
    pass

# Optional explicit queues (for sharded workers)
WORKER_QUEUES = [q.strip() for q in os.getenv("WORKER_QUEUES", "").split(',') if q.strip()]
if WORKER_QUEUES:
    celery_app.conf.task_queues = [Queue(q) for q in WORKER_QUEUES] + [Queue("celery")]

# --- Telegram & Telethon Config ---
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
TELEGRAM_BOT_USERNAME = os.getenv("TELEGRAM_BOT_USERNAME")
API_ID = os.getenv("TELEGRAM_API_ID")
API_HASH = os.getenv("TELEGRAM_API_HASH")
SESSION_NAME = os.getenv("TELETHON_SESSION_NAME", "music_bot_client")
SESSION_DIR = os.getenv("TELETHON_SESSION_DIR")

def _session_path(name: str) -> str:
    try:
        if SESSION_DIR and ("/" not in name and "\\" not in name):
            import os as _os
            return _os.path.join(SESSION_DIR, name)
        return name
    except Exception:
        return name
ARCHIVE_CHANNEL_ID = os.getenv("ARCHIVE_CHANNEL_ID")
ALBUM_ARCHIVE_CHANNEL_ID = os.getenv("ALBUM_ARCHIVE_CHANNEL_ID", ARCHIVE_CHANNEL_ID)
PLAYLIST_ARCHIVE_CHANNEL_ID = os.getenv("PLAYLIST_ARCHIVE_CHANNEL_ID", ARCHIVE_CHANNEL_ID)
# New: dedicated channel for single-track mirrors (via Majid)
SINGLE_ARCHIVE_CHANNEL_ID = os.getenv("SINGLE_ARCHIVE_CHANNEL_ID", ARCHIVE_CHANNEL_ID)
MAJID_API_TOKEN = os.getenv("MAJID_API_TOKEN")
MAJID_API_TOKENS = [t.strip() for t in os.getenv("MAJID_API_TOKENS", "").split(',') if t.strip()]
MAJID_ALBUM_CONCURRENCY = max(1, int(os.getenv("MAJID_ALBUM_CONCURRENCY", "4")))
PROXY_LIST = [p.strip() for p in os.getenv("PROXY_LIST", "").split(',') if p.strip()]

# --- Constants ---
EXTERNAL_BOT_ID = "@melobot"
DOWNLOAD_COMMAND = "📥 دانلود (کیفیت عالی)"
ALBUM_PLAYLIST_DOWNLOAD_COMMAND = "دانلود همه (320)"
TITLE_SIMILARITY_THRESHOLD = 60
ALBUM_EMOJI = '💿'
CACHE_DIR = os.getenv("CACHE_DIR", "/app/cache")

def _choose_proxy() -> str | None:
    try:
        return random.choice(PROXY_LIST) if PROXY_LIST else None
    except Exception:
        return None

async def _get_bot_with_tuned_client() -> Bot:
    """Create a Bot with an httpx client tuned for large uploads and optional proxy.
    Falls back to HTTP/1.1 if http2 extras are not installed.
    """
    proxy = _choose_proxy()
    timeout = httpx.Timeout(timeout=600.0, connect=30.0, read=600.0, write=600.0, pool=30.0)
    request = None
    http_client = None
    try:
        # Try HTTP/2 if available; otherwise fallback without failing
        http_client = httpx.AsyncClient(proxies=proxy, timeout=timeout, http2=True, follow_redirects=True)
    except Exception:
        http_client = httpx.AsyncClient(proxies=proxy, timeout=timeout, http2=False, follow_redirects=True)
    try:
        from telegram.request import HTTPXRequest
        request = HTTPXRequest(http_client=http_client)
    except Exception:
        request = None
    return Bot(token=TELEGRAM_BOT_TOKEN, request=request)

# ====================================================================
# TASK: Full Download Workflow
# ====================================================================

@celery_app.task(name="tasks.full_download_workflow")
def full_download_workflow(chat_id: int, track_info: dict, spotify_track_id: str, status_message_id: int, trace_id: str):
    """
    Track via Majid API only (with token pool).
    """
    log_context = {"trace_id": trace_id, "chat_id": chat_id, "spotify_id": spotify_track_id}
    logger.info(f"[Track] Starting download for: {track_info.get('title')}", extra=log_context)
    try:
        asyncio.run(
            _perform_track_via_majid_v2(chat_id, track_info, spotify_track_id, status_message_id, log_context)
        )
    except Exception as e:
        logger.error(f"[Track] Workflow exception: {e}", exc_info=True, extra=log_context)
        asyncio.run(_edit_message_on_failure(chat_id, status_message_id, "دانلود آهنگ با خطا مواجه شد"))

async def _perform_track_via_majid(user_chat_id: int, track_info: dict, spotify_track_id: str, status_message_id: int, log_context: dict):
    bot = await _get_bot_with_tuned_client()
    try:
        """
        sent = await _send_via_majid(user_chat_id, track_info, spotify_track_id, log_context)
        await _edit_message_on_success(user_chat_id, status_message_id, f"✅ {track_info.get("title") or "Track"} ارسال شد.")
        return sent
        """
        # Replaced invalid f-string quoting with a safe variant
        sent = await _send_via_majid(user_chat_id, track_info, spotify_track_id, log_context)
        await _edit_message_on_success(user_chat_id, status_message_id, f"✅ {track_info.get('title') or 'Track'} ارسال شد.")
        return sent
    except Exception as e:
        logger.error(f"[Track] Majid failed: {e}", extra=log_context)
        raise
    except Exception as e:
        logger.warning(f"URL send_audio failed ({e}); falling back to manual download+upload", extra=log_context)

    # Fallback: download bytes locally then upload
    async with httpx.AsyncClient(timeout=httpx.Timeout(timeout=240.0, connect=15.0, read=180.0, write=120.0, pool=30.0)) as client:
        audio_response = await client.get(download_link)
        audio_response.raise_for_status()
        audio_content = audio_response.content

    safe_title = (title or "audio").strip()[:60]
    input_file = InputFile(io.BytesIO(audio_content), filename=f"{safe_title}.mp3")
    try:
        sent_message = await bot.send_audio(
            chat_id=user_chat_id,
            audio=input_file,
            title=title,
            performer=artist,
            write_timeout=600,
        )
    except Exception as e:
        logger.warning(f"send_audio failed ({e}); trying send_document...", extra=log_context)
        sent_message = await bot.send_document(
            chat_id=user_chat_id,
            document=input_file,
            caption=f"{title or 'N/A'} - {artist or 'N/A'}",
            write_timeout=600,
        )

    if getattr(sent_message, 'audio', None) and getattr(sent_message.audio, 'file_id', None):
        _cache_file_id(spotify_track_id, sent_message.audio.file_id, log_context)
    return sent_message


# ====================================================================
# Helper Functions
# ====================================================================

async def _resend_new_files_by_id(client: TelegramClient, entity, user_chat_id: int, log_context: dict) -> int:
    """Waits for new audio/doc messages and relays them to our bot; poller forwards to user via file_id.
    Includes best-effort metadata (title/performer) for playlist/album items.
    """
    sent_count = 0
    processed_message_ids = set()

    # Poll for new messages for a total of ~90 seconds
    for i in range(30):
        logger.info(f"Checking for new files... (Attempt {i+1}/30)", extra=log_context)
        messages = await client.get_messages(entity, limit=30)
        finished_phrase_seen = False
        
        new_files_in_batch = 0
        for message in reversed(messages):
            # Detect completion phrase from external bot
            try:
                if getattr(message, 'message', None) and isinstance(message.message, str):
                    if 'آهنگ ها برای شما ارسال شد' in message.message or 'آهنگ‌ها برای شما ارسال شد' in message.message:
                        finished_phrase_seen = True
            except Exception:
                pass
            if (message.audio or message.document) and not message.out and message.id not in processed_message_ids:
                try:
                    # Try to extract metadata from the message attributes
                    title, performer = "N/A", "N/A"
                    attributes = []
                    if message.audio:
                        attributes = message.audio.attributes
                    elif message.document:
                        attributes = message.document.attributes
                    for attr in attributes:
                        if hasattr(attr, 'title') and attr.title:
                            title = attr.title
                        if hasattr(attr, 'performer') and attr.performer:
                            performer = attr.performer

                    # Relay to our bot with metadata for the poller (optionally signed)
                    payload_obj = {
                        "user_chat_id": user_chat_id,
                        "spotify_id": log_context.get("spotify_id"),
                        "collection_id": log_context.get("collection_id"),
                        "collection_type": log_context.get("mode"),
                        "track_info": {
                            "title": title,
                            "artist": performer,
                            "album": "N/A",
                        },
                    }
                    try:
                        SECRET_HMAC = os.getenv("SECRET_HMAC", "")
                        if SECRET_HMAC:
                            body = json.dumps(payload_obj, ensure_ascii=False).encode('utf-8')
                            import hmac, hashlib
                            sig = hmac.new(SECRET_HMAC.encode('utf-8'), body, hashlib.sha256).hexdigest()
                            payload_obj["sig"] = sig
                    except Exception:
                        pass
                    caption_payload = json.dumps(payload_obj, ensure_ascii=False)

                    # Prefer archive channel for storage
                    archive_id = PLAYLIST_ARCHIVE_CHANNEL_ID if (log_context.get('mode')=='playlist') else ALBUM_ARCHIVE_CHANNEL_ID
                    if archive_id:
                        try:
                            ent = archive_id.strip()
                            try:
                                ent = int(ent)
                            except Exception:
                                pass
                            archive_entity = await client.get_entity(ent)
                            await client.send_file(entity=archive_entity, file=message.media, caption=caption_payload)
                        except Exception as e:
                            # fallback to bot DM
                            target_username = TELEGRAM_BOT_USERNAME.lstrip('@') if TELEGRAM_BOT_USERNAME else None
                            if not target_username:
                                raise RuntimeError("Failed to send to archive channel and TELEGRAM_BOT_USERNAME is not set.")
                            await client.send_file(entity=target_username, file=message.media, caption=caption_payload)
                    else:
                        target_username = TELEGRAM_BOT_USERNAME.lstrip('@') if TELEGRAM_BOT_USERNAME else None
                        if not target_username:
                            raise RuntimeError("TELEGRAM_BOT_USERNAME is not set.")
                        await client.send_file(entity=target_username, file=message.media, caption=caption_payload)
                    
                    sent_count += 1
                    new_files_in_batch += 1
                    processed_message_ids.add(message.id)
                    await message.mark_read()
                    await asyncio.sleep(1.5)

                except Exception as e:
                    logger.warning(f"Could not relay a file to bot: {e}", extra=log_context)
        
        if new_files_in_batch == 0 and finished_phrase_seen:
            logger.info("Completion phrase detected. Stopping further checks.", extra=log_context)
            break
        if new_files_in_batch == 0:
            await asyncio.sleep(3)

    logger.info(f"Finished processing. Sent a total of {sent_count} files.", extra=log_context)
    return sent_count


async def _perform_album_or_playlist_download(user_chat_id: int, track_info: dict, status_message_id: int, mode: str, trace_id: str):
    """Playlist downloader via @melobot (album not used here, only playlist).
    Sends selection and quality, then relays received media to our bot (DM).
    """
    log_context = {"trace_id": trace_id, "chat_id": user_chat_id, "query": track_info.get("query"), "mode": mode}
    client = TelegramClient(_session_path(SESSION_NAME), int(API_ID), API_HASH)
    await client.connect()
    try:
        target_bot = await client.get_entity(EXTERNAL_BOT_ID)
        await client.send_message(target_bot, track_info.get("query"))
        await asyncio.sleep(8)
        resp = await _wait_for_message_with_buttons(client, target_bot)
        if not resp:
            raise Exception("No response buttons from external bot")
        buttons = [b for row in resp.buttons for b in row]
        if not buttons:
            raise Exception("No options to pick")
        # For playlist: skip first two, pick random or first available
        pick = buttons[2] if len(buttons) > 2 else buttons[0]
        await pick.click()
        await asyncio.sleep(2)
        qmsg = await _wait_for_message_with_buttons(client, target_bot)
        if qmsg and qmsg.buttons:
            qflat = [b for r in qmsg.buttons for b in r]
            chosen = None
            for b in qflat:
                t = (b.text or '').lower()
                if '320' in t or 'download' in t or 'quality' in t:
                    chosen = b; break
            if not chosen:
                chosen = qflat[0]
            await chosen.click()
        # Collect files and DM to our bot
        sent = await _resend_new_files_by_id(client, target_bot, user_chat_id, log_context)
        if sent == 0:
            raise Exception("No files received from external bot")
        await _edit_message_on_success(user_chat_id, status_message_id, f"✅ {('پلی‌لیست' if mode=='playlist' else 'آلبوم')} '{track_info.get('query')}' ارسال شد.")
    finally:
        if client.is_connected():
            await client.disconnect()

def _cache_file_id(spotify_id: str, file_id: str, log_context: dict):
    if redis_client and file_id and spotify_id:
        redis_key = f"music_archive:{spotify_id}"
        cache_data = {"file_id": file_id}
        redis_client.set(redis_key, json.dumps(cache_data))
        logger.info(f"Successfully cached new file_id for spotify_id: {spotify_id}", extra=log_context)

async def _edit_message_robustly(chat_id: int, message_id: int, text: str):
    """Tries to edit a message caption, falling back to editing text."""
    bot = Bot(token=TELEGRAM_BOT_TOKEN)
    try:
        await bot.edit_message_caption(chat_id=chat_id, message_id=message_id, caption=text, parse_mode="Markdown")
    except TelegramError:
        try:
            await bot.edit_message_text(text=text, chat_id=chat_id, message_id=message_id, parse_mode="Markdown")
        except TelegramError as e:
            if "message is not modified" not in str(e).lower():
                logger.error(f"Failed to edit message (tried caption and text): {e}")

async def _edit_message_on_failure(chat_id: int, message_id: int, text: str):
    await _edit_message_robustly(chat_id, message_id, f"❌ {text}")

async def _edit_message_on_success(chat_id: int, message_id: int, text: str):
    await _edit_message_robustly(chat_id, message_id, text)

def _get_track_title_from_message(file_msg: TelethonMessage) -> str:
    title = ""
    attributes = []
    if file_msg.audio: attributes = file_msg.audio.attributes
    elif file_msg.document: attributes = file_msg.document.attributes
    
    for attr in attributes:
        if hasattr(attr, 'title') and attr.title:
            return attr.title
        if hasattr(attr, 'file_name') and attr.file_name:
            title = os.path.splitext(attr.file_name)[0]
            if '-' in title: title = title.split('-', 1)[1].strip()
            return title
    return title

async def _wait_for_message_with_buttons(client: TelegramClient, entity) -> TelethonMessage | None:
    async for message in client.iter_messages(entity, limit=15):
        if message.buttons and not message.out: return message
    return None

async def _wait_for_file(client: TelegramClient, entity) -> TelethonMessage | None:
    async for message in client.iter_messages(entity, limit=15):
        if (message.audio or message.document) and not message.out: return message
    return None

def _add_metadata_to_file(file_path: str, track_info: dict):
    # This function remains the same, used only by yt-dlp fallback
    try:
        image_content = None
        if track_info.get("image_url"):
            with httpx.Client() as client:
                response = client.get(track_info["image_url"], timeout=20)
                if response.status_code == 200: image_content = response.content

        if file_path.endswith(".mp3"):
            audio = ID3(file_path)
            audio.add(TIT2(encoding=3, text=track_info.get("title")))
            audio.add(TPE1(encoding=3, text=track_info.get("artist")))
            audio.add(TALB(encoding=3, text=track_info.get("album")))
            if image_content: audio.add(APIC(encoding=3, mime='image/jpeg', type=3, desc='Cover', data=image_content))
            audio.save()
        elif file_path.endswith(".m4a"):
            audio = MP4(file_path)
            audio['\xa9nam'] = track_info.get("title")
            audio['\xa9ART'] = track_info.get("artist")
            audio['\xa9alb'] = track_info.get("album")
            if image_content: audio["covr"] = [MP4Cover(image_content, imageformat=MP4Cover.FORMAT_JPEG)]
            audio.save()
    except Exception as e:
        logger.warning(f"Failed to add metadata to {file_path}: {e}")



async def _send_via_majid(user_chat_id: int, track_info: dict, spotify_track_id: str, log_context: dict):
    """Send a single track via Majid API using token pool (if provided)."""
    # Resolve token(s)
    tokens = MAJID_API_TOKENS if MAJID_API_TOKENS else ([MAJID_API_TOKEN] if MAJID_API_TOKEN else [])
    if not tokens:
        raise ValueError("No MAJID_API_TOKEN(S) configured")

    async def _get_download_link_with(token: str) -> tuple[int, str | None, dict | None]:
        """Call Majid API and try to extract a usable download URL from various possible shapes."""
        spotify_url = f"https://open.spotify.com/track/{spotify_track_id}"
        base_url = "https://api.majidapi.ir/music/spotify/download"
        async with httpx.AsyncClient(timeout=httpx.Timeout(timeout=60.0, connect=10.0, read=60.0, write=30.0, pool=30.0)) as client:
            r = await client.get(base_url, params={"url": spotify_url, "token": token})
            status = r.status_code
            data = None
            try:
                data = r.json()
            except Exception:
                data = None
            link: str | None = None
            # Accept multiple key shapes
            if isinstance(data, dict):
                candidates = []
                for k in ("result", "url", "download_url", "downloadUrl", "link"):
                    v = data.get(k)
                    if isinstance(v, str):
                        candidates.append(v)
                if not candidates and isinstance(data.get("data"), dict):
                    nested = data.get("data") or {}
                    for k in ("result", "url", "download_url", "downloadUrl", "link"):
                        v = nested.get(k)
                        if isinstance(v, str):
                            candidates.append(v)
                for v in candidates:
                    if isinstance(v, str) and v.startswith("http"):
                        link = v
                        break
            return status, link, data

    # Round-robin over tokens (simple approach)
    last_idx_key = "majid:token_idx"
    idx = 0
    try:
        if redis_client:
            idx = int(redis_client.incr(last_idx_key)) - 1
    except Exception:
        idx = 0

    tried = 0
    link = None
    bad_ttl = int(os.getenv("MAJID_BAD_TOKEN_TTL", "900"))
    cooldown = float(os.getenv("MAJID_TOKEN_COOLDOWN", "2"))
    while tried < len(tokens):
        token = tokens[(idx + tried) % len(tokens)]
        # Skip temporarily blacklisted tokens
        try:
            if redis_client and redis_client.get(f"majid:badtoken:{token}"):
                tried += 1
                continue
            if redis_client:
                last_key = f"majid:last:{token}"
                if redis_client.get(last_key):
                    await asyncio.sleep(cooldown)
                redis_client.setex(last_key, max(1, int(cooldown)), "1")
        except Exception:
            pass
        status, link_try, data = await _get_download_link_with(token)
        if link_try:
            link = link_try
            break
        # Mark token temporarily bad on auth errors OR explicit token/quota errors in body
        if redis_client:
            token_err = False
            if status in (401, 403):
                token_err = True
            elif isinstance(data, dict):
                msg = str(data.get("message") or data.get("error") or data.get("detail") or "").lower()
                ok_flag = data.get("ok") if isinstance(data.get("ok"), bool) else None
                success_flag = data.get("success") if isinstance(data.get("success"), bool) else None
                if any(w in msg for w in ("token", "unauthorized", "forbidden", "limit", "quota", "expired")):
                    token_err = True
                if ok_flag is False or success_flag is False:
                    # When API signals failure explicitly
                    token_err = token_err or ("token" in msg)
            if token_err:
                try:
                    redis_client.setex(f"majid:badtoken:{token}", bad_ttl, "1")
                except Exception:
                    pass
        tried += 1
    if not link:
        raise RuntimeError("Majid API did not provide a valid link with available tokens")

    bot = await _get_bot_with_tuned_client()
    title = track_info.get("title")
    artist = track_info.get("artist")
    sent_message = await bot.send_audio(
        chat_id=user_chat_id,
        audio=link,
        title=title,
        performer=artist,
        write_timeout=600,
    )
    if getattr(sent_message, 'audio', None) and getattr(sent_message.audio, 'file_id', None) and spotify_track_id:
        file_id = sent_message.audio.file_id
        _cache_file_id(spotify_track_id, file_id, log_context)
        # Persist also in DB for future instant delivery (and optional album mapping)
        try:
            db = SessionLocal()
            row = db.query(Track).filter(Track.spotify_id == spotify_track_id).one_or_none()
            if row:
                row.telegram_file_id = file_id
                row.title = track_info.get("title") or row.title
                row.artist = track_info.get("artist") or row.artist
                row.album = track_info.get("album") or row.album
            else:
                row = Track(
                    spotify_id=spotify_track_id,
                    title=track_info.get("title") or "N/A",
                    artist=track_info.get("artist") or "N/A",
                    album=track_info.get("album"),
                    telegram_file_id=file_id,
                )
                db.add(row)
            album_id = log_context.get("album_id")
            if album_id:
                item = CollectionItem(
                    collection_type="album",
                    collection_id=str(album_id),
                    title=track_info.get("title") or "N/A",
                    artist=track_info.get("artist"),
                    telegram_file_id=file_id,
                )
                db.add(item)
            db.commit()
        except Exception as e:
            logger.warning(f"DB persist failed: {e}", extra=log_context)
        finally:
            try:
                db.close()
            except Exception:
                pass
        # Best-effort mirror to archive channel using file_id (optional):
        # if this send belongs to an album flow (album_id in context) -> album channel
        # otherwise -> single-track channel
        try:
            dest_id = ALBUM_ARCHIVE_CHANNEL_ID if log_context.get("album_id") else SINGLE_ARCHIVE_CHANNEL_ID
            if dest_id:
                dest = int(dest_id) if str(dest_id).lstrip('-').isdigit() else str(dest_id)
                await bot.send_audio(
                    chat_id=dest,
                    audio=file_id,
                    title=title,
                    performer=artist,
                    write_timeout=180,
                )
        except Exception:
            pass
    return sent_message

# ====================================================================
# New: Album via Majid API (token pool)
# ====================================================================
async def _perform_album_via_majid(user_chat_id: int, track_info: dict, status_message_id: int, trace_id: str):
    log_context = {"trace_id": trace_id, "chat_id": user_chat_id, "query": track_info.get("query"), "mode": "album"}
    try:
        import spotipy  # ensure available
        from spotipy.oauth2 import SpotifyClientCredentials
    except Exception:
        raise RuntimeError("Spotify is required to resolve album tracks")
    cid, csec = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
    if not cid or not csec:
        raise RuntimeError("Spotify credentials are not configured")

    sp = spotipy.Spotify(client_credentials_manager=SpotifyClientCredentials(client_id=cid, client_secret=csec))
    album_id = track_info.get("spotify_album_id")
    if not album_id:
        q = track_info.get("query")
        try:
            # Apply Persian→Finglish for better Spotify matching (without changing user-visible text)
            if _p2f and q and any('\u0600' <= ch <= '\u06FF' for ch in q):
                q = _p2f(q)
        except Exception:
            pass
        res = sp.search(q=q, type='album', limit=1, market='US')
        items = res.get('albums', {}).get('items', [])
        if not items:
            raise RuntimeError("Album not found on Spotify")
        album_id = items[0]['id']

    album_meta = sp.album(album_id)
    log_context["album_id"] = album_id
    tracks = []
    offset = 0
    while True:
        page = sp.album_tracks(album_id, limit=50, offset=offset)
        items = page.get('items', [])
        tracks.extend(items)
        if not page.get('next'):
            break
        offset += len(items)

    if not tracks:
        raise RuntimeError("No tracks in album")

    sem = asyncio.BoundedSemaphore(MAJID_ALBUM_CONCURRENCY)
    sent_count = 0

    async def _send_item(it):
        nonlocal sent_count
        async with sem:
            title = it['name']
            artist_name = ", ".join(a['name'] for a in it.get('artists', []) or [])
            ti = {"title": title, "artist": artist_name, "album": album_meta.get('name')}
            try:
                await _send_via_majid(user_chat_id, ti, it['id'], log_context)
                sent_count += 1
            except Exception as e:
                logger.warning(f"[Album] Failed sending track via Majid: {e}", extra=log_context)
                await asyncio.sleep(0.2)

    await asyncio.gather(*[_send_item(t) for t in tracks])
    await _edit_message_on_success(user_chat_id, status_message_id, f"✅ آلبوم '{album_meta.get('name')}' ارسال شد. مجموع ترک‌ها: {sent_count}")


async def _perform_playlist_via_majid(user_chat_id: int, track_info: dict, status_message_id: int, trace_id: str):
    """Download a Spotify playlist by resolving its tracks and sending via Majid API."""
    log_context = {"trace_id": trace_id, "chat_id": user_chat_id, "query": track_info.get("query"), "mode": "playlist"}
    try:
        import spotipy
        from spotipy.oauth2 import SpotifyClientCredentials
    except Exception:
        raise RuntimeError("Spotify is required to resolve playlist tracks")
    cid, csec = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
    if not cid or not csec:
        raise RuntimeError("Spotify credentials are not configured")

    sp = spotipy.Spotify(client_credentials_manager=SpotifyClientCredentials(client_id=cid, client_secret=csec))
    playlist_id = track_info.get("spotify_playlist_id")
    if not playlist_id:
        q = track_info.get("query")
        try:
            if _p2f and q and any('\u0600' <= ch <= '\u06FF' for ch in q):
                q = _p2f(q)
        except Exception:
            pass
        res = sp.search(q=q, type='playlist', limit=1, market='US')
        items = res.get('playlists', {}).get('items', [])
        if not items:
            raise RuntimeError("Playlist not found on Spotify")
        playlist_id = items[0]['id']
    log_context["playlist_id"] = playlist_id

    pl_meta = sp.playlist(playlist_id)
    name = pl_meta.get('name')

    items = []
    offset = 0
    while True:
        page = sp.playlist_items(playlist_id, limit=50, offset=offset)
        cur = page.get('items', [])
        items.extend(cur)
        if not page.get('next'):
            break
        offset += len(cur)

    if not items:
        raise RuntimeError("No items in playlist")

    sem = asyncio.BoundedSemaphore(MAJID_ALBUM_CONCURRENCY)
    sent_count = 0

    async def _send_item(it):
        nonlocal sent_count
        tr = it.get('track') or {}
        if not tr or not tr.get('id'):
            return
        async with sem:
            title = tr.get('name')
            artist_name = ", ".join(a.get('name') for a in (tr.get('artists') or []) if a.get('name'))
            album_name = (tr.get('album') or {}).get('name')
            ti = {"title": title, "artist": artist_name, "album": album_name}
            try:
                await _send_via_majid(user_chat_id, ti, tr['id'], log_context)
                sent_count += 1
            except Exception as e:
                logger.warning(f"[Playlist] Failed sending track via Majid: {e}", extra=log_context)
                await asyncio.sleep(0.2)

    await asyncio.gather(*[_send_item(t) for t in items])
    await _edit_message_on_success(user_chat_id, status_message_id, f"✅ پلی‌لیست '{name}' ارسال شد. تعداد: {sent_count}")

async def _perform_track_via_majid_v2(user_chat_id: int, track_info: dict, spotify_track_id: str, status_message_id: int, log_context: dict):
    try:
        await _send_via_majid(user_chat_id, track_info, spotify_track_id, log_context)
        await _edit_message_on_success(user_chat_id, status_message_id, f"✅ {track_info.get('title') or 'Track'} ارسال شد.")
    except Exception as e:
        logger.error(f"[Track] Majid failed: {e}", extra=log_context)
        raise

@celery_app.task(name="tasks.album_download_workflow")
def album_download_workflow(chat_id: int, track_info: dict, status_message_id: int, trace_id: str):
    logger.info(f"[Album] Starting download via Majid", extra={"trace_id": trace_id, "query": track_info.get("query")})
    try:
        asyncio.run(_perform_album_via_majid(chat_id, track_info, status_message_id, trace_id))
    except Exception as e:
        logger.error(f"Album workflow failed: {e}", exc_info=True, extra={"trace_id": trace_id})
        asyncio.run(_edit_message_on_failure(chat_id, status_message_id, "دانلود آلبوم با خطا مواجه شد."))

@celery_app.task(name="tasks.playlist_download_workflow")
def playlist_download_workflow(chat_id: int, track_info: dict, status_message_id: int, trace_id: str):
    logger.info(f"[Playlist] Starting download via Majid API", extra={"trace_id": trace_id, "query": track_info.get("query")})
    try:
        asyncio.run(_perform_playlist_via_majid(chat_id, track_info, status_message_id, trace_id))
    except Exception as e:
        logger.error(f"Playlist workflow failed: {e}", exc_info=True, extra={"trace_id": trace_id})
        asyncio.run(_edit_message_on_failure(chat_id, status_message_id, "دانلود پلی‌لیست با خطا مواجه شد."))





