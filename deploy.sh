#!/bin/bash
# deploy.sh

echo "🚀 شروع deploy سیستم Music Bot..."

# بررسی وجود Docker
if ! command -v docker &> /dev/null; then
    echo "❌ Docker نصب نیست"
    exit 1
fi

if ! command -v docker-compose &> /dev/null; then
    echo "❌ Docker Compose نصب نیست"
    exit 1
fi

# ایجاد دایرکتوری‌های مورد نیاز
mkdir -p cache
mkdir -p logs
mkdir -p ssl

# تنظیم مجوزها
chmod 755 cache
chmod 755 logs

# بررسی فایل .env
if [ ! -f .env ]; then
    echo "❌ فایل .env وجود ندارد"
    echo "لطفاً فایل .env را با تنظیمات مناسب ایجاد کنید"
    exit 1
fi

# بررسی متغیر TELEGRAM_BOT_TOKEN
source .env
if [ -z "$TELEGRAM_BOT_TOKEN" ]; then
    echo "❌ TELEGRAM_BOT_TOKEN در فایل .env تنظیم نشده"
    exit 1
fi

echo "📦 Build کردن Docker images..."
docker-compose build

echo "🗄️ راه‌اندازی دیتابیس..."
docker-compose up -d db redis

# انتظار برای آماده شدن دیتابیس
echo "⏳ انتظار برای آماده شدن دیتابیس..."
sleep 10

echo "🔄 اجرای migrations..."
docker-compose run --rm app alembic upgrade head

echo "🚀 راه‌اندازی تمام سرویس‌ها..."
docker-compose up -decho "✅ سیستم Music Bot با موفقیت deploy شد!"
echo "🌐 API Server: http://localhost:8000"
echo "📊 Health Check: http://localhost:8000/health"
echo "📈 Cache Stats: http://localhost:8000/cache-stats"

# نمایش وضعیت سرویس‌ها
echo "📋 وضعیت سرویس‌ها:"
docker-compose ps

echo "📝 برای مشاهده logs:"
echo "docker-compose logs -f app"
echo "docker-compose logs -f celery-worker"

echo "🎵 سیستم آماده دریافت درخواست‌های موسیقی است!"