"""Browser check for the Watch keyboard shortcuts (needs Playwright + Chromium, fake tuner).

python tools/check_keyboard.py --url http://127.0.0.1:8101 --password testpass123
"""

import argparse
import sys
import time

from playwright.sync_api import sync_playwright

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from screenshots import login, wait_playing  # noqa: E402


def wait_for(page, js, what, timeout=10):
    deadline = time.time() + timeout
    while time.time() < deadline:
        if page.evaluate(js):
            return
        time.sleep(0.2)
    raise SystemExit(f"timeout waiting for: {what}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", required=True)
    ap.add_argument("--chromium", default="/usr/bin/chromium")
    args = ap.parse_args()
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=args.chromium, args=["--autoplay-policy=no-user-gesture-required"])
        ctx = b.new_context(viewport={"width": 1280, "height": 800})
        ctx.add_init_script("if (!localStorage.getItem('td-grid')) localStorage.setItem('td-grid', 'off')")  # the What's-on grid hides the channel list
        page = ctx.new_page()
        login(page, args.url, args.user, args.password, "x-pass-12345")
        page.locator("aside li button").first.click()
        wait_playing(page, 1)
        v0 = "document.querySelector('video')"

        page.keyboard.press("k")
        wait_for(page, f"{v0}.paused", "k pauses")
        page.keyboard.press("k")
        wait_for(page, f"!{v0}.paused", "k resumes")
        page.keyboard.press("Space")
        time.sleep(0.5)
        assert not page.evaluate(f"{v0}.paused"), "space on a focused button must not pause"
        page.evaluate("document.activeElement.blur()")
        page.keyboard.press("Space")
        wait_for(page, f"{v0}.paused", "space pauses")
        page.keyboard.press("Space")
        wait_for(page, f"!{v0}.paused", "space resumes")

        assert page.evaluate(f"{v0}.muted")
        page.keyboard.press("m")
        wait_for(page, f"!{v0}.muted", "m unmutes")
        page.keyboard.press("m")
        wait_for(page, f"{v0}.muted", "m mutes")

        # Typing in the search box must not trigger shortcuts.
        page.keyboard.press("/")
        assert page.evaluate("document.activeElement?.hasAttribute('data-channel-search')"), "/ focuses search"
        page.keyboard.type("k")
        time.sleep(0.5)
        assert not page.evaluate(f"{v0}.paused"), "typing k paused"
        assert page.input_value("[data-channel-search]") == "k"
        page.fill("[data-channel-search]", "")
        page.evaluate("document.activeElement.blur()")

        # Captions toggle.
        page.keyboard.press("c")
        assert page.get_by_role("button", name="Captions", exact=True).get_attribute("aria-pressed") == "true"
        page.keyboard.press("c")
        assert page.get_by_role("button", name="Captions", exact=True).get_attribute("aria-pressed") == "false"
        page.keyboard.press("i")
        wait_for(page, "!!document.querySelector('[data-testid=stats-overlay]')", "i shows stats")
        page.keyboard.press("i")
        wait_for(page, "!document.querySelector('[data-testid=stats-overlay]')", "i hides stats")

        # Channel change with PageDown / PageUp.
        def chan():
            return page.evaluate("JSON.parse(sessionStorage.getItem('td-watch')).state.tiles.map(t => t.channel)")

        first = chan()[0]
        page.keyboard.press("PageDown")
        wait_for(page, f"JSON.parse(sessionStorage.getItem('td-watch')).state.tiles[0].channel !== '{first}'", "pagedown")
        second = chan()[0]
        listed = page.evaluate("[...document.querySelectorAll('aside li .font-mono')].map(e => e.textContent)")
        assert listed.index(second) == listed.index(first) + 1, (first, second, listed[:5])
        page.keyboard.press("PageUp")
        wait_for(page, f"JSON.parse(sessionStorage.getItem('td-watch')).state.tiles[0].channel === '{first}'", "pageup")
        wait_playing(page, 1)

        # Two tiles: "2" selects the second one.
        page.locator("[aria-label^='Open in a new tile']:visible").nth(2).click()
        wait_playing(page, 2)
        sel = "JSON.parse(sessionStorage.getItem('td-watch')).state"
        wait_for(page, f"{sel}.audioKey === {sel}.tiles[1].key", "new tile selected")
        page.keyboard.press("1")
        wait_for(page, f"{sel}.audioKey === {sel}.tiles[0].key", "1 selects first")
        page.keyboard.press("2")
        wait_for(page, f"{sel}.audioKey === {sel}.tiles[1].key", "2 selects second")
        # Skips the channel on the other tile.
        other = chan()[0]
        page.keyboard.press("PageUp")
        time.sleep(1)
        assert chan()[0] == other and chan()[1] != chan()[0]
        b.close()
    print("keyboard shortcuts OK")


if __name__ == "__main__":
    main()
