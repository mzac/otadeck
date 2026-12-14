"""Browser check for the tile controls: Stop at the top-right, the gear menu, dialog basics.

Needs Playwright + Chromium and the fake tuner (2+ tuners):
python tools/check_tile_controls.py --url http://127.0.0.1:8511 --password testpass123
"""

import argparse
import sys
import time

from playwright.sync_api import sync_playwright

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from check_keyboard import wait_for  # noqa: E402
from screenshots import login, wait_playing  # noqa: E402

STATE = "JSON.parse(sessionStorage.getItem('td-watch')).state"


def streams(page, url) -> list:
    return page.request.get(f"{url}/api/streams").json()["streams"]


def current_time(page, i):
    return page.evaluate(f"document.querySelectorAll('video')[{i}].currentTime")


def tile_box(page, i):
    return page.locator("[role=group][aria-label*=','] ").nth(i).bounding_box()


def check_viewport(p, args, width: int, height: int, phone: bool) -> None:
    b = p.chromium.launch(executable_path=args.chromium, args=["--autoplay-policy=no-user-gesture-required"])
    ctx = b.new_context(viewport={"width": width, "height": height}, has_touch=phone, is_mobile=phone)
    ctx.add_init_script("if (!localStorage.getItem('td-grid')) localStorage.setItem('td-grid', 'off')")  # the What's-on grid hides the channel list
    page = ctx.new_page()
    login(page, args.url, "admin", args.password, "x-pass-12345")
    deadline = time.time() + 45
    while streams(page, args.url) and time.time() < deadline:  # leftovers of an earlier run are reaped after ~30 s
        time.sleep(1)
    page.evaluate("sessionStorage.clear(); localStorage.removeItem('td-watch')")
    page.reload()
    page.wait_for_load_state("networkidle")

    def open_channel(n):
        if phone:
            page.get_by_role("button", name="Channels").first.click()
            page.locator("[role=dialog] li button").nth(n).click()
        else:
            page.locator("aside li button").nth(n).click()

    def add_channel(n):
        if phone:
            page.get_by_role("button", name="Channels").first.click()
            page.locator("[role=dialog] [aria-label^='Open in a new tile']").nth(n).click()
            page.keyboard.press("Escape")
        else:
            page.locator("[aria-label^='Open in a new tile']:visible").nth(n).click()

    open_channel(0)
    wait_playing(page, 1)

    # Stop is in the top-right quadrant, in the tile; no Stop in the bottom bar.
    tile = page.locator("[role=group]").first
    tile.hover()
    stop = tile.get_by_role("button", name="Stop", exact=False).first
    tb, sb = tile.bounding_box(), stop.bounding_box()
    assert sb["x"] + sb["width"] / 2 > tb["x"] + tb["width"] / 2, "stop must be on the right half"
    assert sb["y"] + sb["height"] / 2 < tb["y"] + tb["height"] / 2, "stop must be in the top half"
    assert tile.get_by_role("button", name="Stop").count() == 1
    assert tile.get_by_role("button", name="Settings").count() == 1

    # Two tiles: gear menu on tile 2.
    add_channel(2)
    wait_playing(page, 2)
    tiles = page.locator("[role=group]")
    t1, t2 = tiles.nth(0), tiles.nth(1)
    t2.hover()
    gear = t2.get_by_role("button", name="Settings")
    gear.click()
    menu = page.get_by_role("menu").first
    menu.wait_for()
    for name in ("Quality", "Captions", "Stats for nerds", "Move"):
        assert menu.get_by_role("menuitem", name=name).count() + menu.get_by_role("menuitemcheckbox", name=name).count() == 1, name
    assert phone == (page.locator("[role=dialog][aria-modal=true]").count() == 1), "sheet on phone only"
    if phone:
        assert page.evaluate("document.body.style.overflow") == "hidden", "sheet locks body scroll"
    # Focus moved into the menu.
    assert page.evaluate("!!document.activeElement.closest('[role=menu]')"), "focus must move into the menu"

    # Esc closes and returns focus to the gear.
    page.keyboard.press("Escape")
    page.get_by_role("menu").wait_for(state="detached")
    assert page.evaluate("document.activeElement?.getAttribute('aria-label')") == "Settings", "focus returns to gear"
    assert page.evaluate("document.body.style.overflow") != "hidden"

    # Stats toggle.
    gear.click()
    page.get_by_role("menuitemcheckbox", name="Stats for nerds").click()
    wait_for(page, "document.querySelectorAll('[data-testid=stats-overlay]').length === 1", "stats shown")
    page.keyboard.press("Escape")
    t2.hover()
    gear.click()
    page.get_by_role("menuitemcheckbox", name="Stats for nerds").click()
    wait_for(page, "document.querySelectorAll('[data-testid=stats-overlay]').length === 0", "stats hidden")
    page.keyboard.press("Escape")

    # Quality on tile 2 restarts only tile 2.
    before = current_time(page, 0)
    sid_before = {s["channel"]: s["id"] for s in streams(page, args.url)}
    t2.hover()
    gear.click()
    page.get_by_role("menuitem", name="Quality").click()
    page.get_by_role("menuitemradio", name="Low · 360p").click()
    wait_for(page, f"{STATE}.tiles[1].quality === 'low'", "quality stored on tile 2")
    assert page.evaluate(f"{STATE}.tiles[0].quality") is None
    time.sleep(2)
    wait_playing(page, 2)
    assert current_time(page, 0) > before + 1, "tile 1 kept playing"
    now = {s["channel"]: s["id"] for s in streams(page, args.url)}
    ch1, ch2 = page.evaluate(f"{STATE}.tiles.map(t => t.channel)")
    assert now[ch1] == sid_before[ch1], "tile 1 stream untouched"
    assert page.evaluate("document.querySelector('[role=menu]')") is None

    # Move: swap the two tiles.
    t2.hover()
    gear.click()
    page.get_by_role("menuitem", name="Move").click()
    page.get_by_role("menuitem", name="Move left").click()
    wait_for(page, f"{STATE}.tiles[0].channel === '{ch2}'", "tile moved first")
    wait_playing(page, 2)

    # Keyboard: Tab reaches Stop and the gear; shortcuts still work.
    tiles.first.focus()
    seen = set()
    for _ in range(14):
        page.keyboard.press("Tab")
        seen.add(page.evaluate("document.activeElement?.getAttribute('aria-label') || ''"))
    assert any(x.startswith("Stop ") for x in seen), seen
    assert "Settings" in seen, seen
    page.evaluate("document.activeElement.blur()")
    page.keyboard.press("1")
    page.keyboard.press("i")
    wait_for(page, "document.querySelectorAll('[data-testid=stats-overlay]').length === 1", "i still works")
    page.keyboard.press("i")

    # Stop on tile 2 releases its tuner and leaves tile 1 running.
    tiles.nth(1).hover()
    tiles.nth(1).get_by_role("button", name="Stop", exact=False).first.click()
    wait_for(page, "document.querySelectorAll('video').length === 1", "tile removed")
    deadline = time.time() + 10
    while time.time() < deadline and len(streams(page, args.url)) != 1:
        time.sleep(0.3)
    assert len(streams(page, args.url)) == 1, ("tuner released", streams(page, args.url))

    # Dialog basics on the channels sheet / guide detail: roles + focus return.
    if phone:
        btn = page.get_by_role("button", name="Channels").first
        btn.click()
        d = page.locator("[role=dialog][aria-modal=true]")
        d.wait_for()
        assert d.get_attribute("aria-label") == "Channels"
        page.keyboard.press("Escape")
        d.wait_for(state="detached")
        assert page.evaluate("document.activeElement?.textContent?.trim()") == "Channels", "focus returns to Channels button"
    page.goto(f"{args.url}/guide")
    page.wait_for_load_state("networkidle")
    cell = page.locator("button.absolute.inset-y-0").first
    if cell.count():
        cell.click()
        d = page.locator("[role=dialog][aria-modal=true]")
        d.wait_for()
        assert d.get_attribute("aria-label")
        page.keyboard.press("Escape")
        d.wait_for(state="detached")
        assert page.evaluate("document.activeElement === document.body") is False, "focus returned after guide dialog"
    # Change-password modal: role, label, focus in, Esc closes, focus back on the trigger.
    page.goto(f"{args.url}/settings/account")
    page.wait_for_load_state("networkidle")
    page.get_by_role("button", name="Password").click()
    d = page.locator("[role=dialog][aria-modal=true]")
    d.wait_for()
    assert d.get_attribute("aria-labelledby") and page.evaluate("!!document.activeElement.closest('[role=dialog]')")
    page.keyboard.press("Escape")
    d.wait_for(state="detached")
    assert page.evaluate("document.activeElement?.textContent?.trim()") == "Password", "focus returns to Password button"
    b.close()
    print(f"tile controls OK at {width}x{height}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--password", required=True)
    ap.add_argument("--chromium", default="/usr/bin/chromium")
    args = ap.parse_args()
    with sync_playwright() as p:
        check_viewport(p, args, 1440, 900, False)
        check_viewport(p, args, 390, 844, True)


if __name__ == "__main__":
    main()
