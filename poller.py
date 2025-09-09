#!/usr/bin/env python3
"""
Telegram Poller Service for the Music Bot

v3 - Structured JSON Logging & Trace ID
- Implements structured JSON logging for easier parsing and analysis.
- Generates a unique `trace_id` for each request and forwards it to the main API.
"""

import asyncio
import logging
import os
import json
import redis
import httpx
import uuid
import time
from typing import Optional, Dict

from dotenv import load_dotenv
from telegram import Update, Audio, Document
from telegram.ext import Application, MessageHandler, filters, ContextTypes
import hmac, hashlib
from database import SessionLocal, init_db
from models import Track, CollectionItem

# --- Initial Setup ---
load_dotenv()
# Basic config is removed to allow for custom JSON logging
logging.basicConfig(level=logging.INFO, format='%(message)s')
# Quiet down very noisy third-party loggers (network + telegram client)
for _name in ("httpx", "httpcore", "telegram", "telegram.ext", "telegram.bot", "telegram.request", "asyncio", "urllib3"):
    try:
        logging.getLogger(_name).setLevel(logging.WARNING)
    except Exception:
        pass
logger = logging.getLogger(__name__)

# --- Environment & Clients ---
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN")
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
MAIN_API_URL = os.getenv("MAIN_API_URL", "http://localhost:8000/process-music-request")
ARCHIVE_CHANNEL_ID = os.getenv("ARCHIVE_CHANNEL_ID")
ARCHIVE_CHANNEL_IDS = [c.strip() for c in os.getenv("ARCHIVE_CHANNEL_IDS", "").split(',') if c.strip()]

# --- JSON Logging Helper ---
def log_json(level: str, message: str, extra: Optional[Dict] = None):
    """Logs a message and extra data as a JSON string."""
    log_data = {"level": level, "message": message, **(extra or {})}
    log_string = json.dumps(log_data, ensure_ascii=False)
    
    if level.lower() == 'error':
        logger.error(log_string)
    elif level.lower() == 'warning':
        logger.warning(log_string)
    else:
        logger.info(log_string)

try:
    redis_client = redis.from_url(REDIS_URL, decode_responses=True)
    redis_client.ping()
    log_json("info", "Successfully connected to Redis", {"service": "poller"})
except redis.exceptions.ConnectionError as e:
    log_json("error", "Could not connect to Redis", {"service": "poller", "error": str(e)})
    redis_client = None

# --- Message Handlers ---

