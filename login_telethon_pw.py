#!/usr/bin/env python3
"""
Telethon one‑time login with visible password prompt (no hidden input).

Usage examples:
  python login_telethon_pw.py
  TELETHON_SESSION_NAME=worker_2 python login_telethon_pw.py

Env shortcuts (اختیاری): TELEGRAM_PHONE / TELEGRAM_CODE / TELEGRAM_PASSWORD
"""
import asyncio
import os

from dotenv import load_dotenv
from telethon import TelegramClient
from telethon.errors import SessionPasswordNeededError, PhoneCodeInvalidError

load_dotenv()

API_ID = int(os.getenv('TELEGRAM_API_ID'))
API_HASH = os.getenv('TELEGRAM_API_HASH')
SESSION_NAME = os.getenv('TELETHON_SESSION_NAME', 'music_bot_client')


async def main():
    print('Starting Telethon login (visible prompts)…')
    print(f"Session file: {SESSION_NAME}.session\n")

    phone_env = os.getenv('TELEGRAM_PHONE')
    code_env = os.getenv('TELEGRAM_CODE')
    pwd_env = os.getenv('TELEGRAM_PASSWORD')

    session_dir = os.getenv('TELETHON_SESSION_DIR')
    session_name = SESSION_NAME
    if session_dir and ('/' not in session_name and '\\' not in session_name):
        session_name = os.path.join(session_dir, session_name)
    client = TelegramClient(session_name, API_ID, API_HASH)
    await client.connect()

    if not await client.is_user_authorized():
        phone = (phone_env or input('Enter phone (e.g., +1707…): ')).strip()
        await client.send_code_request(phone)

        code = (code_env or input('Enter the code you received (digits only): ')).strip()
        code = code.replace(' ', '').replace('-', '')
        try:
            await client.sign_in(phone, code)
        except PhoneCodeInvalidError:
            print('Invalid code. Run again and enter the correct code.')
            await client.disconnect()
            return
        except SessionPasswordNeededError:
            password = (pwd_env or input('Enter your 2FA password: '))
            try:
                await client.sign_in(password=password)
            except Exception as e:
                print(f'2FA login failed: {e}')
                await client.disconnect()
                return

    me = await client.get_me()
    full_name = f"{getattr(me,'first_name','') or ''} {getattr(me,'last_name','') or ''}".strip()
    print(f'Login successful! Logged in as: {full_name}')
    print('You can now start the Celery worker. The session file has been saved.')
    await client.disconnect()


if __name__ == '__main__':
    asyncio.run(main())
