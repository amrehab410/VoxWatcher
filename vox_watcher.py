"""
VOX Cinemas showtime watcher -> Telegram notification.

Watches one or more VOX movie pages (e.g. https://egy.voxcinemas.com/movies/<slug>)
and sends you a Telegram message when new showtimes appear (i.e. booking opens).

Setup:
  pip install requests beautifulsoup4 curl_cffi playwright
  python -m playwright install chromium
  1. In Telegram, talk to @BotFather -> /newbot -> copy the BOT TOKEN.
  2. Send any message to your new bot, then open
     https://api.telegram.org/bot<TOKEN>/getUpdates  and copy "chat":{"id": ...}
  3. Fill in the CONFIG below and run:  python vox_watcher.py
"""

import json
import os
import re
import time
from pathlib import Path

import requests
from bs4 import BeautifulSoup

# curl_cffi makes the request look like a real Chrome browser (helps with
# sites that block scripts). Falls back to plain requests if not installed.
try:
    from curl_cffi import requests as cffi_requests
except ImportError:
    cffi_requests = None

# ---------------- CONFIG ----------------
# Read from environment variables if set (e.g. GitHub Actions secrets)
TELEGRAM_TOKEN = os.getenv("TELEGRAM_TOKEN", "PUT_YOUR_BOT_TOKEN_HERE")
TELEGRAM_CHAT_ID = os.getenv("TELEGRAM_CHAT_ID", "PUT_YOUR_CHAT_ID_HERE")

# RUN_ONCE=1 -> check once and exit (for GitHub Actions / cron)
RUN_ONCE = os.getenv("RUN_ONCE") == "1"

# Movie pages to watch. Change the country subdomain (egy, uae, ksa, bhr, omn, kwt, qat...)
MOVIES = [
    "https://egy.voxcinemas.com/movies/avengers-doomsday-infinity-vision",
]

# Optional: only alert for these cinemas (text match on the page), [] = any cinema
CINEMA_FILTER = ["Almaza"]  # e.g. ["Mall of Egypt", "City Centre Almaza"]

# True = open the page in a real Chrome window via Playwright (most reliable
# against blocking). Needs: pip install playwright && python -m playwright install chromium
USE_BROWSER = True
SHOW_BROWSER = False        # set True to watch the browser window (helps if headless is blocked)

CHECK_EVERY_SECONDS = 300   # 5 minutes - keep it polite, don't hammer the site
STATE_FILE = Path(__file__).with_name("vox_state.json")
# ----------------------------------------

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}

TIME_RE = re.compile(r"\b\d{1,2}:\d{2}\s?(?:am|pm)\b", re.IGNORECASE)


def send_telegram(text: str) -> None:
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    try:
        requests.post(url, data={"chat_id": TELEGRAM_CHAT_ID, "text": text}, timeout=15)
    except requests.RequestException as e:
        print("Telegram error:", e)


def fetch_html(url: str) -> str:
    if USE_BROWSER:
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            browser = p.chromium.launch(headless=not SHOW_BROWSER)
            page = browser.new_page(user_agent=HEADERS["User-Agent"], locale="en-US")
            page.goto(url, wait_until="domcontentloaded", timeout=60_000)
            page.wait_for_timeout(5000)   # let showtimes load
            html = page.content()
            browser.close()
            return html
    if cffi_requests:
        r = cffi_requests.get(url, impersonate="chrome", timeout=30)
    else:
        print("WARNING: curl_cffi not installed, using plain requests")
        r = requests.get(url, headers=HEADERS, timeout=30)
    r.raise_for_status()
    return r.text


def get_showtimes(url: str) -> set[str]:
    """Return a set of 'cinema | time' strings found on the movie page."""
    soup = BeautifulSoup(fetch_html(url), "html.parser")

    # The showtimes block is under a "<Movie> - Showtimes" heading.
    # We walk the page text line by line: a line containing "VOX" / cinema name
    # starts a cinema section, and time-looking lines are its showtimes.
    lines = [l.strip() for l in soup.get_text("\n").splitlines() if l.strip()]

    results, current_cinema, in_showtimes = set(), None, False
    for line in lines:
        if "showtimes" in line.lower() and "-" in line:
            in_showtimes = True
            continue
        if not in_showtimes:
            continue
        if line.lower() in ("now showing", "coming soon"):
            break
        if "vox" in line.lower() and not TIME_RE.search(line):
            current_cinema = line
            continue
        for t in TIME_RE.findall(line):
            results.add(f"{current_cinema or 'Unknown cinema'} | {t.lower()}")

    if CINEMA_FILTER:
        results = {s for s in results if any(c.lower() in s.lower() for c in CINEMA_FILTER)}
    return results


def load_state() -> dict:
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text(encoding="utf-8"))
    return {}


def save_state(state: dict) -> None:
    STATE_FILE.write_text(json.dumps(state, ensure_ascii=False, indent=2), encoding="utf-8")


def main() -> None:
    state = load_state()
    if not RUN_ONCE:
        send_telegram("VOX watcher started 🎬")
    while True:
        for url in MOVIES:
            try:
                current = get_showtimes(url)
            except Exception as e:
                print(f"[{time.ctime()}] Error on {url}: {e}")
                continue

            previous = set(state.get(url, []))
            new = current - previous
            if new:
                msg = "🎟️ New VOX showtimes!\n" + url + "\n\n" + "\n".join(sorted(new)[:30])
                print(msg)
                send_telegram(msg)
            else:
                print(f"[{time.ctime()}] No change ({len(current)} showtimes) - {url}")

            state[url] = sorted(current)
            save_state(state)
        if RUN_ONCE:
            break
        time.sleep(CHECK_EVERY_SECONDS)


if __name__ == "__main__":
    main()