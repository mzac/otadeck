"""Browser check: several people at once (needs Playwright + Chromium or Firefox, fake tuner, guest access on).

An admin, a viewer and a guest (phone size) watch one channel in three browser contexts:
- a channel nobody was watching starts within 6 s and never jumps back (currentTime never decreases; it eases into sync)
- one tuner, "3 watching", and the three pictures within 150 ms of each other
- the guest can't open a second channel (+ disabled, API 429)
- the viewer gets 403 from admin endpoints and never sees the Users page
- the admin stops the viewer's stream from Active streams: the viewer is told why within seconds, nothing restarts

python tools/check_multiuser.py --url http://127.0.0.1:8591 --password admin-pass --browser firefox
(`python -m playwright install firefox` first; Chromium uses --chromium, default /usr/bin/chromium)
"""

from __future__ import annotations

import argparse
import json
import sys
import time

from playwright.sync_api import Page, sync_playwright

sys.path.insert(0, __file__.rsplit("/", 1)[0])
from screenshots import login, wait_playing  # noqa: E402

VIEWER, VIEWER_PW = "mu-viewer", "mu-viewer-pass-1"
CHANNEL, NAME = "5.1", "NEWS 5"

# Records any decrease of a <video>'s currentTime (a seek over what was already shown) in window.__jumps.
JUMPS = """
window.__jumps = [];
setInterval(() => document.querySelectorAll('video').forEach(v => {
  if (v.__lt != null && v.__src === v.currentSrc && !v.seeking && v.currentTime < v.__lt - 0.05)
    window.__jumps.push([+v.__lt.toFixed(2), +v.currentTime.toFixed(2)]);
  v.__lt = v.currentTime; v.__src = v.currentSrc;
}), 250);
"""


def wait_for(page: Page, js: str, what: str, timeout: float = 15) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if page.evaluate(js):
            return
        time.sleep(0.25)
    raise AssertionError(f"timeout waiting for {what}")


