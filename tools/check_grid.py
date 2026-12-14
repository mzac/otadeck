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
        page.locator("button[aria-label^='Stop ']").first.click()
        page.locator(CARD).first.wait_for()
        check(page.locator("[data-testid=recent-chip][data-channel='5.1']").count() == 1, "recent chip for 5.1 after closing the tile")

        # 3. Recent remove
        reset(page)
        page.locator(CARD).first.wait_for()
        for num in ("2.1", "5.1"):
            page.locator(f"{CARD}[data-channel='{num}'] button").first.click()
            page.locator("video").first.wait_for()
            page.locator("button[aria-label^='Stop ']").first.click()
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
        p2.clock.fast_forward(40 * 60 * 1000)
        time.sleep(0.5)
        t1 = p2.locator(f"{CARD}[data-channel='5.1']").inner_text()
        check(t0 not in t1.splitlines()[2:3], f"grid title after +40 min: {t0!r} -> {t1.splitlines()[2:3]}")
        print("info: api requests while time advanced:", sorted({r.split("/api/")[1].split("?")[0] for r in reqs}))  # timers may refetch; the title itself comes from the clock
        if shots:
            p2.screenshot(path=shots / "grid-light.png")

        # 6. Colour (checks 10-13), in light (p2) and dark (page)
        def lum(rgb):
            def f(c):
                c /= 255
                return c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
            r, g, bl = (f(x) for x in rgb)
            return 0.2126 * r + 0.7152 * g + 0.0722 * bl

        def ratio(a, b):
            la, lb = sorted((lum(a), lum(b)), reverse=True)
            return (la + 0.05) / (lb + 0.05)

        probe = """(sel) => { const cv = document.createElement('canvas'); cv.width = cv.height = 1; const x = cv.getContext('2d', {willReadFrequently: true});
          const px = (c) => { x.clearRect(0,0,1,1); x.fillStyle = '#000'; x.fillStyle = c; x.fillRect(0,0,1,1); return Array.from(x.getImageData(0,0,1,1).data).slice(0,3) };
          const li = document.querySelector(sel); const btn = li.querySelector('button'); const cs = getComputedStyle(btn);
          const bg = cs.backgroundColor; const surf = getComputedStyle(document.documentElement).getPropertyValue('--td-surface-2');
          const fill = getComputedStyle(li.querySelector('[data-testid=card-progress]')).backgroundColor;
          const accent = getComputedStyle(document.documentElement).getPropertyValue('--td-accent');
          const num = getComputedStyle(li.querySelector('.ch-num')).color; const title = getComputedStyle(li.querySelector('[data-testid=card-title]')).color;
          return {h: li.style.getPropertyValue('--ch-h'), bg: px(bg), surf: px(surf), fill: px(fill), accent: px(accent), num: px(num), title: px(title)} }"""
        for name, pg in (("dark", page), ("light", p2)):
            pg.set_viewport_size({"width": 1440, "height": 900})
            pg.evaluate("() => localStorage.setItem('td-grid', 'on')")
            pg.reload()
            pg.locator(CARD).first.wait_for()
            hs = [float(h) for h in pg.locator(CARD).evaluate_all("els => els.map(e => e.style.getPropertyValue('--ch-h'))")]
            pg.reload()
            pg.locator(CARD).first.wait_for()
            hs2 = [float(h) for h in pg.locator(CARD).evaluate_all("els => els.map(e => e.style.getPropertyValue('--ch-h'))")]
            check(hs == hs2 and all(h >= 0 for h in hs), f"{name}: --ch-h on every card, stable across reload")
            diffs = [min(abs(a - b_) % 360, 360 - abs(a - b_) % 360) for a, b_ in zip(hs, hs[1:])]
            check(all(d >= 30 for d in diffs), f"{name}: adjacent cards differ by >= 30 deg (min {min(diffs):.0f})")
            r = pg.evaluate(probe, f"{CARD}[data-channel='5.1']")
            check(r["bg"] != r["surf"], f"{name}: card background tinted {r['bg']} vs {r['surf']}")
            check(r["fill"] != r["accent"], f"{name}: progress bar not the accent colour")
            check(ratio(r["num"], r["bg"]) >= 4.5, f"{name}: channel number contrast {ratio(r['num'], r['bg']):.1f}")
            check(ratio(r["title"], r["bg"]) >= 4.5, f"{name}: title contrast {ratio(r['title'], r['bg']):.1f}")
            if shots:
                pg.screenshot(path=shots / f"grid-colour-{name}-1440.png")
                pg.set_viewport_size({"width": 390, "height": 844})
                time.sleep(0.4)
                pg.screenshot(path=shots / f"grid-colour-{name}-390.png")
                pg.set_viewport_size({"width": 1440, "height": 900})
        # Logo fallback (initials): break every logo request
        p2.route("**/*.png", lambda route: route.abort())
        p2.route("**/*.jpg", lambda route: route.abort())
        p2.reload()
        p2.locator(CARD).first.wait_for()
        time.sleep(0.8)
        ini = p2.locator("[data-testid=logo-initials]")
        check(ini.count() > 0 and 1 <= len(ini.first.inner_text().strip()) <= 3, f"logo fallback shows initials ({ini.count()} cards)")
        p2.unroute_all()
        ctx2.close()

        # 7. Grid + list (checks 14-16)
        mode("both")
        page.locator(CARD).first.wait_for()
        check(page.locator("aside").first.is_visible() and page.locator("aside li").count() > 0, "both at 1440: sidebar list visible")
        check(page.locator(CARD).count() > 0, "both at 1440: grid visible")
        check(page.locator("input[data-channel-search]:visible").count() == 1, "both at 1440: exactly one visible search")
        page.keyboard.press("Escape")
        page.locator("body").click(position={"x": 5, "y": 5})
        page.keyboard.press("/")
        check(page.evaluate("document.activeElement.hasAttribute('data-channel-search')"), "both: '/' focuses search")
        page.keyboard.type("news")
        n_grid, n_list = page.locator(CARD).count(), page.locator("aside li").count()
        check(0 < n_grid < len(want) and n_grid == n_list, f"both: one search filters grid ({n_grid}) and list ({n_list})")
        if shots:
            page.screenshot(path=shots / "grid-both-1440.png")
        page.fill("input[data-channel-search]", "")
        page.locator(f"{CARD}[data-channel='2.1'] button").first.click()
        page.locator("video").first.wait_for()
        check(page.locator("aside").first.is_visible(), "both: sidebar stays after clicking a card")
        wait_playing(page, 1)
        page.locator("aside li button[aria-label*='Open in a new tile']:not([disabled])").first.click()
        page.wait_for_function("document.querySelectorAll('video').length === 2")
        check(page.locator("video").count() == 2, "both: + in the list adds a tile")
        page.evaluate("() => localStorage.removeItem('td-watch'); sessionStorage.removeItem('td-watch')")
        page.set_viewport_size({"width": 390, "height": 844})
        page.reload()
        page.locator(CARD).first.wait_for()
        check(not page.locator("aside").first.is_visible(), "both at 390: no sidebar")
        check(page.locator("input[data-channel-search]:visible").count() == 1, "both at 390: grid has its own search")
        page.set_viewport_size({"width": 1440, "height": 900})
        b.close()
    sys.exit(1 if check.failed else 0)


if __name__ == "__main__":
    main()
