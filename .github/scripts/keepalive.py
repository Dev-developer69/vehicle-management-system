"""Streamlit app ko jagaye rakhta hai: app ko asli visitor ki tarah browser me kholta hai.
(Sirf HTTP ping kaam nahi karta — Streamlit 'viewer session' (websocket) ko traffic maanta hai.)

Exit codes: 0 = app jaag raha hai / jaga diya, 1 = render nahi hua, 2 = APP_URL galat."""
import os
import re
import sys
import time

APP_URL = os.environ.get("APP_URL", "").strip()
ATTEMPTS = 3
RENDER_TIMEOUT_S = 240          # sota app boot hone me 1-3 min leta hai
SETTLE_MS = 15_000              # render ke baad thoda ruko taaki session register ho
WAKE_RE = re.compile(r"get this app back up", re.I)


def valid_url(url: str) -> bool:
    return bool(re.fullmatch(r"https://[a-z0-9-]+\.streamlit\.app/?", url, re.I)) and "your-app-name" not in url.lower()


def is_rendered(page) -> bool:
    """App Streamlit Cloud pe iframe ke andar hota hai — saare frames me stApp dhundo."""
    for fr in page.frames:
        try:
            if fr.locator('[data-testid="stApp"]').count() > 0:
                return True
        except Exception:
            pass
    return False


def click_wake_if_present(page) -> bool:
    """'Yes, get this app back up!' dikhe to dabao."""
    for loc in (page.get_by_role("button", name=WAKE_RE), page.locator('[data-testid="wakeup-button-viewer"]')):
        try:
            if loc.first.is_visible():
                loc.first.click()
                return True
        except Exception:
            pass
    return False


def visit_once(browser, url: str, log=print, sleep=time.sleep, now=time.time) -> bool:
    page = browser.new_page()
    try:
        page.goto(url, wait_until="domcontentloaded", timeout=90_000)
        woke, deadline = False, now() + RENDER_TIMEOUT_S
        while now() < deadline:
            if is_rendered(page):
                page.wait_for_timeout(SETTLE_MS)
                log("OK: app render hua" + (" (pehle so raha tha, jaga diya)" if woke else " (pehle se jaag raha tha)"))
                return True
            if not woke and click_wake_if_present(page):
                woke = True
                log("App so raha tha -> 'get this app back up' dabaya, boot ka wait...")
            sleep(3)
        log("FAIL: timeout, app render nahi hua")
        page.screenshot(path="fail.png")
        return False
    finally:
        page.close()


def main() -> int:
    if not valid_url(APP_URL):
        print(f"APP_URL galat/placeholder hai: {APP_URL!r}\n"
              "Repo > Settings > Secrets and variables > Actions > Variables me APP_URL set karo "
              "(jaise https://your-app.streamlit.app)")
        return 2
    url = APP_URL.rstrip("/") + "/"
    from playwright.sync_api import sync_playwright
    print("Visiting:", url)
    with sync_playwright() as p:
        browser = p.chromium.launch()
        try:
            for n in range(1, ATTEMPTS + 1):
                print(f"-- attempt {n}/{ATTEMPTS}")
                try:
                    if visit_once(browser, url):
                        return 0
                except Exception as e:                       # network / goto timeout
                    print("attempt error:", repr(e))
                if n < ATTEMPTS:
                    time.sleep(20)
        finally:
            browser.close()
    return 1


if __name__ == "__main__":
    sys.exit(main())
