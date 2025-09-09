#!/usr/bin/env python3
"""
Create Telethon session files for workers.

Usage options:
1) Use env vars (recommended inside Docker Compose service):
   - TELEGRAM_API_ID, TELEGRAM_API_HASH
   - TELETHON_SESSION_DIR (default: ./sessions)
   - TELETHON_SESSION_NAME (e.g. worker_1)
   Run:
     docker compose run --rm -e TELETHON_SESSION_NAME=worker_1 celery-worker \
       python scripts/create_telethon_session.py

2) Run locally (venv):
     python scripts/create_telethon_session.py --name worker_1 --dir sessions

The script will prompt for your phone number (international format),
Telegram code, and 2FA password if enabled. The resulting file will be
<SESSION_DIR>/<SESSION_NAME>.session
"""

import asyncio
import os
import sys
from pathlib import Path

from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError

# Try to load .env automatically for local runs
def _load_env():
    try:
        from dotenv import load_dotenv  # type: ignore
        load_dotenv()
        return
    except Exception:
        pass
    # Fallback: naive .env parser for TELEGRAM_API_ID / TELEGRAM_API_HASH
    try:
        env_path = Path(".env")
        if env_path.exists():
            for raw in env_path.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                k = k.strip()
                v = v.strip()
                if k in ("TELEGRAM_API_ID", "TELEGRAM_API_HASH") and not os.getenv(k):
                    os.environ[k] = v
    except Exception:
        pass


def session_path_from_env(name: str, directory: str | None) -> str:
    # Mimic the app's behavior: join dir+name if no path separators in name
    if directory and ("/" not in name and "\\" not in name):
        return str(Path(directory) / name)
    return name


async def create_session(api_id: int, api_hash: str, session_name: str, session_dir: str | None) -> str:
    session_path = session_path_from_env(session_name, session_dir)
    # Ensure directory exists
    sp = Path(session_path)
    if sp.parent and not sp.parent.exists():
        sp.parent.mkdir(parents=True, exist_ok=True)

    client = TelegramClient(session_path, api_id, api_hash)
    await client.connect()

    if not await client.is_user_authorized():
        print("شماره موبایل خود را با کد کشور وارد کنید (مثلاً +98912XXXXXXX): ", end="", flush=True)
        phone = input().strip()
        await client.send_code_request(phone)
        print("کد ارسال‌شده در تلگرام را وارد کنید: ", end="", flush=True)
        code = input().strip()
        try:
            await client.sign_in(phone=phone, code=code)
        except SessionPasswordNeededError:
            print("رمز عبور دومرحله‌ای (2FA) را وارد کنید: ", end="", flush=True)
            pw = input().strip()
            await client.sign_in(password=pw)

    me = await client.get_me()
    await client.disconnect()
    final_path = str(Path(str(sp)) if sp.suffix == ".session" else Path(str(sp)).with_suffix(".session"))
    print(f"✅ سشن با موفقیت ساخته شد: {final_path}")
    print(f"کاربر: {getattr(me, 'first_name', '')} {getattr(me, 'last_name', '')} (id={getattr(me, 'id', '')})")
    return final_path


def main():
    import argparse
    _load_env()

    parser = argparse.ArgumentParser(description="Create Telethon session file")
    parser.add_argument("--name", dest="name", default=os.getenv("TELETHON_SESSION_NAME", "worker_1"))
    parser.add_argument("--dir", dest="directory", default=os.getenv("TELETHON_SESSION_DIR", "sessions"))
    parser.add_argument("--api-id", dest="api_id", default=os.getenv("TELEGRAM_API_ID"))
    parser.add_argument("--api-hash", dest="api_hash", default=os.getenv("TELEGRAM_API_HASH"))
    args = parser.parse_args()

    if not args.api_id or not args.api_hash:
        print("❌ TELEGRAM_API_ID/TELEGRAM_API_HASH تنظیم نشده است (env یا آرگومان).")
        sys.exit(1)

    try:
        api_id = int(str(args.api_id).strip())
    except Exception:
        print("❌ مقدار TELEGRAM_API_ID معتبر نیست.")
        sys.exit(1)

    asyncio.run(create_session(api_id, str(args.api_hash).strip(), str(args.name).strip(), str(args.directory).strip()))


if __name__ == "__main__":
    main()
