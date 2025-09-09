#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Music Bot Server - Main Application (Info + Download)

Implements:
- Track/Album/Playlist flows
- DB/Redis archive via file_id
- Spotify pre-check for albums + fallback link
- Persian user messages (fixed UTF-8 strings)
"""

import asyncio
import logging
import os
import random
import json
import re
import uuid
from typing import Dict, List, Optional

import redis
import httpx
import requests
import uvicorn
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from telegram import Bot, Message
from telegram.request import HTTPXRequest
from rapidfuzz import fuzz
from translit import persian_to_finglish

# Use robust transliteration everywhere legacy code calls fa_to_finglish
fa_to_finglish = persian_to_finglish
from translit import persian_to_finglish

# Optional Spotify
try:
    import spotipy
    from spotipy.oauth2 import SpotifyClientCredentials
    SPOTIFY_AVAILABLE = True
except Exception:
    SPOTIFY_AVAILABLE = False

# Local modules
from database import SessionLocal, init_db
from models import Track, CollectionItem

# --------------------------------------
# Bootstrap
# --------------------------------------
load_dotenv()
try:
    init_db()
except Exception:
    pass

logging.basicConfig(level=logging.INFO, format='%(message)s')
logger = logging.getLogger(__name__)

def log_json(level: str, message: str, extra: Optional[Dict] = None):
    data = {"level": level, "service": "main_app", "message": message, **(extra or {})}
    s = json.dumps(data, ensure_ascii=False)
    if level.lower() == "error":
        logger.error(s)
    elif level.lower() == "warning":
        logger.warning(s)
    else:
        logger.info(s)

# Redis
REDIS_URL = os.getenv("REDIS_URL", "redis://localhost:6379/0")
redis_client: Optional[redis.Redis] = None
try:
    redis_client = redis.from_url(REDIS_URL, decode_responses=True)
    redis_client.ping()
    log_json("info", "Connected to Redis")
except Exception as e:
    log_json("warning", "Redis not available", {"error": str(e)})

# Proxies
PROXY_LIST = [p.strip() for p in os.getenv("PROXY_LIST", "").split(',') if p.strip()]

def get_random_proxy():
    return random.choice(PROXY_LIST) if PROXY_LIST else None

async def get_bot_with_proxy() -> Bot:
    token = os.getenv("TELEGRAM_BOT_TOKEN")
    proxy = get_random_proxy()
    if proxy:
        http_client = httpx.AsyncClient(proxies=proxy)
        req = HTTPXRequest(http_client=http_client)
        return Bot(token=token, request=req)
    return Bot(token=token)

# --------------------------------------
# Download API client
# --------------------------------------
class DownloadBotAPI:
    def __init__(self, base_url: str):
        self.base_url = base_url
        self.session = requests.Session()

    def send_new_download_request(self, chat_id: int, track_info: dict, spotify_track_id: Optional[str], status_message_id: int, trace_id: str, mode: str) -> dict:
        payload = {
            "chat_id": chat_id,
            "track_info": track_info,
            "spotify_track_id": spotify_track_id,
            "status_message_id": status_message_id,
            "trace_id": trace_id,
            "mode": mode,
        }
        try:
            r = self.session.post(f"{self.base_url}/download-new", json=payload, timeout=10)
            r.raise_for_status()
            return r.json()
        except Exception as e:
            log_json("error", "Download dispatch failed", {"error": str(e), "mode": mode, "trace_id": trace_id})
            return {"status": "error", "message": str(e)}

app = FastAPI(title="Music Bot API", version="13.0.0")
download_bot_api = DownloadBotAPI(os.getenv("DOWNLOAD_BOT_URL", "http://localhost:8003"))

# --------------------------------------
# Models
# --------------------------------------
class MusicRequestPayload(BaseModel):
    chat_id: int
    user_input: str
    tool_calls: List[Dict]
    trace_id: Optional[str] = None

# --------------------------------------
# Health
# --------------------------------------
@app.get("/health")
async def health():
    ok = True
    services = {"redis": False, "download_bot": False}
    try:
        if redis_client:
            redis_client.ping(); services["redis"] = True
    except Exception:
        ok = False
    try:
        r = requests.get(os.getenv("DOWNLOAD_BOT_URL", "http://localhost:8003") + "/health", timeout=2)
        services["download_bot"] = r.status_code == 200
    except Exception:
        ok = False
    return {"status": "healthy" if all(services.values()) else "degraded", "services": services}

# --------------------------------------
# Entry endpoint
# --------------------------------------
@app.post("/process-music-request")
async def handle_music_request(request: MusicRequestPayload):
    args = request.tool_calls[0].get("arguments", {}) if request.tool_calls else {}
    chat_id = request.chat_id
    user_query = args.get("query", "")
    mode = args.get("mode", "track")
    artist_arg = args.get("artist", "")

    mode_aliases = {
        "single": "track",
        "single_track": "track",
        "track_single": "track",
        "artist-top": "artist_top",
        "artistTop": "artist_top",
        "top": "artist_top",
    }
    orig_mode = mode
    mode = mode_aliases.get(mode, mode)

    trace_id = request.trace_id or str(uuid.uuid4())
    ctx = {"trace_id": trace_id, "chat_id": chat_id, "query": user_query, "mode": mode, "orig_mode": orig_mode}
    log_json("info", "Processing request", ctx)

    try:
        if mode == "track":
            return await handle_track_request(chat_id, user_query, artist_arg, ctx)
        elif mode in ["album", "playlist"]:
            return await handle_collection_request(chat_id, user_query, mode, ctx)
        elif mode == "artist_top":
            return await handle_artist_top_request(chat_id, user_query, ctx)
        else:
            await send_telegram_message(chat_id, f"حالت '{mode}' پشتیبانی نمی‌شود.", ctx)
            return {"status": "invalid_mode"}
    except Exception as e:
        log_json("error", "Unhandled error", {**ctx, "error": str(e)})
        await send_telegram_message(chat_id, "خطای داخلی هنگام پردازش درخواست رخ داد.", ctx)
        raise HTTPException(status_code=500, detail=str(e))

# --------------------------------------
# Track flow
# --------------------------------------
async def handle_track_request(chat_id: int, query: str, artist: str, ctx: dict):
    processed_query = fa_to_finglish(query)
    tracks_found = await search_comprehensive_music(processed_query, artist, query, ctx)
    if not tracks_found:
        await send_telegram_message(chat_id, "متأسفانه آهنگی با این مشخصات پیدا نشد.", ctx)
        return {"status": "no_results"}

    track = tracks_found[0]
    spotify_track_id = track.get("spotify_id")
    ctx["spotify_id"] = spotify_track_id

    # DB first
    if spotify_track_id:
        try:
            db = SessionLocal()
            row = db.query(Track).filter(Track.spotify_id == spotify_track_id).one_or_none()
            if row and row.telegram_file_id:
                await send_cached_audio(chat_id, track, row.telegram_file_id, ctx)
                await send_telegram_message(chat_id, f"اگه موزیکی که برات فرستادیم اونی که میخواستی نبود، این لینک Spotify رو امتحان کن:\nhttps://open.spotify.com/track/{spotify_track_id}", ctx)
                return {"status": "success", "delivery_method": "db_file_id"}
        except Exception as e:
            log_json("warning", "DB lookup failed", {**ctx, "error": str(e)})
        finally:
            try:
                db.close()
            except Exception:
                pass

    # Redis
    if redis_client and spotify_track_id:
        try:
            cached = redis_client.get(f"music_archive:{spotify_track_id}")
            if cached:
                data = json.loads(cached)
                fid = data.get("file_id")
                if fid:
                    await send_cached_audio(chat_id, track, fid, ctx)
                    await send_telegram_message(chat_id, f"اگه موزیکی که برات فرستادیم اونی که میخواستی نبود، این لینک Spotify رو امتحان کن:\nhttps://open.spotify.com/track/{spotify_track_id}", ctx)
                    return {"status": "success", "delivery_method": "redis_file_id"}
        except Exception as e:
            log_json("warning", "Redis lookup failed", {**ctx, "error": str(e)})

    # Delegate
    status_message = await send_track_info_to_telegram(chat_id, track, ctx)
    if not status_message:
        raise HTTPException(status_code=500, detail="Failed to send status message")

    if spotify_track_id:
        await send_telegram_message(chat_id, f"اگه موزیکی که برات فرستادیم اونی که میخواستی نبود، این لینک Spotify رو امتحان کن:\nhttps://open.spotify.com/track/{spotify_track_id}", ctx)

    resp = download_bot_api.send_new_download_request(chat_id, track, spotify_track_id, status_message.message_id, ctx['trace_id'], 'track')
    if resp.get("status") == "accepted":
        return {"status": "success", "delivery_method": "delegated_track"}
    await send_telegram_message(chat_id, "سامانه دانلود در دسترس نیست.", ctx)
    return {"status": "delegation_failed"}

# --------------------------------------
# Artist Top flow
# --------------------------------------
async def handle_artist_top_request(chat_id: int, artist_query: str, ctx: dict):
    if not SPOTIFY_AVAILABLE:
        await send_telegram_message(chat_id, "این قابلیت به اسپاتیفای نیاز دارد.", ctx)
        return {"status": "no_results"}
    try:
        cid, csec = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
        if not cid or not csec:
            await send_telegram_message(chat_id, "اعتبارنامه‌های اسپاتیفای تنظیم نشده است.", ctx)
            return {"status": "no_results"}
        sp = spotipy.Spotify(client_credentials_manager=SpotifyClientCredentials(client_id=cid, client_secret=csec))
        ares = sp.search(q=fa_to_finglish(artist_query), type='artist', limit=1, market='US')
        artists = ares.get('artists', {}).get('items', [])
        if not artists:
            await send_telegram_message(chat_id, "هنرمند یافت نشد.", ctx)
            return {"status": "no_results"}
        artist_id = artists[0]['id']
        name = artists[0]['name']
        tops = sp.artist_top_tracks(artist_id, market='US').get('tracks', [])
        if not tops:
            await send_telegram_message(chat_id, f"ترک محبوبی برای '{name}' یافت نشد.", ctx)
            return {"status": "no_results"}
        pick = tops[0]
        track = {
            'title': pick['name'],
            'artist': ', '.join(a['name'] for a in pick.get('artists', []) or []),
            'album': pick.get('album', {}).get('name'),
            'image_url': (pick.get('album', {}).get('images') or [{}])[0].get('url'),
            'query': f"{pick['name']} {name}",
            'source': 'spotify',
            'spotify_id': pick.get('id'),
        }
        ctx['spotify_id'] = track.get('spotify_id')
        # DB shortcut
        if track['spotify_id']:
            try:
                db = SessionLocal()
                row = db.query(Track).filter(Track.spotify_id == track['spotify_id']).one_or_none()
                if row and row.telegram_file_id:
                    await send_cached_audio(chat_id, track, row.telegram_file_id, ctx)
                    await send_telegram_message(chat_id, f"برای حمایت از هنرمند، لینک اسپاتیفای:\nhttps://open.spotify.com/track/{track['spotify_id']}", ctx)
                    return {"status": "success", "delivery_method": "db_file_id"}
            except Exception as e:
                log_json('warning', 'DB lookup failed', {**ctx, 'error': str(e)})
            finally:
                try: db.close()
                except Exception: pass

        status_message = await send_track_info_to_telegram(chat_id, track, ctx)
        if not status_message:
            raise HTTPException(status_code=500, detail="Failed to send status message")
        if track['spotify_id']:
            await send_telegram_message(chat_id, f"برای حمایت از هنرمند، لینک اسپاتیفای:\nhttps://open.spotify.com/track/{track['spotify_id']}", ctx)
        resp = download_bot_api.send_new_download_request(chat_id, track, track['spotify_id'], status_message.message_id, ctx['trace_id'], 'track')
        if resp.get('status') == 'accepted':
            return {"status": "success", "delivery_method": "delegated_track"}
        await send_telegram_message(chat_id, "ثبت در صف دانلود ناموفق بود.", ctx)
        return {"status": "delegation_failed"}
    except Exception as e:
        log_json('error', 'Artist top flow error', {**ctx, 'error': str(e)})
        await send_telegram_message(chat_id, "خطا در پردازش هنرمند.", ctx)
        return {"status": "error"}

# --------------------------------------
# Album/Playlist flow
# --------------------------------------
async def handle_collection_request(chat_id: int, query: str, mode: str, ctx: dict):
    bot = await get_bot_with_proxy()
    track_info = {"title": query, "artist": "N/A", "album": query, "image_url": None, "query": query, "source": "direct_request"}

    # Album: Spotify pre-check + cover + fallback + DB file_id shortcut
    if mode == 'album' and SPOTIFY_AVAILABLE:
        try:
            cid, csec = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
            if cid and csec:
                sp = spotipy.Spotify(client_credentials_manager=SpotifyClientCredentials(client_id=cid, client_secret=csec))
                # Apply Persian→Finglish for album lookup while keeping original query for UI
                res = sp.search(q=fa_to_finglish(query), type='album', limit=1, market='US')
                items = res.get('albums', {}).get('items', [])
                if items:
                    album = items[0]
                    album_id = album['id']
                    album_name = album['name']
                    cover = album['images'][0]['url'] if album.get('images') else None
                    track_info['spotify_album_id'] = album_id
                    track_info['album'] = album_name
                    ctx['spotify_album_id'] = album_id
                    cap = f"جزئیات آلبوم:\n**{album_name}**"
                    if cover:
                        await bot.send_photo(chat_id=int(chat_id), photo=cover, caption=cap, parse_mode='Markdown')
                    else:
                        await bot.send_message(chat_id=int(chat_id), text=cap, parse_mode='Markdown')
                    await bot.send_message(chat_id=int(chat_id), text=f"برای حمایت از هنرمند، لینک اسپاتیفای آلبوم:\nhttps://open.spotify.com/album/{album_id}")
                    # DB shortcut
                    try:
                        db = SessionLocal()
                        rows = db.query(CollectionItem).filter(CollectionItem.collection_type == 'album', CollectionItem.collection_id == album_id).all()
                        if rows:
                            for r in rows:
                                try:
                                    await bot.send_audio(chat_id=int(chat_id), audio=r.telegram_file_id, title=r.title, performer=r.artist, write_timeout=180)
                                except Exception as e:
                                    log_json('warning', 'Failed sending archived album item', {**ctx, 'error': str(e)})
                            await bot.send_message(chat_id=int(chat_id), text="ارسال آلبوم از آرشیو کامل شد.")
                            return {"status": "success", "delivery_method": "db_album_file_ids"}
                    except Exception as e:
                        log_json('warning', 'DB album lookup failed', {**ctx, 'error': str(e)})
                    finally:
                        try: db.close()
                        except Exception: pass

                    # Redis fallback: if many tracks cached by file_id, send them now and delegate rest
                    try:
                        if redis_client:
                            tr_ids = []
                            tp = sp.album_tracks(album_id, limit=50, offset=0)
                            while True:
                                for it in tp.get('items', []):
                                    if it.get('id'):
                                        tr_ids.append(it['id'])
                                if not tp.get('next'):
                                    break
                                tp = sp.album_tracks(album_id, limit=50, offset=len(tr_ids))

                            found = []
                            for tid in tr_ids:
                                cache = redis_client.get(f"music_archive:{tid}")
                                if not cache:
                                    continue
                                try:
                                    obj = json.loads(cache)
                                    fid = obj.get('file_id')
                                    t = obj.get('title') or 'N/A'
                                    a = obj.get('artist') or 'N/A'
                                    if fid:
                                        found.append((fid, t, a))
                                except Exception:
                                    continue

                            if found and (len(found) >= max(1, int(0.6 * max(1, len(tr_ids))))):
                                for fid, t, a in found:
                                    try:
                                        await bot.send_audio(chat_id=int(chat_id), audio=fid, title=t, performer=a, write_timeout=180)
                                    except Exception as e:
                                        log_json('warning', 'Failed sending redis album item', {**ctx, 'error': str(e)})
                                await bot.send_message(chat_id=int(chat_id), text="برخی قطعات از کش ارسال شد؛ بقیه در حال پردازش هستند.")
                    except Exception as e:
                        log_json('warning', 'Redis album fallback failed', {**ctx, 'error': str(e)})
        except Exception as e:
            log_json('warning', 'Spotify album pre-check failed', {**ctx, 'error': str(e)})

    # Status and delegate
    caption = f"در حال آماده‌سازی {('آلبوم' if mode=='album' else 'پلی‌لیست')} '{query}'..."
    status_message = await bot.send_message(chat_id=int(chat_id), text=caption, parse_mode='Markdown')
    if not status_message:
        raise HTTPException(status_code=500, detail=f"Failed to send initial status message for {mode}.")

    # Best-effort enrichment (album id) if not set
    if mode == 'album' and SPOTIFY_AVAILABLE and 'spotify_album_id' not in track_info:
        try:
            cid, csec = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
            if cid and csec:
                sp = spotipy.Spotify(client_credentials_manager=SpotifyClientCredentials(client_id=cid, client_secret=csec))
                res = sp.search(q=fa_to_finglish(query), type='album', limit=1, market='US')
                items = res.get('albums', {}).get('items', [])
                if items:
                    track_info['spotify_album_id'] = items[0]['id']
        except Exception as e:
            log_json('warning', 'Album id enrichment failed', {**ctx, 'error': str(e)})

    resp = download_bot_api.send_new_download_request(chat_id, track_info, None, status_message.message_id, ctx['trace_id'], mode)
    if resp.get("status") == "accepted":
        return {"status": "success", "delivery_method": f"delegated_{mode}"}
    await send_telegram_message(chat_id, "ثبت در صف دانلود ناموفق بود.", ctx)
    return {"status": "delegation_failed"}

# --------------------------------------
# Helpers
# --------------------------------------

def to_finglish(text: str) -> str:
    try:
        if not any('\u0600' <= ch <= '\u06FF' for ch in (text or "")):
            return text
    except Exception:
        return text
    normalized = re.sub(r'[\u064B-\u0652]', '', text or '')
    mapping = {
        'ا': 'a', 'آ': 'a', 'ب': 'b', 'پ': 'p', 'ت': 't', 'ث': 's', 'ج': 'j', 'چ': 'ch',
        'ح': 'h', 'خ': 'kh', 'د': 'd', 'ذ': 'z', 'ر': 'r', 'ز': 'z', 'ژ': 'zh', 'س': 's',
        'ش': 'sh', 'ص': 's', 'ض': 'z', 'ط': 't', 'ظ': 'z', 'ع': '', 'غ': 'gh', 'ف': 'f',
        'ق': 'gh', 'ک': 'k', 'گ': 'g', 'ل': 'l', 'م': 'm', 'ن': 'n', 'و': 'v', 'ه': 'h', 'ی': 'i',
    }
    words = normalized.split()
    out = []
    for w in words:
        if w.startswith('و') and len(w) > 1:
            t = 'v' + ''.join(mapping.get(ch, ch) for ch in w[1:])
        else:
            t = ''.join(mapping.get(ch, ch) for ch in w)
        out.append(t)
    return ' '.join(out)

def fa_to_finglish(text: str) -> str:
    """High-quality Persian→Finglish transliteration for search.
    - Normalizes Arabic/Persian variants (ی/ي، ک/ك، ه/ة/ۀ ...)
    - Removes diacritics/tatweel/ZWNJ
    - Maps letters to common Latin equivalents (ch/kh/gh/sh/zh)
    - Converts Persian digits
    - Heuristic: 'و' → 'o' at word start/after vowel, else 'v'
    """
    if not text:
        return text
    try:
        if not any('\u0600' <= ch <= '\u06FF' for ch in text):
            return text
    except Exception:
        return text

    # Normalize variants
    norm_map = {
        'ي': 'ی', 'ك': 'ک', 'أ': 'ا', 'إ': 'ا', 'ٱ': 'ا', 'ؤ': 'و', 'ئ': 'ی',
        'ة': 'ه', 'ۀ': 'ه', 'آ': 'آ', 'ـ': '',
    }
    s = ''.join(norm_map.get(ch, ch) for ch in text)
    # Remove diacritics, tatweel, ZWJ/ZWNJ
    s = re.sub(r'[\u064B-\u065F\u0670\u06D6-\u06ED\u0640\u200C\u200D]', '', s)
    # Persian digits → Latin
    s = s.translate(str.maketrans('۰۱۲۳۴۵۶۷۸۹', '0123456789'))

    base = {
        'ا': 'a', 'آ': 'aa', 'ب': 'b', 'پ': 'p', 'ت': 't', 'ث': 's', 'ج': 'j', 'چ': 'ch',
        'ح': 'h', 'خ': 'kh', 'د': 'd', 'ذ': 'z', 'ر': 'r', 'ز': 'z', 'ژ': 'zh', 'س': 's',
        'ش': 'sh', 'ص': 's', 'ض': 'z', 'ط': 't', 'ظ': 'z', 'ع': 'a', 'غ': 'gh', 'ف': 'f',
        'ق': 'gh', 'ک': 'k', 'گ': 'g', 'ل': 'l', 'م': 'm', 'ن': 'n', 'ه': 'h', 'ی': 'i',
        'ء': '', '،': ',', '؛': ';', '؟': '?',
    }
    vowels = set('aeiou')
    out_words = []
    for word in re.split(r'\s+', s.strip()):
        if not word:
            continue
        latin = []
        for i, ch in enumerate(word):
            if ch == 'و':
                prev_vowel = (latin[-1][-1] in vowels) if latin else False
                latin.append('o' if (i == 0 or prev_vowel) else 'v')
            else:
                latin.append(base.get(ch, ch))
        out_words.append(''.join(latin))
    return re.sub(r'\s+', ' ', ' '.join(out_words)).strip().lower()

async def send_cached_audio(chat_id: int, track: dict, file_id: str, ctx: dict):
    bot = await get_bot_with_proxy()
    await bot.send_message(chat_id=chat_id, text="از آرشیو یافت شد. در حال ارسال...", parse_mode='Markdown')
    caption = f"عنوان: **{track.get('title', 'N/A')}**\nآرتیست: **{track.get('artist', 'N/A')}**"
    await bot.send_audio(chat_id=chat_id, audio=file_id, title=track.get('title'), performer=track.get('artist'), caption=caption, parse_mode='Markdown', write_timeout=120)

async def send_track_info_to_telegram(chat_id: int, track: dict, ctx: dict) -> Optional[Message]:
    try:
        bot = await get_bot_with_proxy()
        caption = f"""
