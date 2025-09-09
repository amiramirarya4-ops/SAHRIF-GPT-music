#!/usr/bin/env python3
"""
This is a one-time script to authorize the Telethon client.
Run this file directly from your terminal.

It will prompt you to enter your phone number, the code you receive
on Telegram, and your 2FA password if you have one.

After a successful login, a file named after your SESSION_NAME
(e.g., 'music_bot_client.session') will be created. This file stores your
session, and the Celery worker will use it for future non-interactive logins.
"""

import asyncio
import os

from dotenv import load_dotenv
from telethon import TelegramClient

# Load environment variables
load_dotenv()

API_ID = os.getenv("TELEGRAM_API_ID")
API_HASH = os.getenv("TELEGRAM_API_HASH")
SESSION_NAME = os.getenv("TELETHON_SESSION_NAME", "music_bot_client")

async def main():
    print("Starting Telethon client for one-time login...")
    print(f"A session file named '{SESSION_NAME}.session' will be created.")

    # This will create the .session file and prompt for login details
    # if the session file doesn't exist or is invalid.
    async with TelegramClient(SESSION_NAME, int(API_ID), API_HASH) as client:
        me = await client.get_me()
        print(f"Login successful! Client is logged in as: {me.first_name} {me.last_name}")
        print("You can now stop this script (Ctrl+C) and start the Celery worker.")
        print("The worker will now be able to log in without asking for credentials.")

if __name__ == "__main__":
    asyncio.run(main())
