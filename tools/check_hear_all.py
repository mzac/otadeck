"""Browser check for the "Hear all" toggle (needs Playwright + Chromium, fake tuner).

python tools/check_hear_all.py --url http://127.0.0.1:8101 --password testpass123
"""

import argparse
import sys
import time

from playwright.sync_api import sync_playwright

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from screenshots import login, wait_playing  # noqa: E402


def muted(page):
    return page.evaluate("Array.from(document.querySelectorAll('video')).map(v => v.muted)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", required=True)
    ap.add_argument("--chromium", default="/usr/bin/chromium")
    args = ap.parse_args()
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=args.chromium, args=["--autoplay-policy=no-user-gesture-required"])
        for label, vp in (("desktop", {"width": 1280, "height": 800}), ("phone", {"width": 412, "height": 915})):
            ctx = b.new_context(viewport=vp)
            ctx.add_init_script("if (!localStorage.getItem('td-grid')) localStorage.setItem('td-grid', 'off')")  # the What's-on grid hides the channel list
            page = ctx.new_page()
            login(page, args.url, args.user, args.password, "x-pass-12345")
            if label == "desktop":
                sel = page.locator("aside li button").first
            else:
                page.click("text=Browse channels")
                sel = page.locator("li button:visible").first
            sel.click()
            wait_playing(page, 1)
            assert page.get_by_role("button", name="Hear all").count() == 0, "toggle visible with one tile"
            if label == "phone":
                page.click("button:has-text('Channels'):visible")
            adds = page.locator("[aria-label^='Open in a new tile']:visible")
            adds.nth(1).click()
            if label == "phone":
                page.keyboard.press("Escape")
                page.mouse.click(200, 20)
            wait_playing(page, 2)
            btn = page.get_by_role("button", name="Hear all")
            btn.wait_for()
            page.locator("button:has-text('Tap to unmute')").first.click()
            time.sleep(0.5)
            assert muted(page).count(False) == 1, muted(page)
            btn.click()
            time.sleep(0.5)
            assert muted(page) == [False, False], muted(page)
            btn.click()
            time.sleep(0.5)
            assert muted(page).count(False) == 1, muted(page)
            print(label, "ok")
            ctx.close()
        b.close()


if __name__ == "__main__":
    main()
