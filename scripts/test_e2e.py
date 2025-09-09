#!/usr/bin/env python3
import json
import time
from typing import Tuple

import requests

BASE = "http://localhost:8000"


def post(payload: dict) -> Tuple[int, dict]:
    r = requests.post(f"{BASE}/process-music-request", json=payload, timeout=10)
    try:
        data = r.json()
    except Exception:
        data = {"raw": r.text}
    return r.status_code, data


def make_payload(query: str, mode: str = "track") -> dict:
    return {
        "chat_id": 0,  # server ignores; poller fills real chat_id
        "user_input": query,
        "tool_calls": [
            {
                "name": "send_artist_music",
                "arguments": {"query": query, "mode": mode},
            }
        ],
        "trace_id": "local-e2e-test",
    }


def run():
    cases = [
        ("Shadmehr Aghili - Taghdir", "track"),
        ("Ebi - Koocheye Nastaran", "track"),
        ("Hoorosh Band", "playlist"),
        ("Mohsen Chavoshi - Hamin Khobeh", "album"),
    ]
    ok = True
    for q, m in cases:
        print(f"\n>>> Testing {m}: {q}")
        code, data = post(make_payload(q, m))
        print(f"HTTP {code}: {json.dumps(data, ensure_ascii=False)}")
        if code != 200 or not isinstance(data, dict) or "status" not in data:
            ok = False
        # small pause to avoid spamming
        time.sleep(0.5)
    print("\nResult:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(run())

