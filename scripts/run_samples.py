import json
import requests

URL = "http://127.0.0.1:8000/process-music-request"

def iter_samples(path: str):
    with open(path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                yield json.loads(line)
            except Exception as e:
                print("Skip line (invalid JSON):", e)

def main():
    for i, payload in enumerate(iter_samples('see.json'), 1):
        print(f"\n=== Sample {i} ===")
        try:
            r = requests.post(URL, json=payload, timeout=30)
            print("Status:", r.status_code)
            try:
                print("Body:", r.json())
            except Exception:
                print("Body:", r.text[:500])
        except Exception as e:
            print("Request failed:", e)

if __name__ == '__main__':
    main()

