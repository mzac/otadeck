"""Browser E2E for two-factor sign-in (needs pyotp and Playwright).

    python tools/check_two_factor.py --url http://127.0.0.1:8501 --password testpass123
Run against a throwaway instance: it turns 2FA on for the admin and off again at the end.
"""

from __future__ import annotations

import argparse
import re

import pyotp
from playwright.sync_api import expect, sync_playwright

ap = argparse.ArgumentParser()
ap.add_argument("--url", required=True)
ap.add_argument("--password", required=True)
args = ap.parse_args()


def sign_in(page, code_for=None, recovery=None):
    page.goto(args.url + "/login")
    page.fill("#username", "admin")
    page.fill("#password", args.password)
    page.click("button:has-text('Sign in')")
    expect(page.get_by_test_id("code-step")).to_be_visible()
    if recovery:
        page.click("text=Use a recovery code")
        page.fill("#code", recovery)
    else:
        page.fill("#code", code_for())
    page.click("button:has-text('Verify')")


with sync_playwright() as p:
    browser = p.chromium.launch(executable_path="/usr/bin/chromium", args=["--autoplay-policy=no-user-gesture-required"])
    page = browser.new_page()
    page.goto(args.url + "/login")
    page.fill("#username", "admin")
    page.fill("#password", args.password)
    page.click("button:has-text('Sign in')")
    page.wait_for_selector("nav >> visible=true")

    page.goto(args.url + "/settings/account")
    page.click("button:has-text('Turn on')")
    secret = page.get_by_test_id("totp-secret").inner_text().strip()
    totp = pyotp.TOTP(secret)
    page.fill("#totp-confirm", totp.now())
    page.click("button:has-text('Turn on'):visible >> nth=-1")
    expect(page.get_by_test_id("recovery-codes")).to_be_visible()
    codes = [e.inner_text() for e in page.get_by_test_id("recovery-code").all()]
    assert len(codes) == 10
    page.click("text=I've saved them")

    # Sign out, sign in with an authenticator code.
    page.click("button[aria-haspopup=menu]:visible >> nth=0")
    page.click("[role=menuitem]:has-text('Sign out')")
    sign_in(page, lambda: totp.at(__import__("time").time() + 30))
    page.wait_for_selector("nav >> visible=true")
    print("TOTP sign-in ok")

    # Recovery code.
    page.goto(args.url + "/settings/account")
    page.click("button[aria-haspopup=menu]:visible >> nth=0")
    page.click("[role=menuitem]:has-text('Sign out')")
    sign_in(page, recovery=codes[0])
    page.wait_for_selector("nav >> visible=true")
    print("recovery sign-in ok")

    # Phone width code step.
    page.context.clear_cookies()
    page.set_viewport_size({"width": 375, "height": 700})
    page.goto(args.url + "/login")
    page.fill("#username", "admin")
    page.fill("#password", args.password)
    page.click("button:has-text('Sign in')")
    field = page.locator("#code")
    expect(field).to_be_visible()
    assert field.get_attribute("autocomplete") == "one-time-code"
    assert field.get_attribute("inputmode") == "numeric"
    box = field.bounding_box()
    assert box and box["x"] >= 0 and box["x"] + box["width"] <= 375
    assert page.evaluate("document.documentElement.scrollWidth") <= 375
    print("phone width ok")
    page.click("text=Use a recovery code")
    page.fill("#code", codes[1])
    page.click("button:has-text('Verify')")
    page.wait_for_selector("nav >> visible=true")
    page.set_viewport_size({"width": 1280, "height": 800})

    # Turn it off again (password + current code).
    page.goto(args.url + "/settings/account")
    page.click("button:has-text('Turn off')")
    page.fill("#tf-pw", args.password)
    page.fill("#tf-code", totp.at(__import__("time").time() + 30))
    page.click("form button:has-text('Turn off')")
    expect(page.get_by_text("Off. Add a code")).to_be_visible()
    print("disabled ok")
    browser.close()
