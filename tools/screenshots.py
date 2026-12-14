"""Drive OTADeck in a real browser and capture the README screenshots.

Also acts as an end-to-end smoke test: it fails if a stream never reaches
the "playing" state.

    pip install playwright
    python tools/screenshots.py --url http://localhost:8000 --user admin --password admin --out docs/images

Run it against the fake HDHomeRun (see docker-compose.demo.yml) for
reproducible pictures. Uses the system Chromium if PLAYWRIGHT_CHROMIUM is set.
"""

from __future__ import annotations

import argparse
import os
import sys
import time
from pathlib import Path

from playwright.sync_api import Page, sync_playwright


def login(page: Page, url: str, user: str, password: str, new_password: str | None) -> None:
    page.goto(f"{url}/login")
    page.fill("#username", user)
    page.fill("#password", password)
    page.click("button:has-text('Sign in')")
    page.wait_for_url(f"{url}/")
    # First run forces a password change.
    page.wait_for_load_state("networkidle")
    if page.locator("text=Choose a new password").count() > 0:
        if not new_password:
            sys.exit("Account requires a password change — pass --new-password")
        page.fill("#cur", password)
        page.fill("#new", new_password)
        page.fill("#conf", new_password)
        page.click("button:has-text('Save password')")
        page.locator("text=Choose a new password").wait_for(state="detached")