def api(page: Page, method: str, path: str, url: str, data=None):
    r = page.request.fetch(f"{url}{path}", method=method, data=json.dumps(data) if data is not None else None,
                           headers={"content-type": "application/json"} if data is not None else None)
    try:
        return r.status, r.json()
    except Exception:  # noqa: BLE001
        return r.status, None


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--password", required=True, help="admin password")
    ap.add_argument("--browser", choices=("chromium", "firefox"), default="chromium")
    ap.add_argument("--chromium", default="/usr/bin/chromium")
    args = ap.parse_args()
    url = args.url.rstrip("/")
    with sync_playwright() as p:
        if args.browser == "firefox":
            b = p.firefox.launch(firefox_user_prefs={"media.autoplay.default": 0, "media.autoplay.blocking_policy": 0})
        else:
            b = p.chromium.launch(executable_path=args.chromium, args=["--autoplay-policy=no-user-gesture-required"])

        def ctx(phone=False):
            kw = {"viewport": {"width": 390, "height": 844} if phone else {"width": 1440, "height": 900}, "has_touch": phone}
            c = b.new_context(**kw)
            c.add_init_script("localStorage.setItem('td-test-hooks', '1'); sessionStorage.removeItem('td-watch'); localStorage.removeItem('td-watch')")
            c.add_init_script(JUMPS)
            return c

        a, v, g = ctx().new_page(), ctx().new_page(), ctx(phone=True).new_page()
        login(a, url, "admin", args.password, None)
        api(a, "PUT", "/api/settings", url, {"guest_access": True, "guest_tuners": 1})  # GUEST_ACCESS may lock it on
        api(a, "POST", "/api/users", url, {"username": VIEWER, "password": VIEWER_PW, "role": "viewer"})  # 409 if there
        api(a, "POST", f"/api/streams/channel/{CHANNEL}/stop", url)  # nobody watching: a fresh start
        login(v, url, VIEWER, VIEWER_PW, None)
        g.goto(f"{url}/login")
        g.get_by_role("button", name="Watch as guest").click()
        g.wait_for_url(f"{url}/")
        for pg in (a, v, g):
            pg.reload()
            pg.wait_for_load_state("networkidle")

        # 1. Fresh start, then the others join the same channel.
        a.locator(f"[data-testid=channel-card][data-channel='{CHANNEL}'] button").first.click()
        t0 = time.time()
        wait_playing(a, 1)
        ttff = time.time() - t0
        assert ttff < 6, f"first picture of a fresh channel took {ttff:.1f}s"
        print(f"time to first frame (fresh channel): {ttff:.1f}s")
        for pg in (v, g):
            pg.locator(f"[data-testid=channel-card][data-channel='{CHANNEL}'] button").first.click()
        wait_playing(v, 1)
        wait_playing(g, 1)
        s = api(a, "GET", "/api/streams", url)[1]
        assert s["tuners_in_use"] == 1 and s["viewers"] == 3, (s["tuners_in_use"], s["viewers"])
        wait_for(a, "[...document.querySelectorAll('[data-testid=live-badge]')].some(b => b.textContent.includes('3'))", "3 watching")
        print("same channel: 1 tuner, 3 watching")

        # 2. Synced: a fresh channel starts ahead of the shared delay and eases in (up to ~2 min), then the three
        # pictures are within 150 ms. Never a seek back on the way.
        t1 = time.time()
        wait_for(a, "(() => { const e = (window.__tdSync[0] || {}).errorMs; return e != null && Math.abs(e) < 150 })()",
                 "the first tile to ease into sync", timeout=150)
        print(f"eased into sync after {time.time() - t1:.0f}s")
        wait_for(v, "(() => { const e = (window.__tdSync[0] || {}).errorMs; return e != null && Math.abs(e) < 150 })()", "viewer in sync", 30)
        wait_for(g, "(() => { const e = (window.__tdSync[0] || {}).errorMs; return e != null && Math.abs(e) < 150 })()", "guest in sync", 30)
        time.sleep(2)
        spreads = []
        for _ in range(5):
            lags = [pg.evaluate("window.__tdSyncLive(0)")["lagMs"] for pg in (a, v, g)]
            spreads.append(max(lags) - min(lags))
            time.sleep(1)
        assert sorted(spreads)[2] < 150, spreads
        print("sync spread ms:", [round(x) for x in spreads])
        jumps = [pg.evaluate("window.__jumps") for pg in (a, v, g)]
        assert not any(jumps), f"picture jumped back: {jumps}"
        print("currentTime never decreased (no backward jumps)")

        # 3. Guest: one channel at a time.
        g.get_by_role("button", name="Channels").first.click()
        plus = g.locator("[role=dialog]").get_by_label("Open in a new tile: KDEV-HD")
        assert plus.is_disabled() or plus.get_attribute("aria-disabled") == "true", "guest + enabled"
        g.keyboard.press("Escape")
        code, body = api(g, "POST", "/api/streams", url, {"channel": "2.1"})
        assert code == 429, (code, body)
        print("guest limited to one channel")

        # 4. Viewer: no admin endpoints, no Users page.
        for m, path in (("GET", "/api/users"), ("GET", "/api/system/backup"), ("GET", "/api/tv/devices")):
            assert api(v, m, path, url)[0] == 403, path
        assert api(v, "PUT", "/api/settings", url, {"max_streams": 1})[0] == 403
        v2 = v.context.new_page()
        v2.goto(f"{url}/settings/users")
        v2.wait_for_load_state("networkidle")
        assert not v2.url.endswith("/settings/users") and v2.locator("a[href$='/settings/users']").count() == 0
        v2.close()
        print("viewer kept out of admin settings")

        # 5. Admin stops the viewer's stream from Active streams (in another tab: the admin keeps watching).
        a2 = a.context.new_page()
        a2.goto(f"{url}/settings/streams")
        a2.get_by_role("button", name=f"Stop {VIEWER}'s stream of {CHANNEL} {NAME}").click()
        v.locator("text=An admin stopped this stream.").wait_for(timeout=8000)
        time.sleep(4)
        assert not api(v, "GET", "/api/streams", url)[1]["streams"], "viewer stream restarted"
        assert v.evaluate("[...document.querySelectorAll('video')].every(x => x.paused)"), "picture plays on behind the error"
        wait_playing(a, 1, 5)
        wait_playing(g, 1, 5)
        print("admin stop: viewer told why, others keep watching")

        for pg in (a, g):
            for sid in [x["id"] for x in api(pg, "GET", "/api/streams", url)[1]["streams"]]:
                api(pg, "DELETE", f"/api/streams/{sid}", url)
        b.close()
    print(f"multi-user OK ({args.browser})")


if __name__ == "__main__":
    main()
