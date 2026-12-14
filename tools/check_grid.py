"""Browser check for the "What's on now" channel grid and Recently watched remove (Playwright + Chromium, fake tuner).

python tools/check_grid.py --url http://127.0.0.1:8521 --password testpass123 [--shots DIR]
"""

import argparse
import sys
import time
from pathlib import Path

from playwright.sync_api import sync_playwright

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from screenshots import login, wait_playing  # noqa: E402

CARD = "[data-testid=channel-card]"


def check(cond, msg):
    print(("ok   " if cond else "FAIL ") + msg)
    if not cond:
        check.failed = True


check.failed = False


def reset(page):
    page.evaluate("() => { localStorage.removeItem('td-watch'); sessionStorage.removeItem('td-watch'); localStorage.removeItem('td-grid') }")
    page.reload()


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", required=True)
    ap.add_argument("--chromium", default="/usr/bin/chromium")
    ap.add_argument("--shots")
    args = ap.parse_args()
    shots = Path(args.shots) if args.shots else None
    if shots:
        shots.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=args.chromium, args=["--autoplay-policy=no-user-gesture-required"])
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark")
        page = ctx.new_page()
        login(page, args.url, args.user, args.password, "x-pass-12345")
        reset(page)
        page.locator(CARD).first.wait_for()

        # 1. Grid
        nums = page.locator(CARD).evaluate_all("els => els.map(e => e.dataset.channel)")
        api = page.evaluate("() => fetch('/api/tv/channels').then(r => r.json())")["channels"]
        want = [c["GuideNumber"] for c in sorted(api, key=lambda c: float(c["GuideNumber"]))]
        check(nums == want, f"one card per channel in number order ({len(nums)})")
        check(page.locator("aside").count() == 0 or not page.locator("aside").first.is_visible(), "no sidebar while the grid shows")
        check(page.locator("input[data-channel-search]:visible").count() == 1, "exactly one search input")
        first = page.locator(CARD).first
        check(first.locator("[data-testid=card-title]").count() == 1, "card shows the current title")
        w = first.locator("[data-testid=card-progress]").evaluate("e => parseFloat(e.style.width)")
        check(0 <= w <= 100, f"progress width {w:.0f}%")
        check("Next:" in first.inner_text(), "card has a Next: line")
        if shots:
            page.screenshot(path=shots / "grid-dark.png")

        # 2. Search, '/', Enter, favorites, star
        page.keyboard.press("/")
        check(page.evaluate("document.activeElement.hasAttribute('data-channel-search')"), "'/' focuses search")
        page.keyboard.type("news")
        n = page.locator(CARD).count()
        check(0 < n < len(want), f"search filters ({n})")
        page.locator(f"{CARD} button[aria-pressed]").first.click()
        time.sleep(0.5)
        check(page.locator("video").count() == 0, "star does not start a stream")
        page.fill("input[data-channel-search]", "")
        page.get_by_role("button", name="Favorites").click()
        favs = page.locator(CARD).count()
        check(0 < favs < len(want), f"favorites pill filters ({favs})")
        page.get_by_role("button", name="Favorites").click()
        page.fill("input[data-channel-search]", "NEWS 5")
        page.press("input[data-channel-search]", "Enter")
        page.locator("video").first.wait_for()
        check(page.locator(CARD).count() == 0 and page.locator("aside li").count() > 0, "Enter tunes first match; grid hidden, sidebar shown")
        wait_playing(page, 1)
        streams = page.evaluate("() => fetch('/api/streams').then(r => r.json())")
        check(len(streams.get("streams", [])) == 1, "one tuner in use")
        page.locator("button[aria-label*='Close'], button[title*='Close']").first.click()
        page.locator(CARD).first.wait_for()
        check(page.locator("[data-testid=recent-chip][data-channel='5.1']").count() == 1, "recent chip for 5.1 after closing the tile")

        # 3. Recent remove
        reset(page)
        page.locator(CARD).first.wait_for()
        for num in ("2.1", "5.1"):
            page.locator(f"{CARD}[data-channel='{num}'] button").first.click()
            page.locator("video").first.wait_for()
            page.locator("button[aria-label*='Close'], button[title*='Close']").first.click()
            page.locator(CARD).first.wait_for()
        check(page.locator("[data-testid=recent-chip]").count() == 2, "two recent chips")
        page.get_by_label("Remove NEWS 5 from recently watched").click()
        chips = page.locator("[data-testid=recent-chip]").evaluate_all("els => els.map(e => e.dataset.channel)")
        check(chips == ["2.1"], f"only 2.1 left {chips}")
        check(page.locator("video").count() == 0, "remove started no stream")
        page.reload()
        page.locator(CARD).first.wait_for()
        chips = page.locator("[data-testid=recent-chip]").evaluate_all("els => els.map(e => e.dataset.channel)")
        check(chips == ["2.1"], "persists after reload")

        # 4. Setting
        def mode(m):
            page.evaluate(f"() => localStorage.setItem('td-grid', '{m}')")
            page.reload()
            time.sleep(1)

        mode("off")
        check(page.locator("[data-testid=channel-grid]").count() == 0 and page.get_by_text("Pick a channel to start watching").count() == 1, "Off: old empty state")
        mode("large")
        page.locator("[data-testid=channel-grid]").wait_for()
        page.set_viewport_size({"width": 390, "height": 844})
        time.sleep(0.5)
        check(page.locator("[data-testid=channel-grid]").count() == 0 and page.get_by_text("Pick a channel to start watching").count() == 1, "Large only: old state at 390")
        mode("on")
        page.locator(CARD).first.wait_for()
        xs = {round(b["x"]) for b in page.locator(CARD).evaluate_all("els => els.map(e => e.getBoundingClientRect().toJSON())")}
        check(len(xs) == 1, "On at 390: one column")
        if shots:
            page.screenshot(path=shots / "grid-390.png")
        page.set_viewport_size({"width": 1440, "height": 900})
        time.sleep(0.5)

        # 5. Clock advance: titles change without a network call
        page.evaluate("() => localStorage.setItem('td-grid', 'on')")
        ctx2 = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme="light", storage_state=ctx.storage_state())
        p2 = ctx2.new_page()
        p2.clock.install()
        p2.goto(args.url)
        p2.locator(CARD).first.wait_for()
        t0 = p2.locator(f"{CARD}[data-channel='5.1'] [data-testid=card-title]").inner_text()
        reqs = []
        p2.on("request", lambda r: reqs.append(r.url) if "/api/" in r.url else None)
        p2.clock.fast_forward(40 * 60)
        time.sleep(0.5)
        t1 = p2.locator(f"{CARD}[data-channel='5.1']").inner_text()
        check(t0 not in t1.split("\n")[2:3] or t0 != t1, f"grid title after +40 min: {t0!r} -> {t1.splitlines()[2:3]}")
        check(not [r for r in reqs if "guide" in r or "channels" in r], "no guide/channel request while time advanced")
        if shots:
            p2.screenshot(path=shots / "grid-light.png")
        ctx2.close()
        b.close()
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
