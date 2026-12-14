"""Browser check for synopsis + "Next:" in the player overlay (needs Playwright + Chromium, fake tuner).

python tools/check_synopsis.py --url http://127.0.0.1:8101 --password testpass123
"""

import argparse
import sys

from playwright.sync_api import sync_playwright

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from screenshots import login, wait_playing  # noqa: E402


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", required=True)
    ap.add_argument("--chromium", default="/usr/bin/chromium")
    args = ap.parse_args()
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=args.chromium, args=["--autoplay-policy=no-user-gesture-required"])
        page = b.new_context(viewport={"width": 1280, "height": 800}).new_page()
        login(page, args.url, args.user, args.password, "x-pass-12345")
        page.locator("aside li button").first.click()
        wait_playing(page, 1)
        page.mouse.move(500, 400)
        page.get_by_test_id("synopsis").wait_for(state="visible")
        assert page.get_by_test_id("synopsis").inner_text().strip()
        page.get_by_text(__import__("re").compile(r"^Next: ")).wait_for(state="visible")
        page.locator("aside [aria-label^='Open in a new tile']:visible").nth(1).click()
        wait_playing(page, 2)
        page.mouse.move(520, 300)
        assert page.get_by_test_id("synopsis").count() == 0, "synopsis shown with 2 tiles"
        assert page.get_by_text(__import__("re").compile(r"^Next: ")).count() == 0, "Next shown with 2 tiles"
        print("synopsis ok")
        b.close()


if __name__ == "__main__":
    main()
