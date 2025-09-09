# راهنمای استقرار و تست (فارسی)

این راهنما خلاصهٔ کارهای لازم برای اجرای پروژه با Docker و انجام تست‌های اولیه را ارائه می‌دهد.

## پیش‌نیازها
- Docker Desktop نصب و اجرا شده باشد (موتور لینوکس فعال).
- یک فایل `.env` بر اساس `.env.example` بسازید و مقادیر ضروری را پر کنید:
  - `TELEGRAM_BOT_TOKEN`, `TELEGRAM_BOT_USERNAME`, `TELEGRAM_API_ID`, `TELEGRAM_API_HASH`
  - `SPOTIFY_CLIENT_ID`, `SPOTIFY_CLIENT_SECRET`
  - `MAJID_API_TOKENS` (حداقل یک توکن معتبر)
  - (اختیاری) `PROXY_LIST`, `WORKER_SHARDS`, `CELERY_QUEUE_PREFIX`, `CELERY_CONCURRENCY`

> نکته: فایل `.env` در زمان بیلد به ایمیج اضافه نمی‌شود؛ تنها در زمان اجرا توسط Compose تزریق می‌گردد.

## بیلد و اجرا
```
docker compose build --no-cache
docker compose up -d
```

سرویس‌ها:
- اپ اصلی (FastAPI): پورت `8000`
- دیسپچر دانلود (FastAPI): پورت `8003`
- Nginx: پورت `80` (پراکسی به اپ اصلی)

## بررسی سلامت
- اپ: `http://localhost:8000/health`
- دیسپچر: `http://localhost:8003/health`
- از پشت Nginx: `http://localhost/health`

PowerShell:
```
Invoke-WebRequest http://localhost:8000/health
Invoke-WebRequest http://localhost:8003/health
```

## تست دود (Smoke Test)
می‌توانید اسکریپت داخلی را اجرا کنید:
```
docker compose exec app python test_final_system.py
```
یا در هاست:
```
python test_final_system.py
```
با گذاشتن `TEST_CHAT_ID` در محیط، یک Payload نمونه نیز چاپ می‌شود.

## افزایش ظرفیت همزمانی
به‌صورت پیش‌فرض ۳ ورکر داریم (هرکدام یک صف اختصاصی). می‌توانید میزان همزمانی را با متغیر زیر بالا ببرید:

- در `.env`:
```
CELERY_CONCURRENCY=8
WORKER_SHARDS=3
```
- سپس:
```
docker compose up -d
```

فرمول ظرفیت تقریبی: تعداد ورکر × مقدار `CELERY_CONCURRENCY`.
اگر به ظرفیت بالاتر نیاز دارید، می‌توانیم ورکرهای بیشتری اضافه کنیم و `WORKER_SHARDS` را مطابق آن تنظیم کنیم.

## نکات مهم
- اگر لاگ «Connection refused» برای DB دیدید، معمولاً به‌دلیل آماده نبودن Postgres در لحظه شروع یکی از سرویس‌هاست؛ چند ثانیه بعد پایدار می‌شود. در Compose برای `download-bot-api` مقصد DB روی سرویس `db` تنظیم شده و مشکل localhost دیگر وجود ندارد.
- برای تست‌های واقعی (ارسال فایل در تلگرام)، باید با ربات خودتان چت را شروع کنید و توکن‌های معتبر داشته باشید.