async def handle_text_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handles raw text messages, adds a trace_id, and forwards to the main API.
    """
    message = update.message
    if not message or not message.text:
        return

    # Generate a unique trace ID for this request
    trace_id = str(uuid.uuid4())
    chat_id = message.chat_id
    text = message.text

    log_context = {"trace_id": trace_id, "chat_id": chat_id, "handler": "handle_text_message"}
    log_json("info", "Received text message.", log_context)

    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        log_json("warning", "Message is not valid JSON. Ignoring.", log_context)
        return

    if not isinstance(payload, dict) or "tool_calls" not in payload:
        log_json("warning", "JSON is missing required fields (tool_calls). Ignoring.", log_context)
        return

    tool_calls = payload.get("tool_calls", [])
    if not any(call.get("name") == "send_artist_music" for call in tool_calls):
        log_json("info", "JSON does not contain a 'send_artist_music' tool call. Ignoring.", log_context)
        return

    # Force correct chat_id and add trace_id to the payload for downstream services
    # Always use the actual Telegram chat_id regardless of payload content
    payload['chat_id'] = chat_id
    payload['trace_id'] = trace_id

    log_json("info", f"Valid music request. Forwarding to main API: {MAIN_API_URL}", log_context)

    try:
        async with httpx.AsyncClient() as client:
            response = await client.post(MAIN_API_URL, json=payload, timeout=30)
            response.raise_for_status()
            log_json("info", "Successfully forwarded request.", {**log_context, "api_response": response.json()})
    except httpx.RequestError as e:
        log_json("error", "Failed to forward request to main API.", {**log_context, "error": str(e)})
        await context.bot.send_message(
            chat_id=payload.get("chat_id"),
            text="متاسفانه در ارتباط با سرویس اصلی خطایی رخ داد. لطفا دوباره تلاش کنید."
        )


async def handle_internal_file(update: Update, context: ContextTypes.DEFAULT_TYPE):
    """
    Handles audio/document files sent from our internal Telethon client.
    This is a secondary flow and generates its own trace_id.
    """
    message = update.message or update.channel_post
    if not message or not message.caption or not (message.audio or message.document):
        return

    trace_id = str(uuid.uuid4())
    log_context = {"trace_id": trace_id, "handler": "handle_internal_file"}
    log_json("info", "Received a potential internal file.", {**log_context, "caption": message.caption})

    try:
        metadata = json.loads(message.caption)
        user_chat_id = metadata.get("user_chat_id")
        spotify_id = metadata.get("spotify_id")
        collection_id = metadata.get("collection_id")
        collection_type = metadata.get("collection_type")
        track_info = metadata.get("track_info")

        # Minimal requirements: we can deliver to user with just user_chat_id + track_info.
        if not all([user_chat_id, track_info]):
            log_json("warning", "Caption JSON missing user_chat_id or track_info. Ignoring.", log_context)
            return
        if not (spotify_id or collection_id):
            # Proceed without archive IDs; we'll still deliver and best-effort cache by title|artist
            log_json("info", "Proceeding without spotify_id/collection_id for internal file.", log_context)
        
        log_context["chat_id"] = user_chat_id
        if spotify_id:
            log_context["spotify_id"] = spotify_id
        if collection_id:
            log_context["collection_id"] = collection_id

        # Optional HMAC validation for internal media
        try:
            SECRET_HMAC = os.getenv("SECRET_HMAC", "")
            sig = metadata.get("sig")
            if SECRET_HMAC and sig:
                tmp = dict(metadata)
                tmp.pop("sig", None)
                body = json.dumps(tmp, ensure_ascii=False).encode('utf-8')
                calc = hmac.new(SECRET_HMAC.encode('utf-8'), body, hashlib.sha256).hexdigest()
                if calc != sig:
                    log_json("warning", "Invalid HMAC signature on internal file. Ignoring.", log_context)
                    return
        except Exception:
            pass

    except json.JSONDecodeError:
        log_json("warning", "Received a message with a non-JSON caption. Ignoring.", log_context)
        return

    # Deduplicate by channel message id (and normal messages by chat+msg id)
    try:
        if redis_client:
            dedup_key = f"dedup:{message.chat_id}:{message.message_id}"
            if redis_client.get(dedup_key):
                log_json("info", "Duplicate message detected. Skipping.", log_context)
                return
            redis_client.setex(dedup_key, 86400, "1")
    except Exception:
        pass

    file: Audio | Document = message.audio or message.document
    file_id = file.file_id
    log_json("info", "Extracted file_id.", {**log_context, "file_id": file_id})

    # Simple global rate limit (~25 copies per second)
    async def enforce_copy_rate_limit():
        try:
            if not redis_client:
                return
            now = int(time.time())
            key = f"rl:copy:{now}"
            cnt = int(redis_client.incr(key))
            if cnt == 1:
                redis_client.expire(key, 1)
            if cnt > int(os.getenv("COPY_RL_PER_SEC", "25")):
                await asyncio.sleep(0.6)
        except Exception:
            pass

    try:
        await enforce_copy_rate_limit()
        if message.audio is not None:
            await context.bot.send_audio(
                chat_id=user_chat_id,
                audio=file_id,
                title=track_info.get("title"),
                performer=track_info.get("artist"),
                write_timeout=180
            )
        else:
            await context.bot.send_document(
                chat_id=user_chat_id,
                document=file_id,
                caption=f"{track_info.get('title') or 'N/A'} - {track_info.get('artist') or 'N/A'}",
                write_timeout=180
            )
        log_json("info", "Successfully sent file to user.", log_context)

        # Optional archive to channel (re-using same file_id)
        try:
            # Mirror to archive channel(s) only if the source is not already that channel
            targets = [ARCHIVE_CHANNEL_ID] if ARCHIVE_CHANNEL_ID else []
            if ARCHIVE_CHANNEL_IDS:
                targets = ARCHIVE_CHANNEL_IDS
            for target in targets:
                if not target:
                    continue
                try:
                    if str(message.chat_id) == str(target) or (str(target).lstrip('-').isdigit() and str(message.chat_id) == str(int(target))):
                        continue
                except Exception:
                    pass
                dest = int(target) if str(target).lstrip('-').isdigit() else str(target)
                try:
                    if message.audio is not None:
                        await context.bot.send_audio(
                            chat_id=dest,
                            audio=file_id,
                            title=track_info.get("title"),
                            performer=track_info.get("artist"),
                            write_timeout=180
                        )
                    else:
                        await context.bot.send_document(
                            chat_id=dest,
                            document=file_id,
                            caption=f"{track_info.get('title') or 'N/A'} - {track_info.get('artist') or 'N/A'}",
                            write_timeout=180
                        )
                    log_json("info", "Archived file to channel.", {**log_context, "archive_channel": str(target)})
                except Exception as e:
                    log_json("warning", "Failed to mirror to archive channel.", {**log_context, "archive_channel": str(target), "error": str(e)})
        except Exception as e:
            log_json("warning", "Failed to archive file to channel.", {**log_context, "error": str(e)})
    except Exception as e:
        log_json("error", "Failed to send file to user.", {**log_context, "error": str(e)})
        await context.bot.send_message(
            chat_id=user_chat_id, 
            text="متاسفانه در ارسال فایل خطایی رخ داد. لطفا دوباره تلاش کنید."
        )
        return

    if redis_client:
        try:
            # Prefer spotify_id; else build a fallback key from title+artist
            if spotify_id:
                redis_key = f"music_archive:{spotify_id}"
            else:
                title = (track_info.get("title") or '').strip().lower()
                artist = (track_info.get("artist") or '').strip().lower()
                if title or artist:
                    redis_key = f"music_archive_guess:{title}|{artist}"
                else:
                    redis_key = None
            if redis_key:
                redis_payload = {"file_id": file_id, **track_info}
                redis_client.set(redis_key, json.dumps(redis_payload))
                log_json("info", "Successfully cached metadata in Redis.", {**log_context, "redis_key": redis_key})
        except Exception as e:
            log_json("error", "Failed to cache metadata in Redis.", {**log_context, "error": str(e)})

    # Persist archive in SQL DB for future fast lookups
    try:
        db = SessionLocal()
        if spotify_id:
            row = db.query(Track).filter(Track.spotify_id == spotify_id).one_or_none()
            if row:
                row.telegram_file_id = file_id
                row.title = track_info.get("title") or row.title
                row.artist = track_info.get("artist") or row.artist
                row.album = track_info.get("album") or row.album
            else:
                row = Track(
                    spotify_id=spotify_id,
                    title=track_info.get("title") or "N/A",
                    artist=track_info.get("artist") or "N/A",
                    album=track_info.get("album"),
                    telegram_file_id=file_id,
                )
                db.add(row)
            db.commit()
            log_json("info", "Archived track in DB.", {**log_context, "db_table": "tracks"})
        elif collection_id and collection_type:
            item = CollectionItem(
                collection_type=str(collection_type),
                collection_id=str(collection_id),
                title=track_info.get("title") or "N/A",
                artist=track_info.get("artist"),
                telegram_file_id=file_id,
            )
            db.add(item)
            db.commit()
            log_json("info", "Archived collection item in DB.", {**log_context, "db_table": "collection_items"})
    except Exception as e:
        log_json("warning", "Failed to persist archive in DB.", {**log_context, "error": str(e)})
    finally:
        try:
            db.close()
        except Exception:
            pass

# --- Main Application Setup ---

def main():
    """Starts the polling service."""
    if not TELEGRAM_BOT_TOKEN:
        log_json("error", "TELEGRAM_BOT_TOKEN not set. Poller cannot start.", {"service": "poller"})
        return

    # Ensure DB tables exist
    try:
        init_db()
    except Exception as e:
        log_json("warning", "Failed to initialize DB on poller start.", {"service": "poller", "error": str(e)})

    log_json("info", "Starting Poller service...", {"service": "poller"})
    application = Application.builder().token(TELEGRAM_BOT_TOKEN).build()

    # Handle private/group/supergroup messages containing audio/doc
    application.add_handler(MessageHandler((filters.AUDIO | filters.Document.ALL) & ~filters.ChatType.CHANNEL, handle_internal_file), group=1)
    # Handle channel posts from the archive channel (bot must be admin there)
    application.add_handler(MessageHandler((filters.AUDIO | filters.Document.ALL) & filters.ChatType.CHANNEL, handle_internal_file), group=1)
    application.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_text_message), group=2)

    log_json("info", "All handlers registered. Starting polling...", {"service": "poller"})
    # Reduce network churn and noisy getUpdates spam
    application.run_polling(poll_interval=1.0, timeout=30, drop_pending_updates=True)

if __name__ == "__main__":
    main()