عنوان: **{track.get('title', 'N/A')}**
آرتیست: **{track.get('artist', 'N/A')}**
آلبوم: **{track.get('album', 'N/A')}**

در حال آماده‌سازی فایل دانلود..."""
        image_url = track.get("image_url")
        if image_url:
            return await bot.send_photo(chat_id=int(chat_id), photo=image_url, caption=caption, parse_mode='Markdown')
        else:
            return await bot.send_message(chat_id=int(chat_id), text=caption, parse_mode='Markdown')
    except Exception as e:
        log_json("error", "Error sending track info", {**ctx, "error": str(e)})
        return None

# --- Override: Robust Artist Top flow with better transliteration + fallbacks ---
async def _handle_artist_top_request_better(chat_id: int, artist_query: str, ctx: dict):
    if not SPOTIFY_AVAILABLE:
        await send_telegram_message(chat_id, "Spotify not available.", ctx)
        return {"status": "no_results"}
    try:
        cid, csec = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
        if not cid or not csec:
            await send_telegram_message(chat_id, "Spotify credentials missing.", ctx)
            return {"status": "no_results"}
        sp = spotipy.Spotify(client_credentials_manager=SpotifyClientCredentials(client_id=cid, client_secret=csec))

        # 1) Find artist with transliteration + original, prefer US market
        q_variants = [persian_to_finglish(artist_query), artist_query]
        artist = None
        for q in q_variants:
            try:
                ares = sp.search(q=q, type='artist', limit=1, market='US')
                items = ares.get('artists', {}).get('items', [])
                if items:
                    artist = items[0]
                    break
            except Exception:
                continue
        if not artist:
            await send_telegram_message(chat_id, "No artist found.", ctx)
            return {"status": "no_results"}

        artist_id = artist['id']
        name = artist.get('name') or persian_to_finglish(artist_query)

        # 2) Get top tracks with multiple market fallbacks
        markets = ['US', 'GB', 'DE', 'SE', 'AE', 'TR']
        tops = []
        for m in markets:
            try:
                tops = sp.artist_top_tracks(artist_id, market=m).get('tracks', [])
                if tops:
                    break
            except Exception:
                continue
        # 3) Fallback: search a popular track by artist name
        if not tops:
            try:
                sres = sp.search(q=f"artist:{name}", type='track', limit=1, market='US')
                tops = sres.get('tracks', {}).get('items', [])
            except Exception:
                pass
        if not tops:
            await send_telegram_message(chat_id, f"No top track found for '{name}'.", ctx)
            return {"status": "no_results"}

        pick = tops[0]
        track = {
            'title': pick['name'],
            'artist': ', '.join(a['name'] for a in pick.get('artists', []) or []),
            'album': (pick.get('album') or {}).get('name'),
            'image_url': ((pick.get('album') or {}).get('images') or [{}])[0].get('url'),
            'query': f"{pick['name']} {name}",
            'source': 'spotify',
            'spotify_id': pick.get('id'),
        }
        ctx['spotify_id'] = track.get('spotify_id')

        # DB shortcut
        if track['spotify_id']:
            try:
                db = SessionLocal()
                row = db.query(Track).filter(Track.spotify_id == track['spotify_id']).one_or_none()
                if row and row.telegram_file_id:
                    await send_cached_audio(chat_id, track, row.telegram_file_id, ctx)
                    await send_telegram_message(chat_id, f"https://open.spotify.com/track/{track['spotify_id']}", ctx)
                    return {"status": "success", "delivery_method": "db_file_id"}
            except Exception as e:
                log_json('warning', 'DB lookup failed', {**ctx, 'error': str(e)})
            finally:
                try:
                    db.close()
                except Exception:
                    pass

        status_message = await send_track_info_to_telegram(chat_id, track, ctx)
        if not status_message:
            raise HTTPException(status_code=500, detail="Failed to send status message")
        if track['spotify_id']:
            await send_telegram_message(chat_id, f"https://open.spotify.com/track/{track['spotify_id']}", ctx)
        resp = download_bot_api.send_new_download_request(chat_id, track, track['spotify_id'], status_message.message_id, ctx['trace_id'], 'track')
        if resp.get('status') == 'accepted':
            return {"status": "success", "delivery_method": "delegated_track"}
        await send_telegram_message(chat_id, "Delegation failed.", ctx)
        return {"status": "delegation_failed"}
    except Exception as e:
        log_json('error', 'Artist top flow error', {**ctx, 'error': str(e)})
        await send_telegram_message(chat_id, "Error processing artist.", ctx)
        return {"status": "error"}

# Rebind the handler symbol so router uses the improved version
handle_artist_top_request = _handle_artist_top_request_better

async def send_telegram_message(chat_id: int, message: str, ctx: dict):
    try:
        bot = await get_bot_with_proxy()
        await bot.send_message(chat_id=int(chat_id), text=message)
    except Exception as e:
        log_json("error", "Error sending message", {**ctx, "error": str(e)})

# Spotify search
async def search_comprehensive_music(query: str, artist: str, original_query: str, ctx: dict):
    if not SPOTIFY_AVAILABLE:
        return []
    try:
        cid, csec = os.getenv("SPOTIFY_CLIENT_ID"), os.getenv("SPOTIFY_CLIENT_SECRET")
        if not cid or not csec:
            return []
        sp = spotipy.Spotify(client_credentials_manager=SpotifyClientCredentials(client_id=cid, client_secret=csec))
        search_terms = list(dict.fromkeys(filter(None, [original_query, query, f"{query} {artist}".strip()])))
        all_items, seen = [], set()
        for term in search_terms:
            try:
                res = sp.search(q=term, type='track', limit=10, market='US')
                for item in res.get('tracks', {}).get('items', []):
                    if item['id'] not in seen:
                        all_items.append(item); seen.add(item['id'])
            except Exception as e:
                log_json('warning', 'Spotify search term failed', {**ctx, 'term': term, 'error': str(e)})
        if not all_items:
            return []
        best, best_score = None, 0
        mql = query.lower()
        for it in all_items:
            title = it['name']
            artist_name = ", ".join(a['name'] for a in it['artists'])
            score = fuzz.WRatio(mql, f"{title} {artist_name}".lower())
            if score > best_score:
                best_score = score
                best = {
                    'title': title,
                    'artist': artist_name,
                    'album': it['album']['name'],
                    'image_url': it['album']['images'][0]['url'] if it['album']['images'] else None,
                    'query': f"{title} {artist_name}",
                    'source': 'spotify',
                    'spotify_id': it['id'],
                }
        if best and best_score >= 60:
            log_json('info', 'Spotify match', {**ctx, 'score': best_score, 'title': best['title']})
            return [best]
        return []
    except Exception as e:
        log_json('error', 'Spotify search error', {**ctx, 'error': str(e)})
        return []

# --------------------------------------
if __name__ == "__main__":
    uvicorn.run(app, host="0.0.0.0", port=8000)

# Ensure all references use the robust transliterator at runtime
fa_to_finglish = persian_to_finglish


