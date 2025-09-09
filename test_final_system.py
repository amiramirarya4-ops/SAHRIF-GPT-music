#!/usr/bin/env python3
"""
Smoke tests for the Music Bot stack.

Runs health checks for main API and download dispatcher.
Optionally, if a CHAT_ID and the required env credentials are present,
prints a ready-to-send sample payload for manual testing.
"""

import os
import sys
import json
import time
from urllib.parse import urljoin

import requests


def check_health(base_url: str) -> dict:
    url = urljoin(base_url.rstrip('/') + '/', 'health')
    r = requests.get(url, timeout=10)
    r.raise_for_status()
    return r.json()


def _default_urls():
    app_url = os.getenv('APP_URL')
    dl_url = os.getenv('DL_URL')
    # Default for app URL
    if not app_url:
        app_url = 'http://localhost:8000'
    # Inside container, localhost:8003 اشاره به همین کانتینر است؛
    # بنابر این برای دسترسی به سرویس دانلود باید از نام سرویس استفاده کنیم.
    if not dl_url:
        if os.path.exists('/.dockerenv'):
            dl_url = 'http://download-bot-api:8003'
        else:
            dl_url = 'http://localhost:8003'
    return app_url, dl_url


def main():
    app_url, dl_url = _default_urls()

    print(f"Checking main API: {app_url}/health ...", flush=True)
    app_h = check_health(app_url)
    print("Main API health:", app_h)

    print(f"Checking download API: {dl_url}/health ...", flush=True)
    try:
        dl_h = check_health(dl_url)
        print("Download API health:", dl_h)
    except Exception as e:
        # Try alternative host (service name vs localhost)
        alt = 'http://localhost:8003' if 'download-bot-api' in dl_url else 'http://download-bot-api:8003'
        print(f"Primary check failed: {e}. Retrying with {alt} ...", flush=True)
        dl_h = check_health(alt)
        print("Download API health (alt):", dl_h)

    # Optional: show a sample payload for manual POST
    chat_id = os.getenv('TEST_CHAT_ID')
    if chat_id:
        payload = {
            "chat_id": int(chat_id),
            "user_input": "1989",
            "tool_calls": [
                {
                    "name": "send_artist_music",
                    "arguments": {"query": "Taylor Swift 1989", "mode": "track"},
                }
            ],
        }
        print("\nSample payload (POST to /process-music-request):")
        print(json.dumps(payload, ensure_ascii=False, indent=2))
        print("NOTE: Sending this will contact Telegram and Majid API if configured.")

    print("\nAll smoke checks finished.")


if __name__ == '__main__':
    try:
        main()
    except Exception as e:
        print("Smoke test failed:", e)
        sys.exit(1)
