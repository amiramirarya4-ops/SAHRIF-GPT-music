#!/bin/bash
# backup.sh

# Backup دیتابیس
docker-compose exec db pg_dump -U musicbot musicbot > backup_$(date +%Y%m%d).sql

# Backup کش فایل‌ها
tar -czf cache_backup_$(date +%Y%m%d).tar.gz cache/

# آپلود به cloud storage
# aws s3 cp backup_$(date +%Y%m%d).sql s3://your-bucket/backups/