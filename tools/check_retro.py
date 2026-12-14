"""Browser check for Settings -> Appearance and Retro TV mode (needs Playwright + Chromium, fake tuner).

python tools/check_retro.py --url http://127.0.0.1:8521 --password testpass123 [--shot retro.png]

Also (design D checks 1-9): Classic default, presets/Custom, slider 0 removes its layer, hold slips,
reduced motion, no-stream preview, <video> survives preset changes, phone layout, layer budget with 4 tiles.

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


def fx(page) -> dict:
    return page.evaluate("JSON.parse(localStorage.getItem('td-retro-fx') || 'null')")


def set_fx(page, **values) -> None:
    """Change stored effect values from this page's own Settings controls (sliders by id)."""
    for k, v in values.items():
        page.locator(f"#fx-{k}").fill(str(v))


def check_settings(ctx, url: str) -> None:
    """Checks 1, 2, 3, 5, 6, 8 and the hold-spacing half of 4: Settings only, no stream, no tuner."""
    page = ctx.new_page()
    reqs: list[str] = []
    page.on("request", lambda r: reqs.append(f"{r.method} {r.url}"))
    page.goto(f"{url}/settings/appearance")
    page.evaluate("localStorage.removeItem('td-retro-fx'); localStorage.setItem('td-retro','1')")
    page.reload()
    # 1: Classic when only td-retro exists, and it equals today's look
    assert page.get_by_role("button", name="Classic").get_attribute("aria-pressed") == "true"
    scr = page.get_by_test_id("retro-screen")
    layers = page.get_by_test_id("retro-glass").get_attribute("data-layers")
    assert layers == "scan curve", layers
    assert scr.evaluate("e => e.style.getPropertyValue('--fx-scan')") == "0.5"
    assert page.get_by_test_id("retro-noise").count() == 1 and page.get_by_test_id("retro-flicker").count() == 0
    # 2: presets store the table values, sliders switch to Custom
    page.get_by_role("button", name="Worn 70s set").click()
    st = fx(page)
    assert (
        st["preset"] == "worn"
        and st["values"]["scan"] == 40
        and st["values"]["vhold"] == 30
        and st["values"]["color"] == "warm"
    ), st
    page.locator("[data-testid=retro-customize] summary").click()
    set_fx(page, scan=70)
    st = fx(page)
    assert st["preset"] == "custom" and st["values"]["scan"] == 70 and st["values"]["glow"] == 60, st
    assert page.get_by_role("button", name="Worn 70s set").get_attribute("aria-pressed") == "false"
    # 3: slider 0 removes its layer, 100 adds it with --fx-* = 1
    set_fx(page, mask=0)
    assert "mask" not in page.get_by_test_id("retro-glass").get_attribute("data-layers")
    set_fx(page, mask=100)
    assert "mask" in page.get_by_test_id("retro-glass").get_attribute("data-layers")
    assert scr.evaluate("e => e.style.getPropertyValue('--fx-mask')") == "1"
    set_fx(page, flicker=0, snow=0, scan=0, curve=0, mask=0)
    assert page.get_by_test_id("retro-flicker").count() == 0 and page.get_by_test_id("retro-noise").count() == 0
    assert page.get_by_test_id("retro-glass").count() == 0
    set_fx(page, flicker=100, snow=100)
    assert page.get_by_test_id("retro-flicker").count() == 1 and page.get_by_test_id("retro-noise").count() == 1
    # 6: the preview opens no stream; Change channel shows the OSD
    page.get_by_role("button", name="Classic").click()
    page.get_by_role("button", name="Change channel").click()
    page.get_by_test_id("retro-osd").wait_for(timeout=1000)
    assert not [u for u in reqs if (u.startswith("POST") and "/api/streams" in u) or ".m3u8" in u or "/hls/" in u], reqs
    # 4 (spacing): hold at 100, fake clock, random slips never closer than 8 s
    page.clock.install()
    page.reload()
    page.locator("[data-testid=retro-customize] summary").click()
    set_fx(page, vhold=100)
    page.evaluate("""() => { window.__slips = []; const pic = document.querySelector('[data-testid=retro-picture]');
        new MutationObserver(() => { if (pic.dataset.slip) window.__slips.push(Date.now()) })
        .observe(pic, {attributes: true, attributeFilter: ['data-slip']}) }""")
    for _ in range(200):
        page.clock.run_for(1000)
    times = page.evaluate("window.__slips")
    assert len(times) >= 5, times
    gaps = [b - a for a, b in zip(times, times[1:])]
    assert min(gaps) >= 8000, gaps
    print("settings: classic, presets, custom, sliders, preview, slip spacing ok")
    page.close()

    # 5: reduced motion
    page = ctx.new_page()
    page.emulate_media(reduced_motion="reduce")
    page.goto(f"{url}/settings/appearance")
    page.get_by_role("button", name="Worn 70s set").click()
    page.locator("[data-testid=retro-customize] summary").click()
    set_fx(page, vhold=100, hhold=100, flicker=100, vhs=100)
    page.get_by_role("button", name="Change channel").click()
    page.get_by_test_id("retro-reduced-note").wait_for()
    time.sleep(1.5)
    assert page.evaluate("document.querySelector('[data-testid=retro-picture]').dataset.slip") is None
    for sel in (".retro-noise", ".retro-picture", ".retro-glass"):
        an = page.locator(sel).first.evaluate("e => getComputedStyle(e).animationName")
        assert an == "none", (sel, an)
    for sel in (".retro-flicker", ".retro-track", ".retro-warm", ".retro-burst"):
        n = page.locator(sel).count()
        assert n == 0 or page.locator(sel).first.evaluate("e => getComputedStyle(e).display") == "none", sel
    page.close()
    print("settings: reduced motion ok")

    # 8: phone layout
    ph = ctx.browser.new_context(viewport={"width": 390, "height": 844}, color_scheme="dark")
    page = ph.new_page()
    login(page, url, "admin", ARGS.password, None)
    page.goto(f"{url}/settings/appearance")
    page.evaluate("localStorage.setItem('td-retro','1')")
    page.reload()
    page.locator("[data-testid=retro-customize] summary").click()
    assert page.evaluate("document.documentElement.scrollWidth <= window.innerWidth"), "horizontal scroll"
    assert page.locator("#fx-scan").bounding_box()["height"] >= 40
    page.locator("#fx-vhs").scroll_into_view_if_needed()
    page.evaluate(
        "window.scrollBy(0, 300); document.querySelectorAll('*').forEach(e => { if (e.scrollHeight > e.clientHeight + 50) e.scrollTop += 300 })"
    )
    time.sleep(0.2)
    pv = page.get_by_test_id("retro-preview").bounding_box()
    top = page.get_by_test_id("retro-preview").evaluate(
        "e => { let p = e.parentElement; while (p && !/(auto|scroll)/.test(getComputedStyle(p).overflowY)) p = p.parentElement; return p.getBoundingClientRect().top }"
    )
    assert -1 <= pv["y"] - top < 24 and pv["height"] > 100, (pv, top)
    ph.close()
    print("settings: phone layout ok")