def wait_playing(page: Page, count: int, timeout: float = 40) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        playing = page.evaluate(
            "() => [...document.querySelectorAll('video')].filter(v => v.readyState >= 3 && !v.paused && v.currentTime > 0.5).length"
        )
        if playing >= count:
            return
        time.sleep(0.5)
    errors = page.locator("text=Try again").count()
    raise SystemExit(f"Only {playing}/{count} streams playing after {timeout}s ({errors} tiles in error)")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--user", default="admin")
    ap.add_argument("--password", default="admin")
    ap.add_argument("--new-password", default=None)
    ap.add_argument("--out", default="docs/images")
    args = ap.parse_args()
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)

    with sync_playwright() as p:
        browser = p.chromium.launch(
            executable_path=os.getenv("PLAYWRIGHT_CHROMIUM") or None,
            args=["--autoplay-policy=no-user-gesture-required"],
        )

        # ── Desktop ──────────────────────────────────────────────────────────
        ctx = browser.new_context(viewport={"width": 1440, "height": 900}, device_scale_factor=1, color_scheme="dark")
        page = ctx.new_page()
        console_errors: list[str] = []
        page.on("console", lambda m: m.type == "error" and console_errors.append(m.text))

        page.goto(f"{args.url}/login")
        page.screenshot(path=out / "login.png")
        login(page, args.url, args.user, args.password, args.new_password)
        password = args.new_password or args.password

        page.evaluate("() => { localStorage.removeItem('td-watch'); sessionStorage.removeItem('td-watch') }")
        page.reload()
        page.locator("[data-testid=channel-grid] >> text=NEWS 5").wait_for()
        page.screenshot(path=out / "grid.png")  # the "What's on now" grid

        # Single channel: tap its box
        page.locator("[data-testid=channel-card][data-channel='5.1']").locator("button").first.click()
        page.locator("aside li", has_text="NEWS 5").wait_for()
        wait_playing(page, 1)
        page.mouse.move(500, 400)
        time.sleep(1)
        page.screenshot(path=out / "watch-single.png")

        # Four at once: + on three more channels
        for name in ("KDEV-HD", "KLAB", "NATURE"):
            page.locator("aside li", has_text=name).get_by_label("Open in a new tile").click()
        wait_playing(page, 4, timeout=60)
        page.mouse.move(400, 300)
        time.sleep(2)
        page.screenshot(path=out / "watch-quad.png")

        # Gear menu on the second tile
        tile2 = page.locator("[role=group]").nth(1)
        tile2.hover()
        tile2.get_by_role("button", name="Settings").click()
        page.get_by_role("menu").first.wait_for()
        time.sleep(0.5)
        page.screenshot(path=out / "watch-menu.png")
        page.keyboard.press("Escape")

        page.click("nav:visible >> text=Guide")
        page.locator("text=Morning Report").first.wait_for()
        time.sleep(1)
        page.screenshot(path=out / "guide.png")
        # Details dialog with the show picture
        page.locator("button:has(span:text-is('Morning Report'))").first.click()
        page.get_by_test_id("detail-art").wait_for()
        time.sleep(0.5)
        page.screenshot(path=out / "guide-details.png")
        page.keyboard.press("Escape")

        page.click("nav:visible >> text=Settings")
        page.locator("aside >> text=HDHomeRun").click()  # Settings → Admin → HDHomeRun
        page.locator("text=IP address or hostname").wait_for()
        time.sleep(6)  # tuner status poll
        page.screenshot(path=out / "settings.png")
        page.goto(f"{args.url}/settings/appearance")
        page.locator("text=Retro TV").first.wait_for()
        time.sleep(1)
        page.screenshot(path=out / "settings-appearance.png")
        page.go_back()

        # Backup (admin): the download is a zip
        page.locator("aside >> text=Backup").click()
        with page.expect_download() as dl:
            page.click("text=Download backup")
        assert dl.value.suggested_filename.endswith(".zip"), dl.value.suggested_filename

        # Other apps: create links, show the M3U/XMLTV section
        page.locator("aside >> text=Other apps").click()
        create = page.locator("button:has-text('Create my links')")
        links = page.locator("text=All channels (M3U playlist)")
        create.or_(links).first.wait_for()  # the section loads its state first
        if create.count():  # on a second run against the same instance the links already exist
            create.click()
        page.locator("text=All channels (M3U playlist)").wait_for()
        page.click("text=Link for a single channel")
        time.sleep(0.5)
        page.screenshot(path=out / "settings-apps.png")

        # Help
        page.click("nav:visible >> text=Help")
        page.locator("text=Getting started").first.wait_for()
        page.screenshot(path=out / "help.png")

        # Light theme
        page.click("nav:visible >> text=Watch")
        wait_playing(page, 4, timeout=60)
        page.get_by_label("Toggle theme").click()
        page.mouse.move(400, 300)
        time.sleep(2)
        page.screenshot(path=out / "watch-quad-light.png")
        page.click("nav:visible >> text=Guide")
        page.locator("text=Morning Report").first.wait_for()
        time.sleep(1)
        page.screenshot(path=out / "guide-light.png")
        page.click("nav:visible >> text=Watch")
        page.get_by_label("Toggle theme").click()

        # Retro TV mode: one tile, caught while the green channel number is still on screen (3 s).
        page.evaluate("() => { localStorage.setItem('td-retro', '1'); localStorage.setItem('td-retro-knobs', '1'); localStorage.removeItem('td-watch'); sessionStorage.removeItem('td-watch') }")
        page.reload()
        page.locator("[data-testid=channel-card]", has_text="KDEV-HD").locator("button").first.click()
        deadline = time.time() + 40
        while time.time() < deadline and not page.evaluate(
            "() => [...document.querySelectorAll('video')].some(v => v.readyState >= 3 && v.currentTime > 0.2)"
        ):
            time.sleep(0.1)
        page.mouse.move(500, 400)
        page.screenshot(path=out / "retro.png")
        # Retro TV with the front-panel knobs (fullscreen)
        page.get_by_label("Fullscreen").click()
        page.get_by_test_id("tv-knobs").wait_for(timeout=5000)
        page.mouse.move(700, 450)
        time.sleep(1)
        page.screenshot(path=out / "retro-knobs.png")
        page.keyboard.press("Escape")
        page.evaluate("() => { localStorage.removeItem('td-retro'); localStorage.removeItem('td-retro-knobs') }")

        # Free the tuners before the phone session.
        page.evaluate("() => { localStorage.removeItem('td-watch'); sessionStorage.removeItem('td-watch') }")
        # The page can re-open tiles while it reloads and never says goodbye when it navigates away, which
        # would hold tuners for ~30 s and starve the phone session: stop whatever is left, wait for idle.
        deadline = time.time() + 30
        while time.time() < deadline:
            state = ctx.request.get(f"{args.url}/api/streams").json()
            for st in state.get("streams", []):
                ctx.request.delete(f"{args.url}/api/streams/{st['id']}")
            if not state.get("streams") and not state.get("tuners_in_use"):
                break
            time.sleep(1)
        page.goto("about:blank")
        ctx.close()
        time.sleep(2)

        # ── Phone ────────────────────────────────────────────────────────────
        phone = browser.new_context(
            **p.devices["Pixel 7"],
            color_scheme="dark",
        )
        page = phone.new_page()
        login(page, args.url, args.user, password, None)
        page.evaluate("() => { localStorage.removeItem('td-watch'); sessionStorage.removeItem('td-watch') }")
        page.reload()
        page.locator("[data-testid=channel-card]", has_text="NEWS 5").wait_for()
        time.sleep(0.5)
        page.screenshot(path=out / "mobile-channels.png")  # the grid, one column
        page.locator("[data-testid=channel-card]", has_text="SPORTS 9").locator("button").first.click()
        sheet = page.locator("div.rounded-t-2xl")
        wait_playing(page, 1)
        page.click("button:has-text('Channels')")
        sheet.locator("li", has_text="WTST-HD").get_by_label("Open in a new tile").click()
        wait_playing(page, 2)
        page.locator("video").first.click()
        time.sleep(1)
        page.screenshot(path=out / "mobile-watch.png")
        page.click("nav:visible >> text=Guide")
        page.locator("text=Morning Report").first.wait_for()
        time.sleep(1)
        page.screenshot(path=out / "mobile-guide.png")
        page.evaluate("() => { localStorage.removeItem('td-watch'); sessionStorage.removeItem('td-watch') }")
        page.goto("about:blank")
        phone.close()
        browser.close()

    if console_errors:
        print("Console errors:\n  " + "\n  ".join(console_errors))
    print(f"Screenshots written to {out}/")


if __name__ == "__main__":
    main()
