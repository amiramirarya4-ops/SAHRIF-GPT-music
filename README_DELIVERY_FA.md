# مستند تحویل پروژه (نسخه تولیدی)

این سند، توضیح ساده و کامل از معماری، نحوه اجرا، مقیاس‌پذیری، آرشیو، و عیب‌یابی سیستم موسیقی است. هدف: تحویل حرفه‌ای، سریع و پایدار برای هزاران کاربر.

## معماری کلی
- Poller (ربات تلگرام):
  - پیام‌های JSON کاربر را به API اصلی می‌فرستد (با trace_id).
  - پیام‌های داخلی (فایل‌های DM از Worker) را دریافت می‌کند، فایل را برای کاربر ارسال و سپس به کانال‌های آرشیو mirror می‌کند.
  - Dedup + Rate‑limit برای پایداری.
- API اصلی (final_music_bot):
  - تشخیص مود: track/album/playlist.
  - مصرف آرشیو (DB/Redis) قبل از دانلود.
  - در صورت نیاز تسک را به Dispatcher می‌فرستد.
- Dispatcher (download_bot_system):
  - شاردینگ وظایف با Consistent Hash روی صف‌های q_worker_1..q_worker_5.
- Worker (tasks):
  - Track/Album: دانلود با Majid API → ارسال مستقیم به کاربر + ذخیره file_id در DB/Redis + mirror به کانال مناسب.
  - Playlist: دریافت از @melobot → ارسال فایل به ربات ما (DM) با JSON → Poller تحویل به کاربر + mirror به کانال‌ها.
- آرشیو: Redis (کش سریع file_id) + DB (tracks/collection_items) + کانال‌های تلگرام.

## جریان‌های ساده
- Single Track (Majid‑only):
  1) API: ابتدا DB/Redis چک. اگر بود → مستقیم با file_id ارسال.
  2) اگر نبود: Worker با Majid لینک دانلود می‌گیرد → `sendAudio(url)` به کاربر.
  3) Worker: file_id را در DB/Redis ذخیره می‌کند و به کانال «سینگل» mirror می‌کند.

- Album (Majid‑only):
  1) API: اطلاعات آلبوم از Spotify؛ اگر در DB موجود بود → مستقیم با file_id برای هر ترک.
  2) اگر DB نبود، از Redis fallback: اگر اکثر ترک‌ها در Redis موجود بود، همان‌ها ارسال و باقی دانلود.
  3) Worker: ترک‌ها را موازی کنترل‌شده از Majid می‌فرستد؛ هر ترک در DB/Redis ذخیره و به کانال «آلبوم» mirror می‌شود.

- Playlist (Melobot):
  1) Worker با Telethon از @melobot فایل‌ها را می‌گیرد و به ربات ما (DM) با کپشن JSON می‌فرستد.
  2) Poller همان لحظه فایل را برای کاربر ارسال و سپس به کانال(ها) آرشیو mirror می‌کند.

## آرشیو (مصرف و تولید)
- تولید:
  - Track/Album: Worker بعد از ارسال به کاربر، file_id را در DB/Redis ثبت می‌کند و به کانال مناسب mirror می‌کند.
  - Playlist: Worker → DM به ربات؛ Poller برای کاربر ارسال و mirror به کانال‌ها.
- مصرف:
  - Track: API ابتدا DB، سپس Redis؛ اگر موجود بود، فوری با file_id.
  - Album: ابتدا DB (collection_items)؛ سپس Redis fallback (اگر اکثریت ترک‌ها موجود باشند)؛ در غیر این صورت دانلود.

## پیکربندی (env)
- ضروری:
  - `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`
  - `REDIS_URL` (تولید: redis://redis:6379/0)
  - `DATABASE_URL` (تولید: postgresql://musicbot:password@db:5432/musicbot)
  - `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`
- Majid:
  - `MAJID_API_TOKENS=token1,token2,...` (فعلاً Round‑Robin)
  - `MAJID_ALBUM_CONCURRENCY=6` (پیشنهادی تولید)
- کانال‌ها:
  - `SINGLE_ARCHIVE_CHANNEL_ID=-100...` (سینگل)
  - `ALBUM_ARCHIVE_CHANNEL_ID=-100...` (آلبوم)
  - `ARCHIVE_CHANNEL_IDS=-100...,-100...` (برای mirror پلی‌لیست/آیتم‌ها)
  - Bot باید ادمین کانال‌ها باشد.
- شاردینگ (اختیاری/تولید):
  - `WORKER_SHARDS=5`, `CELERY_QUEUE_PREFIX=q_worker_`
- Poller:
  - `COPY_RL_PER_SEC=25`
- امنیت (اختیاری):
  - `SECRET_HMAC` برای امضای کپشن JSON (Worker امضا می‌گذارد، Poller validate می‌کند).

## اجرا (Docker)
1) `docker-compose up -d redis db`
2) `.env` را طبق `.env.example` پر کنید.
3) `docker-compose up -d download-bot-api app poller`
4) `docker-compose up -d celery-worker celery-worker-2 celery-worker-3 celery-worker-4 celery-worker-5`

## عملیات روزانه
- Health:
  - API: `GET /health`
  - Dispatcher: `GET /health`
  - Poller: (در نسخه بعدی health جدا اضافه می‌شود)
- لاگ‌ها: ساختار JSON با `trace_id`؛ برای هر درخواست جریان را می‌توانید دنبال کنید.

## مقیاس‌پذیری
- ۵ Worker با سشن تلگرام جدا؛ هرکدام صف مستقل (q_worker_1..5).
- Dispatcher بار را با Consistent Hash بین صف‌ها پخش می‌کند.
- مسیر Majid بار آپلود/دانلود سمت شما را حذف می‌کند؛ تکیه بر `sendAudio(url)` و file_id.
- آرشیو DB/Redis ارسال‌های بعدی را میلی‌ثانیه‌ای می‌کند.

## عیب‌یابی سریع
- «آلبوم دوباره دانلود شد»: بررسی کنید هر سه سرویس روی یک `DATABASE_URL` هستند و DB دسترس‌پذیر است. برای آزمایش سریع از SQLite مشترک استفاده کنید؛ برای تولید Postgres.
- «کانال آرشیو چیزی نمی‌گیرد»: Bot ادمین کانال‌هاست؟ `ARCHIVE_CHANNEL_IDS` درست ست شده؟ در لاگ Poller پیام `Failed to mirror to archive channel` را ببینید؛ خطا را رفع کنید.
- «429/کندی تلگرام»: مقدار `COPY_RL_PER_SEC` را کاهش دهید؛ Workerها را بیشتر کنید.
- «Majid خطا/کند»: توکن‌های بیشتری اضافه کنید و `MAJID_ALBUM_CONCURRENCY` را متناسب با ریت‌لیمیت تنظیم کنید.

## امنیت
- SECRET_HMAC (اختیاری):
  - Worker کپشن JSON را با HMAC_SHA256 امضا می‌کند؛ Poller امضا را validate می‌کند.
  - اگر امضا نامعتبر باشد پیام پردازش نمی‌شود.

## نتیجه
این سیستم با ۵ Worker و استخر Majid و آرشیو DB/Redis/Channel آماده سرویس‌دهی به چندین هزار کاربر است. مسیرهای تحویل به‌صورت fail‑safe طراحی شده‌اند: اگر کانال مشکل داشته باشد، تحویل به کاربر قطع نمی‌شود؛ اگر DB موقتاً در دسترس نباشد، Redis fallback برای آلبوم فعال است؛ و همه ارسال‌های بعدی با file_id سریع انجام می‌شود.