ARGS = None


def main() -> None:
    global ARGS
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", required=True)
    ap.add_argument("--chromium", default="/usr/bin/chromium")
    ap.add_argument("--shot", help="save a Retro TV screenshot here")
    args = ap.parse_args()
    ARGS = args
    with sync_playwright() as p:
        b = p.chromium.launch(executable_path=args.chromium, args=["--autoplay-policy=no-user-gesture-required"])
        ctx = b.new_context(viewport={"width": 1440, "height": 900}, color_scheme="dark")
        page = ctx.new_page()
        login(page, args.url, args.user, args.password, "x-pass-12345")

        # ── Appearance: position + theme ─────────────────────────────────────
        page.goto(f"{args.url}/settings/appearance")
        labels = [
            t.strip()
            for t in page.locator(
                "aside[aria-label='Settings sections'] a, aside[aria-label='Settings sections'] button"
            ).all_inner_texts()
        ]
        general = [
            l for l in labels if any(k in l for k in ("Account", "Appearance", "Other apps", "Playback", "Updates"))
        ]
        names = [
            next(k for k in ("Account", "Appearance", "Other apps", "Playback", "Updates") if k in l) for l in general
        ]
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
        for tid in ("retro-screen", "retro-glass", "retro-noise"):  # Classic: no mask, flicker, VHS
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

        check_settings(ctx, args.url)

        # 7: the same <video> survives toggling retro and changing presets (another tab changes the settings)
        page.reload()
        page.locator("video").first.wait_for()
        wait_playing(page, 1)
        page.evaluate("window.__v = document.querySelector('video')")
        ctl = ctx.new_page()
        ctl.goto(f"{args.url}/settings/appearance")
        for change in (
            "ctl.get_by_role('button', name='VHS night').click()",
            "ctl.uncheck('#retro')",
            "ctl.check('#retro')",
            "ctl.get_by_role('button', name='Worn 70s set').click()",
        ):
            eval(change)
            time.sleep(0.4)
            assert page.evaluate("window.__v === document.querySelector('video') && !window.__v.paused"), change
        # 4: with V-hold up, a channel change rolls the picture for under a second
        page.evaluate(
            """() => { window.__roll = []; const pic = document.querySelector('[data-testid=retro-picture]');
            new MutationObserver(() => window.__roll.push([performance.now(), pic.dataset.slip || ''])).observe(pic, {attributes: true, attributeFilter: ['data-slip']}) }"""
        )
        page.locator("aside li", has_text="NEWS 5").locator("button").first.click()
        time.sleep(1.5)
        roll = page.evaluate("window.__roll")
        assert roll and roll[0][1] == "v" and roll[1][1] == "" and roll[1][0] - roll[0][0] < 1000, roll
        page.evaluate("window.__v = document.querySelector('video')")
        print("video survives, v-hold roll on channel change ok")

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
        # 9: layer budget with everything at 100 (set from the other tab), and no blur when compact
        ctl.get_by_role("button", name="Classic").click()
        ctl.locator("[data-testid=retro-customize] summary").click()
        set_fx(ctl, scan=100, mask=100, glow=100, curve=100, snow=100, flicker=100, vhold=100, hhold=100, vhs=100)
        time.sleep(0.5)
        screens = page.get_by_test_id("retro-screen")
        assert screens.count() == 4
        for i in range(4):
            n = screens.nth(i).locator(".retro-layer").count()
            assert n <= 4, n
            f = screens.nth(i).locator("video").evaluate("v => v.style.filter")
            assert f and "blur" not in f, f
        print("layer budget ok")
        page.evaluate("() => { localStorage.removeItem('td-watch'); sessionStorage.removeItem('td-watch') }")
        page.goto("about:blank")
        ctx.close()
        b.close()
    print("retro ok")


if __name__ == "__main__":
    main()
