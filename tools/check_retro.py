"""Browser check for Settings -> Appearance and Retro TV mode (needs Playwright + Chromium, fake tuner).

python tools/check_retro.py --url http://127.0.0.1:8521 --password testpass123 [--shot retro.png]

Covers: Appearance menu position, Theme "Match device" following prefers-color-scheme live,
Retro TV (4:3 box, overlay layers, green channel number for ~3 s, captions above the effect,
reduced motion, per-device persistence) and, with 4 tiles, that the effect causes no long tasks.
"""

import argparse
import sys
import time

from playwright.sync_api import sync_playwright

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from screenshots import login, wait_playing  # noqa: E402


def is_light(page) -> bool:
    return page.evaluate("document.documentElement.classList.contains('light')")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", required=True)
    ap.add_argument("--chromium", default="/usr/bin/chromium")
    ap.add_argument("--shot", help="save a Retro TV screenshot here")
    args = ap.parse_args()
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=args.chromium, args=["--autoplay-policy=no-user-gesture-required"])
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark")
        page = ctx.new_page()
        login(page, args.url, args.user, args.password, "x-pass-12345")

        # ── Appearance: position + theme ─────────────────────────────────────
        page.goto(f"{args.url}/settings/appearance")
        labels = [t.strip() for t in page.locator("aside[aria-label='Settings sections'] a, aside[aria-label='Settings sections'] button").all_inner_texts()]
        general = [l for l in labels if any(k in l for k in ("Account", "Appearance", "Other apps", "Playback", "Updates"))]
        names = [next(k for k in ("Account", "Appearance", "Other apps", "Playback", "Updates") if k in l) for l in general]
        assert names == sorted(names), names
        page.select_option("#theme", "system")
        assert not is_light(page)
        page.emulate_media(color_scheme="light")
        page.wait_for_function("document.documentElement.classList.contains('light')", timeout=2000)
        page.emulate_media(color_scheme="dark")
        page.wait_for_function("!document.documentElement.classList.contains('light')", timeout=2000)
        page.select_option("#theme", "dark")
        page.emulate_media(color_scheme="light")
        time.sleep(0.3)
        assert not is_light(page), "explicit Dark must not follow the device"
        page.select_option("#theme", "system")
        assert is_light(page)
        page.get_by_label("Toggle theme").click()  # header toggle stays in sync
        assert not is_light(page) and page.input_value("#theme") == "dark"
        page.select_option("#theme", "system")
        page.emulate_media(color_scheme="dark")
        print("appearance + theme ok")

        # ── Retro TV ─────────────────────────────────────────────────────────
        page.check("#retro")
        assert page.evaluate("localStorage.getItem('td-retro')") == "1"
        page.goto(args.url)
        page.locator("aside li", has_text="NEWS 5").first.wait_for()
        page.locator("aside li", has_text="KDEV-HD").locator("button").first.click()  # channel 2.1 in the fake lineup
        t0 = time.time()
        osd = page.get_by_test_id("retro-osd")
        osd.wait_for(timeout=1000)
        print("osd after", round(time.time() - t0, 2), "s:", osd.inner_text())
        color = osd.evaluate("e => getComputedStyle(e).color")
        r, g, bl = [int(x) for x in color[color.index("(") + 1 : -1].split(",")[:3]]
        assert g > 200 and g > r * 1.5 and g > bl * 1.5, color
        for tid in ("retro-screen", "retro-scanlines", "retro-noise", "retro-vignette"):
            assert page.get_by_test_id(tid).count() == 1, tid
        box = page.get_by_test_id("retro-screen").bounding_box()
        vbox = page.locator("video").first.bounding_box()
        assert abs(box["width"] / box["height"] - 4 / 3) < 0.02, box
        assert abs(vbox["width"] / vbox["height"] - 4 / 3) < 0.02, vbox
        assert page.locator("video").first.evaluate("v => getComputedStyle(v).objectFit") == "cover"
        osd.wait_for(state="detached", timeout=4500)
        assert time.time() - t0 < 4.6
        print("retro layers + osd ok")
        wait_playing(page, 1)
        if args.shot:
            page.locator("aside li", has_text="NEWS 5").locator("button").first.click()  # change -> OSD + static
            time.sleep(1.0)
            page.screenshot(path=args.shot)

        # reduced motion: no animation on the effect
        page.emulate_media(reduced_motion="reduce")
        anim = page.get_by_test_id("retro-noise").evaluate("e => getComputedStyle(e).animationName")
        assert anim == "none", anim
        page.emulate_media(reduced_motion="no-preference")
        anim = page.get_by_test_id("retro-noise").evaluate("e => getComputedStyle(e).animationName")
        assert anim == "retro-grain", anim
        print("reduced motion ok")

        # persists on this device
        page.reload()
        page.get_by_test_id("retro-screen").first.wait_for()
        other = b.new_context(viewport={"width": 1440, "height": 900})
        op = other.new_page()
        login(op, args.url, args.user, args.password, None)
        op.locator("aside li", has_text="NEWS 5").first.wait_for()
        op.locator("aside li", has_text="NEWS 5").locator("button").first.click()
        op.locator("video").first.wait_for(state="attached")
        assert op.get_by_test_id("retro-screen").count() == 0, "fresh device must default to off"
        other.close()
        print("persistence ok")

        # ── 4 tiles: no long tasks from the effect ───────────────────────────
        for name in ("KDEV-HD", "KLAB", "NATURE"):
            page.locator("aside li", has_text=name).get_by_label("Open in a new tile").click()
        wait_playing(page, 4, timeout=60)
        time.sleep(3.5)  # let OSDs end
        page.evaluate(
            """() => { window.__long = []; new PerformanceObserver(l => l.getEntries().forEach(e => window.__long.push(e.duration)))
            .observe({entryTypes: ['longtask']}) }"""
        )
        time.sleep(6)
        long = page.evaluate("window.__long")
        print("long tasks in 6 s with 4 retro tiles:", long)
        assert not [d for d in long if d > 100], long
        page.evaluate("() => { localStorage.removeItem('td-watch'); sessionStorage.removeItem('td-watch') }")
        page.goto("about:blank")
        ctx.close()
        b.close()
    print("retro ok")


if __name__ == "__main__":
    main()
